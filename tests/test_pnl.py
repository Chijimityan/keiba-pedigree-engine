"""あなたの収支（scripts/pnl.py）：「買った」で記録した馬券の使った額・払戻・差し引き（2026-11-21）。

ユーザー「血統エンジンさ、いくら負けたか？とかまで記録できるようにしたい」。記録は bought:<race_id>
（{"at","date","label","bets":{"馬連:3-13": 口数}}、1口100円）。結果は JRA公式の data/jra/<日付>.json → 保存済みの
結果ページの順に読み、通信しない。取消・除外を含む買い目は返還、競走中止は返還しない。
"""
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pnl  # noqa: E402

# 福島記念（2026-11-21 福島11R）の実際の払戻：1着13 2着3 3着1
FUKUSHIMA = {
    "final": True, "source": "テスト", "void": set(),
    "payout": {
        "単勝": [(("13",), 330)], "複勝": [(("13",), 150), (("3",), 640), (("1",), 250)],
        "馬連": [(("3", "13"), 5200)], "ワイド": [(("3", "13"), 1670), (("1", "13"), 530), (("1", "3"), 2730)],
        "馬単": [(("13", "3"), 7510)], "三連複": [(("1", "3", "13"), 9510)], "三連単": [(("13", "3", "1"), 49810)],
    },
}


class JudgeTest(unittest.TestCase):
    def test_unordered_kinds_ignore_order(self):
        self.assertEqual(pnl.judge("馬連", ("13", "3"), 10, FUKUSHIMA)["payout"], 52000)
        self.assertEqual(pnl.judge("三連複", ("13", "1", "3"), 1, FUKUSHIMA)["payout"], 9510)

    def test_ordered_kinds_need_the_order(self):
        self.assertEqual(pnl.judge("馬単", ("13", "3"), 2, FUKUSHIMA)["status"], "hit")
        self.assertEqual(pnl.judge("馬単", ("3", "13"), 2, FUKUSHIMA)["status"], "miss")
        self.assertEqual(pnl.judge("三連単", ("13", "3", "1"), 1, FUKUSHIMA)["payout"], 49810)
        self.assertEqual(pnl.judge("三連単", ("13", "1", "3"), 1, FUKUSHIMA)["status"], "miss")

    def test_wide_and_place_have_several_winning_rows(self):
        self.assertEqual(pnl.judge("ワイド", ("1", "13"), 3, FUKUSHIMA)["payout"], 1590)
        self.assertEqual(pnl.judge("ワイド", ("1", "3"), 1, FUKUSHIMA)["payout"], 2730)
        self.assertEqual(pnl.judge("複勝", ("3",), 2, FUKUSHIMA)["payout"], 1280)
        self.assertEqual(pnl.judge("複勝", ("5",), 2, FUKUSHIMA)["status"], "miss")

    def test_dead_heat_pays_both(self):
        res = dict(FUKUSHIMA, payout={"単勝": [(("4",), 410), (("7",), 380)]})
        self.assertEqual(pnl.judge("単勝", ("4",), 1, res)["payout"], 410)
        self.assertEqual(pnl.judge("単勝", ("7",), 1, res)["payout"], 380)

    def test_scratched_horse_is_refunded_but_not_a_hit(self):
        res = dict(FUKUSHIMA, void={"5"})
        b = pnl.judge("馬連", ("5", "13"), 4, res)
        self.assertEqual((b["status"], b["payout"], b["stake"]), ("refund", 400, 400))

    def test_no_result_or_provisional_is_pending(self):
        self.assertEqual(pnl.judge("馬連", ("3", "13"), 1, None)["status"], "pending")
        self.assertEqual(pnl.judge("馬連", ("3", "13"), 1, dict(FUKUSHIMA, final=False))["status"], "pending")

    def test_missing_pool_or_amount_is_not_a_loss(self):
        for payout in ({}, {"馬連": []}, {"馬連": [(("3", "13"), None)]}):
            res = dict(FUKUSHIMA, payout=payout, void={"5"})
            self.assertEqual(pnl.judge("馬連", ("3", "13"), 1, res)["status"], "pending")
            self.assertEqual(pnl.judge("馬連", ("3", "5"), 1, res)["status"], "refund")


