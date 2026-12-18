"""2歳の判定と警告は、予想時に確認できた材料だけに基づく。"""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import api
import condition
import engine_review as review
import stallionbook


def sample():
    races = [dict(date=d, surface='芝', distance=m, weight=w, chakujun=f, **{'class':c})
             for d,m,w,f,c in [('2026-10-25',1800,488,9,'L'),('2026-10-10',1600,486,9,'GIII'),
                                ('2026-06-13',1400,480,1,'新馬')]]
    profile=condition.weight_profile(races)
    return dict(key='h9',name='馬9',umaban='9',sexage='牡2',race_surface='ダート',past=races,n_past=3,
                weight=profile,weight_judge=condition.judge(profile,488),near_dist_runs=0,
                form_rating={'rating':1565,'runs':3})


def marks(h):
    other=dict(name='馬1',key='h1',umaban='1',form_rating={'rating':1650,'runs':1})
    return next(x for x in api.ai_marks([h,other]) if x['key']=='h9')


class EngineReview(unittest.TestCase):
    def test_first_dirt_and_one_weight_are_not_two_negatives(self):
        h=sample()
        b=marks(h)
        self.assertEqual((b['kill'],b['mark'],b['kill_why']),(0,'',[]))
        self.assertTrue(any('初ダート' in w for w in b['why']))
        self.assertEqual(marks(dict(h,weight_judge=condition.judge(h['weight'],480)))['form'], b['form'])
        self.assertEqual(marks(dict(h,weight_judge=condition.judge(h['weight'],None)))['form'], b['form'])
        for age in ['牡3','セ12','牝4',None]:
            a=marks(dict(h,sexage=age))
            self.assertEqual((a['kill'],a['mark']),(2,'消'))
            self.assertEqual(a['pts'], b['pts'])
        self.assertEqual(marks(dict(h,race_surface='芝'))['kill'],1)
        self.assertEqual(marks(dict(h,avg_finish5=10,double_digit_count=3))['mark'],'消')

    def test_only_confirmed_first_dirt(self):
        h=sample()
        self.assertTrue(review.first_dirt(dict(h,sexage='牝２')))
        for changed in (dict(race_surface='芝'),dict(race_surface=None),dict(past=[]),dict(n_past=4),
                        dict(form_rating={'runs':4}),dict(past_abroad=[{'surface':'ダート'}])):
            self.assertFalse(review.first_dirt(dict(h,**changed)))
        for key,val in [('surface','ダート'),('surface',''),('class','未勝利')]:
            rows=copy.deepcopy(h['past'])
            rows[-1][key]=val
            self.assertFalse(review.first_dirt(dict(h,past=rows)))

    def test_two_weight_observations_still_count(self):
        h=sample()
        h['past'][1].update(chakujun=3,weight=482)
        h['weight']=condition.weight_profile(h['past'])
        h['weight_judge']=condition.judge(h['weight'],488)
        self.assertEqual(marks(h)['kill'],1)
        self.assertIn('2走',marks(h)['kill_why'][0])

    def test_sparse_sire_has_context_without_scoring(self):
        book={'name':'父A','distance':[dict(surface='ダート',band='〜1900',n=6,win=0.0,top3=0.0)]}
        with patch.object(stallionbook,'db',return_value={'父A':book}):
            details=stallionbook.look('父A',surface='ダート',distance=1800)
        self.assertEqual(details['base_starts'],6)
        self.assertIsNone(details.get('md_top3'))
        details['distance']['rel_adj']=0.5
        h=dict(sample(),sire_book=details)
        b=marks(h)
        self.assertEqual(b['kill'],0)
        review.annotate([h],{'h9':b},{})
        self.assertIsNone(b['review']['market_rank'])
        self.assertIn('6走で3着内0%',str(b['review']))
        self.assertEqual(marks(dict(h,sexage='牡3'))['kill'],3)

    def test_disagreement_is_an_annotation_not_an_extra_pick(self):
        hs=[dict(key=str(i),umaban='',name=str(i)) for i in range(10)]
        fm={h['key']:dict(h,pts=-i,mark='消' if i==1 else '') for i,h in enumerate(hs)}
        before=copy.deepcopy(fm)
        review.annotate(hs,fm,{'1':{'rank':2},'8':{'rank':4},'9':{'rank':5},'6':{'rank':3}})
        self.assertEqual({k for k,x in fm.items() if 'review' in x},{'1','8'})
        self.assertEqual(fm['8']['review']['engine_rank'],9)
        review.annotate(hs,fm,{})
        self.assertEqual(fm,before)
