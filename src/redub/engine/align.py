# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Gives subtitles the timing of the speech, before anything depends on it.

A subtitle file made for another release starts earlier or later, runs faster, or
has other breaks between its parts. Lines are shown while somebody speaks and start
when somebody starts, so each line is laid over the speech at every offset. The
offsets where most lines agree are right, if they beat what chance would give.
The method is that of PopcornBox's subtitle_listen.py."""
import bisect

import numpy as np

from .. import cues as C

STEP = 0.032                # seconds for each value of the speech curve
RATES = (1.0, 25 / 23.976, 23.976 / 25, 25 / 24, 24 / 25, 24 / 23.976, 23.976 / 24)
REACH = 60.0                # the furthest a file may be off
APART = 15.0                # and its parts from each other
SMALLEST = 0.3              # a smaller move is not worth it
CHANGE, SMALL_CHANGE = 25.0, 9.0        # what another offset costs, in agreement
MIN_PART, SURE_PART = 10, 30            # lines
BREAK = 4.0
NO_RIVAL = 8.0
MIN_LINES = 40


def fit(cues, words, duration):
    """(cues with the timing of the spoken words, how far the furthest one moved).
    The cues as they are, and None, when no certain match was found."""
    speech = np.zeros(int(duration / STEP) + 1, np.float32)
    for a, b, _ in words:
        speech[int(a / STEP):int(b / STEP) + 1] = 1
    spoken = [c for c in cues if C.split_speakers(c["text"])]
    lines = [(c["start"], c["end"]) for c in spoken]
    found = match(lines, speech)
    if not found:
        return cues, None
    rate, moves = found
    borders = [lines[i][0] for i, _ in moves]
    out, furthest = [], 0.0
    for c in cues:
        by = moves[max(0, bisect.bisect_right(borders, c["start"]) - 1)][1]
        a, b = c["start"] * rate + by, c["end"] * rate + by
        furthest = max(furthest, abs(a - c["start"]))
        if b > 0 and a < duration:             # else it was cut from this recording
            out.append({**c, "start": max(0.0, a), "end": b})
    if furthest < SMALLEST:
        return cues, 0.0
    # Where a break was taken out, a line must not run into the next part.
    out.sort(key=lambda c: c["start"])
    for c, after in zip(out, out[1:]):
        if c["end"] > after["start"] > c["start"]:
            c["end"] = max(after["start"], c["start"] + .3)
    return out, furthest


def table(speech, lines, reach=REACH):
    """How well each line agrees with the speech at each offset, and whether the
    line lies inside the recording there."""
    level = (speech - speech.mean()) / max(float(speech.std()), 1e-6)
    half = round(reach / STEP)
    pad = half + 200
    level = np.pad(level, pad)
    total = np.concatenate([[0.0], np.cumsum(level, dtype=np.float64)])
    after, before, near = round(.5 / STEP), round(.6 / STEP), round(.1 / STEP)
    x = np.arange(before, len(level) - after)
    rise = np.zeros(len(level), np.float32)     # where somebody starts to speak
    rise[x] = (total[x + after] - total[x]) / after - (total[x - near] - total[x - before]) / (before - near)
    many = 2 * half + 1
    agree, valid = np.zeros((len(lines), many), np.float32), np.zeros((len(lines), many), bool)
    for row, (start, end) in enumerate(lines):
        at = round(start / STEP) + pad - half
        wide = max(8, round(min(end - start, 4.0) / STEP))
        if at < 0 or at + many + wide >= len(total):
            continue
        place = np.arange(at, at + many)
        ok = (place - before >= pad) & (place + max(after, wide) <= pad + len(speech))
        agree[row] = ((total[place + wide] - total[place]) / wide + .5 * rise[place]) * ok
        valid[row] = ok
    return agree, valid


def best_path(agree, cost):
    """The best offset for each line when every change costs something."""
    worth = np.zeros(agree.shape[1])
    stays, tops = [], []
    for row in agree:
        top = int(worth.argmax())
        stay = worth >= worth[top] - cost
        stays.append(stay), tops.append(top)
        worth = np.where(stay, worth, worth[top] - cost) + row
    at = int(worth.argmax())
    best, path = float(worth[at]), []
    for stay, top in zip(reversed(stays), reversed(tops)):
        path.append(at)
        at = at if stay[at] else top
    return best, np.array(path[::-1])


def average(agree, valid):
    worth, path = best_path(agree, CHANGE)
    return worth / max(int(valid[np.arange(len(path)), path].sum()), 1)


def match(lines, speech):
    """(rate, [(from this line on, offset)]) that puts the lines, [(start, end)]
    in order, onto the speech. None when that isn't certain."""
    if len(lines) < MIN_LINES or not len(speech) or speech.std() < 1e-6:
        return None
    found = None
    for rate in RATES:
        agree, valid = table(speech, [(a * rate, b * rate) for a, b in lines])
        total = agree.sum(0)
        at = int(total.argmax())
        # Many small steps at a slightly wrong rate also fit quite well, so count
        # the steps as they will be made.
        worth = best_path(agree, SMALL_CHANGE)[0] - (0 if rate == 1 else CHANGE)
        if total[at] > 0 and (found is None or worth > found[0]):
            close = round(NO_RIVAL / STEP)      # other parts may lie a few seconds off: no rivals
            others = np.concatenate([total[:max(0, at - close)], total[at + close:]])
            found = worth, rate, at, float(others.max(initial=0) / total[at]), agree, valid
    if not found:
        return None
    _, rate, at, rival, agree, valid = found
    # The same speech backwards: what chance gives this very file.
    chance = max(average(*table(speech[::-1], [(a * rate, b * rate) for a, b in lines])), 0)
    mean = average(agree, valid)
    if mean < 2.3 * chance or mean < .35 or rival > .7:
        return None
    reach = round(APART / STEP)
    low = max(0, at - reach)
    path = best_path(agree[:, low:at + reach + 1], SMALL_CHANGE)[1] + low
    offsets = (path - round(REACH / STEP)) * STEP
    return rate, parts(lines, offsets, valid[np.arange(len(path)), path])


def parts(lines, offsets, heard):
    """Changes the offset in the longest pause between two parts, where the break most likely was."""
    runs = []                                   # [first line, last line, offset, lines]
    for i in np.flatnonzero(heard):
        if runs and abs(offsets[i] - runs[-1][2]) < .15:
            runs[-1][1] = int(i)
            runs[-1][3] += 1
        else:
            runs.append([int(i), int(i), float(offsets[i]), 1])
    sure = [r[2] for r in runs if r[3] >= SURE_PART]
    kept = []
    for r in runs:
        if r[3] < MIN_PART and len(runs) > 1:
            continue
        # A few lines can agree by chance far away.
        if r[3] < SURE_PART and sure and min(abs(r[2] - o) for o in sure) > BREAK:
            continue
        if kept and abs(r[2] - kept[-1][2]) < .15:
            kept[-1][1] = r[1]
        else:
            kept.append(r)
    kept = kept or [max(runs, key=lambda r: r[3])]
    out = [(0, kept[0][2])]
    for last, r in zip(kept, kept[1:]):
        out.append((max(range(last[1] + 1, r[0] + 1), key=lambda i: lines[i][0] - lines[i - 1][1]), r[2]))
    return out
