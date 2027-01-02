# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
"""What Redub does and what it needs, shown before anything is opened."""
import re
import shutil
from pathlib import Path

from gi.repository import Adw, Gtk

from ..store import DATA, OUT_DIR

STEPS = (
    ("folder-videos-symbolic", "Open Your Files",
     "A film, a podcast or other recording, or a whole folder of films or episodes."),
    ("system-users-symbolic", "Find the Voices",
     "Redub listens and works out who says each line. You can name people and fix mistakes."),
    ("audio-input-microphone-symbolic", "Dub",
     "Each line of the subtitles is spoken in a copy of that character’s own voice, in time with the picture. "
     "Music and sound effects stay."),
    ("folder-symbolic", "Watch or Listen",
     f"You get a new video with both the dub and the original audio. An audio file becomes a new M4A file. It’s saved in a “{OUT_DIR}” folder beside yours, "
     "or in Videos/Redub if you opened single files. Your own files are never changed."),
)


def graphics_card():
    """Name of the NVIDIA card, if there is one."""
    for f in Path("/proc/driver/nvidia/gpus").glob("*/information"):
        try:
            m = re.search(r"Model:\s*(.+)", f.read_text())
        except OSError:
            continue
        return m[1].strip() if m else "NVIDIA graphics card"


def row(icon, title, subtitle, css=None):
    r = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
    r.add_prefix(Gtk.Image(icon_name=icon, css_classes=[css] if css else []))
    return r


def groups():
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
    how = Adw.PreferencesGroup(title="How It Works")
    for s in STEPS:
        how.add(row(*s))
    need = Adw.PreferencesGroup(title="What You Need")
    need.add(row("media-view-subtitles-symbolic", "Subtitles in the Language You Want to Hear",
                 "Redub speaks the subtitles; it doesn’t translate. They can be inside the file or in a separate "
                 "SRT, ASS or VTT file. Picture subtitles, as on DVD and Blu-ray, don’t work."))
    card = graphics_card()
    need.add(row("object-select-symbolic" if card else "dialog-warning-symbolic", "NVIDIA Graphics Card, 8 GB Recommended",
                 f"This computer has: {card}" if card else
                 "None was found on this computer. Redub will use the processor instead, which is very slow.",
                 "success" if card else "warning"))
    ready = (DATA / "ready").exists()
    want = 5 if ready else 15
    try:
        free = shutil.disk_usage(next(p for p in (DATA, *DATA.parents) if p.exists())).free / 1e9
    except OSError:
        free = 0
    need.add(row("object-select-symbolic" if free > want else "dialog-warning-symbolic", "Disk Space",
                 ("" if ready else "About 10 GB for the speech engine and voice models, downloaded once. ")
                 + f"Each half hour of video needs about 1 GB. You have {free:.0f} GB free.",
                 "success" if free > want else "warning"))
    need.add(row("preferences-system-time-symbolic", "Some Patience",
                 "Half an hour of video takes roughly 15 to 25 minutes on a mid-range graphics card. "
                 "You can keep using the computer meanwhile."))
    need.add(row("security-high-symbolic", "Private, for Personal Use",
                 "Everything happens on this computer and nothing is uploaded. "
                 "The voice model’s licence doesn’t allow commercial use."))
    box.append(how), box.append(need)
    return box


def dialog():
    view = Adw.ToolbarView()
    view.add_top_bar(Adw.HeaderBar())
    clamp = Adw.Clamp(child=groups(), margin_start=12, margin_end=12, margin_top=12, margin_bottom=24)
    view.set_content(Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True))
    return Adw.Dialog(title="How Redub Works", child=view, content_width=560, content_height=680)
