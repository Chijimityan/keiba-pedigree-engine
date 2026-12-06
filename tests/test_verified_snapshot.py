"""期間を明示した更新が旧原文/監査と他父の比較母集団を壊さないこと。"""
import copy,importlib.util,json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
HERE=ROOT/'tests'
sys.path.insert(0,str(ROOT/'scripts'))
import import_stallion_book as ib
import stallionbook as sb
class VerifiedSnapshot(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.new=(HERE/'fixtures/verified_kiseki_snapshot.md').read_text();cls.prefix,cls.block=ib.split_addenda(cls.new)
  cls.old=(HERE/'fixtures/verified_old_book.md').read_text();cls.expected=ib.parse(cls.old,'キズナ');cls.updated=ib.parse(cls.old+'\n'+cls.block,'キズナ')
 def test_source_and_old_values_preserved(self):
  self.assertEqual(self.updated['source_markdown'],self.expected['source_markdown'])
  self.assertEqual(self.updated['book_only']['distance'],self.expected['distance'])
  self.assertEqual(self.updated['scoring_period'],dict(start='2021-01-01',end='2026-11-08',starts=246))
  self.assertNotEqual(self.updated['distance'],self.expected['distance'])
 def test_venue_uses_counts_not_rounded_printed_rates(self):
  v=ib.parse(self.new,'キセキ')['venue']['東京']['芝']
  self.assertEqual(v['n'],22);self.assertEqual(v['top3'],0.0909)
 def test_no_leak_of_new_venue_sample_into_other_sires_pool(self):
  original=sb._pool_view(self.expected);updated=sb._pool_view(self.updated)
  for kind,key in [('venue','東京'),('distance',1600),('baba','良'),('class','GI')]:self.assertEqual(sb._cond_rel(updated,kind,'芝',key),sb._cond_rel(original,kind,'芝',key))
 def test_count_mismatch_rejected(self):
  for title in ['集計走数: 246','| 芝 | 良 | 5-5-9-97 |']:
   bad=self.new.replace(title,title.replace('246','247') if '246' in title else title.replace('97','98'))
   with self.assertRaises(ValueError):ib.parse(bad,'キセキ')
 def test_invalid_period_and_duplicate_rejected(self):
  for md in [self.new.replace('2021-01-01〜2026-11-08','2026-11-09〜2026-11-08'),self.new+'\n'+self.block,self.new.replace('対象: JRA平地（父・芝ダート）','対象: 総合')]:
   with self.assertRaises(ValueError):ib.parse(md,'キセキ')
 def test_unmarked_addenda_stay_display_only(self):
  b=self.block.replace('## 追記：検算済み集計','## 追記：検算していない参考表')
  d=ib.parse(self.old+'\n'+b,'キズナ');self.assertEqual(d['distance'],self.expected['distance']);self.assertNotIn('scoring_period',d)
 def test_new_book_is_in_pool_and_period_returned(self):
  d=ib.parse(self.new,'キセキ');self.assertNotIn('book_only',d)
  sb._DB={sb.norm('キセキ'):d};sb._POOL={}
  try:
   out=sb.look('キセキ',venue='東京',surface='芝',distance=1600,baba='良')
   self.assertEqual(out['scoring_period']['starts'],246);self.assertEqual(out['scoring_basis_type'],'verified_snapshot');self.assertEqual(sb._pool_view(d),d)
  finally:sb._DB=None;sb._POOL={}
if __name__=='__main__':unittest.main()
