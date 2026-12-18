// Nodeの標準VM。投票や本番の保存をせず、表示、シート、記録との照合を確かめる。
import vm from "node:vm";
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.listeners={}; this.classList={add(){},remove(){}}; }
  append(...xs){this.children.push(...xs);}
  replaceChildren(...xs){this.children=xs;}
  addEventListener(k,f){this.listeners[k]=f;}
  setAttribute(k,v){this[k]=v;}
  querySelector(){return null;}
  remove(){}
}
const walk=x=>x instanceof Element?[x,...x.children.flatMap(walk)]:[];
const text=x=>walk(x).map(n=>n.textContent||"").join(" ");
const roots=new Map(),store=new Map();
const ctx=vm.createContext({console,Intl,document:{createElement:t=>new Element(t),querySelector(s){
  if(!roots.has(s)) roots.set(s,new Element());return roots.get(s);
}},localStorage:{getItem:k=>store.get(k)??null,setItem:(k,v)=>store.set(k,v)},
fetch:async()=>({json:async()=>({races:[],bankroll:{mode:"g1_per_race",per_race:20000,unverified:0}})})});
const run=code=>vm.runInContext(code,ctx);
run(readFileSync("web/public/app.js","utf8").replace(/loadRaces\(\);\s*$/,""));
const entries=[3,1,5,2,4].map((u,i)=>({key:"k"+u,umaban:String(u),horse_id:"h"+u,
  mark:"◎○▲"[i]||"",base:.6,top3:.6,n:i?31:null,rank:i+1,fails:i?["前走1着"]:[]}));
const horses=entries.map(e=>({...e,name:"テスト"+e.umaban,sire:"シスキン",runner_status:"entered"}));
const now=Date.now();
ctx.d={g1_budget:20000,race_id:"202609050611",horses,odds_meta:{status:"middle"},
  md_forecast:{ticket:"馬単",common:{name:"朝日杯FS",years:[2025],used:{"前走1着":[1,1]},omitted:["体重"]},
  at:new Date(now-1000).toISOString(),valid_until:new Date(now+60000).toISOString(),entries}};
run('S.data=d; S.cur=d.race_id; S.forecasts=null; S.races=[]; S.date="20261220"; render=()=>{}; kbShowBuilder=()=>{}');
const noRules = run('mdPreview({md_waiting:{name:"紫苑S",years:[2025],rules:{}}})');
assert.match(text(noRules),/共通点がないため/);
assert.doesNotMatch(text(noRules),/更新してください/);
assert.doesNotMatch(text(run("mdPreview({...d,g1_budget:null})")),/比較用の2点を開く/);
assert.equal(run("mdTrialShape({...d,g1_budget:null})"),null);
const panel=run("predictionPanel(d)");
assert.match(text(panel),/血統＋市場＋重賞の共通点/);
assert.match(text(panel),/前走1着 1\/1/);
assert.match(text(panel),/未収録/);
assert.doesNotMatch(text(panel),/NaN|undefined/);
for(const kind of ["馬単","馬連","ワイド"]){
  ctx.d.md_forecast.ticket=kind;
  const shape=run("mdTrialShape(d)");
  assert.equal(shape.type,{"馬単":"6","馬連":"4","ワイド":"5"}[kind]);
  const pairs=run('kbExpand(mdTrialShape(d)).map(pair=>pair.join("-"))');
  assert.deepEqual([...pairs],kind==="馬単"?["3-1","3-5"]:["1-3","3-5"]);
}
ctx.d.md_forecast.ticket="馬単";
run('isNarrow=()=>true');
walk(panel).find(n=>n.textContent==="比較用の2点を開く").listeners.click();
assert.equal(run("S.mTab"),"buy");
assert.equal(run("S.form.type"),"6");
assert.equal(run("S.form.multi"),false);
assert.equal(store.size,0);
assert.equal(run("mdTrialShape(d,Date.now()+300000)"),null);
run('US.on=true; US.items[mkKey(d.race_id)]={h1:"消"}');
assert.equal(run("mdTrialShape(d)"),null);
run('US.items={}; S.forecasts={race_id:d.race_id,axis:{axis:{horse_id:"h2"}}}');
assert.equal(run("mdTrialShape(d)"),null);
run('S.forecasts=null; d.horses[0].runner_status="cancelled"');
assert.equal(run("mdTrialShape(d)"),null);
run('d.horses[0].runner_status="entered";d.md_forecast.ticket=null;d.md_forecast.common=null;d.md_forecast.entries.forEach(e=>delete e.mark)');
assert.doesNotMatch(text(run("mdPreview(d)")),/比較用の2点/);
assert.equal(run("budgetCheck({...d,g1_budget:null},{})"),null);
for(const [units,want] of [[8,"19,200円"],[200,"予算と同額"],[202,"200円超過"]]){
  const check=run('budgetCheck(d,{"馬単:3-1":'+units+'})');
  assert(text(check).includes(want),text(check));
}
const v=run("mdForwardPanel({g1_fixed:{n_races:1,hit_races:1,per_race:20000,net:39000,return_rate:2.95},n_races:1,n_horses:5,top3_brier:.12,base_brier:.13,paired_top_pick:{n_races:1,main:{wins:0,top3:1},reference:{wins:1,top3:1}},tickets:{n_races:1,hit_races:1,net:390,return_rate:2.95}})");
assert.match(text(v),/0.120000/);
assert.match(text(v),/390円/);
assert.match(text(v),/GⅠのみ・1レース20,000円.*39,000円/);
console.log("md_forecast_web PASS");
// 同一の前走着順を数えた明細と、脚質を足した試算は分けて示す。
const note=run('mergedRuleNote({"前走1着":{"前走3着以内":[10,10],"前走5着以内":[10,10]}})');
assert.match(text(note),/1回だけ.*前走1着に前走3着以内 10\/10・前走5着以内 10\/10/);
const trialEntries=ctx.d.horses.map((h,i)=>({key:h.key,horse_id:h.horse_id,
  style:["逃げ候補","先行","中団","後方","不明"][i],held:i===1?2:0,gain:i===3?2:0,nearby:1,
  runs:i===4?[]:Array.from({length:i===0?1:2},()=>({place:"阪神",distance:1600,first:i+1,last:i+2,finish:1,size:9}))}));
