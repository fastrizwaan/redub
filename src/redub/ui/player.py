# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import gi
gi.require_version("Gst", "1.0")
from gi.repository import GLib, Gst  # noqa: E402

Gst.init(None)


class Player:
    """Plays a slice of an audio file; starting another stops the first."""

    def __init__(self):
        self.bin = Gst.ElementFactory.make("playbin3") or Gst.ElementFactory.make("playbin")
        bus = self.bin.get_bus()
        bus.add_signal_watch()
        bus.connect("message", self._message)
        self.span = None
        self.timer = 0

    def play(self, path, start=0.0, end=None):
        self.stop()
        self.span = (start, end)
        self.bin.set_property("uri", GLib.filename_to_uri(str(path), None))
        self.bin.set_state(Gst.State.PAUSED)

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self.bin.set_state(Gst.State.NULL)
        self.span = None

    def _message(self, _bus, msg):
        if msg.type == Gst.MessageType.ASYNC_DONE and self.span:
            (a, b), self.span = self.span, None
            if a or b:
                self.bin.seek_simple(Gst.Format.TIME, Gst.SeekFlags.FLUSH | Gst.SeekFlags.ACCURATE, int(a * Gst.SECOND))
            self.bin.set_state(Gst.State.PLAYING)
            if b:
                self.timer = GLib.timeout_add(int((b - a) * 1000) + 120, self._end)
        elif msg.type in (Gst.MessageType.EOS, Gst.MessageType.ERROR):
            self.stop()

    def _end(self):
        self.timer = 0
        self.stop()
        return False
