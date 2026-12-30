# Redub

A GNOME app that dubs films and series into another language, giving each
character a copy of their own voice. Everything runs on your own computer. An NVIDIA GPU with 8 GB of memory is recommended.

## Install

Redub is built as a Flatpak. You need `flatpak` and `flatpak-builder`; the script
installs the GNOME 51 runtime and SDK from Flathub if they are missing.

    git clone https://github.com/fastrizwaan/redub.git
    cd redub
    ./build_bundle.sh --install
    flatpak run io.github.fastrizwaan.Redub

This also writes `dist/redub.flatpak`, a single file to share. Leave out
`--install` to only make that file.

The Flatpak holds only the app. On first run it downloads the speech engine
(PyTorch and friends), then each model when first needed: about 10 GB in all,
kept in `~/.var/app/io.github.fastrizwaan.Redub/data/redub`.

Without Flatpak: `meson setup _build/host --prefix ~/.local && meson install -C _build/host`.
From the source tree: `PYTHONPATH=src python3 -m redub`.

## How it works

1. **Separate** voices from music and effects (Demucs).
2. **Transcribe** the original dialogue with word timings (Whisper; ivrit.ai's model for Hebrew).
3. **Assign** each subtitle line to a voice (WeSpeaker embeddings, clustered; voices carry over between episodes).
4. **Speak** each line in the target language with that voice (OmniVoice), fitted to the original timing. Characters may overlap by up to 0.8 s when a line would otherwise be late.
5. **Check** each line by listening back, and retry garbled ones.
6. **Mix** over the original background and add it as the default audio track. The original audio and subtitles are kept.

Open single videos, or a folder of films or episodes (subfolders included).
Files named like episodes (`S01E02`, `1x02`, `Episode 2`) share one set of
characters per series; other videos each get their own. **Options** can change that,
as well as the spoken language, the language to dub into and the subtitles.

The target text comes from the video's subtitle tracks, `Film.srt` /
`Film.en.srt` beside it (also ASS and VTT), or a file you choose. There is no machine translation: a language without
subtitles can't be dubbed into.

Dubbed files go to `Dubbed/` beside the video. The Flatpak can't write beside a video
opened as a single file, so those go to `Videos/Redub`. Source files are never changed.
Working files take about 0.5 GB per half hour, in the app's data folder.
The engine runs at low priority and uses a quarter of the processor's threads.

## Layout

    src/redub/          app package: project storage, subtitle parsing
    src/redub/ui/       GTK 4 / libadwaita interface (system Python)
    src/redub/engine/   speech pipeline (separate process, private Python environment)
    data/               desktop entry, icon, AppStream metadata
    build-aux/flatpak/  Flatpak manifest
    build_bundle.sh     builds the Flatpak
    .github/workflows/  tests, and the Flatpak for each release
    tests/              unit tests; run with `meson test -C _build/host`

To use another voice model, replace the `Voice` class in `src/redub/engine/synth.py`.

## Licence

Redub is free software: GPL-3.0-or-later, see [LICENSE](LICENSE). The models are
not part of Redub and have their own terms. In particular, OmniVoice's weights
are CC-BY-NC (non-commercial).

Only dub voices you have the right to use, and don't pass a dub off as the
actor's own performance.

[Report an issue](https://github.com/fastrizwaan/redub/issues)
