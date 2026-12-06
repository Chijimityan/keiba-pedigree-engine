"""確定オッズ・払戻の取得（market_history）と発走前オッズの記録（odds_watch）（2026-11-02 追加）。

ユーザー「ではまた精度について検証して稼げるツールに」。取りすぎで race.netkeiba.com に 400 を返されたので、
400・403・429 が返ったら日のファイルを書かずに止まることも確かめる。
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import market_history as mh
import odds_watch as ow

RID = "202605041101"     # 11/1 東京1R（結果ページと確定オッズが保存済み）


class MarketHistory(unittest.TestCase):
    @unittest.skipUnless((ROOT / "data/cache" / ("odds_final_%s_t1.json" % RID)).exists(), "保存済みの確定オッズがない")
    def test_race_reads_saved_result_and_final_odds(self):
        with patch.object(mh.od, "_get", side_effect=AssertionError("通信しない")):
            r, why = mh.race({"race_id": RID, "grade": ""}, "2026-11-01")
        self.assertIsNone(why)
        self.assertEqual((r["surface"], r["distance"], r["going"], r["venue"], r["R"]), ("芝", 1400, "良", "東京", 1))
        first = next(x for x in r["runners"] if x["finish"] == 1)
        self.assertEqual((first["umaban"], first["win_odds"], first["win_pop"], first["place_min"]), (1, 2.1, 1, 1.1))
        self.assertTrue(all(x["win_odds"] == x["result_odds"] for x in r["runners"] if x["finish"]))
        self.assertTrue(r["trio"])
        self.assertEqual(r["payout"]["複勝"]["payout"][0], "110円")

    def test_collect_stops_on_block_without_writing(self):
        with tempfile.TemporaryDirectory() as d, patch.object(mh, "OUT", d), \
                patch.object(mh.nk, "race_list", return_value=[{"race_id": RID, "name": "2歳未勝利", "dist": "芝1400m"}]), \
                patch.object(mh, "race", side_effect=urllib.error.HTTPError("u", 400, "Bad Request", {}, None)), \
                patch.object(mh.time, "sleep"), contextlib.redirect_stdout(io.StringIO()) as out:
            mh.collect("2026-11-01", "2026-11-08")
            self.assertEqual(os.listdir(d), [])
        self.assertIn("400 を返したので止める", out.getvalue())

    def test_collect_skips_jump_races_and_caps_races(self):
        metas = [{"race_id": "202608041104", "name": "3歳以上障害未勝利", "dist": ""},
                 {"race_id": RID, "name": "2歳未勝利", "dist": "芝1400m"}]
        seen = []

        def fake(meta, date):
            seen.append(meta["race_id"])
            return {"surface": "芝", "race_id": meta["race_id"]}, None
        with tempfile.TemporaryDirectory() as d, patch.object(mh, "OUT", d), \
                patch.object(mh.nk, "race_list", return_value=metas), patch.object(mh, "race", side_effect=fake), \
                patch.object(mh.time, "sleep"), contextlib.redirect_stdout(io.StringIO()):
            mh.collect("2026-11-01", "2026-11-03", max_races=1)
            self.assertEqual(sorted(os.listdir(d)), ["2026-11-01.json"])      # 1レースで上限に届いたので次の日へ進まない
        self.assertEqual(seen, [RID])                                         # 障害は取りに行かない


class OddsWatch(unittest.TestCase):
    def test_schedule_and_record(self):
        metas = [{"race_id": "202608041104", "name": "3歳以上障害未勝利", "dist": "", "time": "11:15"},
                 {"race_id": RID, "name": "2歳未勝利", "dist": "芝1400m", "time": "10:00"},
                 {"race_id": "202605041102", "name": "2歳新馬", "dist": "芝1600m", "time": ""}]
        with patch.object(ow.nk, "race_list", return_value=metas):
            ev = ow.schedule("20261101")
        self.assertEqual([(e[0].strftime("%H:%M"), e[1], e[2]) for e in ev],
                         [("09:50", 10, RID), ("09:55", 5, RID), ("09:58", 2, RID)])   # 障害と発走時刻なしは入れない
        resp = {"status": "middle", "data": {"official_datetime": "2026-11-01 09:57:00", "odds": {"1": {}}}}
        with tempfile.TemporaryDirectory() as d, patch.object(ow, "OUT", d), \
                patch.object(ow.od, "_get", side_effect=[resp, OSError("通信できない")]):
            got = ow.record("20261101", 2, RID)
            saved = json.loads((Path(d) / "20261101" / ("%s_02.json" % RID)).read_text(encoding="utf-8"))
        self.assertEqual(got, {"1": "2026-11-01 09:57:00", "7": None})
        self.assertEqual(saved["odds"]["7"]["status"], "ERR")                 # 1回の失敗で止めない
        self.assertEqual(saved["lead_min"], 2)


if __name__ == "__main__":
    unittest.main()
