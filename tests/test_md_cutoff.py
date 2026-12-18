"""締切直前の再保存でMDの比較だけが消える事故を、実台帳・通信なしで再現する。"""
import copy
import datetime as dt
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'scripts'), str(Path(__file__).resolve().parent)]
import api
import evaluate_predictions as ev
import g1_review
from test_g1_spread_evaluation import field


def at(t):
    return '2026-12-20T' + t + '+09:00'


def lock(t, kind='馬単', model='A', main=4):
    row, actual = field(kind=kind, width=5, size=8)
    row['prediction']['method'] = 'market-baseline-v1'
    row.update(post_time='15:40', post_at=at('15:40:00'), locked_at=at(t))
    for h in row['horses']:
        for k in ('finish','win','top3','result_status','result_label','started'):
            h.pop(k)
        h['mark'] = '◎' if int(h['umaban']) == main else ''
        h['p_win_at_lock'] = 1/8
        h['md_forecast'].update(at=at('15:35:00'), valid_until=at('15:40:00'))
    return dict(schema_version=2, date='20261220', model_files={'version': model},
                locked_at=row['locked_at'], races=[row]), actual


def board(*records, actual=None):
    if actual is None:
        actual = lock('15:37:00')[1]
    files = {Path(f'20261220_{i}.json'):d for i,d in enumerate(records)}
    before = copy.deepcopy(files)
    captured = []
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromisoformat(at('16:30:00')).astimezone(tz)
    def paths(folder, pattern):
        return iter(files) if folder.name == 'locked' else iter(())
    with patch.object(Path,'glob',paths), patch.object(dt,'datetime',Clock), \
            patch.object(ev,'load_snapshot',side_effect=lambda p,*a,**k:files[p]), \
            patch.object(ev,'jra_day',return_value={actual['race_id']:actual}), \
            patch.object(ev,'_ticket_locks',return_value=({},{})), \
            patch.object(ev,'ticket_returns',return_value={}), \
            patch.object(api,'out',side_effect=captured.append):
        api.cmd_scoreboard()
    assert files == before
    return captured[0]


class MDCutoff(unittest.TestCase):
    def test_late_resave_preserves_bets_and_latest_main(self):
        early, _ = lock('15:37:00')
        earlier = board(early)['md_forward']
        self.assertEqual(earlier['spread_effect']['n_races'],1)
        self.assertEqual(earlier['tickets']['pending'],0)
        for model in ('A','B'):
            late, _ = lock('15:39:00',kind='馬連',model=model,main=1)
            with self.subTest(model=model):
                combined = board(early,late)
                current = combined['md_forward']
                self.assertEqual((current['spread_effect']['n_races'],current['tickets']['pending']),(1,0))
                self.assertEqual(current['g1_fixed'],earlier['g1_fixed'])
                self.assertEqual(current['tickets'],earlier['tickets'])
                self.assertEqual(combined['systems'][0]['table']['groups']['◎']['wins'],1)
                self.assertEqual(combined['dates'],[dict(date='2026-12-20',races=1)])

    def test_latest_inclusive_boundary_and_no_invented_record(self):
        early, _ = lock('15:37:00')
        limit, _ = lock('15:38:00',kind='馬連',model='B')
        late, _ = lock('15:38:00.000001')
        for records in [(early,limit,late),(late,limit,early)]:
            md = board(*records)['md_forward']
            self.assertEqual(md['tickets']['payout'],350)
            self.assertEqual(md['spread_effect']['n_races'],1)
        md = board(late)['md_forward']
        self.assertEqual(md['tickets']['pending'],1)
        self.assertEqual(md['spread_effect']['n_races'],0)

    def test_cutoff_applies_to_all_g1_comparisons(self):
        early, _ = lock('15:37:00')
        late, _ = lock('15:39:00', kind='馬連')
        ordered = sorted(early['races'][0]['horses'],key=lambda h:h['md_forecast']['partner_check']['rank'])
        for h in ordered:
            h['win_ninki'] = int(h['umaban'])
            h['odds'] = float(h['win_ninki']+1)
        m = ordered[0]['md_forecast']
        keys = [h['key'] for h in ordered]
        m['axis_check'] = g1_review.axis_check(ordered,[h['md_forecast'] for h in ordered],
                                               '馬単',keys[1],keys[2])
        m['spread_check']['pair_trial'] = g1_review.pair_trial(keys,'馬単')
        md = board(early,late)['md_forward']
        self.assertEqual(md['spread_outcomes']['profit'],1)
        self.assertEqual(md['axis_controls']['n_races'],1)
        self.assertEqual(md['pair_trial_effect']['n_races'],1)
        self.assertEqual(md['pair_trial_effect']['before_net'],530*70-20000)
        self.assertEqual(md['pair_trial_effect']['after_net'],530*50-20000)

    def test_incomplete_expired_or_wrong_version_cannot_supersede(self):
        early, _ = lock('15:37:00')
        for change in ('missing','version','expired','invalid','legacy','clock'):
            newer, _ = lock('15:37:50',kind='馬連',model='B')
            race = newer['races'][0]
            if change == 'legacy':
                newer['schema_version'] = 1
            elif change == 'clock':
                del race['locked_at']
            elif change == 'missing':
                del race['horses'][0]['md_forecast']
            elif change == 'version':
                for h in race['horses']:
                    h['md_forecast']['version'] = 'unrecognized'
            elif change == 'expired':
                for h in race['horses']:
                    h['md_forecast']['valid_until'] = at('15:37:49')
            else:
                race['horses'][0]['md_forecast']['rank'] = 1
            with self.subTest(change=change):
                self.assertEqual(board(early,newer)['md_forward']['tickets']['payout'],530)

    def test_result_does_not_trigger_selection_of_earlier_lock(self):
        early, _ = lock('15:36:00')
        valid, official = lock('15:38:00',kind='馬連')
        late, _ = lock('15:39:00')
        official['start'] = '15:39'
        md = board(early,valid,late,actual=official)['md_forward']
        self.assertEqual(md['tickets']['pending'],1)
        self.assertEqual(md['tickets']['payout'],0)

    def test_delayed_start_or_missing_race_timestamp_does_not_admit_ineligible_save(self):
        late, official = lock('15:39:00')
        no_time, _ = lock('15:37:00')
        del no_time['races'][0]['locked_at']
        official['start'] = '15:45'
        for record in [late,no_time]:
            md = board(record,actual=official)['md_forward']
            self.assertEqual(md['tickets']['pending'],1)
            self.assertEqual(md['g1_fixed']['n_races'],0)
            self.assertEqual(md['spread_effect']['n_races'],0)


if __name__ == '__main__':
    unittest.main()