class RaceAndTotalsTest(unittest.TestCase):
    def test_effective_returns_and_kind_hit_races_exclude_refunds(self):
        result = dict(FUKUSHIMA, void={"5"})
        rec = {"bets": {"ワイド:1-13": 1, "ワイド:1-3": 2, "ワイド:1-5": 3, "馬単:3-13": 4, "馬連:5-13": 5}}
        race = pnl.race_report("202603030511", rec, result=result)
        self.assertEqual((race["stake"], race["payout"], race["net"]), (1500, 6790, 5290))
        self.assertEqual((race["refund"], race["effective_stake"], race["effective_payout"]), (800, 700, 5990))
        self.assertEqual(race["effective_return_rate"], 5990 / 700)
        totals = pnl.totals([race])
        self.assertEqual(totals["return_rate"], 6790 / 1500)
        self.assertEqual(totals["effective_return_rate"], 5990 / 700)
        self.assertEqual((totals["races"], totals["effective_races"], totals["hit_races"]), (1, 1, 1))
        wide = totals["by_kind"]["ワイド"]
        self.assertEqual((wide["races"], wide["effective_races"], wide["hit_races"]), (1, 1, 1))
        self.assertEqual((wide["effective_stake"], wide["effective_payout"], wide["refund"]), (300, 5990, 300))
        self.assertEqual(wide["effective_return_rate"], 5990 / 300)
        self.assertEqual(totals["by_kind"]["馬単"]["effective_return_rate"], 0)
        self.assertIsNone(totals["by_kind"]["馬連"]["effective_return_rate"])
        self.assertEqual(totals["by_kind"]["馬連"]["effective_races"], 0)
        for key in ("stake", "payout", "refund", "effective_stake", "effective_payout", "net"):
            self.assertEqual(totals[key], sum(item[key] for item in totals["by_kind"].values()))

    def test_refund_only_preserves_gross_rate_and_legacy_record(self):
        race = pnl.race_report("202603030511", {"bets": {"馬連:5-13": 3}}, result=dict(FUKUSHIMA, void={"5"}))
        self.assertEqual((race["refund"], race["effective_stake"], race["effective_payout"]), (300, 0, 0))
        self.assertIsNone(race["effective_return_rate"])
        legacy = {k: v for k, v in race.items() if not k.startswith("effective_") and k != "refund"}
        totals = pnl.totals([legacy])
        self.assertEqual(totals, pnl.totals([race]))
        self.assertEqual((totals["races"], totals["effective_races"], totals["hit_races"]), (1, 0, 0))
        self.assertEqual(totals["return_rate"], 1)
        self.assertIsNone(totals["effective_return_rate"])

    def test_pending_pool_excludes_entire_race_even_with_other_hits_or_refunds(self):
        result = dict(FUKUSHIMA, void={"5"}, payout={"単勝": [(("13",), 330)]})
        rec = {"bets": {"馬連:3-13": 1, "単勝:13": 2, "単勝:5": 3}}
        race = pnl.race_report("202603030511", rec, result=result)
        self.assertEqual(race["status"], "pending")
        for key in ("refund", "effective_stake", "effective_payout", "effective_return_rate"):
            self.assertIsNone(race[key])
        totals = pnl.totals([race])
        self.assertEqual((totals["pending_stake"], totals["refund"], totals["effective_stake"]), (600, 0, 0))
        self.assertEqual(totals["by_kind"], {})
        self.assertIsNone(totals["effective_return_rate"])

    def test_daily_breakdown_reconciles_and_never_modifies_bought_records(self):
        items = {
            "bought:202603030511": {"date": "2026-11-21", "bets": {"単勝:13": 1, "単勝:5": 2}},
            "bought:202608050611": {"date": "2026-11-22", "bets": {"単勝:1": 3, "馬連:5-13": 4}},
            "bought:202608050612": {"date": "2026-11-22", "bets": {"馬単:13-3": 7}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.json"
            payload = json.dumps({"items": items}).encode()
            path.write_bytes(payload)
            report = pnl.report(path, loader=lambda rid, d: None if rid.endswith("12") else dict(FUKUSHIMA, void={"5"}))
            self.assertEqual(path.read_bytes(), payload)
        latest, prior = report["days"]
        self.assertEqual((latest["effective_stake"], latest["refund"], latest["pending_stake"]), (300, 400, 700))
        self.assertEqual(latest["by_kind"]["単勝"]["effective_return_rate"], 0)
        self.assertEqual(prior["by_kind"]["単勝"]["effective_return_rate"], 3.3)
        totals = report["totals"]
        self.assertEqual((totals["refund"], totals["effective_stake"], totals["effective_payout"]), (600, 400, 330))
        self.assertEqual(totals["effective_return_rate"], 330 / 400)
        self.assertEqual(totals["by_kind"]["単勝"]["hit_races"], 1)
        self.assertEqual(totals["by_kind"]["単勝"]["effective_races"], 2)

    def test_race_report_sums_and_skips_bad_keys(self):
        rec = {"date": "2026-11-21", "label": "福島11R 福島記念", "at": "2026-11-21T06:00:00Z",
               "bets": {"馬連:3-13": 10, "馬単:13-3": 2, "単勝:1": 5, "三連複:1-3": 1, "変な券:1-2": 3, "馬連:1-2": 0}}
        r = pnl.race_report("202603030511", rec, result=FUKUSHIMA)
        self.assertEqual(r["status"], "settled")
        self.assertEqual(r["stake"], 1700)                     # 10+2+5口（頭数の合わない三連複・知らない券種・0口は入れない）
        self.assertEqual(r["payout"], 52000 + 15020)
        self.assertEqual(r["net"], 52000 + 15020 - 1700)
        self.assertTrue(r["hit"])
        self.assertEqual([b["kind"] for b in r["bets"]], ["単勝", "馬連", "馬単"])

    def test_pending_race_is_left_out_of_totals(self):
        settled = pnl.race_report("202603030511", {"date": "2026-11-21", "bets": {"馬連:1-2": 3}}, result=FUKUSHIMA)
        pending = pnl.race_report("202608050611", {"date": "2026-11-22", "bets": {"馬単:1-2": 5}}, result=None,
                                  loader=lambda rid, d: None)
        self.assertEqual((pending["status"], pending["net"]), ("pending", None))
        t = pnl.totals([settled, pending])
        self.assertEqual((t["races"], t["stake"], t["payout"], t["net"]), (1, 300, 0, -300))
        self.assertEqual((t["pending_races"], t["pending_stake"]), (1, 500))
        self.assertEqual(t["return_rate"], 0)

    def test_report_reads_the_store_file_by_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "user_store.json")
            items = {
                "bought:202603030511": {"date": "2026-11-21", "label": "福島11R 福島記念", "bets": {"馬連:3-13": 10}},
                "bought:202603030510": {"date": "2026-11-21", "label": "福島10R", "bets": {"馬連:1-2": 20}},
                "bought:202608050611": {"date": "2026-11-22", "label": "京都11R", "bets": {"単勝:1": 10}},
                "sheet:202603030511": {"馬連:3-13": 10},           # シートは収支に入れない（買ったとは限らない）
                "marks:202603030511": {"x": "◎"},
            }
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "items": items}, f, ensure_ascii=False)
            loader = lambda rid, date: FUKUSHIMA if date == "2026-11-21" else None   # noqa: E731
            j = pnl.report(path, loader=loader)
        self.assertEqual([r["race_id"] for r in j["races"]], ["202608050611", "202603030511", "202603030510"])
        t = j["totals"]
        self.assertEqual((t["races"], t["hit_races"], t["stake"], t["payout"], t["net"]), (2, 1, 3000, 52000, 49000))
        self.assertEqual(t["pending_races"], 1)
        self.assertEqual([d["date"] for d in j["days"]], ["2026-11-22", "2026-11-21"])
        self.assertEqual(j["days"][1]["net"], 49000)

    def test_missing_store_is_empty(self):
        j = pnl.report("/nonexistent/user_store.json", loader=lambda rid, d: None)
        self.assertEqual((j["races"], j["totals"]["races"]), ([], 0))