ctx.d.race_flow={total:5,known:4,one_run:1,lead_count:1,front_count:2,entries:trialEntries,
  base:{S:.334,M:.333,H:.333},pace:{S:.2,M:.5,H:.3}};
const summary=text(run("predictionPanel(d)"));
assert.match(summary,/通過順あり 4\/5頭/);
assert.match(summary,/コース・頭数 34% 33% 33%/);
assert.match(summary,/脚質込みの試算 20% 50% 30%/);
assert.match(summary,/前が残る場合 1 テスト1/);
assert.match(summary,/前が競る場合 2 テスト2/);
assert.match(summary,/1走のみ/);
assert.match(summary,/1→2→1着/);
assert.doesNotMatch(summary,/undefined|NaN/);
assert.equal(run('flowPreview({...d,result:{}})'),null);
assert.equal(run('flowPreview({...d,horses:d.horses.slice(1)})'),null);
assert.equal(run('flowPreview({...d,horses:d.horses.map(h=>({...h,horse_id:"changed"}))})'),null);
const low=text(run('flowPreview({...d,race_flow:{...d.race_flow,pace:null,reason:"通過順のある馬が7割未満"}})'));
assert.match(low,/7割未満/);
assert.doesNotMatch(low,/脚質込みの試算/);
console.log("脚質・展開の表示、保留、重複の説明 PASS");

// 馬番順とAPIの並びが違っても、key・馬IDがそろった行にだけ産駒成績を出す。
const zero={n:0,wins:0,top3_n:0};
const course={venue:"阪神",surface:"芝",distance:1600,official:"良",assumed:"稍重",through:"2026-12-13",
  entries:entries.map((e,i)=>({
    key:e.key,horse_id:e.horse_id,group:"2〜4番人気",sire:"父"+e.umaban,through:i===1?null:"2026-11-23",
    all:i===0?{n:20,wins:2,top3_n:5,matched:17,hits:4,expected:3.85}:zero,
    by_going:{良:i===0?{n:10,wins:1,top3_n:3}:zero,稍重:i===0?{n:4,wins:1,top3_n:2}:zero,
      重:i===0?{n:6,wins:0,top3_n:0}:zero,不良:zero}
  }))};
ctx.card={...ctx.d,context:{venue:"阪神",surface:"芝",distance:1600,grade:"GI"},
  md_forecast:{...ctx.d.md_forecast,course}};
const courseBox=run("coursePreview(card)");
const selectState=state=>walk(courseBox).find(x=>x.tag==="button" && x.textContent===state).listeners.click();
assert.match(text(run("predictionPanel(card)")),/産駒のコース別成績　阪神 芝1600m/);
assert.match(text(courseBox),/発表馬場は良。想定の稍重は表示のみ/);
assert.match(text(courseBox),/3 テスト3.*父 父3.*2〜4番人気.*10走未満.*25.0%.*1\/4.*50.0%.*2\/4/);
assert.match(text(courseBox),/父未収録/);
assert.match(text(courseBox),/該当0走/);
selectState("良");
assert.match(text(courseBox),/良　10走以上の実績があるのは1\/5頭/);
assert.match(text(courseBox),/30.0%.*3\/10/);
assert.doesNotMatch(text(courseBox),/10走未満/);
selectState("重");
assert.match(text(courseBox),/0.0%.*0\/6/);
selectState("不良");
assert.doesNotMatch(text(courseBox),/%|NaN|undefined|0\/0/);
selectState("馬場不問");
assert.match(text(courseBox),/25.0%.*5\/20/);
assert.match(text(courseBox),/比較可能な17走で3着内4回。ほかのコースなら3.9回/);
course.assumed=null;
assert.match(text(run("coursePreview(card)")),/30.0%.*3\/10/);
course.official=null;
assert.match(text(run("coursePreview(card)")),/発表馬場は未確認.*25.0%.*5\/20/);
for(const patch of ['result:{}','odds_meta:{status:"result"}','context:{...card.context,grade:"GII"}',
    'context:{...card.context,distance:1800}','horses:card.horses.slice(1)',
    'horses:card.horses.map(h=>({...h,horse_id:"changed"}))','horses:card.horses.map(h=>({...h,key:"changed"}))']){
  assert.equal(run('coursePreview({...card,'+patch+'})'),null);
}
console.log("GⅠの産駒成績・馬場の切替・少数走・0走と未収録の区別 PASS");
const paired=run('mdForwardPanel({course:{official:{n_races:1,n_horses:15,eligible:5,base:.1234,trial:.1111,net_change:0}},paired_top_pick:{n_races:0},tickets:{n_races:0}})');
assert.match(text(paired),/発表馬場.*5\/15頭.*0.123400.*0.111100/);

