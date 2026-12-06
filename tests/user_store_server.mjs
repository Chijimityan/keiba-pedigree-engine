// 「あなたの印」・投票シートの金額のファイル（/api/user-store）をサーバーごと確かめる。2026-11-21 追加。
// 一時フォルダのファイル（KEIBA_USER_STORE）と空いているポートで起動する。本番（5177・data/user_store.json）には触れない。
// HOST=0.0.0.0 では起動しない（Mac のファイアウォールの確認が出るため）。既定が 127.0.0.1 だけで待つことを確かめる。
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer, connect } from 'node:net';
import { mkdtempSync, readFileSync, writeFileSync, existsSync, readdirSync, rmSync } from 'node:fs';
import { tmpdir, networkInterfaces } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dir = mkdtempSync(join(tmpdir(), 'keiba-user-store-'));
const FILE = join(dir, 'user_store.json'), BAK = FILE + '.bak';
const R1 = 'marks:202611210511', S1 = 'sheet:202611210511';

const reserve = createServer();
reserve.listen(0, '127.0.0.1');
await once(reserve, 'listening');
const port = reserve.address().port;
await new Promise((ok, fail) => reserve.close((e) => e ? fail(e) : ok()));

const env = { ...process.env, PORT: String(port), KEIBA_USER_STORE: FILE };
delete env.HOST;   // 既定で起動する
const child = spawn(process.execPath, ['web/server.mjs'], { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'] });
let output = '', errors = '';
child.stderr.on('data', (s) => { errors += s; });
const exited = once(child, 'exit');
const BASE = `http://127.0.0.1:${port}`, URL_ = `${BASE}/api/user-store`;
const get = async () => {
  const r = await fetch(URL_, { signal: AbortSignal.timeout(10000) });
  return { status: r.status, cache: r.headers.get('cache-control'), body: await r.json() };
};
const post = async (body, type = 'application/json', method = 'POST') => {
  const r = await fetch(URL_, { method, headers: { 'content-type': type }, signal: AbortSignal.timeout(20000),
    body: typeof body === 'string' ? body : JSON.stringify(body) });
  return { status: r.status, body: await r.json() };
};
const onDisk = () => JSON.parse(readFileSync(FILE, 'utf8'));

try {
  await new Promise((ok, fail) => {
    const timer = setTimeout(() => fail(new Error(`server startup timed out: ${errors}`)), 15000);
    const done = (f, v) => { clearTimeout(timer); f(v); };
    child.once('error', (e) => done(fail, e));
    child.once('exit', (code) => done(fail, new Error(`server exited ${code}: ${errors}`)));
    child.stdout.on('data', (s) => { output += s; if (output.includes('保存先')) done(ok); });
  });

  // 1) 既定は 127.0.0.1 だけで待つ（LAN の案内は出ない。このMacの LAN 側のアドレスにはつながらない）
  assert.match(output, new RegExp(`^血統エンジン  http://127\\.0\\.0\\.1:${port}$`, 'm'));
  assert.doesNotMatch(output, /LAN/);
  assert(output.includes(`保存先 ${FILE}`));
  const lan = Object.values(networkInterfaces()).flat().find((x) => x && x.family === 'IPv4' && !x.internal);
  let lanResult = 'no-lan-address';
  if (lan) {
    lanResult = await new Promise((ok) => {
      const s = connect({ host: lan.address, port, timeout: 3000 });
      s.once('connect', () => { s.destroy(); ok('connected'); });
      s.once('error', (e) => ok(e.code));
      s.once('timeout', () => { s.destroy(); ok('timeout'); });
    });
    assert.notEqual(lanResult, 'connected', `${lan.address}:${port} に LAN からつながってしまう`);
  }

  // 2) ファイルが無いときは空。GET ではファイルを作らない。キャッシュさせない。
  let g = await get();
  assert.equal(g.status, 200);
  assert.deepEqual(g.body, { items: {}, updated_at: null });
  assert.equal(g.cache, 'no-store');
  assert.equal(existsSync(FILE), false);

  // 3) POST で書く。印は文字だけ、シートは0以上の数だけ残す。
  let p = await post({ set: {
    [R1]: { '2023104567': '◎', '2023100001': '○', '2023100002': 3, '2023100003': '', '2023100004': null, '2023100005': ['◎'] },
    [S1]: { '馬連:1-2': 2, '馬単:2-1': 0, '三連複:1-2-3': -1, 'ワイド:1-3': '5', '単勝:1': null } } });
  assert.equal(p.status, 200, JSON.stringify(p.body));
  assert.equal(p.body.ok, true);
  assert.equal(p.body.count, 2);
  assert.match(p.body.updated_at, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$/);
  const first = { [R1]: { '2023104567': '◎', '2023100001': '○' }, [S1]: { '馬連:1-2': 2, '馬単:2-1': 0 } };
  g = await get();
  assert.deepEqual(g.body.items, first);
  assert.equal(g.body.updated_at, p.body.updated_at);
  assert.deepEqual(onDisk(), { version: 1, updated_at: p.body.updated_at, items: first });
  assert.equal(existsSync(BAK), false, '前の版が無いときは .bak を作らない');

  // 4) 同じ中身なら書き直さない（.bak も替えない）
  const before = readFileSync(FILE, 'utf8');
  p = await post({ set: { [R1]: { '2023100001': '○', '2023104567': '◎' } } });
  assert.equal(p.status, 200);
  assert.equal(p.body.updated_at, g.body.updated_at);
  assert.equal(readFileSync(FILE, 'utf8'), before);
  assert.equal(existsSync(BAK), false);

  // 5) 変えると前の版が .bak に残る
  p = await post({ set: { [R1]: { '2023104567': '◎', '2023100001': '▲' } } });
  assert.equal(p.status, 200);
  assert.equal(readFileSync(BAK, 'utf8'), before, '.bak は1つ前のファイルそのまま');
  assert.equal(onDisk().items[R1]['2023100001'], '▲');

  // 6) null・空の {}・残すものが無い値は消す
  p = await post({ set: { [R1]: null } });
  assert.equal(p.status, 200);
  assert.equal(p.body.count, 1);
  g = await get();
  assert.deepEqual(Object.keys(g.body.items), [S1]);
  p = await post({ set: { [S1]: {} } });
  assert.equal(p.body.count, 0);
  p = await post({ set: { [R1]: { '2023100001': 1 } } });   // 文字でない印だけ → 消す（無いまま）
  assert.equal(p.body.count, 0);
  assert.deepEqual((await get()).body.items, {});

  // 7) 決まりに合わない送り方は 400・415・405・413。どれもファイルは変えない。
  await post({ set: { [R1]: { '2023104567': '◎' } } });
  const kept = readFileSync(FILE, 'utf8');
  for (const key of ['marks:12345', 'form:202611210511', 'marks:2026112105111', 'sheet:20261121051a', 'baba:202611210511', '__proto__', ' marks:202611210511'])
    assert.equal((await post(`{"set":{${JSON.stringify(key)}:{"a":"◎"}}}`)).status, 400, key);
  let bad = await post({ set: { 'marks:202611210512': { '1': '◎' }, bad: {} } });
  assert.equal(bad.status, 400);
  assert.equal(bad.body.error, 'bad_key');
  for (const v of [['◎'], '◎', 3, true])
    assert.equal((await post({ set: { [R1]: v } })).status, 400, JSON.stringify(v));
  assert.equal((await post('{"set":')).body.error, 'bad_json');
  assert.equal((await post('{"set":')).status, 400);
  assert.equal((await post({ items: {} })).status, 400);
  assert.equal((await post({ set: [] })).status, 400);
  assert.equal((await post('[1]')).status, 400);
  const many = Object.fromEntries(Array.from({ length: 501 }, (_, i) => [`marks:2026${String(i).padStart(8, '0')}`, null]));
  bad = await post({ set: many });
  assert.equal(bad.status, 400);
  assert.equal(bad.body.error, 'too_many_keys');
  bad = await post({ set: { [R1]: { big: 'x'.repeat(1024 * 1024) } } });
  assert.equal(bad.status, 413);
  assert.equal(bad.body.error, 'too_large');
  assert.equal((await post({ set: { [R1]: null } }, 'text/plain')).status, 415, '別のサイトからの書き込みを受けない');
  assert.equal((await post({ set: { [R1]: null } }, 'application/json', 'PUT')).status, 405);
  assert.equal(readFileSync(FILE, 'utf8'), kept, '断った送り方ではファイルを変えない');

  // 8) ちょうど500キーは受ける（上限の内側）
  const fiveHundred = Object.fromEntries(Array.from({ length: 500 }, (_, i) => [`sheet:2026${String(i).padStart(8, '0')}`, { '馬連:1-2': 1 }]));
  p = await post({ set: fiveHundred });
  assert.equal(p.status, 200);
  assert.equal(p.body.count, 501);
  p = await post({ set: Object.fromEntries(Object.keys(fiveHundred).map((k) => [k, null])) });
  assert.equal(p.body.count, 1);

  // 9) 同時に来た POST はどれも消えない（読む→直す→書くを1本ずつ）
  const keys = Array.from({ length: 30 }, (_, i) => `marks:2026112106${String(i + 1).padStart(2, '0')}`);
  const results = await Promise.all(keys.map((k, i) => post({ set: { [k]: { '2023100001': ['◎', '○', '▲'][i % 3] } } })));
  assert(results.every((x) => x.status === 200 && x.body.ok === true), JSON.stringify(results.find((x) => x.status !== 200)));
  g = await get();
  assert.equal(Object.keys(g.body.items).length, 31);
  for (const [i, k] of keys.entries()) assert.equal(g.body.items[k]['2023100001'], ['◎', '○', '▲'][i % 3], k);
  assert.deepEqual([...results.map((x) => x.body.count)].sort((a, b) => a - b), Array.from({ length: 30 }, (_, i) => i + 2));
  assert.deepEqual(onDisk().items, g.body.items);
  assert.deepEqual(Object.keys(onDisk().items), Object.keys(onDisk().items).sort(), 'キーの順にそろえて書く');
  assert.equal(JSON.parse(readFileSync(BAK, 'utf8')).version, 1);
  assert.deepEqual(readdirSync(dir).sort(), ['user_store.json', 'user_store.json.bak'], '一時ファイルを残さない');

  // 10) 壊れたファイルは空として扱わない（上書きしない）
  const good = readFileSync(FILE, 'utf8');
  writeFileSync(FILE, '{"version":1,"items":');
  g = await get();
  assert.equal(g.status, 500);
  assert.match(g.body.error, /user_store\.json/);
  assert.doesNotMatch(g.body.error, new RegExp(dir.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')), 'フォルダの場所は返さない');
  assert.equal((await post({ set: { [R1]: { '2023104567': '○' } } })).status, 500);
  assert.equal(readFileSync(FILE, 'utf8'), '{"version":1,"items":', '壊れたファイルを上書きしない');
  writeFileSync(FILE, '[]');
  assert.equal((await get()).status, 500);
  writeFileSync(FILE, good);
  assert.equal((await get()).status, 200);

  // 11) 送っている途中で切れた POST は書かない。サーバーは止まらない。
  const beforeAbort = readFileSync(FILE, 'utf8');
  await new Promise((ok, fail) => {
    const sock = connect({ host: '127.0.0.1', port }, () => {
      sock.write(`POST /api/user-store HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n{"set":{"${R1}":{"20231`);
      setTimeout(() => { sock.destroy(); ok(); }, 100);
    });
    sock.once('error', fail);
  });
  await new Promise((r) => setTimeout(r, 200));
  assert.equal((await get()).status, 200);
  assert.equal(readFileSync(FILE, 'utf8'), beforeAbort);
  assert.equal(child.exitCode, null);

  // 12a) 投票内容の行（lines:、2026-11-22）：壊れた行・口数・頭数の合わない組は捨てる。画面の kbCleanLines と同じ結果になる。
  {
    const vm = await import('node:vm');
    class E { constructor() { this.children = []; this.listeners = {}; this.classList = { add() {}, remove() {} }; }
      append(...x) { this.children.push(...x); } replaceChildren(...x) { this.children = x; } setAttribute(k, v) { this[k] = v; }
      addEventListener(k, f) { this.listeners[k] = f; } querySelector() { return null; } }
    const roots = new Map();
    const ctx = vm.createContext({ console, Intl, document: { createElement: () => new E(), querySelector: (q) => { if (!roots.has(q)) roots.set(q, new E()); return roots.get(q); } },
      localStorage: { getItem: () => null, setItem() {} }, fetch: async () => ({ json: async () => ({}) }) });
    vm.runInContext(readFileSync(join(ROOT, 'web/public/app.js'), 'utf8').replace(/loadRaces\(\);\s*$/, ''), ctx);
    const L1 = 'lines:202611220611';
    const raw = { lines: [
      { t: '6', m: 'form', u: 1, c: [['2', '11', '11', 'x'], ['14'], []], o: '本線（今の1番人気 14）' },
      { t: '4', m: 'pick', u: 3, k: [['1', '9'], ['9'], ['9', '9']] },
      { t: '8', m: 'nagashi', u: 2, c: [['8'], ['1', '9'], []], ap: 2, mu: true, o: 'x'.repeat(70) },
      { t: '3', m: 'form', u: 1, c: [['1'], ['2'], []] }, { t: '4', m: 'box', u: 0, c: [['1', '2'], [], []] }, 'x', null] };
    const want = JSON.parse(vm.runInContext(`JSON.stringify(kbCleanLines(${JSON.stringify(raw)}))`, ctx));
    let p = await post({ set: { [L1]: raw } });
    assert.equal(p.status, 200);
    assert.deepEqual((await get()).body.items[L1], want, 'サーバーと画面で同じ決まり');
    assert.deepEqual(want.lines.map((l) => l.t), ['6', '4', '8', '3']);   // 枠連（'3'）は 2026-11-29 から行にできる
    p = await post({ set: { [L1]: { lines: [{ t: '4', m: 'box', u: 0, c: [['1'], [], []] }] } } });
    assert.equal(L1 in (await get()).body.items, false, '残る行が無ければ消す');
    assert.equal((await post({ set: { 'lines:12345': { lines: [] } } })).status, 400);
  }

  // 12) 今までの道はそのまま
  const home = await fetch(`${BASE}/`, { signal: AbortSignal.timeout(10000) });
  assert.equal(home.status, 200);
  assert.match(await home.text(), /app\.js/);

  console.log(JSON.stringify({ status: 'PASS', port, host_default: '127.0.0.1', lan_connect: lanResult,
    get_empty: true, post_clean: true, bak: true, no_rewrite_same: true, delete_null_empty: true, bad_key_400: true,
    bad_value_400: true, bad_json_400: true, too_many_400: true, too_large_413: true, json_only_415: true,
    concurrent_30: true, corrupt_not_overwritten: true, aborted_post_ignored: true, lines_clean_same_as_screen: true }));
} finally {
  if (child.exitCode === null) child.kill('SIGTERM');
  await exited;
  rmSync(dir, { recursive: true, force: true });
}
