// 12/13 阪神JFの保存例。対象の6頭だけで「本線」と「印で埋める」を比べる。
// 馬ID・オッズ・既存の投票内容はテスト用。通信や実ファイルへの保存はしない。
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

class Element {
  constructor(tag = 'div') {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.classList = {add(){}, remove(){}};
  }
  append(...xs) { this.children.push(...xs); }
  replaceChildren(...xs) { this.children = xs; }
  setAttribute(k, v) { this[k] = v; }
  addEventListener(k, fn) { this.listeners[k] = fn; }
  querySelector() { return null; }
}
const roots = new Map(), store = new Map();
const ctx = vm.createContext({
  console, Intl, window: {matchMedia: () => ({matches:true})},
  document: {createElement: tag => new Element(tag), querySelector(selector) {
    if (!roots.has(selector)) roots.set(selector, new Element());
    return roots.get(selector);
  }},
  localStorage: {getItem:k=>store.get(k) ?? null, setItem:(k,v)=>store.set(k,v), removeItem:k=>store.delete(k)},
  // 時間を進めず、オッズの応答は組順を逆にして与える。
  setTimeout: () => 1, clearTimeout() {},
});
const run = code => vm.runInContext(code, ctx);
const json = code => JSON.parse(run('JSON.stringify(' + code + ')'));
run(readFileSync('web/public/app.js', 'utf8').replace(/loadRaces\(\);\s*$/, ''));
const walk = node => node instanceof Element ? [node,...node.children.flatMap(walk)] : [];
const text = node => walk(node).map(x=>x.textContent).filter(Boolean).join(' ');
const byClass = (cls, node = roots.get('#main')) => walk(node).filter(x => x.className?.split(' ').includes(cls));
const click = (node, label) => {
  const b = walk(node).find(x=>x.tag==='button' && (x.textContent===label || x['aria-label']===label));
  assert(b && b.disabled == null, label);
  b.listeners.click();
};

const rid = '202609050411';
const runners = [
  ['9','5','プルヴィナル','◎'], ['1','1','ジーティーマイカ','○'], ['3','2','ローズサルーテ','▲'],
  ['17','8','シティオブドリーム','△'], ['13','7','フェリチタ','△'], ['15','7','ラムラベイ','☆'],
].map(([umaban,waku,name,mark],i)=>({umaban,waku,name,mark,horse_id:String(2024100001+i)}));
const [axis, second, third, backup] = runners;
ctx.an = {race_id:rid, race_name:'阪神JF', context:{venue:'阪神',surface:'芝',distance:1600},
  horses:runners.map(({mark,...h})=>({...h,runner_status:'entered'}))};
const example = (pairs, type='馬連') => ({
  file:'plans/example.json', author:'Codex', stage:'産駒MD重視・朝版', created_at:'2026-12-13T04:21:52+09:00',
  marks:runners.map(({horse_id,name,mark})=>({horse_id,name,mark})),
  tickets:pairs.map(pair=>({type,members:pair.map(h=>h.name)})),
  ticket_entries:pairs.map(pair=>pair.map(({horse_id,umaban})=>({horse_id,umaban}))),
});
// 最初の組は相手から記録。順不同の馬連は表示だけ軸から揃える。
const forecast = example([[second,axis],[axis,third]]);
ctx.fc = {race_id:rid,forecasts:[forecast]};
const saved = {
  marks:{[backup.horse_id]:'◎'}, sheet:{'単勝:17':2},
  lines:{lines:[{t:'1',m:'form',c:[['17'],[],[]],u:2}]},
  bought:{date:'2026-12-13',bets:{'単勝:17':2}},
};
for (const [k,v] of Object.entries(saved)) store.set(k+':'+rid,JSON.stringify(v));
function unchanged() {
  for (const [k,v] of Object.entries(saved)) assert.deepEqual(JSON.parse(store.get(k+':'+rid)),v,k);
}
run('S.data=an; S.forecasts=fc; S.cur=an.race_id; S.date="20261213"; S.mTab="card"; render()');
const quick = byClass('kb-quick')[0];
assert.match(text(quick),/馬連 2点.*9−1\s+9−3/);
assert.equal(store.has('form:'+rid),false);
quick.listeners.click();
assert.equal(run('S.mTab'),'buy');
assert.equal(run('kbExpand(S.form).length'),0,'買い目を見ただけでは組まない');
unchanged();

