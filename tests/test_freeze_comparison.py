"""比較専用記録はダミー時刻・一時ディレクトリだけで検証する。"""
import copy
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import freeze_comparison as fc


class FreezeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'ticket_trials'
        self.day = '20300106'
        self.now = datetime(2030, 1, 6, 9, 40, tzinfo=fc.ev.JST)
        output = patch.object(fc, 'OUT', self.out)
        output.start()
        self.addCleanup(output.stop)
        clock = patch.object(fc, '_now', return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def sample(self, n=1, at='10:00'):
        rid = f'2030060102{n:02d}'
        horses = [dict(umaban=str(i), horse_id=str(2027000000+i), name=f'馬{i}', runner_status='entered',
                       odds=odds, win_ninki=pop, form_ai=dict(version='engine-v2-test', pts=score),
                       md_distance_trial=dict(version=fc.ev.MD_DISTANCE_VERSION, pts=score + 1))
                  for i, (odds, pop, score) in enumerate([(2, 2, 1), (2, 1, 2), (6, 3, 3), (7, 4, 4)], 1)]
        return dict(race_id=rid, race_name='3歳未勝利', horses=horses,
                    context=dict(date='2030-01-06', surface='芝', venue='中山', grade='未勝利'),
                    prediction=dict(ready=True, provisional=False, odds_status='middle'),
                    odds_meta=dict(status='middle', official_datetime='2030-01-06 09:00:00', type='単勝'),
                    card_update=dict(status='current', card=dict(race_id=rid, data1=at + '発走 / 芝1600m')))

    def lock(self, *races):
        data = dict(schema_version=2, date=self.day, races=[])
        for a in races:
            r = dict(race_id=a['race_id'], race_name=a['race_name'], analysis=a,
                     prediction=a['prediction'], post_time=a['card_update']['card']['data1'][:5],
                     locked_at='2030-01-06T09:10:00+09:00', horses=[])
            for h in a['horses']:
                slim = h.copy()
                slim['odds_at_lock'] = slim.pop('odds')
                slim['reference_form'] = slim.pop('form_ai')
                r['horses'].append(slim)
            data['races'].append(r)
        return data

    def test_analysis_first_valid_at_exact_cutoff(self):
        data = self.sample(at='09:42')
        before = copy.deepcopy(data)
        result = fc.freeze('2030-01-06', data)
        self.assertEqual((result['n_races'], result['skipped']), (1, []))
        self.assertEqual(before, data)
        path = Path(result['path'])
        self.assertTrue(path.name.startswith('morning_20300106'))
        self.assertEqual(path.parent, self.out)
        race = result['races'][0]
        self.assertNotIn('sources', race)
        self.assertEqual(race['odds_at'], '2030-01-06T09:00:00+09:00')
        self.assertEqual(race['locked_at'], self.now.isoformat())
        self.assertEqual(race['trial'], dict(favorite='2', picks=['4', '3'], mixed=['4', '1'],
                                              popular=['1', '3'], matched=False))
        self.assertFalse(race['shinba'])
        chosen, invalid = fc.ev._ticket_locks([path])
        self.assertEqual((list(chosen), invalid), ([race['race_id']], {}))
        report = fc.ev.morning_trial(self.out, result_dir=self.root)
        self.assertEqual((report['saved'], report['invalid'], report['manual']['selected']), (1, 0, 0))

    def test_normal_lock_stamp_is_never_reused(self):
        data = self.lock(self.sample(at='09:41'), self.sample(2))
        file = self.root / 'normal.json'
        file.write_text(json.dumps(data))
        original = file.read_bytes()
        report = fc.freeze(self.day, file)
        self.assertEqual(report['n_races'], 1)
        self.assertEqual(len(report['skipped']), 1)
        saved = report['races'][0]
        self.assertEqual(saved['R'], 2)
        self.assertEqual(saved['locked_at'], self.now.isoformat())
        self.assertEqual(saved['horses'][1]['odds_at_lock'], 2)
        self.assertEqual(saved['horses'][1]['md_distance_trial']['pts'], 3)
        self.assertEqual(file.read_bytes(), original)
        self.assertNotIn('analysis', saved)

    def test_folder_keeps_original_lock_and_adds_only_new_valid_races(self):
        folder = self.root / 'analysis'
        folder.mkdir()
        first = folder / '1.json'
        data = self.sample()
        first.write_text(json.dumps(data))
        existing = Path(fc.freeze(self.day, first)['path'])
        original = existing.read_bytes()
        data['horses'][0]['odds'] = 1.5
        first.write_text(json.dumps(data))
        (folder / '2.json').write_text(json.dumps(dict(self.sample(2), race_name='メイクデビュー中山')))
        (folder / '3.json').write_text('invalid')
        (folder / '4.json').write_text(json.dumps(self.sample(4, at='09:39')))
        report = fc.freeze(self.day, folder)
        self.assertEqual((report['n_races'], len(report['skipped'])), (1, 3))
        race = report['races'][0]
        self.assertTrue(race['shinba'])
        self.assertEqual(race['trial']['mixed'], ['1', '3'])
        self.assertFalse(race['trial']['matched'])
        self.assertEqual(existing.read_bytes(), original)
        self.assertEqual(len(list(self.out.glob('morning_*.json'))), 2)
        self.assertIsNone(fc.freeze(self.day, first)['path'])

    def test_off_day_no_future_or_past_registration(self):
        for day in ('20300105', '20300107'):
            self.assertIsNone(fc.freeze(day, self.sample())['path'])
        for time in ('2030-01-05T20:00:00', '2030-01-06T09:40:00.001'):
            data = self.lock(self.sample())
            data['races'][0]['locked_at'] = time
            if time.startswith('2030-01-05'):
                data['races'][0]['analysis']['odds_meta']['official_datetime'] = '2030-01-05 19:59:00'
            self.assertIsNone(fc.freeze(self.day, data)['path'])
        self.assertFalse(self.out.exists())

    def test_only_first_valid_entry_is_saved_even_with_scratches(self):
        a = self.sample()
        a['horses'][2].update(runner_status='cancelled', odds=None, form_ai=None)
        a['horses'][0]['md_effect'] = {'version': 'engine-v2-test', 'plain_pts': 1, 'sire_pts': 2}
        bad = self.lock(a)['races'][0]
        bad['horses'][1]['odds_at_lock'] = 99
        data = self.lock(a, a)
        data['races'].insert(0, bad)
        result = fc.freeze(self.day, data)
        self.assertEqual((result['n_races'], len(result['skipped'])), (1, 2))
        race = result['races'][0]
        # 取消後に配信人気が1,2,4と飛ぶため、単勝同率の1・2番は馬番順で判定する。
        self.assertEqual(race['trial']['favorite'], '1')
        self.assertEqual(race['trial']['mixed'], ['4', '2'])
        self.assertEqual(len(race['horses']), 4)
        self.assertEqual(race['horses'][0]['md_effect'], a['horses'][0]['md_effect'])

    def test_publication_failure_leaves_no_incomplete_record(self):
        with patch.object(fc.os, 'link', side_effect=FileExistsError):
            with self.assertRaises(FileExistsError):
                fc.freeze(self.day, self.sample())
        self.assertFalse(list(self.out.glob('morning_*')))
        self.assertEqual(fc.freeze(self.day, self.sample())['n_races'], 1)

    def test_rejects_bad_status_or_identity_then_accepts_valid(self):
        invalid = []
        for field, key, val in [('odds_meta', 'status', 'final'), ('prediction', 'odds_status', 'yoso'),
                                ('prediction', 'ready', False), ('prediction', 'provisional', True),
                                ('card_update', 'status', 'error'), ('context', 'surface', '障害'),
                                ('context', 'date', '2030-01-05'), ('odds_meta', 'official_datetime', '2030-01-06 09:41:00')]:
            a = self.sample()
            a[field][key] = val
            invalid.append(a)
        for key, val in [('runner_status', 'unknown'), ('horse_id', '2027000002'), ('odds', None), ('form_ai', {})]:
            a = self.sample()
            a['horses'][0][key] = val
            invalid.append(a)
        invalid.extend([dict(self.sample(), result={'final': True}), dict(self.sample(), post_time='11:00'),
                        dict(self.lock(self.sample()), schema_version=1)])
        for a in invalid:
            result = fc.freeze(self.day, a)
            self.assertEqual((result['path'], result['n_races'], len(result['skipped'])), (None, 0, 1))
        self.assertEqual(fc.freeze(self.day, self.sample())['n_races'], 1)

    def test_deadline_crossed_during_validation_only_removes_affected_race(self):
        later = self.now + timedelta(microseconds=1)
        self.clock.side_effect = [self.now, self.now, later, later, later]
        result = fc.freeze(self.day, self.lock(self.sample(at='09:42'), self.sample(2)))
        self.assertEqual([r['R'] for r in result['races']], [2])
        self.assertEqual(result['races'][0]['locked_at'], later.isoformat())
        self.assertEqual(len(list(self.out.glob('*.json'))), 1)

    def test_concurrent_calls_publish_only_once(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: fc.freeze(self.day, self.sample()), range(4)))
        self.assertEqual(sum(r['n_races'] for r in replies), 1)
        self.assertEqual(len(list(self.out.glob('morning_*.json'))), 1)
