# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Project state on disk. Pure stdlib: shared by the UI (system Python) and the
engine (private venv)."""
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path

DATA = Path(os.environ.get("REDUB_DATA") or
            Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "redub")
VENV = DATA / "venv"
ENGINE = Path(__file__).resolve().parent / "engine"
VIDEO_EXT = {".mp4", ".mkv", ".m4v", ".mov", ".webm", ".avi"}
AUDIO_EXT = {".mp3", ".m4a", ".m4b", ".aac", ".ogg", ".oga", ".opus", ".flac", ".wav", ".mka", ".wma"}
SUB_EXT = {".srt", ".ass", ".ssa", ".vtt"}
OUT_DIR = "Dubbed"


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except FileNotFoundError:
        return default


def write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1))
    os.replace(tmp, path)


def lock():
    """Held by the engine while it works, because it rewrites project files.
    Returns None if another engine has it."""
    DATA.mkdir(parents=True, exist_ok=True)
    f = open(DATA / "engine.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f
    except OSError:
        f.close()


def host_path(path):
    """The real location. In a sandbox a file appears under a portal path that
    can change, which must not lose the project."""
    path = Path(path).resolve()
    try:
        return Path(os.fsdecode(os.getxattr(path, "user.document-portal.host-path")).rstrip("\0"))
    except OSError:
        return path


def lone_file(path):
    """True if the sandbox was given this file only, not the folder around it."""
    return bool(re.match(r"/run/(user/\d+|flatpak)/doc/[^/]+/[^/]+$", str(Path(path).resolve())))


def videos_dir():
    """Where results go when they can't be saved beside the video."""
    conf = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "user-dirs.dirs"
    try:
        found = re.search(r'^XDG_VIDEOS_DIR="(.+)"', conf.read_text(), re.M)
    except OSError:
        found = None
    return Path(found[1].replace("$HOME", str(Path.home())) if found else Path.home() / "Videos") / "Redub"


def is_audio(path):
    return Path(path).suffix.lower() in AUDIO_EXT


def has_subtitle(path, names):
    """True if one of these file names is a subtitle for the file."""
    return any(Path(n).suffix.lower() in SUB_EXT and (Path(n).stem + ".").startswith(path.stem + ".") for n in names)


def natural(path):
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", str(path))]


def find_videos(folder, depth=3):
    """Videos in a folder and its subfolders, without Redub's own results. Audio
    counts only if it has subtitles and isn't a video's soundtrack; else it's just music."""
    folder, found, audio, below, mine = Path(folder), [], [], [], videos_dir()
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return found
    for e in entries:
        p = Path(e.path)
        try:
            if e.name.startswith("."):
                continue
            if e.is_dir(follow_symlinks=False):
                if depth and e.name != OUT_DIR and not (e.name == mine.name and host_path(p) == mine):
                    below.append(p)
            elif p.suffix.lower() in VIDEO_EXT and e.is_file():
                found.append(p)
            elif is_audio(p) and e.is_file():
                audio.append(p)
        except OSError:
            continue
    if audio:
        films, subs = {v.stem for v in found}, [e.name for e in entries if Path(e.name).suffix.lower() in SUB_EXT]
        found += [a for a in audio if a.stem not in films and has_subtitle(a, subs)]
    return sorted(found, key=natural) + [v for d in sorted(below, key=natural) for v in find_videos(d, depth - 1)]


# ---------- which videos share characters ----------
EPISODIC = re.compile(r"s\d{1,2}[ ._-]*e\d{1,3}|(?<!\d)\d{1,2}x\d{2,3}(?!\d)|(?<![a-z])(?:e|ep|episode)[ ._-]*\d{1,3}(?!\d)", re.I)
SEASON = re.compile(r"(season|series|s)[ ._-]*\d+$", re.I)


def group_of(video):
    """The folder of the series: the video's own, or the one above "Season 2"."""
    parent = host_path(video).parent
    return parent.parent if SEASON.match(parent.name) else parent


def shares_cast(video):
    """Episodes of a series share characters; films don't, unless the user says so."""
    said = Project(group_of(video)).data.get("shared")
    return bool(EPISODIC.search(Path(video).stem)) if said is None else said


def project_for(video):
    if shares_cast(video):
        return Project(group_of(video))
    host = host_path(video)
    return Project(host, host.stem)


