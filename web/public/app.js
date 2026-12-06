// 馬柱ビュー。数字はPython側が出したものを並べるだけ。
const $ = (s, r = document) => r.querySelector(s);
const el = (t, a = {}, ...kids) => {
  const n = document.createElement(t);
  for (const [k, v] of Object.entries(a)) {
    if (k === "class") n.className = v;
    else if (k === "text") n.textContent = v;
    else if (k === "html") n.innerHTML = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v != null) n.setAttribute(k, v);
  }
  for (const c of kids.flat()) if (c != null) n.append(c);
  return n;
};
const S = { date: "", races: [], cur: null, data: null, sort: "umaban", tab: "card",
  view: "race", forecasts: null, form: null, lockNote: "", strategyNote: "" };
const MARKS = ["◎", "○", "▲", "△", "☆", "✓", "消"];
let selectionVersion = 0, racesVersion = 0;
const horseKey = (h) => h.horse_id || h.key;
const mkKey = (id) => `marks:${id}`;
// **印は horse_id で持つ。** 枠順未確定のレースは馬番が空文字なので、
// 馬番をキーにすると全馬が同じキーに潰れ、1頭に付けた印が全馬に付いてしまう。
const getMarks = (id) => {
  const marks = usRead(mkKey(id));
  if (!marks || typeof marks !== "object" || Array.isArray(marks)) return {};
  return Object.fromEntries(Object.entries(marks).filter(([, mark]) => MARKS.includes(mark)));
};
const setMark = (id, key, mk) => {
  const m = getMarks(id);
  if (!mk) delete m[key]; else m[key] = mk;
  usWrite(mkKey(id), m);
};

/* ---------------------------------------------------------------- あなたの印・シート金額の保存先（2026-11-21） */
// iPhoneアプリ（WKWebView）はブラウザと保存領域が別なので、印（marks:<race_id>）とシート金額（sheet:<race_id>）は
// Mac のファイル（サーバーの data/user_store.json。/api/user-store）に置き、ブラウザ・iPhone・Claude が同じものを見る。
// このブラウザの localStorage は控え（Mac に届かないときの予備）。Mac から読めないとき（古いサーバー・つながらない）は
// 今までどおり localStorage だけで動く。画面の好み（formType・form: など）は移さない。
// bought:<race_id> は「買った」の記録（収支に使う。2026-11-21）。{at, date, label, bets: {"馬連:3-13": 口数}}
// lines:<race_id> は投票内容の行（2026-11-22）。{lines:[{t,m,c|k,ap,mu,u,o}]}。組ごとの口数は sheet: に行から作る
const US_KEY = /^(marks|sheet|bought|lines):\d{12}$/;
const BET_ID = /^(単勝|複勝|枠連|馬連|ワイド|馬単|三連複|三連単):\d{1,2}(-\d{1,2}){0,2}$/;
const US_FLAG = "userstore-migrated-v1", US_PENDING = "userstore-pending-v1";
// on＝Mac から読めた（items が正）／pending＝まだ Mac に届いていない変更（null は消す）／gen＝届いた POST の回数
const US = { on: false, started: false, items: {}, pending: {}, loading: null, timer: null, posting: false, gen: 0 };
// 中身の比べ方：キーの順を問わない。空の {} と「無い」は同じ。
const usCanon = (v) => (v && typeof v === "object" && !Array.isArray(v) && Object.keys(v).length
  ? JSON.stringify(Object.keys(v).sort().map((k) => [k, v[k]])) : "");
const usLsGet = (k) => { try { return localStorage.getItem(k); } catch { return null; } };
const usMigrated = () => !!usLsGet(US_FLAG);

// 読むのは同期のまま（getMarks・getSheet は描画の途中で何度も呼ぶ）。Mac から読めていればその写し、なければ localStorage。
function usRead(key) {
  if (US.on && US_KEY.test(key)) return US.items[key] ? { ...US.items[key] } : null;
  try { return JSON.parse(usLsGet(key) || "null"); } catch { return null; }
}

// サーバーと同じ決まりで中身を整える：印は MARKS の文字だけ、シートは0以上の数だけ。空なら null（＝消す）。
function usClean(key, v) {
  if (!v || typeof v !== "object" || Array.isArray(v)) return null;
  if (key.startsWith("lines:")) return kbCleanLines(v);   // 投票内容の行（サーバーの cleanLines と同じ決まり）
  if (key.startsWith("bought:")) {
    // 「買った」の記録：買い目は1〜99999口の整数だけ。買い目が空なら null（記録を消す）
    const bets = v.bets && typeof v.bets === "object" && !Array.isArray(v.bets)
      ? Object.fromEntries(Object.entries(v.bets).filter(([k, x]) => BET_ID.test(k) && Number.isInteger(x) && x > 0 && x <= 99999)) : {};
    if (!Object.keys(bets).length) return null;
    const text = (x, max) => (typeof x === "string" ? x.slice(0, max) : "");
    const date = text(v.date, 10);
    return { at: text(v.at, 40), date: /^\d{4}-\d{2}-\d{2}$/.test(date) ? date : "", label: text(v.label, 80), bets };
  }
  const marks = key.startsWith("marks:");
  const out = Object.fromEntries(Object.entries(v).filter(([, x]) =>
    marks ? MARKS.includes(x) : typeof x === "number" && Number.isFinite(x) && x >= 0));
  return Object.keys(out).length ? out : null;
}

// 印・シート金額を書くのはここだけ（setMark・レースを開いたときの書き直し・予想の印を写す・setSheet）。
function usWrite(key, value) {
  const obj = value && typeof value === "object" && !Array.isArray(value) ? value : {};
  if (!US.on || !US_KEY.test(key)) {
    // Mac から読めていない間は今までどおりこのブラウザだけに保存する。前に Mac とつないだブラウザなら、
    // 変えた分を覚えておき、次につながったときに送る（次の起動で Mac の中身に上書きされて消えないように）。
    const before = usCanon(usRead(key));
    try { localStorage.setItem(key, JSON.stringify(obj)); } catch { /* 保存できなくても表示は続ける */ }
    if (US_KEY.test(key) && usMigrated() && before !== usCanon(obj)) {
      usQueue(key, usClean(key, obj));
      usNote(true);
      if (US.started) usLoad();
    }
    return;
  }
  const next = usClean(key, obj);
  if (usCanon(next) === usCanon(US.items[key])) return;   // 変わっていなければ送らない（レースを開くたびの書き直しなど）
  if (next) US.items[key] = next; else delete US.items[key];
  usCache(key, next);
  usQueue(key, next);
  usSchedule();
}

// このブラウザの控え（localStorage）。Mac に無いキーは消す。
function usCache(key, value) {
  try {
    if (value) localStorage.setItem(key, JSON.stringify(value));
    else if (typeof localStorage.removeItem === "function") localStorage.removeItem(key);
    else localStorage.setItem(key, "{}");
  } catch { /* 控えが書けなくても Mac には送る */ }
}

// まだ Mac に届いていない変更。ページを閉じても残るよう localStorage にも置く（次の起動で先に送る）。
function usQueue(key, value) {
  US.pending[key] = value || null;
  usSavePending();
}
function usSavePending() {
  try {
    if (Object.keys(US.pending).length) localStorage.setItem(US_PENDING, JSON.stringify(US.pending));
    else if (typeof localStorage.removeItem === "function") localStorage.removeItem(US_PENDING);
    else if (usLsGet(US_PENDING) != null) localStorage.setItem(US_PENDING, "{}");
  } catch { /* 書けなくても画面の中では持っている */ }
}
function usLoadPending() {
  try {
    const p = JSON.parse(usLsGet(US_PENDING) || "{}");
    if (p && typeof p === "object" && !Array.isArray(p))
      for (const [k, v] of Object.entries(p)) if (US_KEY.test(k) && !(k in US.pending)) US.pending[k] = usClean(k, v);
  } catch { /* 読めなければ無いものとする */ }
}

function usLsKeys() {
  const keys = [];
  try {
    for (let i = 0; i < localStorage.length; i++) { const k = localStorage.key(i); if (US_KEY.test(k || "")) keys.push(k); }
  } catch { /* 数えられなければ無いものとする */ }
  return keys;
}

// Mac のファイルを読む（最初の loadRaces と、画面に戻ったとき）。3秒で読めなければ localStorage だけで続ける。
// 読んでいる間に自分の POST が届いたら、その前の中身かもしれないので読み直す（1回まで）。
function usLoad() {
  if (US.loading) return US.loading;
  US.started = true;
  US.loading = (async () => {
    let ok = false;
    try {
      for (let tries = 0; tries < 2 && !ok; tries++) {
        const gen = US.gen;
        const ac = typeof AbortController === "function" ? new AbortController() : null;
        const timer = ac && typeof setTimeout === "function" ? setTimeout(() => ac.abort(), 3000) : null;
        let r, j;
        try {
          r = await fetch("/api/user-store", { cache: "no-store", signal: ac ? ac.signal : undefined });
          j = await r.json();
        } finally { if (timer != null) clearTimeout(timer); }
        if (!r || r.ok !== true || !j || !j.items || typeof j.items !== "object" || Array.isArray(j.items)) break;
        if (gen !== US.gen) continue;
        usAttach(j.items);
        ok = true;
      }
    } catch { /* 古いサーバー・つながらない：localStorage だけで続ける */ }
    US.loading = null;
    return ok;
  })();
  return US.loading;
}

// 読めた中身を正にする：Mac の中身＋まだ届いていない変更。初めてのブラウザは1回だけ移す。控えをそろえ、残りを送る。
function usAttach(serverItems) {
  const cur = S.view === "race" && S.data ? S.data.race_id : "";
  const before = cur ? usCanon(usRead(mkKey(cur))) + "|" + usCanon(usRead(sheetKey(cur))) : "";
  const server = {};
  for (const [k, v] of Object.entries(serverItems)) if (US_KEY.test(k)) { const c = usClean(k, v); if (c) server[k] = c; }
  usLoadPending();
  if (!usMigrated()) usMigrate(server);
  const items = { ...server };
  for (const [k, v] of Object.entries(US.pending)) { if (v) items[k] = v; else delete items[k]; }
  US.items = items; US.on = true;
  usSyncDown();
  if (Object.keys(US.pending).length) usFlush(); else usNote(false);
  // ほかの画面（iPhone など）で今のレースの印・金額が変わっていたら描き直す
  if (cur && S.view === "race" && S.data?.race_id === cur &&
      usCanon(usRead(mkKey(cur))) + "|" + usCanon(usRead(sheetKey(cur))) !== before) render();
}

// ブラウザごとに1回だけ：このブラウザに前からある印・シート金額のうち、Mac のファイルに無いキーだけを送る。
// 同じキーが Mac にあれば Mac の方を残す。済んだら印を付け、以後は Mac の中身でこのブラウザの控えを上書きする。
function usMigrate(server) {
  for (const k of usLsKeys()) {
    if (k in server || k in US.pending) continue;
    let v = null;
    try { v = usClean(k, JSON.parse(usLsGet(k) || "null")); } catch { v = null; }
    if (v) US.pending[k] = v;
  }
  usSavePending();
  try { localStorage.setItem(US_FLAG, new Date().toISOString()); } catch { /* 付けられなければ次の起動でもう一度確かめる */ }
}

// このブラウザの控えを Mac の中身にそろえる（Mac で消した印が古い控えから戻らないように）。ほかのキーは触らない。
function usSyncDown() {
  for (const k of usLsKeys()) if (!US.items[k]) usCache(k, null);
  for (const [k, v] of Object.entries(US.items)) if (usLsGet(k) !== JSON.stringify(v)) usCache(k, v);
}

// 0.3秒まとめてから1回の POST で送る（印を続けて付けても1回）。
function usSchedule() {
  if (typeof setTimeout !== "function") { usFlush(); return; }
  if (US.timer != null) clearTimeout(US.timer);
  US.timer = setTimeout(usFlush, 300);
}

// 届いていない変更を送る（1回500キー・約0.9MBまで）。失敗したら持ったまま、次の書き込みか画面に戻ったときに送り直す。
async function usFlush() {
  if (US.timer != null && typeof clearTimeout === "function") clearTimeout(US.timer);
  US.timer = null;
  if (!US.on || US.posting) return;
  US.posting = true;
  try {
    for (let round = 0; round < 50; round++) {
      const keys = Object.keys(US.pending);
      if (!keys.length) { usNote(false); break; }
      const set = {};
      let n = 0, size = 0;
      for (const k of keys) {
        const add = k.length + JSON.stringify(US.pending[k]).length + 8;
        if (n && (n >= 500 || size + add > 900000)) break;
        set[k] = US.pending[k]; n++; size += add;
      }
      // 10秒で打ち切る（iPhone で Wi-Fi が途中で切れると応答が来ないまま止まり、posting が戻らず以後の印が送られなくなる）。
      // 打ち切ったあとに届いていても、同じ中身をもう一度送るだけ（上書きなので害はない）。2026-11-21
      const ac = typeof AbortController === "function" ? new AbortController() : null;
      const tm = ac && typeof setTimeout === "function" ? setTimeout(() => ac.abort(), 10000) : null;
      let r, j;
      try {
        r = await fetch("/api/user-store", { method: "POST", cache: "no-store", signal: ac ? ac.signal : undefined,
          headers: { "content-type": "application/json" }, body: JSON.stringify({ set }) });
        j = await r.json();
      } finally { if (tm != null && typeof clearTimeout === "function") clearTimeout(tm); }
      if (!r.ok || !j || j.ok !== true) throw new Error((j && (j.reason || j.error)) || String(r.status));
      US.gen++;
      // 送っている間にまた変わったキーは残す（次の回で送る）
      for (const [k, v] of Object.entries(set)) if (k in US.pending && usCanon(US.pending[k]) === usCanon(v)) delete US.pending[k];
      usSavePending();
    }
  } catch {
    usNote(true);
  } finally {
    US.posting = false;
  }
}

// 画面に戻ったとき：Mac のファイルを読み直す（iPhone で付けた印をこちらにも）。届いていない分もそこで送る。
function usVisible() { if (US.started) usLoad(); }
// 画面を離れるとき：待たずにすぐ送る（iPhone は裏に回ると止まることがある）。
function usHidden() { if (US.on && Object.keys(US.pending).length) usFlush(); }

// Mac に保存できなかったときだけ、画面の隅に小さく出す（押す操作のじゃまをしない）。
function usNote(failed) {
  const n = $("#usnote");
  if (!n) return;
  n.hidden = !failed;
  n.textContent = failed ? "印・金額をMacに保存できていません。この端末には残しています（次の操作か、画面に戻ったときに送り直します）" : "";
}

async function api(p) {
  const r = await fetch(p, { cache: "no-store" });
  const j = await r.json();
  if (j.error && !j.horses && j.error !== "not_synced") throw new Error(j.reason || j.error);
  return j;
}

// 格の高い順。開催日を開いたとき、取得済みの中でいちばん格の高いレースを最初に見せる。
const GRADE_RANK = { GI: 7, JpnI: 7, GII: 6, GIII: 5, L: 4, OP: 4, "3勝": 3, "2勝": 2, "1勝": 1 };
const gradeRank = (r) => GRADE_RANK[(r.grade || "").replace("特別", "")] || 0;
function pickInitial(races, requested) {
  const asked = races.find((r) => r.race_id === requested);
  if (asked) return asked;
  const best = (list) => [...list].sort((a, b) => gradeRank(b) - gradeRank(a))[0];
  return best(races.filter((r) => r.synced)) || best(races);
}

// ISO時刻をJSTの「2026/10/21 15:33」に。取得時刻はUTCで保存されている。
function fmtTime(iso) {
  const t = new Date(iso);
  if (!iso || Number.isNaN(t.getTime())) return iso || "不明";
  const parts = new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit",
    day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false }).formatToParts(t);
  const get = (k) => parts.find((p) => p.type === k)?.value || "";
  return `${get("year")}/${get("month")}/${get("day")} ${get("hour")}:${get("minute")}`;
}

// 表の見出し。数値の列は数字と同じく右寄せにしないと、1列ずれて読める。
const thead = (labels, numeric = []) => el("thead", {}, el("tr", {},
  labels.map((text, i) => el("th", { class: numeric.includes(i) ? "n" : "", text }))));

const ymd = (s) => `${s.slice(0, 4)}/${Number(s.slice(4, 6))}/${Number(s.slice(6, 8))}`;
function weekendDates(from) {
  // 開催日の目安として、指定日以降の土日を2日分。祝日開催は一覧の取得で確認する。
  const d = new Date(Date.UTC(+from.slice(0, 4), +from.slice(4, 6) - 1, +from.slice(6, 8)));
  const out = [];
  for (let i = 1; i <= 7 && out.length < 2; i++) {
    const x = new Date(d.getTime() + i * 86400000);
    if (x.getUTCDay() === 6 || x.getUTCDay() === 0)
      out.push(`${x.getUTCFullYear()}${String(x.getUTCMonth() + 1).padStart(2, "0")}${String(x.getUTCDate()).padStart(2, "0")}`);
  }
  return out;
}

/* ---------------------------------------------------------------- 開催日の選択 */
// 開催日は一覧から選ぶ（手入力しない）。並べるのは次の開催の土日（今日が土日なら今日から）と、その間の取得済みの日だけ。
// 過去の日は開かない。出馬表と結果は答え合わせ・検証のデータとして残してあり、画面には出さない
// （2026-11-01「過去のレース結果いらない」、11-02「過去のraceデータ…いらない」「7日と8日以外は…消してもいい」）。
// 一覧にない日（祝日の開催）は「カレンダーで選ぶ」から。カレンダーも今日より前は選べない。
// 過去の日の着順・払戻は、見出しの「過去の結果」の別の画面で見る（2026-11-09、showPast）。
const WEEKDAYS = "日月火水木金土";
const VENUE_ORDER = ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"];
const PICK = "pick";
let savedDays = new Map(), shownDay = "", daysSig = "";
const utcDay = (s) => new Date(Date.UTC(+s.slice(0, 4), +s.slice(4, 6) - 1, +s.slice(6, 8)));
const ymdOf = (x) => `${x.getUTCFullYear()}${String(x.getUTCMonth() + 1).padStart(2, "0")}${String(x.getUTCDate()).padStart(2, "0")}`;
const venueRank = (v) => { const i = VENUE_ORDER.indexOf(v); return i < 0 ? 99 : i; };

function todayJst() {
  const parts = new Intl.DateTimeFormat("en", { timeZone: "Asia/Tokyo", year: "numeric", month: "2-digit", day: "2-digit" }).formatToParts(new Date());
  const get = (k) => parts.find((p) => p.type === k).value;
  return get("year") + get("month") + get("day");
}

// 次の開催の土日（今日が土曜なら今日と明日、日曜なら今日だけ）。出馬表は木〜金に出る。
function comingRaceDays(from) {
  const d = utcDay(from), out = [];
  for (let i = 0; i < 7; i++) {
    const x = new Date(d.getTime() + i * 86400000);
    if (x.getUTCDay() === 6 || x.getUTCDay() === 0) out.push(ymdOf(x));
    if (x.getUTCDay() === 0) break;
  }
  return out;
}

function dayLabel(day, today) {
  const x = utcDay(day);
  const md = `${x.getUTCMonth() + 1}/${x.getUTCDate()}（${WEEKDAYS[x.getUTCDay()]}）`;
  const info = savedDays.get(day);
  return [day.slice(0, 4) === today.slice(0, 4) ? md : `${day.slice(0, 4)}/${md}`,
    day === today ? "今日" : "",
    info ? `${info.venues.join("・")} ${info.n}R` : day >= today ? "未取得" : ""].filter(Boolean).join(" ");
}

function renderDays(selected) {
  const today = todayJst(), coming = comingRaceDays(today);
  // 取得済みの日は次の開催の翌日（祝日の月曜開催）まで。カレンダーで選んだ先の日はその日だけ足す。
  const end = ymdOf(new Date(utcDay(coming.at(-1)).getTime() + 86400000));
  const days = [...new Set([...savedDays.keys(), ...coming, selected])]
    .filter((d) => /^\d{8}$/.test(d || "") && d >= today && (d <= end || d === selected)).sort();
  const opts = days.map((d) => [d, dayLabel(d, today)]);
  const sig = JSON.stringify(opts);
  // 中身が同じなら作り直さない（開いている一覧が閉じないように）
  if (sig !== daysSig) {
    daysSig = sig;
    $("#date").replaceChildren(...opts.map(([value, text]) => el("option", { value, text })),
      el("option", { value: PICK, text: "カレンダーで選ぶ…" }));
  }
  shownDay = selected; S.days = days;
  $("#date").value = selected;
  const i = days.indexOf(selected);
  $("#prevday").disabled = i <= 0;
  $("#nextday").disabled = i < 0 || i >= days.length - 1;
  const iso = (s) => `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`;
  $("#pickday").min = iso(today);
  $("#pickday").value = iso(selected);
}

// 取得済みの日（レース数・競馬場）を読み直す。取れなくても、これからの土日は選べる。
async function refreshDays() {
  try {
    const days = new Map();
    for (const r of (await api("/api/saved")).races || []) {
      if (!/^\d{8}$/.test(r.date || "")) continue;
      const x = days.get(r.date) || days.set(r.date, { n: 0, venues: [] }).get(r.date);
      x.n++;
      if (r.venue && !x.venues.includes(r.venue)) x.venues.push(r.venue);
    }
    for (const x of days.values()) x.venues.sort((a, b) => venueRank(a) - venueRank(b));
    savedDays = days;
  } catch { return; }
  const cur = $("#date").value;
  renderDays(/^\d{8}$/.test(cur) ? cur : shownDay || todayJst());
}

function openDay(day, raceId) {
  if (day < todayJst()) { day = todayJst(); raceId = null; }   // 過去の日は開かない
  renderDays(day);
  if (typeof history !== "undefined" && typeof location !== "undefined")
    history.replaceState(null, "", `?date=${day}${raceId ? `&race_id=${raceId}` : ""}`);
  loadRaces();
}

function stepDay(step) {
  const days = S.days || [];
  const next = days[days.indexOf(shownDay) + step];
  if (next) openDay(next);
}

function onDayChange() {
  const v = $("#date").value;
  if (v !== PICK) return openDay(v);
  // カレンダーを出す。選ぶまでは今の日付のまま。
  $("#date").value = shownDay;
  const pick = $("#pickday");
  pick.hidden = false;
  try { pick.focus(); pick.showPicker(); } catch { /* 出せないブラウザは欄をクリックして選ぶ */ }
}

function onPickDay() {
  const d = $("#pickday").value.replace(/\D/g, "");
  if (!/^\d{8}$/.test(d)) return;
  $("#pickday").hidden = true;
  openDay(d);
}

async function noRaces(date) {
  const goto = (day, raceId) => openDay(day, raceId);
  const box = el("div", { class: "noraces" },
    el("p", { class: "empty", text: `${ymd(date)} はJRAの開催がありません。` }),
    el("div", { class: "bar center" }, weekendDates(date).map((day) =>
      el("button", { class: "btn", onclick: () => goto(day), text: `${ymd(day)} を開く` }))));
  $("#main").replaceChildren(box);
  try {
    // 過去の日のレースは出さない（開催日の一覧と同じ）
    const today = todayJst();
    const saved = ((await api("/api/saved")).races || []).filter((r) => r.date >= today);
    if (!saved.length || S.date !== date || S.races.length) return;
    const byDay = new Map();
    for (const r of saved) (byDay.get(r.date) || byDay.set(r.date, []).get(r.date)).push(r);
    const list = el("div", { class: "saved" }, el("h3", { text: "取得済みのレース" }));
    // メインレース（11R）を先頭に、あとは番号の大きい順（特別戦が後半に多い）。
    const order = (r) => { const n = Number.parseInt(r.R, 10); return n === 11 ? -100 : -n; };
    for (const [day, unsorted] of [...byDay].slice(0, 6)) {
      const races = [...unsorted].sort((a, b) => order(a) - order(b));
      list.append(el("div", { class: "saved-day" }, el("span", { class: "meta", text: ymd(day) }),
        races.slice(0, 6).map((r) => el("button", { class: "btn", onclick: () => goto(day, r.race_id),
          text: `${r.venue}${Number.parseInt(r.R, 10)}R ${r.name}` })),
        races.length > 6 ? el("span", { class: "meta", text: `ほか${races.length - 6}レース` }) : null));
    }
    box.append(list);
  } catch { /* 一覧が取れなくても開催なしの案内は出ている */ }
}

/* ---------------------------------------------------------------- レース選択 */
let listRefreshVersion = 0;
// 取得中に追加されたレースも一覧へ出す。選択中の馬・印・馬券の組み方は保持する。
async function refreshRaceList() {
  const date = S.date, version = racesVersion;
  if (!date || date !== $("#date").value) return;
  const refresh = ++listRefreshVersion;
  const button = $("#refresh-races");
  button.disabled = true; button.textContent = "一覧を更新中…";
  try {
    const j = await api(`/api/races?date=${date}`);
    if (refresh !== listRefreshVersion || version !== racesVersion || date !== S.date) return;
    S.races = j.races;
    renderTabs();
    await refreshDays();
    if (refresh === listRefreshVersion) button.textContent = "一覧を更新";
  } catch {
    if (refresh === listRefreshVersion) button.textContent = "一覧の更新を再試行";
  } finally {
    if (refresh === listRefreshVersion) {
      button.disabled = false;
      if (version !== racesVersion) button.textContent = "一覧を更新";
    }
  }
}

async function loadRaces() {
  const version = ++racesVersion;
  ++selectionVersion;
  // 印・シート金額を Mac のファイルから読み始める（最初の1回。印を読む select() はこれを待つ）
  if (!US.started) usLoad();
  appVersionInit();   // 画面のコードの版を覚える（最初の1回。開いただけでは通信しない決まりのため、ここで）
  S.cur = null; S.data = null; S.form = null; S.view = "race"; S.lockNote = ""; S.strategyNote = "";
  const date = $("#date").value.replace(/\D/g, "");
  refreshDays();
  $("#venues").replaceChildren();
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }), " 読み込み中"));
  try {
    const j = await api(`/api/races?date=${date}`);
    if (version !== racesVersion) return;
    S.date = date; S.races = j.races;
    renderTabs();
    // 平日の今日で開催がなければ次の開催日を開く（祝日の開催はそのまま出る）
    const coming = comingRaceDays(todayJst());
    if (!j.races.length && date === todayJst() && !coming.includes(date)) return openDay(coming[0]);
    if (!j.races.length) return noRaces(date);
    const requested = typeof location !== "undefined" ? new URLSearchParams(location.search).get("race_id") : null;
    const first = pickInitial(j.races, requested);
    if (first) select(first.race_id);
  } catch (e) {
    if (version !== racesVersion) return;
    $("#main").replaceChildren(el("p", { class: "empty", text: "取得できない: " + e.message }));
  }
}

// 発走から3分たったレース。タブに「済」を付け、開くと結果（着順・払戻）を出す（2026-11-01 ユーザー指示）。
function raceDone(r, now = Date.now()) {
  const t = /^(\d{1,2}):(\d{2})$/.exec(r.time || ""), d = S.date || "";
  if (!t || !/^\d{8}$/.test(d)) return false;
  return now >= Date.UTC(+d.slice(0, 4), +d.slice(4, 6) - 1, +d.slice(6, 8), +t[1] - 9, +t[2] + 3);
}

// 上に貼り付く部分（見出し・レースのタブ）の高さを CSS の --hh・--vh に入れる（2026-11-27 点検）。iPhone の幅では見出しが
// 2段（約85px）になるのに、タブを45pxの位置に貼り付けていて、タブの上40pxが見出しに隠れていた。投票内容の枠もその下に貼り付ける。
function stickyVars() {
  const root = document.documentElement, hd = $("header"), vn = $("#venues");
  if (!root?.style?.setProperty) return;   // 画面テストの仮の窓
  if (hd && Number.isFinite(hd.offsetHeight)) root.style.setProperty("--hh", `${hd.offsetHeight}px`);
  if (vn && Number.isFinite(vn.offsetHeight)) root.style.setProperty("--vh", `${vn.offsetHeight}px`);
}
function renderTabs() {
  renderTabsBody();
  stickyVars();
}
function renderTabsBody() {
  const box = $("#venues");
  box.replaceChildren();
  if (S.view === "past" || S.view === "pnl") return;   // 過去の結果・収支の画面はレースのタブを使わない
  const byV = new Map();
  for (const r of S.races) {
    const v = r.kaisai.replace(/^\d+回|\d+日目/g, "");
    if (!byV.has(v)) byV.set(v, []);
    byV.get(v).push(r);
  }
  for (const [v, list] of byV) {
    box.append(el("div", { class: "venue" },
      el("div", { class: "vn", text: v }),
      el("div", { class: "rs" }, list.map((r) => {
        const done = raceDone(r);
        return el("button", {
          class: "rbtn" + (r.synced ? " synced" : "") + (done ? " done" : ""), "aria-current": String(S.view !== "score" && S.cur === r.race_id),
          title: `${r.name}${r.synced ? "（取得済み）" : "（未取得）"}${done ? "・発走済み（開くと結果）" : ""}`, onclick: () => select(r.race_id),
        },
          el("span", { text: r.R.replace("R", "") }),
          r.grade || done ? el("span", { class: "gg" }, r.grade ? r.grade.replace("特別", "") : null,
            done ? el("i", { class: "dn", text: r.grade ? " 済" : "済" }) : null) : null);
      }))));
  }
}

/* ---------------------------------------------------------------- 本体 */
async function select(id) {
  const version = ++selectionVersion;
  S.data = null; S.view = "race"; S.strategyNote = "";
  // 同じレースの「出馬表・オッズを更新」では組んだ形を残す（オッズが変わるので結果だけ消す）
  S.form = S.form?.race_id === id ? Object.assign(S.form, { result: null }) : null;
  if (S.forecasts?.race_id !== id) S.forecasts = null;
  S.cur = id; renderTabs();
  const meta = S.races.find((x) => x.race_id === id) || {};
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }), " 読み込み中"));
  try {
    const d = await api(`/api/analyze?race_id=${id}`);
    if (version !== selectionVersion) return;
    if (d.error === "not_synced") return needSync(meta);
    // 印は Mac のファイルを読み終えてから読む（起動直後だけ。最長3秒）
    if (US.loading && !US.on) { await US.loading; if (version !== selectionVersion) return; }
    const old = getMarks(id), marks = {};
    for (const h of d.horses) {
      const mk = old[horseKey(h)] || old[h.key];
      if (mk) marks[horseKey(h)] = mk;
    }
    usWrite(mkKey(id), marks);   // 中身が同じなら Mac には送らない
    S.data = d; render();
    await loadForecasts(id, version);
  } catch (e) {
    if (version !== selectionVersion) return;
    $("#main").replaceChildren(el("p", { class: "empty", text: "失敗: " + e.message }));
  }
}

async function syncRace(id, button) {
  button.disabled = true;
  button.replaceChildren(el("span", { class: "spin" }), " 取得中…");
  try {
    await api(`/api/sync?race_id=${id}`);
    refreshDays();
    if (S.cur === id) await select(id);
  } catch (e) { button.disabled = false; button.textContent = "失敗: " + e.message; }
}

function needSync(meta) {
  const id = S.cur;
  $("#main").replaceChildren(
    el("div", { class: "rhead" }, el("h2", { text: meta.name || "" }),
      el("span", { class: "cond", text: `${meta.dist || ""} ${meta.count || ""}` })),
    el("p", { class: "note", text: "出馬表を取得し、各馬のプロフィール・近走・5代血統を競馬ラボから取り込みます。初回は1頭あたり約3秒かかります。" }),
    el("div", { class: "bar" }, el("button", {
      class: "btn on",
      onclick: (ev) => syncRace(id, ev.currentTarget),
    }, "このレースを取得")));
}

const fmtOdds = (o) => (o == null ? "—" : o < 10 ? o.toFixed(1) : String(Math.round(o * 10) / 10));