// GⅠの同一コースを予想に反映。変更履歴とシートを開く2点は混同しない。
const liveForecast=structuredClone(ctx.card.md_forecast);
liveForecast.ticket="馬単";
Object.assign(liveForecast.course,{mode:"pooled",applied:1,official:"良",assumed:"重"});
liveForecast.entries.forEach((e,i)=>Object.assign(e,{mark:"◎○▲"[i]||"",course_factor:i===0?1.03:null,
  course_baseline:{rank:[2,1,4,3,5][i],ticket:"馬連",top3:.6,matched:i===0?17:0}}));
ctx.live={...ctx.card,md_forecast:liveForecast};
const g1=text(run('mdPreview(live)'));
assert.match(g1,/コース補正（馬場不問）.*1\/5頭に適用/);
assert.match(g1,/◎ 1番 → 3番.*相手 3・2番 → 1・5番.*馬連 → 馬単/);
assert.match(g1,/馬単　3 → 1・5/);
assert.match(g1,/比較できる産駒実績が10走以上.*距離と競馬場の個別補正/);
assert.match(g1,/合計300%に再配分/);
assert.doesNotMatch(g1,/undefined|NaN/);
const eligible=run('coursePreview(live)');
assert.match(text(eligible),/馬場不問.*25.0%.*5\/20/);
assert.match(text(eligible),/馬場を切り替えても印・買い目・投票シートは変わりません/);
assert.doesNotMatch(text(eligible),/印や買い目には反映しません/);
const open=JSON.stringify(run('mdTrialShape(live)'));
assert.deepEqual(JSON.parse(open).cols,[["3"],["1","5"],[]]);
walk(eligible).find(x=>x.tag==="button"&&x.textContent==="重").listeners.click();
assert.match(text(eligible),/0.0%.*0\/6/);
assert.equal(JSON.stringify(run('mdTrialShape(live)')),open);
assert.equal(text(run('mdPreview(live)')),g1);
liveForecast.entries.forEach((e,i)=>Object.assign(e.course_baseline,{rank:[1,3,2,4,5][i],ticket:"馬単"}));
assert.match(text(run('mdPreview(live)')),/軸と2点は従来と同じ/);
liveForecast.course.applied=0;
liveForecast.entries[0].course_factor=null;
assert.match(text(run('mdPreview(live)')),/0\/5頭に適用.*従来方式で評価/);

const active=ctx.live;
for(const field of ["key","umaban","horse_id"]) {
  // カードと予想の両方で同じ重複があっても、上位3頭以外の不備も含めて保留。
  for(const val of [active.horses[0][field],""]) {
    const odd=ctx.odd=structuredClone(active);
    odd.horses[4][field]=val;
    odd.md_forecast.entries[4][field]=val;
    assert.equal(run('mdTrialShape(odd)'),null);
  }
}
for(const change of [
  (h,e)=>e[4].rank=4,
  (h,e)=>e[4]={...e[3],rank:5},
  (h,e)=>e[3].horse_id="different",
  (h,e)=>e[4].umaban=h[4].umaban="04",
  (h,e)=>e.pop(),
  (h,e)=>{e.pop(); h[4].runner_status="unknown";},
  (h,e)=>{delete h[4].runner_status;},
  (h,e)=>h[4].runner_status="excluded",
  (h,e)=>h.push({...h[3],runner_status:"cancelled"})
]) {
  const odd=ctx.odd=structuredClone(active);
  change(odd.horses,odd.md_forecast.entries);
  assert.equal(run('mdTrialShape(odd)'),null);
}
ctx.odd=structuredClone(active);
ctx.odd.horses[4].runner_status="cancelled";
ctx.odd.md_forecast.entries.pop();
assert.equal(JSON.stringify(run('mdTrialShape(odd)')),open);

const scores=text(run('mdForwardPanel({course_effect:{n_races:3,n_horses:50,eligible:17,changed:2,base:.141,trial:.14,before_net:3000,after_net:4000},course:{official:{n_races:2,n_horses:36,eligible:8,base:.123,trial:.124,net_change:0}},paired_top_pick:{n_races:0},tickets:{n_races:0}})'));
assert.match(scores,/17\/50頭に適用.*全3戦のうち2戦.*従来 0.141000.*補正後 0.140000.*3,000円.*4,000円/);
assert.match(scores,/馬場不問 0.123000.*発表馬場のみ 0.124000/);
assert.doesNotMatch(scores,/undefined|NaN/);
console.log("GⅠの補正・馬場別検証・選択した2点の照合 PASS");
liveForecast.course.entries[0].verified=false;
assert.match(text(run("coursePreview(live)")),/補正を適用したのは0\/5頭.*資料の照合待ち/);
liveForecast.course.entries[0].verified=true;
liveForecast.course.entries[0].all.matched=9;
assert.match(text(run("coursePreview(live)")),/比較できるのは9走/);

