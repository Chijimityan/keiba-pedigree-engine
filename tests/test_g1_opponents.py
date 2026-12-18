from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import g1_opponents


def horse(num, finish):
    prior = dict(race_id="202605040811", date="2026-10-24", race_name="アルテミスS",
                 place="東京", n_field=13, umaban=num, distance=1600, surface="芝",
                 result_status="finished", chakujun=finish, chakujun_raw=str(finish))
    return dict(key=f"key-{num}", horse_id=str(2024100000 + num), umaban="", name=f"馬{num}",
                runner_status="entered", past=[prior], form_ai={"rating": 31.2},
                form_rating=dict(prior=False, runs=2, last=prior["date"], through="2026-12-12"))


class TestOpponents(unittest.TestCase):
    def setUp(self):
        self.ctx = dict(grade="GⅠ", venue="阪神", date="2026-12-13", surface="芝")
        self.horses = [horse(7, 1), horse(2, 3), horse(6, 2)]

    def result(self, rid="202609050411"):
        return g1_opponents.meetings(rid, self.ctx, self.horses)

    def test_no_current_numbers_and_display_only(self):
        old = deepcopy(self.horses)
        results = self.result()
        self.assertEqual(old, self.horses)
        self.assertEqual(set(results), {"key-7", "key-6"})
        race, = results["key-7"]
        self.assertEqual(race["finish"], 1)
        self.assertEqual([(x["name"], x["finish"]) for x in race["behind"]], [("馬6", 2), ("馬2", 3)])
        self.assertEqual(race["behind"][0]["strength"], dict(relative=31.2, through="2026-12-12"))

    def test_ties_and_non_starters(self):
        self.horses = [horse(1, 2), horse(2, 2), horse(3, 4)]
        self.assertEqual(len(self.result()["key-1"][0]["behind"]), 1)
        for status in ("cancelled", "excluded", "unknown", None):
            self.horses[2]["runner_status"] = status
            self.assertEqual(self.result(), {})

    def test_scope(self):
        for rid in ("202644050411", "202609050413", "202609000411", "202509050411", None):
            self.assertEqual(self.result(rid), {})
        for grade, surface in (("GⅡ", "芝"), ("GIII", "芝"), ("JpnI", "ダート"), ("GI", "障害")):
            self.ctx.update(grade=grade, surface=surface)
            self.assertEqual(self.result(), {})

    def test_pairs_require_consistent_data(self):
        for bad in (dict(date="2026-12-13"), dict(date="2026-10-25"), dict(date="2026-13-13"),
                    dict(result_status="cancelled"), dict(chakujun_raw="除外"), dict(chakujun=None),
                    dict(abroad=True), dict(horse_id="different"), dict(umaban=1),
                    dict(n_field=12), dict(distance=1800), dict(race_name="別の競走"),
                    dict(race_id="202644040811", place="大井"), dict(place="京都")):
            with self.subTest(bad=bad):
                self.horses = [horse(1, 1), horse(2, 2)]
                self.horses[1]["past"][0].update(bad)
                self.assertEqual(self.result(), {})
        self.horses = [horse(1, 1), horse(2, 2)]
        self.horses[0]["past"][:0] = [{}] * 5
        self.assertEqual(self.result(), {})
        for key in ("horse_id", "key"):
            self.horses = [horse(1, 1), horse(2, 2)]
            self.horses[1][key] = self.horses[0][key]
            self.assertEqual(self.result(), {})

    def test_do_not_show_unverified_rating(self):
        for bad in (dict(prior=True), dict(abroad=True), dict(through="2026-12-13"),
                    dict(last="2026-10-23"), dict(runs=0)):
            self.horses = [horse(1, 1), horse(2, 2)]
            self.horses[1]["form_rating"].update(bad)
            self.assertIsNone(self.result()["key-1"][0]["behind"][0]["strength"])


