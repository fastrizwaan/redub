# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import unittest
from redub.cues import parse_srt, split_speakers, ends_sentence, clean


class Cues(unittest.TestCase):
    def test_midline_and_newline_dashes(self):
        self.assertEqual(split_speakers("Rhodes. -Rhodes.\n-Eitan..."), ["Rhodes.", "Rhodes.", "Eitan..."])
        self.assertEqual(split_speakers("Move!\n-Bro... She's dying for a ring."),
                         ["Move!", "Bro... She's dying for a ring."])

    def test_not_speaker_dashes(self):
        for t in ("It's a drive-in place", "Well - maybe", "Wait -- what?", "It was -5 degrees. -5!"):
            self.assertEqual(len(split_speakers(t)), 1, t)

    def test_sounds_removed(self):
        self.assertEqual(split_speakers("[door slams]\n- (sighs) Hello."), ["Hello."])
        self.assertEqual(split_speakers("♪ la la la ♪"), [])

    def test_srt(self):
        c = parse_srt('1\r\n00:00:00,800 --> 00:00:04,960\r\n<font size="36">If you and I\r\nwere...</font>\r\n\r\n')
        self.assertEqual(c, [{"start": .8, "end": 4.96, "text": "If you and I\nwere..."}])

    def test_sentence(self):
        self.assertTrue(ends_sentence('He said "go."'))
        self.assertFalse(ends_sentence("that Amos chose"))


if __name__ == "__main__":
    unittest.main()
