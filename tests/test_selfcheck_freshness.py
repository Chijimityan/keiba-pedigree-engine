"""自己診断の「開催のあとの更新」と「netkeiba の通信停止」の項目（2026-11-09）。"""
import datetime
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import form_rating as fr
import netkeiba as nk
import selfcheck as sc


class FreshnessTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        (base / "data" / "jra").mkdir(parents=True)
        (base / "data" / "cache").mkdir()
        for d in ("2026-11-07", "2026-11-08"):
            (base / "data" / "jra" / (d + ".json")).write_text("[]")
        self.base = base
        self.patches = [patch.object(sc, "BASE", str(base)), patch.object(fr, "BASE", base),
                        patch.object(nk, "CACHE", str(base / "data" / "cache"))]
        for p in self.patches:
            p.start()
        sc.OK.clear(); sc.WARN.clear(); sc.NG.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()
        sc.OK.clear(); sc.WARN.clear(); sc.NG.clear()

    def rating(self, through):
        (self.base / "data" / "form_rating.json").write_text(json.dumps({"through": through}))

    def texts(self):
        return [str(x) for x in sc.WARN], [str(x) for x in sc.OK]

    def test_up_to_date(self):
        self.rating("2026-11-08")
        sc.check_freshness(datetime.date(2026, 11, 10))           # 火曜：月曜は開催なし
        warns, oks = self.texts()
        self.assertEqual(warns, [])
        self.assertTrue(any("力の点は 2026-11-08 まで" in x for x in oks))
        self.assertTrue(any("止めていない" in x for x in oks))

    def test_weekend_results_missing(self):
        self.rating("2026-11-08")
        sc.check_freshness(datetime.date(2026, 11, 16))           # 11/14・15 の結果がまだない
        warns, _ = self.texts()
        self.assertTrue(any("2026-11-14・2026-11-15" in x and "form_rating.py update" in x for x in warns))

    def test_rating_older_than_results(self):
        self.rating("2026-11-07")
        sc.check_freshness(datetime.date(2026, 11, 10))
        warns, _ = self.texts()
        self.assertTrue(any("form_rating.py build" in x for x in warns))

    def test_netkeiba_block_is_reported(self):
        self.rating("2026-11-08")
        (self.base / "data" / "cache" / ".netkeiba_block.json").write_text(
            json.dumps({"code": 400, "until": time.time() + 600, "until_jst": "2026-11-09 18:00"}))
        sc.check_freshness(datetime.date(2026, 11, 10))
        warns, _ = self.texts()
        self.assertTrue(any("400" in x and "2026-11-09 18:00" in x for x in warns))


if __name__ == "__main__":
    unittest.main()
