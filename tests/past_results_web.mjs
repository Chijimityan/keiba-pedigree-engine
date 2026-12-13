// 標準VMで「過去の結果」の画面を確かめる。2030-01-07 追加。
// ユーザー「過去のレース結果も見れるようにして データある分でいいから」。
// テストの開催日・出走馬・着順・払戻・印・判定はすべて架空。
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';

class Element {
  constructor(tag='div') { this.tag=tag; this.children=[]; this.listeners={}; this.value=''; this.open=false; this.classList={add(){},remove(){}}; }
  append(...xs) { this.children.push(...xs); }
  replaceChildren(...xs) { this.children=xs; }
  setAttribute(k,v) { this[k]=v; }
  addEventListener(k,fn) { this.listeners[k]=fn; }
  querySelector() { return null; }
}
const fx=JSON.parse(readFileSync('tests/fixtures/past_results_synthetic.json','utf8'));
const asked=[];
const roots=new Map(),store=new Map();
const ctx=vm.createContext({console, Intl, document:{createElement:t=>new Element(t),querySelector(s){
  if(!roots.has(s)) roots.set(s,new Element()); return roots.get(s);
}},localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v)},
fetch:async(url)=>{ asked.push(url);
  if(url.startsWith('/api/past-days')) return {json:async()=>({days:fx.days})};
  if(url.startsWith('/api/past-results?date=20300106')) return {json:async()=>fx.results};
  if(url.startsWith('/api/past-results')) return {json:async()=>({date:'',races:[],note:''})};
  return {json:async()=>({races:[]})}; }});
const run=code=>vm.runInContext(code,ctx);
run(`const RealDate=Date; Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2030-01-07T01:00:00Z']));}
  static now(){return new RealDate('2030-01-07T01:00:00Z').getTime();}}`);
run(readFileSync('web/public/app.js','utf8').replace(/loadRaces\(\);\s*$/,''));
const walk=x=>x instanceof Element?[x,...x.children.flatMap(walk)]:[];
const str=n=>typeof n==='string'?n:(n.textContent||'')+n.children.map(str).join('');
const flush=()=>new Promise(r=>setTimeout(r,0));

// 1) 見出しの「過去の結果」から開く：一覧は通信なしのAPIだけ、新しい日から。レースのタブは消す
ctx.document.querySelector('#venues').children=[new Element('div')];
await run('showPast(null, true)'); await flush();
assert.deepEqual(asked.slice(0,2),['/api/past-days','/api/past-results?date=20300106']);
assert.equal(run('S.view'),'past');
assert.equal(roots.get('#venues').children.length,0);
let page=walk(roots.get('#main'));
const sel=page.find(n=>n.tag==='select');
assert.equal(sel.value,'2030-01-06');
assert.match(str(sel.children[0]),/^2030\/1\/6（日） 試験A・試験B 3R$/);
assert.equal(sel.children.length,fx.days.length);

// 2) レースごとの1行：番号・名前・格・上位3頭・馬連と馬単の払戻・その日の判定
const sums=page.filter(n=>n.className==='past-sum').map(str);
assert.equal(sums.length,3);
const miyako=sums.find(t=>/試験B11R/.test(t));
assert.match(miyako,/架空重賞.*GIII.*ダ1800m 右 良 4頭/);
assert.match(miyako,/1着 1 サンプル馬A（1人）　2着 2 サンプル馬B（2人）　3着 3 サンプル馬C（3人）/);
assert.match(miyako,/馬連 1,230円　馬単 2,460円/);
assert.match(miyako,/本線 見送り/);
assert.match(miyako,/MD＋エンジン 外れ/);
const k7=sums.find(t=>/試験B7R/.test(t));
assert.match(k7,/本線 的中 馬連410円・馬単820円/);
assert.match(sums.find(t=>/試験A12R/.test(t)),/MD＋エンジン 的中 馬連1,570円・馬単3,140円/);
const note=page.find(n=>n.className==='status-note');
assert.match(note.textContent,/本線：3レース中 買い2・的中1　MD＋エンジン：3レース中 買い3・的中2/);

// 3) 開いたら全着順・印・コーナー・払戻表・買い目を出す（開くまでは作らない）
const box=page.find(n=>n.tag==='details'&&/試験B11R/.test(str(n.children[0])));
assert.equal(box.children.length,1);
box.open=true; box.listeners.toggle();
const body=walk(box);
const heads=body.filter(n=>n.tag==='th').map(n=>n.textContent);
assert.deepEqual(heads.slice(0,13),['着','枠','馬番','本線','MD＋エンジン','馬名','性齢','斤量','騎手','タイム','上り','人気','単勝']);
const rows=body.filter(n=>n.tag==='tr'&&n.children.length===14&&n.children[0].tag==='td');
assert.equal(rows.length,4);
assert.deepEqual(rows[0].children.slice(0,6).map(n=>n.textContent),['1','1','1','◎','○','サンプル馬A']);
assert.equal(rows[0].className,'good');
assert(body.some(n=>/^4コーナー　/.test(n.textContent||'')));
const payRows=body.filter(n=>n.tag==='tr'&&n.children.length===4&&n.children[0].tag==='td').map(r=>r.children.map(c=>c.textContent).join('|'));
assert(payRows.includes('馬連|1-2|1,230円|5人気'));
assert(payRows.includes('馬単|1→2|2,460円|11人気'));
assert.equal(payRows.filter(t=>t.startsWith('複勝|')).length,3);
assert(body.some(n=>/^本線（架空/.test(n.textContent||'')&&/買い目なし（見送り）/.test(n.textContent)));
box.listeners.toggle();                          // 閉じて開き直しても二重に作らない
assert.equal(box.children.length,2);

// 4) 競馬場で絞る
page.find(n=>n.tag==='button'&&n.textContent==='試験B').listeners.click();
page=walk(roots.get('#main'));
assert.equal(page.filter(n=>n.className==='past-sum').length,2);
assert.match(page.find(n=>n.className==='status-note').textContent,/本線：2レース中 買い1・的中1/);
assert.doesNotMatch(walk(roots.get('#main')).map(str).join('\n'),/NaN|undefined|人気人気/);

// 5) 日を送る：前の日（古い日）へ。一番古い日では「‹」を押せない
page.find(n=>n.tag==='button'&&n.textContent==='‹').listeners.click(); await flush();
assert.equal(asked.at(-1),`/api/past-results?date=${fx.days[1].date.replace(/-/g,'')}`);
assert.equal(run('P.venue'),'');                // その日にない競馬場の絞り込みは外す

// 6) レースに戻る：過去の結果の画面を抜けて、レースのタブを出し直す
page=walk(roots.get('#main'));
page.find(n=>n.tag==='button'&&n.textContent==='レースに戻る').listeners.click(); await flush();
assert.equal(run('S.view'),'race');

console.log(JSON.stringify({status:'PASS',open_from_header:true,summary_line:true,plans:true,lazy_body:true,venue_filter:true,day_step:true,back:true}));
