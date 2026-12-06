"""入力の取り違え・欠測による偽の確率と血統条件の誤発火を防ぐ。"""
import copy
import contextlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import api
import engine
import prediction


class QualityTests(unittest.TestCase):
    def horses(self):
        return [dict(key=f"h{i}", horse_id=f"202300000{i}", umaban=str(i), name=f"馬{i}",
                     runner_status="entered") for i in range(1, 4)]

    def test_partial_ancestor_names_are_distinct(self):
        self.assertFalse(engine.name_eq("フォーティナイナー", "フォーティナイナーズサン"))
        self.assertFalse(engine.name_eq("", "Halo"))
        self.assertTrue(engine.name_eq("Ｈａｌｏ (米)", "halo"))

    def test_race_age_does_not_assign_three_to_every_older_horse(self):
        for text, age in [("2歳 未勝利", 2), ("3歳 未勝利", 3), ("3歳以上 1勝", None)]:
            self.assertEqual(engine.race_context({"data2": text})["age"], age)
        self.assertIsNone(engine.race_context({"horses": []})["pace"])
        self.assertEqual(engine.race_context({}, "20260905")["month"], 9)
        self.assertEqual(engine.race_context({}, "2026-09-05")["month"], 9)

    def test_jump_race_before_draw_is_not_read_as_dirt(self):
        # 2026-10-25 東京4R: 枠順確定前の出馬表は「ダ3000m (左)」で、条件欄にも障害が無い。
        ctx = engine.race_context(dict(race_name="3歳以上障害未勝利", data1="11:20発走 / ダ3000m (左)",
                                       data2="4回 東京 9日目 11頭"))
        self.assertEqual((ctx["surface"], ctx["distance"]), ("障害", 3000))
        ctx = engine.race_context(dict(data1="障3000m (芝 ダート)", data2="4回 東京 2日目 障害３歳以上 未勝利"))
        self.assertEqual(ctx["surface"], "障害")
        self.assertEqual(engine.race_context(dict(race_name="カノープスS", data1="ダ1800m (右)"))["surface"], "ダート")

    def test_old_wrong_class_metadata_is_overridden_by_printed_race_class(self):
        self.assertEqual(engine.race_context(dict(data2="3歳以上 1勝クラス", meta={"grade": "2勝"}))["grade"], "1勝")
        self.assertEqual(engine.race_context(dict(data2="3歳以上 オープン", meta={"grade": "GIII"}))["grade"], "GIII")

    def test_age_rules_and_features_use_current_horse(self):
        race = dict(data1="芝1600m", data2="4回東京1日目 3歳以上 1勝", horses=[
            dict(name="若", sexage="牡3", pedigree={}, past=[], features={"n_past": 99}),
            dict(name="古", sexage="牝4", pedigree={}, past=[], features={"n_past": 99})])
        rule = dict(id="age4", kind="no_cross", when={"age_min": 4}, effect=1,
                    confidence="mid", claim="4歳以上", _source="fixture")
        engine.apply_rules(race, "2026-10-03", [rule])
        self.assertEqual([h["rule_score"] for h in race["horses"]], [0, 1])
        self.assertEqual([h["features"]["n_past"] for h in race["horses"]], [0, 0])

    def test_void_and_future_runs_are_not_last_race(self):
        h = dict(past=[dict(date="2026-10-04", place="東京", chakujun=1),
                       dict(date="2026-09-26", place="東京", chakujun_raw="除外"),
                       dict(date="2026-09-20", place="東京", chakujun=4, race_name="1勝クラス")],
                 pedigree={}, sexage="牡3")
        engine.apply_rules({"horses": [h]}, "2026-10-03", [])
        self.assertTrue(engine.match_horse({"kind": "lastrace", "match": {"finish_min": 4}}, h)[0])

    def test_partial_or_unknown_styles_do_not_assert_slow_pace(self):
        for styles in (('差', ''), ('大', '先'), ('未取得', '追')):
            ctx = engine.race_context({'horses': [{'kyakushitsu': s} for s in styles]})
            self.assertIsNone(ctx['pace'])
            self.assertIsNone(ctx['n_nige'])
            self.assertEqual(ctx['n_styles_unknown'], 1)
        ctx = engine.race_context({'horses': [{'kyakushitsu': '差'}, {'kyakushitsu': '追'},
                                            {'kyakushitsu': '', 'runner_status': 'cancelled'}]})
        self.assertEqual(ctx['pace'], '遅い')
        self.assertEqual(ctx['n_styles_unknown'], 0)

    def test_odds_in_1x_range_keep_engine_mark_at_second_or_better(self):
        # 2026-10-25 ユーザー「オッズ1倍台はみよう」：実オッズで単勝1倍台の馬は血統エンジンでも○以上（◎はエンジンの判断のまま）
        def horse(key, last, avg, in3, odds):
            return dict(key=key, horse_id=key, umaban=key[-1], name=key, odds=odds, last_finish=last,
                        avg_finish5=avg, n_past=5, in3_count=in3, double_digit_count=0)
        horses = [horse("h1", 1, 1.5, 5, 6.0), horse("h2", 2, 2.5, 4, 8.0), horse("h3", 3, 3.0, 3, 12.0),
                  horse("h4", 12, 11.0, 0, 1.6)]
        plain = {x["key"]: x["mark"] for x in api.ai_marks(horses)}
        self.assertEqual(plain["h4"], "消")                                  # 成績だけなら消し
        marks = {x["key"]: x for x in api.ai_marks(horses, real_odds=True)}
        self.assertEqual(marks["h4"]["mark"], "○")
        self.assertTrue(marks["h4"]["why"][0].startswith("単勝1.6倍（1倍台）"))
        self.assertEqual(marks["h1"]["mark"], "◎")                          # ◎はエンジンの判断のまま
        self.assertEqual(marks["h2"]["mark"], "▲")                          # 元の○は1つ下がる

    def test_scratched_horse_placeholder_odds_do_not_block_forecast(self):
        # 2026-10-25 京都3R：取消馬にも 999.9 のオッズが返る。出走馬だけで主予想を出す。
        horses = self.horses()
        horses.append(dict(key="h4", horse_id="2023000004", umaban="4", name="取消馬", runner_status="cancelled"))
        odds = {"1": {"odds": 2.0}, "2": {"odds": 4.0}, "3": {"odds": 8.0}, "4": {"odds": 999.9}}
        marks, meta = prediction.forecast(horses, odds)
        self.assertTrue(meta["ready"])
        self.assertEqual(set(marks), {"h1", "h2", "h3"})
        self.assertAlmostEqual(sum(x["p_win"] for x in marks.values()), 1.0)
        # 出走馬のオッズが欠けているときは引き続き止める
        _, meta = prediction.forecast(horses, {"1": {"odds": 2.0}, "2": {"odds": 4.0}, "4": {"odds": 999.9}})
        self.assertFalse(meta["ready"])

    def test_complete_market_probabilities_and_key_identity(self):
        horses = self.horses()
        odds = {"1": {"odds": 2.0}, "2": {"odds": 4.0}, "3": {"odds": 8.0}}
        marks, meta = prediction.forecast(horses, odds)
        self.assertTrue(meta["ready"])
        self.assertEqual(set(marks), {"h1", "h2", "h3"})
        self.assertAlmostEqual(sum(x["p_win"] for x in marks.values()), 1.0)
        self.assertAlmostEqual(marks["h1"]["p_win"], 4 / 7)
        self.assertEqual(marks["h1"]["mark"], "◎")

    def test_missing_sire_relative_rate_does_not_crash_or_score_zero(self):
        h = dict(key="h1", name="馬", sire_stats=dict(n=300, rel=None, top3_rate=0))
        marks = api.ai_marks([h])
        self.assertEqual(marks[0]["ped"], 0)
        self.assertEqual(marks[0]["kill"], 0)

    def test_missing_odds_and_unconfirmed_numbers_do_not_inflate_others(self):
        horses = self.horses()
        for odds in [{"1": {"odds": 2}}, {str(i): {"odds": float("nan")} for i in range(1, 4)}]:
            marks, meta = prediction.forecast(horses, odds)
            self.assertEqual(marks, {})
            self.assertFalse(meta["ready"])
        for h in horses:
            h["umaban"] = ""
        self.assertEqual(prediction.forecast(horses, {"": {"odds": 2}})[0], {})
        self.assertIsNone(engine.probabilities({"horses": horses}, {"": {"odds": 2}}))

    def test_explicit_withdrawal_is_the_only_missing_runner_exemption(self):
        horses = self.horses()
        horses[2]["runner_status"] = "excluded"
        marks, meta = prediction.forecast(horses, {"1": {"odds": 2}, "2": {"odds": 4}})
        self.assertTrue(meta["ready"])
        self.assertEqual(meta["withdrawn"], 1)
        self.assertNotIn("h3", marks)
        self.assertAlmostEqual(marks["h1"]["p_win"], 2 / 3)

    def test_provider_yoso_odds_are_not_labeled_as_real_market_forecast(self):
        odds = {str(i): {"odds": 2 * i} for i in (1, 2, 3)}
        marks, meta = prediction.forecast(self.horses(), odds, {"status": "yoso"})
        self.assertEqual(marks, {})
        self.assertFalse(meta["ready"])
        self.assertTrue(meta["provisional"])

    def test_unknown_runner_state_is_not_entered_even_if_old_odds_remain(self):
        horses = self.horses()
        for state in ('unknown', None, ''):
            horses[2]['runner_status'] = state
            marks, meta = prediction.forecast(horses, {str(i): {'odds': i * 2} for i in (1, 2, 3)})
            self.assertFalse(meta['ready'])
            self.assertEqual(marks, {})
            self.assertEqual(meta['withdrawn'], 0)
            with patch.object(api, 'race_file', return_value=(str(ROOT / 'races/2026-10-04/race.json'), {'horses': horses})), \
                 patch.object(api.card_state, 'refresh', return_value={'status': 'saved'}), \
                 patch.object(api.odds_mod, 'fetch_all') as fetch, \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                api.cmd_ev('202605040201', '', 30000, .35, .02, '1')
            self.assertEqual(json.loads(out.getvalue())['error'], 'runner_status_unconfirmed')
            fetch.assert_not_called()

    def test_ev_handles_explicit_cancellation_and_preserves_no_mark_baseline(self):
        horses = self.horses()
        for h in horses:
            h["waku"] = h["umaban"]
        horses[2]["runner_status"] = "cancelled"
        race = dict(race_name="試験", horses=horses)
        table = {"1": {"01": dict(low=1.2, high=1.2), "02": dict(low=4.0, high=4.0)}}
        with patch.object(api, "race_file", return_value=(str(ROOT / "races/2026-10-03/race.json"), race)), \
             patch.object(api.card_state, "refresh", return_value={"status": "saved"}), \
             patch.object(api.odds_mod, "fetch_all", return_value=(table, {"1": {"status": "test"}})), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            api.cmd_ev("202605040101", "", 30000, .35, .02, "1")
        result = json.loads(out.getvalue())
        self.assertNotIn("error", result)
        self.assertEqual(len(result["horses"]), 2)
        self.assertEqual(result["plan"], [])
        self.assertAlmostEqual(result["bets"][0]["ev"], result["bets"][1]["ev"])


if __name__ == "__main__":
    unittest.main()
