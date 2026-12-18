"""市場の全馬集合・有限値・式別ごとの発表時刻を混同しない。通信なし。"""
import contextlib
import copy
import datetime as dt
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import api
import prediction
import strategy_snapshot as s

RID='202605040910'
STAMP='2026-10-31 13:54:00'
HASH='a'*64


def horses():
    return [{'horse_id':f'h{i}','key':f'k{i}','umaban':str(i),'name':f'馬{i}',
             'runner_status':'entered','waku':str(i)} for i in range(1,7)]


def prices():
    return {str(i):{'odds':i+.5} for i in range(1,7)}


class MarketIntegrity(unittest.TestCase):
    def test_tied_win_prices_use_complete_provider_ranks(self):
        hs, o = horses(), prices()
        o["1"]["odds"] = o["2"]["odds"]
        for i, n in enumerate((2, 1, 3, 4, 5, 6), 1):
            o[str(i)]["ninki"] = n
        picks, meta = prediction.forecast(hs, o, {"status": "middle"})
        self.assertTrue(meta["top_tied"])
        self.assertEqual(picks["k2"]["rank"], 1)
        self.assertEqual(picks["k1"]["p_win"], picks["k2"]["p_win"])
        o["6"]["ninki"] = 1
        self.assertEqual(prediction.market_order(hs, o)[0]["umaban"], "1")

    def test_full_market_set_is_required_but_known_withdrawals_are_allowed(self):
        hs=horses();o=prices()
        self.assertIsNotNone(api._market_view(hs,o,{'status':'middle'}))
        self.assertIsNone(api._market_view(hs,dict(o,**{'7':{'odds':7.5}}),{'status':'middle'}))
        missing=copy.deepcopy(o);missing.pop('6')
        self.assertIsNone(api._market_view(hs,missing,{'status':'middle'}))
        hs[-1]['runner_status']='cancelled'
        o['6']['odds']=999.9
        self.assertIsNotNone(api._market_view(hs,o,{'status':'middle'}))
        hs[-1]['runner_status']='unknown'
        self.assertIsNone(api._market_view(hs,o,{'status':'middle'}))

    def test_invalid_values_are_rejected_without_keyerror_or_nan(self):
        for invalid in (None,True,float('nan'),float('inf'),.5,0,-1):
            o=prices();o['1']['odds']=invalid
            with self.subTest(value=invalid):self.assertIsNone(api._market_view(horses(),o,{'status':'middle'}))
        hs=horses();hs[1]['key']=hs[0]['key']
        self.assertIsNone(api._market_view(hs,prices(),{'status':'middle'}))

    def combo(self, *, market=None, combo_time='2026-10-31 13:55:00', combo_status='middle'):
        with patch.object(api,'race_file',return_value=(str(ROOT/'races/2026-10-31/x.json'),{'race_id':RID,'horses':horses()})), \
             patch.object(api.card_state,'refresh',return_value={'status':'current','sha256':HASH}), \
             patch.object(api.odds_mod,'fetch_odds',return_value=(market or prices(),{'status':'middle','official_datetime':STAMP})), \
             patch.object(api,'COMBOS_ODDS_TTL',0), \
             patch.object(api.odds_mod,'fetch_all',return_value=({'6':{'0102':{'low':8.1},'0103':{'low':9.2}}},
                    {'6':{'status':combo_status,'official_datetime':combo_time}})) as fetch_all, \
             contextlib.redirect_stdout(io.StringIO()) as out:
            api.cmd_combos(RID,'6','form','1|2,3')
        return json.loads(out.getvalue()),fetch_all

    def test_combos_rejects_surplus_runner_before_fetching_other_market(self):
        o=prices();o['7']={'odds':7.5}
        result,fetch=self.combo(market=o)
        self.assertEqual(result['error'],'no_odds');fetch.assert_not_called()

    def test_missing_combo_time_or_status_never_borrows_single_market_evidence(self):
        for kwargs in ({'combo_time':None},{'combo_status':None}):
            r,_=self.combo(**kwargs)
            self.assertEqual(r['single_official_datetime'],STAMP)
            self.assertEqual(r['single_odds_status'],'middle')
            if 'combo_time' in kwargs:self.assertIsNone(r['official_datetime'])
            else:self.assertIsNone(r['odds_status'])
            a={'race_id':RID,'context':{'date':'2026-10-31','surface':'芝'},
               'card_update':{'status':'current','sha256':HASH,'fetched_at':'2026-10-31T13:54:50+09:00'},
               'odds_meta':{'status':'middle','official_datetime':STAMP},'participation':{'decision':'hold'},
               'horses':[dict(h,odds=prices()[h['umaban']]['odds']) for h in horses()]}
            obs=[{'plan_index':0,'started_at':'2026-10-31T13:55:02+09:00',
                  'completed_at':'2026-10-31T13:55:10+09:00','response':r}]
            with patch.object(s.lock_predictions,'model_manifest',return_value={}):
                record=s.build(a,[{'type':'6','combos':[['1','2'],['1','3']],'points':2}],obs,
                    post_at='2026-10-31T14:00:00+09:00',analysis_started_at='2026-10-31T13:54:00+09:00',
                    analysis_completed_at='2026-10-31T13:55:00+09:00',
                    now=dt.datetime(2026,10,31,13,55,30,tzinfo=s.JST))
            self.assertFalse(record['observations'][0]['prices_complete'])
            self.assertEqual(record['decision'],'hold')


if __name__=='__main__':unittest.main()
