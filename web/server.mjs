// 血統エンジン — 画面とAPIの薄い層。計算は一切しない（Python側 scripts/api.py に投げる）。
// 外部パッケージを使わない（Node標準モジュールのみ）。
import { createServer } from "node:http";
import { execFile, execFileSync } from "node:child_process";
import { readFile, open, rename, copyFile, mkdir, unlink, stat } from "node:fs/promises";
import { hostname, networkInterfaces } from "node:os";
import { extname, resolve, dirname, normalize, basename } from "node:path";
import { fileURLToPath } from "node:url";
import { resolvePython } from "./python-runtime.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PUBLIC = resolve(HERE, "public");
const API = resolve(HERE, "../scripts/api.py");
const PORT = Number(process.env.PORT || 5177);
// 既定はこのMacの中だけ（127.0.0.1）。HOST=0.0.0.0 で同じWi-FiのiPhoneアプリからも開ける（2026-11-21）。
const HOST = process.env.HOST || "127.0.0.1";
const PYTHON = resolvePython();

/* ---------------------------------------------------------------- あなたの印・シート金額（2026-11-21） */
// iPhoneアプリ（WKWebView）とブラウザは保存領域が別なので、画面の印（marks:<race_id>）と投票シートの金額
// （sheet:<race_id>）をこのファイルに置き、ブラウザ・iPhone・Claude が同じものを見る。画面の好み（form: など）は置かない。
// 形式 {"version":1,"updated_at":"<ISO>","items":{"marks:202608050611":{"<馬ID>":"◎"},"sheet:…":{"馬連:3-8":2}}}
const STORE = process.env.KEIBA_USER_STORE ? resolve(process.env.KEIBA_USER_STORE) : resolve(HERE, "../data/user_store.json");
// bought:<race_id> は「買った」の記録（2026-11-21）：{"at":"<ISO>","date":"2026-11-21","label":"福島11R 福島記念","bets":{"馬連:3-13":10}}
// lines:<race_id> は投票内容の行（2026-11-22）：{"lines":[{"t":"6","m":"form","c":[["2","11"],["14"],[]],"u":1,"o":"本線"}]}。
// 組ごとの口数は画面が行から sheet: に作る（「買った」・収支は sheet: のまま）。
const STORE_KEY = /^(marks|sheet|bought|lines):\d{12}$/;
const BET_KEY = /^(単勝|複勝|枠連|馬連|ワイド|馬単|三連複|三連単):\d{1,2}(-\d{1,2}){0,2}$/;
const STORE_BODY_LIMIT = 1024 * 1024, STORE_MAX_KEYS = 500;
const plain = (v) => v !== null && typeof v === "object" && !Array.isArray(v);
// キーの順を問わずに中身を比べる（同じ中身なら書き直さない）
const canon = (v) => JSON.stringify(v, (k, x) => (plain(x) ? Object.fromEntries(Object.keys(x).sort().map((y) => [y, x[y]])) : x));

async function readStore() {
  let text;
  try { text = await readFile(STORE, "utf8"); }
  catch (e) { if (e.code === "ENOENT") return { version: 1, updated_at: null, items: {} }; throw e; }
  // 壊れたファイルを空として扱わない（そのまま上書きすると印が全部消える）。直すまで読み書きとも 500 にする。
  let d;
  try { d = JSON.parse(text); } catch { throw new Error(`${basename(STORE)} が JSON として読めない（${basename(STORE)}.bak が1つ前の版）`); }
  if (!plain(d) || !plain(d.items)) throw new Error(`${basename(STORE)} の形式が違う（items がない）`);
  return d;
}

// 同じフォルダの一時ファイルに書いて fsync → 前の版を .bak に写す → 名前を付け替える（途中で止まっても本体は壊れない）。
let tmpSeq = 0;
async function writeStore(data) {
  await mkdir(dirname(STORE), { recursive: true });
  const tmp = `${STORE}.tmp-${process.pid}-${++tmpSeq}`;
  try {
    const fh = await open(tmp, "wx");
    try { await fh.writeFile(JSON.stringify(data, null, 1) + "\n", "utf8"); await fh.sync(); }
    finally { await fh.close(); }
    try { await copyFile(STORE, `${STORE}.bak`); } catch (e) { if (e.code !== "ENOENT") throw e; }
    await rename(tmp, STORE);
  } catch (e) {
    await unlink(tmp).catch(() => {});
    throw e;
  }
}

