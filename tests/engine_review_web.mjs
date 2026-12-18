// 要再検討は血統エンジンの注記。ユーザーの印や買い目の入力にしない。
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

class Element {
  constructor(tag) { this.tag = tag; this.children = []; }
  append(...xs) { this.children.push(...xs); }
  replaceChildren(...xs) { this.children = xs; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener() {}
}
const walk = x => x instanceof Element ? [x, ...x.children.flatMap(walk)] : [];
const text = x => walk(x).map(y => y.textContent || "").join(" ");
const rid = "202606050407";
const marks = JSON.stringify({h9: "◎"});
const horse = (u, name, mark) => ({horse_id: "h" + u, umaban: u, name, runner_status: "entered", form_ai: {mark}});
const h = horse("9", "デミアン", "");
const an = {race_id: rid, context: {}, horses: [horse("5", "軸", "◎"), horse("6", "相手", "○"), h]};
const ctx = vm.createContext({an, document: {createElement: t => new Element(t), querySelector: () => new Element()},
  localStorage: {getItem: k => k === "marks:" + rid ? marks : null, setItem: () => assert.fail("保存処理を呼ばない")}});
const run = code => vm.runInContext(code, ctx);
run(readFileSync("web/public/app.js", "utf8").replace(/loadRaces\(\);\s*$/, ""));
run('S.data=an; S.cur=an.race_id; S.races=[]; S.mTab="yoso"');
const panel = () => run("predictionPanel(an)");
const form = () => run('(() => { const f={type:"4",mode:"form"}; fillForm(f, an, "engine"); return JSON.stringify(f.cols) })()');
assert.doesNotMatch(text(panel()), /要再検討/);
const before = form();
h.form_ai.review = {market_rank: 3, engine_rank: 15, reasons: ["初ダート", "好走時の馬体重は1走のみ"]};
const engine = walk(panel()).find(x => x.className === "pred p-engine");
assert.match(text(engine), /要再検討.*9 デミアン.*3番人気.*15位.*初ダート.*馬体重/);
assert.equal(form(), before);
assert.equal(run("JSON.stringify(getMarks(an.race_id))"), marks);
assert.equal(h.form_ai.mark, "");
ctx.root = new Element();
run("renderMobile(an, an.context, null, {}, root)");
assert.match(text(ctx.root), /要再検討.*9 デミアン/);
h.form_ai.review.market_rank = null;
h.umaban = "";
assert.match(text(panel()), /デミアン.*人気未確定/);
assert.doesNotMatch(text(panel()), /null|undefined|NaN/);
h.runner_status = "cancelled";
assert.doesNotMatch(text(panel()), /要再検討/);
console.log("engine_review_web: PASS");
