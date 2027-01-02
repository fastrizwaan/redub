# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fetches models once, in a child process. The engine itself stays offline, so
nothing is looked up, and no code is loaded, from the network while it works."""
import json
import subprocess
import sys

from ..store import DATA, read_json, write_json

ASR = {"heb": "ivrit-ai/whisper-large-v3-turbo-ct2"}
ASR_DEFAULT = "mobiuslabsgmbh/faster-whisper-large-v3-turbo"
CHECK = "Systran/faster-whisper-small"
VOICE = "k2-fsa/OmniVoice"
FILES = {"adefossez/HTDemucs": ["htdemucs.yaml", "955717e8.safetensors"],
         "Wespeaker/wespeaker-voxceleb-resnet293-LM": ["avg_model.pt"]}
OFFLINE = {"HF_HUB_OFFLINE": "1", "USE_HUB_KERNELS": "0", "HF_HUB_DISABLE_TELEMETRY": "1"}


def asr(lang):
    return ASR.get(lang, ASR_DEFAULT)


def fetch(source, emit):
    marker = DATA / "models.json"
    have = read_json(marker, [])
    need = [r for r in [*FILES, asr(source), VOICE, CHECK] if r not in have]
    if not need:
        return
    emit("progress", stage="download", value=0)
    repo = need[0]
    with subprocess.Popen([sys.executable, "-m", "redub.engine.download",
                           json.dumps({r: FILES.get(r, []) for r in need})],
                          env=_online(), stdout=subprocess.PIPE, text=True) as p:
        for line in p.stdout:
            e = json.loads(line)
            repo = e.get("repo", repo)
            if "have" in e:
                have.append(e["have"])
                write_json(marker, have)
            if e.get("total"):
                emit("progress", stage="download", value=e["got"] / e["total"], got=e["got"], total=e["total"])
    if p.returncode:
        raise RuntimeError(f"Couldn’t download the model {repo}. Check your internet connection and try again.")


def _online():
    import os
    return {k: v for k, v in os.environ.items() if k != "HF_HUB_OFFLINE"}
