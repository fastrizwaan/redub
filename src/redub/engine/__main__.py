# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Engine process. Events are JSON lines on the original stdout; everything a
library prints goes to stderr."""
import argparse
import json
import os
import subprocess
import sys
import traceback


def main():
    events = os.fdopen(os.dup(1), "w", buffering=1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    # The graphics card does the heavy work. Leave the processor to the desktop.
    os.environ.setdefault("OMP_NUM_THREADS", str(max(2, (os.cpu_count() or 4) // 4)))
    from . import models
    os.environ.update(models.OFFLINE)

    def emit(kind, **kw):
        events.write(json.dumps({"event": kind, **kw}, ensure_ascii=False) + "\n")

    ap = argparse.ArgumentParser(prog="redub.engine")
    ap.add_argument("command", choices=["probe", "analyze", "synth", "render", "dub"])
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--lines", help="comma-separated line ids")
    ap.add_argument("--range", nargs=2, type=float, metavar=("FROM", "TO"))
    ap.add_argument("--reroll", action="store_true", help="make a different take")
    a = ap.parse_args()

    from pathlib import Path

    from ..store import lock, project_for
    from . import media
    if a.command == "probe":
        for v in a.videos:
            try:
                emit("probe", **media.probe(v))
            except OSError as e:
                emit("probe", file=v, ok=False, reason=str(e))
        return 0
    code = 0
    if "REDUB_LOCKED" not in os.environ:
        held = lock()                          # released when this process ends
        if not held:
            emit("error", text="Redub is already working on another video. Wait for it to finish, then try again.")
            return 1
        os.environ["REDUB_LOCKED"] = "1"
        os.nice(10)
    if len(a.videos) > 1:
        # One process per episode: the only sure way to give back all GPU memory.
        rest = [x for x in sys.argv[2:] if x not in a.videos]
        for v in a.videos:
            r = subprocess.run([sys.executable, "-m", "redub.engine", a.command, v, *rest], stdout=events)
            if r.returncode not in (0, 1):     # it died before it could report
                emit("error", file=v, text=f"{Path(v).name}: the engine stopped unexpectedly ({r.returncode}).")
            code |= r.returncode != 0
        return int(code)
    for v in a.videos:
        v = Path(v).resolve()
        ep = project_for(v).episode(v)
        tell = lambda kind, **kw: emit(kind, file=str(v), **kw)
        try:
            tell("started")
            result = {}
            if a.command in ("analyze", "dub"):
                from .analyze import analyze
                analyze(ep, tell)
            if a.command in ("synth", "dub"):
                from .synth import synth
                synth(ep, tell, set(a.lines.split(",")) if a.lines else None, a.range, a.reroll)
            if a.command in ("render", "dub"):
                from .render import render
                result["output"] = str(render(ep, tell, a.range))
            tell("done", command=a.command, **result)
        except Exception as e:
            traceback.print_exc()
            text = str(e) or type(e).__name__
            if "out of memory" in text.lower():
                text = "The graphics card ran out of memory. Close games and other heavy apps, then try again."
            tell("error", text=text if text.startswith(v.name) else f"{v.name}: {text}")
            code = 1
    return code


sys.exit(main())
