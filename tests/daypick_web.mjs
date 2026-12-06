// 標準VMで、開催日を一覧から選ぶ欄（手入力しない）を確認する。2026-10-31 追加。
// 2026-11-02：並べるのは次の開催の土日だけ・過去の日は開かない・平日は次の開催日へ（ユーザー「過去のraceデータ…いらない」）。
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
const roots=new Map(),store=new Map(),requests=[],urls=[];
const saved={races:[
  {date:'20261101',race_id:'202608041111',venue:'京都',R:'11R',name:'まほろばS'},
  {date:'20261101',race_id:'202605041111',venue:'東京',R:'11R',name:'天皇賞(秋)'},
  {date:'20261031',race_id:'202608041011',venue:'京都',R:'11R',name:'ファンタジーS'},
  {date:'20261031',race_id:'202605041011',venue:'東京',R:'11R',name:'ペルセウスS'},
  {date:'20261031',race_id:'202605041001',venue:'東京',R:'1R',name:'2歳未勝利'},
  {date:'20261025',race_id:'202608040911',venue:'京都',R:'11R',name:'菊花賞'},
  {date:'20261004',race_id:'202605040211',venue:'東京',R:'11R',name:'毎日王冠'}]};
const docListeners={};
const ctx=vm.createContext({console, Intl, URLSearchParams, document:{visibilityState:'visible',addEventListener:(k,fn)=>{docListeners[k]=fn;},createElement:t=>new Element(t),querySelector(s){
  if(!roots.has(s)) roots.set(s,new Element()); return roots.get(s);
}},localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v)},
history:{replaceState:(a,b,u)=>urls.push(u)},location:{search:''},
fetch:async url=>{requests.push(url);return {json:async()=>url.startsWith('/api/saved')?saved:{date:'',races:[]}};}});
const run=code=>vm.runInContext(code,ctx);
// 今日を 2026-10-31（土）0:30 日本時間に固定する
run(`const RealDate=Date; Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-10-30T15:30:00Z']));}
  static now(){return new RealDate('2026-10-30T15:30:00Z').getTime();}}`);
run(readFileSync('web/public/app.js','utf8').replace(/loadRaces\(\);\s*$/,''));
const settle=()=>new Promise(r=>setTimeout(r,0));
const sel=roots.get('#date');
const groups=()=>sel.children.filter(n=>n.tag==='optgroup').map(g=>[g.label,g.children.map(o=>[o.value,o.textContent])]);

// 0) 手入力の欄は無い
const html=readFileSync('web/public/index.html','utf8');
assert.match(html,/<select id="date"/);
assert.doesNotMatch(html,/YYYYMMDD|inputmode="numeric"|id="load"/);
const opts=()=>sel.children.filter(n=>n.tag==='option').map(o=>[o.value,o.textContent]);
const plain=()=>opts().map(([v])=>v);

// 1) 開いた直後（通信前）：今日（土）と明日（日）だけが並び、今日が選ばれている。次の週末は並べない
assert.equal(sel.value,'20261031');
assert.deepEqual(opts(),[['20261031','10/31（土） 今日 未取得'],['20261101','11/1（日） 未取得'],['pick','カレンダーで選ぶ…']]);
assert.equal(sel.children.filter(n=>n.tag==='optgroup').length,0);
assert.equal(roots.get('#prevday').disabled,true);
assert.equal(roots.get('#nextday').disabled,false);
assert.equal(roots.get('#pickday').value,'2026-10-31');
assert.equal(roots.get('#pickday').min,'2026-10-31');   // カレンダーも今日より前は選べない
assert.equal(requests.length,0);   // 開いただけでは通信しない（レースの読み込みと一緒に取る）

// 2) レースを読み込むと取得済みの日のレース数が付く（競馬場はJRAの順）。過去の取得済みの日（10/25・10/4）は並べない
await run('loadRaces()'); await settle(); await settle();
assert(requests.includes('/api/races?date=20261031'));
assert(requests.includes('/api/saved'));
assert.deepEqual(opts(),[['20261031','10/31（土） 今日 東京・京都 3R'],['20261101','11/1（日） 東京・京都 2R'],['pick','カレンダーで選ぶ…']]);
assert.equal(sel.value,'20261031');

// 3) 一覧で選ぶとその日を読み込み、URLも替わる
requests.length=0;
sel.value='20261101'; sel.listeners.change();
await settle(); await settle();
assert(requests.includes('/api/races?date=20261101'));
assert.equal(urls.at(-1),'?date=20261101');
assert.equal(run('shownDay'),'20261101');