// GⅠの相手比較。選択した2点だけを転記し、元の軸・○・印と仮想記録を保つ。
const altCard=ctx.altCard=structuredClone(active);
const altPlan=altCard.md_forecast;
altPlan.common={name:"朝日杯FS",years:[2025],through:"2025-12-21",used:{"前走から中6週以上":[1,1]},omitted:[]};
altPlan.entries[2].fails=[];
altPlan.entries[3].fails=["前走から中6週以上"];
altPlan.entries.forEach((x,i)=>x.partner_check={version:"g1-partners-20261216-v1",
  ticket:altPlan.ticket,through:altPlan.common.through,rank:[1,2,4,3,5][i],previous_g1_top3:i===3});
run('S.data=altCard; S.view="race"; S.forecasts=null;US.items={};');
const initial=JSON.stringify(altPlan);
const show=run('mdPreview(altCard)');
assert.match(text(show),/相手2頭目を替える.*前走から中6週以上/);
const toggle=walk(show).find(x=>x.tag==="input"&&x.type==="checkbox");
toggle.checked=true; toggle.listeners.change();
assert.match(text(show),/馬単　3 → 1・2/);
walk(show).find(x=>x.textContent==="比較用の2点を開く").listeners.click();
assert.deepEqual([...run('kbExpand(S.form).map(x=>x.join("-"))')],["3-1","3-2"]);
assert.equal(JSON.stringify(altPlan),initial);
assert.equal(JSON.stringify(run('mdTrialShape(altCard)')),open);
assert.equal(run("mdTrialShape(altCard,Date.now()+300000,true)"),null);
for(const flag of [
  'S.forecasts={race_id:altCard.race_id,axis:{axis:{horse_id:"h1"}}}',
  'S.forecasts={race_id:altCard.race_id,axis:{excluded:[{horse_id:"h2"}]}}',
  'S.forecasts=null; US.on=true; US.items[mkKey(altCard.race_id)]={h2:"消"}'
]){
  run(flag);
  assert.equal(run('mdTrialShape(altCard,Date.now(),true)'),null);
  assert.doesNotMatch(text(run("mdPreview(altCard)")),/相手2頭目を替える/);
}
run('S.forecasts=null;US.items={};');
for (const mutate of [
  d=>d.md_forecast.entries[2].partner_check.rank=1,
  d=>d.md_forecast.entries[3].partner_check.previous_g1_top3=false,
  d=>d.md_forecast.entries[3].partner_check.version="old",
  d=>d.md_forecast.entries[3].partner_check.ticket="馬連",
  d=>d.md_forecast.entries[3].partner_check.through="2025-11-22",
  d=>d.md_forecast.entries[3].fails.push("前走5着以内"),
  d=>d.md_forecast.entries[2].fails=["1〜3番人気"],
  d=>delete d.md_forecast.entries[4].partner_check,
  d=>d.horses.find(x=>x.horse_id==="h2").runner_status="excluded"
]){
  ctx.odd=structuredClone(altCard);
  mutate(ctx.odd);
  assert.equal(run('mdTrialShape(odd,Date.now(),true)'),null);
}
const pr=text(run('mdForwardPanel({n_races:1,base_brier:.12,top3_brier:.1,partner_effect:{n_races:2,changed:1,before_hits:0,after_hits:1,gained:1,lost:0,before_net:-40000,after_net:22000},paired_top_pick:{n_races:0},tickets:{n_races:0}})'));
assert.match(pr,/相手比較.*2戦中1戦.*0戦 → 1戦.*22,000円/);
console.log("GⅠの相手変更・転記・保存比較 PASS");

// 開いたあとにもオッズの期限、同じ出馬表、指定軸、消しを確認する。
run('S.data=altCard;S.forecasts=null;US.on=true;US.items={};kbAddLine=(d,l)=>{S.caught=l};');
const addButton=()=>walk(run("kbSheetView(altCard,S.form)")).find(x=>x.textContent==="投票内容に追加");
const beforeKeshi=addButton();
run('US.items[mkKey(altCard.race_id)]={h2:"消"}');
beforeKeshi.listeners.click();
assert.equal(run("S.caught"),undefined);
assert.ok(run('kbTrialIssue(altCard,S.form)'));
assert.equal(addButton().disabled,"");
run('US.items={};');
assert.equal(run('kbTrialIssue(altCard,S.form)'),"");
const beforeLate=addButton();
const expiry=altPlan.valid_until;
altPlan.valid_until=new Date(now-50).toISOString();
beforeLate.listeners.click();
assert.equal(run("S.caught"),undefined);
altPlan.valid_until=expiry;
assert.equal(run('kbTrialIssue(altCard,S.form)'),"");
run('S.form.unit=5;saveForm(S.form);S.form=newForm(altCard)');
assert.equal(run('kbTrialIssue(altCard,S.form)'),"");
assert.equal(run('S.form.unit'),5);
run('S.forecasts={race_id:altCard.race_id,axis:{axis:{horse_id:"h5"}}}');
assert.ok(run('kbTrialIssue(altCard,S.form)'));
run('S.forecasts=null');
addButton().listeners.click();
assert.ok(run('S.caught'));
run('formChanged(S.form)');
assert.equal(run('S.form.trial'),undefined);
console.log("GⅠの2点を投票内容に追加する直前の照合 PASS");

