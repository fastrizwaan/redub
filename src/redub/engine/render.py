# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Mix the new voices over the original background and mux the result."""
import subprocess
import textwrap

import numpy as np
import soundfile as sf

from .. import langs
from ..store import is_audio, read_json
from . import media
from .analyze import SR

FADE = 0.04
OVERLAP = 0.8       # most seconds one character may talk over another
LATE = 0.3          # a delay this small is not worth an overlap


def active_db(x):
    """Loudness of the voiced part, ignoring pauses."""
    n = 1024
    if len(x) < n:
        return -60.0
    r = np.sqrt(np.mean(x[:len(x) // n * n].reshape(-1, n) ** 2, 1)) + 1e-7
    return float(20 * np.log10(np.sqrt(np.mean(r[r > r.max() * .15] ** 2))))


def place(lines):
    """When each line starts. Pauses absorb small delays. Beyond that, a character
    may come in over the end of another's line, as people do; never over their
    own, and never with three talking at once."""
    out, own, before = [], {}, 0.0          # before: when everyone but the last speaker has finished
    for l in lines:
        if l["skip"] or not l.get("gen"):
            continue
        dur, at = l["gen"]["dur"], l["start"]
        if out:
            last, p = out[-1]
            end, over = last + p["gen"]["dur"] + .03, 0.0
            if p["speaker"] != l["speaker"]:
                over = min(OVERLAP, .35 * min(dur, p["gen"]["dur"]))
            at = max(at, min(end, max(end - over, l["start"] + LATE)), before, own.get(l["speaker"], 0), last)
            before = max(before, end)
            if at < end:                    # the earlier of the two to finish frees a place
                before = min(end, at + dur + .03)
        out.append((at, l))
        own[l["speaker"]] = at + dur + .03
    return out


def captions(placed, a0=0.0, a1=float("inf")):
    """What is said, when it is said in the dub, as SRT. Long lines follow in pieces."""
    def stamp(t):
        ms = round(t * 1000)
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"
    out = []
    for at, l in placed:
        pieces = textwrap.wrap(l["text"], 84, break_long_words=False)
        t, total = at, max(1, sum(map(len, pieces)))
        for p in pieces:
            end = t + l["gen"]["dur"] * len(p) / total
            if end > a0 and t < a1:
                out.append((max(t, a0) - a0, min(end, a1) - a0, p))
            t = end
    return "\n".join(f"{n}\n{stamp(a)} --> {stamp(b)}\n{p}\n" for n, (a, b, p) in enumerate(out, 1))


def render(ep, emit, span=None):
    lines, lang = ep.lines(), ep.project.data["target"]
    info = read_json(ep.dir / "meta.json")
    voc, bg = sf.SoundFile(ep.dir / "vocals.flac"), sf.SoundFile(ep.dir / "background.flac")
    a0, a1 = [int(t * SR) for t in span] if span else (0, voc.frames)
    a1 = min(a1, voc.frames)
    placed, mutes, levels = [], [], []
    for at, l in place(lines):
        if at * SR >= a1 or (at + l["gen"]["dur"]) * SR <= a0:
            continue
        voc.seek(int(l["start"] * SR))
        orig = active_db(voc.read(int((l["end"] - l["start"]) * SR), dtype="float32").mean(1))
        placed.append([int(at * SR), l, orig])
        levels.append(orig)
        mutes.append((min(l["start"], at) - .08, max(l["end"], at + l["gen"]["dur"]) + .08))
    if not placed:
        raise media.MediaError("There are no dubbed lines in this part of the episode.")
    floor = float(np.median(levels)) - 10       # keep whispers audible

    words = read_json(ep.dir / "words.json", [])
    # Finish muting any word that a mute window would cut in half.
    mutes.sort()
    for k, (a, b) in enumerate(mutes):
        for wa, wb, _ in words:
            if wa < b < wb:
                b = wb + .05
            if wa < a < wb and a - wa < .4:
                a = wa - .03
        mutes[k] = (a, b)

    out = ep.output(preview=bool(span))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name("." + out.stem + ".part" + out.suffix)
    seek = ["-ss", f"{span[0]:.3f}", "-t", f"{(a1 - a0) / SR:.3f}"] if span else []
    track = info.get("track", ep.track(info)["index"])
    orig = next(k for k, a in enumerate(info["audio"]) if a["index"] == track)
    mp4 = out.suffix.lower() in (".mp4", ".m4v", ".mov", ".m4a")
    sound = is_audio(ep.video)
    subs = ep.dir / "captions.srt"             # ffmpeg runs in this folder: a filter can't take just any path
    if not sound:
        subs.write_text(captions([(at / SR, l) for at, l, _ in placed], a0 / SR, a1 / SR), encoding="utf-8")
    cover = sound and not span and media.has_cover(ep.video)
    cmd = [media.FF, "-nostdin", "-v", "error", "-y", *seek, "-i", str(ep.video),
           "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "pipe:0",
           *(["-i", subs.name] if not sound and not span else []),
           *(["-map", "1:a"] if sound else ["-map", "0:v:0", "-map", "1:a", "-map", f"0:a:{orig}"])]
    if sound:                                  # music players expect one track, and maybe a cover
        cmd += ["-map", "0:v:0", "-disposition:v:0", "attached_pic"] if cover else []
    elif not span:
        cmd += ["-map", "2:s", "-map", "0:s?", "-c:s", "copy", "-c:s:0", "mov_text" if mp4 else "srt", "-disposition:s", "0",
                "-metadata:s:s:0", f"language={lang}", "-metadata:s:s:0", f"title={langs.name(lang)} (AI dub)",
                "-metadata:s:s:0", f"handler_name={langs.name(lang)} (AI dub)"]
    else:                                      # part of the picture: every player shows them
        cmd += ["-vf", f"subtitles={subs.name}"]
    cmd += ["-c:v", "copy"] if sound or not span else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21"]
    cmd += ["-filter:a:0", "alimiter=limit=0.95:level=0,aresample=48000", "-c:a:0", "aac", "-b:a:0", "224k",
            *([] if sound else ["-c:a:1", "copy"] if not span else ["-c:a:1", "aac"]),
            "-metadata:s:a:0", f"language={lang}", "-metadata:s:a:0", f"title={langs.name(lang)} (AI dub)",
            "-metadata:s:a:0", f"handler_name={langs.name(lang)} (AI dub)",
            "-disposition:a:0", "default", *([] if sound else ["-disposition:a:1", "0"]),
            *(["-movflags", "+faststart"] if mp4 else []), str(tmp)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, cwd=ep.dir)
    ready = {}

    def clip(k):
        if k not in ready:
            _, l, target = placed[k]
            x, r = sf.read(ep.dir / "tts" / f"{l['gen']['key']}.wav", dtype="float32")
            import torch
            import torchaudio
            y = torchaudio.functional.resample(torch.from_numpy(x), r, SR).numpy()
            gain = np.clip(max(target, floor) - active_db(y), -20, 20)
            ready[k] = y * 10 ** (gain / 20)
        return ready[k]

    block = 20 * SR
    try:
        for s in range(a0, a1, block):
            n = min(block, a1 - s)
            voc.seek(s), bg.seek(s)
            v = voc.read(n, dtype="float32", always_2d=True)
            mix = bg.read(n, dtype="float32", always_2d=True)
            t = (s + np.arange(n)) / SR
            g = np.ones(n, np.float32)
            for a, b in mutes:
                if b + FADE > t[0] and a - FADE < t[-1]:
                    g = np.minimum(g, np.clip(np.maximum((a - t) / FADE, (t - b) / FADE), 0, 1))
            mix += v * g[:, None]
            for k, (at, _, _) in enumerate(placed):
                if at >= s + n:
                    break
                if k in ready and at + len(ready[k]) <= s:
                    ready[k] = ready[k][:0]
                    continue
                y = clip(k)
                i, j = max(at, s), min(at + len(y), s + n)
                if j > i:
                    mix[i - s:j - s] += y[i - at:j - at, None]
            p.stdin.write(mix.astype(np.float32).tobytes())
            emit("progress", stage="mix", value=min(1, (s + n - a0) / (a1 - a0)))
        p.stdin.close()
    except BrokenPipeError:
        pass
    err = p.stderr.read().decode(errors="replace")
    if p.wait():
        tmp.unlink(missing_ok=True)
        raise media.MediaError(err.strip()[-600:])
    tmp.replace(out)
    return out
