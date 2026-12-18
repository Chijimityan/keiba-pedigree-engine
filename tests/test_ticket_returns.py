"""発走前に組んだ2点だけを公式払戻で精算し、検証期間・分母を固定する。"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import evaluate_predictions as ev


class TicketReturnsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.paths = []
        self.date = '2026-11-08'
        self.race = {
            'race_id': '202605050201', 'race_name': '2歳未勝利', 'post_time': '10:00',
            'locked_at': self.date + 'T09:58:00+09:00',
            'prediction': {'ready': True, 'odds_status': 'middle'},
            'horses': [{'umaban': str(n), 'horse_id': str(100 + n), 'runner_status': 'entered',
                        'odds_at_lock': n + 1, 'reference_form': {'version': 'engine-v2-test', 'pts': pts}}
                       for n, pts in enumerate([10, 6, 7, 8], 1)]}
        self.result = {
            'date': self.date, 'race_id': self.race['race_id'], 'surface': '芝', 'class': '未勝利',
            'runners': [{'umaban': n, 'horse_id': str(100 + n), 'finish_raw': finish}
                        for n, finish in enumerate(['2', '4', '3', '1'], 1)],
            'payout': {'馬単': [{'num': '4-1', 'yen': 1230}], '馬連': [{'num': '1-4', 'yen': 650}]}}

    def lock(self, *races, date=None):
        day = (date or self.date).replace('-', '')
        path = self.root / f'{day}_{len(self.paths)}.json'
        path.write_text(json.dumps({'schema_version': 2, 'date': day, 'races': races}))
        self.paths.append(path)

    def results(self, *races):
        path = self.root / (races[0]['date'] + '.json')
        path.write_text(json.dumps(races))

    def report(self):
        return ev.ticket_returns(self.paths, result_dir=self.root)

    def test_validation_window_is_separate_from_rule_selection(self):
        self.lock(self.race)
        self.results(self.result)
        self.assertEqual(self.report()['validation']['races'], 0)
        day = '2026-12-13'
        rid = '202606050401'
        self.lock(dict(self.race, race_id=rid, locked_at=day+'T09:55:00+09:00'), date=day)
        self.results(dict(self.result, date=day, race_id=rid))
        report = self.report()
        self.assertEqual(report['validation']['start'], day)
        self.assertEqual(report['validation']['races'], 1)
        self.assertEqual(report['all']['races'], 2)
        self.assertEqual(report['without_latest']['end'], self.date)

    def test_official_finish_never_replaces_pre_race_prices(self):
        self.result['payout']['単勝'] = [{'num': '4', 'yen': 370}]
        for h, x in zip(self.race['horses'], self.result['runners']):
            h['name'] = x['name'] = '馬' + h['umaban']
            x['pop'] = 5 - x['umaban']
        joined = ev.match_jra(self.race, self.result)
        self.assertTrue(joined[3]['win'])
        self.assertEqual(joined[0]['odds_at_lock'], 2)
        self.assertNotIn('pop', joined[0])
        self.result['runners'][0]['umaban'] = 4
        with self.assertRaises(ValueError):
            ev.match_jra(self.race, self.result)

    def test_different_versions_in_one_race_are_not_comparable(self):
        self.lock(self.race)
        self.results(self.result)
        report = self.report()
        self.assertEqual(report['by_version']['engine-v2-test'], report['all'])
        self.race['horses'][1]['reference_form']['version'] = 'engine-v2-test2'
        with self.assertRaisesRegex(ValueError, '評価版が混在'):
            ev._ticket_order(self.race)

    def test_last_valid_lock_precedes_cutoff_and_newer_unusable_locks(self):
        self.lock(dict(self.race, locked_at=self.date + 'T09:50:00'))
        self.race['horses'][0]['odds_at_lock'] = 10
        self.lock(self.race)  # ちょうど2分前。2番が1番人気になり馬単は外れ。
        self.race['horses'][0]['odds_at_lock'] = 2
        self.lock(dict(self.race, locked_at=self.date + 'T09:58:00.001'))
        self.lock(dict(self.race, prediction={'ready': True, 'odds_status': 'yoso'}))
        self.results(self.result)
        report = self.report()
        self.assertEqual(report['all']['races'], 1)
        self.assertEqual(report['all']['strategies']['exacta']['payout'], 0)
        self.assertEqual(report['all']['matched'], 0)
        self.assertEqual(report['invalid_snapshots']['発走2分前を過ぎた保存'], 1)

    def test_agreement_decisions_and_same_day_read_once(self):
        other = dict(self.race, race_id='202605050202')
        self.lock(self.race, other)
        self.results(self.result, dict(self.result, race_id=other['race_id']))
        reads = []
        read_text = Path.read_text

        def track(path, *args, **kwargs):
            if path.name == self.date + '.json':
                reads.append(path)
            return read_text(path, *args, **kwargs)

        with patch.object(Path, 'read_text', track):
            report = self.report()
        self.assertEqual(len(reads), 1)
        self.assertEqual(report['all']['matched'], 2)
        self.assertEqual(report['without_latest']['races'], 0)
        s = report['all']['strategies']
        self.assertEqual(s['exacta'], dict(races=2, hits=2, stake=400, refund=0, payout=2460,
                                           roi=615.0, max_payout=1230, roi_without_max=307.5,
                                           days=1, losing_days=0, max_losing_streak=0, max_drawdown=0))
        self.assertEqual(s['switch_agree'], s['quinella'])
        self.assertEqual(s['quinella']['payout'], 1300)
        self.assertEqual(s['market_quinella']['payout'], 0)
        self.assertEqual(s['skip_agree']['races'], 0)
        self.assertIsNone(s['skip_agree']['roi'])
        self.assertEqual(s['skip_agree']['days'], 0)
        self.assertEqual(s['market_quinella']['max_drawdown'], 400)
        self.assertEqual(s['market_quinella']['max_losing_streak'], 2)
        self.assertEqual(s['market_quinella']['losing_days'], 1)
        for key in ('select_quinella', 'select_exacta', 'select_trio', 'select_trifecta', 'select_box'):
            self.assertEqual(s[key]['races'], 0)

    def triple(self):
        self.race['horses'][0]['reference_form']['pts'] = 0  # 4・3が従来、4・2が比較
        for h, rank in zip(self.result['runners'], '1342'):
            h['finish_raw'] = rank
        self.result['payout']['馬単'][0]['num'] = '1-4'
        self.result['payout']['3連複'] = [dict(num='1-2-4', yen=560)]
        self.result['payout']['3連単'] = [dict(num='1-4-2', yen=1860)]
        self.lock(self.race)
        self.results(self.result)

    def test_split_and_triple_directions(self):
        self.triple()
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['select_quinella']['payout'], 650)
        self.assertEqual(stats['select_exacta']['payout'], 0)
        for k, cost, pay in [('select_trio', 100, 560), ('select_trifecta', 200, 1860), ('select_box', 600, 1860)]:
            self.assertEqual((stats[k]['stake'], stats[k]['payout']), (cost, pay))
        for h, rank in zip(self.result['runners'], '2143'):
            h['finish_raw'] = rank
        for k, n in [('馬単','2-1'),('馬連','1-2'),('3連単','2-1-4')]:
            self.result['payout'][k][0]['num'] = n
        self.results(self.result)
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['select_trifecta']['payout'], 0)
        self.assertEqual(stats['select_box']['payout'], 1860)
        self.assertEqual(stats['select_exacta']['payout'], 1230)
        self.assertEqual(stats['exacta']['payout'], 0)

    def test_three_way_dead_heat_settlement_and_missing_lines(self):
        self.triple()
        self.result['runners'][1]['finish_raw'] = '2'
        self.result['payout']['馬単'].append(dict(num='1-2', yen=510))
        self.result['payout']['馬連'].append(dict(num='1-2', yen=280))
        self.results(self.result)
        part = self.report()['all']
        self.assertEqual(part['triple_missing'], {'三連単': 1})
        self.assertEqual(part['strategies']['select_trio']['payout'], 560)
        self.assertEqual(part['strategies']['select_trifecta']['races'], 0)
        self.result['payout']['3連単'].append(dict(num='1-2-4', yen=1080))
        self.results(self.result)
        part = self.report()['all']
        self.assertEqual(part['triple_missing'], {})
        self.assertEqual(part['strategies']['select_trifecta']['payout'], 2940)
        self.assertEqual(part['strategies']['select_box']['hits'], 1)

    def test_triple_void_refunds_entire_box(self):
        self.triple()
        self.result['runners'][1]['finish_raw'] = '除外'
        self.result['runners'][2]['finish_raw'] = '3'
        self.result['payout']['3連単'][0]['num'] = '1-4-3'
        self.result['payout']['3連複'][0]['num'] = '1-3-4'
        self.results(self.result)
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['select_box']['refund'], 600)
        self.assertIsNone(stats['select_trio']['roi'])
        self.assertEqual(stats['select_quinella']['refund'], 100)

    def test_paired_md_only_when_every_active_horse_has_the_same_version(self):
        for h, pts in zip(self.race['horses'], [0, 3, 2, 1]):
            h['md_distance_trial'] = dict(version=ev.MD_DISTANCE_VERSION, pts=pts)
            h['md_effect'] = dict(version='engine-v2-test', plain_pts=pts, sire_pts=pts)
        self.lock(self.race)
        self.results(self.result)
        period = self.report()['all']
        self.assertEqual(period['md']['changed'], 1)
        self.assertEqual(period['md']['distance']['hits'], 0)
        self.assertEqual(period['md']['current']['hits'], 1)
        self.assertEqual(period['effects']['jockey_changed'], 1)
        self.race['horses'][0]['md_effect']['sire_pts'] = None
        self.race['horses'][0]['md_distance_trial']['version'] = 'different'
        self.lock(self.race)
        bad = self.report()['all']
        self.assertEqual(bad['effects']['paired'], 0)
        self.assertEqual(bad['md']['paired'], 0)
        self.assertEqual(bad['races'], 1)

    def test_morning_cannot_silently_change_the_rule(self):
        plan = ev.ticket_plan(*ev._ticket_order(self.race), False)
        self.lock(dict(self.race, trial=plan, shinba=False))
        p = self.paths[0].rename(self.root / 'morning_test.json')
        self.assertEqual(ev.morning_trial(self.root)['matched'], 1)
        p.write_text(p.read_text().replace('"matched": true', '"matched": false'))
        self.assertEqual(ev.morning_trial(self.root)['invalid'], 1)

    def test_saved_md_morning_separate_from_the_select_rule(self):
        plan = ev.ticket_plan(*ev._ticket_order(self.race), False)
        self.assertTrue(plan['matched'])
        src = self.root / 'md_plans' / 'saved.json'
        src.parent.mkdir()
        payload = dict(race_id=self.race['race_id'], created_at=self.date+'T07:00:00',
                       example_tickets=[dict(type='馬連', members=[self.race['horses'][0], h])
                                        for h in self.race['horses'][2:]])
        src.write_text(json.dumps(payload))
        source = dict(file=src.name, sha256=ev.hashlib.sha256(src.read_bytes()).hexdigest())
        self.lock(dict(self.race, trial=plan, shinba=False, sources={'plan':source}))
        self.paths[0].rename(self.root/'morning_example.json')
        self.results(self.result)
        report = ev.morning_trial(self.root, result_dir=self.root)
        self.assertEqual(report['manual']['stats']['payout'], 650)
        self.assertEqual(report['all']['strategies']['select_quinella']['races'], 0)
        src.write_text('{}')
        report = ev.morning_trial(self.root, result_dir=self.root)
        self.assertEqual(report['manual']['invalid'], 1)
        self.assertIsNone(report['manual']['stats']['roi'])

    def test_drawdown_orders_by_official_start_then_race_id(self):
        # 発走順は4→2→3→1。2と3は同時刻、3は保存した発走時刻を使う。
        races, results = [], []
        for i, start in [(3, ''), (1, '10:05'), (2, '10:00'), (4, '9:50')]:
            rid = f'2026050502{i:02d}'
            races.append(dict(self.race, race_id=rid, locked_at=self.date + 'T09:20:00'))
            result = dict(copy.deepcopy(self.result), race_id=rid, start=start)
            if i in (2, 4):
                result['runners'][0]['finish_raw'] = '1'
                result['runners'][3]['finish_raw'] = '2'
                result['payout']['馬単'][0]['num'] = '1-4'
            results.append(result)
        self.lock(*races)
        self.results(*results)
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['exacta']['max_losing_streak'], 2)
        self.assertEqual(stats['exacta']['max_drawdown'], 400)
        self.assertEqual(stats['exacta']['losing_days'], 0)
        self.assertEqual(stats['quinella']['max_drawdown'], 0)

    def test_skips_and_refunds_do_not_break_streak_or_count_as_days(self):
        def settled(day, payout, stake=200):
            return {'date': day, 'example': {'stake': stake, 'refund': 200 - stake, 'payout': payout}}

        rows = [
            settled('2026-11-07', 1000), settled('2026-11-07', 0),
            {'date': '2026-11-08', 'example': None}, settled('2026-11-08', 0, stake=0),
            settled('2026-11-14', 0, stake=100), settled('2026-11-14', 150),
            settled('2026-11-15', 200),
        ]
        stats = ev._ticket_stats(rows, 'example')
        self.assertEqual((stats['races'], stats['hits'], stats['refund']), (5, 3, 300))
        self.assertEqual((stats['days'], stats['losing_days']), (3, 1))
        self.assertEqual(stats['max_losing_streak'], 2)
        # 800円の山→450円。150円の的中で連敗は止まるが、収支はさらに50円減る。
        self.assertEqual(stats['max_drawdown'], 350)

    def test_tied_odds_use_published_order_or_legacy_number(self):
        self.race['horses'][1]['odds_at_lock'] = 2
        self.lock(self.race)
        self.results(self.result)
        self.assertEqual(self.report()['all']['strategies']['exacta']['payout'], 1230)
        for h, n in zip(self.race['horses'], [2, 1, 3, 4]):
            h['win_ninki'] = n
        self.lock(self.race)
        self.assertEqual(self.report()['all']['strategies']['exacta']['payout'], 0)

    def test_shinba_stays_market_only_and_latest_racing_date_is_excluded(self):
        self.lock(self.race)
        self.results(self.result)
        day = '2026-11-14'
        race = dict(self.race, race_name='メイクデビュー東京', race_id='202605050301',
                    locked_at='2026-11-13T19:00:00+09:00')
        self.lock(race, date=day)
        self.results(dict(self.result, date=day, race_id=race['race_id'], **{'class': '新馬'}))
        report = self.report()
        self.assertEqual((report['all']['days'], report['all']['previous_day']), (2, 1))
        self.assertEqual(report['latest_date'], day)
        self.assertEqual(report['without_latest']['end'], self.date)
        self.assertEqual(report['without_latest']['races'], 1)
        self.assertEqual(report['all']['matched'], 1)
        self.assertEqual(report['all']['strategies']['skip_agree']['stake'], 200)
        self.assertEqual(report['all']['strategies']['exacta']['payout'], 1230)

    def test_refund_only_on_void_combinations_and_no_replacement(self):
        self.lock(self.race)
        self.result['runners'][2]['finish_raw'] = '取消'
        self.results(self.result)
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['exacta']['stake'], 100)
        self.assertEqual(stats['exacta']['refund'], 100)
        self.assertEqual(stats['exacta']['payout'], 1230)
        self.assertEqual(stats['market_quinella']['payout'], 0)
        self.result['runners'][2]['finish_raw'] = '中止'
        self.results(self.result)
        self.assertEqual(self.report()['all']['strategies']['exacta']['stake'], 200)

    def test_dead_heat_sums_both_tickets_but_counts_one_hit_race(self):
        self.lock(self.race)
        for h, finish in zip(self.result['runners'], ['1', '4', '2', '2']):
            h['finish_raw'] = finish
        self.result['payout'] = {'馬単': [{'num': '1-4', 'yen': 660}, {'num': '1-3', 'yen': 440}],
                                 '馬連': [{'num': '1-4', 'yen': 390}, {'num': '1-3', 'yen': 270}]}
        self.results(self.result)
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['exacta']['hits'], 0)
        self.assertEqual(stats['quinella']['hits'], 1)
        self.assertEqual(stats['quinella']['payout'], 660)
        self.assertEqual(stats['market_quinella']['payout'], 270)
        self.result['payout']['馬連'].pop()
        self.results(self.result)
        self.assertEqual(self.report()['all']['races'], 0)
        self.result['payout']['馬単'].pop()  # 両券種の同じ組が欠けても、着順から判別する。
        self.results(self.result)
        self.assertEqual(self.report()['all']['races'], 0)

    def test_first_place_dead_heat_requires_both_exacta_directions(self):
        self.lock(self.race)
        self.result['runners'][0]['finish_raw'] = '1'
        self.results(self.result)  # 1番と4番が同着、馬単は4→1しかない。
        self.assertEqual(self.report()['all']['races'], 0)
        self.result['payout']['馬単'].append({'num': '1-4', 'yen': 850})
        self.results(self.result)
        stats = self.report()['all']['strategies']
        self.assertEqual(stats['exacta']['payout'], 1230)
        self.assertEqual(stats['quinella']['payout'], 650)

    def test_reversed_or_duplicated_exacta_is_excluded(self):
        self.lock(self.race)
        self.result['payout']['馬単'][0]['num'] = '1-4'
        self.results(self.result)
        self.assertEqual(self.report()['all']['races'], 0)
        self.result['payout']['馬単'] = [{'num': '4-1', 'yen': 1230}] * 2
        self.results(self.result)
        self.assertEqual(self.report()['all']['races'], 0)

    def test_missing_payout_or_unverified_identity_never_counts_as_loss(self):
        self.lock(self.race)
        self.assertEqual(self.report()['all']['races'], 0)
        swapped = copy.deepcopy(self.result)
        swapped['runners'][0]['umaban'], swapped['runners'][1]['umaban'] = 2, 1
        for bad in [swapped, dict(self.result, payout={}), dict(self.result, surface='障害')]:
            self.results(bad)
            report = self.report()
            self.assertEqual(sum(report['skipped'].values()), 1)
            self.assertEqual(report['all']['strategies']['exacta']['stake'], 0)
            self.assertIsNone(report['all']['strategies']['exacta']['roi'])


if __name__ == '__main__':
    unittest.main()
