// 実際の select と loadForecasts を通す。通信・保存はVM内に閉じる。
import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import vm from "node:vm";

const race_id = "202609050611", now = Date.now();
const ticket = "馬連", through = "2025-12-21", version = "g1-spread-20261216-v1";
const options = {4:[70,70,30,30],5:[70,70,20,20,20]};
const horses = [1,2,3,4,5,6].map(n=>({key:"k"+n,horse_id:"h"+n,umaban:String(n),runner_status:"entered"}));
const entries = horses.map((h,i)=>({...h,rank:i+1,mark:"◎○▲"[i]||"",fails:[],
  partner_check:{ticket,through,rank:i+1,version:"g1-partners-20261216-v1"},
  spread_check:{ticket,version,rank:i+1,width:5,units:[0,...options[5]][i]}}));
const card = {race_id,horses,g1_budget:20000,odds_meta:{status:"middle"},
  md_forecast:{ticket,entries,course:{mode:"pooled"},common:{through},
    at:new Date(now-5000).toISOString(),valid_until:new Date(now+60000).toISOString(),
    spread:{version,budget:20000,width:5,options}}};
const saved = {race_id,axis:null,forecasts:[]};
const node = {replaceChildren(){},setAttribute(){},append(){},addEventListener(){}};
const ctx = vm.createContext({console,Intl,document:{createElement:()=>node,querySelector:()=>node}});
const run = source=>vm.runInContext(source,ctx);
run(readFileSync("web/public/app.js","utf8").replace(/loadRaces\(\);\s*$/,""));
run('renderTabs=()=>{};render=()=>{};US.on=true;US.items={};');
const state = ()=>[...run('[!!mdTrialShape(S.data),!!mdSpreadPlan(S.data,5)]')];
const blocked = [false,false], ready = [true,true];

async function start() {
  const pending = Promise.withResolvers(), started = Promise.withResolvers();
  ctx.fetch = async url=>{
    if (url.startsWith("/api/analyze?")) return {json:async()=>structuredClone(card)};
    assert.ok(url.startsWith("/api/forecasts?"));
    started.resolve();
    return {json:()=>pending.promise};
  };
  const finished = run('select("202609050611")');
  await started.promise;
  assert.deepEqual(state(),blocked);
  return {pending,finished};
}
async function load(reply) {
  const {pending,finished} = await start();
  if (reply instanceof Error) pending.reject(reply);
  else pending.resolve(reply);
  await finished;
}

await load(saved);
assert.deepEqual(state(),ready);
for (const reply of [new Error("通信失敗"),{...saved,race_id:"other"},{race_id},
  {...saved,axis:{excluded:"h2"}},{...saved,forecasts:[{marks:[{mark:"消"}]}]},
  {...saved,axis:{axis:{horse_id:"h3"}}},{...saved,axis:{excluded:[{horse_id:"h2"}]}},
  {...saved,forecasts:[{marks:[{horse_id:"h3",mark:"消"}]}]}]) {
  await load(reply);
  assert.deepEqual(state(),blocked);
}
await load({...saved,forecasts:[{marks:[{horse_id:"h6",mark:"消"}]}]});
assert.deepEqual(state(),[true,false]);
assert.ok(run("mdSpreadPlan(S.data,4)"));

// 先に始めた要求の応答が遅れても、後の読込失敗を解除しない。
const old = await start();
await load(new Error("再読込失敗"));
old.pending.resolve(saved);
await old.finished;
assert.deepEqual(state(),blocked);
await load(saved);
assert.deepEqual(state(),ready);
run('KB.race="other";KB.winError="単勝更新失敗"');
assert.deepEqual(state(),ready);
run("KB.race=S.data.race_id");
assert.deepEqual(state(),blocked);
run('KB.winError=null;KB.win={status:"result"}');
assert.deepEqual(state(),blocked);
run('KB.win={status:"middle"}');
assert.deepEqual(state(),ready);
run('S.data.card_update={status:"mismatch"}');
assert.deepEqual(state(),blocked);
console.log("GⅠの転記前に指定軸・保存予想・単勝の更新状態を照合 PASS");
