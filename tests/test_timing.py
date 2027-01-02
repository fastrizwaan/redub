# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

try:
    import numpy as np
    from redub.engine.analyze import build_utterances, join_groups, merge_sentences, partition
    from redub.engine.render import captions, place
    from redub.engine.synth import fit, pace, similarity, slot, spoken
except ImportError as e:
    raise unittest.SkipTest(f"engine environment not available: {e}")


class Timing(unittest.TestCase):
    def test_similar_voices_in_conversation_stay_apart(self):
        def groups(similarity, turns):
            a, b = np.array([1, 0]), np.array([similarity, (1 - similarity ** 2) ** .5])
            utts = [{"start": 3. * k, "end": 3. * k + 2, "emb": b if k % 2 and k < turns else a} for k in range(40)]
            utts += [{"start": 500. + 9 * k, "end": 502. + 9 * k, "emb": b} for k in range(20)]
            return len(join_groups([(1, [u for u in utts if u["emb"] is e]) for e in (a, b)], utts))
        self.assertEqual(groups(.66, 40), 2)        # two people talking
        self.assertEqual(groups(.66, 4), 1)         # one person, now and then mistaken
        self.assertEqual(groups(.85, 40), 1)        # the same voice beyond doubt

    def test_subtitle_late_or_gone_early(self):
        words = [[1, 1.4, "Gone."], [1.45, 1.9, "Since"], [1.9, 2.4, "childhood"], [2.4, 3, "I"], [3, 3.5, "dreamed"],
                 [3.5, 4, "on."], [4.05, 4.4, "What?"]]
        cue = {"start": 2.8, "end": 3.3, "text": "I have dreamed on."}
        u, = build_utterances([cue], words, np.ones(16000 * 5, np.float32))
        self.assertEqual((u["start"], u["end"], u["source"]), (1.45, 4, "Since childhood I dreamed on."))

    def test_captions(self):
        l = {"text": "Hello.", "gen": {"dur": 2.0}}
        self.assertEqual(captions([(3661.5, l)]), "1\n01:01:01,500 --> 01:01:03,500\nHello.\n")
        self.assertIn("00:00:00,000 --> 00:00:01,000", captions([(299, l), (700, l)], 300, 480))
        self.assertNotIn("2\n", captions([(299, l), (700, l)], 300, 480))
        self.assertEqual(captions([(0, {"text": "word " * 30, "gen": {"dur": 6.0}})]).count("-->"), 2)

    def test_split_prefers_the_pause(self):
        ws = [[0, .4, "a"], [.45, .9, "b"], [1.6, 2, "c"], [2.05, 2.5, "d"]]
        (a, b) = partition(ws, ["one two", "three four"], {"start": 0, "end": 3})
        self.assertEqual((a[1], b[0]), (.9, 1.6))

    def test_split_without_words_covers_cue(self):
        p = partition([], ["aa", "aa"], {"start": 1, "end": 3})
        self.assertEqual([x[:2] for x in p], [(1, 2), (2, 3)])

    def test_every_part_gets_time(self):
        ws = [[0, .2, "a"], [.2, .4, "b"], [.4, .6, "c"]]
        p = partition(ws, ["a very long first part", "b", "c"], {"start": 0, "end": 1})
        self.assertEqual(len(p), 3)
        self.assertTrue(all(b > a for a, b, _ in p))

    def test_fit(self):
        self.assertAlmostEqual(fit(1.0, 5.0, 9.0, 15), 1 / .88)     # short text isn't dragged out
        self.assertEqual(fit(3.0, 2.0, 4.0, 45), 3.0)                # uses the pause after the line
        self.assertAlmostEqual(fit(3.9, 2.0, 2.0, 90), 3.0)      # hurried, within limits
        self.assertLess(pace(6.0, len("Alright, see you.")), 1.8)   # a slow sample can't drawl

    def starts(self, *lines):
        return [round(t, 2) for t, _ in place([{"start": a, "skip": False, "speaker": who, "gen": {"dur": d}}
                                               for who, a, d in lines])]

    def test_nobody_talks_over_themselves(self):
        self.assertEqual(self.starts(("a", 0, 2), ("a", 1, 1), ("a", 8, 1)), [0, 2.03, 8])

    def test_small_delays_are_not_overlapped(self):
        self.assertEqual(self.starts(("a", 0, 2), ("b", 1.8, 2)), [0, 2.03])

    def test_others_may_come_in_early(self):
        self.assertEqual(self.starts(("a", 0, 4), ("b", 1, 4)), [0, 3.23])       # at most 0.8 s
        self.assertEqual(self.starts(("a", 0, 4), ("b", 3, 4)), [0, 3.3])        # no more than needed

    def test_never_three_at_once(self):
        t = self.starts(("a", 0, 4), ("b", 1, .5), ("c", 1, 4), ("d", 1, 4))
        spans = list(zip(t, (4, .5, 4, 4)))
        for x in t:
            self.assertLessEqual(sum(a <= x < a + d for a, d in spans), 2)

    def test_slot_ignores_skipped(self):
        ls = [{"start": 0, "skip": False}, {"start": 1, "skip": True}, {"start": 4, "skip": False}]
        self.assertAlmostEqual(slot(ls, 0, 9), 3.95)

    def test_merge_only_same_speaker(self):
        u = lambda i, sp, t, a, b: {"cue": i, "parts": 1, "skip": False, "speaker": sp, "text": t, "start": a,
                                    "end": b, "cue_end": b, "source": "x", "sim": .7, "unsure": False, "level": -20}
        m = merge_sentences([u(0, "a", "that Amos", 0, 1), u(1, "a", "chose.", 1.1, 2), u(2, "a", "New", 2.1, 3),
                             u(3, "b", "one", 3.1, 4)])
        self.assertEqual([x["text"] for x in m], ["that Amos chose.", "New", "one"])

    def test_episodes_do_not_share_timings(self):
        audio = np.ones(16000 * 100, np.float32) * .1
        for shift in (0, 50, 20):
            cues = [{"start": shift + i * 2, "end": shift + i * 2 + 1.5, "text": f"Line {i}."} for i in range(10)]
            words = [[c["start"] + .2, c["end"] - .2, f"w{i}"] for i, c in enumerate(cues)]
            self.assertEqual([u["source"] for u in build_utterances(cues, words, audio)], [w[2] for w in words])
            del cues

    def test_spoken_numbers(self):
        self.assertEqual(spoken("You have until 8:00.", "en"), "You have until eight o'clock.")
        self.assertEqual(spoken("Call 054-0316365.", "en"), "Call zero five four, zero three one six three six five.")
        self.assertEqual(spoken("It costs $700.", "en"), "It costs $700.")
        self.assertEqual(spoken("In 9th grade", "en"), "In 9th grade")

    def test_similarity(self):
        self.assertGreater(similarity("Shut up!", "shut up"), .99)
        self.assertLess(similarity("banana", "Shut up"), .5)


if __name__ == "__main__":
    unittest.main()
