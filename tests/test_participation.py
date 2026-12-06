"""レース選別・100円均等の損益と、利益/軸確定を誤表示しない回帰。"""
from pathlib import Path
import copy
import datetime as dt
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import participation as p


def analysis(odds=(1.8, 4., 6., 9., 20., 40.), ratings=(50., 30., 20., 10., 0., -10.), race_name='3歳以上1勝クラス'):
    # 力の点（form_ai.rating）は既定では人気順と同じ並び（v4 で相手の選び方に使う）
    return {'race_id': '202605040910', 'race_name': race_name, 'context': {'surface': '芝'}, 'thin': False,
        'odds_meta': {'status': 'middle'}, 'card_update': {'status': 'current'},
        'horses': [{'horse_id': 'h'+str(i), 'umaban': str(i), 'name': '馬'+str(i),
            'runner_status': 'entered', 'odds': o, 'n_past': 3,
            'form_ai': {'pts': 10-i, 'kill': 0, 'rating': r},
            'sire_book': {'name': '父', 'distance': {'n': 100, 'top3': .3, 'rel_adj': 1.05}}}
            for i, (o, r) in enumerate(zip(odds, ratings), 1)]}


class ParticipationTests(unittest.TestCase):
    def test_axis_keeps_two_tickets_and_does_not_claim_edge(self):
        r=p.classify(analysis())
        self.assertEqual(r['kind'],'axis')
        self.assertEqual([x['type'] for x in r['plans']],['4','6'])          # 馬連を先に
        self.assertEqual(r['plans'][0]['combos'],[['1','2'],['1','3'],['1','4']])     # v5：相手は人気2〜4番＝3点
        self.assertEqual(r['plans'][1]['combos'],[['1','2'],['1','3'],['1','4']])
        self.assertEqual(r['plans'][0]['minimum_yen'],300)
        self.assertEqual(r['version'],'participation-research-v5')
        self.assertTrue(any('100%は保証されない' in x for x in r['reasons']))   # 過去の実績を添え、利益を言わない
        self.assertFalse(r['independent_edge_validated'])

    def test_balanced_box_is_six_ordered_tickets(self):
        r=p.classify(analysis((3.,4.,6.,10.,15.,30.)))
        self.assertEqual(r['kind'],'balanced')
        self.assertEqual(len({tuple(x) for x in r['plans'][0]['combos']}),6)
        self.assertEqual(r['plans'][0]['minimum_yen'],600)

    def test_fixed_odds_boundaries_are_not_relaxed(self):
        self.assertEqual(p.classify(analysis((2.,4.,6.,9.,20.,40.)))['kind'],'pass')
        self.assertEqual(p.classify(analysis((3.,4.,6.01,10.,15.,30.)))['kind'],'pass')

    def test_data_quality_guards(self):
        variants=[]
        for key,value in [('odds_meta',{'status':'yoso'}),('card_update',{'status':'mismatch'}),
                          ('race_id','202604040410'),('context',{'surface':'障害'})]:
            a=analysis();a[key]=value;variants.append(a)
        for field,value in [('odds',float('nan')),('odds',None),('odds',True),('runner_status','unknown'),('horse_id','h2'),('umaban','')]:
            a=analysis();a['horses'][0][field]=value;variants.append(a)
        for a in variants:
            with self.subTest(a=a):self.assertEqual(p.classify(a)['plans'],[])

    def test_axis_is_decided_by_win_odds_and_partners_are_second_to_fourth_favorites(self):
        # v2（2026-10-31）：資料・近走の確認で軸を外さない。
        # v5（2026-11-10）：相手は単勝の2〜4番人気。力の点（v4）・参考総合点（pts）・資料は相手選びに使わない。
        for field,value in [('sire_book',None),('n_past',1)]:
            a=analysis();a['horses'][0][field]=value
            self.assertEqual(p.classify(a)['kind'],'axis')
        a=analysis(ratings=(5., 0., -20., 40., 60., -30.))   # 力の点の上位は 5番人気(馬5)・4番人気(馬4) だが、相手には使わない
        for h in a['horses'][1:]:h['sire_book']=None
        a['horses'][5]['form_ai']['pts']=99
        r=p.classify(a)
        self.assertEqual([h['umaban'] for h in r['partners']],['2','3','4'])
        self.assertEqual(r['plans'][0]['combos'],[['1','2'],['1','3'],['1','4']])
        self.assertEqual(r['plans'][1]['combos'],[['1','2'],['1','3'],['1','4']])     # 馬単は1番人気が1着
        self.assertIn('人気',r['plans'][0]['selection_source'])
        self.assertTrue(any('2 馬2（2番人気）' in x for x in r['reasons']))
        a=analysis()
        a['horses'][0]['odds'],a['horses'][2]['odds']=6.,1.8   # 1番人気は馬番3。相手は人気順に 馬2(4.0)・馬1(6.0)・馬4(9.0)
        r=p.classify(a)
        self.assertEqual((r['axis']['umaban'],[h['umaban'] for h in r['partners']]),('3',['2','1','4']))
        self.assertEqual(r['plans'][0]['combos'],[['2','3'],['1','3'],['3','4']])     # 馬連は馬番の小さい順
        self.assertEqual(r['plans'][1]['combos'],[['3','2'],['3','1'],['3','4']])

    def test_newcomer_or_missing_rating_has_no_partners(self):
        r=p.classify(analysis(race_name='2歳新馬'))
        self.assertEqual((r['kind'],r['partners'],r['plans']),('axis',[],[]))
        self.assertTrue(any('見送り' in x for x in r['reasons']))
        for value in (None,float('nan'),True):
            a=analysis();a['horses'][3]['form_ai']['rating']=value
            r=p.classify(a)
            self.assertEqual((r['kind'],r['plans']),('axis',[]))

    def test_thin_race_keeps_axis_but_not_data_narrowed_box(self):
        a=analysis();a['thin']=True
        self.assertEqual(p.classify(a)['kind'],'axis')
        a=analysis((3.,4.,6.,10.,15.,30.));a['thin']=True
        r=p.classify(a)
        self.assertEqual((r['kind'],r['plans']),('pass',[]))
        self.assertIn('近走の判断材料が薄い',r['reasons'][0])

    def test_balanced_box_still_requires_md_and_past(self):
        a=analysis((3.,4.,6.,10.,15.,30.))
        for h in a['horses'][2:]:h['sire_book']=None
        self.assertEqual(p.classify(a)['kind'],'pass')

    def test_md_note_is_reference_only(self):
        a=analysis()
        a['horses'][0]['sire_book']['fav']={'surface':'芝','band':'〜1600','n':103,'win':.32,'top3':.592}
        r=p.classify(a)
        self.assertEqual(r['kind'],'axis')
        self.assertTrue(any('3着内59%・103走' in x and '軸の判断には使わない' in x for x in r['reasons']))
        a['horses'][0]['sire_book']['fav']['top3']=.2   # 資料の値を変えても軸・相手・買い目は変わらない
        r2=p.classify(a)
        self.assertEqual((r2['axis'],r2['partners'],r2['plans']),(r['axis'],r['partners'],r['plans']))

    def test_unknown_n_or_old_rel_is_not_invented_as_md_adverse(self):
        h=analysis()['horses'][0]
        h['sire_book']['distance']={'top3':0,'rel':0,'n_est':200}
        self.assertEqual(p.md_adverse(h),[])
        h['sire_book']['distance']={'top3':0,'n':24,'rel_adj':.85}
        self.assertEqual(p.md_adverse(h),['距離'])

    def test_ended_and_unknown_post_time_do_not_propose_bets(self):
        a=analysis();now=dt.datetime(2026,10,31,12,tzinfo=p.JST)
        for post in ('11:00',None,'unknown'):
            self.assertEqual(p.for_live(a,'2026-10-31',post,now)['plans'],[])
        r=p.for_live(a,'2026-10-31','13:00',now)
        self.assertEqual(r['decision'],'hold')

    def test_unvalidated_balanced_box_is_not_adopted_for_purchase(self):
        a=analysis((3.,4.,6.,10.,15.,30.))
        r=p.for_live(a,'2026-10-31','13:00',dt.datetime(2026,10,31,12,tzinfo=p.JST))
        self.assertEqual(r['kind'],'balanced')
        self.assertEqual(r['decision'],'pass')
        self.assertEqual(r['plans'],[])

    def test_price_gate_counts_the_total_sheet_cost(self):
        rows=[{'odds':6.1} for _ in range(6)]
        r=p.price_check(rows,'middle')
        self.assertEqual((r['total_yen'],r['minimum_hit_net_yen'],r['status']),(600,10,'review'))
        rows[0]['odds']=6.
        self.assertEqual(p.price_check(rows,'middle')['non_profit_combos'],1)
        rows[0]['odds']=5.9
        self.assertEqual(p.price_check(rows,'middle')['minimum_hit_net_yen'],-10)
        self.assertFalse(r['profitable_strategy_validated'])
        self.assertNotIn('ev',r)

    def test_incomplete_and_final_odds_do_not_pass_price_gate(self):
        for status,rows in [('result',[{'odds':10}]),('yoso',[{'odds':10}]),
                            ('middle',[{'odds':10},{'odds':None}]),('middle',[])]:
            self.assertEqual(p.price_check(rows,status)['status'],'unconfirmed')

    def test_classification_is_pure(self):
        a=analysis();original=copy.deepcopy(a);p.classify(a);self.assertEqual(a,original)


if __name__=='__main__':unittest.main()
