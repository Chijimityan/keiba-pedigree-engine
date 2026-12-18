"""発走前に保存した比較用の値だけを使った答え合わせ。通信・実記録への書き込みなし。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import evaluate_predictions as ev


def fixture(kind='馬単', size=5, finishes=None, rid='202609050511'):
    ranks = finishes or list(range(1, size + 1))
    runners, horses = [], []
    for i, place in enumerate(ranks, 1):
        hid = str(2024100000 + i)
        runners.append(dict(horse_id=hid, umaban=i, name=f'馬{i}', finish_raw=str(place)))
        key = dict(horse_id=hid, umaban=str(i), key=f'key-{i}')
        md = dict(**key, version='v', probability_version='p', rank=i, ticket=kind,
                  at='2026-12-20T15:33:00+09:00', valid_until='2026-12-20T15:38:00+09:00',
                  base=3 / size, top3=3 / size + (.1 if i == 1 else -.1 if i == 4 else 0))
        if kind:
            md.update(mark='◎○▲'[i-1:i], fails=[], order_factor=1.)
        horses.append(dict(**key, name=f'馬{i}', runner_status='entered',
                           md_forecast=md, mark='◎' if i == 4 else ''))
    actual = dict(race_id=rid, date='2026-12-20', surface='芝', start='15:40', runners=runners,
                  payout={'単勝': [{'num': '1', 'yen': 200}], '馬単': [{'num': '1-2', 'yen': 530}],
                          '馬連': [{'num': '2-1', 'yen': 350}],
                          'ワイド': [{'num': '2-1', 'yen': 270}, {'num': '1-3', 'yen': 150}, {'num': '2-3', 'yen': 320}]})
    matched = ev.match_jra(dict(race_id=rid, horses=horses[::-1]), actual)
    return dict(date=actual['date'], race_id=rid, horses=matched, locked_at='2026-12-20T15:35:00+09:00',
                prediction=dict(ready=True, odds_status='middle'), timing_evidence='per_race_completion'), actual


def summarize(rows, official=()):
    with patch.object(ev, 'jra_day', return_value={a['race_id']: a for a in official}):
        return ev.md_forecast_summary(rows, 'v', 'p')


class ForwardTest(unittest.TestCase):
    def test_identical_sample_weighted_by_horse_and_grade_only_pair(self):
        row, actual = fixture()
        ordinary, _ = fixture(None, 6, rid='202609050512')
        summary = summarize([row, ordinary], [actual])
        self.assertEqual((summary['n_races'], summary['n_horses']), (2, 11))
        self.assertAlmostEqual(summary['base_brier'], (1.2 + 1.5) / 11)
        self.assertAlmostEqual(summary['top3_brier'], (1.02 + 1.32) / 11)
        self.assertEqual(summary['paired_top_pick'], dict(n_races=1, main=dict(wins=0, top3=0),
                         reference=dict(wins=1, top3=1), same_horse=0))
        self.assertEqual(summary['tickets'], dict(n_races=1, hit_races=1, stake=200, payout=530,
                                                net=330, return_rate=2.65, pending=0))

    def test_paired_old_ranks_and_held_out_pace(self):
        import race_flow
        row, actual=fixture()
        actual['grade']='GI'
        for h in row['horses']:
            m=h['md_forecast']
            m['previous_rank']=({1:3,3:1}).get(m['rank'],m['rank'])
            m['previous_ticket']='馬連'
            if m['rank']==1:
                m['pace_check']=dict(version=race_flow.VERSION,through='2025-10-26',
                    base=dict(S=.2,M=.5,H=.3),pace=dict(S=.3,M=.4,H=.3))
        with patch.object(race_flow,'result_pace',return_value='S'):
            got=summarize([row],[actual])
            self.assertEqual(got['deduplication'],dict(n_races=1,changed=1,before_net=-20000,after_net=33000))
            self.assertEqual(got['pace']['n_races'],1)
            self.assertAlmostEqual(got['pace']['pace'],.74)
            self.assertAlmostEqual(got['pace']['base'],.98)
            for h in row['horses']:
                m=h['md_forecast']
                m['previous_rank']=1
                if 'pace_check' in m: m['pace_check']['through']=row['date']
            bad=summarize([row],[actual])
            self.assertEqual(bad['pace']['n_races'],0)
            self.assertEqual(bad['deduplication']['n_races'],0)
            self.assertEqual(bad['g1_fixed']['n_races'],1)

    def test_g1_only_equal_stake_with_verified_grade(self):
        row, actual = fixture()
        for grade in ("GII","GIII","JpnI",None):
            self.assertEqual(summarize([row],[dict(actual,grade=grade)])["g1_fixed"]["stake"],0)
        for kind,payout in (("ワイド",42000),("馬連",35000),("馬単",53000)):
            row, actual = fixture(kind)
            result = summarize([row],[dict(actual,grade="GI")])["g1_fixed"]
            self.assertEqual((result["n_races"],result["stake"],result["payout"],result["net"]),(1,20000,payout,payout-20000))
            row["locked_at"]="2026-12-20T15:39:00+09:00"
            self.assertEqual(summarize([row],[dict(actual,grade="GI")])["g1_fixed"]["n_races"],0)

    def test_unavailable_and_invalid_records_are_not_reconstructed(self):
        for change in (
            lambda row, h, m: row.update(timing_evidence='legacy_start_only'),
            lambda row, h, m: row.update(locked_at=m['valid_until']),
            lambda row, h, m: row.update(locked_at='2026-12-20T15:31:00+09:00'),
            lambda row, h, m: row['prediction'].update(odds_status='result'),
            lambda row, h, m: h.update(result_status='void'),
            lambda row, h, m: h.update(runner_status='cancelled'),
            lambda row, h, m: h.pop('md_forecast'),
            lambda row, h, m: m.update(version='old'),
            lambda row, h, m: m.update(probability_version='old'),
            lambda row, h, m: m.update(key='other'),
            lambda row, h, m: m.update(horse_id='other'),
            lambda row, h, m: m.update(umaban='2'),
            lambda row, h, m: m.update(rank=1),
            lambda row, h, m: m.update(mark='◎'),
            lambda row, h, m: m.update(ticket='ワイド'),
            lambda row, h, m: m.update(base=True),
            lambda row, h, m: m.update(top3=float('nan')),
            lambda row, h, m: m.update(base=.3),
        ):
            row, actual = fixture()
            h = row['horses'][0]
            change(row, h, h['md_forecast'])
            got = summarize([row], [actual])
            self.assertEqual((got['n_races'], got['n_horses'], got['tickets']['stake']), (0, 0, 0))
            self.assertIsNone(got['base_brier'])
            self.assertIsNone(got['top3_brier'])
        row, _ = fixture()
        for h in row['horses']:
            del h['md_forecast']
        self.assertEqual(summarize([row]), summarize([]))

    def test_unverified_payout_missing_official_and_late_lock_do_not_count_as_losses(self):
        row, actual = fixture('ワイド')
        for change in [None, {'start': '15:36'}, {'provisional': True}, {'payout': {}},
                       {'payout': {'ワイド': actual['payout']['ワイド'][:2]}},
                       {'runners': [dict(actual['runners'][0], horse_id='wrong'), *actual['runners'][1:]]}]:
            report = summarize([row], [dict(actual, **change)] if change else [])
            self.assertEqual(report['n_races'], 1)
            self.assertEqual(report['tickets']['pending'], 1)
            self.assertEqual(report['tickets']['stake'], 0)
            self.assertIsNone(report['tickets']['return_rate'])

    def test_multiple_wide_hits_and_quinella(self):
        for kind, yen in [('ワイド', 420), ('馬連', 350)]:
            row, actual = fixture(kind)
            got = summarize([row], [actual])['tickets']
            self.assertEqual((got['n_races'], got['stake'], got['payout'], got['hit_races']), (1, 200, yen, 1))

    def test_third_place_dead_heat_does_not_pay_wide_between_joint_thirds(self):
        row, actual = fixture('ワイド', finishes=[1, 2, 3, 3, 5])
        paid = actual['payout']['ワイド']
        paid.extend([dict(num='1-4', yen=310), dict(num='2-4', yen=230)])
        self.assertEqual(summarize([row], [actual])['tickets']['payout'], 420)
        paid.append(dict(num='3-4', yen=220))
        self.assertEqual(summarize([row], [actual])['tickets']['pending'], 1)

    def test_ordered_reverse_misses_and_no_replacement_for_dnf(self):
        row, actual = fixture('馬単', finishes=[2, 1, '中止', 3, 4])
        actual['payout']['馬単'][0]['num'] = '2-1'
        actual['payout']['単勝'][0]['num'] = '2'
        got = summarize([row], [actual])
        self.assertEqual(got['tickets']['net'], -200)
        self.assertEqual(got['paired_top_pick']['reference'], dict(wins=0, top3=1))
        self.assertEqual(got['n_horses'], 5)


if __name__ == '__main__':
    unittest.main()
