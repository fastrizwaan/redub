# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from redub import store
from redub.store import Project, find_videos, lone_file, project_for

INFO = {"audio": [{"index": 1, "lang": "eng"}, {"index": 2, "lang": "heb"}],
        "subs": [{"index": 3, "lang": "eng"}, {"index": 4, "lang": "eng"}, {"index": 5, "lang": "und"}]}


class Store(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name).resolve()
        for name, value in {"DATA": self.root / "data", "videos_dir": lambda: self.root / "Videos/Redub"}.items():
            p = mock.patch.object(store, name, value)
            p.start()
            self.addCleanup(p.stop)

    def file(self, name):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()
        return p

    def test_series_identity_is_the_folder(self):
        """Projects made before single files were supported must still be found."""
        v = self.file("Show season 1/Show S01E01.mp4")
        self.assertEqual(project_for(v).dir, Project(v.parent).dir)
        self.assertEqual(project_for(v).episode(v).key, "Show S01E01")

    def test_films_do_not_share_a_cast(self):
        a, b = self.file("Films/Blade 2 (2002) 1080p x264.mkv"), self.file("Films/Heat (1995).mkv")
        self.assertNotEqual(project_for(a).dir, project_for(b).dir)

    def test_user_decides_who_shares(self):
        a, b = self.file("F/Part One.mkv"), self.file("F/Part Two.mkv")
        p = Project(a.parent)
        p.data["shared"] = True
        p.save()
        self.assertEqual(project_for(a).dir, project_for(b).dir)

    def test_seasons_share_a_cast_but_not_files(self):
        a, b = self.file("Show/Season 1/Episode 1.mkv"), self.file("Show/Season 2/Episode 1.mkv")
        self.assertEqual(project_for(a).dir, project_for(b).dir)
        self.assertNotEqual(project_for(a).episode(a).dir, project_for(b).episode(b).dir)
        e = project_for(b).episode(b)
        self.assertEqual(e.project.vocals({"episode": e.name}), e.dir / "vocals.flac")

    def test_episode_names(self):
        for yes in ("Show S01E02", "show_s1e2", "Show 1x02", "Episode 7", "Show - Ep. 12", "Show E05"):
            self.assertTrue(store.EPISODIC.search(yes), yes)
        for no in ("Heat (1995)", "Movie 1920x1080", "Film x264", "Apollo 13", "Tape 3"):
            self.assertFalse(store.EPISODIC.search(no), no)

    def test_scan(self):
        want = [self.file("m/E2.mp4"), self.file("m/E10.mp4"), self.file("m/a sub/x.mkv")]
        self.file("m/Dubbed/E2.eng.mp4"), self.file("m/.hidden/a.mp4"), self.file("m/.a.mp4"), self.file("m/a.srt")
        self.file("Videos/Redub/x.eng.mkv")
        self.assertEqual(find_videos(self.root / "m"), want)
        self.assertEqual(find_videos(self.root / "Videos"), [])

    def test_scan_audio(self):
        """Audio is listed only with subtitles, and not as a video's soundtrack."""
        want = [self.file("m/Talk.en.mp3"), self.file("m/Talk 2.flac")]
        self.file("m/Talk.en.srt"), self.file("m/Talk 2.eng.vtt"), self.file("m/Song.mp3"), self.file("m/Talk 22.mp3")
        film = self.file("m/Film.mkv")
        self.file("m/Film.ac3"), self.file("m/Film.m4a"), self.file("m/Film.srt")
        self.assertEqual(find_videos(self.root / "m"), sorted([film, *want], key=store.natural))

    def test_audio(self):
        a, v = self.file("m/Show S01E01.mp3"), self.file("m/Show S01E01.mp4")
        ea, ev = project_for(a).episode(a), project_for(v).episode(v)
        self.assertEqual(ea.output(), a.parent / "Dubbed/Show S01E01.eng.m4a")
        self.assertNotEqual(ea.dir, ev.dir)
        self.assertEqual(ea.project.vocals({"episode": ea.name}), ea.dir / "vocals.flac")

    def test_output(self):
        v = self.file("m/Film.avi")
        ep = project_for(v).episode(v)
        self.assertEqual(ep.output(), v.parent / "Dubbed/Film.eng.mkv")
        with mock.patch.object(store, "lone_file", lambda _: True):
            self.assertEqual(ep.output(), self.root / "Videos/Redub/Film.eng.mkv")

    def test_lone_file(self):
        self.assertTrue(lone_file("/run/flatpak/doc/abc/Film.mkv"))
        self.assertTrue(lone_file("/run/user/1000/doc/abc/Film.mkv"))
        self.assertFalse(lone_file("/run/flatpak/doc/abc/Show/E1.mkv"))
        self.assertFalse(lone_file("/home/me/Film.mkv"))

    def test_choices(self):
        v = self.file("m/Film.mkv")
        ep = project_for(v).episode(v)
        self.assertEqual([s["index"] for s in ep.subtitles(INFO)], [3, 4, 5])
        ep.save_options({"subs": {"eng": {"index": 4}}, "audio": 2})
        self.assertEqual(ep.subtitles(INFO)[0]["index"], 4)
        self.assertEqual(ep.track(INFO)["index"], 2)
        ep.save_options({"subs": {"eng": {"file": "chosen.eng.srt", "title": "mine.srt"}}})
        self.assertEqual(ep.subtitles(INFO)[0]["index"], 3)       # the copy is missing
        (ep.dir / "chosen.eng.srt").touch()
        self.assertEqual(ep.subtitles(INFO)[0]["title"], "mine.srt")

    def test_finding_voices_again(self):
        p = Project(self.file("m/Film.mkv"))
        mine, other = {"episode": "Film.mkv"}, {"episode": "Two.mkv"}
        for name, kw in (("Voice 1", {"refs": [mine]}), ("Anna", {"refs": [mine]}), ("Voice 3", {"refs": [mine, other]}),
                         ("Voice 4", {"refs": [mine], "ref": 1}), ("Voice 5", {"refs": [mine]})):
            p.new_character(name, **kw)
        store.write_json(p.dir / "episodes/Two/lines.eng.json", [{"speaker": "c5"}])
        p.forget_found("Film.mkv")
        self.assertEqual([c["name"] for c in p.data["characters"]], ["Anna", "Voice 3", "Voice 4", "Voice 5"])

    def test_one_engine_at_a_time(self):
        held = store.lock()
        self.assertIsNone(store.lock())
        held.close()
        store.lock().close()


if __name__ == "__main__":
    unittest.main()
