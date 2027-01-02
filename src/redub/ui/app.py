# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import shutil
import sys
import threading
import time
from pathlib import Path

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from .. import APP_ID, __version__, langs  # noqa: E402
from ..store import (AUDIO_EXT, DATA, ENGINE, VIDEO_EXT, Project, find_videos, group_of, host_path,  # noqa: E402
                     is_audio, lock, lone_file, project_for, read_json, shares_cast, write_json)
from . import guide  # noqa: E402
from .engine import Run, engine  # noqa: E402
from .player import Player  # noqa: E402

STAGES = {"download": "Downloading voice models (first time only)",
          "separate": "Separating voices from music", "transcribe": "Listening to the dialogue",
          "voices": "Recognising who is speaking", "speak": "Speaking the new lines",
          "check": "Checking the new lines", "mix": "Mixing and saving"}
PREVIEW = 180
CSS = """
.timecode { font-feature-settings: "tnum"; }
.line-row { padding: 6px 12px; }
"""


def clock(t):
    return f"{int(t) // 60}:{int(t) % 60:02d}"


def button(icon, tip, cb, *css):
    b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER, css_classes=["flat", *css])
    b.connect("clicked", cb)
    return b


class Line(GObject.Object):
    def __init__(self, data):
        super().__init__()
        self.d = data


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Redub", default_width=1100, default_height=740,
                         width_request=400, height_request=400)
        self.project = self.current = self.run = self.loaded = None
        self.folder, self.files, self.videos = None, [], []      # what the user opened, and the videos in it
        self.info, self.sizes, self.rows, self.episodes = {}, {}, {}, {}
        self.scanning = self.elsewhere = False
        self.binding = self.settled = False
        self.preview_from = 5                   # minutes
        self.save_id = 0
        self.player = Player()
        self.toasts = Adw.ToastOverlay()
        self.root = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.toasts.set_child(self.root)
        self.set_content(self.toasts)
        self.root.add_named(self.build_setup(), "setup")
        self.root.add_named(self.build_welcome(), "welcome")
        self.root.add_named(self.build_main(), "main")
        for name, cb in (("open-files", self.choose_files), ("open-folder", self.choose_folder),
                         ("help", lambda: guide.dialog().present(self)), ("dub-all", self.dub_all), ("reanalyze", self.reanalyze),
                         ("show-output", self.show_output)):
            a = Gio.SimpleAction.new(name, None)
            a.connect("activate", lambda _a, _p, cb=cb: cb())
            self.add_action(a)
        a = Gio.SimpleAction.new("merge", GLib.VariantType.new("(ss)"))
        a.connect("activate", lambda _a, p: self.merge(*p.unpack()))
        self.add_action(a)
        GLib.timeout_add_seconds(10, self.rescan)
        self.connect("close-request", self.on_close)
        self.start()

    def start(self):
        if not (DATA / "ready").exists():
            return self.root.set_visible_child_name("setup")
        last = read_json(DATA / "settings.json", {}) or {}
        files = [Path(f) for f in last.get("files", []) if Path(f).is_file()]
        if files:
            self.open(files=files)
        elif last.get("folder") and Path(last["folder"]).is_dir():
            self.open(folder=Path(last["folder"]))
        else:
            self.root.set_visible_child_name("welcome")

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=5))

    # ---------- first run ----------
    def build_setup(self):
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        self.setup_page = Adw.StatusPage(
            icon_name="audio-input-microphone-symbolic", title="Welcome to Redub", css_classes=["compact"],
            description="Hear films and series in your language, in the actors’ own voices. To begin, Redub downloads its "
                        "speech engine, about 4 GB. Voice models, about 6 GB, follow when you dub your first video.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, halign=Gtk.Align.CENTER,
                      margin_bottom=24)
        self.setup_btn = Gtk.Button(label="Download", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        self.setup_btn.connect("clicked", self.do_setup)
        self.setup_bar = Gtk.ProgressBar(visible=False, width_request=320)
        self.setup_log = Gtk.Label(css_classes=["dim-label", "caption"], ellipsize=Pango.EllipsizeMode.END,
                                   max_width_chars=60)
        for w in (self.setup_btn, self.setup_bar, self.setup_log):
            box.append(w)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        outer.append(box), outer.append(guide.groups())
        self.setup_page.set_child(outer)
        view.set_content(self.setup_page)
        return view

    def do_setup(self, _b):
        self.setup_btn.set_visible(False)
        self.setup_bar.set_visible(True)
        pulse = GLib.timeout_add(120, lambda: self.setup_bar.pulse() or True)

        def finished(ok, run):
            GLib.source_remove(pulse)
            self.run = None
            self.setup_bar.set_visible(False)
            if ok:
                return self.start()
            self.setup_btn.set_label("Try Again")
            self.setup_btn.set_visible(True)
            self.setup_log.set_label("Setup stopped: " + (run.tail[-1] if run.tail else "unknown error"))
        self.run = Run(["bash", ENGINE / "setup.sh"], lambda e: self.setup_log.set_label(e["text"]), finished, raw=True)

    # ---------- welcome ----------
    def build_welcome(self):
        view = Adw.ToolbarView()
        view.add_top_bar(Adw.HeaderBar())
        page = Adw.StatusPage(icon_name="audio-input-microphone-symbolic", title="Dub Films and Series",
                              css_classes=["compact"],
                              description="Hear a video or recording in another language, with each character’s own voice.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        both = Adw.WrapBox(child_spacing=12, line_spacing=12, align=.5, halign=Gtk.Align.CENTER)
        both.append(Gtk.Button(label="Open Files…", css_classes=["pill", "suggested-action"], action_name="win.open-files"))
        both.append(Gtk.Button(label="Open Folder…", css_classes=["pill"], action_name="win.open-folder"))
        box.append(both), box.append(guide.groups())
        page.set_child(box)
        view.set_content(page)
        return view

    # ---------- main ----------
    def build_main(self):
        self.split = Adw.NavigationSplitView(min_sidebar_width=230, max_sidebar_width=320)
        side = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        opens = Gio.Menu()
        opens.append("Open Files…", "win.open-files")
        opens.append("Open Folder…", "win.open-folder")
        hb.pack_start(Gtk.MenuButton(icon_name="folder-open-symbolic", menu_model=opens, tooltip_text="Open"))
        menu = Gio.Menu()
        menu.append("Dub All Files", "win.dub-all")
        menu.append("Detect Voices Again", "win.reanalyze")
        menu.append("Show Dubbed Files", "win.show-output")
        more = Gio.Menu()
        more.append("How Redub Works", "win.help")
        more.append("About Redub", "app.about")
        menu.append_section(None, more)
        hb.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, primary=True, tooltip_text="Main Menu"))
        side.add_top_bar(hb)
        self.ep_list = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.ep_list.set_header_func(self.header)
        self.ep_list.connect("row-selected", self.on_episode)
        self.ep_list.connect("row-activated", lambda *_: self.split.set_show_content(True))
        side.set_content(Gtk.ScrolledWindow(child=self.ep_list, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        self.side_page = Adw.NavigationPage(title="Videos", child=side)
        self.split.set_sidebar(self.side_page)

        view = Adw.ToolbarView()
        self.stack = Adw.ViewStack(vexpand=True)
        hb = Adw.HeaderBar()
        self.switcher = Adw.ViewSwitcher(stack=self.stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        self.ep_title = Adw.WindowTitle()
        hb.set_title_widget(self.switcher)
        self.dub_btn = Gtk.Button(label="Dub Video", css_classes=["suggested-action"])
        self.dub_btn.connect("clicked", lambda _b: self.start_job("dub", [self.current.video]))
        self.from_row = Adw.SpinRow(title="Start at Minute", subtitle="Films often open without dialogue",
                                    adjustment=Gtk.Adjustment(step_increment=5, page_increment=10))
        self.from_row.connect("notify::value", self.on_preview_from)
        where = Gtk.ListBox(css_classes=["boxed-list"], selection_mode=Gtk.SelectionMode.NONE, width_request=300)
        where.append(self.from_row)
        self.prev_btn = Adw.SplitButton(label="Preview", popover=Gtk.Popover(child=where),
                                        dropdown_tooltip="Choose Where the Preview Starts")
        self.prev_btn.connect("clicked", self.preview)
        self.play_btn = button("media-playback-start-symbolic", "Play the Dubbed File",
                               lambda _b: self.launch(self.current.output()))
        hb.pack_end(self.dub_btn), hb.pack_end(self.prev_btn), hb.pack_end(self.play_btn)
        view.add_top_bar(hb)
        self.stack.add_titled_with_icon(self.build_options(), "options", "Options", "emblem-system-symbolic")
        self.found = [self.stack.add_titled_with_icon(self.build_characters(), "characters", "Characters", "system-users-symbolic"),
                      self.stack.add_titled_with_icon(self.build_lines(), "lines", "Lines", "view-list-symbolic")]
        self.state = Gtk.Stack()
        self.state.add_named(self.stack, "ready")
        self.empty = Adw.StatusPage()
        self.state.add_named(self.empty, "empty")
        self.paused = Adw.Banner(title="Redub is dubbing in the background. You can make changes when it finishes.")
        view.add_top_bar(self.paused)
        view.set_content(self.state)
        self.narrow = Adw.ViewSwitcherBar(stack=self.stack)
        view.add_bottom_bar(self.narrow)
        self.job_rev = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP)
        jb = Gtk.Box(spacing=12, margin_start=12, margin_end=12, margin_top=9, margin_bottom=9)
        v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True, valign=Gtk.Align.CENTER)
        self.job_label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self.job_bar = Gtk.ProgressBar()
        v.append(self.job_label), v.append(self.job_bar)
        jb.append(v)
        c = Gtk.Button(label="Cancel", valign=Gtk.Align.CENTER)
        c.connect("clicked", lambda _b: self.run and self.run.cancel())
        jb.append(c)
        self.job_rev.set_child(jb)
        view.add_bottom_bar(self.job_rev)
        self.content_page = Adw.NavigationPage(title="Video", child=view)
        self.split.set_content(self.content_page)
        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 820sp"))
        bp.add_setter(self.split, "collapsed", True)
        bp.add_setter(self.narrow, "reveal", True)
        bp.add_setter(hb, "title-widget", self.ep_title)
        self.add_breakpoint(bp)
        return self.split

    # ---------- options ----------
    def build_options(self):
        page = Adw.PreferencesPage()
        self.intro = Adw.PreferencesGroup()
        self.find_btn = Gtk.Button(label="Find Voices", halign=Gtk.Align.CENTER, css_classes=["pill", "suggested-action"])
        self.find_btn.connect("clicked", lambda _b: self.start_job("analyze", [self.current.video]))
        g = Adw.PreferencesGroup(title="Languages")
        self.src_row = Adw.ComboRow(title="Spoken Language", enable_search=True)
        self.track_row = Adw.ComboRow(title="Audio Track", subtitle="The one with the original voices")
        self.dst_row = Adw.ComboRow(title="Dub Into", enable_search=True)
        self.sub_row = Adw.ComboRow(title="Subtitles", subtitle="The words that will be spoken")
        for r, cb in ((self.src_row, self.on_spoken), (self.track_row, self.on_track),
                      (self.dst_row, self.on_language), (self.sub_row, self.on_subtitle)):
            if r.get_enable_search():
                r.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
            # Handlers may refill the row, so let its own update finish first.
            r.connect("notify::selected", lambda r, p, cb=cb: self.binding or GLib.idle_add(lambda: cb(r, p) and False))
            g.add(r)
        self.file_row = Adw.ButtonRow(title="Use a Subtitle File…", start_icon_name="document-open-symbolic")
        self.file_row.connect("activated", lambda _r: self.choose_subtitle())
        g.add(self.file_row)
        h = Adw.PreferencesGroup(title="File")
        self.shared_row = Adw.SwitchRow(title="Same Characters Throughout the Folder",
                                        subtitle="On for a series, so everyone keeps their voice. Off for unrelated films.")
        self.shared_row.connect("notify::active", self.on_shared)
        self.out_row = Adw.ActionRow(title="Saved As", css_classes=["property"], subtitle_selectable=True)
        h.add(self.shared_row), h.add(self.out_row)
        end = Adw.PreferencesGroup()
        end.add(self.find_btn)
        self.src_codes, self.dst_codes, self.subs = [], [], []
        for x in (self.intro, g, h, end):
            page.add(x)
        return page

    def load_options(self):
        """Show the choices for the current video. Never triggers their handlers."""
        ep, i = self.current, self.info[self.current.video]
        data, was = self.project.data, self.binding
        self.binding = True

        def fill(row, names, selected):
            row.set_model(Gtk.StringList.new(names))
            row.set_selected(selected)
        every = sorted(langs.LANGS, key=langs.name)
        track = ep.track(i)
        self.src_codes = ["", *every]
        fill(self.src_row, ["Detect Automatically", *map(langs.name, every)],
             self.src_codes.index(data["source"]) if data["source"] in self.src_codes else 0)
        self.src_row.set_subtitle("" if track["lang"] == "und" else f"The file says {langs.name(track['lang'])}")
        fill(self.track_row, [f"{k + 1}: {langs.name(a['lang']) if a['lang'] != 'und' else 'Unlabelled'}"
                              for k, a in enumerate(i["audio"])], i["audio"].index(track))
        self.track_row.set_visible(len(i["audio"]) > 1)
        have = {s["lang"] for s in i["subs"]} | set(ep.options()["subs"])
        self.dst_codes = sorted(have & set(every), key=langs.name)
        self.dst_codes += [c for c in every if c not in self.dst_codes]
        fill(self.dst_row, [langs.name(c) + ("" if c in have or "und" in have else " (no subtitles)") for c in self.dst_codes],
             self.dst_codes.index(data["target"]))
        self.subs = ep.subtitles(i)
        fill(self.sub_row, [s.get("title") or (Path(s["path"]).name if "path" in s else
                            f"{langs.name(s['lang']) if s['lang'] != 'und' else 'Unlabelled'} (track {s['index']})")
                            for s in self.subs] or ["None Found"], 0)
        self.sub_row.set_subtitle(timing_note(ep) if ep.lines_path.exists() else "The words that will be spoken")
        group = group_of(ep.video)
        self.shared_row.set_visible(not lone_file(ep.video) and sum(group_of(v) == group for v in self.videos) > 1)
        self.shared_row.set_active(shares_cast(ep.video))
        self.out_row.set_subtitle(str(host_path(ep.output().parent) / ep.output().name))
        if not self.subs:
            self.intro.set_title(f"No {langs.name(data['target'])} Subtitles")
            self.intro.set_description("Redub speaks the subtitles and doesn’t translate. "
                                       "Choose a subtitle file below, or dub into another language.")
        elif ep.lines_path.exists():
            self.intro.set_title(""), self.intro.set_description(None)
        else:
            self.intro.set_title("Ready to Find the Voices")
            self.intro.set_description("Check these choices first. Redub then listens to the file and works out who says each line. "
                                       "You can correct it before anything is dubbed.")
        self.intro.set_visible(bool(self.intro.get_title()))
        self.find_btn.set_visible(not ep.lines_path.exists() and bool(self.subs))
        self.binding = was

    def change(self, apply):
        """Apply a choice that the lines depend on. They must be found again."""
        ep = self.current
        if not ep.lines_path.exists():
            apply()
            return self.show_episode()
        dlg = Adw.AlertDialog(heading="Find the Voices Again?",
                              body="This choice changes who says what, so your corrections to this file’s lines will be lost. "
                                   "Character names are kept.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("go", "Change")
        dlg.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, r):
            if r == "go" and not self.run and not self.elsewhere:
                self.flush()
                ep.lines_path.unlink(missing_ok=True)
                apply()
            self.show_episode()
        dlg.connect("response", done)
        dlg.present(self)

    def picked(self, row, choices):
        i = row.get_selected()
        return None if self.binding or not self.current or i >= len(choices) else choices[i]

    def on_spoken(self, row, _p):
        code = self.picked(row, self.src_codes)
        if code is not None and code != self.project.data["source"]:
            self.change(lambda: (self.project.data.update(source=code), self.project.save()))

    def on_track(self, row, _p):
        a = self.picked(row, self.info[self.current.video]["audio"] if self.current else [])
        if a:
            ep = self.current
            self.change(lambda: ep.save_options({**ep.options(), "audio": a["index"]}))

    def on_language(self, row, _p):
        code = self.picked(row, self.dst_codes)
        if code and code != self.project.data["target"]:
            self.flush()                    # each language keeps its own lines
            self.project.data["target"] = code
            self.project.save()
            for v in self.rows:
                self.update_row(v)
            self.show_episode()

    def on_subtitle(self, row, _p):
        s = self.picked(row, self.subs)
        if not s:
            return
        ep, lang = self.current, self.project.data["target"]
        choice = {"index": s["index"]} if "index" in s else {"path": Path(s["path"]).name}
        if s.get("title"):
            return                          # the chosen file is already in use
        self.change(lambda: self.use_subtitle(ep, lang, choice))

    def use_subtitle(self, ep, lang, choice):
        o = ep.options()
        o["subs"][lang] = choice
        ep.save_options(o)

    def choose_subtitle(self):
        ep, lang = self.current, self.project.data["target"]
        kinds = Gtk.FileFilter(name="Subtitles", suffixes=["srt", "ass", "ssa", "vtt"])

        def done(d, res):
            try:
                src = Path(d.open_finish(res).get_path())
            except GLib.Error:
                return
            self.add_subtitle(ep, lang, src)
        Gtk.FileDialog(title=f"Choose {langs.name(lang)} Subtitles", default_filter=kinds).open(self, None, done)

    def add_subtitle(self, ep, lang, src):
        def apply():
            ep.dir.mkdir(parents=True, exist_ok=True)       # a copy: the sandbox may lose sight of the original
            name = f"chosen.{lang}{src.suffix.lower()}"
            shutil.copyfile(src, ep.dir / name)
            self.use_subtitle(ep, lang, {"file": name, "title": src.name})
        self.change(apply)

    def on_shared(self, row, _p):
        if self.binding or not self.current:
            return
        self.flush()
        group = Project(group_of(self.current.video))
        group.data["shared"] = row.get_active()
        group.save()
        self.forget_projects()
        self.show_episode()

    def forget_projects(self):
        """Read projects afresh: videos may belong to another one now."""
        self.episodes = {}
        if self.current:
            self.current = self.episode(self.current.video)
            self.project = self.current.project
        for v in self.rows:
            self.update_row(v)

    def episode(self, v):
        if v not in self.episodes:
            p = project_for(v)
            # Videos with the same characters must share one copy of them.
            p = next((e.project for e in self.episodes.values() if e.project.dir == p.dir), p)
            self.episodes[v] = p.episode(v)
        return self.episodes[v]

    def build_characters(self):
        self.char_page = Adw.PreferencesPage()
        self.char_group = None
        return self.char_page

    def build_lines(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar = Gtk.Box(spacing=6, margin_start=12, margin_end=12, margin_top=6, margin_bottom=6)
        self.search = Gtk.SearchEntry(placeholder_text="Search lines", hexpand=True)
        self.search.connect("search-changed", lambda *_: self.filter.changed(Gtk.FilterChange.DIFFERENT))
        self.review = Gtk.ToggleButton(label="Needs Review", tooltip_text="Show only lines where the speaker is uncertain or the new audio was unclear")
        self.review.connect("toggled", lambda *_: self.filter.changed(Gtk.FilterChange.DIFFERENT))
        bar.append(self.search), bar.append(self.review)
        box.append(bar)
        self.line_store = Gio.ListStore(item_type=Line)
        self.filter = Gtk.CustomFilter.new(self.line_visible)
        fac = Gtk.SignalListItemFactory()
        fac.connect("setup", self.line_setup)
        fac.connect("bind", self.line_bind)
        fac.connect("unbind", self.line_unbind)
        lv = Gtk.ListView(model=Gtk.NoSelection(model=Gtk.FilterListModel(model=self.line_store, filter=self.filter)),
                          factory=fac, show_separators=True)
        self.names = Gtk.StringList()
        box.append(Gtk.ScrolledWindow(child=lv, vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        return box

    # ---------- opening ----------
    def choose_folder(self):
        if self.run:
            return self.toast("Wait for the current job to finish, or cancel it")

        def done(d, res):
            try:
                self.open(folder=Path(d.select_folder_finish(res).get_path()))
            except GLib.Error:
                pass
        Gtk.FileDialog(title="Open a Folder of Films or Episodes").select_folder(self, None, done)

    def choose_files(self):
        if self.run:
            return self.toast("Wait for the current job to finish, or cancel it")

        def done(d, res):
            try:
                files = [Path(f.get_path()) for f in d.open_multiple_finish(res)]
            except GLib.Error:
                return
            self.open(files=files)
        kinds = Gtk.FileFilter(name="Videos and Audio", suffixes=sorted(e[1:] for e in VIDEO_EXT | AUDIO_EXT))
        Gtk.FileDialog(title="Open Videos or Audio", default_filter=kinds).open_multiple(self, None, done)

    def open(self, folder=None, files=()):
        self.flush()
        self.player.stop()
        self.folder, self.files = folder and folder.resolve(), [f.resolve() for f in files]
        self.project = self.current = self.loaded = None
        self.videos, self.info, self.sizes, self.rows, self.episodes = [], {}, {}, {}, {}
        write_json(DATA / "settings.json", {"folder": str(folder)} if folder else {"files": list(map(str, files))})
        self.side_page.set_title(folder.name if folder else "Files" if len(files) > 1 else files[0].stem)
        self.ep_list.remove_all()
        self.root.set_visible_child_name("main")
        self.show_episode()
        self.rescan()

    def rescan(self):
        """Pick up new files, and files whose copy has moved on since last look."""
        self.look_elsewhere()
        if self.scanning or not (self.folder or self.files):
            return True
        self.scanning = True
        folder, files = self.folder, self.files

        def work():                         # big or slow folders must not freeze the window
            seen = []
            for v in find_videos(folder) if folder else files:
                try:
                    st = v.stat()
                    seen.append((v, (st.st_size, st.st_mtime_ns, st.st_blocks), st.st_mtime))
                except OSError:
                    pass
            GLib.idle_add(scanned, seen)

        def scanned(seen):
            self.scanning = False
            if (folder, files) == (self.folder, self.files):
                self.on_scan(seen)
            else:
                self.rescan()               # something else was opened meanwhile
            return False
        threading.Thread(target=work, daemon=True).start()
        return True

    def on_scan(self, seen):
        changed, first = [], not self.videos
        self.videos = [v for v, _, _ in seen]
        for v, sig, mtime in seen:
            if v not in self.rows:
                self.add_row(v)
            # A file only counts as copied once it has been left alone for a while.
            settling = not (self.info.get(v) or {"ok": True})["ok"] and time.time() - mtime < 75
            if self.sizes.get(v) != sig or settling:
                self.sizes[v] = sig
                changed.append(v)
        if changed:
            engine(["probe", *map(str, changed)], self.on_probe, lambda *_: None)
        if first:
            self.ep_list.invalidate_headers()
            self.show_episode()

    def look_elsewhere(self):
        """Another window or a command may be running the engine on the same files."""
        held = None if self.run else lock()
        if held:
            held.close()
        busy = not self.run and not held
        if busy != self.elsewhere:
            self.elsewhere = busy
            if not busy:
                self.loaded = None
                self.forget_projects()
                self.show_episode()
            self.busy()
        elif busy:
            for v in self.rows:
                self.update_row(v)

    def header(self, row, before):
        """Name the subfolders when there are several."""
        here = row.video.parent
        if lone_file(row.video) or here == self.folder or (before and before.video.parent == here):
            return row.set_header(None)
        row.set_header(Gtk.Label(label=here.name, xalign=0, margin_start=12, margin_top=12, margin_bottom=6,
                                 ellipsize=Pango.EllipsizeMode.END, css_classes=["heading", "dim-label"]))

    def add_row(self, v):
        row = Gtk.ListBoxRow()
        row.video = v
        b = Gtk.Box(spacing=9, margin_top=9, margin_bottom=9)
        t = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        t.append(Gtk.Label(label=v.stem, xalign=0, ellipsize=Pango.EllipsizeMode.MIDDLE))
        row.sub = Gtk.Label(label="Checking…", xalign=0, css_classes=["caption", "dim-label"], ellipsize=Pango.EllipsizeMode.END)
        row.icon = Gtk.Image()
        t.append(row.sub), b.append(t), b.append(row.icon)
        row.set_child(b)
        self.rows[v] = row
        self.ep_list.append(row)

    def on_probe(self, e):
        v = Path(e.get("file", ""))
        if e["event"] != "probe" or v not in self.rows:
            return
        self.info[v] = e
        self.update_row(v)
        if not self.current and e["ok"]:
            self.ep_list.select_row(self.rows[v])
        elif self.current and self.current.video == v:
            self.show_episode(keep=True)

    def update_row(self, v):
        row, i = self.rows[v], self.info.get(v)
        if not i:
            return
        ep = self.episode(v)
        row.icon.set_from_icon_name(None)
        if not i["ok"]:
            row.sub.set_label("Still copying or incomplete" if i["reason"] == "incomplete" else "Can’t be read")
            row.icon.set_from_icon_name("dialog-warning-symbolic")
        elif ep.output().exists():
            row.sub.set_label("Dubbed")
            row.icon.set_from_icon_name("object-select-symbolic")
        else:
            row.sub.set_label("Voices found" if ep.lines_path.exists() else f"{round(i['duration'] / 60)} min")

    def on_episode(self, _l, row):
        if not row:
            return
        self.flush()
        self.player.stop()
        self.current = self.episode(row.video)
        self.project = self.current.project
        self.show_episode()

    def show_episode(self, keep=False):
        ep = self.current
        i = self.info.get(ep.video) if ep else None
        ready = bool(ep and i and i["ok"] and ep.lines_path.exists())
        self.content_page.set_title(ep.video.stem if ep else "Video")
        self.ep_title.set_title(ep.video.stem if ep else "")
        usable = bool(ep and i and i["ok"])
        self.dub_btn.set_label("Dub Audio" if ep and is_audio(ep.video) else "Dub Video")
        self.state.set_visible_child_name("ready" if usable else "empty")
        for w in (self.prev_btn, self.dub_btn, *self.found):
            w.set_visible(ready)
        self.switcher.set_visible(usable)
        self.play_btn.set_visible(bool(ep and ep.output().exists()))
        self.busy()
        if usable:
            if ready and (not keep or self.loaded != ep.lines_path):
                fresh = self.loaded != ep.lines_path
                self.project.reload()
                self.load_lines()
                if fresh and self.stack.get_visible_child_name() == "options" and not self.settled:
                    self.stack.set_visible_child_name("characters")
            elif not ready:
                self.loaded = None
                self.stack.set_visible_child_name("options")
            self.settled = ready
            self.load_options()
            self.load_preview()
            return
        if not ep and self.videos:
            t = ("folder-videos-symbolic", "Choose a File", "")
        elif not ep:
            t = ("folder-videos-symbolic", "Nothing Here Yet",
                 "Films and episodes in this folder and its subfolders appear here, and audio files with subtitles beside them.")
        elif not i:
            t = ("content-loading-symbolic", "Checking the File", "")
        elif i["reason"] == "incomplete":
            t = ("dialog-warning-symbolic", "This File Isn’t Complete",
                 "Parts of the file are still empty. Redub checks again when the file changes.")
        else:
            t = ("dialog-warning-symbolic", "This File Can’t Be Read", "It has no usable audio.")
        self.empty.set_icon_name(t[0]), self.empty.set_title(t[1]), self.empty.set_description(t[2])

    # ---------- characters ----------
    def load_lines(self):
        self.lines, self.loaded = self.current.lines(), self.current.lines_path
        self.char_ids = [c["id"] for c in self.project.data["characters"]]
        self.binding = True
        self.names.splice(0, self.names.get_n_items(), [c["name"] for c in self.project.data["characters"]])
        self.line_store.splice(0, self.line_store.get_n_items(), [Line(d) for d in self.lines])
        self.binding = False
        self.load_characters()

    def load_characters(self):
        if self.char_group:
            self.char_page.remove(self.char_group)
            self.char_page.remove(self.mood_group)
        self.char_group = g = Adw.PreferencesGroup(
            title="Who’s Speaking",
            description="Name each voice, and merge any that belong to the same person. A series shares its voices between all episodes.")
        self.char_page.add(g)
        count, secs = {}, {}
        for l in self.lines:
            if not l["skip"]:
                count[l["speaker"]] = count.get(l["speaker"], 0) + 1
                secs[l["speaker"]] = secs.get(l["speaker"], 0) + l["end"] - l["start"]
        chars = sorted(self.project.data["characters"], key=lambda c: -count.get(c["id"], 0))
        for c in chars:
            n = count.get(c["id"], 0)
            row = Adw.ExpanderRow(title=GLib.markup_escape_text(c["name"]),
                                  subtitle=f"{n} lines, {clock(secs.get(c['id'], 0))} speaking" if n else "Not in this file")
            av = Adw.Avatar(size=36, text=c["name"], show_initials=True)
            row.add_prefix(av)
            row.add_suffix(button("media-playback-start-symbolic", "Play Original Voice",
                                  lambda _b, c=c: self.play_ref(c)))
            name = Adw.EntryRow(title="Name", text=c["name"], show_apply_button=True)
            name.connect("apply", self.rename, c, row, av)
            row.add_row(name)
            pick = Adw.ActionRow(title="Voice Sample")
            self.describe_ref(pick, c)
            pick.add_suffix(button("media-playback-start-symbolic", "Play Sample", lambda _b, c=c: self.play_ref(c)))
            nxt = button("go-next-symbolic", "Use a Different Sample", lambda _b, c=c, p=pick: self.next_ref(c, p))
            nxt.set_sensitive(len(c["refs"]) > 1)
            pick.add_suffix(nxt)
            row.add_row(pick)
            others = [o for o in chars if o is not c]
            if others:
                menu = Gio.Menu()
                for o in others:
                    it = Gio.MenuItem.new(o["name"], None)
                    it.set_action_and_target_value("win.merge", GLib.Variant("(ss)", (c["id"], o["id"])))
                    menu.append_item(it)
                m = Adw.ActionRow(title="Same Person As", subtitle="Merges the two voices everywhere")
                m.add_suffix(Gtk.MenuButton(label="Choose…", menu_model=menu, valign=Gtk.Align.CENTER))
                row.add_row(m)
            g.add(row)
        ex = Adw.SwitchRow(title="Match the Mood of Each Line",
                           subtitle="Copies tone from the original line when it is long enough. Turn off for steadier voices.",
                           active=self.project.data["expressive"])
        ex.connect("notify::active", self.on_expressive)
        self.mood_group = Adw.PreferencesGroup()
        self.mood_group.add(ex)
        self.char_page.add(self.mood_group)

    def on_expressive(self, row, _p):
        self.project.data["expressive"] = row.get_active()
        self.project.save()

    def describe_ref(self, row, c):
        r = c["refs"][c["ref"] % len(c["refs"])]
        row.set_subtitle(GLib.markup_escape_text(
            f"{Path(r['episode']).stem} at {clock(r['start'])}, sample {c['ref'] % len(c['refs']) + 1} of {len(c['refs'])}"))

    def play_ref(self, c):
        r = c["refs"][c["ref"] % len(c["refs"])]
        self.player.play(self.project.vocals(r), r["start"], r["end"])

    def next_ref(self, c, row):
        c["ref"] = (c["ref"] + 1) % len(c["refs"])
        self.project.save()
        self.describe_ref(row, c)
        self.play_ref(c)

    def rename(self, entry, c, row, av):
        name = entry.get_text().strip()
        if not name:
            return entry.set_text(c["name"])
        c["name"] = name
        self.project.save()
        row.set_title(GLib.markup_escape_text(name))
        av.set_text(name)
        self.binding = True
        self.names.splice(self.char_ids.index(c["id"]), 1, [name])
        self.line_store.splice(0, self.line_store.get_n_items(), [Line(d) for d in self.lines])
        self.binding = False

    def merge(self, src, dst):
        a, b = self.project.character(src), self.project.character(dst)
        dlg = Adw.AlertDialog(heading=f"Merge {a['name']} into {b['name']}?",
                              body=f"Every line spoken by {a['name']} will use {b['name']}’s voice. This can’t be undone.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("merge", "Merge")
        dlg.set_response_appearance("merge", Adw.ResponseAppearance.SUGGESTED)

        def done(_d, r):
            if r == "merge" and not self.run and not self.elsewhere:
                self.flush()
                self.project.merge(src, dst)
                self.load_lines()
        dlg.connect("response", done)
        dlg.present(self)

    # ---------- lines ----------
    def line_visible(self, item):
        d, q = item.d, self.search.get_text().lower()
        if q and q not in d["text"].lower():
            return False
        return not self.review.get_active() or (not d["skip"] and (d.get("unsure") or (d.get("gen") or {}).get("match", 1) < .75))

    def line_setup(self, _f, li):
        b = Gtk.Box(spacing=6, css_classes=["line-row"])
        li.time = Gtk.Label(width_chars=6, xalign=0, css_classes=["dim-label", "caption", "timecode"])
        li.who = Gtk.DropDown(model=self.names, valign=Gtk.Align.CENTER, width_request=104)
        li.text = Gtk.Text(hexpand=True)
        li.warn = Gtk.Image(icon_name="dialog-question-symbolic", css_classes=["warning"])
        li.orig = button("audio-speakers-symbolic", "Play Original", lambda _b: self.play_line(li.d))
        li.dub = button("media-playback-start-symbolic", "Play Dubbed Line", lambda _b: self.play_dub(li.d))
        li.redo = button("view-refresh-symbolic", "Make a New Take", lambda _b: self.redo(li.d))
        li.use = Gtk.CheckButton(tooltip_text="Dub this line", valign=Gtk.Align.CENTER)
        for w in (li.use, li.time, li.who, li.text, li.warn, li.orig, li.dub, li.redo):
            b.append(w)
        li.set_child(b)
        li.set_activatable(False)

    def line_bind(self, _f, li):
        d = li.d = li.get_item().d
        li.time.set_label(clock(d["start"]))
        if d["speaker"] in self.char_ids:
            li.who.set_selected(self.char_ids.index(d["speaker"]))
        li.text.set_text(d["text"])
        li.use.set_active(not d["skip"])
        self.line_state(li)
        li.hands = [(li.who, li.who.connect("notify::selected", self.line_who, li)),
                    (li.text, li.text.connect("changed", self.line_text, li)),
                    (li.use, li.use.connect("toggled", self.line_use, li))]

    def line_unbind(self, _f, li):
        for w, h in li.hands:
            w.disconnect(h)

    def line_state(self, li):
        d, gen = li.d, li.d.get("gen")
        why = []
        if d.get("unsure"):
            why.append("The speaker is a guess")
        if gen and gen.get("match", 1) < .75:
            why.append(f"The dubbed line may be unclear. It sounded like: “{gen['heard']}”")
        li.warn.set_visible(bool(why) and not d["skip"])
        li.warn.set_tooltip_text("\n".join(why))
        li.dub.set_sensitive(bool(gen))
        for w in (li.who, li.text, li.redo):
            w.set_sensitive(not d["skip"])

    def line_who(self, drop, _p, li):
        i = drop.get_selected()
        if self.binding or i >= len(self.char_ids) or self.char_ids[i] == li.d["speaker"]:
            return
        li.d.update(speaker=self.char_ids[i], unsure=False, sim=1.0)
        self.changed(li)

    def line_text(self, w, li):
        li.d["text"] = w.get_text()
        self.changed(li)

    def line_use(self, w, li):
        li.d["skip"] = not w.get_active()
        self.changed(li)

    def changed(self, li):
        self.line_state(li)
        if self.save_id:
            GLib.source_remove(self.save_id)
        self.save_id = GLib.timeout_add(600, self.flush)

    def flush(self):
        if self.save_id:
            GLib.source_remove(self.save_id) if GLib.main_current_source() is None or \
                GLib.main_current_source().get_id() != self.save_id else None
            self.save_id = 0
            self.current.save_lines(self.lines)
            self.load_characters()
        return False

    def play_line(self, d):
        self.player.play(self.current.dir / "vocals.flac", d["start"], d["end"])

    def play_dub(self, d):
        self.player.play(self.current.dir / "tts" / f"{d['gen']['key']}.wav")

    def redo(self, d):
        self.start_job("synth", [self.current.video], extra=["--lines", d["id"], "--reroll"], then=lambda: self.play_id(d["id"]))

    def play_id(self, lid):
        d = next((l for l in self.lines if l["id"] == lid and l.get("gen")), None)
        if d:
            self.play_dub(d)

    # ---------- preview ----------
    def load_preview(self):
        """Keep the chosen start, as far as this file is long enough."""
        last = max(0, int((self.info[self.current.video]["duration"] - PREVIEW) // 60))
        was, self.binding = self.binding, True
        self.from_row.get_adjustment().set_upper(last)
        self.from_row.set_value(min(self.preview_from, last))
        self.prev_btn.set_tooltip_text(f"Dub only 3 minutes, from {clock(self.from_row.get_value() * 60)}")
        self.binding = was

    def on_preview_from(self, row, _p):
        if not self.binding and self.current:
            self.preview_from = int(row.get_value())
            self.load_preview()

    def preview(self, _b):
        self.prev_btn.get_popover().popdown()
        self.from_row.update()                  # a number still being typed
        start = int(self.from_row.get_value()) * 60
        self.start_job("dub", [self.current.video], span=(start, start + PREVIEW))

    # ---------- jobs ----------
    def start_job(self, command, videos, span=None, extra=(), then=None):
        if self.run:
            return self.toast("Another job is still running")
        self.look_elsewhere()
        if self.elsewhere:
            return self.toast("Redub is already dubbing in the background")
        self.flush()
        self.player.stop()
        self.project.save()
        self.errors, self.output, self.step = [], None, (0, len(videos))
        args = [command, *map(str, videos), *extra] + (["--range", *map(str, span)] if span else [])

        def event(e):
            if e["event"] == "started":
                self.step = (self.step[0] + 1, self.step[1])
                self.job_label.set_label("Getting ready…")
                self.job_bar.set_fraction(0)
            elif e["event"] == "progress":
                of = f"File {self.step[0]} of {self.step[1]}: " if self.step[1] > 1 else ""
                size = f": {GLib.format_size(e['got'])} of {GLib.format_size(e['total'])}" if e.get("total") else ""
                self.job_label.set_label(of + STAGES[e["stage"]] + size)
                self.job_bar.set_fraction(e["value"])
            elif e["event"] == "error":
                self.errors.append(e["text"])
            elif e["event"] == "done":
                self.output = e.get("output")
                self.update_row(Path(e["file"]))

        def finished(ok, run):
            self.run = None
            self.job_rev.set_reveal_child(False)
            self.loaded = None
            self.forget_projects()
            self.show_episode()
            if run.cancelled:
                for v in videos:
                    ep = self.episode(v)
                    for d in {ep.output().parent, ep.dir}:
                        for f in d.glob(f".{glob_escape(v.stem)}*.part.*") if d.is_dir() else ():
                            f.unlink()
                self.toast("Cancelled. Finished steps are kept")
            elif self.errors or not ok:
                text = "\n\n".join(self.errors) or "\n".join(run.tail[-6:]) or "The engine stopped unexpectedly."
                dlg = Adw.AlertDialog(heading="Something Went Wrong", body=text)
                dlg.add_response("ok", "Close")
                dlg.present(self)
            else:
                if self.output and len(videos) == 1:
                    t = Adw.Toast(title="Preview ready" if span else "Dubbing finished", button_label="Play", timeout=0)
                    out = self.output
                    t.connect("button-clicked", lambda _t: self.launch(out))
                    self.toasts.add_toast(t)
                elif self.output:
                    self.toast("All files dubbed")
                if not self.is_active() and command != "synth":
                    n = Gio.Notification.new("Voices found" if command == "analyze" else "Dubbing finished")
                    self.get_application().send_notification("job", n)
                if then:
                    then()
        self.job_label.set_label("Getting ready…")
        self.job_bar.set_fraction(0)
        self.job_rev.set_reveal_child(True)
        self.run = engine(args, event, finished)
        self.busy()

    def busy(self):
        idle = self.run is None and not self.elsewhere
        self.paused.set_revealed(self.elsewhere)
        for w in (self.stack, self.dub_btn, self.prev_btn, self.find_btn):
            w.set_sensitive(idle)

    def dub_all(self):
        ok = [v for v in self.videos if (self.info.get(v) or {}).get("ok")]
        vids = [v for v in ok if self.episode(v).subtitles(self.info[v])]
        todo = [v for v in vids if not self.episode(v).output().exists()]
        if not vids:
            return self.toast("None of these files has subtitles to speak yet")
        what = f"{len(todo)} of {len(ok)} files will be dubbed, one after another." if todo else \
            "Every file is dubbed already. Dubbing again only speaks the lines you changed."
        if len(ok) > len(vids):
            what += f" {len(ok) - len(vids)} without subtitles in the chosen language will be left out."
        dlg = Adw.AlertDialog(heading="Dub All Files?", body=what + " This can take hours; you can cancel and continue later.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("go", "Dub")
        dlg.set_response_appearance("go", Adw.ResponseAppearance.SUGGESTED)
        dlg.connect("response", lambda _d, r: r == "go" and self.start_job("dub", todo or vids))
        dlg.present(self)

    def reanalyze(self):
        if not self.current or self.run or self.elsewhere or not self.current.lines_path.exists():
            return
        dlg = Adw.AlertDialog(heading="Detect Voices Again?",
                              body="Your corrections to this file’s lines will be lost. Character names are kept.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("go", "Detect Again")
        dlg.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)

        def done(_d, r):
            if r == "go":
                self.flush()
                self.current.lines_path.unlink()
                self.start_job("analyze", [self.current.video])
        dlg.connect("response", done)
        dlg.present(self)

    def launch(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self, None, None)

    def show_output(self):
        d = self.current and self.current.output().parent
        if d and d.is_dir():
            self.launch(d)
        else:
            self.toast("Nothing has been dubbed yet")

    def on_close(self, *_):
        self.flush()
        if self.run:
            self.run.cancel()
        return False


def timing_note(ep):
    t = ep.timing()
    if not t:
        return "Not yet matched to the speech. Choose Detect Voices Again in the main menu"
    if t["moved"] is None:
        return "Couldn’t be matched to the speech with certainty, so their timing was kept. Are they for this version?"
    return f"Matched to the speech, moved by up to {t['moved']:.1f} s" if t["moved"] else "In time with the speech"


def glob_escape(s):
    import glob
    return glob.escape(s)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        a = Gio.SimpleAction.new("about", None)
        a.connect("activate", self.about)
        self.add_action(a)
        q = Gio.SimpleAction.new("quit", None)
        q.connect("activate", lambda *_: self.win and self.win.close())
        self.add_action(q)
        self.set_accels_for_action("app.quit", ["<Control>q"])
        self.set_accels_for_action("win.open-files", ["<Control>o"])
        self.set_accels_for_action("win.help", ["F1"])
        self.win = None

    def do_activate(self):
        if not self.win:
            p = Gtk.CssProvider()
            p.load_from_string(CSS)
            Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), p, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self.win = Window(self)
        self.win.present()

    def about(self, *_):
        Adw.AboutDialog(application_name="Redub", application_icon=APP_ID, version=__version__,
                        license_type=Gtk.License.GPL_3_0, developer_name="The Redub contributors",
                        website="https://github.com/fastrizwaan/redub", issue_url="https://github.com/fastrizwaan/redub/issues",
                        comments="Dubs video and audio into another language with each character’s own voice. "
                                 "The OmniVoice voice model is downloaded separately and licensed for non-commercial use.").present(self.win)


def main():
    return App().run(sys.argv)
