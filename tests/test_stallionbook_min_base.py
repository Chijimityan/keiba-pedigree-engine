"""資料の目安の土台は20走以上の路面だけで作る（2026-11-13）。

Flightline のダート3走（3着内100%）・チュウワウィザードの芝6走（0%）のような少ない走数の土台で、
資料の目安が上限0.85・下限0.02に張り付いていた。20走未満なら目安を出さない（資料なしと同じ扱い）。
"""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import stallionbook as sb


def row(surface, band, n, top3, win=None):
    return {"surface": surface, "band": band, "n": n, "top3": top3, "win": win if win is not None else top3 / 3}


class MinBaseTests(unittest.TestCase):
    def look(self, book, **kw):
        with patch.object(sb, "_DB", {sb.norm(book["name"]): book}), patch.object(sb, "_POOL", {}):
            return sb.look(book["name"], **kw)

    def test_three_runs_give_no_estimate(self):
        book = {"name": "テスト一", "distance": [row("ダート", "1000〜1300", 1, 1.0), row("ダート", "1700〜1900", 2, 1.0)]}
        out = self.look(book, venue="京都", surface="ダート", distance=1200, cls="新馬")
        self.assertIsNone(out["base_top3"])
        self.assertEqual(out["base_source"], "too_few")
        self.assertNotIn("md_top3", out)
        self.assertTrue(any("20走未満" in h for h in out["hits"]))

    def test_zero_percent_from_six_runs_gives_no_estimate(self):
        book = {"name": "テスト二", "distance": [row("芝", "1400〜1600", 6, 0.0)]}
        out = self.look(book, surface="芝", distance=1600)
        self.assertIsNone(out["base_top3"])
        self.assertNotIn("md_top3", out)

    def test_twenty_runs_are_enough(self):
        book = {"name": "テスト三", "distance": [row("芝", "1400〜1600", 12, 0.25), row("芝", "1700〜2000", 8, 0.5)]}
        out = self.look(book, surface="芝", distance=1600)
        self.assertEqual(out["base_top3"], 0.35)
        self.assertNotIn("base_source", out)
        self.assertIn("md_top3", out)

    def test_other_surface_is_judged_on_its_own_runs(self):
        book = {"name": "テスト四", "distance": [row("芝", "1400〜1600", 200, 0.3), row("ダート", "1000〜1300", 5, 0.8)]}
        self.assertIn("md_top3", self.look(book, surface="芝", distance=1600))
        self.assertNotIn("md_top3", self.look(book, surface="ダート", distance=1200))

    def test_surface_total_of_twenty_runs_still_replaces_few_distance_rows(self):
        book = {"name": "テスト五", "distance": [row("ダート", "1000〜1300", 5, 0.8)],
                "surface_totals": [{"surface": "ダート", "n": 30, "top3": 0.3}]}
        out = self.look(book, surface="ダート", distance=1200)
        self.assertEqual((out["base_top3"], out["base_source"]), (0.3, "surface_total"))
        self.assertEqual(out["md_top3"]["est"], 0.3)

    def test_verified_period_does_not_fall_back_to_old_surface_total(self):
        book = {"name": "テスト六", "scoring_basis_type": "verified_snapshot",
                "distance": [row("ダート", "1000〜1300", 5, 0.4)],
                "surface_totals": [{"surface": "ダート", "n": 30, "top3": 0.3}]}
        out = self.look(book, surface="ダート", distance=1200)
        self.assertIsNone(out["base_top3"])
        self.assertEqual(out["base_source"], "too_few")


if __name__ == "__main__":
    unittest.main()
