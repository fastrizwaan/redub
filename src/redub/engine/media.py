# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import os
import re
import subprocess
import time
from pathlib import Path

import imageio_ffmpeg

from .. import langs
from ..store import SUB_EXT, is_audio

FF = imageio_ffmpeg.get_ffmpeg_exe()

SETTLE = 45      # seconds without a change before a file counts as copied


class MediaError(Exception):
    pass


def ffmpeg(*args, **kw):
    r = subprocess.run([FF, "-nostdin", "-v", "error", "-y", *map(str, args)],
                       capture_output=True, **kw)
    if r.returncode:
        raise MediaError(r.stderr.decode(errors="replace").strip()[-600:] or "ffmpeg failed")
    return r.stdout


def has_holes(path, samples=400):
    """Preallocated but unfinished downloads read back as runs of zeros."""
    n = os.path.getsize(path)
    empty, allowed = 0, 1
    if is_audio(path):                         # these have blank padding, kept free for tags
        samples = max(2, min(samples, n // 4096))
        allowed = max(2, samples // 50)
    with open(path, "rb") as f:
        for k in range(samples):
            f.seek(max(0, (n - 4096) * k // (samples - 1)))
            b = f.read(4096)
            empty += b.count(0) == len(b)
    return empty > allowed


def has_cover(path):
    """True if the file has a cover picture that an M4A file can hold."""
    err = subprocess.run([FF, "-nostdin", "-hide_banner", "-i", str(path)],
                         capture_output=True).stderr.decode(errors="replace")
    return bool(re.search(r"Stream #0:\d+.*: Video: (mjpeg|png)\b.*\(attached pic\)", err))


def probe(path):
    path = Path(path)
    if path.stat().st_size < 1024 or time.time() - path.stat().st_mtime < SETTLE or \
            (path.suffix.lower() != ".wav" and has_holes(path)):      # silence in a WAV is zeros too
        return {"file": str(path), "ok": False, "reason": "incomplete"}
    err = subprocess.run([FF, "-nostdin", "-hide_banner", "-i", str(path)],
                         capture_output=True).stderr.decode(errors="replace")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    streams = re.findall(r"Stream #0:(\d+)(?:\[\w+\])?(?:\((\w+)\))?: (Video|Audio|Subtitle): (\w+)", err)
    if not m or not any(s[2] == "Audio" for s in streams):
        return {"file": str(path), "ok": False, "reason": "unreadable"}
    subs = [{"index": int(i), "lang": langs.norm(l) or "und", "codec": c}
            for i, l, t, c in streams if t == "Subtitle" and c not in
            ("dvd_subtitle", "hdmv_pgs_subtitle", "dvb_subtitle")]
    for s in sorted(path.parent.iterdir()):
        if s.suffix.lower() in SUB_EXT and (s.stem == path.stem or s.stem.startswith(path.stem + ".")):
            tail = s.stem[len(path.stem) + 1:].split(".")[0]
            subs.append({"path": str(s), "lang": langs.norm(tail) or "und", "codec": s.suffix[1:].lower()})
    return {"file": str(path), "ok": True,
            "duration": int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]),
            "audio": [{"index": int(i), "lang": langs.norm(l) or "und"}
                      for i, l, t, _ in streams if t == "Audio"],
            "subs": subs}


def subtitle_text(ep, info):
    subs = ep.subtitles(info)
    if not subs:
        raise MediaError(f"No {langs.name(ep.project.data['target'])} subtitles for {ep.video.name}")
    s = subs[0]
    if "path" not in s:
        return ffmpeg("-i", ep.video, "-map", f"0:{s['index']}", "-f", "srt", "-").decode("utf-8", "replace")
    if not s["path"].lower().endswith(".srt"):
        return ffmpeg("-i", s["path"], "-f", "srt", "-").decode("utf-8", "replace")
    raw = Path(s["path"]).read_bytes()
    for enc in ("utf-8-sig", "utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ("utf-8-sig",):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            pass
    return raw.decode("cp1252", errors="replace")
