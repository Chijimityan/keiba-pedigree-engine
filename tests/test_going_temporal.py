"""人気補正の参照母集団にも対象日を適用する。通信・索引原本の更新はしない。"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import going_aptitude as ga


def row(date, finish, hid, sire="父A"):
    return dict(zip(ga.COLUMNS, [date, "芝", 2000, "重", finish, 10, 1,
                                sire, "母父B", hid, "r" + hid]))


class TemporalBaseline(unittest.TestCase):
    def setUp(self):
        self.prior = [row("2026-01-01", 1, "a"), row("2026-01-02", 9, "b", "父B")]
        self.race = {"horses": [{"key": "a", "horse_id": "a", "pedigree": {
            "gen1": [{"name": "父A"}, None], "gen2": [None, None, {"name": "母父B"}, None]},
            "past": [{"date": "2026-01-01", "place": "東京", "surface": "芝", "distance": 2000,
                      "baba": "重", "chakujun": 1, "n_field": 10, "ninki": 1}]}]}

    def index(self, folder, future_finish, *, as_of=None):
        runs = self.prior + [row("2026-02-01", future_finish, "c"),
                             row("2026-03-01", future_finish, "d")]
        path = Path(folder) / (str(future_finish) + ".json")
        path.write_text(json.dumps({"built_at": "fixture", "stats": {"indexed_runs": 4, "horses": 4},
                                    "columns": ga.COLUMNS, "runs": [[r[c] for c in ga.COLUMNS] for r in runs],
                                    "baseline": ga.baseline_table(runs)}), encoding="utf-8")
        return ga.load(path) if as_of is None else ga.load(path, as_of=as_of)

    def test_future_and_target_day_outcomes_do_not_change_race_reference(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as folder:
            results = [ga.for_race(self.race, "2026-02-01", context={"surface": "芝"},
                                   index=self.index(folder, finish)) for finish in (1, 9)]
        self.assertEqual(results[0]["horses"], results[1]["horses"])
        for result in results:
            horse = result["horses"]["a"]
            self.assertEqual(horse["own"]["wet"]["expected_top3"], 0.5)
            self.assertEqual(horse["sire"]["going"]["inside"]["expected_top3"], 0.5)
            self.assertEqual(horse["sire"]["matched_runs"], 1)
            self.assertEqual(result["index"]["last_date"], "2026-01-02")

    def test_condition_profile_recomputes_expected_from_full_prior_population(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as folder:
            a, b = (self.index(folder, finish) for finish in (1, 9))
        profiles = [ga.condition_profile(index["by"]["sire"][ga.sire_key("父A")],
                                         surface="芝", as_of="2026-02-01") for index in (a, b)]
        self.assertEqual(profiles[0], profiles[1])
        # 父Aだけなら1.0になる。異なる父Bの先行走も母集団に含めて0.5。
        self.assertEqual(profiles[0]["inside"]["expected_top3"], 0.5)

    def test_load_with_cutoff_filters_rows_and_marks_baseline_scope(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as folder:
            index = self.index(folder, 9, as_of="2026-02-01")
        self.assertEqual(index["baseline"]["as_of"], "2026-02-01")
        self.assertEqual(index["baseline"]["scope"], "before_target_date")
        self.assertEqual(len(index["runs"]), 2)
        self.assertEqual(index["by"]["sire"][ga.sire_key("父A")][0]["expected"], 0.5)

    def test_empty_prior_baseline_does_not_borrow_future_rates(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as folder:
            index = self.index(folder, 1)
        result = ga.for_race(self.race, "2026-01-01", context={"surface": "芝"}, index=index)
        self.assertEqual(result["index"]["runs"], 0)
        self.assertEqual(result["horses"]["a"]["own"]["wet"]["n_priced"], 0)
        self.assertEqual(result["horses"]["a"]["sire"]["going"]["inside"]["n"], 0)

    def test_own_record_rejects_unscoped_or_future_baselines(self):
        history = self.race["horses"][0]["past"]
        for baseline in (ga.baseline_table(self.prior),
                         ga.baseline_table(self.prior, as_of="2026-03-01")):
            own = ga.own_record(history, surface="芝", as_of="2026-02-01", baseline=baseline)
            self.assertEqual(own["wet"]["n_priced"], 0)
        frozen = ga.baseline_table(self.prior, as_of="2026-01-15")
        self.assertEqual(ga.own_record(history, surface="芝", as_of="2026-02-01", baseline=frozen)
                         ["wet"]["expected_top3"], 0.5)

    def test_unscoped_load_is_explicitly_a_whole_index_diagnostic(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as folder:
            index = self.index(folder, 9)
        self.assertEqual(index["baseline"]["scope"], "whole_index_diagnostic")
        self.assertIsNone(index["baseline"]["as_of"])
        self.assertEqual(len(index["runs"]), 4)

    def test_standalone_profile_ignores_precomputed_future_expected(self):
        rows = copy.deepcopy(self.prior)
        for r in rows:
            r["expected"] = 0.999
        result = ga.condition_profile(rows, surface="芝", as_of="2026-02-01")
        self.assertEqual(result["inside"]["expected_top3"], 1.0)


if __name__ == "__main__":
    unittest.main()