function referencePanel(notes) {
  const panel = el("section", { class: "reference-panel" }, el("h3", { text: "このレースの参考資料" }));
  for (const warning of notes.warnings || []) panel.append(el("p", { class: "meta",
    text: typeof warning === "string" ? warning : [warning.rule_file, warning.reason].filter(Boolean).join("：") }));
  for (const ref of notes.references || []) {
    const item = el("details", { class: "knowledge" }, el("summary", { text: bookPlain(ref.title || ref.source_id) }));
    const source = [ref.source_kind, ref.historical_year ? `${ref.historical_year}年の資料` : null, ref.source_loc].filter(Boolean);
    if (source.length) item.append(el("p", { class: "meta", text: source.join(" ／ ") }));
    if (ref.caveat) item.append(el("p", { class: "meta", text: bookPlain(ref.caveat) }));
    item.append(el("p", { class: "meta", text: ref.author
      ? `過去の結果から数えた傾向です（作成：${ref.author}）。主予想の確率・参考評価の点数には加えていません。`
      : "提供資料の仮説です。主予想の確率・参考評価の点数には加えていません。" }));
    for (const claim of ref.items || []) {
      const rule = el("div", { class: "reference-claim" }, el("p", { text: bookPlain(claim.claim) }));
      if (claim.checked) rule.append(el("p", { class: "meta", text: "資料のあと：" + claim.checked }));
      if (claim.missing?.length) rule.append(el("p", { class: "meta", text: "判定に必要：" +
        (Array.isArray(claim.missing) ? claim.missing.join(" ／ ") : claim.missing) }));
      if (claim.source_loc) rule.append(el("p", { class: "meta", text: claim.source_loc }));
      item.append(rule);
    }
    if (ref.original_text) item.append(el("details", {}, el("summary", { text: ref.author ? "集計の全文" : "提供資料の全文" }),
      el("pre", { class: "source-text", text: bookPlain(ref.original_text) })));
    panel.append(item);
  }
  return panel;
}

/* ---------------------------------------------------------------- 保存した手動予想（plans/） */
async function loadForecasts(id, version) {
  try {
    const f = await api(`/api/forecasts?race_id=${id}`);
    if (version !== selectionVersion) return;
    S.forecasts = f;
    if (S.data?.race_id === id && S.view !== "score") render();
  } catch { /* 手動予想が読めなくても出馬表は表示する */ }
}

function applyForecast(raceId, marks) {
  const m = {};
  for (const x of marks) if (MARKS.includes(x.mark)) m[x.horse_id] = x.mark;
  // ユーザー指定の除外は「消」にする（買い目の候補から外れる）。印は上書きしない。
  for (const x of S.forecasts?.axis?.excluded || [])
    if (S.data?.horses.some((h) => h.horse_id === x.horse_id) && !m[x.horse_id]) m[x.horse_id] = "消";
  usWrite(mkKey(raceId), m);
  render();
}

function forecastPanel(f, d) {
  if (!f || f.race_id !== d.race_id || (!f.forecasts?.length && !f.axis)) return null;
  const byId = new Map(d.horses.map((h) => [h.horse_id, h]));
  const panel = el("details", { class: "reference-panel" },
    el("summary", { text: `保存した予想の全版（${f.forecasts.length}件）` }));
  if (f.axis) panel.append(el("p", { class: "meta", text: `ユーザー指定：軸 ${f.axis.axis?.name || "—"}` +
    (f.axis.interpretation ? `（${f.axis.interpretation}）` : "") +
    (f.axis.excluded?.length ? `／除外 ${f.axis.excluded.map((x) => x.name).join("・")}` : "") }));
  f.forecasts.forEach((x, i) => {
    const box = el("details", { class: "knowledge", open: i === 0 ? "" : null },
      el("summary", { text: `${fmtTime(x.created_at)}${x.assumed_going ? `　${x.assumed_going}想定` : ""}　` +
        x.marks.map((m) => m.mark + m.name + (byId.has(m.horse_id) ? "" : "（出走せず）")).join(" ") }));
    if (x.stage) box.append(el("p", { class: "meta", text: x.stage }));
    const tb = el("tbody");
    for (const m of x.marks) {
      const h = byId.get(m.horse_id);
      tb.append(el("tr", { class: h ? "" : "gone" }, el("td", { text: m.mark }), el("td", { class: "n", text: h?.umaban || "—" }),
        el("td", { text: h ? m.name : `${m.name}（出走せず）` }), el("td", { class: "wrap", text: m.reason || "" })));
    }
    box.append(el("div", { class: "table-scroll" }, el("table", { class: "pp" }, thead(["印", "馬番", "馬名", "理由"], [1]), tb)));
    for (const n of x.changes || []) box.append(el("p", { class: "meta", text: "変更：" + n }));
    for (const n of x.notes || []) box.append(el("p", { class: "meta", text: n }));
    if (x.tickets?.length) box.append(el("p", { class: "meta", text: `買い目の例：${x.tickets[0].type} ${x.tickets.length}点（金額は提案しない）` }));
    const usable = x.marks.filter((m) => byId.has(m.horse_id));
    box.append(el("div", { class: "bar" },
      el("button", { class: "btn", disabled: usable.length ? null : "", text: "この予想の印を画面の印にする",
        onclick: () => applyForecast(d.race_id, usable) }),
      el("span", { class: "meta", text: x.file })));
    panel.append(box);
  });
  return panel;
}

/* ---------------------------------------------------------------- 予想（誰の予想か・何を参照したか） */
const MARK_RANK = { "◎": 0, "○": 1, "▲": 2, "△": 3, "☆": 4, "✓": 5, "消": 9 };
function latestForecast(d) {
  return S.forecasts?.race_id === d.race_id ? S.forecasts.forecasts?.[0] || null : null;
}
function forecastMarks(d) {
  const m = new Map();
  for (const x of latestForecast(d)?.marks || []) if (MARKS.includes(x.mark)) m.set(x.horse_id, x.mark);
  return m;
}
function markList(d, pick) {
  return d.horses.filter((h) => MARKS.includes(pick(h)))
    .sort((a, b) => MARK_RANK[pick(a)] - MARK_RANK[pick(b)] || Number(a.umaban || 99) - Number(b.umaban || 99))
    .map((h) => ({ mark: pick(h), umaban: h.umaban, name: h.name }));
}
function predictionPanel(d) {
  const f = latestForecast(d), fm = forecastMarks(d), user = getMarks(d.race_id);
  const rows = [];
  if (f) rows.push({ id: "saved", who: `${f.author || "Claude"}の予想`, ver: f.stage || f.file, when: fmtTime(f.created_at),
    marks: markList(d, (h) => fm.get(h.horse_id)),
    refs: f.references?.length ? f.references : ["参照の記録なし（「根拠を読む」の各馬の理由を参照）"], f });
  rows.push({ id: "engine", who: "血統エンジン", ver: "アプリの自動評価",
    marks: markList(d, (h) => h.form_ai?.mark),
    refs: ["成績×0.7＋血統×0.3＋産駒資料（ユーザー提供のMD）×0.5", "オッズ（市場）は見ない"] });
  rows.push({ id: "market", who: "市場", ver: "アプリの主予想",
    marks: markList(d, (h) => h.ai?.mark),
    refs: [d.prediction?.ready
      ? `主予想：市場基準。単勝オッズの人気順（${d.odds_meta?.official_datetime || "時刻不明"}）。成績・血統の確率補正は後続検証で悪化したため未採用`
      : `主予想は保留：${d.prediction?.reason || "オッズ未取得"}` +
        (d.market_summary?.source === "yoso" ? "（予想オッズは市場実測ではないので、各馬の「予想オッズの目安」を参考に）" : "")] });
  if (Object.values(user).includes("◎")) rows.push({ id: "user", who: "あなたの印", ver: "画面で付けた印",
    marks: markList(d, (h) => user[horseKey(h)]), refs: ["各馬の印ボタンで付けたもの"] });
  const canSheet = d.horses.every((h) => h.umaban || (h.runner_status && h.runner_status !== "entered"));
  const srcIds = new Set(sheetSources(d).map((x) => x.id));
  const panel = el("section", { class: "preds" }, el("h3", { text: "予想（誰の予想か・何を参照したか）" }));
  for (const r of rows) {
    const ok = canSheet && srcIds.has(r.id);
    // 「消」は印ではない（買い目に入れない馬）。印の並びに混ぜず、後ろに分けて出す。
    const chip = (x) => el("span", { class: "pm" + (x.mark === "消" ? " x" : "") }, el("i", { text: x.mark }), `${x.umaban || "—"} ${x.name}`);
    const main = r.marks.filter((x) => x.mark !== "消"), kills = r.marks.filter((x) => x.mark === "消");
    const row = el("div", { class: "pred p-" + r.id },
      el("div", { class: "who" }, el("b", { text: r.who }), el("span", { class: "ver", text: [r.ver, r.when].filter(Boolean).join("　") })),
      el("div", { class: "pmarks" }, main.length ? main.map(chip) : el("span", { class: "meta", text: "印なし" }),
        kills.length ? el("span", { class: "pkill", title: "消は印に数えず、買い目にも入れません" },
          el("span", { class: "meta", text: "消（買い目に入れない）" }), kills.map(chip)) : null),
      // 参照は開いたときだけ（Claudeの予想は「根拠を読む」の中）。主予想が保留のときは理由をそのまま出す。
      r.f ? null : r.id === "market" && !d.prediction?.ready
        ? el("ul", { class: "refs" }, r.refs.map((t) => el("li", { text: t })))
        : el("details", { class: "refs" }, el("summary", { text: "参照" }), el("ul", { class: "refl" }, r.refs.map((t) => el("li", { text: t })))),
      el("div", { class: "pact" }, el("button", { class: "btn" + (ok ? " on" : ""), disabled: ok ? null : "",
        title: ok ? "この印で欄を埋めた状態で買い目を組む画面を開きます（フォーメーション・ボックス）" : "◎が1頭あり、馬番が決まると組めます",
        text: "この印で買い目を組む", onclick: () => autoTickets(d, r.id) })));
    if (r.f) {
      const why = el("details", { class: "why" }, el("summary", { text: "根拠を読む（参照・各馬の理由・注記）" }),
        el("ul", { class: "refl" }, r.refs.map((t) => el("li", { text: t }))));
      if (r.f.user_instruction?.length) why.append(el("p", { class: "meta", text: "ユーザーの指示：" + r.f.user_instruction.join("／") }));
      const tb = el("tbody");
      for (const x of [...(r.f.marks || [])].sort((a, b) => (MARK_RANK[a.mark] ?? 8) - (MARK_RANK[b.mark] ?? 8))) {
        const h = d.horses.find((y) => y.horse_id === x.horse_id);
        tb.append(el("tr", { class: h ? "" : "gone" }, el("td", { text: x.mark }), el("td", { class: "n", text: h?.umaban || "—" }),
          el("td", { text: h ? x.name : `${x.name}（出走せず）` }), el("td", { class: "wrap", text: x.reason || "" })));
      }
      why.append(el("div", { class: "table-scroll" }, el("table", { class: "pp" }, thead(["印", "馬番", "馬名", "理由"], [1]), tb)));
      for (const n of r.f.notes || []) why.append(el("p", { class: "meta", text: n }));
      const all = forecastPanel(S.forecasts, d);
      if (all) why.append(all);
      row.append(why);
    }
    panel.append(row);
  }
  return panel;
}

/* ---------------------------------------------------------------- 市場の確率・買い目の的中確率 */
function marketTag(h) {
  const m = h.market, s = S.data?.market_summary;
  if (!m) return h.ai && Number.isFinite(h.ai.p_win) ? el("span", { class: "sub", text: `市場勝率 ${(h.ai.p_win * 100).toFixed(1)}%` }) : null;
  const proxy = s?.source === "yoso";
  return el("span", { class: "sub" + (proxy ? " proxy" : ""), title: s?.label || "",
    text: `${proxy ? "予想オッズの目安" : s?.source === "result" ? "確定オッズ" : "市場"} 勝率${(m.win * 100).toFixed(1)}%・3着内${(m.top3 * 100).toFixed(1)}%` });
}

// 買い目に使う印の候補（誰の予想か）。あなたの印（◎1頭）→ 保存した予想の最新（Claude）→ 血統エンジン → 市場。
function sheetSources(d) {
  const out = [], one = (m) => Object.values(m).filter((x) => x === "◎").length === 1;
  const user = getMarks(d.race_id);
  if (one(user)) out.push({ id: "user", label: "あなたの印", marks: user });
  const f = latestForecast(d);
  if (f) {
    const byId = new Map(d.horses.map((h) => [h.horse_id, h]));
    const m = {};
    for (const x of f.marks || []) if (MARKS.includes(x.mark) && byId.has(x.horse_id)) m[horseKey(byId.get(x.horse_id))] = x.mark;
    if (one(m)) out.push({ id: "saved", label: `${f.author || "Claude"}の予想（${(f.stage || f.file).split("・")[0]}）`, marks: m });
  }
  for (const [id, label, pick] of [["engine", "血統エンジンの印", (h) => h.form_ai?.mark], ["market", "市場（主予想）の印", (h) => h.ai?.mark]]) {
    const m = {};
    for (const h of d.horses) if (MARKS.includes(pick(h))) m[horseKey(h)] = pick(h);
    if (one(m)) out.push({ id, label, marks: m });
  }
  return out;
}

// 予想の表の「この印で買い目」から呼ぶ。買い目を組む画面を、その予想の印で埋めた状態で開く（オッズはまだ取らない）。
function autoTickets(d, want) {
  if (S.data !== d) return;
  S.form = newForm(d, want || sheetSources(d)[0]?.id);
  render();
}

function participationPanel(d) {
  const p = d.participation;
  if (!p) return null;
  // 説明は開いたときだけ（2026-10-31 画面の整理）。軸候補のときと、記録した直後は開いておく。
  const box = el("details", { class: "participation", open: p.kind === "axis" || S.strategyNote ? "" : null },
    el("summary", { text: `レースの選定：${p.label}` }));
  for (const reason of p.reasons || []) box.append(el("p", { class: "meta", text: reason }));
  // 2026-11-09 v4：相手は力の点の上位2頭。新馬戦など相手を選べないときは「なし（見送り）」
  if (p.axis) box.append(el("p", { text: `軸候補：${p.axis.umaban} ${p.axis.name} ／ 相手：${(p.partners || []).length
    ? p.partners.map((h) => `${h.umaban} ${h.name}`).join("・") : "なし（見送り）"}` }));
  if (p.plans?.length) {
    box.append(el("p", { class: "meta", text: "買い方の候補（検証中）。開いただけではオッズ取得・金額入力・投票はしません。" }));
    const marks = getMarks(d.race_id);
    const excluded = new Set(d.horses.filter((h) => marks[horseKey(h)] === "消").map((h) => h.umaban));
    for (const plan of p.plans) {
      const blocked = plan.cols.flat().some((u) => excluded.has(u));
      box.append(el("button", { class: "btn", disabled: blocked ? "" : null,
        text: blocked ? `${plan.label}（あなたの消を含むため保留）` : `${plan.label} ${plan.points}点の形を確認`, onclick: () => {
      if (S.data !== d) return;
      if (blocked) return;
      S.form = { race_id: d.race_id, type: plan.type, mode: plan.mode,
        cols: [0, 1, 2].map((i) => [...(plan.cols[i] || [])]),
        source: { id: "participation", label: "買い方の型候補（検証中）", marks: {} }, result: null };
      saveForm(S.form); render();
    } }));
    }
  }
  if (d.card_update?.status === "current" && d.odds_meta?.status === "middle") {
    box.append(el("button", { class: "btn", text: "モデルの判断とオッズを記録（発走前）",
      onclick: (ev) => recordStrategy(d, ev.currentTarget) }));
    box.append(el("p", { class: "meta", text: "見送りも記録します。金額0円での検証用です。" }));
  }
  if (S.strategyNote) box.append(el("p", { class: "status-note", text: S.strategyNote }));
  return box;
}

async function recordStrategy(d, button) {
  const version = selectionVersion;
  button.disabled = true;
  try {
    const r = await fetch(`/api/strategy-lock?race_id=${encodeURIComponent(d.race_id)}`, { method: "POST" }).then((x) => x.json());
    if (version !== selectionVersion || S.data !== d) return;
    if (r.error) throw new Error(r.reason || r.error);
    S.strategyNote = `発走前の判断を記録しました（${r.decision === "pass" ? "見送り" : "検証中・保留"}、金額0円）。`;
  } catch (e) {
    if (version !== selectionVersion || S.data !== d) return;
    S.strategyNote = "記録できませんでした: " + e.message;
  } finally {
    if (version === selectionVersion && S.data === d) render();
  }
}

/* ---------------------------------------------------------------- 買い目を組む（netkeiba の投票画面の形） */
// 2026-10-25 ユーザー「フォーメーション今後できるように。既存のUIはNG」→ 式別ごとの決まった形をやめ、自分で組む。
// 2026-11-22 ユーザー「買い目のUIが醜い…ネット競馬をパクって」→ 見本3案（web/public/mock/kaime.html）→「お願い」：
//   A 投票シート型（式別・方式のタブ、出馬表の選ぶ欄、下に点数・1点の金額・計の帯）に、C「オッズから選ぶ」（軸ごとに表・裏・馬連）を
//   タブで足した。組んだ形は「投票内容に追加」で行にし（lines:<race_id> を Mac のファイルへ）、組ごとの口数（sheet:<race_id>）は
//   行から作り直す（「買った」・収支は今までどおり sheet:）。シートが別の画面・古い版で変わっていたら、シートから行を作り直す
//   （金額はシートが正）。「どう買うか」（本線・当てにいく）は今のオッズの1番人気で組む（debug/2026-11-22/fluid-bets/howtobuy.py と同じ決まり）。
const BET = { "1": ["単勝", 1, false], "2": ["複勝", 1, false], "3": ["枠連", 2, false], "4": ["馬連", 2, false], "5": ["ワイド", 2, false],
  "6": ["馬単", 2, true], "7": ["三連複", 3, false], "8": ["三連単", 3, true] };
const BET_CODE = Object.fromEntries(Object.entries(BET).map(([k, [n]]) => [n, k]));
const KB_TYPE_ORDER = ["6", "4", "3", "7", "8", "5", "1", "2"];   // タブの並び（よく使う馬単・馬連を先に）
// 枠連（2026-11-29 ユーザー「血統エンジン枠連ないから修正して」「枠番と馬番では？」）：欄の中身は馬番でなく枠番。出馬表は枠番と馬番を
// 並べ、選ぶ欄は枠ごとに1つ（同じ枠の馬はまとめて選ぶ）。同じ枠どうし（4-4）は、その枠に2頭以上いるときに両方の欄へ選んだ場合だけ。
// ボックスには同じ枠どうしを入れない（JRA の点数の早見表：枠連のボックスは馬連と同じ点数）。的中は1着・2着の馬の枠番の組、
// 返還はその枠の馬が全部取消・除外のとき（同じ枠どうしは残りが1頭以下のとき）。サーバーの expand_combos・scripts/pnl.py も同じ決まり。
const KB_WAKU = "3";
const isWaku = (t) => String(t) === KB_WAKU;
// 今のレース（S.data）で2頭以上が出走する枠（同じ枠どうしの組を作れる枠）。saved（投票内容に入れた行）は取消の馬も数える：
// 入れたあとに取消で1頭になっても組を消さずに残し、結果で返還にする（kbWakuVoid・scripts/pnl.py）。
function kbZoro(saved) {
  const n = new Map();
  const hs = !S.data ? [] : saved ? (S.data.horses || []).filter((h) => h.umaban) : runnersOf(S.data);
  for (const h of hs) if (h.waku) n.set(String(h.waku), (n.get(String(h.waku)) || 0) + 1);
  return new Set([...n].filter(([, k]) => k >= 2).map(([w]) => w));
}
const kbWakus = (d) => [...new Set(runnersOf(d).map((h) => String(h.waku || "")).filter(Boolean))].sort(byNum);
// 枠連と馬番の式別を行き来するとき：馬番→その馬の枠番、枠番→その枠の出走馬の馬番
function kbConvertCol(d, c, toWaku) {
  const rs = runnersOf(d);
  const out = toWaku ? rs.filter((h) => c.includes(h.umaban)).map((h) => String(h.waku || "")) : rs.filter((h) => c.includes(String(h.waku || ""))).map((h) => h.umaban);
  return [...new Set(out.filter(Boolean))].sort(byNum);
}
const KB_MODES = [["normal", "通常"], ["nagashi", "ながし"], ["box", "ボックス"], ["form", "フォーメーション"]];
const KB_MODE_NAME = { normal: "通常", nagashi: "ながし", box: "ボックス", form: "フォーメーション", pick: "選んだ組" };
const lsGet = (k, def) => { try { return localStorage.getItem(k) ?? def; } catch { return def; } };
const lsSet = (k, v) => { try { localStorage.setItem(k, v); } catch { /* 保存できなくても続ける */ } };
const byNum = (a, b) => Number(a) - Number(b);
function combs(pool, k) {
  const out = [];
  const go = (i, cur) => { if (cur.length === k) { out.push([...cur]); return; } for (let j = i; j < pool.length; j++) go(j + 1, [...cur, pool[j]]); };
  go(0, []); return out;
}
function perms(pool, k) {
  const out = [];
  const go = (cur) => { if (cur.length === k) { out.push([...cur]); return; } for (const u of pool) if (!cur.includes(u)) go([...cur, u]); };
  go([]); return out;
}
// 画面に出す欄の数：ボックスと単勝・複勝は1欄、ながしは2欄（軸・相手）、ほかは式別の頭数ぶん。見えない欄の馬は使わない（戻すと元に戻る）。
const ncolOf = (f) => (f.mode === "box" || BET[f.type][1] === 1 ? 1 : f.mode === "nagashi" ? 2 : BET[f.type][1]);
const usedCols = (f) => f.cols.slice(0, ncolOf(f));
// サーバーの expand_combos と同じ展開（フォーメーション・ボックス。点数をその場で数えるため）
function expandForm(form) {
  const [, size, ordered] = BET[form.type];
  const cols = usedCols(form);
  if (cols.length === 1) {
    const pool = [...new Set(cols[0])].sort(byNum);
    return size === 1 ? pool.map((u) => [u]) : ordered ? perms(pool, size) : combs(pool, size);
  }
  const seen = new Set(), out = [];
  const zoro = isWaku(form.type) ? kbZoro(!!form.saved) : null;   // 枠連：2頭以上いる枠は同じ枠どうしの組も作る
  const go = (i, cur) => {
    if (out.length > 5000) return;
    if (i === size) {
      const key = (ordered ? cur : [...cur].sort(byNum)).join("-");
      if (!seen.has(key)) { seen.add(key); out.push(key.split("-")); }
      return;
    }
    for (const u of cols[i] || []) if (!cur.includes(u) || (zoro && zoro.has(u))) go(i + 1, [...cur, u]);
  };
  go(0, []);
  return out;
}
// 組む形（通常・ながし・ボックス・フォーメーション・選んだ組）を組に展開する。並びはサーバーと同じ
// （順序のない式別は昇順、ある式別は並びのまま）。ボックス・フォーメーションは expandForm そのもの。
function kbExpand(s) {
  const [, size, ordered] = BET[s.type];
  const col = (i) => [...new Set(s.cols?.[i] || [])].sort(byNum);
  const norm = (c) => (ordered ? c : [...c].sort(byNum));
  const zoro = isWaku(s.type) ? kbZoro(!!s.saved) : null;
  const distinct = (c) => new Set(c).size === c.length || (!!zoro && c.length === 2 && c[0] === c[1] && zoro.has(c[0]));
  let out = [];
  if (s.mode === "pick") out = (s.picks || []).filter((c) => c.length === size && distinct(c)).map(norm);
  else if (size === 1 || s.mode === "box" || s.mode === "form") return expandForm({ type: s.type, mode: s.mode === "box" ? "box" : "form", cols: s.cols || [[], [], []], saved: s.saved });
  else if (s.mode === "normal") {
    const cs = Array.from({ length: size }, (_, i) => col(i));
    if (cs.some((c) => c.length !== 1)) return [];
    const c = cs.map((x) => x[0]);
    if (distinct(c)) out = [norm(c)];
  } else {   // ながし（軸・相手）。枠連は軸と同じ枠を相手にも選ぶと同じ枠どうし（2頭以上いる枠だけ）
    const ax = col(0), ps = col(1).filter((u) => !ax.includes(u) || (!!zoro && zoro.has(u)));
    if (size === 2) {
      if (ax.length !== 1) return [];
      for (const p of ps) {
        if (!ordered) out.push([ax[0], p]);
        else if (s.multi) out.push([ax[0], p], [p, ax[0]]);
        else out.push(s.axisPos === 2 ? [p, ax[0]] : [ax[0], p]);
      }
    } else if (!ordered) {   // 三連複：軸1頭なら相手から2頭、軸2頭なら相手から1頭
      if (ax.length === 1) for (const [p, q] of combs(ps, 2)) out.push([ax[0], p, q]);
      else if (ax.length === 2) for (const p of ps) out.push([ax[0], ax[1], p]);
      else return [];
    } else {                 // 三連単：軸1頭を決めた着に、相手から2頭を順に（マルチは軸の着を問わない）
      if (ax.length !== 1) return [];
      for (const pl of s.multi ? [1, 2, 3] : [s.axisPos || 1]) for (const [p, q] of perms(ps, 2)) { const c = [p, q]; c.splice(pl - 1, 0, ax[0]); out.push(c); }
    }
    out = out.map(norm);
  }
  const seen = new Set();
  return out.filter((c) => { const k = c.join("-"); if (seen.has(k)) return false; seen.add(k); return true; });
}
// サーバー（/api/combos のフォーメーション・ボックス）に聞く形。組の和が kbExpand と同じになる（選んだ組は着ごとの馬を集めた形で聞き、要る組だけ使う）。
function kbRequests(s) {
  const [, size, ordered] = BET[s.type];
  const col = (i) => [...new Set(s.cols?.[i] || [])].sort(byNum);
  const one = (mode, cols) => ({ type: s.type, mode, cols });
  if (!kbExpand(s).length) return [];   // 組めない形（ながしの軸が多すぎる・通常の欄が空など）は聞かない
  if (s.mode === "pick") {
    const cs = kbExpand(s);
    return cs.length ? [one("form", Array.from({ length: size }, (_, i) => [...new Set(cs.map((c) => c[i]))].sort(byNum)))] : [];
  }
  if (size === 1 || s.mode === "box" || s.mode === "form") return [one(s.mode === "box" && size > 1 ? "box" : "form", usedCols({ type: s.type, mode: s.mode === "box" ? "box" : "form", cols: s.cols }))];
  if (s.mode === "normal") return [one("form", Array.from({ length: size }, (_, i) => col(i).slice(0, 1)))];
  const zoro = isWaku(s.type) ? kbZoro(!!s.saved) : null;
  const ax = col(0), ps = col(1).filter((u) => !ax.includes(u) || (!!zoro && zoro.has(u)));
  if (size === 2) {
    if (!ordered) return [one("form", [ax, ps])];
    const a = one("form", [ax, ps]), b = one("form", [ps, ax]);
    return s.multi ? [a, b] : [s.axisPos === 2 ? b : a];
  }
  if (!ordered) return ax.length === 2 ? [one("form", [ax.slice(0, 1), ax.slice(1, 2), ps])] : [one("form", [ax, ps, ps])];
  return (s.multi ? [1, 2, 3] : [s.axisPos || 1]).map((pl) => { const cols = [ps, ps]; cols.splice(pl - 1, 0, ax); return one("form", cols); });
}
const kbReqUrl = (rid, q) => `/api/combos?race_id=${rid}&type=${q.type}&mode=${q.mode}&cols=${encodeURIComponent(q.cols.map((c) => c.join(",")).join("|"))}`;
const kbKey = (t, c) => `${t}:${c.join("-")}`;                       // サーバーの組の並びのまま（順序のない式別は昇順）
const kbSheetId = (t, c) => `${BET[t][0]}:${c.join("-")}`;          // 投票シート（sheet:）の鍵。BET_ID の形

// 組んだ形（式別・方式・欄・1点の金額）はレースごとにこのブラウザへ保存し、「買い目を組む」で開き直すと戻る。
// オッズは組を変えると読む（2026-11-27 から。前は押すまで取らなかった。kbAuto）。
const formKey = (raceId) => `form:${raceId}`;
function saveForm(f) {
  lsSet(formKey(f.race_id), JSON.stringify({ type: f.type, mode: f.mode, cols: f.cols, axisPos: f.axisPos || 1, multi: !!f.multi,
    unit: f.unit || 1, source: f.source && { id: f.source.id, label: f.source.label } }));
}
const kbUnit = (v) => Math.max(1, Math.min(9999, Math.round(Number(v)) || 1));
// 足りない項目を足す（「レースの選定」の候補など、古い形の S.form にも）
function kbNorm(f) {
  if (!BET[f.type]) f.type = "6";
  if (!["normal", "nagashi", "box", "form"].includes(f.mode)) f.mode = "form";
  f.cols = [0, 1, 2].map((i) => [...new Set((f.cols?.[i] || []).map(String))].sort(byNum));
  f.axisPos = [1, 2, 3].includes(f.axisPos) ? f.axisPos : 1;
  f.multi = !!f.multi;
  f.unit = kbUnit(f.unit);
  f.view = f.view === "odds" ? "odds" : "sheet";
  f.picks = Array.isArray(f.picks) ? f.picks : [];
  return f;
}
function newForm(d, sourceId) {
  const type = lsGet("formType", "4");
  const form = kbNorm({ race_id: d.race_id, type: BET[type] ? type : "4", mode: "form", cols: [[], [], []], source: null, result: null });
  if (sourceId) { fillForm(form, d, sourceId); saveForm(form); return form; }
  let old = null;
  try { old = JSON.parse(lsGet(formKey(d.race_id), "null")); } catch { old = null; }
  if (old && BET[old.type] && ["form", "box", "normal", "nagashi"].includes(old.mode) && Array.isArray(old.cols)) {
    const ok = new Set(isWaku(old.type) ? kbWakus(d) : runnersOf(d).map((h) => h.umaban));
    Object.assign(form, { type: old.type, mode: old.mode, cols: [0, 1, 2].map((i) => (old.cols[i] || []).filter((u) => ok.has(u))),
      axisPos: old.axisPos, multi: old.multi, unit: old.unit });
    kbNorm(form);
    const src = old.source && sheetSources(d).find((x) => x.id === old.source.id);
    if (src) form.source = { id: src.id, label: src.label, marks: src.marks };
  }
  return form;
}
function openForm(d) {
  S.form = newForm(d);
  render();
}
const runnersOf = (d) => d.horses.filter((h) => h.umaban && !(h.runner_status && h.runner_status !== "entered")).sort((a, b) => byNum(a.umaban, b.umaban));
// 予想の印で欄を埋める：◎を1頭目（ながしは軸）、○▲△☆✓を2頭目・3頭目（ながしは相手）。ボックスは印の全頭、単勝・複勝は◎だけ。
function fillForm(form, d, id) {
  const src = sheetSources(d).find((x) => x.id === id);
  if (!src) return;
  const byKey = new Map(runnersOf(d).map((h) => [horseKey(h), h]));
  const pick = (ms) => Object.entries(src.marks).filter(([, m]) => ms.includes(m)).map(([k]) => byKey.get(k)?.umaban).filter(Boolean).sort(byNum);
  const head = pick(["◎"]), rest = pick(["○", "▲", "△", "☆", "✓"]);
  if (BET[form.type][1] === 1 || form.mode === "normal") form.mode = "form";
  form.cols = form.mode === "box" ? [[...head, ...rest].sort(byNum), [], []] : form.mode === "nagashi" ? [head, rest, []] : [head, rest, [...rest]];
  if (isWaku(form.type)) form.cols = form.cols.map((c) => kbConvertCol(d, c, true));   // 枠連は印の馬の枠
  form.source = { id, label: src.label, marks: src.marks };
  form.origin = null;
  form.result = null;
}
// 欄・式別・方式を変えたら結果を消して保存し、描き直す
function formChanged(f) {
  f.result = null;
  f.origin = null;
  saveForm(f);
  render();
}

