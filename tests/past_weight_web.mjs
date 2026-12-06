// 標準VMで、近走欄の馬体重の書き方を確認する。2026-11-13 追加。
// 増減の無い走（デビュー戦・転入初戦など、11/14・15の出馬表で356走）が「442()」と括弧だけ出ていた。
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
const roots=new Map();
const ctx=vm.createContext({console, Intl, document:{createElement:t=>new Element(t),querySelector(s){
  if(!roots.has(s)) roots.set(s,new Element()); return roots.get(s);
}},localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({json:async()=>({})})});
vm.runInContext(readFileSync('web/public/app.js','utf8').replace(/loadRaces\(\);\s*$/,''),ctx);
const walk=x=>x instanceof Element?[x,...x.children.flatMap(walk)]:[];
ctx.cell=p=>walk(vm.runInContext('pastCell',ctx)(p)).find(n=>n.className==='p7').textContent;
const base={date:'2026-10-18',place:'東京',race_name:'2歳新馬',surface:'芝',distance:1600,baba:'良',
  n_field:16,umaban:'3',chakujun:3,chakujun_raw:'3',ninki:2,rival:'トップレイダー',margin:1.9,weight:442};

// 1) 増減が無い（None）走は括弧を出さない
assert.equal(ctx.cell({...base,weight_diff:null}),'442 1着トップレイ +1.9');
assert.equal(ctx.cell({...base,weight_diff:undefined}),'442 1着トップレイ +1.9');
assert.doesNotMatch(ctx.cell({...base,weight_diff:''}),/\(\)/);
// 2) 増減がある走は今までどおり（0・増・減）
assert.equal(ctx.cell({...base,weight_diff:0}),'442(0) 1着トップレイ +1.9');
assert.equal(ctx.cell({...base,weight_diff:4}),'442(+4) 1着トップレイ +1.9');
assert.equal(ctx.cell({...base,weight_diff:-6}),'442(-6) 1着トップレイ +1.9');
// 3) 体重が無い走は体重の欄ごと空
assert.equal(ctx.cell({...base,weight:null,weight_diff:null}),' 1着トップレイ +1.9');
console.log('past_weight_web: OK');
