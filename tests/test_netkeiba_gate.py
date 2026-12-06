"""netkeiba への通信の関所（2026-11-09）：プロセスをまたいだ間隔と、止められたときの30分停止。

11/2 に毎秒1.6回×70分で全ページ400になり、解けるまで約12時間かかった。決まり「止められたら即停止して
30分以上あけて1件だけ試す」をコードで守れているかを、本物の通信なしで確かめる。
"""
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import netkeiba as nk
import odds
import result_sp


class _Resp:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


def http_error(code):
    return urllib.error.HTTPError("https://race.netkeiba.com/x", code, "err", {}, None)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(nk, "CACHE", self.tmp.name), patch.object(nk, "DELAY", 0.25),
                        patch.object(odds, "ODDS_DELAY", 0.05)]
        for p in self.patches:
            p.start()
        nk._last[0] = 0.0
        odds._last_odds[0] = 0.0
        self.err = io.StringIO()
        self.stderr = patch.object(sys, "stderr", self.err)
        self.stderr.start()

    def tearDown(self):
        self.stderr.stop()
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_spacing_is_shared_across_processes(self):
        # 別のプロセスがたった今送った（関所のファイルだけが新しい。このプロセスの _last は古い）
        Path(self.tmp.name, ".netkeiba_gate").write_text("%.6f" % time.time())
        t = time.time()
        nk.gate(0.25)
        self.assertGreaterEqual(time.time() - t, 0.2)
        t = time.time()
        nk.gate(0.25)                                   # 続けてもう1件
        self.assertGreaterEqual(time.time() - t, 0.2)

    def test_old_gate_does_not_wait(self):
        Path(self.tmp.name, ".netkeiba_gate").write_text("%.6f" % (time.time() - 60))
        t = time.time()
        nk.gate(0.25)
        self.assertLess(time.time() - t, 0.15)

    def test_future_timestamp_waits_at_most_delay(self):
        Path(self.tmp.name, ".netkeiba_gate").write_text("%.6f" % (time.time() + 3600))   # 時計が戻ったとき
        t = time.time()
        nk.gate(0.2)
        self.assertLess(time.time() - t, 0.6)

    def test_block_code_stops_every_later_request(self):
        for code in (400, 403, 429):
            with self.subTest(code=code):
                Path(self.tmp.name, ".netkeiba_block.json").unlink(missing_ok=True)
                with patch.object(nk.urllib.request, "urlopen", side_effect=http_error(code)):
                    with self.assertRaises(urllib.error.HTTPError):
                        nk.fetch("https://race.netkeiba.com/race/result.html?race_id=1", "a_%d.html" % code, "utf-8")
                b = nk.blocked()
                self.assertEqual(b["code"], code)
                self.assertGreater(b["until"], time.time() + 29 * 60)
                # 止めている間は通信しない（urlopen を呼ばない）。OSError の仲間なので保存済みに切り替える処理が動く
                with patch.object(nk.urllib.request, "urlopen", side_effect=AssertionError("通信した")):
                    with self.assertRaises(nk.Blocked) as cm:
                        nk.fetch("https://race.netkeiba.com/race/shutuba.html?race_id=2", "b_%d.html" % code, "utf-8")
                    self.assertIsInstance(cm.exception, OSError)
                    with self.assertRaises(nk.Blocked):
                        odds._get("202605050211", 1)
                    with self.assertRaises(nk.Blocked):
                        result_sp.result("202605050211", force=True)

    def test_saved_pages_are_still_read_while_blocked(self):
        Path(self.tmp.name, "result_x.html").write_text("保存済み")
        nk.note_error(http_error(400), "u")
        with patch.object(nk.urllib.request, "urlopen", side_effect=AssertionError("通信した")):
            self.assertEqual(nk.fetch("https://race.netkeiba.com/x", "result_x.html", "utf-8"), "保存済み")

    def test_block_expires_and_next_request_is_the_trial(self):
        Path(self.tmp.name, ".netkeiba_block.json").write_text(json.dumps({"code": 400, "until": time.time() - 1}))
        self.assertIsNone(nk.blocked())
        with patch.object(nk.urllib.request, "urlopen", return_value=_Resp("ok".encode())) as net:
            self.assertEqual(nk.fetch("https://race.netkeiba.com/y", "y.html", "utf-8"), "ok")
            self.assertEqual(net.call_count, 1)

    def test_other_errors_do_not_stop(self):
        for code in (404, 500, 503):
            with patch.object(nk.urllib.request, "urlopen", side_effect=http_error(code)):
                with self.assertRaises(urllib.error.HTTPError):
                    nk.fetch("https://race.netkeiba.com/z", "z_%d.html" % code, "utf-8")
            self.assertIsNone(nk.blocked())

    def test_odds_and_sp_result_report_block(self):
        with patch.object(odds.urllib.request, "urlopen", side_effect=http_error(429)):
            with self.assertRaises(urllib.error.HTTPError):
                odds._get("202605050211", 1)
        self.assertEqual(nk.blocked()["code"], 429)
        Path(self.tmp.name, ".netkeiba_block.json").unlink()
        with patch.object(nk.urllib.request, "urlopen", side_effect=http_error(403)):
            with self.assertRaises(urllib.error.HTTPError):
                result_sp.result("202605050211", force=True)
        self.assertEqual(nk.blocked()["code"], 403)

    def test_race_list_uses_saved_list_while_blocked(self):
        saved = (ROOT / "data/cache/racelist_20261108.html")
        if not saved.exists():
            self.skipTest("保存済みの一覧がない")
        Path(self.tmp.name, "racelist_20261108.html").write_bytes(saved.read_bytes())
        os.utime(Path(self.tmp.name, "racelist_20261108.html"), (0, 0))        # 古い一覧＝取り直しの対象
        nk.note_error(http_error(400), "u")
        with patch.object(nk.urllib.request, "urlopen", side_effect=AssertionError("通信した")):
            races = nk.race_list("20261108")
        self.assertTrue(races)


if __name__ == "__main__":
    unittest.main()