/* ---------- 組のオッズ（/api/combos）。組を変えると読み、レースごとに覚えておく ---------- */
// 2026-11-27 ユーザー「オッズ払い戻しを押さなくても出るように」：前は「オッズと払戻を出す」「…を軸にオッズを読む」
// 「投票内容のオッズを読む」を押したときだけ読んでいた。今は組を変えて（軸を選んで）から KB_AUTO_MS 待って読む
// （続けて押している間は読まない）。/api/combos は1回ごとに netkeiba の単勝とその式別のオッズを読みにいくので、
// 同じ問い合わせは KB_AUTO_AGE の間は覚えた返事を使う（サーバーも COMBOS_ODDS_TTL 秒覚える）。「オッズを読み直す」は最新を読む。
// 同じ日の点検（読むだけの2担当）で直したこと：読み終わりの描き直しはレースの画面のときだけ（「収支」などを上書きしていた）・
// 軸は「その軸で読んだか」で見る（馬連1組で判定して読まないことがあった）・予約は画面ごと（同じ形の別の画面で止まっていた）・
// 覚えた返事を書き換えない（前の方式名が残った）・止まった通信は KB_TIMEOUT で打ち切る・KB_STALE より古いオッズは読み直す。
const KB_AUTO_MS = 700, KB_AUTO_AGE = 60000, KB_STALE = 300000, KB_TIMEOUT = 75000;
const KB = { race: null, odds: new Map(), at: new Map(), meta: {}, resp: new Map(), axes: new Map(), auto: {} };
function kbOddsFor(rid) {
  if (KB.race !== rid) {
    kbAutoStop();
    KB.race = rid; KB.odds = new Map(); KB.at = new Map(); KB.meta = {}; KB.resp = new Map(); KB.axes = new Map(); KB.auto = {};
  }
  return KB;
}
function kbAutoStop() {
  if (typeof clearTimeout !== "function") return;
  for (const k of ["sheetT", "axisT", "cartT"]) if (KB.auto[k] != null) clearTimeout(KB.auto[k]);
}
// 読み終わったあとの描き直しは、レースの画面を見ているときだけ
const kbRender = () => { if (S.view === "race" && S.data) render(); };
// /api/combos を待つのは KB_TIMEOUT まで（iPhone で通信が止まると「読んでいます」のまま押せなかった）
async function kbApi(url) {
  const ac = typeof AbortController === "function" ? new AbortController() : null;
  const tm = ac && typeof setTimeout === "function" ? setTimeout(() => ac.abort(), KB_TIMEOUT) : null;
  try {
    const r = await fetch(url, { cache: "no-store", signal: ac ? ac.signal : undefined });
    const j = await r.json();
    if (j.error && !j.horses && j.error !== "not_synced") throw new Error(j.reason || j.error);
    return j;
  } catch (e) {
    if (e && e.name === "AbortError") throw new Error("時間内に読めませんでした（通信を確かめて「オッズを読み直す」）");
    throw e;
  } finally { if (tm != null && typeof clearTimeout === "function") clearTimeout(tm); }
}
// maxAge（ミリ秒）の間に同じ問い合わせをしていれば、その返事を使う。0 なら必ず読み、サーバーの短い覚えも使わない（&fresh=1）
async function kbFetch(rid, reqs, maxAge = 0) {
  const store = kbOddsFor(rid), seen = new Set(), out = [];
  for (const q of reqs) {
    const url = kbReqUrl(rid, q);
    if (seen.has(url)) continue;
    seen.add(url);
    const hit = store.resp.get(url);
    const cached = !!hit && maxAge > 0 && Date.now() - hit.at < maxAge;
    const r = cached ? hit.r : await kbApi(maxAge > 0 ? url : url + "&fresh=1");
    if (r.error) throw new Error(r.reason || r.error);
    if (KB.race !== rid) return out;
    if (!Array.isArray(r.combos)) throw new Error("組のオッズを読めませんでした");
    const at = cached ? hit.at : Date.now();
    if (!cached) store.resp.set(url, { at, r });
    for (const c of r.combos) { const k = kbKey(q.type, c.horses); store.odds.set(k, c); store.at.set(k, at); }
    store.meta[q.type] = { official_datetime: r.official_datetime, odds_status: r.odds_status, label: r.label, odds_note: r.odds_note,
      single_official_datetime: r.single_official_datetime, note: r.note, market_note: r.market_note };
    out.push(r);
  }
  return out;
}
// 返事から結果を作る。聞く形が2本以上（マルチ）のときは組をつないで1つの結果にする
// （馬単・三連単は1つの着順で当たる組は1つだけなので、的中確率は足してよい）。覚えた返事（kbFetch）は書き換えない：写してから方式名を付ける
function kbBuildResult(f, rs) {
  if (!rs.length) throw new Error("組がありません");
  const r = rs.length === 1 ? { ...rs[0] } : { ...rs[0], points: rs.reduce((s, x) => s + x.points, 0), combos: rs.flatMap((x) => x.combos),
    hit: rs.reduce((s, x) => s + (x.hit || 0), 0), hit_market: rs.every((x) => x.hit_market != null) ? rs.reduce((s, x) => s + x.hit_market, 0) : null,
    price_check: null };
  if (["nagashi", "normal"].includes(f.mode)) r.mode_label = f.mode;   // ボックス・フォーメーションはサーバーの mode のまま
  return r;
}
// 今の形のオッズ（組を変えると読む・「オッズを読み直す」）
async function calcForm(opts = {}) {
  const f = S.form, d = S.data;
  if (!f || !d) return;
  const pending = { loading: true };
  f.result = pending; kbRender();
  try {
    const rs = await kbFetch(d.race_id, kbRequests(f), opts.maxAge || 0);
    if (S.form !== f || f.result !== pending) return;
    f.result = kbBuildResult(f, rs);
  } catch (e) {
    if (S.form !== f || f.result !== pending) return;
    f.result = { error: e.message };
  }
  kbRender();
}
// 押さなくても読む（2026-11-27）。描くたびに呼ばれるので、同じ画面の同じ形は1回だけ予約する。予約は後から来た形で置き換える
// （続けて押すと最後の形だけ読む）。読めなかったときは同じ形を自分では読み直さない（「オッズを読み直す」で読む）。
function kbAutoSlot(slot, fn) {
  const a = KB.auto, t = slot + "T";
  if (a[t] != null && typeof clearTimeout === "function") clearTimeout(a[t]);
  a[t] = null;
  if (typeof setTimeout !== "function") { Promise.resolve().then(fn); return; }   // 画面テストの仮の窓（タイマーなし）
  a[t] = setTimeout(() => { a[t] = null; fn(); }, KB_AUTO_MS);
}
const kbFormSig = (d, f) => `${f.mode} ${kbRequests(f).map((q) => kbReqUrl(d.race_id, q)).join(" ")}`;
// オッズから選ぶ：その軸の表・裏・馬連を KB_STALE 以内に読んだか（ほかの画面で同じ組を読んでいても、その軸で読むまでは読んでいない）
const kbAxisFresh = (store, ax) => { const t = store.axes.get(ax); return t != null && Date.now() - t < KB_STALE; };
const kbAxisTried = (f, ax) => !!f.oddsTried && f.oddsTried.ax === ax && Date.now() - f.oddsTried.at < KB_STALE;
// 軸の表（軸→相手）・裏（相手→軸）・馬連の3本
function kbAxisReqs(d, ax) {
  const others = runnersOf(d).filter((h) => h.umaban !== ax).map((h) => h.umaban);
  return [{ type: "6", mode: "form", cols: [[ax], others] }, { type: "6", mode: "form", cols: [others, [ax]] }, { type: "4", mode: "form", cols: [[ax], others] }];
}
async function kbLoadAxis(d, f, ax, maxAge) {
  f.oddsTried = { ax, at: Date.now() }; f.oddsBusy = ax; f.oddsErr = null; kbRender();
  try {
    await kbFetch(d.race_id, kbAxisReqs(d, ax), maxAge);
    if (KB.race === d.race_id) KB.axes.set(ax, Date.now());
  } catch (e) { f.oddsErr = e.message; f.oddsErrAx = ax; }
  if (f.oddsBusy === ax) f.oddsBusy = null;
  kbRender();
}
function kbAuto(d, f) {
  const store = kbOddsFor(d.race_id), a = store.auto;
  const same = () => S.view === "race" && S.form === f && S.data?.race_id === d.race_id;
  if (f.view === "odds") {   // オッズから選ぶ：軸の表・裏・馬連
    const ax = f.axis, others = runnersOf(d).filter((h) => h.umaban !== ax);
    if (ax && others.length && !kbAxisFresh(store, ax) && !f.oddsBusy && !kbAxisTried(f, ax) && !(a.axis && a.axis.ax === ax && a.axis.f === f)) {
      const mine = { ax, f };
      a.axis = mine;
      kbAutoSlot("axis", () => {
        if (a.axis === mine) a.axis = null;
        if (!same() || f.view !== "odds" || f.axis !== ax || f.oddsBusy || kbAxisTried(f, ax) || kbAxisFresh(store, ax)) return;
        kbLoadAxis(d, f, ax, KB_AUTO_AGE);
      });
    }
  } else {                   // 出馬表から選ぶ：組んだ形のオッズと払戻
    const n = kbExpand(f).length;
    const sig = !f.result && n && n <= 5000 ? kbFormSig(d, f) : null;
    if (sig && !(a.sheet && a.sheet.sig === sig && a.sheet.f === f)) {
      const mine = { sig, f };
      a.sheet = mine;
      kbAutoSlot("sheet", () => {
        if (a.sheet === mine) a.sheet = null;
        if (!same() || f.view === "odds" || f.result || kbFormSig(d, f) !== sig) return;
        calcForm({ maxAge: KB_AUTO_AGE });
      });
    }
  }
  // 投票内容：オッズのない組・KB_STALE より古い組がある行（同じ組の集まりは KB_STALE に1回だけ読む。読む前に消した行は読まない）
  const { reqs, sig } = kbCartMissing(d, store);
  const done = () => !!a.cartDone && a.cartDone.sig === sig && Date.now() - a.cartDone.at < KB_STALE;
  if (!sig || done() || (a.cart && a.cart.sig === sig && a.cart.f === f)) return;
  const mine = { sig, f };
  a.cart = mine;
  kbAutoSlot("cart", async () => {
    if (a.cart === mine) a.cart = null;
    if (!same() || done() || kbCartMissing(d, store).sig !== sig) return;
    a.cartDone = { sig, at: Date.now() };
    S.kbCartErr = null;
    try { await kbFetch(d.race_id, reqs, KB_AUTO_AGE); } catch (e) { S.kbCartErr = { race_id: d.race_id, msg: e.message }; }
    kbRender();
  });
}
// 投票内容の行で、オッズを読んでいない組か KB_STALE より古い組がある行の問い合わせ（sig は問い合わせの集まり。無ければ空）
function kbCartMissing(d, store) {
  const old = (k) => !store.odds.has(k) || Date.now() - (store.at.get(k) || 0) >= KB_STALE;
  const miss = kbState(d).lines.filter((l) => kbExpand(kbShape(l)).some((c) => old(kbKey(l.t, c))));
  const reqs = miss.flatMap((l) => kbRequests(kbShape(l)));
  return { reqs, sig: [...new Set(reqs.map((q) => kbReqUrl(d.race_id, q)))].sort().join(" ") };
}
// 同時に当たる組の払戻の合計の最大（100円あたり）。ワイドは3着内の3頭の2頭ずつ（最大3組）、複勝は払う着まで（3頭か2頭）。
// ほかの式別は1組だけ当たる（同着は数えない）。点検：ワイド・複勝の上限を1組分で出していた。
function kbMaxPay(r, places) {
  const pr = r.combos.filter((c) => c.odds), hi = (c) => c.odds_high || c.odds;
  if (!pr.length) return 0;
  if (r.type === "2") return pr.map(hi).sort((x, y) => y - x).slice(0, places).reduce((s, v) => s + v, 0);
  let best = Math.max(...pr.map(hi));
  if (r.type === "5") {
    const pay = new Map(pr.map((c) => [[...c.horses].sort(byNum).join("-"), hi(c)]));
    const us = [...new Set(pr.flatMap((c) => c.horses))].sort(byNum);
    for (let i = 0; i < us.length; i++) for (let j = i + 1; j < us.length; j++) for (let k = j + 1; k < us.length; k++) {
      const v = (pay.get(`${us[i]}-${us[j]}`) || 0) + (pay.get(`${us[i]}-${us[k]}`) || 0) + (pay.get(`${us[j]}-${us[k]}`) || 0);
      if (v > best) best = v;
    }
  }
  return best;
}
// 合成オッズ（2026-11-28 ユーザー「合成オッズの計算間違えてる 1R東京12-10とか見て貰えばわかる」）。
// 各組の払戻が揃うように配分したときの「全体の何倍が返るか」＝ 1 ÷ Σ(1/オッズ)。1組しか当たらない式別（単勝・馬連・馬単・枠連・三連複・三連単）はこれだけ。
// ワイド・複勝は同時に当たる組がある（ワイドは3着内の3頭の2頭ずつ、複勝は払う着まで）のに、同じ式で1つの数字にしていた
// （東京1R ワイド 12-3・6・7・10 で 0.7倍：どの組も1.7倍以上なのに1倍を切って見える）。→ 1組だけ当たったとき（オッズの下限）〜
// 同時に当たる組が全部当たったとき（上限）の幅で出す。配分は下限のオッズで揃えた形。
function kbSynth(r, places) {
  const pr = (r.combos || []).filter((c) => c.odds);
  if (!pr.length || pr.length !== r.combos.length) return null;
  const inv = pr.reduce((s, c) => s + 1 / c.odds, 0), one = 1 / inv;
  if (!["2", "5"].includes(String(r.type))) return { one, max: one };
  const share = (c) => (1 / c.odds) / inv, hi = (c) => c.odds_high || c.odds;   // 全体に対するその組の金額の割合
  const ret = (c) => share(c) * hi(c);
  let max = Math.max(...pr.map(ret));
  if (String(r.type) === "2") max = pr.map(ret).sort((x, y) => y - x).slice(0, places).reduce((s, v) => s + v, 0);
  else {
    const m = new Map(pr.map((c) => [[...c.horses].sort(byNum).join("-"), ret(c)]));
    const us = [...new Set(pr.flatMap((c) => c.horses))].sort(byNum);
    for (let i = 0; i < us.length; i++) for (let j = i + 1; j < us.length; j++) for (let k = j + 1; k < us.length; k++) {
      const v = (m.get(`${us[i]}-${us[j]}`) || 0) + (m.get(`${us[i]}-${us[k]}`) || 0) + (m.get(`${us[j]}-${us[k]}`) || 0);
      if (v > max) max = v;
    }
  }
  return { one, max };
}
const synthText = (x) => !x ? null : Math.abs(x.max - x.one) < 0.05 ? `合成オッズ ${x.one.toFixed(1)}倍` : `合成オッズ ${x.one.toFixed(1)}〜${x.max.toFixed(1)}倍`;
// 帯に出す払戻（2026-11-27）：読んだ組のオッズ×1点の金額。下限は1組だけ当たったとき、上限は同時に当たる組を足したとき
function kbPayInfo(d, f, n) {
  if (!n || n > 5000) return null;
  const r = f.result;
  if (!r || r.loading) return el("span", { class: "kb-pay meta", text: "オッズを読んでいます" });
  if (r.error || !Array.isArray(r.combos)) return el("span", { class: "kb-pay meta", text: "オッズを読めません" });
  const lo = r.combos.filter((c) => c.odds).map((c) => c.odds);
  if (!lo.length) return el("span", { class: "kb-pay meta", text: /発売後/.test(r.odds_note || "") ? "組のオッズは発売後に出ます"
    : r.odds_note ? "組のオッズを取得できません" : "オッズなし" });
  const places = (d.horses || []).length >= 8 ? 3 : 2;   // 複勝の払う着（サーバーの _place_count と同じ）
  const x = Math.min(...lo) * f.unit * 100, y = kbMaxPay(r, places) * f.unit * 100;
  return el("span", { class: "kb-pay", title: ["2", "5"].includes(r.type) ? "上限は、同時に当たる組の払戻を足した額" : null },
    el("span", { class: "meta", text: "払戻 " }), el("b", { text: x === y ? yen(x) : `${yen(x)}〜${yen(y)}` }),
    lo.length < r.combos.length ? el("span", { class: "meta", text: `（${lo.length}/${r.combos.length}組）` }) : null);
}

/* ---------- リアルタイム（2026-11-28 ユーザー「リアルタイムで取れるようにしてよ」） ---------- */
// 買い目を組む画面を開いている間は KB_LIVE_MS ごとに読み直す：単勝・人気（/api/win-odds）と、見ている組（出馬表から選んだ形・
// オッズから選ぶの軸）と投票内容の組。数字は「読んでいます」を挟まずに差し替える。止めるのは：画面を閉じた・レースの画面でない・
// 画面が隠れている（iPhone でアプリを離れた。戻るとすぐ読む）・結果が出た・発走した・KB_LIVE_IDLE なにも触っていない（触ると再開）。
// 読めないときは間隔を2倍（最大 KB_LIVE_MAX）に延ばす。netkeiba は毎秒1.6回を70分続けて12時間止められた（11/2）。
// JRA のオッズは1分前後ごとの更新なので30秒より速く読んでも新しい数字はほとんど来ない。サーバーは20秒覚え、端末が2台でも同じ。
const KB_LIVE_MS = 30000, KB_LIVE_IDLE = 15 * 60000, KB_LIVE_MAX = 300000;
const LIVE = { t: null, gap: KB_LIVE_MS, busy: false, last: 0, err: null, off: false };
let lastInput = Date.now();
// 自動の更新をしない理由（空なら更新する）。"closed" は買い目の画面がない
function kbLiveWhyNot(d, f) {
  if (!f || !d || S.view !== "race" || f.race_id !== d.race_id) return "closed";
  if (kbFinish(d)) return "結果が出たので自動の更新はしません";
  const r = (S.races || []).find((x) => x.race_id === d.race_id);
  if (r && raceDone(r)) return "発走したので自動の更新はしません";
  if (Date.now() - lastInput > KB_LIVE_IDLE) return `${KB_LIVE_IDLE / 60000}分なにも触っていないので止めています（画面に触ると再開）`;
  return "";
}
function kbLiveStop() {
  if (LIVE.t != null && typeof clearTimeout === "function") clearTimeout(LIVE.t);
  LIVE.t = null;
}
function kbLiveStart(delay = LIVE.gap) {
  // 画面テストの仮の窓（タイマーなし）では回さない。読んでいる最中は予約しない（読み終わりに次を予約する。前は開いた直後に2回読んでいた）
  if (LIVE.off || typeof setTimeout !== "function" || LIVE.t != null || LIVE.busy) return;
  LIVE.t = setTimeout(() => { LIVE.t = null; kbLiveTick(); }, delay);
}
async function kbLiveTick() {
  const f = S.form, d = S.data;
  const why = kbLiveWhyNot(d, f);
  if (why === "closed") return;                                   // 次に開いたとき formationPanel が始める
  if (why) { kbRender(); return; }                                // 止めた理由を出す（触る・戻ると kbLiveStart）
  if (typeof document !== "undefined" && document.visibilityState === "hidden") { kbLiveStart(); return; }
  if (LIVE.busy) { kbLiveStart(); return; }
  LIVE.busy = true;
  let ok = true;
  try { await kbLiveRead(d, f); } catch (e) { ok = false; LIVE.err = { at: Date.now(), msg: e.message }; }
  LIVE.busy = false;
  if (ok) { LIVE.err = null; LIVE.gap = KB_LIVE_MS; LIVE.last = Date.now(); } else LIVE.gap = Math.min(LIVE.gap * 2, KB_LIVE_MAX);
  kbRender();
  if (S.form === f) kbLiveStart();
}
// 1回分：単勝・人気、見ている組、投票内容の組。maxAge は間隔の半分（ほかの道で直前に読んだ組は読み直さない）
async function kbLiveRead(d, f) {
  const rid = d.race_id, age = KB_LIVE_MS / 2;
  const w = await kbApi(`/api/win-odds?race_id=${rid}`);
  if (KB.race !== rid) kbOddsFor(rid);
  if (w && w.odds && typeof w.odds === "object") KB.win = { at: Date.now(), odds: w.odds, official_datetime: w.official_datetime, status: w.status };
  if (f.view === "odds") {
    const ax = f.axis;
    if (ax && KB.axes.has(ax) && f.oddsBusy == null) { await kbFetch(rid, kbAxisReqs(d, ax), age); if (KB.race === rid) KB.axes.set(ax, Date.now()); }
  } else if (f.result && !f.result.loading && !f.result.error) {
    const sig = kbFormSig(d, f);
    const rs = await kbFetch(rid, kbRequests(f), age);
    // 読んでいる間に組を変えたら差し替えない（変えた形は kbAuto が読む）
    if (S.form === f && kbFormSig(d, f) === sig && f.result && !f.result.loading && !f.result.error) f.result = kbBuildResult(f, rs);
  }
  const lines = kbState(d).lines;
  if (lines.length) await kbFetch(rid, lines.flatMap((l) => kbRequests(kbShape(l))), age);
}
// 買い目を組む画面で使う単勝・人気：リアルタイムの単勝（KB.win）があれば差し替えた写し（レースの画面の馬柱は解析のまま）
function kbLiveData(d) {
  const w = KB.race === d.race_id ? KB.win : null;
  if (!w || !w.odds || !Object.keys(w.odds).length) return d;
  return { ...d, odds_meta: { ...(d.odds_meta || {}), status: w.status || d.odds_meta?.status, official_datetime: w.official_datetime, live: true },
    horses: d.horses.map((h) => { const o = w.odds[h.umaban]; return o && Number.isFinite(o.odds) ? { ...h, odds: o.odds } : h; }) };
}
// 見出しの横の表示：自動で更新しているか・いつのオッズか・止めている理由
function kbLiveBadge(d, f) {
  const why = kbLiveWhyNot(d, f);
  if (why && why !== "closed") return el("span", { class: "meta kb-live off", text: why });
  const w = KB.race === d.race_id ? KB.win : null;
  const t = w?.official_datetime ? String(w.official_datetime).slice(11, 19) : "";
  return el("span", { class: "meta kb-live", text: `オッズ自動更新 ${KB_LIVE_MS / 1000}秒ごと${t ? `（${t}時点）` : ""}` +
    (LIVE.err ? `・読めないので${Math.round(LIVE.gap / 1000)}秒あけます` : "") });
}

/* ---------- 投票内容（行）。lines:<race_id> = {lines:[{t,m,c|k,ap,mu,u,o}]} ---------- */
const linesKey = (raceId) => `lines:${raceId}`;
const KB_MAX_LINES = 200, KB_MAX_PICKS = 300;   // 1レースの行の数・1行の選んだ組の数（サーバーの cleanLines と同じ）
// 行の決まり（サーバーの cleanLines と同じ）：式別・方式・馬番（1〜2桁・各欄18頭まで）・1点の口数（1〜9999）・出どころ（40字）。200行まで。
function kbCleanLines(v) {
  const U = /^\d{1,2}$/;
  const uniq = (xs) => [...new Set((Array.isArray(xs) ? xs : []).filter((u) => typeof u === "string" && U.test(u)))].slice(0, 18);
  const out = [];
  for (const l of (v && Array.isArray(v.lines) ? v.lines : []).slice(0, KB_MAX_LINES)) {
    if (!l || typeof l !== "object" || !BET[l.t] || !["normal", "nagashi", "box", "form", "pick"].includes(l.m)) continue;
    if (!Number.isInteger(l.u) || l.u < 1 || l.u > 9999) continue;
    const x = { t: l.t, m: l.m, u: l.u };
    if (l.m === "pick") {
      const size = BET[l.t][1];
      x.k = (Array.isArray(l.k) ? l.k : []).slice(0, KB_MAX_PICKS).map((c) => (Array.isArray(c) ? c.filter((u) => typeof u === "string" && U.test(u)) : []))
        .filter((c) => c.length === size && (new Set(c).size === size || (isWaku(l.t) && c[0] === c[1])));
      if (!x.k.length) continue;
    } else x.c = [0, 1, 2].map((i) => uniq(l.c?.[i]));
    if (l.ap === 2 || l.ap === 3) x.ap = l.ap;
    if (l.mu === true) x.mu = true;
    if (typeof l.o === "string" && l.o) x.o = l.o.slice(0, 40);
    out.push(x);
  }
  return out.length ? { lines: out } : null;
}
const kbShape = (l) => ({ type: l.t, mode: l.m, cols: l.c || [[], [], []], picks: l.k, axisPos: l.ap || 1, multi: !!l.mu, saved: true });
function kbSheetOf(lines) {
  const out = {};
  for (const l of lines) for (const c of kbExpand(kbShape(l))) { const id = kbSheetId(l.t, c); out[id] = (out[id] || 0) + l.u; }
  return out;
}
// 投票シートから行を作り直す：式別と口数ごとに「選んだ組」1行
function kbLinesFromSheet(sheet) {
  const by = new Map();
  for (const [id, v] of Object.entries(sheet)) {
    const [name, hs] = id.split(":"), t = BET_CODE[name];
    const k = `${t}|${v}`;
    if (!by.has(k)) by.set(k, []);
    by.get(k).push(hs.split("-"));
  }
  const out = [];
  for (const [k, cs] of by) {
    const [t, u] = k.split("|");
    for (let i = 0; i < cs.length; i += KB_MAX_PICKS) out.push({ t, m: "pick", k: cs.slice(i, i + KB_MAX_PICKS), u: Number(u), o: "シートから" });
  }
  return out.sort((a, b) => KB_TYPE_ORDER.indexOf(a.t) - KB_TYPE_ORDER.indexOf(b.t) || b.u - a.u);
}
// 今の行と、行で表せないシートの組（枠連など）。行とシートが合わなければシートから作り直す（金額はシートが正）。
function kbState(d) {
  const sheet = getSheet(d.race_id);
  const pos = {}, extras = {};
  for (const [id, v] of Object.entries(sheet)) {
    const n = Number(v);
    if (!BET_ID.test(id) || !(n > 0)) continue;   // 形の違う鍵・0以下は「無い」と同じ（「買った」・収支も使わない）
    const [name, hs] = id.split(":"), t = BET_CODE[name], c = hs.split("-");
    if (t && Number.isInteger(n) && n <= 9999 && c.length === BET[t][1] && (new Set(c).size === c.length || (isWaku(t) && c[0] === c[1]))) {
      const key = kbSheetId(t, BET[t][2] ? c : [...c].sort(byNum));   // 順序のない式別は昇順の鍵にそろえる（同じ馬券）
      pos[key] = (pos[key] || 0) + n;
    } else extras[id] = v;   // 行にできない組はシートのまま残す
  }
  let lines = kbCleanLines(usRead(linesKey(d.race_id)))?.lines || [];
  const rebuilt = usCanon(kbSheetOf(lines)) !== usCanon(pos);
  if (rebuilt) lines = kbLinesFromSheet(pos);
  return { lines, extras, rebuilt };
}
function kbSave(d, lines, extras) {
  if (lines.length > KB_MAX_LINES) { S.kbNote = { race_id: d.race_id, msg: `投票内容は${KB_MAX_LINES}行までです（保存していません）` }; return false; }
  S.kbNote = null;
  usWrite(linesKey(d.race_id), lines.length ? { lines } : null);
  setSheet(d.race_id, { ...extras, ...kbSheetOf(lines) });
  return true;
}
function kbAddLine(d, line) {
  const st = kbState(d);
  const clean = kbCleanLines({ lines: [line] });
  if (!clean) return;
  if (st.lines.length >= KB_MAX_LINES) S.kbNote = { race_id: d.race_id, msg: `投票内容は${KB_MAX_LINES}行までです（足していません）` };
  else kbSave(d, [...st.lines, clean.lines[0]], st.extras);
  render();
}
function kbLineFromForm(f) {
  const size = BET[f.type][1];
  const mode = size === 1 ? "normal" : f.mode;
  const l = { t: f.type, m: mode === "normal" && size === 1 ? "form" : mode, u: f.unit, c: usedCols({ ...f, mode: mode === "normal" && size === 1 ? "form" : mode }).map((c) => [...c]) };
  while (l.c.length < 3) l.c.push([]);
  if (mode === "nagashi" && BET[f.type][2]) { if (f.multi) l.mu = true; else if (f.axisPos > 1) l.ap = f.axisPos; }
  if (f.origin) l.o = f.origin;
  return l;
}

/* ---------- 結果（保存済みの結果ページ）：着順・払戻・惜しい ---------- */
function kbFinish(d) {
  const r = d.result;
  if (!r || r.provisional) return null;
  const m = new Map();
  for (const x of r.rows || []) if (x.umaban) m.set(String(x.umaban), Number(x.chakujun) > 0 ? Number(x.chakujun) : (x.chakujun || ""));
  return m;
}
// 取消・除外の馬を含む組は返還（収支の scripts/pnl.py と同じ。競走中止は返還しない）
const KB_VOID = new Set(["取消", "除外"]);
function kbVoid(d, fin, u) {
  const f = fin?.get(u);
  if (KB_VOID.has(f)) return true;
  if (f !== undefined) return false;
  const h = d.horses.find((x) => x.umaban === u);
  return !!(h && h.runner_status && !["entered", "finished"].includes(h.runner_status) && !/中止/.test(h.runner_status));
}
// 枠連の返還：その枠の馬が全部取消・除外のとき、同じ枠どうしは残りが1頭以下のとき（scripts/pnl.py と同じ）
function kbWakuVoid(d, fin, c) {
  const need = new Map();
  for (const w of c) need.set(w, (need.get(w) || 0) + 1);
  for (const [w, k] of need) if (d.horses.filter((h) => String(h.waku || "") === w && !kbVoid(d, fin, h.umaban)).length < k) return true;
  return false;
}
// 枠連の着：その枠の馬のいちばん良い着
function kbWakuFin(d, fin) {
  const m = new Map();
  for (const h of d.horses) {
    const w = String(h.waku || ""), x = fin.get(h.umaban);
    if (!w) continue;
    if (typeof x === "number") { if (!(typeof m.get(w) === "number" && m.get(w) <= x)) m.set(w, x); }
    else if (!m.has(w)) m.set(w, x ?? "");
  }
  return m;
}
// 100円あたりの払戻（同着で組が2つあれば両方）。順序のない式別は並びを問わない。
function kbPay(d, t, c) {
  const p = d.result?.payout?.[BET[t][0]];
  if (!p || d.result.provisional) return 0;
  const [, size, ordered] = BET[t];
  const want = (ordered ? c : [...c].sort(byNum)).join("-");
  let sum = 0;
  (p.result || []).forEach((_, i) => {
    if (i % size) return;
    const set = (p.result || []).slice(i, i + size).map(String);
    if ((ordered ? set : [...set].sort(byNum)).join("-") === want) sum += Number(String((p.payout || [])[i / size] || "").replace(/\D/g, "")) || 0;
  });
  return sum;
}
// 外れた組がどこまで来たか（同着は同じ着の数。11/22 東京12Rは2着同着）。pay(式別, 組) は100円あたりの払戻
// （三連単の「三連複なら的中」は払戻で確かめる。3着同着だと3頭とも3着内でも三連複が外れることがある：11/22 夜の点検で216組）。
function kbNear(t, c, fin, pay = () => 0) {
  const p = c.map((u) => (typeof fin.get(u) === "number" ? fin.get(u) : null));
  const top = (k) => p.filter((x) => x && x <= k).length;
  const name = BET[t][0];
  if (name === "馬単") {
    if (p[0] === 2 && p[1] === 1) return "裏（1・2着が逆）";
    if (p[0] === 1 && p[1] === 3) return "1着は的中・相手が3着";
    if (p[0] === 1) return "1着は的中";
    if (p[1] === 2) return "2着は的中";
    if (p[0] === 2 || p[0] === 3) return `1着に置いた馬が${p[0]}着`;
    return "";
  }
  if (name === "馬連") return top(2) === 1 && top(3) === 2 ? "1頭が3着" : top(2) === 1 ? "1頭だけ2着内" : "";
  if (name === "ワイド") return top(3) === 1 ? "1頭だけ3着内" : "";
  if (name === "枠連") return c[0] !== c[1] && top(2) === 1 ? "1つの枠だけ2着内" : "";   // fin は枠ごとの着（kbWakuFin）
  if (name === "三連単") return top(3) === 3 ? (pay("7", [...c].sort(byNum)) > 0 ? "着順違い（三連複なら的中）" : "3頭とも3着内（同着で三連複も外れ）") : top(3) === 2 ? "2頭が3着内" : "";
  if (name === "三連複") return top(3) === 2 ? "2頭が3着内" : "";
  return "";
}

// 惜しいの近い順（行の印には一番近いものを出す）
const KB_NEAR_ORDER = ["裏", "着順違い", "3頭とも3着内", "1着は的中・相手が3着", "1頭が3着", "2頭が3着内", "2着は的中", "1着は的中", "1着に置いた馬が2着", "1着に置いた馬が3着", "1頭だけ2着内", "1つの枠だけ2着内", "1頭だけ3着内"];
const kbNearRank = (n) => { const i = KB_NEAR_ORDER.findIndex((p) => n.startsWith(p)); return i < 0 ? 99 : i; };