// 4) 前・次の開催日：一覧の並びで1日ずつ。端（今日）では前に戻れない
roots.get('#prevday').listeners.click(); await settle();
assert.equal(sel.value,'20261031');
assert.equal(roots.get('#prevday').disabled,true);
roots.get('#nextday').listeners.click(); await settle();
assert.equal(sel.value,'20261101');
assert.equal(urls.at(-1),'?date=20261101');

// 5) カレンダー：選ぶまでは今の日付のまま。過去の日を選んでも開かず今日へ、先の日（祝日の開催など）はその日だけ一覧に加える
let shown=0;
const pick=roots.get('#pickday');
pick.focus=()=>{}; pick.showPicker=()=>{shown++;};
pick.hidden=true;
sel.value='pick'; sel.listeners.change();
assert.equal(sel.value,'20261101');
assert.equal(pick.hidden,false);
assert.equal(shown,1);
requests.length=0;
pick.value='2026-09-27'; pick.listeners.change();
await settle(); await settle();
assert.equal(pick.hidden,true);
assert(!requests.some(u=>u.includes('20260927')),'過去の日は取りに行かない');
assert.equal(sel.value,'20261031');
assert.equal(urls.at(-1),'?date=20261031');
assert.deepEqual(plain(),['20261031','20261101','pick']);
pick.value='2026-11-23'; pick.listeners.change();
await settle(); await settle();
assert(requests.includes('/api/races?date=20261123'));
assert.deepEqual(plain(),['20261031','20261101','20261123','pick']);
// 先の日から前へ戻ると、その日は一覧から消える
roots.get('#prevday').listeners.click(); await settle(); await settle();
assert.equal(sel.value,'20261101');
assert.deepEqual(plain(),['20261031','20261101','pick']);

// 6) 開催のない日の「○○を開く」も同じ欄を動かす
const box=roots.get('#main');
const btn=(function find(n){ if(n instanceof Element){ if(n.tag==='button'&&/を開く$/.test(n.textContent||'')) return n; for(const c of n.children){const x=find(c); if(x) return x;} } return null; })(box);
assert(btn,'開催なしの案内に移動ボタンがある');
btn.listeners.click(); await settle();
assert.match(sel.value,/^\d{8}$/);
assert.equal(run('shownDay'),sel.value);
assert.equal(urls.at(-1),`?date=${sel.value}`);

// 7) 平日（11/2 月曜）：前に開いていた過去の日のURLは使わず、開催がなければ次の土日（11/7・11/8）を開く
run(`Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-11-02T01:00:00Z']));}
  static now(){return new RealDate('2026-11-02T01:00:00Z').getTime();}}`);
ctx.location={search:'?date=20261101&race_id=202605041111'};
assert.equal(run('initialRaceDate()'),'20261102');
ctx.location={search:'?date=20261108'};
assert.equal(run('initialRaceDate()'),'20261108');
requests.length=0;
run('openDay("20261102")'); await settle(); await settle(); await settle();
assert(requests.includes('/api/races?date=20261102'));
assert(requests.includes('/api/races?date=20261107'));
assert.equal(sel.value,'20261107');
assert.equal(urls.at(-1),'?date=20261107');
assert.deepEqual(opts(),[['20261107','11/7（土） 未取得'],['20261108','11/8（日） 未取得'],['pick','カレンダーで選ぶ…']]);
assert.equal(roots.get('#pickday').min,'2026-11-02');
// 過去の日を開こうとしても今日から（→次の開催日）
requests.length=0;
run('openDay("20261101", "202605041111")'); await settle(); await settle(); await settle();
assert(!requests.some(u=>u.includes('20261101')));
assert.equal(sel.value,'20261107');

// 8) 開いたまま日付が変わった（11/8 を見たまま11/9 月曜に戻ってきた）：過去の日を出し続けず次の開催日へ
sel.value='20261108'; sel.listeners.change(); await settle(); await settle();
assert.equal(run('shownDay'),'20261108');
run(`Date=class extends RealDate{constructor(...a){super(...(a.length?a:['2026-11-09T01:00:00Z']));}
  static now(){return new RealDate('2026-11-09T01:00:00Z').getTime();}}`);
requests.length=0;
docListeners.visibilitychange(); await settle(); await settle(); await settle();
assert(!requests.some(u=>u.includes('20261108')));
assert.equal(sel.value,'20261114');
assert.deepEqual(plain(),['20261114','20261115','pick']);

console.log(JSON.stringify({status:'PASS',no_text_input:true,coming_race_days_only:true,saved_days:true,venue_order:true,
  change_loads:true,prev_next:true,calendar_future_only:true,no_races_link:true,weekday_forward:true,past_url_ignored:true,stale_tab:true}));
