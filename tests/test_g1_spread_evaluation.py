"""発走前に記録した同じ◎・相手順位の2点と4〜6点を両方照合できたGⅠだけを比べる。"""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'scripts'), str(Path(__file__).resolve().parent)]
import g1_spread
from test_g1_partner_evaluation import sample, summary


def field(kind='馬単', width=4, size=8, **kwargs):
    ranks = (1, 2, 4, 3, *range(5, size + 1))
    row, result = sample(kind, ranks=ranks, size=size, **kwargs)
    amounts = [0, 70, 70] + [60 // (width - 2)] * (width - 2)
    for h in row['horses']:
        m = h['md_forecast']
        rank = m['partner_check']['rank']
        m['spread_check'] = dict(version=g1_spread.VERSION, ticket=kind, rank=rank, width=width,
                                 units=amounts[rank - 1] if rank <= width + 1 else 0)
    return row, result


class SpreadEvaluation(unittest.TestCase):
    def test_alternate_two_is_baseline_not_original_and_no_mutation(self):
        row, actual = field('馬連', size=5, finishes=[1, 3, 4, 2, 5])
        actual['payout']['馬連'] = [dict(num='4-1', yen=240)]
        saved = copy.deepcopy((row, actual))
        with patch.object(g1_spread, 'build', side_effect=AssertionError('事後に買い目を復元した')):
            report = summary((row, actual))
        self.assertEqual((row, actual), saved)
        self.assertEqual(report['g1_fixed']['payout'], 0)
        self.assertEqual(report['partner_effect']['after_net'], 4000)
        self.assertEqual(report['spread_effect'], dict(n_races=1, before_hits=1, after_hits=1,
                         before_plus=1, after_plus=0, before_small=0, after_small=1,
                         before_net=4000, after_net=-3200, before_draw=0, after_draw=3200))

    def test_each_width_last_pick_and_break_even(self):
        for width, units in [(4, 30), (5, 20), (6, 15)]:
            places = list(range(1, 9))
            places[width], places[1] = places[1], places[width]
            row, actual = field(width=width, finishes=places)
            actual['payout']['馬単'] = [dict(num=f'1-{width+1}', yen=1000)]
            report = summary((row, actual))['spread_effect']
            self.assertEqual(report['before_net'], -20000)
            self.assertEqual(report['after_net'], 1000 * units - 20000)
            self.assertEqual(report['after_hits'], 1)
            self.assertEqual(report['after_plus'], int(width == 4))
            self.assertEqual(report['after_small'], int(width == 6))

    def test_wide_and_dead_heats_count_all_and_ignore_incomplete_payouts(self):
        row, actual = field('ワイド', width=5)
        wide = summary((row, actual))['spread_effect']
        self.assertEqual(wide['before_net'], 7000)
        self.assertEqual(wide['after_net'], 270 * 70 + 150 * 20 - 20000)
        self.assertEqual(wide['after_hits'], 1)
        # 同着した2頭はいずれも馬単の相手になる。
        tied, pay = field('馬単', width=6, finishes=[1, 2, 4, 5, 2, 6, 7, 8])
        pay['payout']['馬単'].append(dict(num='1-5', yen=800))
        result = summary((tied, pay))['spread_effect']
        self.assertEqual(result['after_net'], 530 * 70 + 800 * 15 - 20000)
        pay['payout']['馬単'].pop()
        self.assertEqual(summary((tied, pay))['spread_effect']['n_races'], 0)

    def test_missing_or_invalid_entries_exclude_only_spread(self):
        saved = field()
        ref = summary(saved)
        for rank, patch_value in [
            (1, None), (1, {'rank':True}), (1, {'units':False}), (1, {'units':1}), (2, {'units':70.0}),
            (3, {'ticket':'ワイド'}), (4, {'rank':3}), (5, {'version':'old'}), (6, {'units':1}),
            (7, {'width':4.0}), (8, {'width':5}), (8, []), (8, None),
        ]:
            row, actual = copy.deepcopy(saved)
            m = next(h['md_forecast'] for h in row['horses'] if h['md_forecast']['partner_check']['rank'] == rank)
            if patch_value is None:
                del m['spread_check']
            elif isinstance(patch_value, dict):
                m['spread_check'].update(patch_value)
            else:
                m['spread_check'] = patch_value
            with self.subTest(rank=rank, change=patch_value):
                report = summary((row, actual))
                self.assertEqual(report['spread_effect'], summary()['spread_effect'])
                self.assertEqual(report['partner_effect'], ref['partner_effect'])
                self.assertEqual(report['g1_fixed'], ref['g1_fixed'])
        for width in [3, 7, 6]:
            self.assertEqual(summary(field(width=width, size=5))['spread_effect']['n_races'], 0)
        for source in ['partner_check', 'spread_check']:
            row, actual = copy.deepcopy(saved)
            for h in row['horses']:
                del h['md_forecast'][source]
            self.assertEqual(summary((row, actual))['spread_effect']['n_races'], 0)

    def test_drawdown_in_post_time_order_and_no_unmatched_races(self):
        early = field(rid='202609050513', finishes=[2, 1, 3, 4, 5, 6, 7, 8])
        gain = field(rid='202609050512')
        late = field(rid='202609050511', finishes=[2, 1, 3, 4, 5, 6, 7, 8])
        early[1]['start'], late[1]['start'] = '15:38', '15:42'
        for loss in [early, late]:
            loss[1]['payout']['馬単'] = [dict(num='2-1', yen=700)]
        gain[1]['payout']['馬単'] = [dict(num='1-2', yen=600)]
        got = summary(late, early, gain)['spread_effect']
        self.assertEqual((got['n_races'], got['before_draw'], got['after_draw']), (3, 20000, 20000))
        self.assertEqual((got['before_net'], got['after_net']), (0, -18000))
        for change in [dict(start='15:36'), dict(grade='GII'), dict(provisional=True), dict(payout={})]:
            self.assertEqual(summary((gain[0], dict(gain[1], **change)))['spread_effect']['n_races'], 0)


if __name__ == '__main__':
    unittest.main()