// 相手を広げる場合も全行が揃った時だけ空シートへ。VM内の保存先だけを使う。
const spreadCard=ctx.spreadCard=structuredClone(altCard);
const wide=spreadCard.md_forecast;
for (const x of [6,7]) {
  const extra={key:"k"+x,umaban:String(x),horse_id:"h"+x,rank:x};
  spreadCard.horses.push({...spreadCard.horses[4],...extra,name:"テスト"+x});
  wide.entries.push({...wide.entries[4],...extra,partner_check:{...wide.entries[4].partner_check,rank:x}});
}
wide.spread={version:"g1-spread-20261216-v1",width:5,budget:20000,
  options:{4:[70,70,30,30],5:[70,70,20,20,20],6:[70,70,15,15,15,15]}};
for (const e of wide.entries) {
  const rank=e.partner_check.rank;
  e.spread_check={version:wide.spread.version,rank,ticket:wide.ticket,width:5,units:[0,70,70,20,20,20,0][rank-1]};
}
const resetSpread=()=>run('S.data=spreadCard;S.forecasts=null;S.view="race";US.on=true;US.items={};US.pending={};S.form=null; mdSpreadWidths.delete(spreadCard)');
const spreadBox=()=>run('mdPreview(spreadCard)');
const control=(box,label="空の投票シートに入れる")=>walk(box).find(x=>x.tag==="button"&&x.textContent===label);
const readSheet=()=>JSON.parse(JSON.stringify(run('getSheet(spreadCard.race_id)')));
resetSpread();
const spreadView=spreadBox();
assert.match(text(spreadView),/計20,000円.*馬単 5点.*3 テスト3.*2 テスト2.*7,000円.*2.9倍.*押さえ.*2,000円.*10.0倍/);
assert.doesNotMatch(text(spreadView),/undefined|NaN/);
for (const w of [4,6,5]) {
  control(spreadView,w+"頭").listeners.click();
  const btn=control(spreadView,w+"頭");
  assert.equal(btn["aria-pressed"],"true");
  assert.equal(control(spreadBox(),w+"頭")["aria-pressed"],"true");
  assert.ok(text(spreadView).includes({4:"6.7倍",5:"10.0倍",6:"13.4倍"}[w]));
  assert.deepEqual(readSheet(),{});
}
const expected={"馬単:3-1":70,"馬単:3-2":70,"馬単:3-5":20,"馬単:3-4":20,"馬単:3-6":20};
const put=control(spreadView);
assert.equal(put.disabled,false);
put.listeners.click();
assert.deepEqual(readSheet(),expected);
assert.equal(run('kbState(spreadCard).rebuilt'),false);
assert.equal(run('getBought(spreadCard.race_id)'),null);
put.listeners.click();
assert.deepEqual(readSheet(),expected);
assert.ok(control(spreadBox()).disabled);
for (const t of ["馬単","馬連","ワイド"]) {
  resetSpread();
  const card=ctx.tmpCard=structuredClone(spreadCard);
  card.md_forecast.ticket=t;
  for(const e of card.md_forecast.entries) e.partner_check.ticket=e.spread_check.ticket=t;
  for(const w of [4,5,6]) {
    ctx.w=w;
    const sheet=run('mdSpreadPlan(tmpCard,w).sheet');
    assert.equal(Object.keys(sheet).length,w);
    assert.equal(sheet[t+(t==="馬単"?":3-1":":1-3")],70);
    assert.equal(Object.values(sheet).reduce((s,n)=>s+n),200);
  }
  // 入替のない場合は印どおり
  card.md_forecast.entries.forEach((e,i)=> {
    e.spread_check.rank=e.partner_check.rank=i+1;
    e.spread_check.units=[0,70,70,20,20,20,0][i];
  });
  assert.equal(run("mdSpreadPlan(tmpCard,5).rows[1].umaban"),"5");
}
for(const mutate of [
  d=>d.g1_budget=30000,
  d=>d.md_forecast.entries[5].spread_check.units=30,
  d=>d.md_forecast.entries[4].spread_check.version="other",
  d=>d.md_forecast.entries[4].partner_check.rank=2,
  d=>d.md_forecast.entries[5].spread_check.rank=5,
  d=>d.md_forecast.entries[4].partner_check.through="2026-12-16",
  d=>d.md_forecast.spread.options[5]=[70,70,25,20,15],
  d=>d.horses[5].runner_status="cancelled",
  d=>d.md_forecast.entries[5].key="k7",
  d=>d.odds_meta.status="result",
  d=>d.md_forecast.valid_until=new Date(0).toISOString(),
  d=>delete d.md_forecast.entries[6].spread_check
]){
  ctx.odd=structuredClone(spreadCard);
  mutate(ctx.odd);
  assert.equal(run('mdSpreadPlan(odd,5)'),null);
}
for(const flag of [
  'US.items[mkKey(spreadCard.race_id)]={h6:"消"}',
  'S.forecasts={race_id:spreadCard.race_id,axis:{excluded:[{horse_id:"h5"}]}}',
  'S.forecasts={race_id:spreadCard.race_id,axis:{axis:{horse_id:"h2"}}}',
  'US.items[boughtKey(spreadCard.race_id)]={bets:{"単勝:3":1}}',
  'US.items[linesKey(spreadCard.race_id)]={lines:[{t:"1",m:"pick",k:[["1"]],u:1}]}',
  'US.items[sheetKey(spreadCard.race_id)]={"馬連:1-3":1}',
  'US.on=false',
  'S.view="score"',
  'S.data=altCard'
]) {
  resetSpread();
  const openPlan=control(spreadBox());
  run(flag);
  const untouched=JSON.stringify(run("US.items"));
  openPlan.listeners.click();
  assert.equal(JSON.stringify(run("US.items")),untouched);
}
resetSpread();
const expired=control(spreadBox()), until=wide.valid_until;
wide.valid_until=new Date(0).toISOString();
expired.listeners.click();
assert.deepEqual(readSheet(),{});
wide.valid_until=until;
run('US.items[mkKey(spreadCard.race_id)]={h6:"消"}');
const narrower=spreadBox();
assert.match(text(narrower),/この頭数では保留/);
control(narrower,"4頭").listeners.click();
control(narrower).listeners.click();
assert.deepEqual(readSheet(),{"馬単:3-1":70,"馬単:3-2":70,"馬単:3-5":30,"馬単:3-4":30});
const profit=text(run('mdForwardPanel({spread_effect:{n_races:3,before_hits:1,after_hits:3,before_plus:1,after_plus:2,before_small:0,after_small:1,before_net:-5000,after_net:18000,before_draw:20000,after_draw:4200},paired_top_pick:{n_races:0},tickets:{n_races:0}})'));
assert.match(profit,/的中 1 → 3戦.*黒字 1 → 2戦.*的中して赤字 0 → 1戦.*18,000円.*20,000円 → 4,200円/);
console.log("GⅠの相手4〜6頭・予算・投票シート転記・消し・二重押し・仮想収支 PASS");

