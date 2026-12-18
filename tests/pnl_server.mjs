// 「買った」の記録（bought:<race_id>）の保存の決まりと /api/pnl をサーバーごと確かめる。2026-11-21 追加。
// 一時フォルダのファイル（KEIBA_USER_STORE）と空いているポートで起動する。本番（5177・data/user_store.json）には触れない。
// 収支は保存済みの結果ページ（data/cache/result_202603030511.html＝11/21 福島記念）を読むだけで、通信しない。
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:net';
import { mkdtempSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dir = mkdtempSync(join(tmpdir(), 'keiba-pnl-'));
const FILE = join(dir, 'user_store.json');
const RID = '202603030511', B = `bought:${RID}`;
const HAS_RESULT = existsSync(join(ROOT, 'data', 'cache', `result_${RID}.html`));

const reserve = createServer();
reserve.listen(0, '127.0.0.1');
await once(reserve, 'listening');
const port = reserve.address().port;
await new Promise((ok, fail) => reserve.close((e) => e ? fail(e) : ok()));

const env = { ...process.env, PORT: String(port), KEIBA_USER_STORE: FILE };
delete env.HOST;
const child = spawn(process.execPath, ['web/server.mjs'], { cwd: ROOT, env, stdio: ['ignore', 'pipe', 'pipe'] });
let output = '', errors = '';
child.stderr.on('data', (s) => { errors += s; });
const exited = once(child, 'exit');
const BASE = `http://127.0.0.1:${port}`;
const post = async (set) => {
  const r = await fetch(`${BASE}/api/user-store`, { method: 'POST', headers: { 'content-type': 'application/json' },
    signal: AbortSignal.timeout(20000), body: JSON.stringify({ set }) });
  return { status: r.status, body: await r.json() };
};
const items = async () => (await (await fetch(`${BASE}/api/user-store`, { signal: AbortSignal.timeout(10000) })).json()).items;
const pnl = async () => {
  const r = await fetch(`${BASE}/api/pnl`, { signal: AbortSignal.timeout(60000) });
  return { status: r.status, cache: r.headers.get('cache-control'), body: await r.json() };
};

try {
  await new Promise((ok, fail) => {
    const timer = setTimeout(() => fail(new Error(`server startup timed out: ${errors}`)), 15000);
    const done = (f, v) => { clearTimeout(timer); f(v); };
    child.once('error', (e) => done(fail, e));
    child.once('exit', (code) => done(fail, new Error(`server exited ${code}: ${errors}`)));
    child.stdout.on('data', (s) => { output += s; if (output.includes('保存先')) done(ok); });
  });

  // 1) 記録がなければ収支は空
  let r = await pnl();
  assert.equal(r.status, 200);
  assert.equal(r.cache, 'no-store');
  assert.deepEqual(r.body.races, []);
  assert.equal(r.body.totals.stake, 0);

  // 2) 保存の決まり：知らない券種・頭数の合わない組・0口・小数・文字の口数は捨て、余計な欄も捨てる
  r = await post({ [B]: { at: '2026-11-21T06:10:00.000Z', date: '2026-11-21', label: '福島11R 福島記念', extra: 'x',
    bets: { '馬連:3-13': 10, '馬単:13-3': 2, '単勝:1': 5, '枠連:1-2-3-4': 1, '変な券:1-2': 3, '馬連:1-2': 0, '馬連:5-6': 1.5, '馬連:7-8': '3' } } });
  assert.equal(r.status, 200);
  assert.deepEqual((await items())[B], { at: '2026-11-21T06:10:00.000Z', date: '2026-11-21', label: '福島11R 福島記念',
    bets: { '馬連:3-13': 10, '馬単:13-3': 2, '単勝:1': 5 } });
  r = await post({ 'bought:12345': { bets: { '馬連:1-2': 1 } } });
  assert.equal(r.status, 400, 'レースIDでないキーは断る');
  r = await post({ [B]: [] });
  assert.equal(r.status, 400, '値は {…} か null');

  // 3) 収支：福島記念（1着13 2着3 3着1）の実際の払戻で計算する（保存済みの結果ページだけを読む）
  r = await pnl();
  assert.equal(r.status, 200);
  const race = r.body.races[0];
  assert.equal(race.race_id, RID);
  assert.equal(race.label, '福島11R 福島記念');
  assert.equal(race.stake, 1700);
  if (HAS_RESULT) {
    assert.equal(race.status, 'settled');
    assert.equal(race.payout, 52000 + 15020);
    assert.equal(race.net, 52000 + 15020 - 1700);
    assert.deepEqual(race.bets.map((b) => [b.kind, b.status, b.payout]), [['単勝', 'miss', 0], ['馬連', 'hit', 52000], ['馬単', 'hit', 15020]]);
    assert.equal(r.body.totals.net, 65320);
  } else {
    assert.equal(race.status, 'pending');
  }

  // 4) 買い目が全部捨てられたら記録を消す（null と同じ）
  r = await post({ [B]: { date: '2026-11-21', bets: { '馬連:1-2': 0 } } });
  assert.equal(r.status, 200);
  assert.equal(B in (await items()), false);
  assert.deepEqual((await pnl()).body.races, []);

  console.log(JSON.stringify({ status: 'PASS', port, result_page: HAS_RESULT, clean: true, pnl: true, delete_empty: true }));
} finally {
  if (child.exitCode === null) child.kill('SIGTERM');
  await exited;
  rmSync(dir, { recursive: true, force: true });
}
