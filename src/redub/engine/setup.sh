#!/bin/bash
# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
# Builds the engine's private Python environment. Safe to run again.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
root="${REDUB_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/redub}"
venv="$root/venv"
mkdir -p "$root"
export UV_HTTP_TIMEOUT=900 UV_CONCURRENT_DOWNLOADS=4 UV_PYTHON_INSTALL_DIR="$root/python"
echo "Preparing Python…"
# The Flatpak ships uv; elsewhere, get a private copy.
if ! uv="$(command -v uv)"; then
  uv="$root/uv/bin/uv"
  [ -x "$uv" ] || { python3 -m venv "$root/uv"; "$root/uv/bin/python" -m pip -q install uv; }
fi
[ -x "$venv/bin/python" ] || "$uv" venv --managed-python --python 3.12 "$venv"
echo "Downloading the speech engine (about 4 GB)…"
for try in 1 2 3; do
  "$uv" pip install --index-strategy unsafe-best-match --python "$venv/bin/python" -r "$here/requirements.txt" && break
  [ "$try" = 3 ] && exit 1
  echo "The connection dropped; carrying on where it stopped…"
done
"$venv/bin/python" -c "import torch, omnivoice, demucs, faster_whisper"
touch "$root/ready"
echo "Done"