class OpponentReviewTest(unittest.TestCase):
    """全平地の対戦相手。検証用の保存結果だけを読む。"""

    def setUp(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        tmp = TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        (self.base/"market").mkdir()
        (self.base/"jra").mkdir()
        source = patch.object(g1_opponents, "DATA", self.base)
        source.start()
        self.addCleanup(source.stop)
        self.rid = "202609050411"
        self.ctx = dict(grade="GII", venue="阪神", date="2026-12-13", surface="芝")
        self.a, self.b = horse(1, 1), horse(2, 2)
        for h in (self.a, self.b):
            h["past"][0]["n_field"] = 3
        self.old = self.race("202605040811", "2026-10-24", [1, 2, 3], grade="GIII")

    @staticmethod
    def race(rid, when, ids, grade="", places=None, **extra):
        places = places or list(range(1, len(ids) + 1))
        runners = [dict(horse_id=horse(n, 1)["horse_id"], name="馬"+str(n), umaban=i+1,
                        finish=p if type(p) is int else None, finish_raw=str(p))
                   for i, (n, p) in enumerate(zip(ids, places, strict=True))]
        return dict(race_id=rid, venue=g1_opponents.JRA_VENUES[rid[4:6]], date=when, surface="芝",
                    name="レース"+rid, distance=1600, grade=grade, runners=runners,
                    payout={"単勝":[dict(num="1", yen=110)]}, **extra)

    def save(self, r, source="jra"):
        import json
        obj = [r] if source == "jra" else {"date":r["date"], "races":[r]}
        (self.base/source/(r["date"]+".json")).write_text(json.dumps(obj), encoding="utf8")

    def inspect(self, ready=True):
        return g1_opponents.inspect(self.rid, self.ctx, [self.a, self.b], ready)

    def test_old_cli_uses_the_same_review_with_blank_numbers(self):
        import predict
        self.save(self.old, "market")
        self.save(self.race("202605050407", "2026-11-15", [3, 4, 5, 2]))
        s, by, meetings = self.inspect()
        race = dict(race_id=self.rid, horses=[dict(h,umaban="",model_past=h["past"],past=[])
                                            for h in (self.a,self.b)])
        predict.review_opponents(race,self.ctx)
        self.assertEqual(race["opponent_summary"],s)
        for h in race["horses"]:
            self.assertEqual(h["opponent_review"],by[h["key"]])
            self.assertEqual(h.get("opponent_meetings"),meetings.get(h["key"]))
            self.assertEqual(h["past"],[])

    def test_no_odds_no_umaban_and_followed_outside_today(self):
        self.save(self.old, "market")
        self.save(self.race("202605050407", "2026-11-15", [3, 4, 5, 2]))
        self.save(self.race("202605050708", "2026-11-28", [9, 3, 5, 2], grade="GIII"))
        before = deepcopy([self.a, self.b])
        s, by, m = self.inspect()
        self.assertEqual(before, [self.a, self.b])
        self.assertEqual((s["status"], s["checked"], s["total"], s["through"]), ("ok", 2, 2, "2026-11-28"))
        self.assertEqual(m["key-1"][0]["behind"][0]["name"], "馬2")
        row = by["key-1"]
        self.assertEqual([row[k] for k in ("runs","matched","beaten","followed","winners","top3","graded_top3")],
                         [1, 1, 2, 2, 1, 1, 1])
        self.assertEqual(row["examples"][0]["name"], "馬3")
        self.assertEqual(row["examples"][0]["later_grade"], "GIII")
        self.assertEqual(row["examples"][0]["later_finish"], 2)
        self.assertEqual(by["key-2"]["winners"], 1)
        self.ctx["grade"] = ""
        self.assertEqual(self.inspect(), (s, by, m))

    def test_repeat_opponent_use_latest_no_prior_win_or_later_double_count(self):
        self.save(self.old)
        self.save(self.race("202605050105", "2026-11-07", [3, 2]))
        again = self.race("202605050406", "2026-11-15", [1, 3, 4])
        self.save(again)
        self.a["past"].insert(0, dict(self.a["past"][0], date=again["date"], race_id=again["race_id"]))
        self.save(self.race("202605050705", "2026-11-28", [4, 3], grade="GII"))
        self.save(self.race("202605050805", "2026-11-29", [4, 3], grade="GII"))
        x = self.inspect()[1]["key-1"]
        self.assertEqual((x["matched"], x["beaten"], x["followed"], x["winners"]), (2, 3, 3, 1))
        self.assertEqual((x["top3"], x["graded_top3"]), (3, 2))

    def test_no_lookahead_jumps_niigata_nonfinishers_or_same_race(self):
        self.save(self.old)
        self.save(self.race("202604030308", "2026-10-31", [2, 3], grade="GI"))
        self.save(dict(self.race("202605050110", "2026-11-07", [2, 3]), surface="障害"))
        self.save(self.race("202605050308", "2026-11-14", [2, 3], provisional=True))
        self.save(self.race("202605050409", "2026-11-15", [5, 2, 3], places=[1, "取消", "中止"]))
        self.save(self.race("202609050311", "2026-12-12", [2, 3], final=False))
        self.save(self.race(self.rid, "2026-12-13", [2, 3], grade="GI"))
        self.save(self.race("202609050612", "2026-12-20", [2, 3]))
        s, by, _ = self.inspect()
        self.assertEqual(s["through"], "2026-11-15")
        self.assertEqual(by["key-1"]["followed"], 0)
        self.assertEqual(by["key-1"]["examples"], [])
        for surface, venue, rid in (("障害", "阪神", self.rid), ("芝", "新潟", "202604050411")):
            self.ctx.update(surface=surface, venue=venue)
            self.rid = rid
            self.assertEqual(self.inspect(), (None, {}, {}))

    def test_missing_no_classification_for_error_or_tie(self):
        self.save(dict(self.old, runners=self.race(self.old["race_id"], self.old["date"],
                                                   [1, 2, 3], places=[1, 1, 3])["runners"]))
        self.b["past"][0].update(chakujun=1, chakujun_raw="1")
        s, by, m = self.inspect()
        self.assertEqual(by["key-1"]["beaten"], 1)
        self.assertEqual(m, {})
        self.assertEqual(self.inspect(False)[0]["status"], "unavailable")
        self.b["runner_status"] = "cancelled"
        self.assertEqual(self.inspect()[0]["total"], 1)
        self.assertNotIn("key-2", self.inspect()[1])
        self.a["past"][0]["umaban"] = 2
        self.assertEqual(self.inspect()[1]["key-1"]["status"], "unavailable")
        self.a["past"] = []
        self.assertEqual(self.inspect()[1]["key-1"]["runs"], 0)

    def test_ambiguity_or_bad_result_is_not_credit(self):
        self.save(self.old)
        self.a["past"] *= 2
        self.assertEqual(self.inspect()[0]["status"], "partial")
        self.a["past"].pop()
        (self.base/"jra"/"2026-10-24.json").write_text("bad", encoding="utf8")
        s, by, direct = self.inspect()
        self.assertEqual(s["status"], "unavailable")
        self.assertEqual(by["key-1"]["matched"], 0)
        self.assertIn("key-1", direct)  # 双方の馬柱を根拠にする情報は独立。
        self.a["horse_id"] = self.b["horse_id"]
        self.assertEqual(self.inspect()[2], {})
