"""買い目を組む（フォーメーション・ボックス）：組への展開と、組ごと・全体の的中確率（2026-10-25）。"""
import contextlib
import io
import itertools
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import api
import bets

ODDS = (2.0, 4.0, 6.0, 10.0, 20.0)


def race(n=5, cancelled=(), numbered=True):
    return dict(race_name="試験", horses=[
        dict(key="h%d" % i, horse_id="20230000%02d" % i, umaban=str(i) if numbered else "", waku=str(i), name="馬%d" % i,
             runner_status="cancelled" if i in cancelled else "entered") for i in range(1, n + 1)])


def market(odds=ODDS):
    """画面の市場勝率と同じ（_market_view が4桁に丸めた勝率）から作る着順の分布。"""
    inv = {str(i): 1 / v for i, v in enumerate(odds, 1)}
    s = sum(inv.values())
    return bets.triple_dist({u: round(v / s, 4) for u, v in inv.items()})


class CombosTests(unittest.TestCase):
    def combos(self, t, mode, cols, r=None, odds=None, table=None, status="middle"):
        r = r or race()
        odds = odds or {str(i): {"odds": v} for i, v in enumerate(ODDS, 1)}
        with patch.object(api, "race_file", return_value=(str(ROOT / "races/2026-10-25/race.json"), r)), \
             patch.object(api, "COMBOS_ODDS_TTL", 0), \
             patch.object(api.odds_mod, "fetch_odds", return_value=(odds, {"status": status, "official_datetime": "2026-10-25 15:00:00"})), \
             patch.object(api.odds_mod, "fetch_all", return_value=(table or {}, {t: {"status": status}})) as fetch_all, \
             contextlib.redirect_stdout(io.StringIO()) as out:
            api.cmd_combos("202605040912", t, mode, cols)
        self.fetch_all = fetch_all
        return json.loads(out.getvalue())

    def test_formation_and_box_expand_like_the_ticket_rules(self):
        ex = api.expand_combos
        self.assertEqual(ex("4", "form", [["1"], ["2", "3"]]), [["1", "2"], ["1", "3"]])
        self.assertEqual(ex("4", "form", [["1", "2"], ["1", "2"]]), [["1", "2"]])            # 同じ馬・同じ組は1回
        self.assertEqual(ex("6", "form", [["1", "2"], ["1", "2"]]), [["1", "2"], ["2", "1"]])  # 馬単は並びが別の組
        self.assertEqual(len(ex("8", "form", [["1"], ["2", "3", "4"], ["2", "3", "4"]])), 6)
        self.assertEqual(ex("7", "form", [["1"], ["2", "3"], ["2", "3"]]), [["1", "2", "3"]])
        self.assertEqual(len(ex("8", "box", [["1", "2", "3", "4"]])), 24)
        self.assertEqual(len(ex("7", "box", [["1", "2", "3", "4"]])), 4)
        self.assertEqual(ex("1", "form", [["3", "1"]]), [["1"], ["3"]])
        self.assertEqual(ex("6", "form", [["1"], []]), [])

    def test_exclusive_bets_add_up_and_match_the_market_finish_distribution(self):
        tri = market()
        r = self.combos("6", "form", "1|2,3")
        self.assertEqual([c["horses"] for c in r["combos"]], [["1", "2"], ["1", "3"]])
        for c in r["combos"]:
            a, b = c["horses"]
            self.assertAlmostEqual(c["prob"], sum(q for (x, y, _), q in tri.items() if (x, y) == (a, b)), places=4)
        self.assertAlmostEqual(r["hit"], sum(c["prob"] for c in r["combos"]), places=4)   # 馬単は同時に2組当たらない
        self.assertEqual(r["type_name"], "馬単")
        self.assertEqual(r["points"], 2)
        self.fetch_all.assert_called_once_with("202605040912", types=(6,))

    def test_wide_box_counts_each_finish_once(self):
        tri = market()
        r = self.combos("5", "box", "1,2,3")
        want = sum(q for f, q in tri.items() if len(set(f) & {"1", "2", "3"}) >= 2)
        self.assertAlmostEqual(r["hit"], want, places=4)
        self.assertGreater(sum(c["prob"] for c in r["combos"]), r["hit"] + 0.01)            # 3頭とも3着内なら3組が同時に当たる
        one = next(c for c in r["combos"] if c["horses"] == ["1", "2"])
        self.assertAlmostEqual(one["prob"], sum(q for f, q in tri.items() if {"1", "2"} <= set(f)), places=4)

    def test_place_bet_hits_when_any_chosen_horse_is_in_the_paid_places(self):
        # 2026-11-27 点検：複勝は発売時の頭数が8頭以上なら3着まで、7頭以下なら2着まで（JRA）。前は5頭立てでも3着までにしていた。
        tri = market()
        r = self.combos("2", "form", "4,5")                                   # 5頭立て：2着まで
        self.assertAlmostEqual(r["hit"], sum(q for f, q in tri.items() if set(f[:2]) & {"4", "5"}), places=4)
        self.assertAlmostEqual(r["combos"][0]["prob"], sum(q for f, q in tri.items() if "4" in f[:2]), places=4)
        odds8 = (2.0, 4.0, 6.0, 10.0, 20.0, 30.0, 40.0, 50.0)
        tri8 = market(odds8)
        r8 = self.combos("2", "form", "4,5", r=race(8), odds={str(i): {"odds": v} for i, v in enumerate(odds8, 1)})   # 8頭立て：3着まで
        self.assertAlmostEqual(r8["hit"], sum(q for f, q in tri8.items() if set(f) & {"4", "5"}), places=4)
        # 発売後に1頭除外されて7頭が走っても、出馬表の8頭で数える（3着まで）
        r7 = self.combos("2", "form", "4,5", r=race(8, cancelled=(8,)), odds={str(i): {"odds": v} for i, v in enumerate(odds8[:7], 1)})
        tri7 = market(odds8[:7])
        self.assertAlmostEqual(r7["hit"], sum(q for f, q in tri7.items() if set(f) & {"4", "5"}), places=4)

    def test_odds_come_from_the_chosen_type_and_keep_ranges(self):
        table = {"5": {"0102": {"low": 2.1, "high": 2.8, "ninki": 1}, "0103": {"low": 3.0, "high": 3.0, "ninki": 2}}}
        r = self.combos("5", "form", "1|2,3,4", table=table)
        rows = {"-".join(c["horses"]): c for c in r["combos"]}
        self.assertEqual((rows["1-2"]["odds"], rows["1-2"]["odds_high"], rows["1-2"]["ninki"]), (2.1, 2.8, 1))
        self.assertIsNone(rows["1-3"]["odds_high"])                                           # 幅が無いときは1つの値
        self.assertIsNone(rows["1-4"]["odds"])
        self.assertIsNone(r["odds_note"])

    def test_trio_market_probability_is_shown_next_to_the_harville_one(self):
        keys = ["%02d%02d%02d" % c for c in itertools.combinations(range(1, 6), 3)]
        table = {"7": {k: {"low": 5.0 + i, "high": 5.0 + i, "ninki": i + 1} for i, k in enumerate(keys)}}
        r = self.combos("7", "box", "1,2,3", table=table)
        inv = {k: 1 / v["low"] for k, v in table["7"].items()}
        self.assertAlmostEqual(r["hit_market"], inv["010203"] / sum(inv.values()), places=4)
        self.assertAlmostEqual(r["combos"][0]["prob_market"], r["hit_market"], places=5)
        tri = market()
        self.assertAlmostEqual(r["hit"], sum(q for f, q in tri.items() if set(f) == {"1", "2", "3"}), places=4)  # 今の値は変えない
        self.assertIn("売り場", r["market_note"])
        # 組のオッズが欠けている・三連複以外・予想オッズの段階では出さない
        part = {"7": dict(list(table["7"].items())[:5])}
        self.assertIsNone(self.combos("7", "box", "1,2,3", table=part)["hit_market"])
        self.assertIsNone(self.combos("4", "box", "1,2,3")["hit_market"])
        self.assertIsNone(self.combos("7", "box", "1,2,3", status="yoso")["hit_market"])
        self.assertIsNone(self.combos("4", "box", "1,2,3")["combos"][0]["prob_market"])

    def test_quinella_and_exacta_show_the_pool_probability_too(self):
        """馬連・馬単も、全組のオッズがそろえば売り場からの的中確率を並べる（2026-11-10、本線Aの379Rで売り場の方が実際に近かった）。"""
        pairs = list(itertools.combinations(range(1, 6), 2))
        q = {"4": {"%02d%02d" % c: {"low": 3.0 + i, "high": 3.0 + i, "ninki": i + 1} for i, c in enumerate(pairs)}}
        r = self.combos("4", "form", "1|2,3", table=q)
        inv = {k: 1 / v["low"] for k, v in q["4"].items()}
        self.assertAlmostEqual(r["hit_market"], (inv["0102"] + inv["0103"]) / sum(inv.values()), places=4)
        self.assertAlmostEqual(sum(c["prob_market"] for c in r["combos"]), r["hit_market"], places=4)
        self.assertIn("馬連オッズ", r["market_note"])
        tri = market()
        self.assertAlmostEqual(r["hit"], sum(v for f, v in tri.items() if set(f[:2]) in ({"1", "2"}, {"1", "3"})), places=4)   # 今の値は変えない
        perms = list(itertools.permutations(range(1, 6), 2))
        e = {"6": {"%02d%02d" % c: {"low": 6.0 + i, "high": 6.0 + i, "ninki": i + 1} for i, c in enumerate(perms)}}
        r = self.combos("6", "form", "1|2", table=e)
        inv = {k: 1 / v["low"] for k, v in e["6"].items()}
        self.assertAlmostEqual(r["hit_market"], inv["0102"] / sum(inv.values()), places=4)
        self.assertIn("馬単オッズ", r["market_note"])
        self.assertIsNone(self.combos("4", "form", "1|2,3", table={"4": dict(list(q["4"].items())[:6])})["hit_market"])   # 欠けが多いと出さない
        self.assertIsNone(self.combos("5", "box", "1,2,3", table={"5": q["4"]})["hit_market"])                          # ワイドは出さない

    def test_scratched_and_unknown_numbers_are_left_out(self):
        odds = {"1": {"odds": 2.0}, "2": {"odds": 4.0}, "3": {"odds": 6.0}, "4": {"odds": 10.0}, "5": {"odds": 999.9}}
        r = self.combos("4", "form", "1|2,5,9", r=race(cancelled=(5,)), odds=odds)
        self.assertEqual([c["horses"] for c in r["combos"]], [["1", "2"]])

    def test_preday_estimates_do_not_fetch_ticket_odds(self):
        r = self.combos("8", "box", "1,2,3", status="yoso")
        self.assertEqual(r["points"], 6)
        self.fetch_all.assert_not_called()
        self.assertTrue(all(c["odds"] is None for c in r["combos"]))
        self.assertIn("予想オッズの段階", r["odds_note"])

    def test_bad_requests_are_refused(self):
        self.assertEqual(self.combos("9", "form", "1|2")["error"], "invalid_parameters")       # ない式別（枠連は 2026-11-29 から扱う）
        self.assertEqual(self.combos("4", "nagashi", "1|2")["error"], "invalid_parameters")
        self.assertEqual(self.combos("4", "form", "1|2", r=race(numbered=False))["error"], "waku_unconfirmed")
        self.assertEqual(self.combos("4", "form", "1|2", odds={"1": {"odds": 2.0}})["error"], "no_odds")

    def test_wakuren_uses_brackets_and_doubles_only_with_two_horses(self):
        """枠連（2026-11-29）：欄は枠番。同じ枠どうしは2頭以上いる枠だけ・ボックスには入れない。的中は1着・2着の馬の枠の組。"""
        ex = api.expand_combos
        self.assertEqual(ex("3", "box", [["1", "2", "3"]], {"3"}), [["1", "2"], ["1", "3"], ["2", "3"]])
        self.assertEqual(ex("3", "form", [["3"], ["1", "3"]], {"3"}), [["1", "3"], ["3", "3"]])
        self.assertEqual(ex("3", "form", [["2"], ["2", "3"]], {"3"}), [["2", "3"]])
        # 5頭：1枠 1、2枠 2、3枠 3・4、4枠 5
        r5 = race()
        for h, w in zip(r5["horses"], ("1", "2", "3", "3", "4")):
            h["waku"] = w
        table = {"3": {"0103": {"low": 3.1, "high": 3.1, "ninki": 1}, "0303": {"low": 9.9, "high": 9.9, "ninki": 4}}}
        r = self.combos("3", "form", "1,3|3", r=r5, table=table)
        self.assertEqual([c["horses"] for c in r["combos"]], [["1", "3"], ["3", "3"]])
        self.assertEqual([c["odds"] for c in r["combos"]], [3.1, 9.9])
        tri = market()
        p13 = sum(q for (a, b, c), q in tri.items() if {a, b} in ({"1", "3"}, {"1", "4"}))
        p33 = sum(q for (a, b, c), q in tri.items() if {a, b} == {"3", "4"})
        self.assertAlmostEqual(r["combos"][0]["prob"], p13, places=4)
        self.assertAlmostEqual(r["combos"][1]["prob"], p33, places=4)
        self.assertEqual(self.combos("3", "form", "1|2", r=race(numbered=True) | {"horses": [dict(h, waku="") for h in race()["horses"]]})["error"],
                         "waku_unconfirmed")

    def test_price_comparison_uses_all_six_actual_umatan_odds(self):
        keys=('0102','0103','0201','0203','0301','0302')
        table={'6':{key:{'low':5.9 if i==0 else 12.,'high':12.} for i,key in enumerate(keys)}}
        r=self.combos('6','box','1,2,3',table=table)
        self.assertEqual(r['price_check']['total_yen'],600)
        self.assertEqual(r['price_check']['non_profit_combos'],1)
        self.assertEqual(r['price_check']['minimum_hit_net_yen'],-10)
        self.assertNotIn('ev',r['price_check'])

    def test_current_card_failure_or_unknown_status_blocks_odds_requests(self):
        for status in ('error','mismatch'):
            with patch.object(api.card_state,'refresh',return_value={'status':status,'reason':'changed'}):
                self.assertEqual(self.combos('6','form','1|2')['error'],'card_unconfirmed')
            self.fetch_all.assert_not_called()
        r=race();r['horses'][0]['runner_status']='unknown'
        self.assertEqual(self.combos('6','form','1|2',r=r)['error'],'runner_status_unknown')
        self.fetch_all.assert_not_called()

    def test_current_cancellation_and_runner_identity_are_used(self):
        def update(card,date):
            card['horses'][1]['runner_status']='cancelled'
            return {'status':'current','sha256':'proof'}
        with patch.object(api.card_state,'refresh',side_effect=update):
            result=self.combos('6','form','1|2,3')
        self.assertEqual(result['combos'][0]['horses'],['1','3'])
        self.assertNotIn('2',result['runner_map'])
        self.assertEqual(result['runner_map']['1'],'2023000001')
        self.assertEqual(result['card_sha256'],'proof')


if __name__ == "__main__":
    unittest.main()
