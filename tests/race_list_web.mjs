// 開いたまま出馬表を追加したとき、欠けていた1〜4R・12Rが一覧へ現れること。
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';

class Element {
  constructor(tag='div') { this.tag=tag; this.children=[]; this.listeners={}; this.value=''; this.classList={add(){},remove(){}}; }
  append(...xs) { this.children.push(...xs); }
  replaceChildren(...xs) { this.children=xs; }
  setAttribute(k,v) { this[k]=v; }
  addEventListener(k,fn) { this.listeners[k]=fn; }
  querySelector() { return null; }
}
const races = ['東京','京都','福島'].flatMap((v,i)=>Array.from({length:12},(_,j)=>({
  race_id:`2026${['050501','080501','030301'][i]}${String(j+1).padStart(2,'0')}`,
  kaisai:`${i===2?3:5}回${v}1日目`,R:`${j+1}R`,name:`${v}${j+1}R`,synced:true,grade:j===10?'GII':'',time:'15:30'
})));
let current = races.filter(r=>Number.parseInt(r.R,10)>=5&&Number.parseInt(r.R,10)<=11), fail=false, held=null;
const roots=new Map(),listeners={},requests=[],store=new Map();
const ctx=vm.createContext({console,Intl,URLSearchParams,
  document:{visibilityState:'visible',addEventListener:(k,fn)=>{listeners[k]=fn;},createElement:t=>new Element(t),
    querySelector(s){ if(!roots.has(s))roots.set(s,new Element());return roots.get(s); }},
  localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v)},
  history:{replaceState(){}},location:{search:'?date=20261107'},
  fetch:async (url,options)=>{
    requests.push({url,options});
    if(url.startsWith('/api/races')) {
      if(fail) throw new Error('一時的な取得失敗');
      if(held) return held;
      return {json:async()=>({races:current})};
    }
    return {json:async()=>({races:[]})};
  }});
const run=s=>vm.runInContext(s,ctx);
run(`const RealDate=Date;Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-11-06T04:00:00Z']));}
  static now(){return new RealDate('2026-11-06T04:00:00Z').getTime();}}`);
const source=readFileSync(process.env.APP_SOURCE||'web/public/app.js','utf8');
run(source.replace(/loadRaces\(\);\s*$/,''));
run('let selected=0;select=async(id)=>{selected++;S.cur=id;};');
const settle=()=>new Promise(r=>setTimeout(r,0));
const tabs=()=>roots.get('#venues').children.map(v=>v.children[1].children.map(b=>b.children[0].textContent));
await run('loadRaces()');await settle();
assert.equal(run('S.races.length'),21);
assert.equal(tabs().length,3);
run('S.data={preserve:true};S.form={race_id:S.cur,cols:[["1","2"]]};');
const stateBefore=run('JSON.stringify([S.cur,S.data,S.form,selected])');
store.set('marks:test','{"horse-id":"◎"}');

// バックエンドに全36Rが追加されても、既存の画面は21Rのまま。戻ってきたときに取り直す。
current=races;
listeners.visibilitychange();await settle();await settle();
assert.equal(run('S.races.length'),36,'同じ開催日のままでも全36Rへ更新する');
for(const list of tabs()) assert.deepEqual(list,Array.from({length:12},(_,i)=>String(i+1)));
assert.equal(run('JSON.stringify([S.cur,S.data,S.form,selected])'),stateBefore,'選択・解析・組んだ馬券は保持');
assert.equal(store.get('marks:test'),'{"horse-id":"◎"}');
assert(requests.filter(r=>r.url.startsWith('/api/races')).every(r=>r.options?.cache==='no-store'));

// 明示ボタンでも再取得。出馬表の全頭同期・解析を再実行しない。
current=races.map(r=>({...r,synced:false}));
assert(roots.get('#refresh-races')?.listeners.click,'一覧を更新ボタンを接続');
await roots.get('#refresh-races').listeners.click();await settle();
assert(run('S.races.every(r=>!r.synced)'));
assert.equal(run('JSON.stringify([S.cur,S.data,S.form,selected])'),stateBefore);

// 取得失敗時にも既存一覧・選択を消さず、再試行を案内する。
fail=true;
await roots.get('#refresh-races').listeners.click();await settle();
assert.equal(run('S.races.length'),36);
assert.match(roots.get('#refresh-races').textContent,/再試行/);
assert.equal(roots.get('#refresh-races').disabled,false);
fail=false;
await roots.get('#refresh-races').listeners.click();await settle();
assert.equal(roots.get('#refresh-races').textContent,'一覧を更新');

// 別日への切り替え中に、前の開催日の遅いレスポンスを混ぜない。
let resolve;
held=new Promise(r=>{resolve=r;});
const pending=roots.get('#refresh-races').listeners.click();
run('S.date="20261108";racesVersion++;');
resolve({json:async()=>({races:[]})});
await pending;await settle();
assert.equal(run('S.date'),'20261108');
assert.equal(run('S.races.length'),36);
assert.equal(roots.get('#refresh-races').disabled,false);
assert.match(readFileSync('web/public/index.html','utf8'),/id="refresh-races"/);
console.log(JSON.stringify({status:'PASS',all_venues_1_to_12:true,visibility_refresh:true,manual_refresh:true,
  marks_and_form_preserved:true,error_recovery:true,stale_response_rejected:true}));