class Episode:
    """One video or audio file, whether an episode or a film."""

    def __init__(self, project, video):
        self.project, self.video = project, Path(video).resolve()
        parent = host_path(self.video).parent
        # "Season 1/Episode 1" and "Season 2/Episode 1" share a project.
        # Audio keeps its extension, apart from a video of the same name.
        stem = self.video.name if is_audio(self.video) else self.video.stem
        self.key = f"{parent.name} - {stem}" if SEASON.match(parent.name) else stem
        self.dir = project.dir / "episodes" / self.key

    @property
    def name(self):
        return self.key + self.video.suffix

    @property
    def lines_path(self):
        # The line list depends on the target language: its text is the subtitle.
        return self.dir / f"lines.{self.project.data['target']}.json"

    def lines(self):
        return read_json(self.lines_path, [])

    def save_lines(self, lines):
        write_json(self.lines_path, lines)

    def timing(self):
        """How the subtitles were fitted to the speech: {"moved": seconds, or None if unsure}."""
        return read_json(self.dir / f"timing.{self.project.data['target']}.json")

    # The user's choices for this video: {"audio": stream, "subs": {language: subtitle}}
    def options(self):
        return {"subs": {}, **read_json(self.dir / "options.json", {})}

    def save_options(self, options):
        write_json(self.dir / "options.json", options)

    def subtitles(self, info):
        """Subtitles usable for the target language, the chosen one first."""
        lang = self.project.data["target"]
        subs = [s for s in info["subs"] if s["lang"] == lang] + \
               [s for s in info["subs"] if s["lang"] == "und"]
        chosen = self.options()["subs"].get(lang)
        if chosen and "file" in chosen and (self.dir / chosen["file"]).exists():
            subs.insert(0, {"path": str(self.dir / chosen["file"]), "lang": lang, "title": chosen["title"]})
        elif chosen and "index" in chosen:
            subs.sort(key=lambda s: s.get("index") != chosen["index"])
        elif chosen and "path" in chosen:
            subs.sort(key=lambda s: Path(s.get("path", "")).name != chosen["path"])
        return subs

    def track(self, info):
        """The audio stream with the original dialogue."""
        o, source = self.options(), self.project.data["source"]
        return next((a for a in info["audio"] if a["index"] == o.get("audio")), None) or \
            next((a for a in info["audio"] if a["lang"] == source), info["audio"][0])

    def output(self, preview=False):
        lang = self.project.data["target"]
        # Not every container can hold the dubbed audio and the subtitles.
        ext = self.video.suffix if self.video.suffix.lower() in (".mp4", ".m4v", ".mov", ".mkv") else \
            ".m4a" if is_audio(self.video) else ".mkv"
        if preview:
            return self.dir / f"preview.{lang}{ext}"
        beside = not lone_file(self.video) and os.access(self.video.parent, os.W_OK)
        return (self.video.parent / OUT_DIR if beside else videos_dir()) / f"{self.video.stem}.{lang}{ext}"


class Project:
    """Characters and the videos they speak in: a series, or a single film.
    Identified by where the folder (or film) really is on disk."""

    def __init__(self, place, name=None):
        self.place = host_path(place)
        tag = hashlib.sha1(str(self.place).encode()).hexdigest()[:10]
        self.dir = DATA / "projects" / f"{name or self.place.name}-{tag}"
        self.path = self.dir / "project.json"
        self.data = {"folder": str(self.place), "source": "", "target": "eng",
                     "expressive": True, "characters": []}
        self.reload()

    def reload(self):
        self.data.update(read_json(self.path, {}))

    def save(self):
        write_json(self.path, self.data)

    def episode(self, video):
        return Episode(self, video)

    def vocals(self, ref):
        """The separated dialogue a voice sample was taken from."""
        return self.dir / "episodes" / Path(ref["episode"]).stem / "vocals.flac"

    def character(self, cid):
        return next((c for c in self.data["characters"] if c["id"] == cid), None)

    def new_character(self, name, **kw):
        used = {c["id"] for c in self.data["characters"]}
        n = 1
        while f"c{n}" in used:
            n += 1
        c = {"id": f"c{n}", "name": name, "refs": [], "ref": 0, "centroid": None,
             "seconds": 0.0, **kw}
        self.data["characters"].append(c)
        return c

    def forget_found(self, episode):
        """Before finding an episode's voices again: drop those an earlier try
        found in it alone, unless the user named them or chose their sample."""
        used = {ln["speaker"] for f in self.all_line_files() for ln in read_json(f, [])}
        self.data["characters"] = [
            c for c in self.data["characters"]
            if c["id"] in used or c["ref"] or not re.fullmatch(r"Voice \d+", c["name"])
            or any(r["episode"] != episode for r in c["refs"])]

    def all_line_files(self):
        return sorted(self.dir.glob("episodes/*/lines.*.json"))

    def merge(self, src, dst):
        """Fold character src into dst across every episode."""
        a, b = self.character(src), self.character(dst)
        if not a or not b or a is b:
            return
        wa, wb = a["seconds"], b["seconds"]
        if a["centroid"] and b["centroid"] and wa + wb > 0:
            b["centroid"] = [(x * wa + y * wb) / (wa + wb)
                             for x, y in zip(a["centroid"], b["centroid"])]
        b["seconds"] = wa + wb
        b["refs"] = b["refs"] + a["refs"]
        self.data["characters"].remove(a)
        for f in self.all_line_files():
            lines = read_json(f, [])
            for ln in lines:
                if ln["speaker"] == src:
                    ln["speaker"] = dst
            write_json(f, lines)
        self.save()