/* ---------- どう買うか（今のオッズの1番人気で組む） ---------- */
const kbShinba = (d) => d.context?.grade === "新馬" || /新馬|メイクデビュー/.test(d.race_name || "");
function kbHowToBuy(d) {
  const run = runnersOf(d);
  const mk = run.filter((h) => Number.isFinite(h.odds)).sort((a, b) => a.odds - b.odds || byNum(a.umaban, b.umaban));
  if (mk.length < 3 || mk.length !== run.length) return null;
  const F = mk[0].umaban, shinba = kbShinba(d);
  const pts = (h) => (Number.isFinite(h.form_ai?.pts) ? h.form_ai.pts : -99);
  const eng = [...run].sort((a, b) => pts(b) - pts(a) || byNum(a.umaban, b.umaban)).map((h) => h.umaban);
  const picks = shinba ? [mk[1].umaban, mk[2].umaban] : eng.filter((u) => u !== F).slice(0, 2);
  const r6 = mk[0].odds < 2 && mk[1].odds >= 2 * mk[0].odds ? mk.slice(1, 4).map((h) => h.umaban) : null;
  // 保存した予想（md-v3）の2着＝そのときの1番人気
  let savedFav = null, savedAt = null;
  const md = (S.forecasts?.race_id === d.race_id ? S.forecasts.forecasts || [] : []).find((x) => /^md-v3/.test(x.stage || "") && (x.tickets || []).some((t) => t.type === "馬単"));
  if (md) {
    const nm = md.tickets.find((t) => t.type === "馬単").members?.[1];
    savedFav = run.find((h) => h.name === nm)?.umaban || null;
    savedAt = md.created_at;
  }
  return { F, picks, shinba, r6, mk, yoso: d.odds_meta?.status === "yoso", savedFav, savedAt };
}
function kbPresets(d, f) {
  const hb = kbHowToBuy(d);
  const bar = el("div", { class: "kb-chips" }, el("span", { class: "kb-lab", text: "どう買うか" }));
  const out = [bar];
  if (!hb) { bar.append(el("span", { class: "meta", text: "全頭のオッズが出ると、今の1番人気で本線を組めます" })); return out; }
  const name = (u) => runnersOf(d).find((h) => h.umaban === u)?.name || "";
  const fav = `${hb.yoso ? "予想オッズの" : "今の"}1番人気 ${hb.F}`;
  const set = (type, mode, cols, origin) => { Object.assign(f, { type, mode, cols: [...cols, [], []].slice(0, 3), multi: false, axisPos: 1 }); lsSet("formType", type);
    f.result = null; saveForm(f); f.origin = origin; render(); };
  const main = hb.picks.map((u) => `${u}→${hb.F}`).join("・"), hit = hb.picks.map((u) => `${u}−${hb.F}`).join("・");
  bar.append(...[   // 無い押しボタン（r6 本線A）は入れない（DOM の append は null を「null」の文字にする）
    el("button", { class: "kb-chip fill", title: hb.shinba ? "新馬戦は人気だけの形（2番人気・3番人気→1番人気。2年 106%・79%）" : "md-v3：エンジンの上位2頭（1番人気を除く）→1番人気（2年 90.6%・90.2%）",
      text: `本線 馬単 ${main}`, onclick: () => set("6", "form", [[...hb.picks].sort(byNum), [hb.F]], `本線（${fav}）`) }),
    el("button", { class: "kb-chip fill", title: "同じ組の馬連。当たりは約2.4倍、回収は2年とも約1割下",
      text: `当てにいく 馬連 ${hit}`, onclick: () => set("4", "nagashi", [[hb.F], [...hb.picks].sort(byNum)], `当てにいく（${fav}）`) }),
    hb.r6 ? el("button", { class: "kb-chip fill", title: "r6 本線A：1番人気が1倍台で2番人気が2倍以上離れたとき、1番人気から2〜4番人気へ馬連",
      text: `r6 本線A 馬連 ${hb.r6.map((u) => `${hb.F}−${u}`).join("・")}`, onclick: () => set("4", "nagashi", [[hb.F], [...hb.r6].sort(byNum)], "r6 本線A") }) : null].filter(Boolean));
  out.push(el("p", { class: "kb-note", text: `${fav} ${name(hb.F)}（${fmtOdds(hb.mk[0].odds)}倍）の2着付け。` +
    (hb.shinba ? "新馬戦は力の点がないので、相手は人気の2・3番目。" : "1着の2頭はエンジンの点の上位（1番人気を除く）。") +
    "1番人気が替わったら押し直すと組み直す。金額は入れない。" }));
  if (hb.savedFav && hb.savedFav !== hb.F)
    out.push(el("p", { class: "kb-warn", text: `保存した予想（${fmtTime(hb.savedAt)}）の1番人気は ${hb.savedFav} ${name(hb.savedFav)}。今は ${hb.F} ${name(hb.F)} が1番人気なので、本線は組み直した形になります。` }));
  return out;
}

/* ---------- 画面 ---------- */
// 印の列のセル。「消」は印ではない（買い目から外す馬）ので赤で区別する。
const fmCell = (m) => el("td", { class: "fm" + (m === "消" ? " x" : ""), text: m || "" });
function kbColHeads(f) {
  const [, size, ordered] = BET[f.type];
  if (size === 1 || f.mode === "box") return ["選ぶ"];
  if (f.mode === "nagashi") return ["軸", "相手"];
  if (isWaku(f.type)) return ["1つ目", "2つ目"];   // 枠連：枠を選ぶ欄
  return (ordered ? ["1着", "2着", "3着"] : ["1頭目", "2頭目", "3頭目"]).slice(0, size);
}
function kbToggle(f, i, u) {
  const [, size, ordered] = BET[f.type];
  const c = f.cols[i], k = c.indexOf(u);
  if (k >= 0) c.splice(k, 1);
  else if ((f.mode === "normal" && size > 1) || (f.mode === "nagashi" && i === 0 && (size === 2 || ordered))) c.splice(0, c.length, u);   // 1頭だけの欄
  else if (f.mode === "nagashi" && i === 0 && c.length >= 2) c.splice(0, c.length, c[1], u);                                             // 三連複の軸は2頭まで
  else c.push(u);
  c.sort(byNum);
  formChanged(f);
}
function kbLabel(f) {
  const [name, size, ordered] = BET[f.type];
  if (size === 1) return name;
  if (f.mode === "normal") return `${name}（通常）`;
  if (f.mode !== "nagashi" || !ordered) return `${name}${KB_MODE_NAME[f.mode]}`;
  if (f.multi) return `${name}ながしマルチ`;
  return size === 2 ? `${name}${f.axisPos === 2 ? 2 : 1}着ながし` : `${name}ながし（軸${f.axisPos}着）`;
}
function kbUnitBox(value, set, label) {
  return el("span", { class: "kb-unit" }, el("span", { class: "meta", text: label }),
    el("button", { class: "kb-pm", "aria-label": "100円減らす", text: "−", onclick: () => set(value - 1) }),
    el("input", { class: "kb-in", type: "number", min: "1", max: "9999", step: "1", inputmode: "numeric", value: String(value),
      "aria-label": `${label}の金額（100円単位）`, onchange: (e) => set(e.target.value) }),
    el("span", { class: "kb-00", text: "00円" }),
    el("button", { class: "kb-pm", "aria-label": "100円増やす", text: "+", onclick: () => set(value + 1) }));
}
function kbTabs(label, items, cur, pick, disabled) {
  return el("div", { class: "kb-tabs" }, el("span", { class: "kb-lab", text: label }),
    items.map(([k, n]) => el("button", { class: "kb-tab" + (cur === k ? " on" : ""), "aria-pressed": String(cur === k),
      disabled: disabled && disabled(k) ? "" : null, text: n, onclick: () => pick(k) })));
}
function formationPanel(d) {
  const f = kbNorm(S.form);
  const box = el("section", { class: "formp" });
  box.append(el("div", { class: "bar kb-head" }, el("b", { text: "買い目を組む" }),
    el("span", { class: "meta", text: f.source ? `${f.source.label}で埋めた形から` : "馬を選んで組む" }),
    el("span", { class: "kb-views" }, [["sheet", "出馬表から選ぶ"], ["odds", "オッズから選ぶ"]].map(([k, n]) =>
      el("button", { class: "kb-tab" + (f.view === k ? " on" : ""), "aria-pressed": String(f.view === k), text: n, onclick: () => { f.view = k; render(); } }))),
    kbLiveBadge(d, f),
    el("button", { class: "btn", text: "閉じる", onclick: () => { S.form = null; render(); } })));
  const grid = el("div", { class: "kb-grid" });
  const dl = kbLiveData(d);   // 単勝・人気はリアルタイムの値（2026-11-28）
  grid.append(f.view === "odds" ? kbOddsView(dl, f) : kbSheetView(dl, f), kbCartPanel(d));
  box.append(grid);
  kbAuto(d, f);   // 押さなくてもオッズと払戻を読む（2026-11-27）
  // 開いている間はリアルタイムで読み直す（2026-11-28）。止める理由（触っていない・発走した・結果が出た）があるときは始めない
  // （始めると、止めた理由を出すための描き直しでまた始まり、2秒ごとに描き直し続けていた）
  // 開いたばかり（前に読んでから30秒より前）なら2秒後に1回目。読めなかったあとは延ばした間隔のまま（2秒にすると延ばす意味がない）
  if (!kbLiveWhyNot(d, f)) kbLiveStart(!LIVE.err && Date.now() - LIVE.last > KB_LIVE_MS ? 2000 : LIVE.gap);
  return box;
}
function kbSheetView(d, f) {
  const [name, size, ordered] = BET[f.type];
  const card = el("div", { class: "kb-card" });
  card.append(...kbPresets(d, f));
  const srcs = sheetSources(d);
  card.append(el("div", { class: "kb-chips" }, el("span", { class: "kb-lab", text: "印で埋める" }),
    // Claude の予想は版の説明が長いので、ボタンには誰の予想かだけ（説明は title と「…で埋めた形から」に出る）
    srcs.length ? srcs.map((x) => el("button", { class: "kb-chip" + (f.source?.id === x.id ? " on" : ""), title: x.label,
      text: x.id === "saved" && x.label.includes("の予想（") ? x.label.slice(0, x.label.indexOf("の予想（") + 3) : x.label, onclick: () => { fillForm(f, d, x.id); formChanged(f); } }))
      : el("span", { class: "meta", text: "◎が1頭の予想がまだありません" }),
    el("button", { class: "kb-chip", text: "全部クリア", onclick: () => { f.cols = [[], [], []]; f.source = null; formChanged(f); } })));
  card.append(kbTabs("式別", KB_TYPE_ORDER.map((k) => [k, BET[k][0]]), f.type, (k) => {
    if (f.type === k) return;
    if (isWaku(k) !== isWaku(f.type)) f.cols = f.cols.map((c) => kbConvertCol(d, c, isWaku(k)));   // 枠連⇔馬番（同じ馬を選んだまま）
    f.type = k; lsSet("formType", k);
    if (BET[k][1] === 1 && f.mode !== "form") f.mode = "form";
    if (BET[k][1] === 3 && f.mode === "nagashi" && !BET[k][2] && f.cols[0].length > 2) f.cols[0] = f.cols[0].slice(0, 2);
    formChanged(f);
  }));
  if (size > 1) {
    card.append(kbTabs("方式", KB_MODES, f.mode, (k) => {
      if (f.mode === k) return;
      const all = [...new Set(usedCols(f).flat())].sort(byNum);
      if (k === "box") f.cols = [all, [], []];
      else if (k === "form") f.cols = f.mode === "box" ? [all, [], []]
        : f.mode === "nagashi" ? [f.cols[0], f.cols[1], size === 3 ? [...f.cols[1]] : []] : f.cols;
      else if (k === "nagashi") { const ax = (f.mode === "box" ? [] : f.cols[0]).slice(0, ordered || size === 2 ? 1 : 2); f.cols = [ax, all.filter((u) => !ax.includes(u)), []]; }
      else f.cols = (f.mode === "box" ? [all.slice(0, 1)] : usedCols(f).map((c) => c.slice(0, 1))).concat([[], [], []]).slice(0, 3);
      f.mode = k; formChanged(f);
    }));
    if (f.mode === "nagashi" && ordered) {
      const places = size === 2 ? [[1, "1着ながし"], [2, "2着ながし"]] : [[1, "軸1着"], [2, "軸2着"], [3, "軸3着"]];
      card.append(el("div", { class: "kb-opts" }, places.map(([v, n]) => el("button", { class: "kb-chip" + (!f.multi && f.axisPos === v ? " on" : ""),
        "aria-pressed": String(!f.multi && f.axisPos === v), text: n, onclick: () => { f.axisPos = v; f.multi = false; formChanged(f); } })),
        el("button", { class: "kb-chip" + (f.multi ? " on" : ""), "aria-pressed": String(f.multi), text: "マルチ（軸の着を問わない）", onclick: () => { f.multi = !f.multi; formChanged(f); } })));
    }
    if (f.mode === "nagashi" && !ordered && size === 3) card.append(el("p", { class: "kb-note", text: "軸は1頭か2頭（軸2頭なら相手から1頭）" }));
  }
  const heads = kbColHeads(f), runners = runnersOf(d), fin = kbFinish(d);
  const wk = isWaku(f.type), unit = (h) => (wk ? String(h.waku || "") : h.umaban);
  const span = new Map(), firstOf = new Set();   // 枠連：枠の頭数（最初の行に選ぶ欄をまとめる）
  if (wk) for (const h of runners) span.set(unit(h), (span.get(unit(h)) || 0) + 1);
  if (wk) card.append(el("p", { class: "kb-note", text: "枠連は枠番で選びます（同じ枠の馬はまとめて）。同じ枠どうし（例 4−4）は、2頭以上いる枠を両方の欄に選んだときだけ組みます（ボックスには入りません）。" }));
  const marks = f.source?.marks || sheetSources(d)[0]?.marks || {};
  const pop = new Map(runners.filter((h) => Number.isFinite(h.odds)).sort((a, b) => a.odds - b.odds || byNum(a.umaban, b.umaban)).map((h, i) => [h.umaban, i + 1]));
  // 選ぶ欄は馬番のすぐ右（スマホ幅でも横にずらさずに押せる）。印は「印で埋める」で選んだ予想の印（消は赤）。
  const thr = el("tr", {}, wk ? el("th", { text: "枠" }) : null, el("th", { text: "馬番" }),
    heads.map((t, i) => el("th", { class: "colh" }, el("div", { text: t }),
      el("button", { class: "mini", text: "全", "aria-label": wk ? `${t}に全部の枠` : `${t}に全頭`, onclick: () => { f.cols[i] = wk ? kbWakus(d) : runners.map((h) => h.umaban); formChanged(f); } }),
      el("button", { class: "mini", text: "消", "aria-label": `${t}を空に`, onclick: () => { f.cols[i] = []; formChanged(f); } }))),
    el("th", { class: "fm", text: "印" }), el("th", { text: "馬名" }), el("th", { class: "n kb-wcol", text: "単勝" }), el("th", { class: "n kb-wcol", text: "人気" }),
    fin ? el("th", { class: "n", text: "着順" }) : null);
  const tb = el("tbody");
  for (const h of runners) {
    const u = unit(h);
    const picked = heads.some((_, i) => (f.cols[i] || []).includes(u));
    const fn = fin?.get(h.umaban);
    const first = !wk || !firstOf.has(u), rs = wk && span.get(u) > 1 ? String(span.get(u)) : null;
    if (wk) firstOf.add(u);
    tb.append(el("tr", { class: picked ? "picked" : "" },
      wk && first ? el("td", { rowspan: rs, class: "kb-wkc" }, el("span", { class: `wk tk-num wk${h.waku || 0}`, text: u })) : null,
      el("td", {}, el("span", { class: wk ? "kb-uma" : `wk tk-num wk${h.waku || 0}`, text: h.umaban })),
      first ? heads.map((_, i) => { const on = (f.cols[i] || []).includes(u);
        return el("td", { class: "pickc", rowspan: rs }, el("button", { class: "pick" + (on ? " on" : ""), "aria-label": wk ? `${heads[i]} ${u}枠` : `${heads[i]} ${h.umaban}`, "aria-pressed": on ? "true" : "false",
          text: on ? "✓" : "", onclick: () => kbToggle(f, i, u) })); }) : null,
      // スマホ幅（560px 以下）では単勝・人気の欄が画面の右外に出て見えなかった（2026-11-28 確認）→ 馬名の下に同じ数字を出し、欄は隠す（CSS）
      fmCell(marks[horseKey(h)]), el("td", { class: "fname", title: h.sire ? `父 ${h.sire}` : null }, el("span", { class: "kb-nm", text: h.name }),
        el("span", { class: "kb-wo" + (pop.get(h.umaban) === 1 ? " kb-fav" : "") }, el("b", { text: fmtOdds(h.odds) }), h.odds != null ? "倍" : "",
          pop.get(h.umaban) ? ` ${pop.get(h.umaban)}人気` : "")),
      el("td", { class: "n kb-wcol" + (pop.get(h.umaban) === 1 ? " kb-fav" : ""), text: fmtOdds(h.odds) }), el("td", { class: "n kb-wcol", text: pop.get(h.umaban) ? String(pop.get(h.umaban)) : "—" }),
      fin ? el("td", { class: "n kb-fin" + (typeof fn === "number" && fn <= 3 ? " top" : ""), text: typeof fn === "number" ? `${fn}着` : fn || "—" }) : null));
  }
  card.append(el("div", { class: "table-scroll" }, el("table", { class: "pp formt" }, el("thead", {}, thr), tb)));
  const n = kbExpand(f).length;
  const msg = n > 5000 ? el("span", { class: "note", text: "5000点までです" })
    : n ? null : el("span", { class: "meta", text: wk ? (ncolOf(f) === 1 ? "2つ以上の枠を選ぶと組めます" : f.mode === "nagashi" ? "軸の枠と相手の枠を選ぶと組めます"
      : f.mode === "normal" ? "各欄に1つずつ枠を選ぶと組めます" : "各欄に枠を入れると組めます（同じ枠どうしは2頭以上いる枠だけ）")
      : ncolOf(f) === 1 ? `${size === 1 ? 1 : size}頭以上選ぶと組めます`
      : f.mode === "nagashi" ? "軸と相手を選ぶと組めます" : f.mode === "normal" ? "各欄に1頭ずつ選ぶと組めます" : "各欄に馬を入れると組めます（同じ馬は1組に1回）" });
  if (msg) card.append(el("p", { class: "kb-hint" }, msg));
  card.append(el("div", { class: "bar formfoot kb-foot" }, el("b", { text: n > 5000 ? `${kbLabel(f)} 5000点超` : `${kbLabel(f)} ${n}点` }),
    kbUnitBox(f.unit, (v) => { f.unit = kbUnit(v); saveForm(f); render(); }, "1点"),
    el("span", { class: "kb-sum", text: `計 ${yen(n * f.unit * 100)}` }),
    kbPayInfo(d, f, n),   // 押さなくても、組を変えると読んで払戻を出す（2026-11-27）
    el("button", { class: "btn", disabled: n && n <= 5000 ? null : "", text: "オッズを読み直す", onclick: () => calcForm() }),
    el("button", { class: "btn primary kb-add", disabled: n && n <= 5000 ? null : "", text: "投票内容に追加",
      onclick: () => kbAddLine(d, kbLineFromForm(f)) })));
  const r = f.result;
  if (r?.loading) card.append(el("p", {}, el("span", { class: "spin" }), " 計算中"));
  else if (r?.error) card.append(el("p", { class: "meta", text: "計算できない: " + (r.reason || r.error) }));
  else if (r) card.append(formResult(d, f, r));
  return card;
}

// 組んだ形のオッズの結果（組を変えると読む・「オッズを読み直す」）：組ごとのオッズ・的中確率・100円の払戻（金額はここでは入れない。入れるのは投票内容）。
function formResult(d, f, r) {
  const wrap = el("div", { class: "formres" });
  const x = { type: r.type_name, combos: r.combos };
  const synth = kbSynth(r, (d.horses || []).length >= 8 ? 3 : 2);
  const horses = {}, wakuNames = {};
  for (const h of d.horses) horses[h.umaban] = { name: h.name, waku: h.waku, mark: f.source ? (f.source.marks[horseKey(h)] || "") : "" };
  for (const h of runnersOf(d)) wakuNames[h.waku] = (wakuNames[h.waku] ? wakuNames[h.waku] + "・" : "") + h.name;   // 枠連の組の下に出す
  const mode = r.mode_label || r.mode;
  const sec = el("details", { class: "tk", open: "" },
    el("summary", { class: "tk-band" }, el("b", { text: r.type_name }),
      el("span", { text: { box: "ボックス", nagashi: "ながし", normal: "通常" }[mode] || (r.combos[0]?.horses.length > 1 ? "フォーメーション" : "") }),
      el("span", { text: `${r.points}点` }),
      el("span", { text: `的中確率 ${(r.hit * 100).toFixed(1)}%` }),
      r.hit_market != null ? el("span", { title: r.market_note || "この式別のオッズから出した的中確率。単勝からの計算より実際に近かった。", text: `売り場から ${(r.hit_market * 100).toFixed(1)}%` }) : null,
      synth ? el("span", { title: ["2", "5"].includes(String(r.type))
        ? "各組の払戻が揃うように配分した場合の理論値。ワイド・複勝は同時に当たる組があるので、1組だけ当たったとき（オッズの下限）〜同時に当たる組が全部当たったとき（上限）の幅。100円均等買いの回収倍率とは異なります。"
        : "各組の払戻が揃うように配分した場合の理論値。100円均等買いの回収倍率とは異なります。", text: synthText(synth) }) : null));
  if (r.odds_note) sec.append(el("p", { class: "meta", text: r.odds_note }));
  if (r.price_check) {
    const p = r.price_check;
    sec.append(el("p", { class: "status-note", text: p.reason }));
    if (p.minimum_hit_return_yen != null) sec.append(el("p", { class: "meta",
      text: `このオッズで各100円の比較：計${yen(p.total_yen)}／1組的中時の最低払戻${yen(p.minimum_hit_return_yen)}・収支${yen(p.minimum_hit_net_yen)}。利益が出ない組 ${p.non_profit_combos}/${p.points}点、損益分岐${p.break_even_odds.toFixed(1)}倍。合成オッズは均等買いの回収倍率ではなく、期待値や利益の保証でもありません。` }));
  }
  sec.append(ticketRows(x, { race_id: d.race_id, horses, wakuNames }));
  wrap.append(sec);
  wrap.append(el("p", { class: "meta", text: `${r.label}。的中確率の単勝時刻 ${r.single_official_datetime || "不明"}／${r.type_name}オッズ時刻 ${r.official_datetime || "不明"}。${r.note}${r.market_note ? " " + r.market_note : ""}` +
    ` 買うときは「投票内容に追加」（1点の金額は帯の欄）。金額は${US.on ? "Macのファイルに保存し（ほかのブラウザやiPhoneアプリでも同じ金額）" : "このブラウザにだけ保存し"}、投票はしません。` }));
  return wrap;
}

/* ---------- オッズから選ぶ（軸ごとに 表＝軸→相手・裏＝相手→軸・馬連） ---------- */
function kbOddsView(d, f) {
  const card = el("div", { class: "kb-card" });
  const runners = runnersOf(d), fin = kbFinish(d);
  const marks = f.source?.marks || sheetSources(d)[0]?.marks || {};
  const markOf = (h) => marks[horseKey(h)] || "";
  const ms = runners.filter((h) => MARK_RANK[markOf(h)] != null && markOf(h) !== "消").sort((a, b) => MARK_RANK[markOf(a)] - MARK_RANK[markOf(b)] || byNum(a.umaban, b.umaban));
  if (!f.axis || !runners.some((h) => h.umaban === f.axis)) f.axis = ms[0]?.umaban || runners[0]?.umaban;
  const ax = f.axis, A = runners.find((h) => h.umaban === ax);
  card.append(el("div", { class: "kb-chips" }, el("span", { class: "kb-lab", text: "軸" }),
    ms.map((h) => el("button", { class: "kb-chip" + (ax === h.umaban ? " on" : ""), "aria-pressed": String(ax === h.umaban), text: `${markOf(h)} ${h.umaban} ${h.name}`,
      onclick: () => { f.axis = h.umaban; render(); } })),
    el("select", { class: "kb-sel", "aria-label": "ほかの馬を軸に", onchange: (e) => { if (e.target.value) { f.axis = e.target.value; render(); } } },
      el("option", { value: "", text: "ほかの馬…" }), runners.map((h) => el("option", { value: h.umaban, selected: ax === h.umaban ? "" : null, text: `${h.umaban} ${h.name}` })))));
  if (!A) { card.append(el("p", { class: "meta", text: "馬番が決まると選べます" })); return card; }
  const store = kbOddsFor(d.race_id);
  const others = runners.filter((h) => h.umaban !== ax);
  const keyQ = (t, c) => kbKey(t, BET[t][2] ? c : [...c].sort(byNum));
  const loaded = kbAxisFresh(store, ax), busy = f.oddsBusy === ax;
  // 軸を選ぶと読む（2026-11-27 から。前は押すまで取らなかった）。ボタンは読み直し・読めなかったときの読み直し。
  const load = el("button", { class: "btn" + (loaded || busy ? "" : " on"), disabled: busy ? "" : null,
    text: busy ? "オッズを読んでいます" : loaded ? "オッズを読み直す" : `${ax}を軸にオッズを読む（表・裏・馬連）`, onclick: () => kbLoadAxis(d, f, ax, 0) });
  card.append(el("div", { class: "bar kb-axis" }, el("span", { class: `wk tk-num wk${A.waku || 0}`, text: A.umaban }), el("b", { text: A.name }),
    el("span", { class: "meta", text: `単勝 ${fmtOdds(A.odds)}倍${fin && typeof fin.get(ax) === "number" ? `・${fin.get(ax)}着` : ""}` }), load,
    el("span", { class: "meta", text: loaded ? (store.meta["6"]?.official_datetime ? `馬単 ${store.meta["6"].official_datetime}` : "")
      : busy || (f.oddsErr && f.oddsErrAx === ax) ? "" : "軸を選ぶとオッズを読みます" })));
  if (f.oddsErr && f.oddsErrAx === ax && !busy) card.append(el("p", { class: "meta", text: "読めない: " + f.oddsErr }));
  const has = (t, c) => f.picks.some((p) => p.t === t && p.c.join("-") === c.join("-"));
  const flip = (t, c) => { const i = f.picks.findIndex((p) => p.t === t && p.c.join("-") === c.join("-")); if (i >= 0) f.picks.splice(i, 1); else f.picks.push({ t, c, ax }); render(); };
  const cell = (t, c) => {
    const cc = BET[t][2] ? c : [...c].sort(byNum), o = store.odds.get(kbKey(t, cc));
    const hit = fin && kbPay(d, t, cc) > 0;
    return el("td", { class: "n" }, el("button", { class: "kb-oc" + (hit ? " hit" : ""), "aria-pressed": String(has(t, cc)), disabled: o?.odds ? null : "",
      "aria-label": `${BET[t][0]} ${cc.join(BET[t][2] ? "→" : "-")}`, onclick: () => flip(t, cc) },
      el("span", { text: o?.odds ? o.odds.toFixed(1) : "—" }), o?.ninki ? el("small", { text: `${o.ninki}番人気` }) : null));
  };
  const thr = el("tr", {}, el("th", { text: "相手" }), el("th", { class: "fm", text: "印" }), el("th", { text: "馬名" }), el("th", { class: "n", text: "単勝" }),
    fin ? el("th", { class: "n", text: "着順" }) : null,
    el("th", { class: "n", text: `表 ${ax}→相手` }), el("th", { class: "n", text: `裏 相手→${ax}` }), el("th", { class: "n", text: "馬連" }));
  const tb = el("tbody");
  const q = (h) => store.odds.get(keyQ("4", [ax, h.umaban]))?.odds ?? (Number.isFinite(h.odds) ? 1000 + h.odds : 9e9);
  for (const h of [...others].sort((a, b) => q(a) - q(b) || byNum(a.umaban, b.umaban))) {
    const fn = fin?.get(h.umaban);
    tb.append(el("tr", {}, el("td", {}, el("span", { class: `wk tk-num wk${h.waku || 0}`, text: h.umaban })), fmCell(markOf(h)),
      el("td", { class: "fname", text: h.name }), el("td", { class: "n", text: fmtOdds(h.odds) }),
      fin ? el("td", { class: "n kb-fin" + (typeof fn === "number" && fn <= 3 ? " top" : ""), text: typeof fn === "number" ? `${fn}着` : fn || "—" }) : null,
      cell("6", [ax, h.umaban]), cell("6", [h.umaban, ax]), cell("4", [ax, h.umaban])));
  }
  card.append(el("div", { class: "table-scroll" }, el("table", { class: "pp formt kb-od" }, el("thead", {}, thr), tb)));
  const n = f.picks.length;
  card.append(el("div", { class: "bar formfoot kb-foot" }, el("b", { text: `選んだ組 ${n}点` }),
    kbUnitBox(f.unit, (v) => { f.unit = kbUnit(v); saveForm(f); render(); }, "1点"),
    el("span", { class: "kb-sum", text: `計 ${yen(n * f.unit * 100)}` }),
    el("button", { class: "btn primary kb-add", disabled: n ? null : "", text: "投票内容に追加", onclick: () => {
      const st = kbState(d);
      // 出どころは、その式別で選んだ組の軸を全部（軸を替えて選んだ組も1行に入るので。点検：今の軸だけを書いていた）
      const axesOf = (t) => [...new Set(f.picks.filter((p) => p.t === t).map((p) => p.ax || ax))].sort(byNum).join("・");
      const add = ["6", "4"].map((t) => ({ t, m: "pick", k: f.picks.filter((p) => p.t === t).map((p) => p.c), u: f.unit, o: `オッズから（軸 ${axesOf(t)}）` })).filter((l) => l.k.length);
      const more = kbCleanLines({ lines: add })?.lines || [];
      if (st.lines.length + more.length > KB_MAX_LINES) S.kbNote = { race_id: d.race_id, msg: `投票内容は${KB_MAX_LINES}行までです（足していません）` };
      else { kbSave(d, [...st.lines, ...more], st.extras); f.picks = []; }
      render();
    } }),
    n ? null : el("span", { class: "meta", text: "オッズを押すと組が入ります（押し直すと外れる）" })));
  return card;
}

