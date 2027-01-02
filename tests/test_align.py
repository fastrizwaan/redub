# SPDX-FileCopyrightText: 2026 The Redub contributors
# SPDX-License-Identifier: GPL-3.0-or-later
import random
import unittest

try:
    from redub.engine.align import fit
except ImportError as e:
    raise unittest.SkipTest(f"numpy not available: {e}")


def talk(seed, n=300):
    """Cues with irregular lengths and pauses, and the words spoken in them."""
    r, t, cues, words = random.Random(seed), 20.0, [], []
    for _ in range(n):
        d = r.uniform(.8, 4)
        cues.append({"start": t, "end": t + d, "text": "Some words"})
        words += [[t + d * k / 4, t + d * (k + 1) / 4, "w"] for k in range(4)]
        t += d + r.choice([.1, .4, 1.5, 6]) * r.uniform(.7, 1.3)
    return cues, words, t + 20


class Align(unittest.TestCase):
    def off(self, got, want):
        return sorted(abs(a["start"] - b["start"]) for a, b in zip(got, want))

    def test_good_subtitles_are_left_alone(self):
        cues, words, length = talk(1)
        self.assertEqual(fit(cues, words, length), (cues, 0.0))

    def test_shift_and_speed(self):
        want, words, length = talk(2)
        cues = [{**c, "start": c["start"] * .95904 + 7, "end": c["end"] * .95904 + 7} for c in want]
        got, moved = fit(cues, words, length)
        self.assertGreater(moved, 5)
        self.assertLess(self.off(got, want)[-1], .3)

    def test_each_part_gets_its_offset(self):
        want, words, length = talk(3)
        by = [0 if k < 100 else -5 if k < 200 else -1 for k in range(300)]
        cues = [{**c, "start": c["start"] + b, "end": c["end"] + b} for c, b in zip(want, by)]
        got, moved = fit(cues, words, length)
        self.assertAlmostEqual(moved, 5, delta=.3)
        self.assertLess(self.off(got, want)[int(300 * .97)], .3)

    def test_wrong_subtitles_are_not_forced(self):
        cues = talk(4)[0]
        _, words, length = talk(5)
        self.assertEqual(fit(cues, words, length), (cues, None))

    def test_silence(self):
        cues = talk(6)[0]
        self.assertEqual(fit(cues, [], 600), (cues, None))


if __name__ == "__main__":
    unittest.main()
