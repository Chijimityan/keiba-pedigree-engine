// 合成オッズ（2026-11-28 ユーザー「合成オッズの計算間違えてる 1R東京12-10とか見て貰えばわかる」）。
// 1組しか当たらない式別は 1÷Σ(1/オッズ)。ワイド・複勝は同時に当たる組があるので「1組だけ当たったとき〜同時に当たる組が全部当たったとき」の幅。
// 数字は 11/28 東京1R の発売中のオッズ（09:36）。直す前の app.js ではワイドが「合成オッズ 0.7倍」の1つの数字だった。
import vm from 'node:vm';
import {readFileSync} from 'node:fs';
import assert from 'node:assert/strict';
class Element { constructor(t='div'){this.tag=t;this.children=[];this.classList={add(){},remove(){}};} append(...x){this.children.push(...x);} replaceChildren(...x){this.children=x;} setAttribute(k,v){this[k]=v;} addEventListener(){} querySelector(){return null;} remove(){} }
const roots=new Map();
const ctx=vm.createContext({console,Intl,document:{createElement:t=>new Element(t),querySelector(s){if(!roots.has(s))roots.set(s,new Element());return roots.get(s);}},
  localStorage:{getItem:()=>null,setItem(){}},fetch:async()=>({json:async()=>({})})});
vm.runInContext(readFileSync('web/public/app.js','utf8').replace(/loadRaces\(\);\s*$/,''),ctx);
const run=(code)=>vm.runInContext(code,ctx);
const near=(a,b,msg)=>assert(Math.abs(a-b)<0.005,`${msg}: ${a} vs ${b}`);
ctx.R=(type,combos)=>({type,combos:combos.map(([h,o,hi])=>({horses:h,odds:o,odds_high:hi??null}))});
// 馬単 12→3・6・7・10：1組しか当たらない
{ const x=run('kbSynth(R("6",[[["12","3"],12.6],[["12","6"],13.5],[["12","7"],37.9],[["12","10"],6.4]]),3)');
  near(x.one,1/(1/12.6+1/13.5+1/37.9+1/6.4),'馬単'); near(x.max,x.one,'馬単の上限＝下限');
  assert.equal(run('synthText(kbSynth(R("6",[[["12","3"],12.6],[["12","6"],13.5],[["12","7"],37.9],[["12","10"],6.4]]),3))'),'合成オッズ 3.0倍'); }
// 馬連 10-12 と 3-12 など
{ const x=run('kbSynth(R("4",[[["3","12"],7.3],[["6","12"],7.7],[["7","12"],25],[["10","12"],3.6]]),3)'); near(x.one,1/(1/7.3+1/7.7+1/25+1/3.6),'馬連'); }
// ワイド 12-3・6・7・10：1組だけなら0.68倍、12・3・6 が3着内なら2組当たって1.75倍
{ const c='R("5",[[["3","12"],2.8,3.6],[["6","12"],2.8,3.6],[["7","12"],6.1,7.8],[["10","12"],1.7,1.9]])';
  const x=run(`kbSynth(${c},3)`); const inv=1/2.8+1/2.8+1/6.1+1/1.7;
  near(x.one,1/inv,'ワイドの1組'); near(x.max,2*(1/2.8)/inv*3.6,'ワイドの同時（12-3と12-6）');
  assert.equal(run(`synthText(kbSynth(${c},3))`),'合成オッズ 0.7〜1.8倍'); }
// ワイド 1組（12-10）：オッズの幅そのまま
assert.equal(run('synthText(kbSynth(R("5",[[["10","12"],1.7,1.9]]),3))'),'合成オッズ 1.7〜1.9倍');
// 複勝 3頭：8頭以上は3頭とも、7頭以下は2頭まで同時に当たる
{ const c='R("2",[[["1"],1.2,1.4],[["2"],2.0,2.6],[["3"],3.0,4.0]])'; const inv=1/1.2+1/2+1/3;
  near(run(`kbSynth(${c},3)`).max,(1/1.2*1.4+1/2*2.6+1/3*4.0)/inv,'複勝3着まで');
  near(run(`kbSynth(${c},2)`).max,(1/2*2.6+1/3*4.0)/inv,'複勝2着まで'); }
// オッズのない組がある・組がないときは出さない
assert.equal(run('kbSynth(R("6",[[["1","2"],5.0],[["2","1"],null]]),3)'),null);
assert.equal(run('synthText(null)'),null);
console.log('synth_odds_web: PASS');
