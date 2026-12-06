"""あなたの収支（scripts/pnl.py）：「買った」で記録した馬券の使った額・払戻・差し引き（2026-11-21）。

ユーザー「血統エンジンさ、いくら負けたか？とかまで記録できるようにしたい」。記録は bought:<race_id>
（{"at","date","label","bets":{"馬連:3-13": 口数}}、1口100円）。結果は JRA公式の data/jra/<日付>.json → 保存済みの
結果ページの順に読み、通信しない。取消・除外を含む買い目は返還、競走中止は返還しない。
"""
import json
import os
import sys
import tempfile
import unittest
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


class RaceAndTotalsTest(unittest.TestCase):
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


class SourcesTest(unittest.TestCase):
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