// 組別オッズは同じ出走馬・有効な発売中のものに限定。残高・買った記録は変えない。
resetSpread();
const jpTime=ms=>new Date(ms+9*3600000).toISOString().slice(0,19).replace("T"," ");
const quotes=ctx.quotes={race_id:spreadCard.race_id,type:"6",single_odds_status:"middle",odds_status:"middle",
  official_datetime:jpTime(Date.now()-10000),runner_map:Object.fromEntries(spreadCard.horses.map(h=>[h.umaban,h.horse_id])),
  combos:[1,2,5,4,6,7].map((u,i)=>({horses:["3",String(u)],odds:[2.5,3.3,9,11,10,30][i]})).reverse()};
run('kbApi=async url=>{S.lastQuery=url; return quotes}');
const pricing=spreadBox();
await control(pricing,"オッズで収支を確認").listeners.click();
assert.match(decodeURIComponent(run("S.lastQuery")),/type=6&mode=form&cols=3\|1,2,5,4,6,7&fresh=1/);
assert.match(text(pricing),/2.5倍.*単独的中 −2,500円.*9.0倍.*単独的中 −2,000円.*単独的中 ±0円/);
control(pricing,"4頭").listeners.click();
assert.match(text(pricing),/9.0倍.*単独的中 \+7,000円/);
control(pricing,"6頭").listeners.click();
assert.match(text(pricing),/9.0倍.*単独的中 −6,500円.*30.0倍.*単独的中 \+25,000円/);
assert.deepEqual(readSheet(),{});
for (const change of [
  r=>r.official_datetime=jpTime(Date.now()-400000),
  r=>r.race_id="other",r=>r.type="4",r=>r.odds_status="result",
  r=>r.single_odds_status="yoso", r=>r.runner_map["4"]="wrong",
  r=>r.combos.pop(),r=>r.combos[0]=r.combos[1],
  r=>r.combos[0].odds=null,r=>r.combos[0].odds_high=2
]) {
  ctx.quotes=structuredClone(quotes);
  change(ctx.quotes);
  await control(pricing,control(pricing,"オッズを読み直す") ? "オッズを読み直す" : "オッズで収支を確認").listeners.click();
  assert.match(text(pricing),/組別オッズを確認できません/);
  assert.doesNotMatch(text(pricing),/単独的中/);
  assert.ok(control(pricing).disabled);
}
ctx.quotes=quotes;
await control(pricing,"オッズで収支を確認").listeners.click();
assert.ok(!control(pricing).disabled);
assert.deepEqual(readSheet(),{});
control(pricing).listeners.click();
assert.equal(Object.values(readSheet()).reduce((a,b)=>a+b),200);
assert.equal(readSheet()["馬単:3-7"],15);
resetSpread();
run('S.forecasts={race_id:spreadCard.race_id,forecasts:[{marks:[{horse_id:"h6",mark:"消"}]}]}');
assert.equal(run("mdSpreadPlan(spreadCard,5)"),null);
assert.ok(run("mdSpreadPlan(spreadCard,4)"));
console.log("GⅠの組別オッズ照合・点数ごとの全額差し引き・未取得と期限切れ PASS");