// 印は文字だけ、シートは0以上の数（100円単位）だけ残す（画面の setMark・setUnits が持つ形）。空になったら null＝消す。
function cleanValue(key, value) {
  if (value === null) return null;
  if (key.startsWith("bought:")) return cleanBought(value);
  if (key.startsWith("lines:")) return cleanLines(value);
  const marks = key.startsWith("marks:");
  const out = Object.fromEntries(Object.entries(value).filter(([k, v]) => k.length > 0 && k.length <= 200 &&
    (marks ? typeof v === "string" && v.length > 0 && v.length <= 16 : typeof v === "number" && Number.isFinite(v) && v >= 0)));
  return Object.keys(out).length ? out : null;
}

// 「買った」の記録：買い目は「券種:馬番」→ 口数（1〜99999の整数）だけ残す。時刻・日付・レース名は短い文字だけ。買い目が空なら消す。
function cleanBought(value) {
  const bets = plain(value.bets) ? Object.fromEntries(Object.entries(value.bets).filter(([k, v]) =>
    BET_KEY.test(k) && Number.isInteger(v) && v > 0 && v <= 99999)) : {};
  if (!Object.keys(bets).length) return null;
  const text = (v, max) => (typeof v === "string" ? v.slice(0, max) : "");
  const date = text(value.date, 10);
  return { at: text(value.at, 40), date: /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "", label: text(value.label, 80), bets };
}

// 投票内容の行：式別（1〜8の券種）・方式・馬番（1〜2桁、各欄18頭まで）・1点の口数（1〜9999の整数）・出どころ（40字）だけ。200行・1行300組まで。
// 画面の kbCleanLines と同じ決まり。行が無ければ消す。
// "3" 枠連は 2026-11-29 に足した（中身は枠番。同じ枠どうしの組 4-4 も形として通す。作れるかは画面がレースの枠で決める）
const LINE_SIZE = { "1": 1, "2": 1, "3": 2, "4": 2, "5": 2, "6": 2, "7": 3, "8": 3 };
function cleanLines(value) {
  const U = /^\d{1,2}$/;
  const uniq = (xs) => [...new Set((Array.isArray(xs) ? xs : []).filter((u) => typeof u === "string" && U.test(u)))].slice(0, 18);
  const out = [];
  for (const l of (Array.isArray(value.lines) ? value.lines : []).slice(0, 200)) {
    if (!plain(l) || !LINE_SIZE[l.t] || !["normal", "nagashi", "box", "form", "pick"].includes(l.m)) continue;
    if (!Number.isInteger(l.u) || l.u < 1 || l.u > 9999) continue;
    const x = { t: l.t, m: l.m, u: l.u };
    if (l.m === "pick") {
      const size = LINE_SIZE[l.t];
      x.k = (Array.isArray(l.k) ? l.k : []).slice(0, 300).map((c) => (Array.isArray(c) ? c.filter((u) => typeof u === "string" && U.test(u)) : []))
        .filter((c) => c.length === size && (new Set(c).size === size || (l.t === "3" && c[0] === c[1])));
      if (!x.k.length) continue;
    } else x.c = [0, 1, 2].map((i) => uniq(Array.isArray(l.c) ? l.c[i] : []));
    if (l.ap === 2 || l.ap === 3) x.ap = l.ap;
    if (l.mu === true) x.mu = true;
    if (typeof l.o === "string" && l.o) x.o = l.o.slice(0, 40);
    out.push(x);
  }
  return out.length ? { lines: out } : null;
}