/* ---------- 投票内容 ---------- */
function kbLineView(d, l, i, st, fin, store) {
  const [name, size, ordered] = BET[l.t];
  const cs = kbExpand(kbShape(l));
  const wk = isWaku(l.t), fw = wk && fin ? kbWakuFin(d, fin) : fin;   // 枠連は枠番・枠ごとの着
  const wkOf = (u) => (wk ? u : d.horses.find((h) => h.umaban === u)?.waku || 0), lab = (u) => (wk ? `${u}枠` : u);
  const chips = (us) => el("span", { class: "kb-pos" }, us.map((u) => el("span", { class: `wk kb-u wk${wkOf(u)}`, text: lab(u) })));
  const combo = (c) => el("span", { class: "kb-combo" }, c.flatMap((u, j) => [j ? el("span", { class: "kb-sep", text: ordered ? "→" : "−" }) : null,
    el("span", { class: `wk kb-u wk${wkOf(u)}`, text: lab(u) }),
    fin ? el("span", { class: "kb-fp" + (typeof fw.get(u) === "number" && fw.get(u) <= 3 ? " top" : ""), text: typeof fw.get(u) === "number" ? `${fw.get(u)}着` : fw.get(u) || "" }) : null]));
  const c = (k) => [...new Set(l.c?.[k] || [])].sort(byNum);
  const pl = (t) => el("span", { class: "kb-pl", text: t });
  let body;
  if (l.m === "pick") body = el("span", { class: "kb-pos" }, cs.slice(0, 12).flatMap((x, j) => [j ? el("span", { class: "meta", text: "・" }) : null, combo(x)]),
    cs.length > 12 ? el("span", { class: "meta", text: ` ほか${cs.length - 12}組` }) : null);
  else if (size === 1 || l.m === "box") body = chips(c(0));
  else if (l.m === "nagashi") body = el("span", { class: "kb-pos" }, pl("軸"), chips(c(0)), pl("相手"), chips(c(1)),
    ordered ? el("span", { class: "meta", text: l.mu ? "マルチ" : size === 2 ? ((l.ap || 1) === 2 ? "2着ながし" : "1着ながし") : `軸${l.ap || 1}着` }) : null);
  else if (l.m === "normal") body = combo(Array.from({ length: size }, (_, k) => c(k)[0]).filter(Boolean));
  else body = el("span", { class: "kb-pos" }, (ordered ? ["1着", "2着", "3着"] : wk ? ["1つ目", "2つ目"] : ["1頭目", "2頭目", "3頭目"]).slice(0, size).flatMap((t, k) => [pl(t), chips(c(k))]));
  const stake = cs.length * l.u * 100;
  const payOf = (t2, c2) => kbPay(d, t2, c2);
  const voids = fin ? cs.map((x) => (wk ? kbWakuVoid(d, fin, x) : x.some((u) => kbVoid(d, fin, u)))) : [];
  const pays = fin ? cs.map((x, j) => (voids[j] ? 100 : kbPay(d, l.t, x)) * l.u) : [];   // 返還はかけた額が戻る
  const payout = pays.reduce((s, v) => s + v, 0);
  const hitPay = pays.reduce((s, v, j) => s + (voids[j] ? 0 : v), 0);
  const save = (lines) => { kbSave(d, lines, st.extras); render(); };
  const setU = (v) => save(st.lines.map((x, j) => (j === i ? { ...x, u: kbUnit(v) } : x)));
  let badge = null;
  if (fin) {
    if (hitPay > 0) badge = el("span", { class: "kb-stamp", text: "的中" });
    else if (payout > 0) badge = el("span", { class: "kb-miss", text: "返還あり" });
    else {
      const notes = [...new Set(cs.map((x) => kbNear(l.t, x, fw, payOf)).filter(Boolean))].sort((a, b) => kbNearRank(a) - kbNearRank(b));
      badge = notes.length ? el("span", { class: "kb-near", text: "惜しい：" + notes[0] + (notes.length > 1 ? ` ほか${notes.length - 1}` : "") }) : el("span", { class: "kb-miss", text: "外れ" });
    }
  }
  const rows = el("div", { class: "kb-cl" });
  cs.map((x, j) => ({ x, o: store.odds.get(kbKey(l.t, x)), pay: pays[j] || 0, vd: !!voids[j] }))
    .sort((a, b) => (b.vd ? 0 : b.pay) - (a.vd ? 0 : a.pay) || (a.o?.odds ?? 9e9) - (b.o?.odds ?? 9e9))
    .forEach(({ x, o, pay, vd }) => {
      rows.append(el("span", { class: pay && !vd ? "kb-hitrow" : "" }, combo(x)),
        el("span", { class: "n meta", text: o?.odds ? `${o.odds.toFixed(1)}倍` : "オッズ未取得" }),
        el("span", { class: "n" + (pay && !vd ? " kb-payb" : ""), text: fin ? (vd ? `返還 ${yen(pay)}` : pay ? yen(pay) : "—") : o?.odds ? yen(o.odds * l.u * 100) : "" }));
      if (fin && !pay) { const nn = kbNear(l.t, x, fw, payOf); if (nn) rows.append(el("span", { class: "kb-cn", text: `惜しい：${nn}` })); }
    });
  return el("div", { class: "kb-line" },
    el("div", { class: "kb-line-h" }, el("span", { class: "kb-ty", text: name }), el("span", { class: "kb-mo", text: size === 1 ? "" : KB_MODE_NAME[l.m] }),
      l.o ? el("span", { class: "kb-org", text: l.o }) : null,
      el("button", { class: "kb-x", "aria-label": "この行を消す", text: "削除", onclick: () => save(st.lines.filter((_, j) => j !== i)) })),
    el("div", { class: "kb-line-b" }, body),
    el("div", { class: "kb-line-n" }, el("b", { text: `${cs.length}点` }), kbUnitBox(l.u, setU, "1点"), badge,
      fin && payout ? el("b", { class: "kb-r kb-payb", text: `払戻 ${yen(payout)}` + (payout > hitPay ? `（返還 ${yen(payout - hitPay)}を含む）` : "") }) : el("b", { class: "kb-r", text: `計 ${yen(stake)}` })),
    el("details", { class: "kb-cmb" }, el("summary", { text: `組ごと（${cs.length}点・オッズ・${fin ? "払戻" : "この金額での払戻"}）` }), rows));
}
function kbCartPanel(d) {
  const st = kbState(d), fin = kbFinish(d), store = kbOddsFor(d.race_id);
  const card = el("div", { class: "kb-card kb-cart" });
  card.append(el("div", { class: "kb-cart-h" }, el("b", { text: "投票内容" }),
    el("span", { class: "meta", text: st.lines.length ? `${st.lines.length}行` : "ここに入れた買い目だけを数える" }),
    st.lines.length ? el("button", { class: "kb-x", text: "全部消す", onclick: () => {
      if (confirm("このレースの投票内容を全部消しますか？（「買った」の記録は残ります）")) { kbSave(d, [], st.extras); render(); } } }) : null));
  if (st.rebuilt && st.lines.length) card.append(el("p", { class: "kb-note", text: "投票シートの金額が別の画面で変わっていたので、シートから行を作り直しました（金額はシートのまま）。" }));
  if (S.kbNote?.race_id === d.race_id) card.append(el("p", { class: "kb-warn", text: S.kbNote.msg }));
  if (!st.lines.length) card.append(el("p", { class: "empty", text: "まだありません。左（上）で組んで「投票内容に追加」。" }));
  let pts = 0, stake = 0, payout = 0;
  st.lines.forEach((l, i) => {
    const cs = kbExpand(kbShape(l));
    pts += cs.length; stake += cs.length * l.u * 100;
    if (fin) payout += cs.reduce((s, x) => s + (x.some((u) => kbVoid(d, fin, u)) ? 100 : kbPay(d, l.t, x)) * l.u, 0);   // 返還を含む（収支と同じ）
    card.append(kbLineView(d, l, i, st, fin, store));
  });
  const extra = Object.entries(st.extras);
  if (extra.length) card.append(el("p", { class: "meta", text: "行にできない組（シートのまま）：" + extra.map(([id, v]) => `${id.replace(":", " ")} ${yen(v * 100)}`).join("・") }));
  if (st.lines.length) {
    const net = payout - stake;
    card.append(el("div", { class: "kb-cart-sum" }, el("span", { text: "合計" }), el("b", { text: `${pts}点` }), el("b", { text: yen(stake) }),
      fin ? el("span", { text: "払戻" }) : null, fin ? el("b", { text: yen(payout) }) : null,
      fin ? el("span", { text: "差し引き" }) : null, fin ? el("b", { class: net > 0 ? "plus" : net < 0 ? "minus" : "", text: signedYen(net) }) : null));
    // オッズのない組は、開くと読む（kbAuto、2026-11-27）。このボタンは最新に読み直すとき。
    card.append(el("div", { class: "bar" }, el("button", { class: "btn", text: "投票内容のオッズを読み直す", onclick: async (ev) => {
      if (ev?.currentTarget) ev.currentTarget.disabled = true;
      S.kbCartErr = null;
      try { await kbFetch(d.race_id, st.lines.flatMap((l) => kbRequests(kbShape(l)))); } catch (e) { S.kbCartErr = { race_id: d.race_id, msg: e.message }; }
      kbRender();
    } }), S.kbCartErr?.race_id === d.race_id ? el("span", { class: "meta", text: "読めない: " + S.kbCartErr.msg }) : null));
  }
  if (st.lines.length) card.append(jraBuyBox(d, st.lines, fin));   // JRAネット投票へ（2026-12-05。スマッピーのQRの欄は出さない）
  card.append(el("p", { class: "meta", text: `金額は${US.on ? "Macのファイルに保存し（ほかのブラウザやiPhoneアプリでも同じ金額）" : "このブラウザにだけ保存し"}、投票はしません。アプリからは金額を提案しません。` }));
  card.append(boughtBox(d));   // 「買った」の記録（収支に使う。2026-11-21）
  return card;
}

/* ---------------------------------------------------------------- JRA ネット投票へ（2026-12-05） */
// ユーザー「スマッピーよりJRAの馬券のページに飛べるようにできたら嬉しい」。JRA の「ネット馬券購入」のページ
// （www.jra.go.jp/dento.html）にある即PAT・A-PAT の入口へ飛ぶ：パソコンは https://www.ipat.jra.go.jp/、スマホは /sp/（同じページの data-sp-link）。
// 買い目を入れた状態で開く公式の方法はない（JRA 公式アプリの「ネット馬券購入連携」もログインを省くだけ）ので、
// ネット投票で入れる順（式別・方式・馬番・1点の金額）に並べて、自分で入れてもらう。iPhone アプリでは Safari で開く。
// スマッピーの QR（2026-11-28 の途中・QR の部品を読み込んでいない）の欄は出さない。smappyBox と /api/smappy は残してある。
const JRA_IPAT_PC = "https://www.ipat.jra.go.jp/";
const JRA_IPAT_SP = "https://www.ipat.jra.go.jp/sp/";
const JRA_IPAT_HELP = "https://www.jra.go.jp/dento.html";
function jraIpatUrl(ua = typeof navigator !== "undefined" ? navigator.userAgent || "" : "") {
  return /iPhone|iPod|Android.+Mobile/.test(ua) ? JRA_IPAT_SP : JRA_IPAT_PC;
}
// 投票内容の1行を、ネット投票で入れる順の文に（式別・方式・馬番／1点の金額・点数・計）
function kbIpatText(l) {
  const [name, size, ordered] = BET[l.t];
  const c = (k) => [...new Set(l.c?.[k] || [])].sort(byNum).join("・");
  const combos = kbExpand(kbShape(l));
  const n = combos.length;
  let how;
  if (size === 1) how = c(0);
  else if (l.m === "box") how = `ボックス ${c(0)}`;
  else if (l.m === "nagashi") how = `ながし${ordered ? (l.mu ? "（マルチ）" : size === 2 ? `（${(l.ap || 1)}着ながし）` : `（軸${l.ap || 1}着）`) : ""} 軸 ${c(0)} ／ 相手 ${c(1)}`;
  else if (l.m === "pick") how = combos.map((x) => x.join(ordered ? "→" : "−")).join("・");
  else if (l.m === "normal") how = Array.from({ length: size }, (_, k) => c(k)).join(ordered ? "→" : "−");
  else how = `フォーメーション ${Array.from({ length: size }, (_, k) => c(k) || "—").join(" ／ ")}`;
  return { head: `${name} ${how}`, money: `1点${yen(l.u * 100)}・${n}点 計${yen(n * l.u * 100)}` };
}
function jraBuyBox(d, lines, fin) {
  const r = (S.races || []).find((x) => x.race_id === d.race_id);
  const done = !!fin || !!(r && raceDone(r));
  // 場の名前：解析の context → 一覧の開催名（「4回京都10日目」→「京都」、「買った」の欄と同じ）
  const venue = d.context?.venue || d.venue || r?.venue || (r?.kaisai || "").replace(/^\d+回|\d+日目/g, "");
  const raceName = `${venue}${Number(d.race_id.slice(10, 12))}R`;
  const box = el("div", { class: "jra-box" });
  box.append(el("div", { class: "jra-h" }, el("b", { text: "JRAネット投票で買う" }), el("span", { class: "meta", text: "即PAT・A-PAT（JRA公式）" })));
  if (done) { box.append(el("p", { class: "meta", text: "発走後のレースです。" })); return box; }
  box.append(el("p", { class: "meta", text: `ネット投票で ${raceName}${r?.time ? `（発走 ${r.time}）` : ""} を選び、次のとおり入れます。` }));
  box.append(el("ol", { class: "jra-items" }, lines.map((l) => {
    const t = kbIpatText(l);
    return el("li", {}, el("span", { text: t.head }), el("b", { text: t.money }));
  })));
  box.append(el("div", { class: "bar" }, el("a", { class: "btn primary jra-go", href: jraIpatUrl(), target: "_blank", rel: "noopener", text: "JRAネット投票を開く ↗" })));
  box.append(el("p", { class: "kb-note" }, "買い目はこのアプリからJRAへ渡せません。ネット投票の画面で上のとおり入れ、JRAの確認画面で組と金額を確かめてから買ってください。",
    el("a", { href: JRA_IPAT_HELP, target: "_blank", rel: "noopener", text: "ネット馬券購入の案内（JRA）" })));
  return box;
}

/* ---------------------------------------------------------------- スマッピー（JRA の購入用QR）。2026-11-28 */
// ユーザー「買い目を決めた後、スマッピーのQRコードを出力できるようにしてほしい。そしたら現地ですぐ買えるから」。
// 投票内容の行を Mac のサーバー（/api/smappy → scripts/smappy.py）へ送り、JRA のスマッピー（qrcode.jra.go.jp）に、人が押すのと
// 同じ3回で作らせた QR を描く。QR の数字の列は JRA が作る（作成時刻と JRA の番号入り。こちらでは作らない）。サーバーは JRA が受け取った
// 買い目と、QR に入ったレース・買い方を送ったものと照合し、合わなければ出さない。QR を作るだけでは購入にならない（発売機で内容と合計を確かめて買う）。
// 最後に作った QR は Mac のファイル（data/smappy_qr.json）に残る：開き直すと通信せずに出し、投票内容が変わっていれば「前の内容」と出す。
// 描くのは qrcode-generator 1.4.4（vendor/。index.html で先に読む）を JRA と同じ「数字の形・型番は QR が決める・誤り訂正M」で。
const SM = { race: null, res: null, busy: false, err: null, loaded: new Set(), img: new Map() };
const SM_TIMEOUT = 90000;
// 行の比べ方：出どころ（o）は QR に関係ないので除き、キーの順をそろえる
const smCanon = (lines) => JSON.stringify((lines || []).map((l) => Object.fromEntries(Object.keys(l).filter((k) => k !== "o").sort().map((k) => [k, l[k]]))));
function smFor(rid) {
  if (SM.race !== rid) { SM.race = rid; SM.res = null; SM.err = null; SM.busy = false; }
  return SM;
}
// 最後に作った QR を Mac のファイルから読む（通信しない。レースごとに1回）
async function smLoad(rid) {
  if (SM.loaded.has(rid)) return;
  SM.loaded.add(rid);
  try {
    const j = await kbApi(`/api/smappy?race_id=${rid}`);
    if (SM.race === rid && j?.latest?.ok && !SM.res && !SM.busy) { SM.res = j.latest; kbRender(); }
  } catch { /* 読めなくても作るボタンは出す */ }
}
async function smCreate(d, lines, force) {
  const s = smFor(d.race_id);
  if (s.busy) return;
  s.busy = true; s.err = null; kbRender();
  const ac = typeof AbortController === "function" ? new AbortController() : null;
  const tm = ac && typeof setTimeout === "function" ? setTimeout(() => ac.abort(), SM_TIMEOUT) : null;
  try {
    const r = await fetch("/api/smappy", { method: "POST", cache: "no-store", signal: ac ? ac.signal : undefined,
      headers: { "content-type": "application/json" }, body: JSON.stringify({ races: [{ race_id: d.race_id, date: S.date, lines }], force: !!force }) });
    const j = await r.json();
    if (SM.race !== d.race_id) return;
    if (j && j.ok && Array.isArray(j.qrs)) s.res = j; else s.err = j?.reason || j?.error || "QRを作れませんでした";
  } catch (e) {
    if (SM.race === d.race_id) s.err = e && e.name === "AbortError" ? "時間内に作れませんでした（電波を確かめてもう一度）" : "Mac のサーバーにつながりません";
  } finally {
    if (tm != null && typeof clearTimeout === "function") clearTimeout(tm);
    if (SM.race === d.race_id) s.busy = false;
    kbRender();
  }
}
// QR の数字の列 → 白地の SVG 画像（周りに4マスの余白。拡大しても角が立つ）。同じ列は覚えておく（30秒ごとの描き直しで作り直さない）
function smQrImg(text, version, cls = "sm-qr") {
  let src = SM.img.get(text);
  if (!src) {
    const gen = globalThis.qrcode;
    if (typeof gen !== "function") return el("p", { class: "kb-warn", text: "QRを描く部品を読めませんでした（画面を読み込み直してください）" });
    const q = gen(version || 0, "M");
    q.addData(text, "Numeric");
    q.make();
    const n = q.getModuleCount(), m = 4, w = n + m * 2;
    let path = "";
    for (let r = 0; r < n; r++) for (let c = 0; c < n; c++) if (q.isDark(r, c)) path += `M${c + m} ${r + m}h1v1h-1z`;
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${w}" shape-rendering="crispEdges"><rect width="${w}" height="${w}" fill="#fff"/><path d="${path}" fill="#000"/></svg>`;
    src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(svg);
    SM.img.set(text, src);
  }
  return el("img", { class: cls, src, alt: "スマッピーの購入用QR" });
}
const smTime = (s) => (/^\d{14}$/.test(s || "") ? `${+s.slice(4, 6)}/${+s.slice(6, 8)} ${s.slice(8, 10)}:${s.slice(10, 12)}` : "");
// 大きく表示：発売機にかざす用。画面の描き直し（30秒ごとのオッズ）に巻き込まれないよう、#main の外に置く。押すと閉じる
function smFull(q, i, n, raceName) {
  if (typeof document === "undefined" || !document.body || typeof document.body.append !== "function") return;
  document.querySelector(".sm-full")?.remove?.();
  const box = el("div", { class: "sm-full", role: "dialog", "aria-label": "スマッピーの購入用QR", onclick: () => box.remove() },
    el("p", { class: "sm-full-h", text: `${raceName}${n > 1 ? `　QR ${i + 1}/${n}` : ""}` }),
    smQrImg(q.qr, q.version, "sm-qr big"),
    el("p", { class: "sm-full-t" }, el("b", { text: `${q.count}件・${yen(q.yen)}` }), ` ${smTime(q.created)} 作成`),
    el("p", { class: "sm-full-n", text: "発売機のQR読み取り部にかざす。画面は明るく。押すと閉じます" }));
  document.body.append(box);
}
function smappyBox(d, lines, fin) {
  const s = smFor(d.race_id);
  smLoad(d.race_id);
  const r = (S.races || []).find((x) => x.race_id === d.race_id);
  const done = !!fin || (r && raceDone(r));
  const res = s.res && s.res.ok ? s.res : null;
  const sent = res?.req?.find((x) => x.race_id === d.race_id);
  const same = !!(res && sent && smCanon(sent.lines) === smCanon(lines));
  const raceName = `${d.venue || r?.venue || ""}${Number(d.race_id.slice(10, 12))}R`;
  const box = el("div", { class: "sm-box" });
  box.append(el("div", { class: "sm-h" }, el("b", { text: "スマッピー" }), el("span", { class: "meta", text: "競馬場・ウインズの発売機にかざす購入用QR" })));
  if (done && !res) { box.append(el("p", { class: "meta", text: "発走後なので作りません。" })); return box; }
  if (res) {
    const dl = res.deadlines?.[d.race_id];
    if (!same) box.append(el("p", { class: "kb-warn", text: "投票内容が変わりました。下のQRは前の内容です。今の内容で作り直してください。" }));
    res.qrs.forEach((q, i) => {
      const fig = el("div", { class: "sm-fig" + (same ? "" : " old") });
      if (res.qrs.length > 1) fig.append(el("p", { class: "sm-n", text: `QR ${i + 1}/${res.qrs.length}（1枚に入るのは50件・マークカード7枚分まで）` }));
      fig.append(el("button", { class: "sm-qrbtn", "aria-label": "QRを大きく表示", onclick: () => smFull(q, i, res.qrs.length, raceName) }, smQrImg(q.qr, q.version)));
      fig.append(el("p", { class: "sm-sum" }, el("b", { text: `${q.count}件・${yen(q.yen)}` }), el("span", { class: "meta", text: ` ${smTime(q.created)} 作成${dl ? `・締切 ${dl}` : ""}` })));
      fig.append(el("ul", { class: "sm-items" }, q.items.map((x) => el("li", {}, el("span", { text: x.label }),
        el("span", { class: "meta", text: `${x.points > 1 ? `${x.points}点 ` : ""}${x.points > 1 ? `各${yen(x.unit * 100)} ` : ""}` }), el("b", { text: yen(x.yen) })))));
      fig.append(el("div", { class: "bar" }, el("button", { class: "btn primary", text: "大きく表示", onclick: () => smFull(q, i, res.qrs.length, raceName) })));
      box.append(fig);
    });
  }
  if (!done) {
    box.append(el("div", { class: "bar sm-act" },
      el("button", { class: "btn" + (res && same ? "" : " primary"), disabled: s.busy ? "" : null,
        text: s.busy ? "JRAで作っています…" : res ? (same ? "作り直す" : "今の内容で作り直す") : "スマッピーのQRを作る",
        onclick: () => smCreate(d, lines, !!res) }),
      s.busy ? el("span", { class: "spin" }) : null));
  }
  if (s.err) box.append(el("p", { class: "kb-warn", text: s.err }));
  box.append(el("p", { class: "kb-note", text: "JRAのスマッピーで作ります（このMacからJRAへ3回送るだけで、購入にはなりません）。発売機の画面で内容と合計を確かめてから買ってください。QRはスクリーンショットでも保存できます。買ったら下の「買った」で収支に入ります。" }));
  return box;
}

// 投票シートの金額（100円単位）。レースごとに Mac のファイルへ保存する（読めないときはこのブラウザだけ。2026-11-21）。
// アプリからは金額を提案しない。2026-11-22 から、画面では投票内容の行から作る（setUnits は組を直接変えるときの道具）。
const sheetKey = (raceId) => `sheet:${raceId}`;
function getSheet(raceId) {
  const sheet = usRead(sheetKey(raceId));
  return sheet && typeof sheet === "object" && !Array.isArray(sheet) ? sheet : {};
}
function setSheet(raceId, sheet) {
  usWrite(sheetKey(raceId), sheet);
}
function setUnits(raceId, ids, units) {
  const sh = getSheet(raceId);
  for (const id of ids) {
    const v = Math.max(0, Math.min(9999, Math.round(Number(units(sh[id] || 0)) || 0)));
    if (v) sh[id] = v; else delete sh[id];
  }
  setSheet(raceId, sh);
  render();
}
const comboId = (x, c) => `${x.type}:${c.horses.join("-")}`;
const yen = (v) => `${Math.round(v).toLocaleString("ja-JP")}円`;

/* ---------------------------------------------------------------- 「買った」の記録と収支（2026-11-21） */
// ユーザー「いくら負けたか？とかまで記録できるようにしたい」。投票シートは「買うつもり」の金額なので、
// 実際に買ったときだけ「買った」を押してもらい、その時点のシートを写して Mac のファイル（bought:<race_id>）に置く。
// 結果が出たら「収支」で使った額・払戻・差し引き（scripts/pnl.py。通信しない）。押すかどうかは本人が決める。
const boughtKey = (raceId) => `bought:${raceId}`;
function getBought(raceId) {
  const b = usRead(boughtKey(raceId));
  return b && b.bets && typeof b.bets === "object" ? b : null;
}
const sheetBets = (sheet) => Object.fromEntries(Object.entries(sheet || {})
  .filter(([id, v]) => BET_ID.test(id) && Number.isInteger(v) && v > 0));
const betsYen = (bets) => Object.values(bets || {}).reduce((s, v) => s + v * 100, 0);
const signedYen = (v) => (v > 0 ? "+" : v < 0 ? "−" : "±") + yen(Math.abs(v));
function fmtAt(iso) {
  const t = new Date(iso);
  if (!iso || Number.isNaN(t.getTime())) return "";
  const p = new Intl.DateTimeFormat("ja-JP", { timeZone: "Asia/Tokyo", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" }).format(t);
  return p;
}
// 名前は pnlDayLabel（開催日の欄の dayLabel(day, today) と別。同じ名前にすると上書きして開催日の欄が壊れた）
function pnlDayLabel(date) {   // "2026-11-21" → "11/21（土）"
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date || "");
  if (!m) return date || "日付不明";
  const w = "日月火水木金土"[new Date(Date.UTC(+m[1], +m[2] - 1, +m[3])).getUTCDay()];
  return `${+m[2]}/${+m[3]}（${w}）`;
}

function boughtBox(d) {
  const sheet = sheetBets(getSheet(d.race_id));
  const rec = getBought(d.race_id);
  const meta = S.races.find((r) => r.race_id === d.race_id) || {};
  const day = /^\d{8}$/.test(S.date || "") ? `${S.date.slice(0, 4)}-${S.date.slice(4, 6)}-${S.date.slice(6, 8)}` : "";
  const venue = (meta.kaisai || "").replace(/^\d+回|\d+日目/g, "");   // 「4回京都10日目」→「京都」（レースの帯と同じ）
  const label = [venue && meta.R ? `${venue}${meta.R}` : "", d.race_name || meta.name || ""].filter(Boolean).join(" ");
  const n = Object.keys(sheet).length;
  const save = () => { usWrite(boughtKey(d.race_id), { at: new Date().toISOString(), date: day, label, bets: sheet }); render(); };
  const box = el("div", { class: "bought" + (rec ? " done" : "") });
  if (!rec) {
    box.append(
      el("button", { class: "btn primary", disabled: n ? null : "", onclick: save,
        text: n ? `買った（${n}点 ${yen(betsYen(sheet))}を収支に記録）` : "買った（シートに金額を入れると押せます）" }),
      el("span", { class: "meta", text: "実際に買ったときだけ押す。押した時点のシートを記録し、結果が出たら「収支」に払戻と差し引きが出ます。" }));
    return box;
  }
  box.append(el("div", {}, el("b", { text: `収支に記録済み ${Object.keys(rec.bets).length}点 ${yen(betsYen(rec.bets))}` }),
    el("span", { class: "meta", text: ` ${fmtAt(rec.at)}に記録` })));
  const tools = el("div", { class: "bar" });
  if (n && usCanon(rec.bets) !== usCanon(sheet))
    tools.append(el("button", { class: "btn", onclick: save, text: `今のシート（${n}点 ${yen(betsYen(sheet))}）で記録し直す` }));
  tools.append(
    el("button", { class: "btn", text: "収支を見る", onclick: () => showPnl() }),
    el("button", { class: "btn", text: "記録を消す", onclick: () => {
      if (confirm("このレースの「買った」の記録を消しますか？（投票シートの金額は残ります）")) { usWrite(boughtKey(d.race_id), null); render(); }
    } }));
  box.append(tools);
  return box;
}

const PN = { data: null, period: "all", open: new Set(), version: 0 };
async function showPnl() {
  S.view = "pnl";
  ++selectionVersion;
  const version = ++PN.version;
  renderTabs();
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }), " 読み込み中"));
  try {
    // まだ Mac に届いていない「買った」があれば先に送る（収支は Mac のファイルから計算する）。送信中なら終わるまで少し待つ
    for (let i = 0; i < 30 && US.on && (US.posting || Object.keys(US.pending).length); i++) {
      if (US.posting) { await new Promise((ok) => setTimeout(ok, 100)); continue; }
      await usFlush();
      break;   // 送れなければ（つながらないなど）そこでやめて、Mac にある分で計算する
    }
    const j = await api("/api/pnl");
    if (version !== PN.version || S.view !== "pnl") return;
    PN.data = j;
    renderPnl();
  } catch (e) {
    if (version !== PN.version) return;
    $("#main").replaceChildren(el("p", { class: "empty", text: "収支を読めない: " + e.message }), pnlBack());
  }
}
function pnlBack() {
  return el("button", { class: "btn", text: "レースに戻る", onclick: () => {
    S.view = "race"; ++PN.version; renderTabs(); S.cur ? select(S.cur) : loadRaces(); } });
}
// 期間：すべて／今月／先月（日付は記録の開催日）
function pnlInPeriod(date, period) {
  if (period === "all") return true;
  const today = todayJst(), y = +today.slice(0, 4), m = +today.slice(4, 6);
  const [py, pm] = period === "month" ? [y, m] : m === 1 ? [y - 1, 12] : [y, m - 1];
  return (date || "").startsWith(`${py}-${String(pm).padStart(2, "0")}`);
}
function pnlTotals(races) {
  const done = races.filter((r) => r.status === "settled");
  const stake = done.reduce((s, r) => s + r.stake, 0), payout = done.reduce((s, r) => s + r.payout, 0);
  return { races: done.length, hit: done.filter((r) => r.hit).length, stake, payout, net: payout - stake,
    rate: stake ? payout / stake : null, pending: races.length - done.length,
    pendingStake: races.filter((r) => r.status !== "settled").reduce((s, r) => s + r.stake, 0) };
}
const BET_STATUS = { hit: "的中", miss: "外れ", refund: "返還", pending: "結果待ち" };
function renderPnl() {
  const j = PN.data || { races: [] };
  const races = (j.races || []).filter((r) => pnlInPeriod(r.date, PN.period));
  const t = pnlTotals(races);
  const m = $("#main");
  m.replaceChildren();
  const sec = el("section", { class: "pnl" });
  sec.append(el("div", { class: "pnl-head" }, el("h2", { text: "収支" }),
    el("span", { class: "meta", text: "「買った」で記録した馬券の使った額・払戻・差し引き" })));
  sec.append(el("div", { class: "pnl-period", role: "tablist" }, ...[["all", "すべて"], ["month", "今月"], ["last", "先月"]].map(([k, lab]) =>
    el("button", { class: "chipbtn" + (PN.period === k ? " on" : ""), "aria-selected": String(PN.period === k),
      onclick: () => { PN.period = k; renderPnl(); }, text: lab }))));
  sec.append(el("div", { class: "pnl-cards" },
    el("div", { class: "pnl-card big " + (t.net > 0 ? "plus" : t.net < 0 ? "minus" : "") },
      el("span", { text: "差し引き" }), el("b", { text: t.races ? signedYen(t.net) : "—" })),
    el("div", { class: "pnl-card" }, el("span", { text: "使った額" }), el("b", { text: yen(t.stake) })),
    el("div", { class: "pnl-card" }, el("span", { text: "払戻" }), el("b", { text: yen(t.payout) })),
    el("div", { class: "pnl-card" }, el("span", { text: "回収率" }), el("b", { text: t.rate == null ? "—" : `${Math.round(t.rate * 100)}%` })),
    el("div", { class: "pnl-card" }, el("span", { text: "的中" }), el("b", { text: `${t.hit} / ${t.races}レース` }))));
  if (t.pending) sec.append(el("p", { class: "meta", text: `結果待ち ${t.pending}レース（${yen(t.pendingStake)}）は合計に入れていません。そのレースを開くと結果を読み込みます。` }));
  if (!races.length) {
    sec.append(el("p", { class: "empty", text: (j.races || []).length ? "この期間の記録はありません。"
      : "まだ記録がありません。レースの「買い目を組む」で金額を入れ、実際に買ったら「買った」を押すと、ここに収支が出ます。" }));
  }
  const byDay = new Map();
  for (const r of races) { if (!byDay.has(r.date)) byDay.set(r.date, []); byDay.get(r.date).push(r); }
  for (const [date, rs] of byDay) {
    const dt = pnlTotals(rs);
    const day = el("div", { class: "pnl-day" });
    day.append(el("div", { class: "pnl-dayhead" }, el("b", { text: pnlDayLabel(date) }),
      el("span", { class: "meta", text: `${rs.length}レース・使った${yen(dt.stake + dt.pendingStake)}` }),
      el("b", { class: "pnl-net " + (dt.net > 0 ? "plus" : dt.net < 0 ? "minus" : ""), text: dt.races ? signedYen(dt.net) : "結果待ち" })));
    for (const r of rs) {
      const open = PN.open.has(r.race_id);
      const row = el("button", { class: "pnl-race" + (open ? " open" : ""), "aria-expanded": String(open),
        onclick: () => { open ? PN.open.delete(r.race_id) : PN.open.add(r.race_id); renderPnl(); } },
        el("span", { class: "pnl-label", text: r.label }),
        el("span", { class: "pnl-amt", text: r.status === "settled" ? `${yen(r.stake)} → ${yen(r.payout)}` : `${yen(r.stake)} → 結果待ち` }),
        el("b", { class: "pnl-net " + (r.net > 0 ? "plus" : r.net < 0 ? "minus" : ""), text: r.status === "settled" ? signedYen(r.net) : "" }));
      day.append(row);
      if (open) {
        day.append(el("div", { class: "pnl-bets" }, ...r.bets.map((b) => el("div", { class: "pnl-bet " + b.status },
          el("span", { text: `${b.kind} ${b.nums.join(["馬単", "三連単"].includes(b.kind) ? "→" : "-")}` }),
          el("span", { class: "meta", text: `${b.units}口 ${yen(b.stake)}` }),
          el("b", { text: b.status === "hit" ? `${BET_STATUS.hit} ${yen(b.payout)}` : b.status === "refund" ? `${BET_STATUS.refund} ${yen(b.payout)}` : BET_STATUS[b.status] }))),
          el("p", { class: "meta", text: `${fmtAt(r.at)}に記録${r.source ? `・結果は${r.source}` : ""}` })));
      }
    }
    sec.append(day);
  }
  sec.append(el("p", { class: "meta", text: j.note || "" }), pnlBack());
  m.append(sec);
}

