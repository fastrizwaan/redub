# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Episode -> separated stems, transcript, and lines assigned to characters."""
import gc
import subprocess

import numpy as np
import soundfile as sf
import torch

from .. import cues as C
from .. import langs
from ..store import read_json, write_json
from . import align, media, models

SR = 44100
DEV = "cuda" if torch.cuda.is_available() else "cpu"

SAME = 0.60        # max cosine distance inside one voice cluster
JOIN = 0.65        # voice clusters this similar are one person
JOIN_APART = 0.54  # ...or this similar, if they never answer each other
TALKS = 10         # voices that answer each other this often are two people...
SAME_VOICE = 0.75  # ...unless they are this similar
MATCH = 0.50       # min similarity to recognise a character from another episode


def free():
    gc.collect()
    if DEV == "cuda":
        torch.cuda.empty_cache()


# ---------- 1. separate ----------
def separate(ep, info, stream, emit):
    voc, bg, v16 = ep.dir / "vocals.flac", ep.dir / "background.flac", ep.dir / "vocals16.wav"
    if v16.exists():
        return
    from demucs.apply import apply_model
    from demucs.pretrained import get_model
    ep.dir.mkdir(parents=True, exist_ok=True)
    model = get_model("htdemucs").to(DEV).eval()
    vi = model.sources.index("vocals")
    p = subprocess.Popen([media.FF, "-nostdin", "-v", "error", "-i", str(ep.video), "-map", f"0:{stream}",
                          "-ac", "2", "-ar", str(SR), "-f", "f32le", "-"], stdout=subprocess.PIPE)
    hop, pad = 60 * SR, 3 * SR          # each block sees 3 s of context either side
    total = int(info["duration"] * SR)
    tv, tb = voc.with_suffix(".part"), bg.with_suffix(".part")
    fv = sf.SoundFile(tv, "w", SR, 2, format="FLAC", subtype="PCM_16")
    fb = sf.SoundFile(tb, "w", SR, 2, format="FLAC", subtype="PCM_16")

    def read(n):
        b = p.stdout.read(n * 8)
        return np.frombuffer(b, np.float32).reshape(-1, 2)

    buf, left, done = read(hop + pad), 0, 0
    while len(buf) > left:
        x = torch.from_numpy(buf.T.copy())
        mu, sd = x.mean(), x.std() + 1e-8
        with torch.no_grad():
            y = apply_model(model, ((x - mu) / sd)[None], device=DEV, shifts=0, overlap=0.25)[0, vi]
        v = (y * sd + mu).numpy().T
        if sd < 1e-5:
            v = np.zeros_like(v)
        a, b = left, min(left + hop, len(buf))
        fv.write(v[a:b])
        fb.write((buf - v)[a:b])
        done += b - a
        emit("progress", stage="separate", value=min(1, done / total))
        nxt = read(hop)
        keep = buf[max(0, b - pad):]
        left = b - max(0, b - pad)
        buf = np.concatenate([keep, nxt])
    fv.close(), fb.close()
    if p.wait() or done < total * 0.95:
        raise media.MediaError("The audio track ended early; the file may be incomplete.")
    tv.replace(voc), tb.replace(bg)
    del model
    free()
    media.ffmpeg("-i", voc, "-ac", 1, "-ar", 16000, v16.with_suffix(".tmp.wav"))
    v16.with_suffix(".tmp.wav").replace(v16)


# ---------- 2. transcribe ----------
def transcribe(ep, info, lang, emit):
    path = ep.dir / "words.json"
    if path.exists():
        return read_json(path)
    from faster_whisper import WhisperModel
    kw = dict(device=DEV, compute_type="int8_float16" if DEV == "cuda" else "int8")
    model = WhisperModel(models.asr(lang), **kw)
    segs, _ = model.transcribe(sf.read(ep.dir / "vocals16.wav", dtype="float32")[0], language=langs.short(lang) if lang != "und" else None,
                               word_timestamps=True, vad_filter=True, beam_size=5,
                               condition_on_previous_text=False)
    words = []
    for s in segs:
        words += [[round(float(w.start), 3), round(float(w.end), 3), w.word.strip()] for w in s.words or []]
        emit("progress", stage="transcribe", value=min(1, s.end / info["duration"]))
    write_json(path, words)
    del model
    free()
    return words


# ---------- 3. lines ----------
def db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.square(x))) + 1e-9) if len(x) else -180.0


