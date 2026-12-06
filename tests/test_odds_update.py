"""オッズは発売中の最新（action=update）を使う（2026-10-31 追加）。通信なし。

10/31 東京6R：action=init は 11:35:49 の値（単勝1番27.3倍）のまま、action=update は 11:58:29（26.0倍）を返した。
予想・発走前保存・買い目のオッズが30〜50分前の値になっていた。
"""
import io
import json
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import odds  # noqa: E402


def reply(status, when, block):
    return {"status": status, "data": {"official_datetime": when, "odds": block}}


class FakeNet:
    def __init__(self, by_action):
        self.by_action, self.urls = by_action, []

    def __call__(self, req, timeout=30):
        url = req.full_url
        self.urls.append(url)
        action = url.rsplit("action=", 1)[1]
        body = json.dumps(self.by_action[action]).encode()
        resp = io.BytesIO(body)
        resp.__enter__ = lambda *a: resp
        resp.__exit__ = lambda *a: False
        return resp


class UseUpdate(unittest.TestCase):
    def run_fetch(self, net, fn):
        with patch.object(odds.urllib.request, "urlopen", net), patch.object(odds, "_throttle", lambda: None):
            return fn()

    def test_update_is_used_when_it_has_odds(self):
        net = FakeNet({"update": reply("middle", "2026-10-31 11:58:29", {"1": {"01": ["26.0", "", "10"]}, "2": {"01": ["5.9", "9.2", "11"]}}),
                       "init": reply("middle", "2026-10-31 11:35:49", {"1": {"01": ["27.3", "0", "10"]}})})
        o, meta = self.run_fetch(net, lambda: odds.fetch_odds("202605041006", 1))
        self.assertEqual(o, {"1": {"odds": 26.0, "ninki": 10}})
        self.assertEqual(meta["official_datetime"], "2026-10-31 11:58:29")
        self.assertEqual(len(net.urls), 1)
        self.assertTrue(net.urls[0].endswith("action=update"))

    def test_falls_back_to_init_when_update_is_ng(self):
        net = FakeNet({"update": {"status": "NG", "reason": "empty"},
                       "init": reply("yoso", "2026-10-30 18:00:00", {"1": {"01": ["3.1", "0", "1"]}})})
        o, meta = self.run_fetch(net, lambda: odds.fetch_odds("202605041006", 1))
        self.assertEqual(o["1"]["odds"], 3.1)
        self.assertEqual(meta["status"], "yoso")
        self.assertEqual([u.rsplit("action=", 1)[1] for u in net.urls], ["update", "init"])

    def test_fetch_all_keeps_ranges_from_update(self):
        net = FakeNet({"update": reply("middle", "2026-10-31 11:58:29", {"5": {"0102": ["97.7", "98.8", "71"]}}),
                       "init": reply("middle", "2026-10-31 11:35:49", {"5": {"0102": ["90.0", "95.0", "70"]}})})
        table, meta = self.run_fetch(net, lambda: odds.fetch_all("202605041006", types=(5,)))
        self.assertEqual(table["5"]["0102"], {"low": 97.7, "high": 98.8, "ninki": 71})
        self.assertEqual(meta["5"]["official_datetime"], "2026-10-31 11:58:29")


if __name__ == "__main__":
    unittest.main()
