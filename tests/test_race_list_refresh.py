"""開催日のレース一覧を取り直す条件（2026-11-02 追加）。

月曜に開いた土曜の一覧（特別登録の15レース）を、出馬投票のあとも使い続けていた。今日以降の日は30分で取り直し、
過去の日は前日より前に取った一覧だけ一度取り直す。取り直せなければ保存済みを使う。
"""
from datetime import datetime, timedelta
from pathlib import Path
import os
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import netkeiba as nk

PAGE = ('<dl class="RaceList_DataList"><p class="RaceList_DataTitle">5回 東京 1日目</p>'
        '<li class="RaceList_DataItem"><a href="?race_id=202605050101">1R</a></li></dl>')


def day(offset):
    return (datetime.now(nk.JST) + timedelta(days=offset)).strftime("%Y%m%d")


class RaceListRefresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        self.calls = []
        p = patch.object(nk, "CACHE", self.dir)
        p.start()
        self.addCleanup(p.stop)

    def cached(self, date, fetched):
        path = os.path.join(self.dir, "racelist_%s.html" % date)
        Path(path).write_text(PAGE, encoding="utf-8")
        os.utime(path, (fetched, fetched))

    def forced(self, date, fail=False):
        def fake(url, key, encoding, force=False):
            self.calls.append(force)
            if force and fail:
                raise OSError("通信できない")
            return PAGE
        with patch.object(nk, "fetch", side_effect=fake):
            rows = nk.race_list(date)
        self.assertEqual([r["race_id"] for r in rows], ["202605050101"])
        return self.calls[0]

    def test_coming_days_refresh_after_ttl(self):
        self.cached(day(5), time.time() - 60)
        self.assertFalse(self.forced(day(5)))                          # 取ったばかり
        self.calls.clear()
        self.cached(day(5), time.time() - nk.LIST_TTL - 60)
        self.assertTrue(self.forced(day(5)))                           # 30分たった
        self.calls.clear()
        self.cached(day(0), time.time() - nk.LIST_TTL - 60)
        self.assertTrue(self.forced(day(0)))                           # 今日も同じ

    def test_past_days_refresh_once_if_taken_before_the_eve(self):
        d = day(-5)
        eve = datetime.strptime(d, "%Y%m%d").replace(tzinfo=nk.JST) - timedelta(days=1)
        self.cached(d, eve.timestamp() - 3600)
        self.assertTrue(self.forced(d))                                # 前々日までに取った一覧（全レースが載る前）
        self.calls.clear()
        self.cached(d, eve.timestamp() + 3600)
        self.assertFalse(self.forced(d))                               # 前日以降に取った一覧はそのまま

    def test_no_cache_fetches_and_failure_keeps_saved_list(self):
        self.assertFalse(self.forced(day(3)))                          # 保存なし：普通に取る
        self.calls.clear()
        self.cached(day(3), time.time() - nk.LIST_TTL - 60)
        self.forced(day(3), fail=True)
        self.assertEqual(self.calls, [True, False])                    # 取り直せなければ保存済み


if __name__ == "__main__":
    unittest.main()
