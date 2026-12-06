#!/bin/bash
# 厩舎プロファイルを25ページ（約500走）に拡張する。既存キャッシュは再利用される。
cd "$(dirname "$0")/.."
python3 - <<'PY'
import sys; sys.path.insert(0,'scripts')
import trainer
db=trainer.load_db()
order=sorted(db.items(), key=lambda kv: -(kv[1].get('n_races') or 0))
print('対象 %d厩舎（12→25ページに拡張）' % len(db), flush=True)
for i,(tid,v) in enumerate(order,1):
    nm=v.get('name','')
    try:
        p=trainer.profile(tid, nm, pages=25)
    except Exception as e:
        print('  !! %s %s: %s'%(tid,nm,e), flush=True); continue
    db[tid]=p
    if i%20==0:
        trainer.save_db(db)
        print('  [%3d/%3d] %-8s %3d走 総合%.2f' % (i,len(order),nm,p['n_races'],p.get('overall_adj') or 0), flush=True)
trainer.save_db(db)
n=[v['n_races'] for v in db.values()]
print('完了 %d厩舎 / 平均%d走 / 最小%d走' % (len(db), sum(n)//len(n), min(n)))
PY
