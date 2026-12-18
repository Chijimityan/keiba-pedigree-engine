"""血統エンジン v2（2026-11-03）：力の点＋資料の目安で点を作り、旧点・消・穴馬・1倍台の扱いは残す。"""
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import api
import form_rating as fr


def horse(i, rating=None, runs=5, est=None, sire="父", **extra):
    h = dict(key="h%d" % i, horse_id="20230000%02d" % i, umaban=str(i), name="馬%d" % i, n_past=runs)
    if rating is not None:
        h["form_rating"] = {"rating": rating, "runs": runs, "prior": runs == 0}
    if est is not None:
        h["sire_book"] = {"name": sire, "md_top3": {"est": est, "base": est, "factors": []}}
    h.update(extra)
    return h


class EngineV2Tests(unittest.TestCase):
    def test_kill_explanation_limits_distance_history_and_single_weight_reference(self):
        import condition
        runs = [dict(date="2026-10-25", surface="芝", distance=1800, chakujun=9, weight=488),
                dict(date="2026-10-10", surface="芝", distance=1600, chakujun=9, weight=486),
                dict(date="2026-06-13", surface="芝", distance=1400, chakujun=1, weight=480)]
        profile = condition.weight_profile(runs)
        h = horse(1, 1565, runs=3, past=runs, near_dist_runs=0, weight=profile,
                  weight_judge=condition.judge(profile, 488))
        result = next(x for x in api.ai_marks([h, horse(2, 1650)]) if x["key"] == "h1")
        self.assertEqual((result["kill"], result["mark"]), (2, "消"))
        distance, weight = result["kill_why"]
        self.assertIn("近3走", distance)
        self.assertIn("同じ路面", distance)
        self.assertIn("±200m", distance)
        self.assertNotIn("未経験", distance)
        for detail in ("1走のみ", "480kg", "488kg"):
            self.assertIn(detail, weight)
        self.assertEqual(result["why"], result["kill_why"])

    def test_md_effects_use_the_whole_field_without_changing_points_or_marks(self):
        import copy
        hs = [horse(1, 1500, est=0.24), horse(2, 1500, est=0.36), horse(3, 1500)]
        hs[1]['sire_book'].update(base_top3=.25, jockey={'top3':.4, 'n':20, 'jockey':'騎手'})
        forms = {x['key']:x for x in api.ai_marks(hs)}
        original = copy.deepcopy((forms, hs))
        e = api.md_effects(hs, forms)
        self.assertEqual(original, (forms, hs))
        self.assertEqual((e['h2']['rank_before'], e['h2']['rank_after']), (2, 1))
        self.assertTrue(e['h2']['jockey_delta'] > 0 and e['h2']['sire_delta'] > 0)
        self.assertLess(e['h3']['jockey_delta'], 0)  # 平均移動
        for k,v in e.items():
            self.assertAlmostEqual(v['plain_pts'] + v['sire_delta'] + v['jockey_delta'], forms[k]['pts'])

    def test_points_follow_rating_relative_to_race_mean(self):
        out = {x["key"]: x for x in api.ai_marks([horse(1, 1600), horse(2, 1550), horse(3, 1500), horse(4, 1450)])}
        self.assertEqual(out["h1"]["mark"], "◎")
        self.assertAlmostEqual(out["h1"]["rating"], 75.0)
        self.assertAlmostEqual(out["h1"]["pts"], round(api.PTS_SCALE * api.W_RATING * 75 / api.RATING_SD, 2))
        self.assertAlmostEqual(sum(x["pts"] for x in out.values()), 0.0, places=6)
        self.assertAlmostEqual(sum(x["p_win"] for x in out.values()), 1.0, places=3)
        self.assertAlmostEqual(sum(x["p_top3"] for x in out.values()), 3.0, places=3)
        self.assertTrue(out["h1"]["why"][0].startswith("力の点 +75"))
        self.assertEqual(out["h1"]["version"], api.ENGINE_VERSION)

    def test_md_estimate_adds_and_counts_more_without_recent_runs(self):
        base = [horse(1, 1500), horse(2, 1500), horse(3, 1500)]
        with_md = [horse(1, 1500, est=0.36), horse(2, 1500), horse(3, 1500)]
        new_md = [horse(1, 1500, runs=0, est=0.36), horse(2, 1500, runs=0), horse(3, 1500, runs=0)]
        p0 = {x["key"]: x["pts"] for x in api.ai_marks(base)}
        p1 = {x["key"]: x for x in api.ai_marks(with_md)}
        p2 = {x["key"]: x for x in api.ai_marks(new_md)}
        self.assertEqual(p0["h1"], 0.0)
        u1, u2 = api.W_MD * math.log(0.36 / api.MD_POOL), api.W_MD_NEW * math.log(0.36 / api.MD_POOL)
        self.assertAlmostEqual(p1["h1"]["pts"], round(api.PTS_SCALE * u1 * 2 / 3, 2))
        self.assertAlmostEqual(p2["h1"]["pts"], round(api.PTS_SCALE * u2 * 2 / 3, 2))
        self.assertGreater(p2["h1"]["pts"], p1["h1"]["pts"])
        self.assertEqual(p1["h1"]["md_est"], 0.36)
        self.assertTrue(any(w.startswith("資料の目安 36%") for w in p1["h1"]["why"]))
        self.assertTrue(any("近走が手元にないので重く" in w for w in p2["h1"]["why"]))

    def test_md_below_pool_lowers_points(self):
        out = {x["key"]: x for x in api.ai_marks([horse(1, 1500, est=0.12), horse(2, 1500), horse(3, 1500)])}
        self.assertLess(out["h1"]["pts"], 0)
        self.assertNotEqual(out["h1"]["mark"], "◎")

    def test_without_ratings_falls_back_to_finish_points(self):
        hs = [horse(1, last_finish=1, avg_finish5=2.0, in3_count=4), horse(2, last_finish=8, avg_finish5=8.0, in3_count=0),
              horse(3, last_finish=5, avg_finish5=5.0, in3_count=1)]
        out = {x["key"]: x for x in api.ai_marks(hs)}
        self.assertEqual(out["h1"]["mark"], "◎")
        self.assertIsNone(out["h1"]["rating"])
        self.assertTrue(out["h1"]["why"][0].startswith("力の点が出せないため着順の点"))
        self.assertAlmostEqual(out["h1"]["pts"] - out["h2"]["pts"],
                               round(api.PTS_SCALE * api.W_FORM_FALLBACK * (out["h1"]["form"] - out["h2"]["form"]), 2), places=1)

    def test_old_points_kill_and_fields_are_kept(self):
        # 力の点が最も高くても、消の材料が2つ以上なら消（ユーザー指定の消は残す）
        hs = [horse(1, 1700, avg_finish5=10.0, double_digit_count=3), horse(2, 1650), horse(3, 1500), horse(4, 1450)]
        out = {x["key"]: x for x in api.ai_marks(hs)}
        self.assertEqual(out["h1"]["mark"], "消")
        self.assertEqual(out["h2"]["mark"], "◎")
        for k in ("form", "ped", "book", "book_sex", "old_pts", "kill", "kill_why", "ana"):
            self.assertIn(k, out["h1"])

    def test_one_x_odds_rule_still_applies_with_new_points(self):
        hs = [horse(1, 1600, odds=6.0), horse(2, 1550, odds=8.0), horse(3, 1500, odds=12.0), horse(4, 1400, odds=1.6)]
        plain = {x["key"]: x["mark"] for x in api.ai_marks(hs)}
        self.assertNotIn(plain["h4"], ("◎", "○"))
        marks = {x["key"]: x for x in api.ai_marks(hs, real_odds=True)}
        self.assertEqual(marks["h1"]["mark"], "◎")
        self.assertEqual(marks["h4"]["mark"], "○")
        self.assertTrue(marks["h4"]["why"][0].startswith("単勝1.6倍（1倍台）"))


