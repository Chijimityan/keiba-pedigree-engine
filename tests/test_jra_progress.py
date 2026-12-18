"""途中集計の速報除外・照合・再取得・見送りをローカルの最小例で確認する。"""
import datetime as dt
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import api
import evaluate_predictions as ev
import jra_progress as jp
import pnl


class ProgressTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.data = self.base / 'data' / 'jra'
        self.data.mkdir(parents=True)
        self.day = '2026-12-13'
        self.rid = '202606050401'
        self.now = ev.timestamp(self.day + 'T10:12:00+09:00')
        self.when = ev.timestamp(self.day + 'T08:15:00+09:00')
        horses = [dict(umaban=str(n), horse_id='h'+str(n), runner_status='entered', odds_at_lock=n+1,
                       reference_form=dict(pts=5-n, version='engine-v2-fixture')) for n in range(1, 5)]
        self.race = dict(race_id=self.rid, race_name='条件戦', kaisai='中山', R=1, post_time='10:00',
                         prediction=dict(ready=True, odds_status='middle'), horses=horses, shinba=False,
                         locked_at=self.when.isoformat(), odds_at=(self.when-dt.timedelta(minutes=5)).isoformat())
        order = ev._ticket_order(self.race)
        self.race['trial'] = ev.ticket_plan(*order, False)
        self.entries = {self.rid: (self.when, self.day, self.race, *order)}
        self.official = dict(date=self.day, race_id=self.rid, start='10:00', surface='芝', R=1, venue='中山',
            runners=[dict(umaban=int(h['umaban']), horse_id=h['horse_id'], finish=rank, finish_raw=str(rank))
                     for h, rank in zip(horses, (2, 1, 3, 4))],
            payout={k: [dict(num=nums, yen=amount)] for k, nums, amount in
                    [('単勝','2',430),('馬連','1-2',610),('馬単','2-1',1540),
                     ('3連単','2-1-3',5020),('3連複','1-2-3',1950)]})
        self.fixed = self.base / 'ledger' / 'ticket_trials'
        self.fixed.mkdir(parents=True)
        self.lock(self.race, 'a')

    def lock(self, race, suffix):
        doc = dict(date='20261213', schema_version=2, races=[race])
        (self.fixed / ('morning_'+suffix+'.json')).write_text(json.dumps(doc))

    def update(self, *races):
        with patch.object(jp, '_meetings', return_value=[('06','text')]), \
                patch.object(jp.jra, 'parse_day', return_value=races):
            return jp.refresh(self.entries, now=self.now, root=self.data)

    def test_only_confirmed_finishers_count_and_seen_results_do_not_trigger_network(self):
        incomplete = dict(self.official, runners=self.official['runners'][:3])
        wrong = dict(self.official, runners=[dict(h, horse_id='other'+h['horse_id']) for h in self.official['runners']])
        bad = dict(self.official, payout=dict(self.official['payout'], **{'3連単':[dict(num='1-2-3', yen=5020)]}))
        for race in (incomplete, wrong, bad, dict(self.official, provisional=True), dict(self.official, final=False),
                     dict(self.official, start='10:16'), dict(self.official, date='2026-12-12')):
            self.assertEqual(self.update(race)['added'], 0)
        self.assertFalse(jp.read_day(self.day, self.data))
        self.assertEqual(self.update(self.official)['added'], 1)
        self.assertFalse(list(self.data.glob('*.json')))  # 当日途中は学習用の全日分を書かない
        with patch.object(jp, '_meetings', side_effect=AssertionError('再度取得')):
            self.assertEqual(jp.refresh(self.entries, now=self.now, root=self.data)['added'], 0)
        with patch.object(pnl, 'BASE', str(self.base)), patch.object(api, 'BASE', str(self.base)):
            self.assertEqual(pnl.result_from_jra(self.rid,self.day)['payout']['馬単'][0][1], 1540)
            official = api._official_result(self.official)
            self.assertEqual(official['payout']['三連単']['result'], ['2','1','3'])
            self.assertTrue(all(h['odds']=='' for h in official['rows']))

    def test_regular_final_wins_and_unrelated_id_is_preserved(self):
        self.update(self.official)
        full = self.data / (self.day+'.json')
        full.write_text(json.dumps([dict(self.official, name='確定版')]))
        self.assertEqual(jp.read_day(self.day,self.data)[self.rid]['name'], '確定版')
        full.write_text(json.dumps([dict(self.official, race_id='202606050402')]))
        self.assertEqual(len(jp.read_day(self.day,self.data)), 2)
        full.write_text(json.dumps([self.official, self.official]))
        self.assertEqual(len(jp.read_day(self.day,self.data)), 1)

    def test_first_valid_selection_and_prestart_no_payout(self):
        self.update(self.official)
        self.lock(dict(self.race, locked_at=self.day+'T09:54:00+09:00'), 'b')
        get = lambda at: ev.morning_trial(self.fixed, result_dir=self.data, now=at)
        pre = get(self.when)
        self.assertEqual(pre['details'][0]['reason'],'発走前')
        self.assertNotIn('returns',pre['details'][0])
        r = get(self.now)
        self.assertEqual(r['saved'],1)
        self.assertEqual(r['details'][0]['locked_at'],self.when.isoformat())
        self.assertEqual(r['all']['strategies']['select_quinella']['stake'],0)
        self.assertEqual(r['all']['avoided']['exacta']['payout'],1540)
        self.assertEqual(r['manual']['selected'],0)
        self.assertEqual(r['by_day'][self.day]['all'],r['all'])

    def test_scoreboard_refreshes_fixed_records_without_a_regular_lock(self):
        captured = []
        instant = self.now
        class FixedTime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return instant.astimezone(tz)
        with patch.object(dt, 'datetime', FixedTime), patch.object(api, 'BASE', str(self.base)), \
                patch.object(api, 'out', side_effect=captured.append), \
                patch.object(jp, '_meetings', return_value=[('06', 'body')]) as meetings, \
                patch.object(jp.jra, 'parse_day', return_value=[self.official]):
            api.cmd_scoreboard()
            meetings.assert_not_called()
            self.assertEqual(captured[-1]['morning_trial']['all']['races'], 0)
            api.cmd_scoreboard(fetch=True)
            self.assertEqual(captured[-1]['official_update']['added'], 1)
            api.cmd_scoreboard(fetch=True)
            self.assertEqual(captured[-1]['official_update']['added'], 0)
            meetings.assert_called_once()
            api.cmd_scoreboard()
            self.assertEqual(captured[-1]['morning_trial']['all']['strategies']['exacta']['payout'], 1540)
            self.assertEqual(captured[-1]['dates'], [])
            self.assertFalse(list(self.data.glob('*.json')))

    def test_failed_refresh_keeps_prior_result(self):
        self.update(self.official)
        rid = '202606050402'
        entries = {rid:self.entries[self.rid]}
        with patch.object(jp, '_meetings', side_effect=jp.jra.Blocked('テスト')):
            status = jp.refresh(entries, now=self.now, root=self.data)
        self.assertTrue(status['warnings'])
        self.assertIn(self.rid,jp.read_day(self.day,self.data))

    def test_only_published_same_day_same_venue_links_are_used(self):
        code = '062026050420261213'
        page = 'pw01srl00' + code + '/06'
        key = 'pw01ses01' + code + '/BB'
        received = []
        def request(token, keep):
            self.assertFalse(keep)
            received.append(token)
            return {jp.jra.TOP: page+' pw01srl00072026040420261213/AA pw01srl00062026050420261212/A0',
                    page:key, key:'body'}[token]
        with patch.object(jp.jra,'fetch',side_effect=request):
            self.assertEqual(list(jp._meetings(self.day, {'06'}, self.day)),[(code,'body')])
        self.assertEqual(received, [jp.jra.TOP,page,key])

