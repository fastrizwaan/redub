# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Lines -> cloned speech, fitted to the time the original speaker took."""
import difflib
import hashlib
import re

import numpy as np
import soundfile as sf
import torch

from .. import langs
from . import models
from .analyze import DEV, SR, free

MAX_FAST, MAX_SLOW = 1.30, 0.88     # limits on hurrying or stretching a line
GAP = 0.05
CLEAR = 0.75                        # a line heard back worse than this is retried
TAKES = 5


class Voice:
    """The one place that knows about the TTS model. Swap it here."""
    rate = 24000

    def __init__(self):
        from omnivoice import OmniVoice
        self.m = OmniVoice.from_pretrained(models.VOICE, device_map="cuda:0" if DEV == "cuda" else "cpu",
                                           dtype=torch.float16 if DEV == "cuda" else torch.float32,
                                           attn_implementation="sdpa")     # the default needs a C compiler
        self.prompts = {}

    def prompt(self, key, wav, sr, text):
        if key not in self.prompts:
            if len(self.prompts) > 200:
                self.prompts.clear()
            make = lambda: self.m.create_voice_clone_prompt((torch.from_numpy(wav), sr), text)
            with torch.no_grad():          # the library doesn't, and gradients take gigabytes
                try:
                    self.prompts[key] = make()
                except torch.cuda.OutOfMemoryError:
                    free()
                    self.prompts[key] = make()
        return self.prompts[key]

    def natural(self, text, prompt):
        n = prompt.ref_audio_tokens.shape[-1]
        rate = self.m.audio_tokenizer.config.frame_rate
        return self.m.duration_estimator.estimate_duration(text, prompt.ref_text, n) / rate

    def speak(self, texts, prompts, durations, lang, seed):
        torch.manual_seed(seed)
        with torch.no_grad():
            out = self.m.generate(text=texts, language=[lang] * len(texts), voice_clone_prompt=prompts,
                                  duration=durations, num_step=32)
        return [np.asarray(a, np.float32).reshape(-1) for a in out]


def slot(lines, i, end):
    """Seconds available before the next spoken line."""
    nxt = next((l["start"] for l in lines[i + 1:] if not l["skip"]), end)
    return max(.3, nxt - GAP - lines[i]["start"])


def pace(estimate, chars):
    """The estimate follows the tempo of the voice sample, and a slow sample makes
    every line drawl. Keep it to how fast people actually talk."""
    return float(np.clip(estimate, chars / 21 + .15, chars / 13 + .35))


def fit(natural, original, room, chars):
    if natural <= original:
        return min(original, natural / MAX_SLOW)
    quickest = min(natural / MAX_FAST, chars / 18 + .15)
    return max(min(natural, max(room, original)), quickest)


def reference(project, line, own):
    """The line's own Hebrew performance when it is long and clean, so the mood
    carries over; otherwise the character's chosen sample."""
    if own and line["source"] and not line["unsure"] and line["sim"] >= .55 \
            and 3.0 <= line["end"] - line["start"] <= 12:
        return {"episode": own, "start": line["start"], "end": line["end"], "text": line["source"]}
    c = project.character(line["speaker"])
    return c["refs"][c["ref"] % len(c["refs"])] if c and c["refs"] else None


def spoken(text, lang):
    """Spell out what the voice model reads badly; the subtitle stays as it is."""
    text = re.sub(r"\b\d[\d-]{5,}\d\b", lambda m: ", ".join(" ".join(g) for g in m[0].split("-") if g), text)
    if lang == "en":
        text = re.sub(r"\b(\d{1,2}):00\b(?!\s*[ap]\.?m)", r"\1 o'clock", text)
    try:
        from num2words import num2words
        return re.sub(r"(?<![\d.,:$€£])\d{1,4}(?![\d.,:]*\d|[a-z%])", lambda m: num2words(int(m[0]), lang=lang), text)
    except (ImportError, NotImplementedError):
        return text


def norm(s):
    return re.sub(r"[^\w ]", "", s.lower().replace("-", " ")).split()


def similarity(a, b):
    a, b = "".join(norm(a)), "".join(norm(b))
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a and b else 0.0


def selected(lines, ids=None, span=None):
    return [i for i, l in enumerate(lines) if not l["skip"] and l["text"].strip()
            and (ids is None or l["id"] in ids)
            and (span is None or (l["start"] < span[1] and l["end"] > span[0]))]


