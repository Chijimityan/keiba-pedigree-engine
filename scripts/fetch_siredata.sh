#!/bin/bash
# 9/12・9/13に出走する馬の父・母父について、netkeibaの距離別集計を取る
cd "$(dirname "$0")/.."
python3 - <<'PY'
import sys, os, json, glob, collections
sys.path.insert(0,'scripts')
import netkeiba as nk, aptitude, siredata
need=collections.Counter(); ids={}
for d in ['2026-09-12','2026-09-13']:
    for f in glob.glob('races/%s/*.json'%d):
        if f.endswith(('_predicted.json','_result.json')): continue
        for h in json.load(open(f,encoding='utf-8'))['horses']:
            ped=h['pedigree']; g1=ped.get('gen1') or [None,None]; g2=ped.get('gen2') or [None]*4
            if g1[0] and g1[0]['id']: need[('sire',g1[0]['id'])]+=1; ids[g1[0]['id']]=aptitude.norm(g1[0]['name'])
            if g2[2] and g2[2]['id']: need[('bms',g2[2]['id'])]+=1; ids[g2[2]['id']]=aptitude.norm(g2[2]['name'])
print('対象: 父%d頭 / 母父%d頭' % (
    len({k for k,_ in need if k=='sire'} & set()) or len([1 for k,_ in need if k=='sire']),
    len([1 for k,_ in need if k=='bms'])), flush=True)
db=siredata.load_db()
done=0
for (kind,hid),cnt in need.most_common():
    key='%s:%s'%(kind,hid)
    if key in db: continue
    try:
        st=siredata.fetch(hid, as_bms=(kind=='bms'))
    except Exception as e:
        print('  !! %s %s: %s'%(key, ids.get(hid,''), e), flush=True); continue
    if st:
        db[key]=st; done+=1
        tot=sum(sum(v['n'] for v in d.values()) for d in st.values())
        print('  %-4s %-18s %5d走 (出走%d頭)'%(kind, ids.get(hid,'')[:18], tot, cnt), flush=True)
    if done % 15 == 0: siredata.save_db(db)
siredata.save_db(db)
print('完了: %d件 / DB %d件' % (done, len(db)))
PY