// 組ごとの一覧（組んだ形のオッズの結果。組を変えると読む）：印と枠色の馬番・馬名・オッズ（人気・的中確率）・100円の払戻。金額はここでは入れない。
function ticketRows(x, t) {
  const ordered = ["馬単", "三連単"].includes(x.type);
  const wk = x.type === "枠連";   // 枠連の組は枠番（馬名はその枠の馬）
  const rows = [...(x.combos || [])].sort((a, b) => (a.odds ?? Infinity) - (b.odds ?? Infinity));
  // 2026-10-31 ユーザー「買い目が見にくい」→ 手本（netkeibaの投票シート）と同じ見出しを付け、1組を
  // 「組・オッズ・払戻」の1行に。馬名は切らずに組の下へ。順序のない式別は印の順（◎が先頭）。
  const list = el("div", { class: "tk-list" },
    el("div", { class: "tk-head" }, ["買い目", "オッズ", "払戻"].map((s) => el("span", { text: s }))));
  const rank = (u) => MARK_RANK[t.horses?.[u]?.mark] ?? 8;
  for (const c of rows) {
    const shown = ordered ? c.horses : wk ? [...c.horses].sort(byNum) : [...c.horses].sort((a, b) => rank(a) - rank(b) || byNum(a, b));
    const chips = el("div", { class: "tk-horses" });
    shown.forEach((u, i) => {
      const h = wk ? { waku: u } : t.horses?.[u] || {};
      if (i) chips.append(el("span", { class: "tk-sep", text: ordered ? "→" : "−" }));
      chips.append(el("div", { class: "tk-horse" },
        el("span", { class: "tk-mark" + (h.mark === "消" ? " x" : ""), text: h.mark || "" }),
        el("span", { class: `wk tk-num wk${h.waku || 0}`, text: wk ? `${u}枠` : u })));
    });
    const names = el("div", { class: "tk-names", text: wk ? shown.map((u) => `${u}枠 ${t.wakuNames?.[u] || ""}`).join(" − ")
      : shown.map((u) => t.horses?.[u]?.name || u).join(ordered ? " → " : "・") });
    const odds = c.odds == null ? "オッズなし" : c.odds_high ? `${c.odds.toFixed(1)}〜${c.odds_high.toFixed(1)}倍` : `${c.odds.toFixed(1)}倍`;
    const pay = c.odds == null ? null : [c.odds * 100, (c.odds_high || c.odds) * 100];
    const payText = pay ? (pay[1] > pay[0] ? `${yen(pay[0])}〜${yen(pay[1])}` : yen(pay[0])) : "—";
    list.append(el("div", { class: "tk-row" },
      el("div", { class: "tk-left" }, chips, names),
      el("div", { class: "tk-odds" }, el("b", { text: odds }),
        el("span", { class: "meta", text: `${c.ninki ? c.ninki + "番人気・" : ""}的中${(c.prob * 100).toFixed(c.prob < 0.01 ? 2 : 1)}%` +
          (c.prob_market != null ? `（売り場から${(c.prob_market * 100).toFixed(c.prob_market < 0.01 ? 2 : 1)}%）` : "") })),
      el("div", { class: "tk-pay" }, el("span", { class: "meta", text: `100円なら ${payText}` }))));
  }
  return list;
}

/* ---------------------------------------------------------------- 結果（保存済みの結果ページから） */
function resultMap(d) {
  const r = d.result;
  return r && !r.provisional ? new Map((r.rows || []).map((x) => [x.horse_id, x])) : null;
}

function finishTag(h) {
  const r = S.data ? resultMap(S.data)?.get(h.horse_id) : null;
  if (!r) return null;
  const n = Number(r.chakujun);
  return el("span", { class: "fin-res" + (n >= 1 && n <= 3 ? " top" : ""), title: `${r.ninki || "—"}番人気・単勝${r.odds || "—"}倍`,
    text: Number.isFinite(n) && n > 0 ? `${n}着` : r.chakujun || "—" });
}

function resultLine(d) {
  const r = d.result;
  if (!r || r.provisional) return null;
  const byId = new Map(d.horses.map((h) => [h.horse_id, h]));
  const top = (r.rows || []).filter((x) => ["1", "2", "3"].includes(x.chakujun)).sort((a, b) => a.chakujun - b.chakujun);
  // 払戻は式別ごとに「馬番の組」と金額が並ぶ。ワイド・複勝は複数の組があるので組ごとに分ける。
  const size = { 単勝: 1, 複勝: 1, 馬連: 2, ワイド: 2, 馬単: 2, 三連複: 3, 三連単: 3 };
  const pay = ["単勝", "馬連", "ワイド", "馬単", "三連複", "三連単"].filter((k) => r.payout?.[k]).map((k) => {
    const nums = r.payout[k].result || [], yen = r.payout[k].payout || [], n = size[k];
    const sets = [];
    for (let i = 0; i * n < nums.length; i++) sets.push(`${nums.slice(i * n, i * n + n).join("-")} ${yen[i] || ""}`.trim());
    return `${k} ${sets.join("・")}`;
  });
  return el("p", { class: "result-line", text: "結果　" + top.map((x) => `${x.chakujun}着 ${x.umaban} ${byId.get(x.horse_id)?.name || ""}（${x.ninki}番人気）`).join("　") +
    (pay.length ? "　／　" + pay.join("　") : "") });
}

/* ---------------------------------------------------------------- 予想の保存・答え合わせ */
async function lockDay(button) {
  const date = S.date;
  button.disabled = true;
  button.replaceChildren(el("span", { class: "spin" }), " 保存中…");
  try {
    const r = await fetch(`/api/lock?date=${date}`, { method: "POST" }).then((x) => x.json());
    if (r.error) throw new Error(r.reason || r.error);
    const reasons = {};
    for (const s of r.skipped || []) reasons[s.reason] = (reasons[s.reason] || 0) + 1;
    S.lockNote = `${ymd(date)} の予想を保存：${r.n_races}レース` +
      (r.races.length ? `（${r.races.map((x) => `${x.R} ${x.race_name}`).join("、")}）` : "") +
      (Object.keys(reasons).length ? `。保存しなかったレース：${Object.entries(reasons).map(([k, v]) => `${k} ${v}件`).join("／")}` : "");
  } catch (e) {
    S.lockNote = "保存できない: " + e.message;
  }
  render();
}

const MARK_ORDER = ["◎", "○", "▲", "△", "☆", "✓", "消", "印なし"];
function scoreTable(table) {
  const tb = el("tbody");
  for (const mk of MARK_ORDER) {
    const g = table.groups?.[mk];
    if (!g) continue;
    const z = (v) => (v == null ? "—" : `${v > 0 ? "+" : ""}${v.toFixed(2)}`);
    tb.append(el("tr", { class: g.top3_z == null ? "" : g.top3_z >= 2 ? "good" : g.top3_z <= -2 ? "bad" : "" },
      el("td", { text: mk }), el("td", { class: "n", text: String(g.n) }),
      el("td", { class: "n", text: String(g.top3) }), el("td", { class: "n", text: g.top3_expected.toFixed(1) }),
      el("td", { class: "n", text: z(g.top3_z) }),
      el("td", { class: "n", text: String(g.wins) }), el("td", { class: "n", text: g.wins_expected.toFixed(1) }),
      el("td", { class: "n", text: z(g.wins_z) })));
  }
  return el("div", { class: "table-scroll" }, el("table", { class: "pp" },
    thead(["印", "頭数", "3着内", "市場の見込み", "z", "勝利", "市場の見込み", "z"], [1, 2, 3, 4, 5, 6, 7]), tb));
}

async function showScoreboard(fetchResults = false) {
  S.view = "score";
  ++selectionVersion;
  renderTabs();
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }),
    fetchResults ? " 発走後のレースの結果を取得中（1件1.5秒）" : " 集計中"));
  let s;
  try { s = await api(`/api/scoreboard${fetchResults ? "?fetch=1" : ""}`); }
  catch (e) { $("#main").replaceChildren(el("p", { class: "empty", text: "集計できない: " + e.message })); return; }
  if (S.view !== "score") return;
  const m = el("div", { class: "score" });
  m.append(el("div", { class: "rhead" }, el("h2", { text: "答え合わせ" }),
    el("span", { class: "cond", text: s.dates.map((x) => `${x.date} ${x.races}R`).join("　") })));
  m.append(el("p", { class: "note", text: s.note }));
  for (const sys of s.systems) {
    if (!sys.table.races) continue;
    m.append(el("section", { class: "reference-panel" }, el("h3", { text: `${sys.label}　${sys.table.races}レース` }),
      scoreTable(sys.table),
      Object.keys(sys.table.skipped || {}).length ? el("p", { class: "meta", text: "対象外：" + Object.entries(sys.table.skipped).map(([k, v]) => `${k} ${v}件`).join("／") }) : null));
  }
  for (const [pr, who] of [[s.paired_top_pick, "血統エンジン"], [s.paired_top_pick_old, "直す前の血統エンジン"]]) {
    if (pr?.n_races) m.append(el("p", { class: "status-note", text: `同じ${pr.n_races}レースの◎同士：${who} ${pr.reference.wins}勝・3着内${pr.reference.top3}回／主予想（市場） ${pr.main.wins}勝・3着内${pr.main.top3}回（同じ馬だったのは${pr.same_horse}レース）` }));
  }
  const mdTrial = s.md_distance_trial;
  if (mdTrial?.n_races) m.append(el("p", { class: "status-note", text:
    `距離別MDの比較採点（${mdTrial.n_races}レース）。3着内率の誤差は現行 ${mdTrial.current_brier.toFixed(4)} ／ 試算 ${mdTrial.trial_brier.toFixed(4)}（小さいほど良い）。`
    + (mdTrial.paired ? ` ◎がそろう${mdTrial.paired}レースで現行${mdTrial.current_wins}勝、試算${mdTrial.trial_wins}勝。` : "") }));
  const pb = s.probability;
  if (pb?.n_races) m.append(el("p", { class: "status-note", text: `主予想の勝率の当たり具合：${pb.n_races}レースで対数損失 ${pb.logloss?.toFixed(3) ?? "—"}・Brier ${pb.brier?.toFixed(3) ?? "—"}（低いほど良い）` }));
  m.append(el("p", { class: "meta", text: "z は（実数 − 見込み）÷ 偶然のばらつき。3着内の z が +2 以上を緑、−2 以下を赤で示します。区分が多くレースが少ないうちは、色が付いても偶然の可能性があります。" }));
  if (s.pending?.length || s.skipped?.length) {
    m.append(el("p", { class: "meta", text: `結果待ち ${s.pending.length}レース` + (s.skipped.length ? `・照合できない ${s.skipped.length}レース（${[...new Set(s.skipped.map((x) => x.reason))].join("／")}）` : "") }));
  }
  m.append(el("div", { class: "bar" },
    el("button", { class: "btn on", text: "発走後のレースの結果を取得して更新", onclick: () => showScoreboard(true) }),
    el("button", { class: "btn", text: "レースに戻る", onclick: () => { S.view = "race"; S.cur ? select(S.cur) : loadRaces(); } })));
  $("#main").replaceChildren(m);
}

/* ---------------------------------------------------------------- 過去の結果 */
// 2026-11-09 ユーザー「過去のレース結果も見れるようにして データある分でいいから」。
// 開催日の一覧（次の開催だけ・11/2の決定）は変えず、別の画面で見る。保存済みの結果ページを読むだけで通信しない。
// その日の買い方の記録（本線・MD＋エンジン。11/7〜）があれば、発走前の最後の判定と的中を添える。
const P = { days: null, date: "", venue: "", data: null };
let pastVersion = 0;
const PAY_SIZE = { 単勝: 1, 複勝: 1, 枠連: 2, 馬連: 2, ワイド: 2, 馬単: 2, 三連複: 3, 三連単: 3 };
const pastYen = (n) => (n == null ? "" : `${n.toLocaleString("ja-JP")}円`);

function pastDayLabel(x) {
  const d = x.date.replace(/-/g, ""), u = utcDay(d);
  return `${d.slice(0, 4)}/${u.getUTCMonth() + 1}/${u.getUTCDate()}（${WEEKDAYS[u.getUTCDay()]}） ` +
    `${x.venues.map((v) => v.venue).join("・")} ${x.n}R`;
}

async function showPast(date, reloadDays = false) {
  S.view = "past";
  ++selectionVersion;
  const version = ++pastVersion;
  renderTabs();
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }), " 読み込み中"));
  try {
    if (!P.days || reloadDays) P.days = (await api("/api/past-days")).days || [];
    if (version !== pastVersion || S.view !== "past") return;
    if (!P.days.length) {
      $("#main").replaceChildren(el("p", { class: "empty", text: "保存済みの結果がありません。" }), pastBack());
      return;
    }
    const want = date || P.date;
    P.date = P.days.some((x) => x.date === want) ? want : P.days[0].date;
    const j = await api(`/api/past-results?date=${P.date.replace(/-/g, "")}`);
    if (version !== pastVersion || S.view !== "past") return;
    P.data = j;
    if (P.venue && !j.races.some((r) => r.venue === P.venue)) P.venue = "";
    renderPast();
  } catch (e) {
    if (version !== pastVersion) return;
    $("#main").replaceChildren(el("p", { class: "empty", text: "読めない: " + e.message }), pastBack());
  }
}

function pastBack() {
  return el("button", { class: "btn", text: "レースに戻る", onclick: () => {
    S.view = "race"; ++pastVersion; renderTabs(); S.cur ? select(S.cur) : loadRaces(); } });
}

// 払戻の組を「8-11 1,670円（5番人気）」の行に分ける。複勝・ワイド・同着は組が複数。
function payoutRows(p) {
  const n = PAY_SIZE[p.kind] || 1, nums = p.result || [], out = [];
  for (let i = 0; i * n < nums.length; i++)
    out.push({ kind: p.kind, combo: nums.slice(i * n, i * n + n).join(p.kind === "馬単" || p.kind === "三連単" ? "→" : "-"),
      yen: (p.payout || [])[i] || "", ninki: (p.ninki || [])[i] || "" });
  return out;
}

function planOutcome(pl) {
  if (!pl.bets.length) return { cls: "tag", text: `${pl.system} 見送り` };
  if (pl.bets.some((b) => b.hit == null)) return { cls: "tag warn", text: `${pl.system} 結果待ち` };
  const hits = pl.bets.filter((b) => b.hit);
  return hits.length
    ? { cls: "tag g", text: `${pl.system} 的中 ${hits.map((b) => `${b.type}${pastYen(b.yen)}`).join("・")}` }
    : { cls: "tag", text: `${pl.system} 外れ` };
}

function pastSummary(r) {
  const top = r.rows.filter((x) => ["1", "2", "3"].includes(String(x.chakujun)));
  const pick = (k) => (r.payout.find((p) => p.kind === k) ? payoutRows(r.payout.find((p) => p.kind === k)) : []);
  const pays = ["馬連", "馬単"].flatMap((k) => pick(k).map((x) => `${k} ${x.yen}`));
  return el("summary", { class: "past-sum" },
    el("b", { text: `${r.venue}${r.R}R` }), " ", el("span", { text: r.name }),
    r.grade ? el("span", { class: "tag g", text: r.grade }) : null,
    el("span", { class: "meta", text: ` ${r.course.replace(/\s+(芝 ダート|芝|ダート)$/, "")} ${r.baba}${r.n_field ? ` ${r.n_field}頭` : ""}` }),
    r.final ? null : el("span", { class: "tag warn", text: "速報のまま（上位だけ）" }),
    el("span", { class: "past-top", text: top.map((x) => `${x.chakujun}着 ${x.umaban} ${x.name}（${x.ninki || "—"}人）`).join("　") }),
    pays.length ? el("span", { class: "meta", text: pays.join("　") }) : null,
    (r.plans || []).map((pl) => { const o = planOutcome(pl); return el("span", { class: o.cls, text: o.text }); }));
}

function pastBody(r) {
  const plans = r.plans || [];
  const markOf = (pl) => new Map((pl.marks || []).map(([mk, u]) => [String(u), mk]));
  const marks = plans.map((pl) => [pl.system, markOf(pl)]);
  const tb = el("tbody");
  for (const x of r.rows) {
    const n = Number(x.chakujun);
    tb.append(el("tr", { class: n >= 1 && n <= 3 ? "good" : "" },
      el("td", { class: "n", text: x.chakujun || "—" }), el("td", { class: "n", text: x.waku || "" }),
      el("td", { class: "n", text: x.umaban || "" }),
      marks.map(([, m]) => el("td", { text: m.get(String(x.umaban)) || "" })),
      el("td", { text: x.name || "" }), el("td", { text: x.sexage || "" }), el("td", { class: "n", text: x.kinryo || "" }),
      el("td", { text: x.jockey || "" }), el("td", { class: "n", text: x.time || "" }), el("td", { class: "n", text: x.last3f || "" }),
      el("td", { class: "n", text: x.ninki || "" }), el("td", { class: "n", text: x.odds || "" }), el("td", { class: "n", text: x.weight || "" })));
  }
  const heads = ["着", "枠", "馬番", ...marks.map(([s]) => s), "馬名", "性齢", "斤量", "騎手", "タイム", "上り", "人気", "単勝", "馬体重"];
  const k = marks.length;
  const body = el("div", { class: "past-body" },
    el("div", { class: "table-scroll" }, el("table", { class: "pp" },
      thead(heads, [0, 1, 2, 5 + k, 7 + k, 8 + k, 9 + k, 10 + k, 11 + k]), tb)));
  if (r.corners?.length)
    body.append(el("div", { class: "past-corners" }, r.corners.map((c) => el("p", { class: "meta", text: `${c.corner}　${c.order}` }))));
  const pb = el("tbody");
  for (const p of r.payout) for (const x of payoutRows(p))
    pb.append(el("tr", {}, el("td", { text: x.kind }), el("td", { text: x.combo }), el("td", { class: "n", text: x.yen }),
      el("td", { class: "n", text: x.ninki ? x.ninki.replace(/人気$/, "") + "人気" : "" })));
  if (r.payout.length)
    body.append(el("div", { class: "table-scroll" }, el("table", { class: "pp past-pay" }, thead(["式別", "組", "払戻", "人気"], [2, 3]), pb)));
  for (const pl of plans) {
    const t = /T(\d{2}:\d{2})/.exec(pl.decided_at || "");
    body.append(el("p", { class: "status-note", text:
      `${pl.system}（${pl.label}${t ? `・${t[1]}に確定` : ""}）　印 ${(pl.marks || []).map(([mk, u]) => `${mk}${u}`).join(" ") || "なし"}` +
      (pl.bets.length ? `　買い目 ${pl.bets.map((b) => `${b.type}${b.umaban.join(b.type === "馬単" ? "→" : "-")}${b.hit ? `（的中 ${pastYen(b.yen)}）` : ""}`).join("　")}` : "　買い目なし（見送り）") }));
  }
  return body;
}

function renderPast() {
  const j = P.data, days = P.days || [];
  const i = days.findIndex((x) => x.date === P.date);
  const m = el("div", { class: "past" });
  const sel = el("select", { "aria-label": "過去の開催日", onchange: (e) => showPast(e.target.value) },
    days.map((x) => el("option", { value: x.date, text: pastDayLabel(x) })));
  sel.value = P.date;
  const venues = [...new Set(j.races.map((r) => r.venue))];
  m.append(el("div", { class: "rhead" }, el("h2", { text: "過去の結果" }),
    el("span", { class: "cond", text: `保存済みの結果がある ${days.length}日` })));
  m.append(el("div", { class: "bar" },
    el("button", { class: "btn nav", text: "‹", title: "前の日", "aria-label": "前の日", disabled: i >= days.length - 1 ? "" : null,
      onclick: () => i < days.length - 1 && showPast(days[i + 1].date) }),
    sel,
    el("button", { class: "btn nav", text: "›", title: "次の日", "aria-label": "次の日", disabled: i <= 0 ? "" : null,
      onclick: () => i > 0 && showPast(days[i - 1].date) }),
    el("span", { class: "sep" }),
    ["", ...venues].map((v) => el("button", { class: "btn" + (P.venue === v ? " on" : ""), text: v || "すべて",
      onclick: () => { P.venue = v; renderPast(); } })),
    pastBack()));
  const races = j.races.filter((r) => !P.venue || r.venue === P.venue);
  // その日の買い方の記録のまとめ（記録がある日だけ）
  const sums = new Map();
  for (const r of races) for (const pl of r.plans || []) {
    const s = sums.get(pl.system) || sums.set(pl.system, { races: 0, bought: 0, hit: 0 }).get(pl.system);
    s.races++;
    if (pl.bets.length) s.bought++;
    if (pl.bets.some((b) => b.hit)) s.hit++;
  }
  if (sums.size)
    m.append(el("p", { class: "status-note", text: "その日の記録　" + [...sums].map(([k, s]) =>
      `${k}：${s.races}レース中 買い${s.bought}・的中${s.hit}`).join("　") + "（発走前の最後の判定。的中は馬連か馬単のどちらか）" }));
  m.append(el("p", { class: "meta past-note", text: j.note }));
  const list = el("div", { class: "past-list" });
  for (const r of races) {
    if (r.error) { list.append(el("p", { class: "meta", text: `${r.venue}${r.R}R ${r.name}：読めない（${r.error}）` })); continue; }
    const box = el("details", { class: "past-race" }, pastSummary(r));
    let filled = false;
    // 中身は開いたときに作る（1日36レースの表を先に作らない）
    box.addEventListener("toggle", () => { if (!filled && box.open) { filled = true; box.append(pastBody(r)); } });
    list.append(box);
  }
  m.append(list);
  $("#main").replaceChildren(m);
}

/* ---------------------------------------------------------------- 書籍の種牡馬ランキング */
// 2026-11-09 ユーザー提供MD（書籍 p.250・252〜255）。参考表示だけで、主予想の確率・血統エンジンの点・印には使わない。
// 資料のあと（7/4〜11/7 の JRA 公式の結果）では、どの表も人気からの見込みどおりだった（debug/2026-11-09/sire-rankings）。
const chkText = (c) => (c ? `勝ち${c.win.act}（人気からの見込み${c.win.exp}）・連対${c.ren.act}（${c.ren.exp}）・3着内${c.top3.act}（${c.top3.exp}）` : "");

function sireRankPanel(r) {
  const panel = el("section", { class: "reference-panel sire-rank" },
    el("h3", { text: `書籍の種牡馬ランク　${r.cell}（${r.page}）` }));
  const hit = r.rows.filter((x) => x.runners.length);
  panel.append(el("p", { class: "meta", text: hit.length
    ? "出走馬の父：" + hit.map((x) => `${x.rank}位 ${x.sire} → ${x.runners.map((h) => `${h.umaban || "—"} ${h.name}`).join("・")}`).join("　／　")
    : "出走馬の父はベスト10にいません。" }));
  const tb = el("tbody");
  for (const x of r.rows)
    tb.append(el("tr", { class: x.runners.length ? "good" : "" },
      el("td", { class: "n", text: String(x.rank) }), el("td", { text: x.sire }), el("td", { class: "n", text: x.record }),
      el("td", { class: "n", text: x.win }), el("td", { class: "n", text: x.ren }), el("td", { class: "n", text: x.fuku }),
      el("td", { class: "n", text: x.graded == null ? "—" : String(x.graded) }),
      el("td", { text: x.runners.map((h) => `${h.umaban || "—"} ${h.name}`).join("・") })));
  const more = el("details", { class: "knowledge" }, el("summary", { text: "ベスト10の表を見る" }),
    el("div", { class: "table-scroll" }, el("table", { class: "pp" },
      thead(["順位", "種牡馬", "着別度数", "勝率", "連対率", "複勝率", "重賞勝", "今日の産駒"], [0, 2, 3, 4, 5, 6]), tb)));
  if (r.memo) more.append(el("p", { class: "meta", text: "MEMO（書籍）：" + r.memo }));
  more.append(el("p", { class: "meta", text: `集計期間 ${r.period}（書籍）。` + r.note }));
  panel.append(more);
  if (r.checked || r.checked_all)
    panel.append(el("p", { class: "meta", text: `資料のあと（${r.checked_period || "7月以降"}・JRA公式）：` +
      (r.checked ? `このコースのベスト10の産駒${r.checked.n}頭で ${chkText(r.checked)}。` : "") +
      (r.checked_all ? `4場の12コース合わせて${r.checked_all.n}頭で ${chkText(r.checked_all)}。人気どおりで、上乗せは見えません。` : "") }));
  return panel;
}

function sireRankLines(x) {
  const out = [el("h4", { text: "書籍の種牡馬ランキング（p.250〜255・参考）" })];
  if (x.course) out.push(el("p", { class: "meta", text:
    `${x.course.cell} ${x.course.rank}位（${x.course.page}）　${x.course.record}　勝率${x.course.win}・連対率${x.course.ren}・複勝率${x.course.fuku}` }));
  if (x.elsewhere?.length) out.push(el("p", { class: "meta", text: "ほかのコース：" +
    x.elsewhere.map((e) => `${e.cell} ${e.rank}位`).join("・") }));
  const today = (a) => (a === true ? "今日は当てはまる" : a === false ? "今日は当てはまらない" : "今日は未確定");
  const order = (a) => (a === true ? 0 : a == null ? 1 : 2);
  for (const r of [...(x.ratio || [])].sort((a, b) => order(a.applies) - order(b.applies) || a.rank - b.rank))
    out.push(el("p", { class: "meta" + (r.applies === true ? " rank-on" : ""), text:
      `${r.table} ${r.rank}位 ${r.rate}（${r.means}：${r.part}/${r.all}勝）　${today(r.applies)}` }));
  out.push(el("p", { class: "meta", text: x.note }));
  return out;
}

function distanceStats(label, stats) {
  const rate = Number.isFinite(stats.top3_rate) ? `${(stats.top3_rate * 100).toFixed(1)}%` : "未取得";
  const rel = Number.isFinite(stats.rel) ? `${stats.rel.toFixed(2)}倍` : "未取得";
  return `${label} ${stats.band || "距離帯未取得"} ${Number.isFinite(stats.n) ? stats.n + "走" : "走数未取得"} 3着内率${rate}（平均比 ${rel}）`;
}

function finBox(past) {
  const f = el("span", { class: "fin" });
  if (!past || !past.length) { f.append(el("i", { text: "新" })); return f; }
  for (const p of past.slice(0, 5)) {
    const c = p.chakujun;
    f.append(el("i", {
      class: c === 1 ? "w" : c && c <= 3 ? "p" : c && c >= 10 ? "x" : "",
      title: `${p.date} ${p.place} ${p.race_name} ${p.surface}${p.distance} ${c}着`,
      text: c ? String(c) : (p.chakujun_raw || "-"),
    }));
  }
  return f;
}

function badges(h) {
  const out = [];
  for (const x of h.hits || []) {
    if (!x.weighted_effect) continue;
    out.push(el("span", {
      class: "bd " + (x.weighted_effect > 0 ? "plus" : "minus"),
      title: `${x.claim}\n${x.source} / ${x.why}`,
      text: `${x.claim.slice(0, 22)}${x.claim.length > 22 ? "…" : ""} ${x.weighted_effect > 0 ? "+" : ""}${x.weighted_effect}`,
    }));
  }
  const w = h.weight || {};
  if (w.weight_signal && w.weight_signal !== "体重差なし" && w.n_good >= 2)
    out.push(el("span", { class: "bd info", title: `好走時 ${w.good_weight_mean}kg / 凡走時 ${w.bad_weight_mean}kg`, text: w.weight_signal }));
  // 距離帯は「今回の距離±200m・同じ路面・近5走」（past.features）。どの範囲かを書かないと、
  // 2600m実績のある馬が3000mで「未経験」と出たときに矛盾して見える。
  const dist = S.data?.context?.distance;
  const band = Number.isFinite(dist) ? `${dist - 200}〜${dist + 200}m` : "同距離帯";
  if (h.near_dist_runs === 0) out.push(el("span", { class: "bd minus", title: "今回の距離±200m・同じ路面・近5走で集計", text: `近5走に${band}の出走なし` }));
  else if (h.near_dist_in3 >= 2) out.push(el("span", { class: "bd plus", title: "今回の距離±200m・同じ路面・近5走で集計", text: `${band}で3着内${h.near_dist_in3}回（近5走）` }));
  if (h.same_venue_best === 1) out.push(el("span", { class: "bd plus", text: "同場で勝ち鞍" }));
  if (h.double_digit_count >= 3) out.push(el("span", { class: "bd minus", text: `二桁着順${h.double_digit_count}回` }));
  // 母父この距離の札は 2026-11-29 に外した（ユーザー「機能してないと思う 邪魔かも」→ 2年分で人気どおり。エンジンの消・穴からも外した）。
  // 母父の距離別は馬の詳細の「距離別成績（netkeiba全期間）」に表示だけ残す。
  for (const [lab, st] of [["父", h.sire_stats]]) {
    if (!st || st.n < 100 || !Number.isFinite(st.rel) || !Number.isFinite(st.top3_rate)) continue;
    if (st.rel >= 1.10) out.push(el("span", { class: "bd plus", title: `${st.band} ${st.n}走 複勝${(st.top3_rate*100).toFixed(1)}%`, text: `${lab}この距離○ ${st.rel.toFixed(2)}` }));
    else if (st.rel <= 0.90) out.push(el("span", { class: "bd minus", title: `${st.band} ${st.n}走 複勝${(st.top3_rate*100).toFixed(1)}%`, text: `${lab}この距離× ${st.rel.toFixed(2)}` }));
  }
  return out;
}

function render() {
  const d = S.data, c = d.context || {};
  const status = d.race_status;
  const m = $("#main");
  m.replaceChildren();
  const meta = S.races.find((x) => x.race_id === d.race_id) || {};

  m.append(el("div", { class: "rhead" },
    el("h2", { text: d.race_name || meta.name }),
    el("span", { class: "cond", text: `${c.venue || ""} ${c.surface || ""}${c.distance || ""}m　${meta.time || ""}　${status?.count_label || meta.count || ""}` }),
    c.grade ? el("span", { class: "tag g", text: c.grade }) : null,
    el("span", { class: "tag", text: d.horse_data_source === "keibalab" ? "馬情報：競馬ラボ" : "馬情報：旧保存データ" }),
    d.card_update?.status === "current" ? el("span", { class: "tag", text: "当日出馬表：更新済み" }) : null,
    status ? el("span", { class: "tag" + (status.phase === "card_ready" ? "" : " warn"), text: status.label })
      : d.waku_confirmed === false ? el("span", { class: "tag warn", text: "枠順未確定" }) : null,
    status?.odds_label ? el("span", { class: "tag", text: status.odds_label })
      : d.has_odds ? el("span", { class: "tag", text: `オッズ ${d.odds_meta.status === "yoso" ? "前日予想" : d.odds_meta.status}` })
               : el("span", { class: "tag warn", text: "オッズ未発売" }),
    c.baba_official ? el("span", { class: "tag", text: `馬場：${c.baba_official}` }) : null,
    d.result?.provisional ? el("span", { class: "tag warn", text: d.result.posted === false ? "結果待ち" : "結果は速報中" })
      : d.result ? el("span", { class: "tag g", text: "結果確定" }) : null));
  const rl = resultLine(d);
  if (rl) m.append(rl);
  else if (d.result?.provisional || (!d.result && raceDone(meta)))
    m.append(el("p", { class: "status-note", text: "結果は発走から10分ほどで確定します。「出馬表・オッズを更新」で読み直します（未確定のあいだは1分おきに取り直し）。" }));
  for (const note of status?.notes || []) m.append(el("p", { class: "status-note", text: note }));

  m.append(predictionPanel(d));
  const participation = participationPanel(d);
  if (participation) m.append(participation);
  if (S.form && S.form.race_id === d.race_id) m.append(formationPanel(d));
  if (d.race_notes) {
    m.append(el("p", { class: "note", text: `${d.race_notes.title}。各馬の詳細で実績と照合しています。${d.race_notes.warning}` }));
    const source = el("details", { class: "knowledge" }, el("summary", { text: "提供された傾向を読む" }));
    for (const claim of d.race_notes.claims || []) source.append(el("p", { class: "meta", text: claim.claim }));
    m.append(source);
  }
  if (d.reference_notes?.references?.length || d.reference_notes?.warnings?.length) m.append(referencePanel(d.reference_notes));
  if (d.sire_rankings) m.append(sireRankPanel(d.sire_rankings));
  const sorts = [["umaban", "馬番"], ["ninki", "人気"], ["recent", "近走"], ["engine", "血統エンジン"], ["ai", "市場"]];
  if (d.horses.some((h) => h.md_distance_trial)) sorts.push(["md_distance", "距離別MD試算"]);
  m.append(el("div", { class: "bar" },
    sorts.map(([k, lab]) => el("button", {
      class: "btn" + (S.sort === k ? " on" : ""), onclick: () => { S.sort = k; render(); }, text: lab })),
    el("span", { class: "sep" }),
    el("button", { class: "btn" + (S.form?.race_id === d.race_id ? " on" : ""), text: "買い目を組む（投票シート）",
      disabled: d.horses.some((h) => h.umaban) ? null : "", title: d.horses.some((h) => h.umaban) ? null : "馬番が決まると組めます",
      onclick: () => (S.form?.race_id === d.race_id ? (S.form = null, render()) : openForm(d)) })));
  // データの更新・保存は計算と分けて、控えめな2行目に置く。
  m.append(el("div", { class: "bar tools" },
    el("button", { class: "btn", text: "出馬表・オッズを更新", onclick: () => select(d.race_id) }),
    el("button", { class: "btn", text: "出馬表・馬情報を再同期",
      onclick: (ev) => syncRace(d.race_id, ev.currentTarget) }),
    el("button", { class: "btn", text: "この日の予想を保存（発走前のみ）", title: "発走前で、実オッズによる主予想ができたレースだけを保存します。答え合わせに使います。",
      onclick: (ev) => lockDay(ev.currentTarget) })));
  if (S.lockNote) m.append(el("p", { class: "status-note", text: S.lockNote }));

  const hs = [...d.horses];
  const key = {
    umaban: (x) => Number(x.umaban || x.order || 99),
    ninki: (x) => (x.odds == null ? 9999 : x.odds),
    recent: (x) => (x.avg_finish5 == null ? 99 : x.avg_finish5),
    ai: (x) => -((x.ai && x.ai.pts) || 0),
    engine: (x) => -((x.form_ai && x.form_ai.pts) ?? -99),
    md_distance: (x) => -(x.md_distance_trial?.pts ?? -99),
  }[S.sort] || ((x) => Number(x.umaban || x.order || 99));
  hs.sort((a, b) => key(a) - key(b));
  m.append(paperTable(hs, c));
}