def build_utterances(cues, words, audio):
    """One entry per speaker turn in each cue, with the real speech interval."""
    speech_db = np.median([db(audio[int(a * 16000):int(b * 16000)]) for a, b, _ in words]) if words else -30
    starts = np.array([c["start"] for c in cues])
    owner = {}
    for wi, (a, b, _) in enumerate(words):     # each word goes to the cue it overlaps most
        best = max(((min(b, c["end"] + .15) - max(a, c["start"] - .35), ci)
                    for ci, c in near(cues, starts, a)), default=(0, None))
        if best[0] > 0:
            owner.setdefault(best[1], []).append(wi)
    whole_phrases(owner, words)
    out = []
    for ci, c in enumerate(cues):
        parts = C.split_speakers(c["text"])
        if not parts:
            continue
        ws = [words[i] for i in owner.get(ci, [])]
        for k, (text, chunk) in enumerate(zip(parts, partition(ws, parts, c))):
            a, b, src = chunk
            level = db(audio[int(a * 16000):int(b * 16000)])
            out.append({"id": f"{ci + 1}.{k + 1}", "start": round(a, 3), "end": round(b, 3), "cue": ci,
                        "cue_start": c["start"], "cue_end": c["end"], "text": text, "source": src,
                        "level": round(float(level), 1), "parts": len(parts),
                        # nothing audible: an on-screen sign or a caption, not dialogue
                        "skip": bool(not src and level < speech_db - 22)})
    return out


def whole_phrases(owner, words):
    """Subtitles often appear a little late or go early. Words that run straight
    on from a cue's own, in the same sentence, belong to it too."""
    free = set(range(len(words))) - {i for ws in owner.values() for i in ws}
    for ws in owner.values():
        first, last = words[ws[0]], words[ws[-1]]
        i = ws[0] - 1
        while i in free and words[i + 1][0] - words[i][1] < .2 and first[0] - words[i][0] < 2 \
                and not C.ends_sentence(words[i][2]):
            ws.insert(0, i)
            free.remove(i)
            i -= 1
        i = ws[-1] + 1
        while i in free and words[i][0] - words[i - 1][1] < .2 and words[i][1] - last[1] < 2 \
                and not C.ends_sentence(words[i - 1][2]):
            ws.append(i)
            free.remove(i)
            i += 1


def near(cues, starts, t):
    i = int(np.searchsorted(starts, t))
    return [(j, cues[j]) for j in range(max(0, i - 3), min(len(cues), i + 3))]


def partition(ws, parts, cue):
    n = len(parts)
    if not ws:                                 # no transcript: share the cue by text length
        tot, t, out = sum(map(len, parts)), cue["start"], []
        for p in parts:
            d = (cue["end"] - cue["start"]) * len(p) / tot
            out.append((t, t + d, ""))
            t += d
        return out
    if n > 1 and len(ws) < n:
        return partition([], parts, {"start": ws[0][0], "end": max(ws[-1][1], ws[0][0] + .3 * n)})
    cuts, lo = [], 1
    tot, acc = sum(map(len, parts)), 0
    span = ws[-1][1] - ws[0][0]
    for k in range(n - 1):                     # cut near the expected time, preferring pauses
        acc += len(parts[k])
        want = ws[0][0] + span * acc / tot
        hi = len(ws) - (n - 1 - k)
        i = min(range(lo, hi + 1), key=lambda i: abs((ws[i - 1][1] + ws[i][0]) / 2 - want)
                - 2.0 * min(ws[i][0] - ws[i - 1][1], .6))
        cuts.append(i)
        lo = i + 1
    out = []
    for a, b in zip([0] + cuts, cuts + [len(ws)]):
        g = ws[a:b]
        out.append((g[0][0], max(g[-1][1], g[0][0] + .2), " ".join(w[2] for w in g)))
    return out


# ---------- 4. voices ----------
def embed(utts, audio, emit):
    import torchaudio.compliance.kaldi as K

    from . import speaker
    model = speaker.load(DEV)
    for i, u in enumerate(utts):
        a, b = u["start"], min(u["end"], u["start"] + 6)
        if b - a < .5:
            a, b = a - .1, b + .1
        x = audio[int(max(0, a) * 16000):int(b * 16000)]
        u["emb"] = None
        if not u["skip"] and len(x) > 4800:
            f = K.fbank(torch.from_numpy(x.copy())[None] * 32768, num_mel_bins=80, frame_length=25,
                        frame_shift=10, sample_frequency=16000, window_type="hamming", dither=0.0)
            with torch.no_grad():
                u["emb"] = unit(model((f - f.mean(0))[None].to(DEV))[0].cpu().numpy())
        if i % 10 == 0:
            emit("progress", stage="voices", value=i / len(utts))
    del model
    free()


