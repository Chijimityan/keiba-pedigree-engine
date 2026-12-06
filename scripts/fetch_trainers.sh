#!/bin/bash
# 9/12・9/13に出走する厩舎のプロファイルを取得する（多いので上位から順に）
cd "$(dirname "$0")/.."
python3 - <<'PY'
import sys, os, re, glob, collections, json
sys.path.insert(0,'scripts')
import netkeiba as nk, trainer
ids=collections.Counter(); nm={}
for f in glob.glob('data/cache/shutuba_20260604*.html')+glob.glob('data/cache/shutuba_20260904*.html'):
    s=open(f,encoding='utf-8',errors='replace').read()
    for tid,name in re.findall(r'trainer/result/recent/(\d+)/"[^>]*title="([^"]+)"', s):
        ids[tid]+=1; nm[tid]=name
order=[t for t,_ in ids.most_common()]
print('対象 %d厩舎' % len(order), flush=True)
db=trainer.load_db()
for i,tid in enumerate(order,1):
    if tid in db and db[tid].get('n_races',0)>=100:
        continue
    try:
        p=trainer.profile(tid, nm[tid], pages=12)
    except Exception as e:
        print('  !! %s %s: %s' % (tid, nm.get(tid), e), flush=True); continue
    db[tid]=p
    bb=p.get('best_bands') or []
    print('  [%3d/%3d] %-10s %3d走  %s' % (i, len(order), p['name'], p['n_races'],
        '  '.join('%s%.2f(n=%d)'%(b['band'],b['adj'],b['n']) for b in bb[:3])), flush=True)
    if i % 10 == 0: trainer.save_db(db)
trainer.save_db(db)
print('完了: %d厩舎' % len(db))
PY
