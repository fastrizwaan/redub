# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitle parsing: cues -> utterances (one speaker each) -> sentences."""
import re

TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})")
TAG = re.compile(r"<[^>]*>|\{\\[^}]*\}")
# A speaker dash starts a line, or follows whitespace and is glued to the next
# word ("Rhodes. -Rhodes."). "well - maybe" and "drive-in" are not speaker dashes.
DASH = re.compile(r"(?:^|\n)\s*[-–—]\s*|(?<=[.?!…\"”,])[ \t]+[-–—](?=[^\s\d-])")
SOUND = re.compile(r"\[[^\]]*\]|\([^)]*\)|[♪♫#]+[^♪♫#]*[♪♫#]+|[♪♫]")
END = re.compile(r"[.?!…][\"”’')]*$")


def parse_srt(text):
    cues = []
    for block in re.split(r"\n\s*\n", text.replace("\r", "").strip("\ufeff\n ")):
        m = TIME.search(block)
        if not m:
            continue
        g = [int(x.ljust(3, "0")) if i in (3, 7) else int(x)
             for i, x in enumerate(m.groups())]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        body = TAG.sub("", block[m.end():]).strip()
        if body and b > a:
            cues.append({"start": a, "end": b, "text": body})
    return sorted(cues, key=lambda c: c["start"])


def clean(text):
    """What the voice should actually say: no sound effects, one line."""
    return re.sub(r"\s+", " ", SOUND.sub(" ", text)).strip(" -–—")


def split_speakers(text):
    parts = [clean(p) for p in DASH.split(text)]
    return [p for p in parts if re.search(r"\w", p)]


def ends_sentence(text):
    return bool(END.search(text.strip()))
