"""馬場照合の回帰検査が、資料名の並び順や簡易版の欠測を誤判定しない。"""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tests"))
import regress
import stallionbook


class RegressionBabaSourceTests(unittest.TestCase):
    def setUp(self):
        tmp = ROOT / "debug/2026-10-25/import12/tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        self.temp = tempfile.TemporaryDirectory(dir=tmp)
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.books = self.base / "data/stallions"
        self.books.mkdir(parents=True)
        cache = self.base / "data/cache"
        cache.mkdir()
        (cache / "past_test.html").write_text('<div class="Data05">稍重</div>')
        for name, value in (("アジアエクスプレス", {"layout": "compact"}),
                            ("キズナ", {"baba": [
                                {"surface": "芝", "state": state, "n": 10,
                                 "win": 0.1, "top3": 0.3}
                                for state in ("良", "稍重", "重", "不良")]})):
            (self.books / (name + ".json")).write_text(
                json.dumps({"name": name, **value}, ensure_ascii=False))

    def run_check(self):
        with patch.object(regress, "BASE", str(self.base)), \
                patch.object(stallionbook, "DIR", str(self.books)), \
                patch.object(stallionbook, "_DB", None):
            return regress.check_baba_abbreviation_expanded({})

    def test_first_alphabetical_book_can_be_compact(self):
        """新しい簡易版が名前順の先頭になっても照合失敗にしない。"""
        result = self.run_check()
        self.assertEqual([kind for kind, _ in result], ["ok", "ok"])

    def test_real_lookup_failure_still_fails(self):
        """選び方を直した後も、存在する馬場を引けない実装不具合は見逃さない。"""
        with patch.object(stallionbook, "look", return_value=None):
            result = self.run_check()
        self.assertTrue(any(kind == "ng" and "稍重" in message for kind, message in result))

    def test_compact_only_reports_missing_coverage(self):
        """未掲載の4馬場を『道悪』から補完せず、未検証として示す。"""
        (self.books / "キズナ.json").unlink()
        result = self.run_check()
        self.assertEqual([kind for kind, _ in result], ["ok", "skip"])
        self.assertIn("資料がなく", result[-1][1])

    def test_race_files_ignore_generated_outputs(self):
        """確定結果を保存しても、出馬表を二重解析したり結果JSONを入力にしない。"""
        day = self.base / "races/2026-10-25"
        day.mkdir(parents=True)
        for name in ("京都01R_未勝利.json", "202608040901_result.json", "京都01R_未勝利_predicted.json"):
            (day / name).write_text('{}')
        with patch.object(regress, "BASE", str(self.base)):
            self.assertEqual(regress.race_files("2026-10-25"), [str(day / "京都01R_未勝利.json")])


if __name__ == "__main__":
    unittest.main()