/* ---------------------------------------------------------------- 新聞の馬柱（1頭1行、近5走を横に） */

// 近走：中央の走（h.past・点や印の材料）と、中央以外（海外・地方）の走（h.past_abroad・表示だけ）を日付の新しい順に。
// 2026-11-27 ユーザー「海外馬の戦績がうまく反映されてないよ」：海外調教馬は中央の走がなく、近走が空・「新」に見えていた。
// 同じ日・同じレース名は1つにする（中央の走を残す）。
function pastAll(h) {
  const out = [...(h.past || [])];
  const seen = new Set(out.map((p) => `${p.date}|${p.race_name}`));
  for (const p of h.past_abroad || []) if (!seen.has(`${p.date}|${p.race_name}`)) out.push(p);
  return out.sort((a, b) => String(b.date || "").localeCompare(String(a.date || "")));
}
function pastCell(p) {
  if (!p) return el("td", { class: "past none", text: "" });
  const fin = Number(p.chakujun);
  const top = fin >= 1 && fin <= 3;
  const md = (p.date || "").slice(5).replace("-", "/");
  return el("td", { class: "past" + (top ? " top" : "") + (fin === 1 ? " win" : "") + (p.abroad ? " abroad" : ""),
    title: p.abroad ? `${p.region || "中央以外"}の走（表示だけ。点・印・力の点には入っていない）` : null },
    el("div", { class: "p1" }, el("span", { text: `${md} ${p.place || ""}` }), p.abroad ? el("span", { class: "rg", text: p.region || "中央以外" }) : null),
    el("div", { class: "p2", text: (p.race_name || "").replace(/\((GI{1,3}|G[ⅠⅡⅢ]|L|OP)\)/, " $1") }),
    el("div", { class: "p3", text: `${p.surface || ""}${p.distance || ""} ${p.baba || ""} ${p.n_field ? p.n_field + "頭" : ""}${p.umaban ? p.umaban + "番" : ""}` }),
    el("div", { class: "p4" }, el("b", { text: Number.isFinite(fin) && fin > 0 ? `${fin}着` : (p.chakujun_raw || "—") }),
      el("span", { text: p.ninki ? ` ${p.ninki}人` : "" })),
    el("div", { class: "p5", text: `${p.time || ""}${p.last3f ? ` 上${p.last3f}` : ""}` }),
    el("div", { class: "p6", text: `${p.passage || ""} ${(p.jockey || "").slice(0, 3)}` }),
    el("div", { class: "p7", text: `${p.weight ? `${p.weight}${pastWeightDiff(p.weight_diff)}` : ""} ${p.rival ? (fin === 1 ? "2着" : "1着") + (p.rival || "").slice(0, 5) : ""} ${pastMargin(p)}` }));
}

// 着差。海外・地方の走は netkeiba の馬柱に着差が無く 0 で入るので出さない（2026-11-27：海外の走の下に「0」と出ていた）。
function pastMargin(p) {
  if (p.margin == null || (p.abroad && Number(p.margin) === 0)) return "";
  return `${p.margin > 0 ? "+" : ""}${p.margin}`;
}
// 近走の馬体重の増減。増減の無い走（デビュー戦・転入初戦など）は括弧ごと出さない（2026-11-13：「442()」と出ていた）。
function pastWeightDiff(diff) {
  if (diff == null || diff === "") return "";
  const n = Number(diff);
  return Number.isFinite(n) ? `(${n > 0 ? "+" : ""}${n})` : "";
}

// 産駒資料の大きい数字は「この馬の人気の区分での産駒の3着内率」（資料の人気別の表）。2026-11-18 ユーザー「MDはその産駒の
// 人気ごとにどれくらいの確率でくるか？っていうものなのに、血統エンジンは一律で〇〇は四十四%」。
// 2026-11-20 ユーザー「ダッシュボードの表記の人気問わずは本当にいいのか？」「データが十分なのに使いこなせてない」：
//  ・予想オッズの間も予想の人気で人気別の行を引き「予想N番人気」と書く（10/25〜11/15 の122レースで予想と確定の人気の区分の一致は66〜72%）。
//  ・並べて「人気だけなら」＝2年分6,807レースの人気の順位×頭数の3着内率（父を問わない）。資料の行との差がその父の違い。
//  ・人気がまだ無い（枠順の前）は、その父の人気別の行を区分ごとに並べる。
//  ・人気を問わない目安（父の産駒全体×条件の係数）は馬柱から外す。9/12〜11/15 の13日3,421頭で当てる力 AUC 0.60
//    （人気別の行 0.76・人気だけ 0.80）。区分ごとの平均は 32/29/26/24%、実際は 67/40/19/4%（debug/2026-11-20/md-display/analyze.md）。
//    馬の詳細に「条件の係数を掛けた目安」として残す（血統エンジンの点はこの値）。
const pct0 = (v) => `${(v * 100).toFixed(0)}%`;
const shortGroup = (g) => String(g || "").replace("番人気以下", "〜").replace("番人気", "").replace("人気〜", "〜").replace("人気", "");
function popRankText(b) {
  return b?.ninki_used ? `${b.popularity_source === "forecast" ? "予想" : ""}${b.ninki_used}番人気` : "";
}
function popBaseLine(base) {
  if (base?.top3 == null) return null;
  return el("div", { class: "meta mdbase", text: `人気だけなら ${pct0(base.top3)}（${base.field_label}）` });
}
// 人気の区分×路面×距離帯の同時集計（2026-11-21）。資料の人気別の表と距離別の表は別々の表で、2番人気以下は「この人気の区分で
// 今日の路面・距離帯」の行がなかった（Codex の再調査）。資料の2つの表を作ったのと同じ出走から同時に数えた行
// （data/md_joint.json・scripts/md_joint.py。2つの表の合計と一致する39頭）。表示だけ：点・印には使わない
// （2025・2026年の確定オッズで上乗せ0、当たり方は人気別の行と同じくらい〔AUC 0.773 対 0.771〕。debug/2026-11-21/md-joint/REPORT.md）。
const surfShort = (s) => (s === "ダート" ? "ダ" : s || "");
// 1番人気の行は資料の「1番人気 距離別成績」の行（同じ出走・同じ帯・同じ数字）なので、馬柱でも馬の詳細でも重ねない
const jointSameAsFav = (b, j) => j?.group === "1番人気" && b?.fav?.top3 != null && b.fav.band === j.band && b.fav.surface === j.surface;
function jointLine(b) {
  const j = b?.joint;
  if (!j?.row?.n || jointSameAsFav(b, j)) return null;
  const fc = b.popularity_source === "forecast" ? "予想" : "";
  const other = j.other?.n ? `・他の距離 ${pct0(j.other.top3)}（${j.other.n}走）` : "";
  return el("div", { class: "meta mdjoint", text: `${fc}${j.group}×${surfShort(j.surface)}${j.band} ${pct0(j.row.top3)}（${j.row.n}走${j.row.n < 30 ? "・少数" : ""}）${other}` });
}
function mdDistanceText(row) {
  return `${row.surface}${row.band} ${(row.rate * 100).toFixed(1)}%（${row.n}走）`
    + (row.other == null ? "" : ` ／ 同じ路面の他距離帯 ${(row.other * 100).toFixed(1)}%（${row.other_n}走）`);
}
function mdConditionDetails(info, trial, current, forecast) {
  if (!info && !trial) return null;
  const details = el("details", { class: "knowledge md-conditions", open: "" },
    el("summary", { text: "今日の条件と産駒資料" }));
  if (info?.favorite) details.append(el("p", { class: "meta", text: `${forecast ? "予想" : ""}1番人気の3着内　${mdDistanceText(info.favorite)}` }));
  if (info?.distance) details.append(el("p", { class: "meta", text: `全人気の3着内　${mdDistanceText(info.distance)}` }));
  if (info?.sex_course) details.append(el("p", { class: "meta", text: `性別ごとの最適コースに一致　${info.sex_course}` }));
  if (info?.passages?.length) {
    details.append(el("ul", { class: "book-notes" }, info.passages.map((x) =>
      el("li", { text: `${forecast && x.condition.includes("1番人気") ? "予想" : ""}${x.condition}。「${x.excerpt}」（${x.section}）` }))));
  }
  if (trial) {
    const line = (x) => `${x.mark || "無印"} ${x.pts}点・3着内 ${pct0(x.p_top3)}`;
    details.append(el("p", { class: "meta" }, el("b", { text: "距離別MDでの比較採点" }),
      `　試算 ${line(trial)}${current ? " ／ 現行 " + line(current) : ""}`));
    details.append(el("p", { class: "meta", text: "試算は同じ路面の距離帯の実測を使い、走数が少ないほど同じ路面の産駒全体の率に寄せます。" }));
  }
  return details;
}
function mdCell(h) {
  const b = h.sire_book;
  if (!b) return el("td", { class: "mdc none" }, el("span", { class: "meta", text: "資料なし" }), popBaseLine(h.pop_top3_base));
  const items = [["venue", (x) => `${S.data?.context?.venue || ""}`], ["distance", (x) => x.band], ["baba", (x) => x.state], ["class", (x) => x.class]];
  const pp = b.popularity, fc = b.popularity_source === "forecast", rk = popRankText(b);
  const table = (b.tables?.popularity || []).filter((x) => x?.top3 != null);
  // 1番人気の馬は資料の「1番人気 距離別成績」（人気×距離の一番細かい行）も添える。人気別の表がない父（6頭）はこれを大きく出す。
  const fav = b.fav?.top3 != null ? b.fav : null;
  const favLine = fav ? el("div", { class: "meta", text: `1番人気・${fav.surface || ""}${fav.band || ""} ${pct0(fav.top3)}（${fav.n}走${fav.n < 30 ? "・少数" : ""}）` }) : null;
  let head;
  if (fav && h.md_conditions?.favorite) {
    head = [el("div", { class: "mdbig" + (fc ? " provisional" : "") }, el("b", { text: pct0(fav.top3) }),
      el("span", { class: "meta", text: ` 3着内（${fc ? "予想" : ""}1番人気・${fav.surface}${fav.band}）` })),
      el("div", { class: "meta", text: `${fav.n}走${fav.n < 30 ? "（少数）" : ""}${fav.win != null ? `・勝率${pct0(fav.win)}` : ""}` })];
    if (pp?.top3 != null) head.push(el("div", { class: "meta", text: `1番人気の全距離 ${pct0(pp.top3)}（${pp.n}走）` }));
  } else if (pp?.top3 != null) {
    // 簡易版の「5人気〜」は5番人気から最下位までをまとめた率（11/21 マイルCS 予想17番人気で13%、人気だけなら1%）。まとめた行だと書く。
    const lump = pp.group === "5人気〜" ? "・5番人気以下まとめ" : "";
    head = [el("div", { class: "mdbig" + (fc ? " provisional" : "") }, el("b", { text: pct0(pp.top3) }), el("span", { class: "meta", text: ` 3着内（${rk ? `${rk}→` : ""}${pp.group}の行${lump}）` })),
      el("div", { class: "meta", text: `${pp.n}走${pp.n < 30 ? "（少数）" : ""}・勝率${((pp.win || 0) * 100).toFixed(0)}%` }), favLine];
  } else if (fav) {
    head = [el("div", { class: "mdbig" + (fc ? " provisional" : "") }, el("b", { text: pct0(fav.top3) }),
      el("span", { class: "meta", text: ` 3着内（${rk ? `${rk}→` : ""}1番人気・${fav.surface || ""}${fav.band || ""}の行）` })),
      el("div", { class: "meta", text: `${fav.n}走${fav.n < 30 ? "（少数）" : ""}${fav.win != null ? `・勝率${(fav.win * 100).toFixed(0)}%` : ""}` })];
  } else if (table.length) {
    head = [el("div", { class: "mdrows" }, ...table.map((x) => el("span", { text: `${shortGroup(x.group)} ${pct0(x.top3)}` }))),
      el("div", { class: "meta", text: rk ? `${rk}（人気別の行が引けない）` : "3着内（人気別の行）・人気が出たらこの馬の行" })];
  } else {
    head = [el("div", { class: "meta", text: (b.tables?.fav_distance || []).length ? "人気別の表なし（1番人気の表だけ）" : "人気別の表なし" })];
  }
  return el("td", { class: "mdc" },
    ...head,
    jointLine(b),
    h.md_conditions?.distance ? el("div", { class: "meta", text: `全人気・${h.md_conditions.distance.surface}${h.md_conditions.distance.band} ${pct0(h.md_conditions.distance.rate)}（${h.md_conditions.distance.n}走）` }) : null,
    h.md_conditions?.passages?.length ? el("div", { class: "meta", text: `本文一致 ${h.md_conditions.passages.length}件` }) : null,
    S.sort === "md_distance" && h.md_distance_trial ? el("div", { class: "meta", text: `試算 ${h.md_distance_trial.mark || "無印"} ${h.md_distance_trial.pts}点` }) : null,
    popBaseLine(h.pop_top3_base),
    el("div", { class: "meta", text: `${b.name}産駒` }),
    ...items.filter(([k]) => b[k]?.rel_adj != null).map(([k, lab]) => {
      const r = b[k].rel_adj;
      return el("div", { class: "rel " + (r >= 1.03 ? "up" : r <= 0.97 ? "down" : "") ,
        text: `${lab(b[k])} ${r.toFixed(2)}${b[k].scoring_eligible === false ? " 参考" : ""}` });
    }));
}

function paperTable(hs, ctx) {
  const fm = S.data ? forecastMarks(S.data) : new Map();
  const author = (S.data && latestForecast(S.data)?.author) || "Claude";
  const odds = hs.map((h) => h.odds).filter((x) => x).sort((a, b) => a - b);
  const head = el("tr", {}, ["枠番", author, "血統", "市場", "馬名・血統・騎手", "オッズ", "産駒資料", "前走", "2走前", "3走前", "4走前", "5走前"]
    .map((t, k) => el("th", { class: k >= 1 && k <= 3 ? "mk-h" : "", text: t })));
  const body = el("tbody");
  for (const h of hs) {
    const mark = (m) => el("td", { class: "mkc" + (m === "◎" ? " hon" : "") + (m === "消" ? " x" : ""), text: m || "" });
    const nk = h.odds ? odds.indexOf(h.odds) + 1 : null;
    const nameCell = el("td", { class: "namec" },
      el("div", { class: "nm2" }, el("b", { text: h.name }),
        h.runner_status && h.runner_status !== "entered" ? el("span", { class: "tag warn", text: h.runner_status_raw || "出走取消・除外" }) : null,
        finishTag(h)),
      el("div", { class: "ped", text: `父 ${h.sire || "?"}　母父 ${h.bms || "?"}` }),
      siblingLine(h),
      sexLine(h),
      el("div", { class: "meta", text: `${h.sexage} ${h.kinryo}　${h.jockey}　${h.trainer}` }),
      trainerLine(h),
      el("div", { class: "meta", text: [h.kyakushitsu ? `脚質${h.kyakushitsu}` : "", h.interval || "",
        Number.isFinite(h.today_weight) && h.today_weight > 0 ? `当日${h.today_weight}kg(${h.today_weight_diff > 0 ? "+" : ""}${h.today_weight_diff ?? "?"})` : "当日馬体重：未取得"].filter(Boolean).join("　") }),
      el("div", { class: "badges" }, badges(h)),
      el("div", { class: "yours" }, el("span", { class: "meta", text: "あなたの印 " }), markPicker(h)));
    const tr = el("tr", { class: "row" + (h.runner_status && h.runner_status !== "entered" ? " gone" : "") },
      el("td", { class: "wkc" }, el("div", { class: "wk " + (h.waku ? `wk${h.waku}` : "wk0"), text: h.umaban || "—" })),
      mark(fm.get(h.horse_id)), mark(h.form_ai?.mark), mark(h.ai?.mark),
      nameCell,
      el("td", { class: "oddsc" }, el("b", { text: fmtOdds(h.odds) }), el("div", { class: "meta", text: nk ? `${nk}人気` : "" }), marketTag(h)),
      mdCell(h),
      ...[0, 1, 2, 3, 4].map((i) => pastCell(pastAll(h)[i])));
    nameCell.addEventListener("click", (e) => {
      if (e.target.closest(".mk") || e.target.closest("a")) return;
      const next = tr.nextSibling;
      if (next && next.className === "detail-row") { next.remove(); tr.classList.remove("open"); return; }
      const td = el("td", { colspan: "12" });
      const dr = el("tr", { class: "detail-row" }, td);
      tr.after(dr); tr.classList.add("open");
      toggle(td, h, ctx);
    });
    body.append(tr);
  }
  return el("div", { class: "table-scroll paper-wrap" }, el("table", { class: "paper" }, el("thead", {}, head), body));
}

// 厩舎（調教師）の競馬場別の成績（2026-11-28 ユーザー「予想には厩舎の競馬場別の勝ち数・勝率とかも含みたい」）。
// scripts/trainer_venue.py（netkeiba の結果ページ＋JRA公式の結果、直近2年）。表示だけで、点・印・買い目には使わない。
// 「人気から」は同じ材料の人気の順位×頭数の見込みとの比（1.0倍＝人気どおり）。
const tvRec = (x) => `${x.w}-${x.p2}-${x.p3}-${x.n - x.w - x.p2 - x.p3}`;
const tvPct = (v) => `${(v * 100).toFixed(1)}%`;
const tvVs = (v) => (typeof v === "number" ? `${v.toFixed(2)}倍` : "—");
function trainerLine(h) {
  const t = h.trainer_venue, x = t?.here;
  if (!x) return null;
  return el("div", { class: "meta tv-line", title: `厩舎（${t.name}）の${t.venue}の成績 ${t.period ? t.period.join("〜") : ""}。表示だけで点・印には使わない`,
    text: `厩舎の${t.venue} ${x.w}勝/${x.n}走 勝率${tvPct(x.win_rate)}${typeof x.win_vs_exp === "number" ? `（人気から${tvVs(x.win_vs_exp)}）` : ""}` });
}
function trainerSection(h) {
  const t = h.trainer_venue;
  if (!t) return [];
  const rows = [];
  const add = (label, x, cls) => { if (x) rows.push(el("tr", { class: cls || "" }, el("td", { text: label }), el("td", { class: "n", text: tvRec(x) }),
    el("td", { class: "n", text: String(x.n) }), el("td", { class: "n", text: tvPct(x.win_rate) }), el("td", { class: "n", text: tvPct(x.top3_rate) }),
    el("td", { class: "n", text: tvVs(x.win_vs_exp) }), el("td", { class: "n", text: tvVs(x.top3_vs_exp) }))); };
  if (t.here_surface) add(`${t.venue}の${t.surface}（今日）`, t.here_surface, "good");
  for (const [v, x] of Object.entries(t.venues || {})) add(v, x, v === t.venue ? "good" : "");
  add("全場", t.all);
  return [el("h4", { text: `厩舎の競馬場別（${t.name}・${t.period ? t.period.join("〜") : ""}）` }),
    el("div", { class: "table-scroll" }, el("table", { class: "pp tv" },
      el("thead", {}, el("tr", {}, ...["場", "成績", "走", "勝率", "3着内率", "勝ち 人気から", "3着内 人気から"].map((x) => el("th", { text: x })))),
      el("tbody", {}, ...rows))),
    el("p", { class: "meta", text: "netkeiba の結果ページと JRA 公式の結果から（障害・取消・除外は数えない）。JRA 公式の調教師ページには場ごとの成績がないので自分で数えた（年ごとの平地の通算は JRA 公式と一致を確認）。「人気から」は単勝人気の順位×頭数の見込みとの比（1.0倍＝人気どおり）。表示だけで、点・印・買い目には使わない。" })];
}

// 母の産駒（兄弟馬）：勝ち上がり率と、兄弟のいちばん上の勝ち（GI＞重賞＞OP・L）。競馬ラボから。
// ユーザー指定 2026-10-31「迷った時に入れよう」。参考表示で、主予想・血統エンジンの点数には使わない。
const sibRaces = (ws) => ws.map((w) => `${w.date.slice(2, 4)}'${w.race}`).join("・");
function siblingLine(h) {
  const s = h.siblings;
  if (!s) return null;
  const wr = s.win_rate || {};
  const top = s.notable?.[0];
  const best = top && (top.g1.length ? ["GI", top.g1] : top.graded.length ? ["重賞", top.graded] : ["OP", top.open]);
  const parts = [wr.n ? `勝ち上がり${wr.won}/${wr.n}` : "3歳以上の兄弟なし"];
  if (best) parts.push(`兄弟${best[0]} ${top.sibling}（${best[1].at(-1).race}）`);
  return el("div", { class: "sib" + (s.tier >= 2 ? " hi" : ""),
    title: (s.notable || []).slice(0, 4).map((x) => {
      const [cat, ws] = x.g1.length ? ["GI", x.g1] : x.graded.length ? ["重賞", x.graded] : ["OP・L", x.open];
      return `${x.relation} ${x.sibling}：${cat} ${sibRaces(ws.slice(-3))}`;
    }).join("\n") || "兄弟にOP以上の勝ちなし",
    text: "母の産駒 " + parts.join("・") });
}
function siblingSection(h) {
  const s = h.siblings, out = [el("h4", { text: "母の産駒（兄弟馬・競馬ラボ・参考）" })];
  if (!s) return out.concat(el("p", { class: "meta", text: "未調査（python3 scripts/siblings.py build --date <日付> で調べる）" }));
  const wr = s.win_rate || {};
  out.push(el("p", { class: "meta", text: `母 ${s.dam || "?"}：兄弟${s.n_siblings}頭。3歳以上の${wr.n}頭のうち中央で勝ち上がり${wr.won}頭` +
    (wr.n ? `（${Math.round(wr.rate * 100)}%）` : "") }));
  if (!s.notable?.length) out.push(el("p", { class: "meta", text: "兄弟にOP以上の勝ちはない" }));
  for (const x of (s.notable || []).slice(0, 6)) {
    const parts = [x.g1.length ? `GI ${sibRaces(x.g1)}` : "", x.graded.length ? `重賞 ${sibRaces(x.graded)}` : "",
      x.open.length ? `OP・L ${x.open.length}勝` : ""].filter(Boolean);
    out.push(el("p", { class: "meta", text: `${x.relation} ${x.sibling}${x.sire ? `（父${x.sire}）` : ""}：${parts.join("／")}` }));
  }
  out.push(el("p", { class: "meta", text: `${s.source}。調べた日 ${String(s.checked_at || "").slice(0, 10)}。` +
    "勝ちはこのレースの日より前だけ。予想で迷ったとき（オッズが近い馬どうし）の順番決めに使い、点数には入れない。" }));
  return out;
}

// 産駒資料の牡馬・牝馬の書き分け（最適コース・牡牝別の表・本文の記述）を、この馬の性別で引いたもの（セン馬は牡）。
// ユーザー指定 2026-10-31「MD産駒別成績牡馬や牝馬で得意なコースとか書いてあると思うから忘れないで」。馬柱には当たるときだけ出す。
const sexWord = (x) => (x.sex === "牝" ? "牝馬" : "牡馬");
function sexLine(h) {
  const x = h.sire_sex, m = x?.best?.match;
  if (!m) return null;
  return el("div", { class: "sexc", text: `${x.sex}の最適コース ${m}（${x.sire}産駒の資料）` });
}

function markPicker(h) {
  const id = S.data.race_id;
  const cur = getMarks(id)[horseKey(h)] || "";
  const box = el("span", { class: "mk", onclick: (e) => e.stopPropagation() });
  for (const m of ["", ...MARKS]) {
    box.append(el("button", {
      class: "mkb" + (cur === m ? " on" : "") + (m === "消" ? " x" : ""),
      title: m === "" ? "印なし" : m,
      onclick: () => { setMark(id, horseKey(h), m); render(); },
      text: m === "" ? "−" : m,
    }));
  }
  return box;
}

