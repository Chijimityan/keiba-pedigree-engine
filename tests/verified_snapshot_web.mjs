// 期間付きの更新表が、旧通算や表示専用の追記と区別されて表示されること。
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
class Element {
  constructor(tag='div'){this.tag=tag;this.children=[];this.classList={add(){},remove(){}};this.value='';}
  append(...xs){this.children.push(...xs);} replaceChildren(...xs){this.children=xs;}
  setAttribute(k,v){this[k]=v;} addEventListener(){} querySelector(){return null;}
}
const ctx=vm.createContext({console,document:{createElement:t=>new Element(t),querySelector:()=>new Element()},localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({json:async()=>({})})});
const run=s=>vm.runInContext(s,ctx);
run(readFileSync('web/public/app.js','utf8').replace(/loadRaces\(\);\s*$/,''));
const walk=x=>x instanceof Element?[x,...x.children.flatMap(walk)]:[];
ctx.book={name:'キセキ',source_markdown:'# 元の資料\n\nプロフィール。',addenda_markdown:'## 追記：検算済み集計\n\n| 区分 | 着度数 |\n|---|---|\n| 芝 | 6-5-5-124 |',scoring_basis:'検算済み集計（JRA平地）',scoring_basis_type:'verified_snapshot',scoring_period:{start:'2021-01-01',end:'2026-11-08',starts:246}};
ctx.book.period_note = '元の誌面に集計期間が未掲載';
ctx.book.warnings = ['ダートは全距離一括'];
ctx.book.missing = ['ダート距離別'];
ctx.book.distance = {surface:'ダート',band:'1600',n:19,top3:.25,rel_adj:1.1};
let box=run('bookSection(book,{},null)');let text=walk(box).map(n=>n.textContent||'').join('\n');
assert.match(text,/2021-01-01〜2026-11-08、JRA平地246走/);
assert.match(text,/更新集計と追記（点は検算済み集計の数値表で計算）/);
assert.doesNotMatch(text,/競馬ラボで照合|点には使わない/);
assert.match(text,/プロフィール。/);assert.match(text,/6-5-5-124/);
assert.match(text,/元資料の時点：元の誌面に集計期間が未掲載/);
assert.match(text,/ダート1600\n19走 複勝25\.0%/);
assert.match(text,/元資料の注意・未取得（2件）\n元資料の注意：ダートは全距離一括\n元資料で未取得：ダート距離別/);
delete ctx.book.scoring_basis_type;delete ctx.book.scoring_period;ctx.book.scoring_basis='追記：通算';
box=run('bookSection(book,{},null)');text=walk(box).map(n=>n.textContent||'').join('\n');
assert.match(text,/誌面に資料のあとの成績を足した通算/);
assert.match(text,/\n資料の時点：元の誌面に集計期間が未掲載/);
assert.match(text,/\n注意・未取得（2件）\nダートは全距離一括\n未取得：ダート距離別/);
console.log('verified_snapshot_web: PASS');
