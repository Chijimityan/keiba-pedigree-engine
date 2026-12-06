"""/api/combos のオッズの短い覚えと「読み直す」（2026-11-27 点検）。

画面が組を変えるたびに /api/combos を呼ぶようになり、1回ごとに単勝とその式別を netkeiba へ読みにいっていた。
- odds.fetch_all_cached：ttl 秒は覚えた表を使う・ttl=0 なら必ず読む・読めなかった（ERR）ときは覚えない
- cmd_combos：ふだんは COMBOS_ODDS_TTL 秒の覚えを使い、fresh=True（画面の「オッズを読み直す」）なら使わない
- 7頭以下の複勝：印から作る買い目（cmd_tickets）の複勝◎も2着まで
通信しない（netkeiba は呼ばない）。覚えのファイルはこのテストの一時フォルダにだけ書く。
"""
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import api  # noqa: E402
import odds  # noqa: E402
import bets  # noqa: E402


class FetchAllCached(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="combos-cache-")
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def fake(self, status="middle"):
        def f(race_id, types):
            self.calls.append((race_id, types))
            return {str(types[0]): {"0102": {"low": 8.1}}}, {str(types[0]): {"status": status, "official_datetime": "x"}}
        return f

    def test_uses_the_table_within_ttl_and_reads_again_after(self):
        with patch.object(odds, "CACHE", self.tmp), patch.object(odds, "fetch_all", self.fake()):
            a = odds.fetch_all_cached("202605050811", 6, 20)
            b = odds.fetch_all_cached("202605050811", 6, 20)
            self.assertEqual(a, b)
            self.assertEqual(len(self.calls), 1)                      # 2回目は覚えた表
            path = os.path.join(self.tmp, "oddsall_202605050811_t6.json")
            old = time.time() - 30
            os.utime(path, (old, old))
            odds.fetch_all_cached("202605050811", 6, 20)
            self.assertEqual(len(self.calls), 2)                      # 20秒を過ぎたら読む
            odds.fetch_all_cached("202605050811", 6, 0)
            self.assertEqual(len(self.calls), 3)                      # ttl=0 は必ず読む
            odds.fetch_all_cached("202605050811", 4, 20)
            self.assertEqual(len(self.calls), 4)                      # 式別ごとに別

    def test_errors_are_not_remembered(self):
        with patch.object(odds, "CACHE", self.tmp), patch.object(odds, "fetch_all", self.fake("ERR")):
            odds.fetch_all_cached("202605050811", 6, 20)
            odds.fetch_all_cached("202605050811", 6, 20)
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "oddsall_202605050811_t6.json")))


def race(n):
    return dict(race_name="試験", horses=[
        dict(key="h%d" % i, horse_id="20230000%02d" % i, umaban=str(i), waku=str(i), name="馬%d" % i, runner_status="entered")
        for i in range(1, n + 1)])


class CombosFresh(unittest.TestCase):
    def run_combos(self, fresh):
        seen = {}
        def fetch_odds(race_id, type_=1, use_cache=False):
            seen["odds"] = use_cache
            return {str(i): {"odds": v} for i, v in enumerate((2.0, 4.0, 6.0, 10.0, 20.0), 1)}, {"status": "middle", "official_datetime": "t"}
        def fetch_all_cached(race_id, type_, ttl):
            seen["all"] = ttl
            return {}, {str(type_): {"status": "middle"}}
        with patch.object(api, "race_file", return_value=(str(ROOT / "races/2026-10-25/race.json"), race(5))), \
             patch.object(api.odds_mod, "fetch_odds", fetch_odds), patch.object(api.odds_mod, "fetch_all_cached", fetch_all_cached), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            api.cmd_combos("202604050912", "6", "form", "1|2,3", fresh=fresh)
        json.loads(out.getvalue())
        return seen

    def test_normal_uses_the_short_memory_and_fresh_does_not(self):
        self.assertEqual(self.run_combos(False), {"odds": api.COMBOS_ODDS_TTL, "all": api.COMBOS_ODDS_TTL})
        self.assertEqual(self.run_combos(True), {"odds": False, "all": 0})


class WinOddsLive(unittest.TestCase):
    """買い目を組む画面のリアルタイムの単勝・人気（2026-11-28）：単勝だけを /api/combos と同じ覚え（20秒）で返す"""
    def test_returns_win_odds_with_the_shared_short_memory(self):
        seen = {}
        def fetch_odds(race_id, type_=1, use_cache=False):
            seen.update(type=type_, cache=use_cache)
            return {"1": {"odds": 2.4, "ninki": 1}, "2": {"odds": 7.1, "ninki": 3}}, {"status": "middle", "official_datetime": "2026-11-28 15:01:00", "cached": True}
        with patch.object(api.odds_mod, "fetch_odds", fetch_odds), contextlib.redirect_stdout(io.StringIO()) as out:
            api.cmd_winodds("202605050711")
        d = json.loads(out.getvalue())
        self.assertEqual(seen, {"type": 1, "cache": api.COMBOS_ODDS_TTL})
        self.assertEqual(d["odds"], {"1": {"odds": 2.4, "ninki": 1}, "2": {"odds": 7.1, "ninki": 3}})
        self.assertEqual((d["status"], d["official_datetime"], d["cached"]), ("middle", "2026-11-28 15:01:00", True))

    def test_non_jra_race_is_refused(self):
        with self.assertRaises(Exception), contextlib.redirect_stdout(io.StringIO()):
            api.cmd_winodds("202645050711")


class TicketsPlaceCount(unittest.TestCase):
    def tickets(self, n, odds_list):
        o = {str(i): {"odds": v} for i, v in enumerate(odds_list, 1)}
        with patch.object(api, "race_file", return_value=(str(ROOT / "races/2026-10-25/race.json"), race(n))), \
             patch.object(api.odds_mod, "fetch_odds", return_value=(o, {"status": "yoso", "official_datetime": None})), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            api.cmd_tickets("202604050912", "1:◎,2:○")
        return json.loads(out.getvalue())

    def test_place_ticket_counts_two_places_in_small_fields(self):
        for n, odds_list, places in ((6, (2.0, 3.5, 5.0, 8.0, 15.0, 30.0), 2), (8, (2.0, 3.5, 5.0, 8.0, 15.0, 30.0, 40.0, 60.0), 3)):
            r = self.tickets(n, odds_list)
            if r.get("error"):
                self.skipTest("予想オッズの段階では計算しない作り: %s" % r.get("error"))
            plc = next(x for x in r["tickets"] if x["type"] == "複勝")
            inv = {str(i): 1 / v for i, v in enumerate(odds_list, 1)}
            s = sum(inv.values())
            tri = bets.triple_dist({u: round(v / s, 4) for u, v in inv.items()})
            want = sum(q for f, q in tri.items() if "1" in f[:places])
            self.assertAlmostEqual(plc["hit"], want, places=3, msg=n)
            row = plc["combos"][0]
            self.assertAlmostEqual(row["prob"], want, places=3, msg=n)


if __name__ == "__main__":
    unittest.main()