function toggle(node, h, ctx) {
  const old = node.querySelector(".det");
  if (old) { old.remove(); node.classList.remove("open"); return; }
  node.classList.add("open");
  const det = el("div", { class: "det" });

  const source = h.horse_data_provenance;
  if (source?.provider === "keibalab") {
    det.append(el("p", { class: "meta" },
      "取得元：", el("a", { href: source.profile.url, target: "_blank", rel: "noopener noreferrer", text: "競馬ラボ・馬情報" }),
      " ／ ", el("a", { href: source.pedigree.url, target: "_blank", rel: "noopener noreferrer", text: "5代血統" })));
    det.append(el("p", { class: "meta", text: `近走は${source.past_before}より前。基本情報の通算成績は取得時点の値です。取得：${fmtTime(source.profile.fetched_at)}（日本時間）` }));
    if (source.excluded_non_jra) det.append(el("p", { class: "meta", text: `地方・海外の${source.excluded_non_jra}走を除外し、JRAの直近5走を使用しています。` }));
    det.append(el("p", { class: "meta", text: "出馬表・脚質・出走間隔・オッズ・父/母父の距離別統計はnetkeiba、産駒完全データは提供資料。" }));
    for (const warning of source.warnings || []) det.append(el("p", { class: "note", text: warning }));
  } else {
    det.append(el("p", { class: "meta", text: "旧取得元の保存データです。再同期すると競馬ラボのプロフィール・近走・血統へ更新します。" }));
  }

  if (h.race_notes) {
    const note = h.race_notes, history = note.history || {};
    det.append(el("h4", { text: "提供情報との照合" }));
    det.append(el("p", { class: "meta", text: `${history.as_of}より前のJRA ${history.n_starts}出走。${history.complete_jra_history ? "競馬ラボの全履歴" : "近走だけの部分履歴"}を照合。印・確率への加点はありません。` }));
    if (history.source_url) det.append(el("a", { href: history.source_url, target: "_blank", rel: "noopener noreferrer", text: "全履歴の取得元：競馬ラボ" }));
    const labels = { matched: "該当", unmatched: "非該当", unknown: "不明" };
    for (const check of note.checks || []) {
      const item = el("details", { class: "knowledge" },
        el("summary", { text: `${check.label}：${labels[check.status] || "不明"}` }));
      if (check.reason) item.append(el("p", { class: "meta", text: check.reason }));
      for (const evidence of check.evidence || []) {
        const parts = [evidence.date, evidence.race_name,
          evidence.chakujun != null ? `${evidence.chakujun}着` : evidence.chakujun_raw,
          evidence.last3f != null ? `上がり${evidence.last3f}秒` : null,
          evidence.last3f_rank != null ? `上がり${evidence.last3f_rank}位` : null,
          evidence.path, evidence.name, evidence.running_style || evidence.running_style_raw,
          evidence.detail, evidence.last3f_rank_source].filter(Boolean);
        item.append(el("p", { class: "meta", text: parts.join(" ／ ") }));
      }
      det.append(item);
    }
  }

  det.append(el("h4", { text: "近走" }));
  const runs = pastAll(h);
  if (runs.length) {
    const tb = el("tbody");
    for (const p of runs) {
      tb.append(el("tr", { class: (p.chakujun && p.chakujun <= 3 ? "good" : "") + (p.abroad ? " abroad" : "") },
        el("td", { text: p.date }), el("td", { text: p.abroad ? `${p.place}（${p.region || "中央以外"}）` : p.place }),
        el("td", { class: "n", text: p.chakujun ? p.chakujun + "着" : (p.chakujun_raw || "") }),
        el("td", { text: p.race_name }), el("td", { text: p.class || "" }),
        el("td", { text: `${p.surface || ""}${p.distance || ""}` }),
        el("td", { text: p.baba }), el("td", { class: "n", text: p.time }),
        el("td", { class: "n", text: p.n_field ? p.n_field + "頭" : "" }),
        el("td", { class: "n", text: p.ninki ? p.ninki + "人" : "" }),
        el("td", { text: p.passage }), el("td", { class: "n", text: p.last3f || "" }),
        el("td", { class: "n", text: p.weight ? `${p.weight}(${p.weight_diff == null ? "不明" : (p.weight_diff > 0 ? "+" : "") + p.weight_diff})` : "" }),
        el("td", { text: p.rival ? `${p.rival}${pastMargin(p) ? `(${pastMargin(p)})` : ""}` : "" })));
    }
    det.append(el("div", { class: "table-scroll" }, el("table", { class: "pp" },
      thead(["日付", "場", "着", "レース", "格", "距離", "馬場", "時計", "頭", "人気", "通過", "上り", "馬体重", "相手(着差)"],
        [2, 7, 8, 9, 11, 12]), tb)));
    if ((h.past_abroad || []).length)
      det.append(el("p", { class: "meta", text: "海外・地方の走は netkeiba の馬柱（近5走）から。表示だけで、点・印・力の点には入っていない（力の点は中央の結果だけで作る）。" }));
  } else det.append(el("p", { class: "meta", text: source?.provider === "keibalab" ? "対象日より前のJRA戦績なし" : "過去走なし（新馬・未出走）" }));

  for (const p of h.past_annotations || []) {
    det.append(el("p", { class: "meta", text: `集計対象外：${p.date} ${p.place} ${p.race_name} ${p.chakujun_raw || ""}` }));
  }

  const left = el("div"), right = el("div");
  // 3代血統表。父方を上、母方を下に置く慣習に合わせる。
  // 名前だけでなく生年と系統も出す（netkeiba の血統表セルに入っている情報）。
  const P = h.ped3 || {};
  const g1 = P.gen1 || [], g2 = P.gen2 || [], g3 = P.gen3 || [];
  const cell = (x, side, rank) => {
    const td = el("td", { class: `pc ${side} r${rank}`, rowspan: String(rank) });
    if (!x) return td;
    td.append(el("span", { class: "pn", text: x.name }));
    const sub = [x.year, x.line].filter(Boolean).join(" ");
    if (sub && rank >= 2) td.append(el("span", { class: "ps", text: sub }));
    if (x.note) td.title = x.note;
    return td;
  };
  left.append(el("h4", { text: "血統" }));
  if (g1.length) {
    const t = el("table", { class: "ped" });
    const plan = [
      [[g1[0], "s", 4], [g2[0], "s", 2], [g3[0], "s", 1]],
      [[g3[1], "s", 1]],
      [[g2[1], "d", 2], [g3[2], "d", 1]],
      [[g3[3], "d", 1]],
      [[g1[1], "d", 4], [g2[2], "s", 2], [g3[4], "s", 1]],
      [[g3[5], "s", 1]],
      [[g2[3], "d", 2], [g3[6], "d", 1]],
      [[g3[7], "d", 1]],
    ];
    for (const row of plan) {
      const tr = el("tr");
      for (const [x, side, rank] of row) tr.append(cell(x, side, rank));
      t.append(tr);
    }
    left.append(t);
  }
  if (h.crosses && h.crosses.length) {
    left.append(el("p", { class: "meta", text: "クロス " + h.crosses
      .map((x) => `${x.name} ${x.label}`).join("　") }));
  }
  left.append(el("h4", { text: "父系" }),
    el("p", { class: "meta", text: `${(h.sireline || {}).line || "不明"}　${(h.sireline || {}).trait || ""}` }),
    (h.sireline || {}).sire_path
      ? el("p", { class: "meta", text: h.sireline.sire_path.join(" → ") }) : null,
    el("h4", { text: "距離別成績（netkeiba全期間）" }),
    el("p", { class: "meta", text: [["父", h.sire_stats], ["母父", h.bms_stats]]
      .filter(([l, st]) => st)
      .map(([l, st]) => distanceStats(l, st))
      .join("　/　") || "未取得" }),
    // 通算成績・賞金は競馬ラボの中央の分。海外・地方の走がある馬は「中央」と書く（2026-11-27：海外調教馬が「0戦0勝」に見えた）
    el("p", { class: "meta", text: `${(h.past_abroad || []).length && h.record ? "中央 " : ""}${h.record || ""}　${h.prize || ""}　${h.birth || ""}　${h.farm || ""}` +
      ((h.past_abroad || []).length ? "（海外・地方の走は上の近走）" : "") }));

  if (h.sa_g1?.length) {
    // 血統表の位置（世代・番号）を「父の母」のような呼び方に
    const posLabel = (g, p) => { const path = []; for (let i = 0; i < g; i++) { path.unshift(p % 2 ? "母" : "父"); p = Math.floor(p / 2); } return path.join("の"); };
    left.append(el("h4", { text: "血統表の南米GⅠ馬（提供された名鑑・参考）" }));
    for (const x of h.sa_g1) left.append(el("p", { class: "meta",
      text: `${posLabel(x.gen, x.pos)} ${x.name}（${x.country}・${String(x.birth || "").slice(0, 4)}年生・${x.sex}）${x.wins[0] || ""}${x.wins.length > 1 ? " ほか" : ""}${x.export && x.export !== "×" ? `　輸出先：${x.export}` : ""}${x.confirmed ? "" : "　※両親未確認"}` }));
  }

  left.append(...siblingSection(h));

  const book = h.sire_book;
  if (book) left.append(bookSection(book, ctx, h.sire_sex, h.pop_top3_base, h.md_conditions,
    h.md_distance_trial, h.form_ai));
  else if (h.md_distance_trial) left.append(mdConditionDetails(null, h.md_distance_trial, h.form_ai, false));
  else if (!h.overseas_book) left.append(el("h4", { text: "産駒資料（ユーザー提供のMD）" }), el("p", { class: "meta", text: "この父の産駒資料は未登録" }));
  if (h.overseas_book) left.append(overseasBookSection(h.overseas_book));
  if (h.sire_rank) left.append(...sireRankLines(h.sire_rank));
  left.append(...trainerSection(h));

  const w = h.weight || {};
  right.append(el("h4", { text: "馬体重（好走時との比較）" }));
  if (w.n_good) {
    right.append(el("p", { class: "meta", text: `好走時 ${w.good_weight_mean}kg（${w.good_weight_min}〜${w.good_weight_max}）${w.n_good}走` }));
    if (w.bad_weight_mean) right.append(el("p", { class: "meta", text: `凡走時 ${w.bad_weight_mean}kg ${w.n_bad}走${w.weight_signal ? "　→ " + w.weight_signal : ""}` }));
    right.append(el("p", { class: "meta", text: `前走 ${w.last_weight}kg (${w.last_weight_diff == null ? "不明" : (w.last_weight_diff > 0 ? "+" : "") + w.last_weight_diff})` }));
  } else right.append(el("p", { class: "meta", text: "3着内の実績がなく基準を作れない" }));

  if (h.ai) {
    right.append(el("h4", { text: Number.isFinite(h.ai.p_win) ? `主予想：市場勝率 ${(h.ai.p_win * 100).toFixed(1)}%` : `旧参考評価 ${h.ai.pts}点` }));
    right.append(el("p", { class: "meta", text: (h.ai.why || []).join("／") || "材料なし" }));
  }
  if (h.form_ai) {
    const rw = S.data?.reference_weights || {form: 0.7, pedigree: 0.3, book: 0.5};
    const fa = h.form_ai;
    if (rw.version && fa.version) {
      // 2026-11-03 から：点＝力の点（近走×相手の強さ）＋資料の目安。旧点（成績・血統・資料）は消・穴馬の材料として残る。
      // 中央の結果がない馬（海外調教馬・初出走など）の力の点は、近走からではなくクラスの仮の値（2026-11-27 に明記。点の作り方は不変）
      const noJra = h.form_rating?.prior === true;
      // 海外の戦績で推定した力の点（2026-11-28 ユーザー「海外馬の戦績直ってない」。scripts/abroad_rating.py）
      const abroadEst = h.form_rating?.abroad ? `（${h.form_rating.basis || "海外の走から推定"}。このレースの平均比）` : null;
      const rating = fa.rating == null ? "力の点 出せない（着順の点で代用）"
        : abroadEst ? `力の点 ${fa.rating > 0 ? "+" : ""}${fa.rating}${abroadEst}`
        : `力の点 ${fa.rating > 0 ? "+" : ""}${fa.rating}` + (noJra
          ? `（中央の結果がないので、近走ではなくクラスの仮の値。このレースの平均比${(h.past_abroad || []).length ? "。海外・地方の走は入っていない" : ""}）`
          : "（近走×その時の相手の強さ、このレースの平均比）");
      const pp = h.sire_book?.popularity;
      const md = (fa.md_est == null ? "資料の目安 なし" : `資料の目安 ${(fa.md_est * 100).toFixed(0)}%（父の産駒の今日の条件での3着内率・人気を問わない）`)
        + (pp?.top3 != null ? `。人気別の表では${h.sire_book?.popularity_source === "forecast" ? "予想の人気" : "この馬の人気"}（${pp.group}）で${(pp.top3 * 100).toFixed(0)}%（点には入らない）` : "");
      right.append(el("h4", { text: `血統エンジンの参考評価 ${fa.pts}点 ${fa.mark || ""}` }));
      right.append(el("p", { class: "meta", text: `${rating}／${md}。勝つ見込み ${(fa.p_win * 100).toFixed(1)}%・3着内 ${(fa.p_top3 * 100).toFixed(0)}%。市場（オッズ）は見ておらず、主予想の確率には加えません。` }));
      // 最適コース（book_sex）は旧点に足すだけで、穴馬の判定（成績・血統・産駒資料）にも消しにも入らない（scripts/api.py ai_marks）。
      right.append(el("p", { class: "meta", text: `旧点 ${fa.old_pts}（成績 ${fa.form}・血統 ${fa.ped}・産駒資料 ${fa.book ?? 0}）は消・穴馬の判定だけに使う${fa.book_sex ? `。最適コース ${fa.book_sex} は旧点に足す表示だけで、判定には入らない` : ""}` }));
      // 根拠は「印の点に入るもの」と「旧点の材料」に分けて出す（どのMDの項目が印に効いたかを読み違えないように）。
      const inPts = (w) => /^(力の点|資料の目安|資料の騎手欄)/.test(w);
      const whyPts = (fa.why || []).filter(inPts), whyOld = (fa.why || []).filter((w) => !inPts(w));
      right.append(el("p", { class: "meta", text: `印の点の根拠：${whyPts.join("／") || "なし"}` }));
      if (whyOld.length) right.append(el("p", { class: "meta", text: `旧点の材料（印の点には入らない）：${whyOld.join("／")}` }));
    } else {
      right.append(el("h4", { text: `成績・血統の参考評価 ${fa.pts}点 ${fa.mark || ""}` }));
      right.append(el("p", { class: "meta", text: `成績 ${fa.form}点 × ${rw.form} ／ 血統 ${fa.ped}点 × ${rw.pedigree} ／ 産駒資料 ${fa.book ?? 0}点${fa.book_sex ? `（＋${h.sire_sex?.sex || ""}の最適コース ${fa.book_sex}点）` : ""} × ${rw.book}。市場（オッズ）は見ておらず、市場の主予想の確率には加えません。` }));
      right.append(el("p", { class: "meta", text: (fa.why || []).join("／") || "材料なし" }));
    }
  }
  right.append(el("h4", { text: "効いた傾向" }));
  const eff = (h.hits || []).filter((x) => x.weighted_effect);
  if (!eff.length) right.append(el("p", { class: "meta", text: "該当なし" }));
  for (const x of eff) {
    right.append(el("div", { class: "rule" },
      el("b", { text: x.claim }),
      el("div", { class: "meta", text: `${x.source}　${x.why}　寄与 ${x.weighted_effect > 0 ? "+" : ""}${x.weighted_effect}（${x.confidence}${x.derived ? "・Claudeの解釈" : ""}）` })));
  }
  det.append(el("div", { class: "grid2" }, left, right));
  node.append(det);
}

// 資料MDを見出し・表・引用・箇条書きの形で出す（innerHTML を使わず、行ごとに要素を作る）。
function mdText(t) {
  return bookPlain(String(t || "")).replace(/\*\*/g, "").replace(/\\([*_|])/g, "$1").replace(/`/g, "").trim();
}
function mdBlocks(src) {
  const out = [], lines = String(src || "").replace(/\r\n?/g, "\n").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    if (line.trim().startsWith("|")) {
      const rows = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) rows.push(lines[i++].trim());
      i--;
      const cells = (r) => r.replace(/^\||\|$/g, "").split("|").map(mdText);
      const body = rows.filter((r) => !/^\|[\s:|-]+\|?$/.test(r));
      const [head, ...rest] = body;
      const table = el("table", { class: "pp md" }, el("thead", {}, el("tr", {}, cells(head).map((c) => el("th", { text: c })))),
        el("tbody", {}, rest.map((r) => el("tr", {}, cells(r).map((c) => el("td", { text: c }))))));
      out.push(el("div", { class: "table-scroll" }, table));
      continue;
    }
    const hm = line.match(/^(#{1,6})\s+(.*)$/);
    if (hm) { out.push(el(hm[1].length <= 2 ? "h4" : "h5", { class: "md-h", text: mdText(hm[2]) })); continue; }
    const qm = line.match(/^\s*>\s?(.*)$/);
    if (qm) { if (mdText(qm[1])) out.push(el("blockquote", { class: "md-q", text: mdText(qm[1]) })); continue; }
    const lm = line.match(/^\s*(?:[-*]|\d+\.)\s+(.*)$/);
    if (lm) { out.push(el("p", { class: "md-li", text: "・" + mdText(lm[1]) })); continue; }
    if (/^\s*-{3,}\s*$/.test(line)) continue;
    out.push(el("p", { class: "md-p", text: mdText(line) }));
  }
  return out;
}

// 馬の詳細の「産駒資料」：このレースに当てはまる項目 → 3着内の目安 → 誌面のポイント → 本文 → 資料の全文 → 資料のあとの追記。
// 公開データ（JBIS・netkeiba）から Claude・Codex が作った資料（derived、19頭）。書籍の転記ではないので
// 「ユーザー提供」「誌面」と書かない（2026-11-14 ユーザー「ダッシュボードの表記間違えないか（MDに関して）」）。
const bookDerived = (book) => /公開データ|公開サイト|書籍の転記ではない/.test(String(book?.source_markdown || "").split("\n").slice(0, 6).join("\n"));

// 海外の種牡馬の産駒資料を表示する。対象や出典は資料ごとに異なる。
function overseasBookSection(ob) {
  const box = el("div", { class: "book" }, el("h4", { text: `海外の産駒資料（公開データから作ったMD・表示だけ）：${ob.name}` }));
  box.append(el("p", { class: "meta", text: "集計期間・対象国・出典は各資料に記載。産駒の集計は点・印・買い目には入っていない。" }));
  if (ob.points?.length) box.append(el("ul", { class: "book-notes" }, ob.points.map((t) => el("li", { text: mdText(t) }))));
  const full = el("details", { class: "knowledge" }, el("summary", { text: "資料の全文（表もそのまま）" }));
  full.append(...mdBlocks(ob.markdown));
  box.append(full);
  return box;
}

function bookSection(book, ctx, sx, base, info, trial, current) {
  const derived = bookDerived(book);
  const verified = book.scoring_basis_type === "verified_snapshot";
  const box = el("div", { class: "book" }, el("h4", { text: `産駒資料（${verified ? "MD"
    : derived ? "公開データから作ったMD・書籍の転記ではない" : "ユーザー提供のMD"}）：${book.name}` }));
  if (book.period_note) box.append(el("p", { class: "meta", text: `${verified ? "元資料" : "資料"}の時点：${book.period_note}` }));
  if (verified && book.scoring_period) {
    const p = book.scoring_period;
    box.append(el("p", { class: "meta", text: `点に使う集計：${p.start}〜${p.end}、JRA平地${p.starts.toLocaleString()}走。元資料の本文と更新表は下で確認できます。` }));
  } else if (book.scoring_basis) box.append(el("p", { class: "meta", text: "点に使う表：誌面に資料のあとの成績を足した通算（netkeibaで集計、競馬ラボで照合）。誌面の表は「資料の全文」、通算と内訳は「資料のあとの成績」にあります。" }));
  if (book.tables?.distance_by_sex) box.append(el("p", { class: "meta", text: verified
    ? "牡牝別と枠順の表は、資料の当時の集計を参考表示しています。各表の期間は「資料の全文」で確認できます。"
    : "芝の距離別成績は牡馬・牝馬の着度数を合算。全距離一括のダート、路面別内訳のないクラス、出走分母のない枠順連対数は参考表示です。各表は「資料の全文」で確認できます。" }));
  const pct = (v) => (v == null ? "—" : `${(v * 100).toFixed(1)}%`);
  const rel = (x) => (x?.rel_adj != null ? `${x.rel_adj.toFixed(2)}倍` : "—");
  const runs = (x) => (x?.n != null ? `${x.n}走 ` : x?.sample_size_source === "not_published" ? "母数未掲載 " : "");
  const rows = [];
  const sf = ctx?.surface || "";
  const conditions = mdConditionDetails(info, trial, current, book.popularity_source === "forecast");
  if (conditions) box.append(conditions);
  // 「使い方」は scripts/api.py の実際の使い方に合わせる（2026-11-14 点検）。印の点＝力の点＋資料の目安（競馬場・距離・馬場・クラス）
  // ＋資料の騎手欄。上位コース・得意重賞は穴馬の判定（と旧点）だけ、性別の最適コースは旧点の表示だけ。
  const USE_MD = "点に使う（資料の目安）";
  if (book.venue) rows.push(["競馬場", `${ctx?.venue || ""}${sf}`, `${runs(book.venue)}勝率${pct(book.venue.win)}・複勝${pct(book.venue.top3)}`, rel(book.venue),
    book.venue.scoring_eligible === false ? "参考表示（母数未掲載）" : USE_MD]);
  // 距離別・人気別は予想の根幹（2026-11-14 ユーザー）。勝率がある表は勝率も出す。
  const winp = (x) => (x?.win != null ? `勝率${pct(x.win)}・` : "");
  if (book.distance) rows.push(["距離", `${book.distance.surface}${book.distance.band}`, `${runs(book.distance)}${winp(book.distance)}複勝${pct(book.distance.top3)}`, rel(book.distance), USE_MD]);
  if (book.baba) rows.push(["馬場", `${book.baba.surface}・${book.baba.state}`, `${runs(book.baba)}複勝${pct(book.baba.top3)}`, rel(book.baba),
    book.baba_official ? USE_MD : "表示のみ（想定の馬場）"]);
  if (book.baba_assumed) rows.push(["想定の馬場", `${book.baba_assumed.surface}・${book.baba_assumed.state}`,
    `${runs(book.baba_assumed)}複勝${pct(book.baba_assumed.top3)}`, rel(book.baba_assumed), "表示のみ（公式馬場の採点は維持）"]);
  if (book.baba_wet_assumed) rows.push(["想定の道悪", book.baba_wet_assumed.surface,
    `${runs(book.baba_wet_assumed)}複勝${pct(book.baba_wet_assumed.top3)}`, "—", "表示のみ（定義なし）"]);
  if (book.class) rows.push(["クラス", `${book.class.class}${book.class.surface}`, `${runs(book.class)}勝率${pct(book.class.win)}・複勝${pct(book.class.top3)}`, rel(book.class), USE_MD]);
  if (book.top_course) rows.push(["勝利数上位コース", book.top_course.course, `${runs(book.top_course)}複勝${pct(book.top_course.top3)}`, "—", "穴馬の判定だけ（印の点には入らない）"]);
  if (book.jockey) rows.push(["騎手ベスト5", book.jockey.jockey, `${runs(book.jockey)}複勝${pct(book.jockey.top3)}`, "—", "点に使う（父の平均の1.15倍以上・20走以上のときだけ加点）"]);
  if (book.good_races) rows.push(["得意重賞", book.good_races.race, `${runs(book.good_races)}複勝${pct(book.good_races.top3)}`, "—", "穴馬の判定だけ（印の点には入らない）"]);
  if (book.bad_races) rows.push(["不得意重賞", book.bad_races.race, `${runs(book.bad_races)}複勝${pct(book.bad_races.top3)}`, "—", "穴馬の判定だけ（印の点には入らない）"]);
  if (book.fav) rows.push(["1番人気のとき", `${book.fav.surface}${book.fav.band}`, `${runs(book.fav)}${winp(book.fav)}複勝${pct(book.fav.top3)}`, "—", "表示のみ"]);
  if (book.popularity) rows.push(["人気別", book.popularity.group, `${runs(book.popularity)}${winp(book.popularity)}複勝${pct(book.popularity.top3)}`, "—", "表示のみ"]);
  // 人気別×距離別の同時集計（2026-11-21・表示だけ）。資料の2つの表と同じ出走から数えた行。
  const jt = book.joint;
  const jtRow = Boolean(jt?.row) && !jointSameAsFav(book, jt);
  const jtGroups = Boolean(jt) && !jt.row && (jt.by_group || []).some((x) => x.n);
  if (jtRow) rows.push(["人気別×距離別（同時集計）", `${book.popularity_source === "forecast" ? "予想の" : ""}${jt.group}・${jt.surface}${jt.band}`,
    jt.row.n ? `${runs(jt.row)}${winp(jt.row)}複勝${pct(jt.row.top3)}` : "0走（この人気の区分・距離帯の出走なし）", "—",
    `表示のみ（同じ人気の区分で${jt.surface}の他の距離帯は ${jt.other?.n ? `${jt.other.n}走 複勝${pct(jt.other.top3)}` : "出走なし"}）`]);
  // 誌面の得意・不得意重賞の欄にあるが、着度数と向きが合わないので使っていない行（2026-11-21・表示だけ）
  const gu = book.graded_unused;
  if (gu) rows.push([`誌面の${gu.side}の欄（使っていない）`, gu.race, `${gu.counts}（${runs(gu)}複勝${pct(gu.top3)}）`, "—", `表示のみ（${gu.reason}）`]);
  // ニックス（父×母父）は添えるだけ（2026-11-14 ユーザー）。2021年〜11/8のJRA平地・母父が分かる馬だけの参考で、点・印には使わない。
  const nx = book.nicks;
  if (nx) rows.push(["ニックス（父×母父）", `母父${nx.bms}`,
    `${nx.runs}走（${nx.horses}頭） 3着内${nx.top3}・人気からの見込み${Number(nx.expected).toFixed(1)}（比${Number(nx.ratio).toFixed(2)}。この父の母父が分かる馬全体は${nx.sire_all?.ratio != null ? Number(nx.sire_all.ratio).toFixed(2) : "—"}）`,
    "—", "表示のみ（参考・添えるだけ）"]);
  if (book.venue_group) rows.push(["競馬場（まとめた区分）", `${book.venue_group.venue}${book.venue_group.surface}`, `${runs(book.venue_group)}複勝${pct(book.venue_group.top3)}`, "—", "表示のみ（定義なし）"]);
  if (book.baba_wet) rows.push(["道悪（ひとまとめ）", book.baba_wet.surface, `${runs(book.baba_wet)}複勝${pct(book.baba_wet.top3)}`, "—", "表示のみ（定義なし）"]);
  if (sx?.best) rows.push([`最適コース（${sx.sex}${sx.gelding ? "・セン馬は牡" : ""}）`, sx.best.courses.join("・") || "—",
    sx.best.match ? `今日の${sx.best.match}が当たる` : "今日は当たらない", "—",
    sx.best.scored ? "表示だけ（旧点に+0.6。印・消し・穴馬には入らない）" : "表示・予想で迷ったときの順番（率の印字なし）"]);
  const cnt = (s) => (s?.counts ? `${s.n}走 ${s.counts.join("-")}・複勝${pct(s.top3)}` : "—");
  for (const [k, lab] of [["distance", "距離"], ["class", "クラス"]]) {
    const r = sx?.rows?.[k];
    if (r) rows.push([`${sexWord(sx)}の${lab}`, r.label, cnt(r.own), "—", `表示のみ（少頭数。${sx.sex === "牝" ? "牡馬" : "牝馬"}は ${cnt(r.other)}）`]);
  }
  box.append(el("h5", { text: "このレースに当てはまる項目" }));
  if (rows.length) box.append(el("div", { class: "table-scroll" }, el("table", { class: "pp fit" },
    thead(["項目", "条件", "資料の成績", "他の父と比べて", "使い方"], [3]),
    el("tbody", {}, rows.map((r) => el("tr", {}, r.map((c, k) => el("td", { class: k === 3 ? "n" : "", text: c }))))))));
  else box.append(el("p", { class: "meta", text: "このレースの条件に当てはまる表はありません。" }));
  const md = book.md_top3;
  // 2026-11-18：人気別の行（その馬の人気の区分）を先に出す。目安は人気を問わない値（同じ父なら同じ数字）。
  // 2026-11-20：予想オッズの間は予想の人気で引く。「人気だけなら」（2年分の人気の順位×頭数）を並べ、資料の行との差を見せる。
  //   人気を問わない目安は「条件の係数を掛けた目安」と呼び、当てる力が弱いこと（13日3,421頭で AUC 0.60）を書く。
  const pp = book.popularity;
  const fc = book.popularity_source === "forecast";
  if (pp?.top3 != null) box.append(el("p", { class: "md-est" }, el("b", { text: `この馬の${fc ? "予想の人気" : "人気"}（${popRankText(book)}・${pp.group}）での産駒の3着内 ${pct(pp.top3)}` }),
    el("span", { class: "meta", text: `　資料の人気別の表：${runs(pp)}${winp(pp)}複勝${pct(pp.top3)}（表示のみ。印の点には入らない）`
      + (fc ? "。予想オッズの人気で引いた仮の行（10/25〜11/15 の122レースで、確定の人気と区分が同じは66〜72%）" : "") })));
  else if ((book.tables?.popularity || []).length) box.append(el("p", { class: "md-est" }, el("b", { text: "人気別の表（人気がまだ無いので区分ごと）" }),
    el("span", { class: "meta", text: "　" + book.tables.popularity.filter((x) => x?.top3 != null).map((x) => `${x.group} ${runs(x)}複勝${pct(x.top3)}`).join("・") })));
  if (base?.top3 != null) box.append(el("p", { class: "md-est" }, el("b", { text: `人気だけなら ${pct(base.top3)}` }),
    el("span", { class: "meta", text: `　${base.source === "forecast" ? "予想" : ""}${base.ninki}番人気・${base.field_label}の3着内率（${base.period?.[0] || ""}〜${base.period?.[1] || ""} のJRA平地${(base.races || 0).toLocaleString()}レース、父を問わない）。`
      + "比較する2つの率は、人気の区分・頭数条件・集計母集団が異なります。" })));
  if (jtGroups) box.append(el("p", { class: "md-est" }, el("b", { text: `人気別×距離別（${jt.surface}${jt.band}・人気がまだ無いので区分ごと）` }),
    el("span", { class: "meta", text: "　" + jt.by_group.filter((x) => x.n).map((x) => `${x.group} ${x.n}走 複勝${pct(x.top3)}`).join("・") })));
  // 説明は同時集計の行か区分ごとの段落を出したときだけ（数字を出さないのに説明だけ出さない）
  if (jtRow || jtGroups) box.append(el("p", { class: "meta", text: `人気別×距離別：資料の人気別・距離別の表を作ったのと同じ出走（${jt.period?.start || ""}〜${jt.period?.end || ""}・JRA平地${(jt.period?.starts || 0).toLocaleString()}走）を、人気の区分と路面・距離帯で同時に数えた表（2つの表の合計と一致）。`
    + "2025・2026年の確定オッズで確かめると、オッズの見込みに足しても当たりは良くならず、当たり方は人気別の行と同じくらい。表示だけで、点・印には入らない。" }));
  if (md) box.append(el("p", { class: "md-est" }, el("b", { text: `条件の係数を掛けた目安 ${pct(md.est)}（人気を問わない）` }),
    el("span", { class: "meta", text: `　＝ 父の産駒の${sf || ""}全体 ${pct(md.base)}${md.factors.map((x) => ` × ${x.label} ${x.rel.toFixed(2)}`).join("")}（父の産駒の値で、この馬の確率ではありません。同じ父なら人気に関係なく同じ数字。9/12〜11/15 の13日3,421頭で当てる力は弱い〔AUC 0.60、人気別の行0.76〕。血統エンジンの点はこちらを使う）` })));
  if (sx?.notes?.length) {
    box.append(el("h5", { text: `${sexWord(sx)}についての記述（この馬は${sx.gelding ? "セン馬なので牡馬として" : sexWord(sx)}）` }));
    box.append(el("ul", { class: "book-notes" }, sx.notes.map((n) => el("li", { text: n.text }))));
  }
  // 条件別勝利割合（穴率・道悪率など）。検算済み集計は穴率・道悪率だけを作り直し、平坦芝率・晩成率・芝広いコース率は
  // 誌面の値のまま book_only にだけ残っていた（2026-11-21 Codex の再調査、20頭）。両方を出どころつきで並べる（表示だけ）。
  const cond = book.tables?.conditions || {}, bcond = book.tables?.book_conditions || {};
  const fmtc = (xs) => xs.filter(([, v]) => typeof v === "number").map(([k, v]) => `${k} ${pct(v)}`).join("・");
  const condNow = fmtc(Object.entries(cond)), condBook = fmtc(Object.entries(bcond).filter(([k]) => !(k in cond)));
  if (condNow || condBook) box.append(el("p", { class: "meta", text: "条件別勝利割合："
    + [condNow && `${condNow}${verified ? "（検算済み集計で作り直した値）" : ""}`,
       condBook && `${condBook}（誌面の値のまま。計算式と母数は誌面に記載なし）`].filter(Boolean).join("／")
    + "。勝ち数の中の割合で、出走あたりの率ではない（表示だけ）。" }));
  if (book.notes?.length) {
    box.append(el("h5", { text: derived ? "資料のポイント（公開データの集計）" : "誌面のポイント・ひとこと" }));
    box.append(el("ul", { class: "book-notes" }, book.notes.map((t) => el("li", { text: t }))));
  }
  if (book.text?.length) {
    const tx = el("details", { class: "knowledge" }, el("summary", { text: `本文を読む（${book.text.length}項目）` }));
    for (const x of book.text) tx.append(el("h5", { text: x.title }), el("p", { class: "md-p", text: x.body }));
    box.append(tx);
  }
  const full = el("details", { class: "knowledge" }, el("summary", { text: "資料の全文（表もそのまま）" }));
  full.append(...mdBlocks(book.source_markdown));
  box.append(full);
  if (book.addenda_markdown) {
    const ad = el("details", { class: "knowledge" }, el("summary", { text: verified
      ? "更新集計と追記（点は検算済み集計の数値表で計算）" : book.scoring_basis
      ? "資料のあとの成績と通算（追記・原文外。点は通算の表で計算）" : "資料のあとの成績（追記・原文外。点には使わない）" }));
    ad.append(...mdBlocks(book.addenda_markdown));
    box.append(ad);
  }
  const warnings = book.warnings || [], missing = book.missing || [];
  if (warnings.length || missing.length) {
    const summary = verified ? "元資料の注意・未取得" : "注意・未取得";
    const warningLabel = verified ? "元資料の注意：" : "";
    const missingLabel = verified ? "元資料で未取得：" : "未取得：";
    const nt = el("details", { class: "knowledge" }, el("summary", { text: `${summary}（${warnings.length + missing.length}件）` }));
    for (const x of warnings) nt.append(el("p", { class: "note", text: warningLabel + x }));
    for (const x of missing) nt.append(el("p", { class: "meta", text: missingLabel + x }));
    box.append(nt);
  }
  return box;
}

function bookPlain(text) {
  return String(text || "").replace(/[\p{Extended_Pictographic}\uFE0F\u200D]/gu, "");
}

function initialRaceDate() {
  const requested = typeof location === "undefined" ? "" : (new URLSearchParams(location.search).get("date") || "").replace(/\D/g, "");
  // 前に開いていた過去の日のURLは使わない
  return /^\d{8}$/.test(requested) && requested >= todayJst() ? requested : todayJst();
}

// 触ったら、止めていたリアルタイムの更新を再開する（2026-11-28）
if (typeof document.addEventListener === "function")
  for (const ev of ["pointerdown", "keydown", "touchstart"])
    document.addEventListener(ev, () => { lastInput = Date.now(); if (S.form && LIVE.t == null && !LIVE.busy) kbLiveStart(800); }, { passive: true, capture: true });
// 画面のコードの版。Mac で直したあと、iPhone アプリや開いたままのタブは古いコードのまま動き続けていた（2026-11-28
// ユーザー「海外馬の戦績直ってない」）。戻ってきたときに /api/version を見て、変わっていれば今の日付・レースのまま読み込み直す。
let APP_VER = null;
async function appVersion() {
  try { const r = await fetch("/api/version", { cache: "no-store" }); const j = await r.json(); return typeof j.app === "string" ? j.app : null; }
  catch { return null; }
}
async function appCheckVersion() {
  if (typeof location === "undefined" || typeof location.reload !== "function") return;
  const v = await appVersion();
  if (!APP_VER || !v || v === APP_VER || S.form?.result?.loading) return;
  if (typeof history !== "undefined" && S.date) history.replaceState(null, "", `?date=${S.date}${S.cur ? `&race_id=${S.cur}` : ""}`);
  location.reload();
}
function appVersionInit() {
  if (APP_VER !== null || appVersionInit.started || typeof location === "undefined" || typeof fetch !== "function") return;
  appVersionInit.started = true;
  appVersion().then((v) => { if (APP_VER === null) APP_VER = v; });
}

// 戻ってきたときは同じ開催日でも一覧を読み直す（後から追加された全レースを表示）。
// 日付が変わったら、過去になった日を出し続けない。
if (typeof document.addEventListener === "function")
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") { usHidden(); return; }   // 離れるとき：届いていない印・金額をすぐ送る
    usVisible();   // 戻ったとき：Mac のファイルを読み直す（ほかの画面で付けた印・金額をこちらにも）
    appCheckVersion();   // 画面のコードが新しくなっていれば読み込み直す（2026-11-28）
    if (S.form) { lastInput = Date.now(); kbLiveStop(); kbLiveStart(500); }   // 買い目の画面ならすぐオッズを読み直す（2026-11-28）
    if (shownDay && shownDay < todayJst()) openDay(todayJst());
    else refreshRaceList();
  });

// 同じブラウザのほかのタブで印・金額を変えたら（控えの localStorage に出る）、このタブの手元の写しにも入れる。
// 古い写しのまま書いて、ほかのタブの印を上書きしないように。送るのは変えたタブだけ。まだ送っていないキーはこちらを残す。
if (typeof window !== "undefined" && typeof window.addEventListener === "function")
  window.addEventListener("storage", (e) => {
    if (!US.on || !e.key || !US_KEY.test(e.key) || e.key in US.pending) return;
    let v = null;
    try { v = usClean(e.key, JSON.parse(e.newValue || "null")); } catch { v = null; }
    if (usCanon(v) === usCanon(US.items[e.key])) return;
    if (v) US.items[e.key] = v; else delete US.items[e.key];
    if (S.view === "race" && S.data && [mkKey(S.data.race_id), sheetKey(S.data.race_id)].includes(e.key)) render();
  });

renderDays(initialRaceDate());
$("#date").addEventListener("change", onDayChange);
$("#prevday").addEventListener("click", () => stepDay(-1));
$("#nextday").addEventListener("click", () => stepDay(1));
$("#refresh-races").addEventListener("click", refreshRaceList);
$("#pickday").addEventListener("change", onPickDay);
$("#score").addEventListener("click", () => showScoreboard(false));
$("#past").addEventListener("click", () => showPast(null, true));
$("#pnl")?.addEventListener("click", () => showPnl());   // 収支（2026-11-21）
if (typeof window !== "undefined" && window.addEventListener) window.addEventListener("resize", stickyVars);   // 回転・幅が変わったとき
loadRaces();