function parseSet(body) {
  let data;
  try { data = JSON.parse(body); } catch { return { status: 400, error: "bad_json", reason: "JSON として読めません" }; }
  const set = plain(data) ? data.set : undefined;
  if (!plain(set)) return { status: 400, error: "bad_request", reason: '{"set": {キー: 値}} の形で送ってください' };
  const keys = Object.keys(set);
  if (keys.length > STORE_MAX_KEYS) return { status: 400, error: "too_many_keys", reason: `1回に${STORE_MAX_KEYS}キーまで` };
  const entries = [];
  for (const key of keys) {
    if (!STORE_KEY.test(key)) return { status: 400, error: "bad_key", reason: `キーは marks:<race_id>・sheet:<race_id>・bought:<race_id>・lines:<race_id>（${key.slice(0, 40)}）` };
    const v = set[key];
    if (v !== null && !plain(v)) return { status: 400, error: "bad_value", reason: `値は {…} か null（${key}）` };
    entries.push([key, cleanValue(key, v)]);
  }
  return { entries };
}

// 本文は1MBまで。超えた分は最後まで読み捨ててから 413 を返す（途中で切ると相手が応答を読めない）。
// 送っている途中で切れたら（close が end より先）書かずに終える。
function readBody(req, limit) {
  return new Promise((ok, ng) => {
    const chunks = [];
    let size = 0;
    req.on("data", (c) => { size += c.length; if (size <= limit) chunks.push(c); });
    req.on("end", () => ok(size > limit ? null : Buffer.concat(chunks).toString("utf8")));
    req.on("error", ng);
    req.on("close", () => ng(new Error("送信が途中で切れた")));   // end のあとなら何もしない（決まった約束は変わらない）
  });
}

// 書き込みは1本ずつ（同時に来た POST が互いの変更を消さないよう、読む→直す→書くを順番に）。
let storeQueue = Promise.resolve();
function updateStore(entries) {
  const run = storeQueue.then(async () => {
    const d = await readStore();
    const items = { ...d.items };
    for (const [k, v] of entries) { if (v) items[k] = v; else delete items[k]; }
    const sorted = Object.fromEntries(Object.keys(items).sort().map((k) => [k, items[k]]));
    const count = Object.keys(sorted).length;
    if (canon(sorted) === canon(d.items)) return { updated_at: d.updated_at ?? null, count };   // 変わらなければ書かない
    const updated_at = new Date().toISOString();
    await writeStore({ version: 1, updated_at, items: sorted });
    return { updated_at, count };
  });
  storeQueue = run.catch(() => {});
  return run;
}

const MIME = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml",
  ".png": "image/png", ".json": "application/json; charset=utf-8",
};

// Pythonを呼んでJSONを受け取る。同期(sync)は時間がかかるのでタイムアウトを長めに。
// 2026-11-27 点検：時間切れ・異常終了のとき、内部のコマンド行と標準エラーをそのまま画面に返していた（画面は組を変えるたびに
// /api/combos を呼ぶようになり、押さなくても出得る）。画面には短い理由だけを返し、詳しいことはサーバーの記録に残す。
function pyFail(error, reason, detail) {
  console.error(`[py] ${error}: ${detail}`);
  return Object.assign(new Error(reason), { userFacing: { error, reason } });
}
function py(args, timeout = 60000) {
  return new Promise((ok, ng) => {
    execFile(PYTHON.executable, [API, ...args], { timeout, maxBuffer: 64 * 1024 * 1024 },
      (err, stdout, stderr) => {
        if (stderr) process.stderr.write(stderr);
        if (err && !stdout) {
          if (err.killed || err.signal) return ng(pyFail("timeout", `時間内に計算が終わりませんでした（${Math.round(timeout / 1000)}秒・netkeiba の応答待ちなど）。少し待ってもう一度`, `${args[0]} ${err.signal || ""}`));
          return ng(pyFail("failed", "計算でエラーが出ました（サーバーの記録に詳しく残しています）", `${args.join(" ")} ${String(err.message || err).slice(0, 2000)}`));
        }
        try { ok(JSON.parse(stdout)); } catch (e) { ng(pyFail("failed", "計算の返事を読めませんでした", `${args[0]} bad json: ${stdout.slice(0, 200)}`)); }
      });
  });
}

const json = (res, obj, code = 200, headers = {}) => {
  res.writeHead(code, { "content-type": "application/json; charset=utf-8", ...headers });
  res.end(JSON.stringify(obj));
};

