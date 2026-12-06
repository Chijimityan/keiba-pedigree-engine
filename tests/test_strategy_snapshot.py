import copy
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import strategy_snapshot as s


class StrategySnapshotTest(unittest.TestCase):
    def setUp(self):
        self.now = dt.datetime(2026, 10, 31, 13, 55, 30, tzinfo=s.JST)
        self.args = {"post_at": "2026-10-31T14:00:00+09:00",
                     "analysis_started_at": "2026-10-31T13:54:00+09:00",
                     "analysis_completed_at": "2026-10-31T13:55:00+09:00", "now": self.now}
        self.analysis = {"race_id": "202605040910", "context": {"date": "2026-10-31", "surface": "芝"},
            "card_update": {"status": "current", "sha256": "a" * 64, "fetched_at": "2026-10-31T13:54:50+09:00"},
            "odds_meta": {"status": "middle", "official_datetime": "2026-10-31 13:54:00"},
            "participation": {"decision": "hold", "reasons": ["型候補"]},
            "horses": [{"horse_id": "horse" + str(i), "key": "key" + str(i), "umaban": str(i),
                         "runner_status": "entered", "odds": i + .5} for i in range(1, 7)]}
        self.plans = [{"type": "6", "combos": [["1", "2"], ["1", "3"]], "points": 2}]
        self.observations = [{"plan_index": 0, "started_at": "2026-10-31T13:55:02+09:00",
            "completed_at": "2026-10-31T13:55:10+09:00", "response": {
                "race_id": self.analysis["race_id"], "type": "6", "points": 2,
                "runner_map": {str(i): "horse" + str(i) for i in range(1, 7)}, "card_sha256": "a" * 64,
                "odds_status": "middle", "official_datetime": "2026-10-31 13:55:00",
                "combos": [{"horses": ["1", "2"], "odds": 8.1}, {"horses": ["1", "3"], "odds": 9.2}]}}]
        self.manifest = {"scripts/strategy_snapshot.py": "b" * 64}
        self.manifest_patch = patch.object(s.lock_predictions, "model_manifest", return_value=self.manifest)
        self.manifest_patch.start()
        self.addCleanup(self.manifest_patch.stop)

    def build(self):
        return s.build(self.analysis, self.plans, self.observations, **self.args)

    def workspace_temp(self):
        parent = ROOT / "debug" / "2026-10-26" / "strategy-snapshot-tests"
        parent.mkdir(parents=True, exist_ok=True)
        temp = tempfile.TemporaryDirectory(dir=parent)
        self.addCleanup(temp.cleanup)
        return Path(temp.name)

    def test_record_contains_ids_original_inputs_and_separate_market_times(self):
        original = copy.deepcopy((self.analysis, self.plans, self.observations))
        record = self.build()
        self.assertEqual(record["plans"][0]["horse_id_combos"], [["horse1", "horse2"], ["horse1", "horse3"]])
        self.assertEqual(record["analysis_sha256"], s.digest(self.analysis))
        self.assertEqual(record["observations"][0]["official_datetime"], "2026-10-31T13:55:00+09:00")
        self.assertNotEqual(record["analysis"]["odds_meta"]["official_datetime"], record["observations"][0]["official_datetime"])
        self.assertTrue(record["observations"][0]["prices_complete"])
        self.assertEqual(record["observations"][0]["price_check"]["total_yen"], 200)
        self.assertFalse(record["independent_edge_validated"])
        self.assertEqual(record["stake_yen"], 0)
        self.assertEqual(record["decision"], "hold")
        self.assertEqual((self.analysis, self.plans, self.observations), original)
        self.analysis["horses"][0]["odds"] = 999
        self.assertNotEqual(record["analysis"]["horses"][0]["odds"], 999)

    def test_finished_wrong_date_or_lifecycle_is_rejected(self):
        for field, value in [("now", self.now.replace(hour=14, minute=0, second=0)),
                             ("analysis_started_at", "2026-10-31T13:55:01+09:00"),
                             ("analysis_completed_at", "2026-10-31T13:55:31+09:00"),
                             ("post_at", "2026-11-01T14:00:00+09:00"),
                             ("analysis_completed_at", "2026-10-31T13:55:00")]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                s.build(self.analysis, self.plans, self.observations, **dict(self.args, **{field: value}))
        self.analysis["result"] = {"rows": [1]}
        with self.assertRaises(ValueError): self.build()

    def test_jra_surface_and_card_proof_required(self):
        for change in [lambda a: a.update(race_id="202604040910"),
                       lambda a: a.update(race_id="202650040910"),
                       lambda a: a["context"].update(surface="障害"),
                       lambda a: a["context"].update(date="2026-10-30"),
                       lambda a: a["card_update"].update(status="mismatch"),
                       lambda a: a["card_update"].update(status="saved"),
                       lambda a: a["card_update"].update(sha256=None),
                       lambda a: a["card_update"].update(fetched_at="2026-10-31T13:00:00+09:00")]:
            a = copy.deepcopy(self.analysis); change(a)
            with self.subTest(a=a), self.assertRaises(ValueError):
                s.build(a, self.plans, self.observations, **self.args)

    def test_missing_duplicate_or_unknown_horses_are_rejected(self):
        for change in [lambda h: h[0].update(key=""), lambda h: h[1].update(key=h[0]["key"]),
                       lambda h: h[1].update(horse_id=h[0]["horse_id"]),
                       lambda h: h[0].update(umaban=""), lambda h: h[1].update(umaban="1"),
                       lambda h: h[0].update(runner_status="unknown"), lambda h: h[0].update(odds=None),
                       lambda h: h[0].update(odds=float("nan"))]:
            a = copy.deepcopy(self.analysis); change(a["horses"])
            with self.subTest(change=change), self.assertRaises(ValueError):
                s.build(a, self.plans, self.observations, **self.args)

    def test_unentered_members_and_place_are_rejected(self):
        self.analysis["horses"][0]["runner_status"] = "cancelled"
        with self.assertRaises(ValueError): self.build()
        self.analysis["horses"][0]["runner_status"] = "entered"
        self.plans[0]["type"] = "2"
        with self.assertRaises(ValueError): self.build()

    def test_other_race_market_card_runner_or_combos_are_rejected(self):
        for change in [lambda r: r.update(race_id="202608040910"), lambda r: r.update(type="4"),
                       lambda r: r.update(card_sha256="c" * 64),
                       lambda r: r["runner_map"].update({"1": "horse2", "2": "horse1"}),
                       lambda r: r["runner_map"].pop("6"),
                       lambda r: r["combos"][0].update(horses=["2", "1"]),
                       lambda r: r["combos"].append(r["combos"][0]),
                       lambda r: r.update(points=3), lambda r: r.update(odds_status="result")]:
            o = copy.deepcopy(self.observations); change(o[0]["response"])
            with self.subTest(change=change), self.assertRaises(ValueError):
                s.build(self.analysis, self.plans, o, **self.args)

    def test_future_odds_or_completion_times_are_rejected(self):
        self.observations[0]["response"]["official_datetime"] = "2026-10-31 13:55:11"
        with self.assertRaises(ValueError): self.build()
        self.observations[0]["response"]["official_datetime"] = "2026-10-31 13:55:00"
        self.observations[0]["completed_at"] = "2026-10-31T13:55:31+09:00"
        with self.assertRaises(ValueError): self.build()
        self.observations[0]["completed_at"] = "2026-10-31T13:55:10+09:00"
        self.analysis["odds_meta"]["status"] = "yoso"
        with self.assertRaises(ValueError): self.build()

    def test_missing_stale_or_prediction_prices_are_kept_as_hold(self):
        for changes in [{"official_datetime": None}, {"official_datetime": "2026-10-31 13:00:00"},
                        {"odds_status": "yoso"}, {"odds_status": "NG"}]:
            o = copy.deepcopy(self.observations); o[0]["response"].update(changes)
            r = s.build(self.analysis, self.plans, o, **self.args)
            self.assertFalse(r["observations"][0]["prices_complete"])
            self.assertIsNone(r["observations"][0]["price_check"])
            self.assertEqual(r["decision"], "hold")
            self.assertTrue(r["reasons"])
        self.observations[0]["response"]["combos"][0]["odds"] = None
        self.assertFalse(self.build()["observations"][0]["prices_complete"])
        self.observations = []
        self.assertIn("型1の組オッズ未取得", self.build()["reasons"])

    def test_skip_is_recorded_and_unordered_market_is_canonical(self):
        self.analysis["participation"] = {"decision": "pass", "reasons": ["材料不足"]}
        r = s.build(self.analysis, [], [], **self.args)
        self.assertEqual(r["decision"], "pass");self.assertIn("材料不足", r["reasons"])
        self.plans[0].update(type="4", combos=[["2", "1"], ["3", "1"]])
        self.observations[0]["response"]["type"] = "4"
        self.assertEqual(self.build()["plans"][0]["horse_id_combos"][0], ["horse1", "horse2"])

    def test_save_is_complete_immutable_and_input_not_mutated(self):
        directory = self.workspace_temp()
        snapshot = self.build(); original = copy.deepcopy(snapshot)
        saved = s.save(snapshot, directory=directory, now=self.now)
        path = Path(saved["path"])
        data = json.loads(path.read_text())
        self.assertEqual(data["snapshot"], snapshot)
        self.assertEqual(saved["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(snapshot, original)
        with self.assertRaises(FileExistsError): s.save(snapshot, directory=directory, now=self.now)
        self.assertEqual(list(directory.glob("*.json")), [path])
        self.assertEqual(list(directory.glob(".strategy-*")), [])

    def test_changed_snapshot_model_or_after_deadline_is_not_saved(self):
        directory = self.workspace_temp(); snapshot = self.build()
        snapshot["decision"] = "candidate"
        with self.assertRaises(ValueError): s.save(snapshot, directory=directory, now=self.now)
        snapshot = self.build()
        with patch.object(s.lock_predictions, "model_manifest", return_value={}):
            with self.assertRaises(ValueError): s.save(snapshot, directory=directory, now=self.now)
        with self.assertRaises(ValueError): s.save(snapshot, directory=directory, now=self.now.replace(hour=14))
        self.assertEqual(list(directory.iterdir()), [])

    def test_write_failure_or_deadline_crossing_leaves_no_published_file(self):
        directory = self.workspace_temp(); snapshot = self.build()
        for method in ["fsync", "link"]:
            with patch.object(s.os, method, side_effect=OSError("simulated")):
                with self.assertRaises(OSError): s.save(snapshot, directory=directory, now=self.now)
            self.assertEqual(list(directory.iterdir()), [])
        ticks = iter([self.now, self.now.replace(hour=14)])
        with self.assertRaises(ValueError): s.save(snapshot, directory=directory, now=lambda: next(ticks))
        self.assertEqual(list(directory.iterdir()), [])

    def test_outside_workspace_save_rejected(self):
        with self.assertRaises(ValueError): s.save(self.build(), directory=ROOT.parent / "outside-snapshot-test", now=self.now)


if __name__ == "__main__":
    unittest.main()
