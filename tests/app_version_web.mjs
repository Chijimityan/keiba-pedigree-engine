// 標準VMで、画面のコードが新しくなったら戻ってきたときに読み込み直す（2026-11-28 ユーザー「海外馬の戦績直ってない」：
// Mac で直したあと、iPhone アプリや開いたままのタブが古いコードのまま動いていた）。
// a) 開いたときの版を覚える b) 戻ってきて版が同じなら読み込み直さない c) 版が変わっていたら、今の日付・レースのURLにして読み込み直す
// d) オッズを読んでいる最中は読み込み直さない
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
let ver='100', reloaded=0, url='';
const docL={};
const roots=new Map(),store=new Map();
const ctx=vm.createContext({console, Intl, URLSearchParams,
  document:{createElement:t=>new Element(t),querySelector(s){ if(!roots.has(s)) roots.set(s,new Element()); return roots.get(s); },
    visibilityState:'visible', addEventListener:(k,fn)=>{ (docL[k]=docL[k]||[]).push(fn); }},
  location:{search:'', reload(){ reloaded++; }}, history:{replaceState(a,b,u){ url=u; }},
  localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k),get length(){return store.size;},key:i=>[...store.keys()][i]??null},
  fetch:async url_=>({ok:true,json:async()=>url_.startsWith('/api/version')?{app:ver}:({})})});
const run=code=>vm.runInContext(code,ctx);
run(readFileSync('web/public/app.js','utf8').replace(/loadRaces\(\);\s*$/,''));
const settle=()=>new Promise(r=>setTimeout(r,0));
await settle();
assert.equal(run('APP_VER'),null,'開いただけでは通信しない（版はレースの一覧と一緒に読む）');
try { await run('loadRaces()'); } catch {}
await settle(); await settle();
assert.equal(run('APP_VER'),'100','a) 最初にレースの一覧を読むときに版を覚える');
const back=async()=>{ for(const fn of docL.visibilitychange||[]) { try { fn(); } catch {} } await settle(); await settle(); await settle(); };
run('S.date="20261129"; S.cur="202605050812"');
await back();
assert.equal(reloaded,0,'b) 版が同じなら読み込み直さない');
ver='200';
run('S.form={result:{loading:true}}');
await back();
assert.equal(reloaded,0,'d) オッズを読んでいる最中は読み込み直さない');
run('S.form=null');
await back();
assert.equal(reloaded,1,'c) 版が変わっていたら読み込み直す');
assert.equal(url,'?date=20261129&race_id=202605050812','c) 今の日付・レースのまま');
console.log('app_version_web: PASS');