const server = createServer(async (req, res) => {
  const url = new URL(req.url, `http://localhost:${PORT}`);
  const p = url.pathname;
  try {
    if (p === "/api/races") {
      const date = (url.searchParams.get("date") || "").replace(/\D/g, "");
      if (!/^\d{8}$/.test(date)) return json(res, { error: "date=YYYYMMDD が要る" }, 400);
      return json(res, await py(["races", date]));
    }
    if (p === "/api/sync") {
      const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      // 1レース分の出馬表＋全頭の血統取得。頭数×2ページ×1.5秒かかる
      return json(res, await py(["sync", id], 15 * 60 * 1000));
    }
    if (p === "/api/saved") return json(res, await py(["saved"]));
    if (p === "/api/strategy-lock") {
      if (req.method !== "POST") return json(res, { error: "POST で送ってください" }, 405);
      const id = url.searchParams.get("race_id") || "";
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      return json(res, await py(["strategy-lock", id], 120000));
    }
    if (p === "/api/version") {
      // 画面のコードの版（app.js・style.css・index.html の更新時刻）。画面は戻ってきたときにこれを見て、変わっていれば読み込み直す
      const st = await Promise.all(["app.js", "style.css", "index.html"].map((f) => stat(resolve(PUBLIC, f)).then((s) => s.mtimeMs).catch(() => 0)));
      return json(res, { app: String(Math.max(...st)) }, 200, { "cache-control": "no-store" });
    }
    if (p === "/api/win-odds") {
      // 買い目を組む画面のリアルタイムの単勝・人気（2026-11-28）。netkeiba の覚えは /api/combos と同じ20秒（api.py COMBOS_ODDS_TTL）
      const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      return json(res, await py(["winodds", id], 30000), 200, { "cache-control": "no-store" });
    }
    if (p === "/api/combos") {
      // フォーメーション・ボックスの買い目：1組ずつのオッズと市場の的中確率
      const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
      const bet = url.searchParams.get("type") || "";
      const mode = url.searchParams.get("mode") || "form";
      const cols = url.searchParams.get("cols") || "";
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      if (!["1", "2", "3", "4", "5", "6", "7", "8"].includes(bet) || !["form", "box"].includes(mode) || !/^[0-9,|]{0,400}$/.test(cols))
        return json(res, { error: "買い目の指定が不正" }, 400);
      // fresh=1：「オッズを読み直す」。組のオッズの短い覚え（api.py COMBOS_ODDS_TTL）を使わず最新を読む（2026-11-27）
      const fresh = url.searchParams.get("fresh") === "1" ? ["--fresh"] : [];
      return json(res, await py(["combos", id, "--bet", bet, "--mode", mode, "--cols", cols, ...fresh], 60000));
    }
    if (p === "/api/forecasts" || p === "/api/tickets") {
      const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      if (p === "/api/forecasts") return json(res, await py(["forecasts", id]));
      return json(res, await py(["tickets", id, "--marks", url.searchParams.get("marks") || ""], 60000));
    }
    if (p === "/api/scoreboard") {
      // fetch=1 は発走後のレースの結果を netkeiba から取る（1件1.5秒）。既定は保存済みの結果だけ。
      const fetchResults = url.searchParams.get("fetch") === "1";
      return json(res, await py(["scoreboard", ...(fetchResults ? ["--fetch"] : [])], 10 * 60 * 1000));
    }
    if (p === "/api/lock") {
      // 予想の保存はファイルを書くので POST だけ。発走前・主予想ができたレースだけが保存される。
      if (req.method !== "POST") return json(res, { error: "POST で送ってください" }, 405);
      const date = (url.searchParams.get("date") || "").replace(/\D/g, "");
      if (!/^\d{8}$/.test(date)) return json(res, { error: "date=YYYYMMDD が要る" }, 400);
      return json(res, await py(["lock", date], 15 * 60 * 1000));
    }
    if (p === "/api/analyze") {
      const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
      const budget = url.searchParams.get("budget") || "10000";
      const k = url.searchParams.get("k") || "0.10";
      // 馬場の想定。発表前のレースを「稍重なら」で見るための入力で、発表値は上書きしない。
      const baba = url.searchParams.get("baba") || "";
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      if (baba && !["良", "稍重", "重", "不良"].includes(baba)) return json(res, { error: "baba は 良/稍重/重/不良" }, 400);
      return json(res, await py(["analyze", id, "--budget", budget, "--k", k, ...(baba ? ["--baba", baba] : [])], 120000));
    }
    if (p === "/api/ev") {
      const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
      if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400);
      const marks = url.searchParams.get("marks") || "";
      const k = url.searchParams.get("k") || "0.35";
      const budget = url.searchParams.get("budget") || "10000";
      const minEv = url.searchParams.get("min_ev") || "0";
      const types = url.searchParams.get("types") || "1,4,5,6,7,8";  // 複勝は買わない
      const maxPts = url.searchParams.get("max_pts") || "12";
      // 全式別のオッズを取りに行くので時間がかかる（8リクエスト×1.5秒）
      return json(res, await py(["ev", id, "--marks", marks, "--k", k,
                                 "--budget", budget, "--min-ev", minEv, "--types", types,
                                 "--max-pts", maxPts], 180000));
    }
    if (p === "/api/picks") {
      return json(res, { error: "feature_removed", feature: "picks", picks: [], total_stake: 0,
        reason: "自動購入候補・掛け金の提案は廃止しました。" }, 410);
    }
    // 過去の結果：保存済みの結果ページを読むだけ（通信しない）。2026-11-09
    if (p === "/api/past-days") return json(res, await py(["past-days"]));
    if (p === "/api/past-results") {
      const date = (url.searchParams.get("date") || "").replace(/\D/g, "");
      if (!/^\d{8}$/.test(date)) return json(res, { error: "date=YYYYMMDD が要る" }, 400);
      return json(res, await py(["past-results", date]));
    }
    // あなたの収支：「買った」で記録したレースの使った額・払戻・差し引き（通信しない）。2026-11-21
    if (p === "/api/pnl") return json(res, await py(["pnl"], 120000), 200, { "cache-control": "no-store" });
    // スマッピー（JRA の購入用QR）。2026-11-28 ユーザー「買い目を決めた後、スマッピーのQRコードを出力できるようにしてほしい」
    // GET ?race_id= は最後に作ったQR（通信しない）。POST {races:[{race_id,date,lines}], force} で JRA に作らせる（3回送る・購入はしない）。
    // 外へ送るので JSON の POST だけ受ける（他サイトからの JSON の POST はブラウザが事前確認で止める）。行は user-store と同じ決まりで洗う。
    if (p === "/api/smappy") {
      const nostore = { "cache-control": "no-store" };
      if (req.method === "GET") {
        const id = (url.searchParams.get("race_id") || "").replace(/\D/g, "");
        if (!/^\d{12}$/.test(id)) return json(res, { error: "race_id が不正" }, 400, nostore);
        return json(res, await py(["smappy-latest", id]), 200, nostore);
      }
      if (req.method !== "POST") { req.resume(); return json(res, { error: "GET か POST で送ってください" }, 405, nostore); }
      if (!/^application\/json\b/i.test(req.headers["content-type"] || "")) {
        req.resume();
        return json(res, { error: "unsupported_media_type", reason: "content-type は application/json" }, 415, nostore);
      }
      const body = await readBody(req, 256 * 1024);
      if (body === null) return json(res, { error: "too_large", reason: "大きすぎます" }, 413, nostore);
      let data;
      try { data = JSON.parse(body); } catch { return json(res, { error: "bad_json", reason: "JSON として読めません" }, 400, nostore); }
      const races = (plain(data) && Array.isArray(data.races) ? data.races : []).slice(0, 12).map((r) => plain(r) && {
        race_id: String(r.race_id || "").replace(/\D/g, ""), date: String(r.date || "").replace(/\D/g, ""), lines: cleanLines({ lines: r.lines })?.lines || [] });
      if (!races.length || races.some((r) => !r || !/^\d{12}$/.test(r.race_id) || !/^\d{8}$/.test(r.date) || !r.lines.length))
        return json(res, { error: "bad_request", reason: "レース・日付・投票内容が要ります" }, 400, nostore);
      return json(res, await py(["smappy", JSON.stringify({ races, force: data.force === true })], 90000), 200, nostore);
    }
    if (p === "/api/calibrate") return json(res, await py(["calibrate"], 300000));
    if (p === "/api/rules") return json(res, await py(["rules"]));
    if (p === "/api/ledger") return json(res, await py(["ledger"]));
    if (p === "/api/user-store") {
      // あなたの印・シート金額。GET は全部、POST は {"set": {キー: 値か null}} を当てる（null・空の {} は消す）。
      const nostore = { "cache-control": "no-store" };
      if (req.method === "GET") {
        const d = await readStore();
        return json(res, { items: d.items, updated_at: d.updated_at ?? null }, 200, nostore);
      }
      if (req.method !== "POST") { req.resume(); return json(res, { error: "GET か POST で送ってください" }, 405, nostore); }
      // 別のサイトから勝手に書かれないよう JSON の POST だけ受ける（他サイトからの JSON の POST はブラウザが事前確認で止める）
      if (!/^application\/json\b/i.test(req.headers["content-type"] || "")) {
        req.resume();
        return json(res, { error: "unsupported_media_type", reason: "content-type は application/json" }, 415, nostore);
      }
      const body = await readBody(req, STORE_BODY_LIMIT);
      if (body === null) return json(res, { error: "too_large", reason: "1回に送れるのは1MBまで" }, 413, nostore);
      const parsed = parseSet(body);
      if (parsed.error) return json(res, { error: parsed.error, reason: parsed.reason }, parsed.status, nostore);
      return json(res, { ok: true, ...(await updateStore(parsed.entries)) }, 200, nostore);
    }

    // 静的ファイル
    const rel = p === "/" ? "/index.html" : p;
    const file = resolve(PUBLIC, "." + normalize(rel));
    if (!file.startsWith(PUBLIC)) return json(res, { error: "forbidden" }, 403);
    const body = await readFile(file);
    // 毎回新しいかを確かめさせる（2026-11-28：直した画面が iPhone・ブラウザで古いまま出ることがあった）
    res.writeHead(200, { "content-type": MIME[extname(file)] || "application/octet-stream", "cache-control": "no-cache" });
    res.end(body);
  } catch (e) {
    if (e.code === "ENOENT") return json(res, { error: "not found", path: p }, 404);
    if (e.userFacing) return json(res, e.userFacing, 500);   // Python の時間切れ・異常終了は短い理由だけ（pyFail）
    console.error(e);
    json(res, { error: String(e.message || e) }, 500);
  }
});