class FormRatingTests(unittest.TestCase):
    def test_tied_winners_split_points(self):
        race = self.races()[1]
        race["runners"][1]["finish"] = 1
        rating = fr.Rating()
        rating.update(race)
        self.assertEqual([rating.runs[h][0][2] for h in ("B", "E", "F")], [100, 100, -200])

    def test_class_and_age_from_app_and_result_text(self):
        self.assertEqual(fr.race_class("2歳未勝利 4回 京都 11日目 サラ系２歳 未勝利 牝[指] 馬齢", None), "未勝利")
        self.assertEqual(fr.race_class("菊花賞 サラ系３歳 オープン", "GI"), "GI")
        self.assertEqual(fr.race_class("オパールS サラ系３歳以上 オープン", "L"), "OP")
        self.assertEqual(fr.race_class("3歳以上1勝クラス", "1勝"), "1勝")
        self.assertEqual(fr.race_class("サラ系３歳以上 ２勝クラス", ""), "2勝")
        self.assertIsNone(fr.race_class("", None))
        self.assertEqual(fr.race_age("サラ系２歳 新馬"), "2")
        self.assertEqual(fr.race_age("サラ系３歳 オープン"), "3")
        self.assertEqual(fr.race_age("サラ系３歳以上 オープン"), "3+")

    def races(self):
        run = lambda hid, f: {"horse_id": hid, "finish": f, "void": False}
        return [{"race_id": "r1", "date": "2026-10-03", "surface": "芝", "cls": "未勝利", "age": "2",
                 "runners": [run("A", 1), run("B", 2), run("C", 3), run("D", 4)]},
                {"race_id": "r2", "date": "2026-10-10", "surface": "芝", "cls": "未勝利", "age": "2",
                 "runners": [run("B", 1), run("E", 2), run("F", 3)]}]

    def test_winner_rises_and_unseen_horse_starts_from_class_level(self):
        with patch.object(fr, "load_races", lambda before=None: [r for r in self.races() if before is None or r["date"] < before]), \
             patch.object(fr, "OUT", Path(tempfile.mkdtemp()) / "form_rating.json"), patch.dict(fr._CACHE, clear=True):
            res = fr.for_race(["A", "B", "D", "Z"], "2026-10-17", "未勝利", "2")
        self.assertGreater(res["A"]["rating"], res["D"]["rating"])
        self.assertEqual(res["Z"]["runs"], 0)
        self.assertTrue(res["Z"]["prior"])
        self.assertEqual(res["Z"]["rating"], 1500.0 + 40.0 * fr.LADDER["未勝利"])
        self.assertEqual(res["B"]["runs"], 2)

    def test_past_race_uses_only_results_before_its_date(self):
        with patch.object(fr, "load_races", lambda before=None: [r for r in self.races() if before is None or r["date"] < before]), \
             patch.object(fr, "OUT", Path(tempfile.mkdtemp()) / "form_rating.json"), patch.dict(fr._CACHE, clear=True):
            res = fr.for_race(["B", "E"], "2026-10-10", "未勝利", "2")
        self.assertEqual(res["B"]["runs"], 1)       # 10/10 のレースは入らない
        self.assertEqual(res["E"]["runs"], 0)
        self.assertEqual(res["B"]["through"], "2026-10-03")

    def test_unknown_class_gives_nothing(self):
        self.assertEqual(fr.for_race(["A"], "2026-11-07", None, "3+"), {})


if __name__ == "__main__":
    unittest.main()