def unit(v):
    v = np.asarray(v, np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def join_groups(groups, utts):
    """One actor often splits into several clusters: calm, shouting, on the phone.
    Similar clusters are joined, unless they take turns: people in conversation
    with each other are different people however alike they sound."""
    groups = sorted(groups, key=lambda g: -g[0])
    while len(groups) > 1:
        M = np.stack([unit(np.sum([u["emb"] * (u["end"] - u["start"]) for u in us], 0)) for _, us in groups])
        who = {id(u): i for i, (_, us) in enumerate(groups) for u in us}
        turns = np.zeros((len(groups),) * 2, int)
        for x, y in zip(utts, utts[1:]):
            i, j = who.get(id(x)), who.get(id(y))
            if i is not None and j is not None and i != j and y["start"] - x["end"] < 2.5:
                turns[i, j] += 1
                turns[j, i] += 1
        S = np.triu(M @ M.T, 1)
        S[(turns > 0) & (S < JOIN) | (turns >= TALKS) & (S < SAME_VOICE)] = 0
        i, j = np.unravel_index(S.argmax(), S.shape)
        if S[i, j] < JOIN_APART:
            break
        groups[i] = (groups[i][0] + groups[j][0], groups[i][1] + groups[j][1])
        del groups[j]
    return sorted(groups, key=lambda g: -g[0])


def cluster(utts, project):
    from sklearn.cluster import AgglomerativeClustering
    good = [u for u in utts if u["emb"] is not None and u["end"] - u["start"] >= 1.3 and u["source"]]
    if len(good) < 2:
        good = [u for u in utts if u["emb"] is not None]
    if not good:
        return
    X = np.stack([u["emb"] for u in good])
    lab = AgglomerativeClustering(None, metric="cosine", linkage="average",
                                  distance_threshold=SAME).fit_predict(X) if len(good) > 1 else np.zeros(1, int)
    groups = []
    for l in set(lab):
        us = [u for u, k in zip(good, lab) if k == l]
        groups.append((sum(u["end"] - u["start"] for u in us), us))
    groups = join_groups(groups, utts)
    # Scraps are odd moments of other characters. So is a group with no proper
    # sentence in it: shouts resemble each other more than they do their speakers.
    main = [g for g in groups if g[0] >= 5
            and max(u["end"] - u["start"] for u in g[1]) >= 2.8] or groups[:1]
    cents = [unit(np.sum([u["emb"] * (u["end"] - u["start"]) for u in us], 0)) for _, us in main]
    known = [(c, unit(c["centroid"])) for c in project.data["characters"] if c["centroid"]]
    pairs = sorted(((float(ce @ k), i, c["id"]) for i, ce in enumerate(cents) for c, k in known), reverse=True)
    ids, taken = {}, set()
    for s, i, cid in pairs:
        if s >= MATCH and i not in ids and (cid not in taken or s >= JOIN):
            ids[i] = cid
            taken.add(cid)
    for i, ((sec, _), ce) in enumerate(zip(main, cents)):
        if i not in ids:
            c = project.new_character("", centroid=[round(float(x), 5) for x in ce], seconds=round(sec, 1))
            ids[i] = c["id"]
        else:
            c = project.character(ids[i])
            w = c["seconds"]
            c["centroid"] = [round(float(x), 5) for x in unit(np.array(c["centroid"]) * w + ce * sec)]
            c["seconds"] = round(w + sec, 1)
    cid = [ids[i] for i in range(len(cents))]
    M = np.stack(cents)
    # Who is certainly present in each scene; short lines lean towards them.
    sure = []
    for u in utts:
        if u["emb"] is not None and u["end"] - u["start"] >= 1.3:
            s = np.sort(M @ u["emb"])
            if s[-1] >= .45 and (len(s) < 2 or s[-1] - s[-2] >= .10):
                sure.append((u["start"], int((M @ u["emb"]).argmax())))
    for u in utts:
        if u["emb"] is None:
            continue
        raw = s = M @ u["emb"]
        if u["end"] - u["start"] < 2:
            here = {k for t, k in sure if abs(t - u["start"]) < 25}
            s = raw + np.array([.15 if k in here else 0 for k in range(len(cid))])
        o = np.argsort(-s)
        u["speaker"], u["sim"] = cid[o[0]], round(float(raw[o[0]]), 3)
        margin = s[o[0]] - (s[o[1]] if len(o) > 1 else -1)
        u["unsure"] = bool(margin < .10 or raw[o[0]] < .25)


def fill_unknown(utts):
    """Lines too short to recognise take the previous speaker, and are flagged."""
    last = next((u["speaker"] for u in utts if u.get("speaker")), None)
    for u in utts:
        if not u.get("speaker"):
            u.update(speaker=last, sim=0.0, unsure=True)
        last = u["speaker"]


def merge_sentences(utts):
    out = []
    for u in utts:
        p = out[-1] if out else None
        if (p and not u["skip"] and not p["skip"] and p["speaker"] == u["speaker"] and u["cue"] != p["cue"]
                and p["parts"] == 1 and u["parts"] == 1 and not C.ends_sentence(p["text"])
                and u["start"] - p["end"] < .6 and u["end"] - p["start"] < 14):
            p.update(end=u["end"], cue_end=u["cue_end"], cue=u["cue"], text=p["text"] + " " + u["text"],
                     source=(p["source"] + " " + u["source"]).strip(), sim=min(p["sim"], u["sim"]),
                     unsure=p["unsure"] or u["unsure"], level=max(p["level"], u["level"]))
        else:
            out.append(dict(u))
    return out


def pick_references(ep, project, lines):
    bg = sf.SoundFile(ep.dir / "background.flac")
    for c in project.data["characters"]:
        mine = [u for u in lines if u["speaker"] == c["id"] and u["source"] and not u["skip"]]
        if not mine:
            continue
        cand = []
        for u in mine:
            d = u["end"] - u["start"]
            if not 2.0 <= d <= 11 or u["unsure"]:
                continue
            bg.seek(min(int(u["start"] * SR), bg.frames - 1))
            noise = db(bg.read(int(d * SR), dtype="float32").mean(1))
            snr = u["level"] - noise
            score = u["sim"] + .02 * min(snr, 15) - .06 * abs(d - 6) / 2 + (.05 if d >= 3 else -.15)
            cand.append((score, u))
        cand.sort(key=lambda t: -t[0])
        new = [{"episode": ep.name, "start": u["start"], "end": u["end"], "text": u["source"],
                "score": round(float(s), 3)} for s, u in cand[:6]]
        if not new and not c["refs"]:
            u = max(mine, key=lambda u: u["end"] - u["start"])
            new = [{"episode": ep.name, "start": u["start"], "end": u["end"], "text": u["source"], "score": 0}]
        c["refs"] = (c["refs"] + new) if c["refs"] else new
        if not c["name"]:
            taken = {x["name"] for x in project.data["characters"]}
            c["name"] = next(f"Voice {n}" for n in range(1, 999) if f"Voice {n}" not in taken)
    project.data["characters"] = [c for c in project.data["characters"] if c["refs"]]


def analyze(ep, emit):
    project = ep.project
    info = media.probe(ep.video)
    if not info["ok"]:
        raise media.MediaError(f"{ep.video.name} is {info['reason']}. Wait for the copy to finish, then try again.")
    st = ep.video.stat()
    mark = [st.st_size, int(st.st_mtime)]
    meta = read_json(ep.dir / "meta.json", {})
    if meta.get("mark") != mark:               # a different file: nothing cached applies
        for f in [*ep.dir.glob("*.flac"), *ep.dir.glob("vocals16.wav"), *ep.dir.glob("*.json")]:
            if f.name != "options.json":
                f.unlink()
        meta = {}
    if ep.lines_path.exists():
        return ep.lines()
    target, track = project.data["target"], ep.track(info)
    source = project.data["source"] or track["lang"]
    if not project.data["source"] and source != "und":
        project.data["source"] = source
    # Another audio track or spoken language: earlier results don't apply.
    if meta.get("track", track["index"]) != track["index"]:
        for name in ("vocals.flac", "background.flac", "vocals16.wav", "words.json"):
            (ep.dir / name).unlink(missing_ok=True)
    elif meta.get("spoken", source) != source:
        (ep.dir / "words.json").unlink(missing_ok=True)
    write_json(ep.dir / "meta.json", {**info, "mark": mark, "track": track["index"], "spoken": source})
    cues = C.parse_srt(media.subtitle_text(ep, info))
    if not cues:
        raise media.MediaError("The subtitle track is empty.")
    models.fetch(source, emit)
    separate(ep, info, track["index"], emit)
    words = transcribe(ep, info, source, emit)
    cues, moved = align.fit(cues, words, info["duration"])
    write_json(ep.dir / f"timing.{target}.json", {"moved": moved})
    audio, _ = sf.read(ep.dir / "vocals16.wav", dtype="float32")
    utts = build_utterances(cues, words, audio)
    embed(utts, audio, emit)
    project.forget_found(ep.name)
    cluster(utts, project)
    fill_unknown(utts)
    np.savez_compressed(ep.dir / f"emb.{target}.npz", ids=[u["id"] for u in utts if u["emb"] is not None],
                        emb=np.array([u["emb"] for u in utts if u["emb"] is not None]))
    for u in utts:
        u.pop("emb")
    lines = merge_sentences(utts)
    pick_references(ep, project, lines)
    for u in lines:
        u.pop("parts"), u.pop("cue")
    project.save()
    ep.save_lines(lines)
    return lines