// iPhone から引ける名前（Bonjour のローカルホスト名）。os.hostname() は別の名前を返すことがある
// （2026-11-21 このMacでは hostname()＝MacBookPro、Bonjour＝〇〇noMacBook-Pro）。
function bonjourName() {
  try {
    const n = execFileSync("/usr/sbin/scutil", ["--get", "LocalHostName"], { encoding: "utf8", timeout: 2000 }).trim();
    if (n) return n;
  } catch { /* macOS 以外・取れないときは下へ */ }
  return hostname().replace(/\.local$/, "");
}

server.listen(PORT, HOST, () => {
  const any = HOST === "0.0.0.0" || HOST === "::";
  console.log(`血統エンジン  http://${any ? "127.0.0.1" : HOST.includes(":") ? `[${HOST}]` : HOST}:${PORT}`);
  if (any) {
    // 同じWi-Fiの iPhone から開くアドレス
    const ips = Object.values(networkInterfaces()).flat().filter((x) => x && x.family === "IPv4" && !x.internal).map((x) => `http://${x.address}:${PORT}`);
    console.log(`  LAN からも開けます（HOST=${HOST}）：http://${bonjourName()}.local:${PORT}${ips.length ? "・" + ips.join("・") : ""}`);
  }
  console.log(`  計算=Python ${PYTHON.version} (${PYTHON.executable})  画面=Node ${process.version}`);
  console.log(`  あなたの印・シート金額の保存先 ${STORE}`);
});
