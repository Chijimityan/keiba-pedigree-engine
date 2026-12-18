"""GⅠで発走前に保存した相手2頭だけを比較。実際の台帳や外部サイトは使わない。"""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'scripts'), str(Path(__file__).resolve().parent)]
import evaluate_predictions as ev
import md_market_trial as mt
from test_md_forward import fixture


def sample(kind='馬単', ranks=(1, 2, 4, 3, 5), **kwargs):
    row, result = fixture(kind, **kwargs)
    result['grade'] = 'GI'
    for h in row['horses']:
        m = h['md_forecast']
        m.update(version=mt.VERSION, probability_version=mt.PROBABILITY_VERSION)
        if m['rank']==4:
            m['fails']=['前走から中6週以上']
        m['partner_check'] = dict(version=mt.PARTNER_VERSION, through='2025-12-21', previous_g1_top3=m['rank']==4,
                                  rank=ranks[m['rank'] - 1], ticket=kind)
    return row, result


def summary(*samples, version=mt.VERSION, probability_version=mt.PROBABILITY_VERSION):
    results = {r['race_id']: r for _, r in samples if r}
    with patch.object(ev, 'jra_day', return_value=results):
        return ev.md_forecast_summary([s[0] for s in samples], version, probability_version)


class PartnerEvaluation(unittest.TestCase):
    def test_gained_lost_and_same_set_without_reordering_inputs(self):
        lost = sample(finishes=[1, 3, 2, 4, 5])
        lost[1]['payout']['馬単'][0]['num'] = '1-3'
        gained = sample('馬連', finishes=[1, 4, 3, 2, 5], rid='202609050512')
        gained[1]['payout']['馬連'][0]['num'] = '4-1'
        same = sample('馬単', ranks=(1, 2, 3, 4, 5), rid='202609050510')
        # ワイドは2点的中→1点的中でもレース単位ではともに的中。
        wide = sample('ワイド', rid='202609050509')
        samples = (lost, gained, same, wide)
        saved = copy.deepcopy(samples)
        report = summary(*samples)
        self.assertEqual(report['partner_effect'], dict(n_races=4, changed=3,
                         before_hits=3, after_hits=3, before_net=68000, after_net=35000,
                         gained=1, lost=1))
        self.assertEqual(report['g1_fixed']['net'], 68000)
        self.assertEqual(samples, saved)

    def test_no_reconstruction_and_no_interference_with_main(self):
        row, result = sample()
        for h in row['horses']:
            del h['md_forecast']['partner_check']
        with patch.object(mt, 'grade_order', side_effect=AssertionError('事後に再計算した')):
            base = summary((row, result))
        self.assertEqual(base['partner_effect']['n_races'], 0)
        self.assertEqual(base['g1_fixed']['payout'], 53000)
        for bad in (None, [], {}, 5, 'missing', dict(version='old'), dict(through='2025-12-20'),
                    dict(ticket='馬連'), dict(rank=0), dict(rank=2), dict(rank=5.0)):
            invalid, _ = sample()
            m = invalid['horses'][0]['md_forecast']
            if isinstance(bad, dict) and bad:
                m['partner_check'].update(bad)
            else:
                m['partner_check'] = bad
            with self.subTest(bad=bad):
                self.assertEqual(summary((invalid, result)), base)
        both = summary((row, result), sample(rid='202609050512'))
        self.assertEqual(both['partner_effect']['n_races'], 1)
        self.assertEqual(both['partner_effect']['before_net'], 33000)
        self.assertEqual(both['g1_fixed']['net'], 66000)

    def test_field_requires_same_axis_kind_prior_edition_and_version(self):
        for change in (dict(version='old'), dict(ticket='馬連'), dict(through=None),
                       dict(through='2024-12-21'), dict(through='2026-01-01'), dict(through='2026-12-20'),
                       dict(through='2025-02-29'), dict(through='20251221'), dict(through='2027-12-20')):
            row, result = sample()
            for h in row['horses']:
                h['md_forecast']['partner_check'].update(change)
            with self.subTest(change=change):
                self.assertEqual(summary((row, result))['partner_effect']['n_races'], 0)
        for ranks in ((2, 1, 3, 4, 5), (True, 2, 3, 4, 5), (1, 2, 3, 4, 4), (1, 4, 3, 2, 5), (1, 2, 3, 5, 4)):
            self.assertEqual(summary(sample(ranks=ranks))['partner_effect']['n_races'], 0)
        for change in (dict(version=mt.PRIOR_VERSION), dict(probability_version='old')):
            row, result = sample()
            for h in row['horses']:
                h['md_forecast'].update(change)
            report = summary((row, result), **change)
            self.assertEqual(report['partner_effect']['n_races'], 0)
            self.assertEqual(report['g1_fixed']['n_races'], 1)

    def test_same_eligibility_as_fixed_g1(self):
        row, result = sample()
        for r in (None, dict(result, grade='GII'), dict(result, surface='障害'),
                  dict(result, start='15:36'), dict(result, provisional=True),
                  dict(result, payout={}), dict(result, runners=result['runners'][1:])):
            report = summary((row, r))
            self.assertEqual(report['partner_effect']['n_races'], 0)
            self.assertEqual(report['g1_fixed']['n_races'], 0)
        for edit in (lambda r: r.update(locked_at='2026-12-20T15:39:00+09:00'),
                     lambda r: r['horses'][0]['md_forecast'].update(key='other'),
                     lambda r: r['prediction'].update(odds_status='result'),
                     lambda r: r['horses'][0].update(runner_status='cancelled')):
            invalid = copy.deepcopy(row)
            edit(invalid)
            self.assertEqual(summary((invalid, result))['partner_effect']['n_races'], 0)

    def test_unverified_comparison_not_counted_as_loss(self):
        with patch.object(ev, '_md_forward_return', side_effect=(530, None)):
            report = summary(sample())
        self.assertEqual(report['g1_fixed']['n_races'], 1)
        self.assertEqual(report['partner_effect'], summary()['partner_effect'])


if __name__ == '__main__':
    unittest.main()
