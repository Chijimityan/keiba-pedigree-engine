"""日付指定が対象フォルダを飛ばして診断成功と表示する事故を防ぐ。"""
import contextlib
import io
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import selfcheck


class SelfcheckDateTests(unittest.TestCase):
    def test_both_date_formats_check_the_real_folders(self):
        with contextlib.ExitStack() as stack:
            for name in ('check_imports', 'check_rules', 'check_data_files', 'check_api',
                         'check_ev_baseline', 'check_web'):
                stack.enter_context(patch.object(selfcheck, name))
            check = stack.enter_context(patch.object(selfcheck, 'check_races'))
            stack.enter_context(patch.object(sys, 'argv', ['selfcheck.py', '20261003', '2026-10-04']))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.assertEqual(selfcheck.main(), 0)
            check.assert_called_once_with(['2026-10-03', '2026-10-04'])

    def test_invalid_date_cannot_pass_empty_diagnosis(self):
        with patch.object(sys, 'argv', ['selfcheck.py', '20261099']), \
             patch.object(selfcheck, 'check_imports') as imports, \
             contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(selfcheck.main(), 2)
            imports.assert_not_called()


if __name__ == '__main__':
    unittest.main()