resetSpread();
const wideCard=ctx.wideCard=structuredClone(spreadCard);
wideCard.md_forecast.ticket="ワイド";
for (const e of wideCard.md_forecast.entries) e.partner_check.ticket=e.spread_check.ticket="ワイド";
run('S.data=wideCard; S.forecasts=null');
ctx.quotes=structuredClone(quotes);
ctx.quotes.type="5";
ctx.quotes.combos.forEach(c=>{ c.horses.sort((x,y)=>x-y);c.odds_high=c.odds+1; });
const ranges=run("mdPreview(wideCard)");
await control(ranges,"オッズで収支を確認").listeners.click();
assert.match(text(ranges),/2.5〜3.5倍.*単独的中 −2,500円〜\+4,500円/);
assert.deepEqual(readSheet(),{});
control(ranges).listeners.click();
assert.equal(readSheet()["ワイド:1-3"],70);
assert.equal(readSheet()["ワイド:3-1"],undefined);
console.log("ワイドは単独的中の損益の上下限と馬番順を確認 PASS");

// 軸をどう選んだかを出走馬のkeyで表示。相手同士は比較専用で通常の金額と混ぜない。
resetSpread();
const reasonCard=ctx.reasonCard=structuredClone(spreadCard);
const re=reasonCard.md_forecast.entries;
reasonCard.horses.forEach((h,i)=>h.win_ninki=[2,1,3,4,5,6,7][i]);
const reason=re[0].axis_check={version:"g1-review-20261216-v1",axis:"k3",favorite:"k1",second:"k3",
  axis_pop:2,axis_price:2.9,first_price:2.6,second_price:2.9,close:true,reason:"rules",
  ticket:"馬単",needed:1,trend:"k3",sire:"k1"};
const extraPair=re[0].spread_check.pair_trial={version:reason.version,keys:["k3","k1","k2","k5","k4","k6"],
  ticket:"馬単",units:[50,50,20,20,20],pair_ticket:"馬連",pair_units:40};
run('S.data=reasonCard');
const decisions=run('mdPreview(reasonCard)');
assert.match(text(decisions),/軸　3 テスト3.*2番人気.*軸が1着.*1番人気の1 テスト1.*外れた条件.*3.0倍で馬連/);
assert.match(text(decisions),/単勝のみ.*1 テスト1.*単勝＋レース傾向.*3 テスト3.*単勝＋父・コース.*1 テスト1/);
assert.match(text(decisions),/軸が崩れた場合.*1 テスト1 － 2 テスト2.*4,000円.*5.0倍/);
assert.doesNotMatch(text(decisions),/undefined|NaN/);
control(decisions,"6頭").listeners.click();
assert.doesNotMatch(text(decisions),/軸が崩れた場合/);
control(decisions,"5頭").listeners.click();
control(decisions).listeners.click();
assert.deepEqual(readSheet(),expected);
extraPair.keys[2]="k7";
reason.trend="k404";
assert.doesNotMatch(text(run("mdPreview(reasonCard)")),/軸が崩れた場合|資料を一つずつ外す/);
const breakdown=text(run(`mdForwardPanel({
  spread_effect:{n_races:4,before_hits:0,after_hits:1,before_plus:0,after_plus:1,before_small:0,after_small:0,before_net:-80000,after_net:-50000,before_draw:80000,after_draw:50000},
  spread_outcomes:{outside:1,position:1,partner:1,profit:1,short:0,even:0},
  axis_controls:{n_races:4,axis:2,favorite:1,sire:3,trend:2},
  pair_trial_by_ticket:{"馬連":{n_races:4,before_plus:1,after_plus:2,before_net:-50000,after_net:4000}},
  pair_trial_effect:{n_races:4,before_hits:1,after_hits:2,before_plus:1,after_plus:2,before_net:-50000,after_net:4000,before_draw:50000,after_draw:20000},
  paired_top_pick:{n_races:0},tickets:{n_races:0}})`));
assert.match(breakdown,/軸が3着外.*券種の着順に届かず 1戦.*相手を逃した 1戦.*単勝のみ 1勝.*馬連込み6点.*4,000円/);
assert.match(breakdown,/本線が馬連の4戦.*黒字 1 → 2戦/);
assert.doesNotMatch(breakdown,/undefined|NaN/);
console.log("GⅠ軸の選定理由・切替境界・仮想馬連の分離・外れの記録 PASS");

reason.trend="k3";
const checks=re[0].signal_check={version:"g1-signal-20261216-v1",head:"k3",used:2,
  rules:{"前走1着":{without:"k1"},"1〜4枠":{without:"k3"}},
  flow:{pace:"k2",base:"k3",simple:"k4",leads:2}};
