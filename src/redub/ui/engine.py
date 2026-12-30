# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs the engine as a child process and turns its events into callbacks."""
import json
import os
import signal
from pathlib import Path

from gi.repository import Gio, GLib

from ..store import DATA, VENV

ROOT = Path(__file__).resolve().parents[2]      # the folder holding the redub package


class Run:
    def __init__(self, argv, on_event, on_exit, raw=False):
        self.on_event, self.on_exit, self.raw = on_event, on_exit, raw
        self.cancelled = False
        self.tail = []
        launcher = Gio.SubprocessLauncher.new(
            Gio.SubprocessFlags.STDOUT_PIPE | (Gio.SubprocessFlags.STDERR_MERGE if raw
                                               else Gio.SubprocessFlags.STDERR_PIPE))
        launcher.setenv("PYTHONPATH", str(ROOT), True)
        launcher.setenv("PYTHONUNBUFFERED", "1", True)
        if os.path.exists("/.flatpak-info"):       # keep models out of the disposable cache
            launcher.setenv("HF_HOME", str(DATA / "models"), True)
            launcher.setenv("TORCH_HOME", str(DATA / "models/torch"), True)
        # setsid: cancelling must also stop the engine's ffmpeg children.
        self.proc = launcher.spawnv(["setsid", *map(str, argv)])
        self.pid = int(self.proc.get_identifier())
        self._read(self.proc.get_stdout_pipe(), self._line)
        if not raw:
            self._read(self.proc.get_stderr_pipe(), self._err)
        self.proc.wait_async(None, self._exited)

    def _read(self, stream, handler):
        pending = b""

        def got(s, res):
            nonlocal pending
            try:
                data = s.read_bytes_finish(res).get_data()
            except GLib.Error:
                data = None
            *lines, pending = (pending + (data or b"")).split(b"\n")
            if not data and pending:
                lines.append(pending)
            for line in lines:
                handler(line.decode(errors="replace"))
            if data:
                s.read_bytes_async(65536, GLib.PRIORITY_DEFAULT, None, got)
        stream.read_bytes_async(65536, GLib.PRIORITY_DEFAULT, None, got)

    def _line(self, text):
        if self.raw:
            self._err(text)
            self.on_event({"event": "log", "text": text})
            return
        try:
            self.on_event(json.loads(text))
        except ValueError:
            pass

    def _err(self, text):
        self.tail = (self.tail + [text])[-40:]

    def _exited(self, proc, res):
        proc.wait_finish(res)
        ok = proc.get_if_exited() and proc.get_exit_status() == 0
        GLib.idle_add(lambda: self.on_exit(ok, self) and False)

    def cancel(self):
        self.cancelled = True
        try:
            os.killpg(self.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def engine(args, on_event, on_exit):
    return Run([VENV / "bin/python", "-m", "redub.engine", *args], on_event, on_exit)