def synth(ep, emit, ids=None, span=None, reroll=False):
    project, lines = ep.project, ep.lines()
    lang = langs.short(project.data["target"])
    end = sf.info(ep.dir / "vocals.flac").duration
    out = ep.dir / "tts"
    out.mkdir(exist_ok=True)
    jobs = []
    for i in selected(lines, ids, span):
        l = lines[i]
        if reroll:
            l["seed"] = l.get("seed", 0) + 1
        ref = reference(project, l, ep.name if project.data["expressive"] else None)
        if not ref:
            continue
        room = round(slot(lines, i, end), 2)
        key = hashlib.sha1(repr((l["text"], ref["episode"], ref["start"], ref["end"], ref["text"], lang, room,
                                 l["start"], l["end"], l.get("seed", 0), l["speaker"])).encode()).hexdigest()[:16]
        if (l.get("gen") or {}).get("key") == key and (out / f"{key}.wav").exists() \
                and (l["gen"]["match"] >= CLEAR or l["gen"].get("takes", 0) >= TAKES):
            continue
        jobs.append({"i": i, "ref": ref, "room": room, "key": key})
    if not jobs:
        return
    models.fetch(project.data["source"], emit)
    emit("progress", stage="speak", value=0)
    voice = Voice()
    clips = {}

    def load(ref):
        k = (ref["episode"], ref["start"], ref["end"])
        if k not in clips:
            f = project.vocals(ref)
            a = int(max(0, ref["start"] - .08) * SR)
            x, _ = sf.read(f, start=a, stop=int((ref["end"] + .15) * SR), dtype="float32")
            clips[k] = x.mean(1)
        return voice.prompt(k, clips[k], SR, ref["text"])

    for j in jobs:
        l = lines[j["i"]]
        j["prompt"] = load(j["ref"])
        said = spoken(l["text"], lang)
        j["nat"] = nat = pace(voice.natural(said, j["prompt"]), max(1, len(said)))
        j["dur"] = round(max(.45, fit(nat, l["end"] - l["start"], j["room"], len(said))), 2)
    jobs.sort(key=lambda j: j["dur"])
    size = 6 if DEV == "cuda" else 1
    todo = [j for j in jobs if not (out / f"{j['key']}.wav").exists()]     # resume an interrupted run
    for b in range(0, len(todo), size):
        run_batch(voice, todo[b:b + size], lines, lang, out, 0)
        emit("progress", stage="speak", value=min(1, (b + size) / len(todo)))
    free()                         # hand spare memory to the listening model
    check(voice, jobs, lines, project, load, lang, out, emit)
    for j in jobs:
        l = lines[j["i"]]
        l["gen"] = {"key": j["key"], "dur": round(sf.info(out / f"{j['key']}.wav").duration, 3),
                    "heard": j["heard"], "match": round(j["match"], 2), "takes": TAKES}
    ep.save_lines(lines)
    if DEV == "cuda":
        emit("log", text=f"peak VRAM {torch.cuda.max_memory_allocated() / 2**30:.1f} GiB")
    del voice
    free()


def run_batch(voice, batch, lines, lang, out, attempt, suffix=""):
    try:
        wavs = voice.speak([spoken(lines[j["i"]]["text"], lang) for j in batch], [j["prompt"] for j in batch],
                           [j["dur"] for j in batch], lang,
                           1000 + attempt * 97 + 31 * lines[batch[0]["i"]].get("seed", 0))
    except torch.cuda.OutOfMemoryError:
        free()
        if len(batch) == 1:
            raise
        h = len(batch) // 2
        run_batch(voice, batch[:h], lines, lang, out, attempt, suffix)
        run_batch(voice, batch[h:], lines, lang, out, attempt, suffix)
        return
    for j, w in zip(batch, wavs):
        tmp = out / ".part.wav"
        sf.write(tmp, w if len(w) else np.zeros(2400, np.float32), voice.rate)
        tmp.replace(out / f"{j['key']}{suffix}.wav")


def check(voice, jobs, lines, project, load, lang, out, emit):
    """Listen back. Lines that came out garbled are retried, and kept if better."""
    from faster_whisper import WhisperModel
    def listener(dev):
        return WhisperModel(models.CHECK, device=dev, compute_type="int8_float16" if dev == "cuda" else "int8")

    asr = listener(DEV)

    def hear(path):
        nonlocal asr
        x, _ = sf.read(path, dtype="float32")
        x16 = np.pad(np.interp(np.arange(0, len(x), voice.rate / 16000), np.arange(len(x)), x).astype(np.float32), 4000)
        for again in (True, True, False):
            try:
                segs, _ = asr.transcribe(x16, language=lang, beam_size=3, condition_on_previous_text=False)
                return " ".join(s.text.strip() for s in segs)
            except RuntimeError as e:
                if not again or "out of memory" not in str(e):
                    raise
                if torch.cuda.memory_reserved() - torch.cuda.memory_allocated() > 2**28:
                    free()
                else:              # nothing left to give back: slower, but it finishes
                    asr = listener("cpu")

    for n, j in enumerate(jobs):
        j["heard"] = hear(out / f"{j['key']}.wav")
        text = lines[j["i"]]["text"]
        j["match"] = max(similarity(j["heard"], text), similarity(j["heard"], spoken(text, lang)))
        if n % 5 == 0:
            emit("progress", stage="check", value=n / len(jobs))
    for attempt in range(1, TAKES + 1):
        bad = [j for j in jobs if j["match"] < CLEAR]
        for j in bad:
            l = lines[j["i"]]
            if attempt == 2:       # then try the character's steady sample, with more time
                r = reference(project, l, None)
                if r:
                    j["prompt"] = load(r)
                j["dur"] = round(max(j["dur"], min(j["nat"], j["room"])), 2)
        size = 6 if DEV == "cuda" else 1
        for b in range(0, len(bad), size):
            run_batch(voice, bad[b:b + size], lines, lang, out, attempt, ".try")
            free()
            for j in bad[b:b + size]:
                t = out / f"{j['key']}.try.wav"
                heard = hear(t)
                m = max(similarity(heard, x) for x in (lines[j["i"]]["text"], spoken(lines[j["i"]]["text"], lang)))
                if m > j["match"]:
                    j.update(heard=heard, match=m)
                    t.replace(out / f"{j['key']}.wav")
                else:
                    t.unlink()
            emit("progress", stage="check", value=(b + size) / max(len(bad), b + size))
