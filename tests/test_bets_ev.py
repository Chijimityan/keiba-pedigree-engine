"""期待値の計算（bets.evaluate）の当たり組の数と控除率（2026-11-09）。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bets


def table(odds):
    return {"%02d" % i: {"low": o, "high": o, "ninki": i} for i, o in enumerate(odds, 1)}


class EvTests(unittest.TestCase):
    def mean_ev(self, rows, t):
        xs = [r["ev"] for r in rows if r["type"] == t]
        return sum(xs) / len(xs)

    def test_place_with_eight_or_more_runners_has_three_hits(self):
        # 10頭すべて複勝2.4倍：控除後の総和はおよそ 3頭 / 2.4 → 1組の確率 0.3、期待値は 0.3×2.4−1 = −0.28
        rows = bets.evaluate({}, {}, {"2": table([2.4] * 10)}, k=0.0)
        self.assertAlmostEqual(self.mean_ev(rows, "2"), 0.3 * 2.4 - 1, places=6)
        self.assertAlmostEqual(sum(r["prob"] for r in rows), 3.0, places=6)

    def test_place_with_seven_runners_has_two_hits(self):
        rows = bets.evaluate({}, {}, {"2": table([2.0] * 7)}, k=0.0)
        self.assertAlmostEqual(sum(r["prob"] for r in rows), 2.0, places=6)

    def test_win_and_wide_are_unchanged(self):
        rows = bets.evaluate({}, {}, {"1": table([8.0] * 10)}, k=0.0)
        self.assertAlmostEqual(sum(r["prob"] for r in rows), 1.0, places=6)
        wide = {"%02d%02d" % (a, b): {"low": 10.0, "high": 12.0, "ninki": 1} for a in range(1, 6) for b in range(a + 1, 6)}
        rows = bets.evaluate({}, {}, {"5": wide}, k=0.0)
        self.assertAlmostEqual(sum(r["prob"] for r in rows), 3.0, places=6)

    def test_top3_probs_matches_all_probs_place_column(self):
        p = {"1": 0.4, "2": 0.25, "3": 0.15, "4": 0.1, "5": 0.06, "6": 0.04}
        self.assertEqual(bets.top3_probs(p), bets.all_probs(p, {})["2"])     # 足す順番が同じなので完全一致


if __name__ == "__main__":
    unittest.main()
