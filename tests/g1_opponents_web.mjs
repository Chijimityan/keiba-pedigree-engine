import vm from "node:vm";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";

class Element {
  children = [];
  classList = {add(){}, remove(){}};
  append(...xs) { this.children.push(...xs); }
  replaceChildren(...xs) { this.children = xs; }
  setAttribute(k, v) { this[k]=v; }
  addEventListener() {}
  querySelector() { return null; }
}
const ctx=vm.createContext({console, Intl,
  localStorage:{getItem(){return null;}, setItem(){}},
  document:{createElement:()=>new Element(),querySelector:()=>new Element()}});
const run=s=>vm.runInContext(s,ctx);
run(readFileSync("web/public/app.js","utf8").replace(/loadRaces\(\);\s*$/,""));
const text=x=>x instanceof Element ? [x.textContent,...x.children.map(text)].join(" ") : x;
assert.equal(run("opponentSection({})"), null);
ctx.h={name:"プルヴィナル",opponent_meetings:[
  {date:"2026-10-24",race_name:"アルテミスS",finish:1,behind:[
    {name:"ローズサルーテ",finish:2,strength:{relative:31.2,through:"2026-12-12"}},
    {name:"シティオブドリーム",finish:3,strength:{relative:-3.9,through:"2026-12-12"}},
    {name:"タプティ",finish:5,strength:null}
  ]}
]};
const summary=text(run("opponentSection(h)"));
assert.match(summary,/今回の出走馬に先着した近走\s+1戦/);
assert.match(summary,/2026-10-24\s+アルテミスS\s+プルヴィナル 1着/);
assert.match(summary,/2着\s+ローズサルーテ\s+力 \+31.2/);
assert.match(summary,/3着\s+シティオブドリーム\s+力 -3.9/);
assert.match(summary,/5着\s+タプティ/);
assert.doesNotMatch(summary,/タプティ\s+力/);
assert.equal(summary.match(/2026-12-12/g)?.length,1);
assert.match(summary,/今回の出走馬平均との差/);
for (const r of ctx.h.opponent_meetings[0].behind) r.strength=null;
assert.doesNotMatch(text(run("opponentSection(h)")), /力|平均との差/);
console.log("GⅠの先着相手と力の点の表示 OK");
