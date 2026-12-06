"""当日のレースの結果を取りに行く条件（api._race_result）。通信しない。
2026-11-01 ユーザー「あと当日のレース結果も見れるように反映して」。"""
import datetime as dt
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import api
import fetch_result

JST = dt.timezone(dt.timedelta(hours=9))
FINAL = {"provisional": False, "rows": [], "payout": {}}


def post_in(minutes):
    """今から minutes 分ずらした発走（保存フォルダの日付と出馬表の時刻の形）。"""
    t = dt.datetime.now(JST) + dt.timedelta(minutes=minutes)
    return t.strftime("%Y-%m-%d"), t.strftime("%H:%M")


class RaceResultTest(unittest.TestCase):
    def case(self, minutes, cached, age=0):
        """cached：保存済みの結果（取り直したあとの値があれば [前, 後]）。age：保存済みページの古さ（秒）。"""
        calls, seq = [], list(cached) if isinstance(cached, list) else [cached]
        with patch.object(fetch_result, "result", side_effect=lambda rid, force=False: calls.append(force) or {}), \
             patch.object(api, "_cached_result", side_effect=lambda rid: seq.pop(0) if len(seq) > 1 else seq[0]), \
             patch.object(api.os.path, "getmtime", return_value=time.time() - age):
            out = api._race_result("202605041101", *post_in(minutes))
        return calls, out

    def test_before_post_reads_saved_only(self):
        self.assertEqual(self.case(+10, None), ([], None))

    def test_waits_three_minutes_after_post(self):
        self.assertEqual(self.case(-1, None)[0], [])

    def test_finished_race_without_result_is_fetched(self):
        calls, out = self.case(-10, [None, FINAL])
        self.assertEqual(calls, [True])
        self.assertIs(out, FINAL)

    def test_provisional_is_refetched_after_a_minute(self):
        prov = {"provisional": True, "posted": True}
        self.assertEqual(self.case(-10, prov, age=30)[0], [])
        self.assertEqual(self.case(-10, prov, age=90)[0], [True])

    def test_final_result_is_not_refetched(self):
        self.assertEqual(self.case(-10, FINAL)[0], [])

    def test_old_race_is_not_fetched(self):
        self.assertEqual(self.case(-60 * 30, None)[0], [])

    def test_unknown_post_time_reads_saved_only(self):
        with patch.object(fetch_result, "result") as f, patch.object(api, "_cached_result", return_value=None):
            self.assertIsNone(api._race_result("202605041101", "2026-11-01", ""))
        f.assert_not_called()

    def test_fetch_error_falls_back_to_saved(self):
        with patch.object(fetch_result, "result", side_effect=OSError("offline")), \
             patch.object(api, "_cached_result", return_value=None):
            self.assertIsNone(api._race_result("202605041101", *post_in(-10)))


if __name__ == "__main__":
    unittest.main()