run("S.forecasts=null");
const comparePanel=text(run("mdPreview(reasonCard)"));
assert.match(comparePanel,/2条件を一つずつ外すと、1条件.*前走1着.*1 テスト1.*脚質も含めてペース想定.*2 テスト2.*逃げ候補2頭で判定.*4 テスト4/);
assert.deepEqual(readSheet(),expected);
checks.flow.pace="k404";
assert.doesNotMatch(text(run("mdPreview(reasonCard)")),/脚質も含めてペース想定/);
checks.rules["前走1着"].without="unknown";
assert.doesNotMatch(text(run("mdPreview(reasonCard)")),/傾向の各条件/);
const ss=text(run(`mdForwardPanel({paired_top_pick:{n_races:0},tickets:{n_races:0},
  signal_effect:{axes:{current:{n_races:2,wins:1,top3:2},base:{n_races:2,changed:0,wins:1,top3:2},
    pace:{n_races:2,changed:1,wins:2,top3:2},simple:{n_races:2,changed:2,wins:0,top3:1}},
    rules:{"馬体重460kg以上":{n_races:2,wins:1,expected:.62,with_wins:1,without_wins:0,changed:1}}}})`));
assert.match(ss,/同じ2戦.*脚質も含めてペース想定　2勝.*軸変更1戦.*馬体重460kg以上.*見込み0.6勝.*軸の勝数 1 → 0/);
assert.doesNotMatch(ss,/undefined|NaN/);
console.log("条件と展開は比較専用・発走前の記録で答え合わせ PASS");

// 重賞別の絞り込みと先着相手の確認。元の印と投票シートは維持する。
resetSpread();
const statusView=wide.shortlist={event:"asahi",through:"2025-12-21",version:"grade-filter-20261216-v1",keep:["馬体重460kg以上"],
  rules:{"馬体重460kg以上":{n:3,wins:3,expected:2.633,status:"candidate",matched:4},"前走1着":{n:3,wins:2,expected:2.37,status:"below"}}};
const checkHead=wide.entries[0].filter_check={version:statusView.version,event:statusView.event,through:statusView.through,
  keep:statusView.keep,head:"k3",pick:"k2",horse_id:"h2"};
spreadCard.opponent_summary={version:"opponents-20261216-v1",checked:6,total:7,through:"2026-12-13",reason:"一部の近走が照合できません"};
for (const h of spreadCard.horses) h.opponent_review={matched:2,runs:2,beaten:11,followed:8,winners:3,top3:4,graded_top3:1,
  examples:[{date:"2026-11-01",race_name:"Ａ",name:"先着した相手",finish:4,later_date:"2026-11-22",later_name:"Ｂ",later_finish:2,later_grade:"GII"}]};
spreadCard.horses.at(-1).opponent_review={matched:0,reason:"対象の中央平地の完走記録なし"};
const overview=text(run("predictionPanel(spreadCard)"));
assert.match(overview,/6／7頭の近走を照合.*11頭中、その後を確認8頭.*勝利3・3着内4・重賞3着内1頭.*対象の中央平地の完走記録なし/);
assert.match(overview,/この重賞での確認候補　馬体重460kg以上.*3回で該当馬が3勝.*2.63勝.*単勝基準以下.*候補だけで選んだ軸　2 テスト2/);
assert.match(text(run("opponentDetail(spreadCard.horses[0])")),/先着した相手.*2026-11-01 Ａ 4着.*2026-11-22 Ｂ GII 2着.*3頭はその後の完走未確認/);
assert.doesNotMatch(overview,/NaN|undefined/);
const changeset=spreadBox();
const pickedText=(label)=>text(walk(changeset).find(n=>n.tag==="details"&&n.children[0]?.textContent===label));
assert.match(pickedText("軸と相手5頭の対戦実績"),/テスト3.*テスト1.*テスト2.*テスト5.*テスト4.*テスト6/);
assert.doesNotMatch(pickedText("軸と相手5頭の対戦実績"),/テスト7/);
control(changeset,"6頭").listeners.click();
assert.match(pickedText("軸と相手6頭の対戦実績"),/テスト7.*完走記録なし/);
const toggleOpp=walk(changeset).find(n=>n.tag==="input" && n.listeners.change);
assert.match(pickedText("この2点の対戦実績"),/テスト3.*テスト1.*テスト5/);
toggleOpp.checked=true;
toggleOpp.listeners.change();
assert.match(pickedText("この2点の対戦実績"),/テスト3.*テスト1.*テスト2/);
assert.doesNotMatch(pickedText("この2点の対戦実績"),/テスト5/);
assert.deepEqual(readSheet(),{});
checkHead.horse_id="wrong";
assert.doesNotMatch(text(spreadBox()),/候補だけで選んだ軸/);
assert.equal(run('opponentPicks(spreadCard,[{key:"k3",horse_id:"h1"}],"誤照合")'),null);
assert.equal(run("opponentPanel({...spreadCard,result:{}})"),null);
assert.match(text(run("mdPreview({md_waiting:{name:'朝日杯FS',years:[2025],rules:{'馬体重460kg以上':[9,10]},shortlist:spreadCard.md_forecast.shortlist}})")),/この重賞での確認候補/);
assert.match(text(run("mdForwardPanel({filter_effect:{GII:{n_races:2,changed:1,wins:1,trial_wins:0,top3:2,trial_top3:1}},paired_top_pick:{n_races:0},tickets:{n_races:0}})")),/GⅡの条件絞り込み.*軸変更1戦.*1着 1 → 0回/);
console.log("重賞別の絞り込みと先着相手の成績・相手変更時の追随 PASS");