// 旧ボタンでは5点。入力中の1点300円を保ったまま、保存した2点に切り替える。
run('S.mTab="yoso"; render()');
const row = byClass('p-saved')[0];
click(row,'この印で買い目を組む');
assert.deepEqual(json('kbExpand(S.form)'),[['1','9'],['3','9'],['9','13'],['9','15'],['9','17']]);
const addUnit = () => click(byClass('kb-foot')[0],'100円増やす');
addUnit(); addUnit();
assert.equal(run('S.form.unit'),3);
click(byClass('kb-guide')[0],'本線2点をセット');
assert.equal(run('S.form.unit'),3);
assert.equal(run('S.form.origin'),'Codexの本線');
assert.equal(run('S.form.type'),'4');
assert.equal(run('S.form.mode'),'nagashi');
assert.deepEqual(json('S.form.cols'),[['9'],['1','3'],[]]);
assert.deepEqual(json('kbExpand(S.form)'),[['1','9'],['3','9']]);
assert.deepEqual(json('kbExpand(newForm(an))'),[['1','9'],['3','9']]);
assert.equal(JSON.parse(store.get('form:'+rid)).unit,3);
unchanged();

ctx.quote = {type:'4',type_name:'馬連',points:2,mode:'form',hit:0.2,
  combos:[{horses:['3','9'],odds:12.5},{horses:['1','9'],odds:5.2}]};
run('S.form.result=quote; render()');
const quotes = () => byClass('kb-route').map(text);
assert.match(quotes()[0],/プルヴィナル.*ジーティーマイカ.*5\.2倍.*払戻目安 1,560円/);
assert.match(quotes()[1],/プルヴィナル.*ローズサルーテ.*12\.5倍.*払戻目安 3,750円/);
addUnit();
assert.match(quotes()[0],/払戻目安 2,080円/);
assert.match(quotes()[1],/払戻目安 5,000円/);
assert.match(text(byClass('kb-foot')[0]),/計 800円/);
unchanged();

// オッズが続けて届いても編集中の欄は1つのまま。確定してから最新の内容を描く。
{
  const field = byClass('kb-in')[0];
  field.matches = selectors => selectors.includes('.kb-in');
  field.isConnected = true;
  ctx.document.activeElement = field;
  run('kbRender(); kbRender()');
  assert.equal(byClass('kb-in')[0],field);
  ctx.document.activeElement = null;
  const tasks = [], timer = ctx.setTimeout;
  ctx.setTimeout = task => tasks.push(task);
  field.listeners.blur();
  ctx.setTimeout = timer;
  assert.equal(tasks.length,1);
  tasks[0]();
  assert.notEqual(byClass('kb-in')[0],field);
}
// 軸を替える前の選択も見える。馬単の裏を残して表だけを外す。
run('Object.assign(S.form,{view:"odds",axis:"3",picks:[{t:"6",c:["9","1"],ax:"9"},{t:"6",c:["1","9"],ax:"9"},{t:"4",c:["1","3"],ax:"3"}]});render()');
assert.match(text(byClass('kb-picks')[0]), /馬単 9→1 ×.*馬単 1→9 ×.*馬連 1−3 ×/);
click(byClass('kb-picks')[0],'馬単 9→1を外す');
assert.deepEqual(json('S.form.picks.map(p=>p.c)'),[['1','9'],['1','3']]);
assert.match(text(byClass('kb-foot')[0]),/計 800円/);
unchanged();

// 表示後に状況が変わった場合、古いボタンでも下書きや投票内容を変えない。
run('S.mTab="yoso"; render()');
const stale = byClass('kb-use')[0];
assert(stale);
run('S.form=null; S.mTab="yoso"');
const draft = store.get('form:'+rid);
const guard = () => {
  stale.listeners.click();
  assert.equal(run('S.form'),null);
  assert.equal(run('S.mTab'),'yoso');
  assert.equal(store.get('form:'+rid),draft);
};
ctx.an.horses[2].runner_status='cancelled';
assert.match(text(run('kbSavedGuide(an)')),/取消/);
guard();
ctx.an.horses[2].runner_status='entered';
store.set('marks:'+rid,JSON.stringify({...saved.marks,[second.horse_id]:'消'}));
assert.match(text(run('kbSavedGuide(an)')),/あなたの消/);
guard();
store.set('marks:'+rid,JSON.stringify(saved.marks));
ctx.fc.forecasts[0] = example([[axis,second],[axis,backup]]);
guard();
ctx.fc.forecasts[0] = {...forecast,created_at:'2026-12-13T05:00:00+09:00'};
guard();
unchanged();

// 馬単は◎を先頭に並べ替えない。直積で余分な組が生じる場合や重複は自動入力しない。
ctx.fc.forecasts[0] = example([[second,axis],[third,axis]],'馬単');
assert.deepEqual(json('kbExpand(kbSavedPlan(an).shape)'),[['1','9'],['3','9']]);
assert.match(text(run('kbSavedGuide(an)')),/ジーティーマイカ.*→.*プルヴィナル/);
for (const pairs of [[[axis,second],[third,backup]],[[axis,second],[second,axis]]]) {
  ctx.fc.forecasts[0] = example(pairs);
  assert.equal(byClass('kb-use',run('kbSavedGuide(an)')).length,0);
  guard();
}
ctx.fc.forecasts[0] = forecast;
ctx.an.result = {provisional:false};
assert.equal(run('kbSavedGuide(an)'),null);
guard();
unchanged();
console.log('saved_tickets_web: PASS');