class BankrollTest(unittest.TestCase):
    day = dt.date(2026, 12, 16)

    def setUp(self):
        self.eligibility = patch.object(pnl, 'saved_g1', return_value=True)
        self.is_g1 = self.eligibility.start()
        self.addCleanup(self.eligibility.stop)

    def test_per_race_only_jra_bought_not_sheet_and_edits_replace(self):
        key = "bought:202609050511"
        items = {
            "sheet:202609050511": {"単勝:13": 99},
            "lines:202609050511": {"lines": [{"u": 99}]},
            "bought:202609050411": {"date": "2026-12-13", "bets": {"単勝:13": 10}},
            "bought:202644010111": {"date": "2026-12-16", "bets": {"単勝:13": 10}},
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "store.json"

            def read():
                path.write_text(json.dumps({"items": items}))
                return pnl.report(path, loader=lambda rid, d: FUKUSHIMA, today=self.day)["bankroll"]

            b = read()
            self.assertEqual((b["from_date"], b["per_race"], b["net"], b["annual_target"]),
                             ("2026-12-16", 20000, 0, 1000000))
            items[key] = {"date": "2026-12-16", "bets": {"単勝:13": 2}}
            self.assertEqual(read()["net"], 460)
            self.assertEqual((read()["per_race"], read()["net"]), (20000,460))
            items[key]["bets"] = {"単勝:1": 210}
            self.assertEqual((read()["per_race"], read()["net"], read()["over_budget"]), (20000,-21000,1))
            del items[key]
            self.assertEqual(read(), b)

    def test_hold_whole_pending_race_and_add_refund_once(self):
        result = dict(FUKUSHIMA, void={"5"})
        settled = pnl.race_report("202609050511", {"date": "2026-12-16", "bets": {"単勝:13": 2, "単勝:5": 1}},
                                  result=result)
        rec = {"date": "2026-12-16", "bets": {"馬連:3-13": 1, "単勝:13": 2, "単勝:5": 3}}
        pending = pnl.race_report("202609050512", rec, result=dict(result, payout={"単勝": [(("13",), 330)]}))
        b = pnl.bankroll([settled, settled, pending], today=self.day)
        self.assertEqual((b["stake"], b["payout"], b["refund"], b["pending_stake"], b["pending_races"]),
                         (900, 760, 100, 600, 1))
        self.assertEqual((b["net"], b["annual_net"], b["per_race"]), (460, 460, 20000))
        resolved = pnl.race_report("202609050512", rec, result=result)
        b = pnl.bankroll([settled, resolved], today=self.day)
        self.assertEqual((b["stake"], b["payout"], b["refund"], b["pending_stake"], b["net"]),
                         (900, 6920, 400, 0, 6020))

    def test_future_stake_reserved_and_year_change_does_not_reset_net(self):
        old = pnl.race_report("202609050511", {"date": "2026-12-16", "bets": {"単勝:13": 2}}, result=FUKUSHIMA)
        future = pnl.race_report("202706010111", {"date": "2027-01-05", "bets": {"単勝:13": 1}}, result=FUKUSHIMA)
        rows = [old, future]
        dec = pnl.bankroll(rows, today=dt.date(2026, 12, 31))
        jan = pnl.bankroll(rows, today=dt.date(2027, 1, 1))
        after = pnl.bankroll(rows, today=dt.date(2027, 1, 5))
        self.assertEqual((dec["net"], dec["annual_net"], dec["pending_stake"]), (460, 460, 100))
        self.assertEqual((jan["net"], jan["annual_net"], jan["year"]), (460, 0, 2027))
        self.assertEqual((after["net"], after["annual_net"], after["pending_stake"]), (690, 230, 0))

    def test_bad_dates_and_other_grades_excluded(self):
        for date in ("", "2026-12-32", "2027-01-01"):
            bad = pnl.race_report("202609050511", {"date":date, "bets":{"単勝:1":2}}, result=FUKUSHIMA)
            b = pnl.bankroll([bad], today=self.day)
            self.assertEqual((b["unverified"],b["net"]), (1,0))
        good = dict(bad, date="2026-12-16")
        self.is_g1.side_effect=[True,False,None]
        b=pnl.bankroll([good,dict(good,race_id="202609050512"),dict(good,race_id="202609050509")],today=self.day)
        self.assertEqual((b["excluded"],b["unverified"],b["net"],b["annual_net"]), (1,1,-200,-200))
        self.assertNotIn("balance", b)


class GradeTest(unittest.TestCase):
    def test_exact_grade(self):
        for g in ("GI","GⅠ","G1"):
            self.assertTrue(pnl.flat_g1(g,"ダート"))
        for g in ("GII","GⅢ","G1特別","JpnI","J・GI",""):
            self.assertFalse(pnl.flat_g1(g,"芝"))
        self.assertFalse(pnl.flat_g1("GI","障害"))
        self.assertIsNone(pnl.flat_g1(None, "芝"))
        ctx = dict(date="2026-12-20", grade="GI", surface="芝")
        self.assertEqual(pnl.g1_race_budget("202609050611",ctx),20000)
        for rid in ("202609050611x","202509050611","202604050611","202644050611"):
            self.assertIsNone(pnl.g1_race_budget(rid,ctx))

    def test_grade_from_same_day_card_or_confirmed_result(self):
        day,rid="2026-12-20","202609050611"
        with tempfile.TemporaryDirectory() as tmp, patch.object(pnl, "BASE", tmp):
            d=Path(tmp)/"races"/day
            d.mkdir(parents=True)
            self.assertIsNone(pnl.saved_g1(rid,day))
            p=d/"race.json"
            p.write_text(json.dumps(dict(race_id=rid,meta=dict(race_id=rid,grade="GI",dist="芝1600m"))))
            self.assertTrue(pnl.saved_g1(rid,day))
            self.assertIsNone(pnl.saved_g1("202609050612",day))
            self.assertIsNone(pnl.saved_g1(rid,"2026-12-19"))
            dest=Path(tmp)/"data"/"jra"
            dest.mkdir(parents=True)
            (dest/(day+".json")).write_text(json.dumps([dict(race_id=rid,date=day,grade="GII",surface="芝")]))
            self.assertFalse(pnl.saved_g1(rid,day))


class SourcesTest(unittest.TestCase):
    def test_triple_dead_heats_preserve_only_verified_pools(self):
        for ranks, ordered, unordered in [
            ("1134", ["1-2-3", "2-1-3"], ["3-2-1"]),
            ("1224", ["1-2-3", "1-3-2"], ["2-1-3"]),
            ("1233", ["1-2-3", "1-2-4"], ["3-1-2", "4-2-1"]),
        ]:
            rows = [{"umaban": i, "finish_raw": pos} for i, pos in enumerate(ranks, 1)]
            rows.append({"umaban": 5, "finish_raw": "取消"})
            pay = {"3連単": [{"num": k, "yen": 1500} for k in ordered],
                   "3連複": [{"num": k, "yen": 400} for k in unordered]}
            race = {"runners": rows, "payout": pay}
            def check(kind, combo=("1", "2", "3")):
                return pnl.judge(kind, combo, 2, pnl.jra_result(race))["status"]
            self.assertEqual(check("三連単"), "hit")
            self.assertEqual(check("三連複"), "hit")
            self.assertEqual(check("三連単", ("3", "2", "1")), "miss")
            pay["3連単"].pop()
            self.assertEqual(check("三連単"), "pending")  # 残った組も確定しない
            self.assertEqual(check("三連単", ("1", "2", "5")), "refund")
            self.assertEqual(check("三連複"), "hit")
            pay["3連単"].append({"num": "3-2-1", "yen": 1500})
            self.assertEqual(check("三連単"), "pending")  # 組数だけが一致
        pay["3連単"][-1]["num"] = "1-2-4"
        pay["3連複"].pop()
        self.assertEqual(check("三連単"), "hit")
        self.assertEqual(check("三連複"), "pending")
        pay["3連複"].append({"num": "2-1-3", "yen": 700})
        self.assertEqual(check("三連複"), "pending")  # 同じ組の順を変えた重複

    def test_triple_cache_rejects_extra_fragments_and_missing_or_reversed_payouts(self):
        rows = [{"umaban": n, "chakujun": r} for n, r in zip("1234", "1233")]
        pool = {"result": list("123124"), "payout": ["1,500円", "2,000円"]}
        self.assertEqual(len(pnl.cached_payout_rows("三連単", pool, rows)), 2)
        for p in (dict(pool, result=list("1231241")), dict(pool, result=list("123142")),
                  dict(pool, payout=["1,500円", "2,000円", "3,000円"]),
                  dict(pool, payout=["1,500円", "-2,000円"]), {"result": list("123"), "payout": ["1,500円"]}):
            self.assertEqual(pnl.cached_payout_rows("三連単", p, rows), [])

    def test_incomplete_dead_heat_stays_pending_only_for_affected_pool(self):
        race = {"payout": {"馬単": [{"num": "2-1", "yen": 1200}], "馬連": [{"num": "1-2", "yen": 450}]},
                "runners": [{"umaban": 3, "finish_raw": "除外"}]}
        for row in ({"num": "1-2"}, {"num": "1-2", "yen": None}, {"num": "1-2", "yen": -100},
                    {"num": "1-2", "yen": "不明"}, {"num": "1-?", "yen": 1000}):
            race["payout"]["馬単"][1:] = [row]
            result = pnl.jra_result(race)
            self.assertEqual(pnl.judge("馬単", ("1", "2"), 1, result)["status"], "pending")
            self.assertEqual(pnl.judge("馬単", ("2", "1"), 1, result)["status"], "pending")
            self.assertEqual(pnl.judge("馬単", ("3", "1"), 1, result)["status"], "refund")
            self.assertEqual(pnl.judge("馬連", ("2", "1"), 1, result)["payout"], 450)

    def test_jra_file_payouts_and_scratches(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "data", "jra"))
            race = {"race_id": "202605050911", "payout": {
                "馬連": [{"num": "5-8", "yen": 5920, "pop": 19}], "3連複": [{"num": "5-7-8", "yen": 6210, "pop": 20}],
                "3連単": [{"num": "8-5-7", "yen": 46870, "pop": 135}]},
                "runners": [{"umaban": 8, "finish": 1, "finish_raw": "1"}, {"umaban": 3, "finish": None, "finish_raw": "取消"},
                            {"umaban": 9, "finish": None, "finish_raw": "中止"}]}
            with open(os.path.join(tmp, "data", "jra", "2026-11-23.json"), "w", encoding="utf-8") as f:
                json.dump([race], f, ensure_ascii=False)
            old = pnl.BASE
            pnl.BASE = tmp
            try:
                res = pnl.result_from_jra("202605050911", "2026-11-23")
                self.assertIsNone(pnl.result_from_jra("202605050912", "2026-11-23"))
            finally:
                pnl.BASE = old
        self.assertEqual(res["void"], {"3"})                       # 取消は返還、中止は返還しない
        self.assertEqual(pnl.judge("三連複", ("8", "7", "5"), 1, res)["payout"], 6210)   # 「3連複」→「三連複」
        self.assertEqual(pnl.judge("三連単", ("8", "5", "7"), 2, res)["payout"], 93740)
        self.assertEqual(pnl.judge("馬連", ("3", "8"), 1, res)["status"], "refund")
        self.assertEqual(pnl.judge("馬連", ("8", "9"), 1, res)["status"], "miss")

    @unittest.skipUnless((ROOT / "data" / "cache" / "result_202603030511.html").exists(), "福島記念の結果ページが無い")
    def test_saved_result_page(self):
        res = pnl.result_from_cache("202603030511")
        self.assertTrue(res["final"])
        self.assertEqual(pnl.judge("馬連", ("3", "13"), 10, res)["payout"], 52000)
        self.assertEqual(pnl.judge("三連単", ("13", "3", "1"), 1, res)["payout"], 49810)

    def test_no_saved_page_means_no_fetch(self):
        self.assertIsNone(pnl.result_from_cache("209912319912"))


if __name__ == "__main__":
    unittest.main()
