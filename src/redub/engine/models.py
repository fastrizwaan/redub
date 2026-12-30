# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Fetches models once, in a child process. The engine itself stays offline, so
nothing is looked up, and no code is loaded, from the network while it works."""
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
    for i, repo in enumerate(need):
        emit("progress", stage="download", value=i / len(need))
        code = ("import sys, huggingface_hub as h; "
                "h.snapshot_download(sys.argv[1], allow_patterns=sys.argv[2:] or None)")
        r = subprocess.run([sys.executable, "-c", code, repo, *FILES.get(repo, [])], env=_online(),
                           stderr=subprocess.PIPE, text=True)
        if r.returncode:
            sys.stderr.write(r.stderr)
            raise RuntimeError(f"Couldn’t download the model {repo}. Check your internet connection and try again.")
        have.append(repo)
        write_json(marker, have)


def _online():
    import os
    return {k: v for k, v in os.environ.items() if k != "HF_HUB_OFFLINE"}
