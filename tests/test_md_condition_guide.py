import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import api
import evaluate_predictions as ev
import md_condition_guide as guide


class ConditionGuideTests(unittest.TestCase):
    def setUp(self):
        self.target = {"surface": "ダート", "band": "〜1900", "top3": 0.7, "n": 100}
        self.other = {"surface": "ダート", "band": "〜1600", "top3": 0.5, "n": 30}
        self.horse = {
            "waku": "6",
            "sire_book": {
                "name": "テスト産駒", "fav": self.target, "distance": self.target,
                "ninki_used": 1, "base_top3": 0.4,
                "tables": {"fav_distance": [self.target, self.other], "distance": [self.target, self.other]},
                "text": [{"title": "外枠プラス", "body": "ダートの長めは外枠ほど良い。"}],
            },
        }
        self.context = {"date": "2026-11-14", "surface": "ダート", "distance": 1800}
        # 公開版の PASSAGES は空なので、試験の間だけ作った条件を入れる
        saved = dict(guide.PASSAGES)
        guide.PASSAGES["テスト産駒"] = [("ダート1700m以上で6〜8枠", "外枠ほど良い",
                                     lambda c: c["surface"] == "ダート" and c["metres"] >= 1700 and c["gate"] in (6, 7, 8))]
        self.addCleanup(lambda: (guide.PASSAGES.clear(), guide.PASSAGES.update(saved)))

    def test_favorite_comparison_uses_the_same_surface_and_table(self):
        book = self.horse["sire_book"]
        book["tables"]["fav_distance"].append(dict(self.other, surface="芝", top3=0.8))
        info = guide.read_horse(self.horse, self.context, "middle")
        self.assertEqual((info["favorite"]["n"], info["favorite"]["other_n"]), (100, 30))
        self.assertEqual(info["favorite"]["other"], 0.5)
        self.assertEqual(info["passages"][0]["section"], "外枠プラス")
        self.assertIsNone(guide.read_horse(self.horse, self.context, "ERR")["favorite"])
        book["ninki_used"] = 2
        self.assertIsNone(guide.read_horse(self.horse, self.context, "middle")["favorite"])

    def test_markdown_separates_joint_samples_and_scoring(self):
        b = self.horse["sire_book"]
        b["joint"] = dict(surface="ダート", band="〜1900", group="1番人気", row=dict(n=9, top3=0))
        self.horse["form_ai"] = dict(version="v")
        self.horse["md_effect"] = dict(version="v", rank_before=5, rank_after=3, sire_delta=0.15, jockey_delta=-0.1)
        d = dict(horses=[self.horse], context=self.context, odds_meta=dict(status="middle"))
        self.assertIn("0.0%（9走・少数）", guide.render(d))
        self.assertIn("5→3位（産駒 +0.15点・騎手 -0.10点）", guide.render(d))
        b["joint"]["row"] = dict(n=0)
        self.assertIn("〜1900 0走", guide.render(d))
        d["odds_meta"]["status"] = "ERR"
        self.assertNotIn("〜1900 0走", guide.render(d))

    def test_missing_frame_and_missing_passage_do_not_match(self):
        self.horse["waku"] = ""
        self.assertFalse(guide.read_horse(self.horse, self.context, "yoso")["passages"])
        self.horse["waku"] = "6"
        self.horse["sire_book"]["text"] = []
        self.assertFalse(guide.read_horse(self.horse, self.context, "middle")["passages"])

    def test_small_sample_moves_toward_same_surface_baseline(self):
        book = self.horse["sire_book"]
        self.assertAlmostEqual(guide.distance_estimate(book), 94 / 160)
        book["distance"] = dict(self.target, top3=0, n=10)
        self.assertAlmostEqual(guide.distance_estimate(book), 24 / 70)
        del book["distance"]
        self.assertAlmostEqual(guide.distance_estimate(book), 0.4)

    def test_trial_runs_with_separate_estimate_and_version(self):
        book = dict(self.horse["sire_book"], md_top3={"est": 0.3})
        horses = [{"key": "a", "sire_book": book}, {"key": "b"}]
        current = {h["key"]: h for h in api.ai_marks(horses)}
        # 2026-11-21：試算は承認済みの ai_marks を変えずに、資料の目安だけを替えた写しで回す（_distance_trial_marks）。
        trial = {h["key"]: h for h in api._distance_trial_marks(horses)}
        self.assertEqual(current["a"]["md_est"], 0.3)
        self.assertEqual(trial["a"]["md_est"], 0.5875)
        self.assertEqual(trial["a"]["version"], api.MD_DISTANCE_TRIAL_VERSION)
        self.assertNotEqual(current["a"]["version"], trial["a"]["version"])
        self.assertGreater(trial["a"]["p_win"], current["a"]["p_win"])
        self.assertTrue(any(w.startswith("同じ路面の距離帯の実測を使った資料の試算 ") for w in trial["a"]["why"]))
        self.assertEqual(horses[0]["sire_book"]["md_top3"], {"est": 0.3})   # 元の資料は書き換えない
        self.assertEqual({h["key"]: h["md_est"] for h in api.ai_marks(horses)}, {"a": 0.3, "b": None})

    def test_result_comparison_rejects_legacy_and_post_lock_withdrawals(self):
        version = api.MD_DISTANCE_TRIAL_VERSION
        active = [{"top3": True, "win": True, "reference_form": {"mark": "◎", "p_top3": 0.5},
                   "md_distance_trial": {"mark": "◎", "version": version, "p_top3": 0.75}}]
        legacy = [dict(active[0], md_distance_trial=None)]
        withdrawn = [dict(active[0], result_status="void")]
        result = ev.md_distance_summary([{"horses": h} for h in (active, legacy, withdrawn)], version)
        self.assertEqual(result["n_races"], 1)
        self.assertAlmostEqual(result["current_brier"], 0.25)
        self.assertAlmostEqual(result["trial_brier"], 0.0625)


if __name__ == "__main__":
    unittest.main()
