"""原本を変更せず、版を照合した監査情報だけをCLI取り込みへ追加する。"""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import import_stallion_book as ib


MD = """# テスト産駒
## 距離別成績
| 路面 | 距離 | 着度数 | 複勝率 |
|---|---|---|---|
| 芝 | 2500〜 | 2-1-1／10 | 40.0% |
## 勝利数上位コース
| 順 | コース | 着度数 |
|---|---|---|
| 1 | 京都芝3000 | 14-13-52／85 |
## 未取得の項目
1. 未入手の図
"""


class StallionAuditTests(unittest.TestCase):
    def setUp(self):
        temp_root = ROOT / "debug/2026-10-24/stallion-import/tmp"
        temp_root.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=temp_root)
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.src = self.base / "sources/stallions"
        self.dst = self.base / "data/stallions"
        self.src.mkdir(parents=True)

    def source(self, name="テスト", raw=None):
        path = self.src / (name + ".md")
        path.write_bytes(MD.encode("utf-8") if raw is None else raw)
        return path

    def audit(self, path, **overrides):
        audit = {"source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                 "missing": [], "warnings": []}
        audit.update(overrides)
        path.with_suffix(".audit.json").write_text(json.dumps(audit, ensure_ascii=False), encoding="utf-8")
        return audit

    def run_cli(self, *args):
        with patch.multiple(ib, BASE=str(self.base), SRC=str(self.src), DST=str(self.dst)), \
                patch.object(sys, "argv", ["import_stallion_book.py", *map(str, args)]), \
                contextlib.redirect_stdout(io.StringIO()):
            ib.main()

    def result(self, name="テスト"):
        return json.loads((self.dst / (name + ".json")).read_text(encoding="utf-8"))

    def test_no_sidecar_preserves_previous_cli_output_and_original_bytes(self):
        """監査を使わない従来入力へ新しい項目や改行の差を持ち込まない。"""
        raw = MD.replace("\n", "\r\n").encode("utf-8")
        path = self.source(raw=raw)
        expected = ib.parse(MD, "テスト")
        expected["source_file"] = "sources/stallions/テスト.md"
        self.run_cli(path)
        self.assertEqual((self.dst / "テスト.json").read_bytes(),
                         json.dumps(expected, ensure_ascii=False, indent=1).encode("utf-8"))
        self.assertEqual(path.read_bytes(), raw)

    def test_audit_only_adds_deduplicated_notes_preserving_numeric_data(self):
        """既存の欠測・警告へ追記し、原文・率・母数を変えない。"""
        path = self.source()
        baseline = ib.parse(MD, "テスト")
        warning = baseline["warnings"][0]
        self.audit(path, missing=["未入手の図", "ページ未取得", "ページ未取得"],
                   warnings=[warning, "原典の分母不整合", "原典の分母不整合"])
        original = path.read_bytes()
        self.run_cli(path)
        result = self.result()
        self.assertEqual(result["missing"], ["未入手の図", "ページ未取得"])
        self.assertEqual(result["warnings"], [warning, "原典の分母不整合"])
        result["source_file"] = None
        result["missing"] = baseline["missing"]
        result["warnings"] = baseline["warnings"]
        self.assertEqual(result, baseline)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(ib.parse(MD, "テスト"), baseline)

    def test_hash_mismatch_does_not_overwrite_existing_output(self):
        """別版の監査ファイルがあれば古い保存JSONを保持して失敗する。"""
        path = self.source()
        self.audit(path, source_sha256="0" * 64)
        self.dst.mkdir(parents=True)
        output = self.dst / "テスト.json"
        output.write_bytes(b'{"keep": true}')
        with self.assertRaisesRegex(ValueError, "audit.json.*原本MDと一致しません"):
            self.run_cli(path)
        self.assertEqual(output.read_bytes(), b'{"keep": true}')

    def test_hash_uses_bytes_before_universal_newline_conversion(self):
        """CRLFの原本へLF版のハッシュを流用できない。"""
        path = self.source(raw=MD.replace("\n", "\r\n").encode("utf-8"))
        self.audit(path, source_sha256=hashlib.sha256(MD.encode("utf-8")).hexdigest())
        with self.assertRaisesRegex(ValueError, "一致しません"):
            self.run_cli(path)
        self.assertFalse(self.dst.exists())
        self.audit(path)
        self.run_cli(path)
        self.assertEqual(self.result()["source_markdown"], MD)

    def test_invalid_audit_shapes_are_errors_before_any_output(self):
        """監査データの型違いを空欄や正常値として隠さない。"""
        path = self.source()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        invalid = [[], None, {}, {"source_sha256": 123}, {"source_sha256": "x" * 64},
                   {"source_sha256": digest, "missing": "未取得"},
                   {"source_sha256": digest, "warnings": [None]},
                   {"source_sha256": digest, "missing": [False]},
                   {"source_sha256": digest, "warning": []}]
        for audit in invalid:
            with self.subTest(audit=audit):
                path.with_suffix(".audit.json").write_text(json.dumps(audit), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "audit.json"):
                    self.run_cli(path)
                self.assertFalse(self.dst.exists())

    def test_malformed_json_is_explicit_error(self):
        """壊れたJSONを無い監査として取り込まない。"""
        path = self.source()
        path.with_suffix(".audit.json").write_text("{broken", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "監査JSONを読めません"):
            self.run_cli(path)
        self.assertFalse(self.dst.exists())

    def test_all_validates_later_source_before_writing_earlier_source(self):
        """--allで後半が不正でも前半のデータだけを更新しない。"""
        first = self.source("A")
        second = self.source("B")
        self.audit(first, missing=["追加監査"])
        self.audit(second, source_sha256="0" * 64)
        self.dst.mkdir(parents=True)
        for name in ("A", "B"):
            (self.dst / (name + ".json")).write_bytes(b"unchanged")
        with self.assertRaisesRegex(ValueError, "B.audit.json"):
            self.run_cli("--all")
        for name in ("A", "B"):
            self.assertEqual((self.dst / (name + ".json")).read_bytes(), b"unchanged")

    def test_hash_only_audit_has_no_effect_on_previous_output(self):
        """任意の配列が省略されても出力へ空の項目を増やさない。"""
        path = self.source()
        path.with_suffix(".audit.json").write_text(json.dumps({
            "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest().upper()}), encoding="utf-8")
        self.run_cli(path)
        expected = ib.parse(MD, "テスト")
        expected["source_file"] = "sources/stallions/テスト.md"
        self.assertEqual(self.result(), expected)


if __name__ == "__main__":
    unittest.main()
