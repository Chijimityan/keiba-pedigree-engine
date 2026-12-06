"""再同期でレース名が変わったとき、古い名前の出馬表が残らないこと（2026-10-31 追加）。

11/1東京9Rは枠順確定の再同期で「紅葉S」→「紅葉ステークス」になり、古いファイル（枠順なし）が残って
api.race_file が古い方を読んでいた。
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_race  # noqa: E402  __main__ で守られている


class RetireRenamed(unittest.TestCase):
    def test_old_name_moves_to_replaced_and_others_stay(self):
        with tempfile.TemporaryDirectory() as d:
            def put(stem, rid):
                with open(os.path.join(d, stem + ".json"), "w", encoding="utf-8") as fp:
                    json.dump({"race_id": rid, "horses": []}, fp)
                with open(os.path.join(d, stem + ".md"), "w", encoding="utf-8") as fp:
                    fp.write(stem)
            put("東京09R_紅葉S", "202605041109")
            put("東京09R_紅葉ステークス", "202605041109")
            put("東京10R_ノベンバーS", "202605041110")
            with open(os.path.join(d, "東京09R_紅葉S_result.json"), "w", encoding="utf-8") as fp:
                json.dump({"race_id": "202605041109"}, fp)
            fetch_race._retire_renamed(d, "202605041109", "東京09R_紅葉ステークス")
            left = sorted(x for x in os.listdir(d) if not x.startswith("."))
            self.assertEqual(left, ["東京09R_紅葉S_result.json", "東京09R_紅葉ステークス.json", "東京09R_紅葉ステークス.md",
                                    "東京10R_ノベンバーS.json", "東京10R_ノベンバーS.md"])
            self.assertEqual(sorted(os.listdir(os.path.join(d, ".replaced"))), ["東京09R_紅葉S.json", "東京09R_紅葉S.md"])

    def test_same_name_is_untouched(self):
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "京都11R_ファンタジーS.json"), "w", encoding="utf-8") as fp:
                json.dump({"race_id": "202608041011"}, fp)
            fetch_race._retire_renamed(d, "202608041011", "京都11R_ファンタジーS")
            self.assertEqual(os.listdir(d), ["京都11R_ファンタジーS.json"])


if __name__ == "__main__":
    unittest.main()
