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
  const raceState = () => [mkKey(cur), sheetKey(cur), boughtKey(cur)].map(k => usCanon(usRead(k))).join("|");
  const before = cur ? raceState() : "";
  const pnlState = () => usCanon(Object.fromEntries(Object.entries(US.items).filter(([k]) => k.startsWith("bought:"))));
  const beforePnl = S.view === "pnl" && PN.data ? pnlState() : null;
  const server = {};
  for (const [k, v] of Object.entries(serverItems)) if (US_KEY.test(k)) { const c = usClean(k, v); if (c) server[k] = c; }
  usLoadPending();
  if (!usMigrated()) usMigrate(server);
  const items = { ...server };
  for (const [k, v] of Object.entries(US.pending)) { if (v) items[k] = v; else delete items[k]; }
  US.items = items; US.on = true;
  usSyncDown();
  if (Object.keys(US.pending).length) usFlush(); else usNote(false);
  // ほかの端末で印・金額・購入記録が変わっていたら描き直す。
  if (cur && S.view === "race" && S.data?.race_id === cur && raceState() !== before) render();
  if (beforePnl !== null && pnlState() !== beforePnl) showPnl();
  else refreshBoughtSync();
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
    refreshBoughtSync();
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
    // スマホは直下に場名の切り替えがあるので日付とレース数を優先する。
    info ? (isNarrow() ? `${info.n}R` : `${info.venues.join("・")} ${info.n}R`) : day >= today ? "未取得" : ""].filter(Boolean).join(" ");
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
  // 収支と答え合わせへの直リンクは、開催日の一覧がなくても開ける。
  const direct = version===1 && typeof location!=="undefined" && new URLSearchParams(location.search).get("view");
  if (direct === "score" || direct === "pnl") {
    appVersionInit();
    S.date = $("#date").value;
    refreshDays();
    return direct === "pnl" ? showPnl() : showScoreboard(false);
  }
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
  // スマホの幅では見出しは貼り付けず（CSS）、レースのタブだけを上に貼る（2026-12-12）。そのとき --hh は 0
  const hdSticky = !(typeof getComputedStyle === "function" && hd && getComputedStyle(hd).position !== "sticky");
  if (hd && Number.isFinite(hd.offsetHeight)) root.style.setProperty("--hh", hdSticky ? `${hd.offsetHeight}px` : "0px");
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
  // スマホの幅（2026-12-12）：場の切り替え（中山｜中京…）を左に置き、選んだ場のレースだけを1列に並べる。
  // 選んでいる場は、場のボタンを押すまで今のレースの場。今のレースの番号は帯の真ん中へ寄せる。
  const narrow = isNarrow();
  let venues = [...byV];
  if (narrow && venues.length) {
    const vOf = (r) => r.kaisai.replace(/^\d+回|\d+日目/g, "");
    const cur = S.races.find((r) => r.race_id === S.cur);
    const shown = S.mVenue && byV.has(S.mVenue) ? S.mVenue : cur ? vOf(cur) : venues[0][0];
    if (venues.length > 1) box.append(el("div", { class: "vseg", role: "group", "aria-label": "競馬場" },
      venues.map(([v]) => el("button", { class: "vsb" + (v === shown ? " on" : ""), "aria-pressed": String(v === shown), text: v,
        onclick: () => { S.mVenue = v; renderTabs(); } }))));
    venues = venues.filter(([v]) => v === shown);
  }
  for (const [v, list] of venues) {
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
  centerRaceTab(box);
}
// 画面の幅だけが変わったときにも、今のレースの番号を帯の中に戻す。
function centerRaceTab(box) {
  const curBtn = box?.querySelector?.('.rbtn[aria-current="true"]');
  // スマホでは1場の中で、タブレットでは全場の帯で横に動く。
  const strip = isNarrow() ? curBtn?.parentElement : box;
  if (!curBtn?.getBoundingClientRect || !strip?.getBoundingClientRect || strip.scrollWidth <= strip.clientWidth) return;
  const button = curBtn.getBoundingClientRect(), rail = strip.getBoundingClientRect();
  if (strip !== box || button.left < rail.left || button.right > rail.right)
    strip.scrollLeft += button.left - rail.left - (rail.width - button.width) / 2;
}

/* ---------------------------------------------------------------- 本体 */
async function select(id) {
  const version = ++selectionVersion;
  S.data = null; S.view = "race"; S.strategyNote = "";
  // 同じレースの「出馬表・オッズを更新」では組んだ形を残す（オッズが変わるので結果だけ消す）
  S.form = S.form?.race_id === id ? Object.assign(S.form, { result: null }) : null;
  // 同一レースを読み直す場合も、指定軸・除外の再確認前には転記しない。
  S.forecasts = {loading:true};
  S.cur = id; S.mVenue = null; renderTabs();   // タブの場は開いたレースの場に戻す（スマホ）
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
  let f;
  try {
    f = await api(`/api/forecasts?race_id=${id}`);
  } catch { /* 出馬表は表示し、指定を照合する転記だけを保留する */ }
  if (version !== selectionVersion) return;
  const ready = f?.race_id===id && !f.error && Array.isArray(f.forecasts) &&
    f.forecasts.every(x=>Array.isArray(x?.marks) && x.marks.every(m=>m && (m.mark!=="消" || m.horse_id))) &&
    (f.axis==null || (typeof f.axis==="object" && !Array.isArray(f.axis) &&
      (f.axis.excluded==null || (Array.isArray(f.axis.excluded) && f.axis.excluded.every(h=>h?.horse_id)))));
  S.forecasts = ready ? f : {failed:true};
  if (S.data?.race_id === id && S.view !== "score") render();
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
    if (x.tickets?.length) {
      const counts = new Map();
      for (const t of x.tickets) counts.set(t.type, (counts.get(t.type) || 0) + 1);
      const summary = [...counts].map(([k,n]) => (x.primary_type ? (k === x.primary_type ? "本線 " : "比較用 ") : "") + k + " " + n + "点");
      box.append(el("p", {class:"meta", text:"買い目の例　" + summary.join(" ／ ")}));
    }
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
// 再検討の理由は印と別に表示。枠順が決まる前でも馬ごとに読めるようにする。
function engineReview(d) {
  const horses = d.horses.filter(h => h.form_ai?.review && (!h.runner_status || h.runner_status === "entered"));
  if (!horses.length) return null;
  return el("aside", { class: "engine-review" },
    el("div", {}, el("strong", { text: "要再検討" }), el("span", { text: "印・買い目に自動追加しません" })),
    horses.map(h => {
      const { market_rank, engine_rank, reasons } = h.form_ai.review;
      const pop = market_rank == null ? "人気未確定" : `${market_rank}番人気`;
      return el("div", {}, el("b", { text: `${h.umaban || "—"} ${h.name}` }),
        el("span", { text: `${pop} ／ 血統評価${engine_rank}位` }),
        el("span", { text: reasons.join(" ／ ") }));
    }));
}
// ◎・○と券種は同じ。旧記録や不完全な順序では相手の入れ替えを出さない。
function mdPartnerPick(d) {
  const m=d.md_forecast, rows=m?.entries;
  if (!d.g1_budget || !m?.ticket || m.course?.mode!=="pooled" || !Array.isArray(rows) || rows.length<4 ||
      !m.common?.through || rows[2]?.fails?.length!==0) return null;
  const ordered=rows.slice().sort((a,b)=>a?.partner_check?.rank-b?.partner_check?.rank);
  if (ordered.some((e,i)=>{
    const p=e?.partner_check;
    return p?.version!=="g1-partners-20261216-v1" || p.ticket!==m.ticket ||
      p.through!==m.common.through || p.rank!==i+1;
  })) return null;
  const alt=ordered[2];
  if (ordered[0]!==rows[0] || ordered[1]!==rows[1] || alt===rows[2] ||
      alt.partner_check.previous_g1_top3!==true || alt.fails?.length!==1 ||
      rows.filter(e=>e!==alt).some((e,i)=>e!==(i<2 ? ordered[i] : ordered[i+1]))) return null;
  return alt;
}

function mdTrialKey(d, alternate) {
  const m=d.md_forecast;
  return JSON.stringify([d.race_id,m.version,m.at,m.valid_until,m.ticket,alternate,
    m.entries.map(e=>[e.key,e.horse_id,e.umaban,alternate ? e.partner_check.rank : e.rank])]);
}

// 2点と相手を広げる案で、本人の印・直近の保存予想・指定除外を同じ順に確認する。
function mdExcluded(d, picks) {
  const user=getMarks(d.race_id), saved=forecastMarks(d);
  const excluded=S.forecasts?.race_id===d.race_id ? S.forecasts.axis?.excluded : null;
  return picks.some(e=>user[e.horse_id]==="消" || saved.get(e.horse_id)==="消" ||
    excluded?.some(h=>h.horse_id===e.horse_id));
}

// オッズが揃った発走前だけ。確率の表と、共通点を優先する重賞の検証用2点を分ける。
function mdTrialShape(d, now = Date.now(), alternate = false) {
  const m = d.md_forecast, f = S.forecasts?.race_id === d.race_id ? S.forecasts : null;
  if (d.result || !d.g1_budget || !m?.ticket || d.odds_meta?.status !== "middle" ||
      (S.forecasts && !f) || d.odds_meta.winError || ["error","mismatch"].includes(d.card_update?.status) ||
      (KB.race===d.race_id && (KB.winError || KB.win?.status==="result")) ||
      !Array.isArray(m.entries) || !Array.isArray(d.horses) ||
      !(Date.parse(m.at) <= now && now < Date.parse(m.valid_until))) return null;
  // 取消・除外も含むカード全体で照合し、評価に全出走馬が1回ずつあることを確認する。
  const runners = new Map(), ids = new Set(), numbers = new Set();
  for (const h of d.horses) {
    if (typeof h?.key!=="string" || !h.key.trim() || runners.has(h.key) ||
        typeof h.horse_id!=="string" || !h.horse_id.trim() || ids.has(h.horse_id) ||
        typeof h.umaban!=="string" || !/^(?:[1-9]|1[0-8])$/.test(h.umaban) || numbers.has(h.umaban) ||
        !["entered","cancelled","excluded"].includes(h.runner_status)) return null;
    runners.set(h.key,h);
    ids.add(h.horse_id);
    numbers.add(h.umaban);
  }
  const seen = new Set();
  for (const [i,e] of m.entries.entries()) {
    const h=runners.get(e?.key);
    if (!h || h.runner_status!=="entered" || seen.has(e.key) || e.rank!==i+1 ||
        h.horse_id!==e.horse_id || h.umaban!==e.umaban) return null;
    seen.add(e.key);
  }
  if (d.horses.some(h=>h.runner_status==="entered" && !seen.has(h.key))) return null;
  const pick = m.entries.slice(0, 3), type = BET_CODE[m.ticket];
  if (!["4","5","6"].includes(type) || pick.length !== 3) return null;
  if (f?.axis?.axis?.horse_id && f.axis.axis.horse_id !== pick[0].horse_id) return null;
  if (pick.some((e, i) => e.mark !== ["◎","○","▲"][i])) return null;
  if (alternate) {
    const alt=mdPartnerPick(d);
    if (!alt) return null;
    pick[2]=alt;
  }
  if (mdExcluded(d,pick)) return null;
  return {type, mode:"nagashi", cols:[[pick[0].umaban], pick.slice(1).map(e=>e.umaban), []], axisPos:1, multi:false};
}

// 配分の試算。保存済みの印や2点の選択は書き換えない。再描画時は同じカードだけ選択幅を保つ。
const mdSpreadWidths = new WeakMap();
function mdSpreadPlan(d, width, now = Date.now()) {
  const m=d.md_forecast, spec=m?.spread;
  if (spec?.version!=="g1-spread-20261216-v1" || spec.budget!==20000 || d.g1_budget!==spec.budget ||
      m.course?.mode!=="pooled" || !m.common?.through || ![4,5,6].includes(width)) return null;
  const alt=mdPartnerPick(d), shape=mdTrialShape(d,now,!!alt);
  if (!shape || width>=m.entries.length || spec.width!==Math.min(5,m.entries.length-1)) return null;
  const ordered=m.entries.slice();
  if (alt) {
    ordered.splice(ordered.indexOf(alt),1);
    ordered.splice(2,0,alt);
  }
  for (const w of new Set([spec.width,width])) {
    const units=spec.options?.[w];
    if (!Array.isArray(units) || units.length!==w ||
        units.some((v,i)=>v!==(i<2 ? 70 : 60/(w-2)))) return null;
  }
  if (ordered.some((e,i)=>{
    const p=e.partner_check, c=e.spread_check;
    return p?.version!=="g1-partners-20261216-v1" || p.through!==m.common.through ||
      p.rank!==i+1 || p.ticket!==m.ticket || c?.version!==spec.version || c.rank!==p.rank ||
      c.width!==spec.width || c.ticket!==m.ticket || c.units!==(spec.options[spec.width][i-1] ?? 0);
  })) return null;
  const axis=ordered[0], rows=ordered.slice(1,width+1);
  if (mdExcluded(d,rows.slice(2))) return null;
  const units=spec.options[width], sheet={};
  for (const [i,e] of rows.entries()) {
    const pair=[axis.umaban,e.umaban];
    if (m.ticket!=="馬単") pair.sort(byNum);
    sheet[kbSheetId(shape.type,pair)]=units[i];
  }
  if (Object.keys(sheet).length!==width || betsYen(sheet)!==spec.budget) return null;
  return {axis,alt,rows,units,sheet,key:JSON.stringify([mdTrialKey(d,true),width,sheet])};
}

// 同じ出馬表の組別オッズだけを使う。オッズを読むだけではシートに触れない。
const mdSpreadQuotes = new WeakMap();
function mdSpreadPrices(d, plan, r, now = Date.now()) {
  const type=BET_CODE[d.md_forecast.ticket];
  const field=Object.fromEntries(runnersOf(d).map(h=>[h.umaban,h.horse_id]));
  const stamp=Date.parse(String(r?.official_datetime || "").replace(" ","T")+"+09:00");
  if (r?.race_id!==d.race_id || r.type!==type || r.odds_status!=="middle" ||
      ["error","mismatch"].includes(r.card_update?.status) ||
      (d.card_update?.sha256 && r.card_sha256!==d.card_update.sha256) ||
      r.single_odds_status!=="middle" || !Number.isFinite(stamp) || stamp>now || now-stamp>=KB_STALE ||
      usCanon(field)!==usCanon(r.runner_map) || !Array.isArray(r.combos) ||
      r.combos.length!==plan.rows.length) return null;
  const prices=new Map();
  for (const c of r.combos) {
    if (!Array.isArray(c?.horses) || c.horses.length!==2) return null;
    const id=kbSheetId(type,c.horses), low=c.odds, high=c.odds_high ?? low;
    if (!Object.hasOwn(plan.sheet,id) || prices.has(id) || !Number.isFinite(low) || low<1 ||
        !Number.isFinite(high) || high<low) return null;
    prices.set(id,{low,high});
  }
  return {prices,stamp,at:r.official_datetime.slice(11,19)};
}

function mdSpreadQuoteIssue(d) {
  const q=mdSpreadQuotes.get(d);
  if (q?.loading) return "組別オッズを確認中です。";
  if (q?.error || (q && Date.now()-q.stamp>=KB_STALE))
    return "組別オッズを確認できません。出馬表とオッズを更新してください。";
  return "";
}

function mdSpreadBlock(rid) {
  if (!US.on) return "保存先に接続して投票内容を確認してください。";
  if (getBought(rid)) return "購入記録があるため転記できません。";
  if (Object.values(getSheet(rid)).some(v=>v!==0) || usRead(linesKey(rid))?.lines?.length)
    return "投票内容があるため転記できません。今の内容は残ります。";
  return "";
}

// 同じ単勝を使う4方式。一致した数を独立した支持や確率として扱わない。
function mdAxisReview(d, byKey) {
  const m=d.md_forecast, [head]=m.entries, ax=head.axis_check;
  if (ax?.version!=="g1-review-20261216-v1" || ax.axis!==head.key || ax.ticket!==m.ticket ||
      ![ax.axis,ax.favorite,ax.second,ax.trend,ax.sire].every(k=>byKey.has(k)) ||
      ![ax.axis_price,ax.first_price,ax.second_price].every(p=>Number.isFinite(p) && p>=1)) return null;
  const fav=m.entries.find(e=>e.key===ax.favorite);
  if (!fav || fav.horse_id!==byKey.get(fav.key).horse_id || byKey.get(head.key).win_ninki!==ax.axis_pop ||
      byKey.get(ax.favorite).win_ninki!==1 || byKey.get(ax.second).win_ninki!==2) return null;
  const who=k=>byKey.get(k).umaban+" "+byKey.get(k).name;
  const needed={馬単:"1着",馬連:"2着以内",ワイド:"3着以内"}[m.ticket];
  const box=el("section",{class:"md-axis-review","aria-label":"軸の選定理由"},
    el("div",{class:"md-axis-head"},el("b",{text:"軸　"+who(ax.axis)+"　"+ax.axis_pop+"番人気・"+ax.axis_price.toFixed(1)+"倍"}),
      el("span",{text:m.ticket+"は軸が"+needed+"で的中の可能性"})));
  const out=e=>e.fails.length ? e.fails.join("・") : "なし";
  let why;
  if (ax.reason==="same") why="単勝1番人気と軸が一致。";
  else if (ax.reason==="rules") why="1番人気の"+who(ax.favorite)+"より、過去の勝ち馬の共通点を多く満たしています。";
  else why="1番人気の"+who(ax.favorite)+"と共通点の数が同じで、単勝に父の成績を加味すると軸が上位です。";
  const prices=ax.first_price.toFixed(1)+"倍 ／ "+ax.second_price.toFixed(1)+"倍";
  box.append(el("p",{text:why+" 上位2頭の単勝は"+prices+"。"+(ax.close ? "2番人気のオッズは1番人気の1.5倍未満です。" : "")}));
  if (ax.axis!==ax.favorite) box.append(el("p",{text:"外れた条件　軸「"+out(head)+"」 ／ 1番人気「"+out(fav)+"」"}));
  const near={29:"3.0倍で馬連",30:"2.9倍で馬単",59:"6.0倍でワイド",60:"5.9倍で馬連"}[Math.round(ax.axis_price*10)];
  if (near) box.append(el("p",{class:"md-boundary",text:"券種の境目　同じ軸なら単勝"+near+"に変わります。出馬表を更新して再確認してください。"}));
  const detail=el("details",{},el("summary",{text:"資料を一つずつ外すと軸はどう変わる？"}));
  const cell=(label,k)=>el("div",{},el("span",{text:label}),el("b",{text:who(k)}));
  detail.append(el("div",{class:"md-axis-grid"},cell("単勝のみ",ax.favorite),cell("単勝＋レース傾向",ax.trend),
    cell("単勝＋父・コース",ax.sire),cell("両資料を使用",ax.axis)),
    el("p",{text:"4通りとも同じ単勝が基準です。一致数は信頼度を示しません。"}));
  box.append(detail);
  const check=head.signal_check;
  if (check?.version==="g1-signal-20261216-v1" && check.head===head.key && check.rules) {
    const rules=Object.entries(check.rules), flow=check.flow;
    const known=k=>byKey.has(k) && m.entries.some(e=>e.key===k && e.horse_id===byKey.get(k).horse_id);
    if (!rules.every(([,v])=>known(v?.without))) return box;
    const tests=el("details",{},el("summary",{text:"傾向の各条件と展開で軸が替わるか"}));
    const moved=rules.filter(([,v])=>v.without!==head.key);
    tests.append(el("p",{text:rules.length ? "馬ごとに差がある"+rules.length+"条件を一つずつ外すと、"+moved.length+"条件で軸が替わります。" : "全馬の判定が同じため、条件を外しても軸は替わりません。"}));
    for (const [name,v] of moved) tests.append(el("p",{text:"「"+name+"」を外すと　"+who(v.without)}));
    if (flow && [flow.base,flow.pace,flow.simple].every(known) && Number.isInteger(flow.leads)) {
      tests.append(el("div",{class:"md-axis-grid"},cell("現行",head.key),cell("コース・頭数でペース想定",flow.base),
        cell("脚質も含めてペース想定",flow.pace),cell("逃げ候補"+flow.leads+"頭で判定",flow.simple)),
        el("p",{text:"共通点の数が同じ馬の間で比較。簡易案は逃げ候補が1頭以下なら前、2頭以上なら後ろを重視します。"}));
    } else tests.append(el("p",{text:"展開を比べるためのデータが揃っていません。"}));
    tests.append(el("p",{text:"検証用の候補です。印・買い目には反映しません。"}));
    box.append(tests);
  }
  return box;
}

// 比較だけを保存する。通常の5点の金額、オッズ照会、シートへの転記とは切り離す。
function mdPairNote(m, plan, who) {
  const trial=plan.axis.spread_check?.pair_trial;
  if (trial?.version!=="g1-review-20261216-v1" || trial.ticket!==m.ticket ||
      trial.pair_ticket!=="馬連" || trial.pair_units!==40 || plan.rows.length!==5 ||
      JSON.stringify(trial.units)!=="[50,50,20,20,20]" ||
      JSON.stringify(trial.keys)!==JSON.stringify([plan.axis,...plan.rows].map(e=>e.key))) return null;
  const a=plan.rows[0], b=plan.rows[1];
  return el("details",{class:"md-pair-note"},el("summary",{text:"軸が崩れた場合の比較案（検証のみ）"}),
    el("p",{text:"馬連　"+who(a)+" － "+who(b)+" に4,000円。本線の2点を各5,000円に減らし、押さえ3点は各2,000円のまま。計6点で2万円です。"}),
    el("p",{text:"この馬連だけの的中なら5.0倍で収支ゼロ。本線の的中時は払戻が減ります。発走前に保存すると答え合わせで比較できます。この案はシートには入りません。"}));
}

// 2頭から別々に流す比較用の保存案。シートへの転記や追加購入はしない。
function mdDualPanel(d, byKey) {
  const plan=mdSpreadPlan(d,5), m=d.md_forecast;
  const check=plan?.axis.spread_check?.dual_trial;
  if (check?.version!=="g1-dual-20261217-v1" || check.budget!==20000) return null;
  const {axis,rows}=plan, b=rows[0];
  const expected=[
    ...rows.map((e,i)=>[m.ticket,axis.key,e.key,[40,40,20,20,20][i]]),
    ...rows.slice(1).map((e,i)=>["馬連",b.key,e.key,i===0?30:10])
  ];
  if (JSON.stringify(check.pairs)!==JSON.stringify(expected)) return null;
  const who=e=>e.umaban+" "+byKey.get(e.key).name;
  const panel=el("details",{class:"md-spread"},
    el("summary",{text:"検証用　2頭から別々に流す　9点・計20,000円"}),
    el("p",{text:"どちらかが着外でも、もう一方と相手の組が残ります。上の5点と比べる別案です。投票シートには入りません。"}));
  const arrow=m.ticket==="馬単"?" → ":" － ";
  const line=(...xs)=>el("div",{class:"md-spread-row"},xs.map(text=>el("span",{text})));
  for (const [i,[kind,k,j,u]] of check.pairs.entries()) {
    if (i===0 || i===5) {
      panel.append(el("b",{text:i===0 ? "第1軸　"+who(axis)+"　"+kind+" 14,000円" :
        "第2軸　"+who(b)+"　馬連 6,000円"}),line("組","相手","金額","必要倍率"));
    }
    const h=byKey.get(j);
    panel.append(line(byKey.get(k).umaban+(i<5?arrow:" － "),who(h),yen(u*100),
      (Math.ceil(check.budget/(u*10))/10).toFixed(1)+"倍"));
  }
  panel.append(el("p",{text:"必要倍率は、その組だけで2万円を回収できる目安です。軸同士は第1軸側だけに含みます。"}));
  const c=check.second, last=rows[4], alt=m.entries.find(e=>e.key===c?.pick);
  const picked=[axis,...rows];
  if (c?.source==="g1-second-20261217-v1" && alt && !picked.slice(0,5).includes(alt) &&
      !mdExcluded(d,[alt]) && Array.isArray(c.misses?.[last.key]) && Array.isArray(c.misses?.[alt.key]) &&
      Object.keys(c.used||{}).length && Object.values(c.used).every(v=>Array.isArray(v) && v.length===2)) {
    const same=alt===last;
    if (!same) picked.push(alt);
    panel.append(el("b",{text:"相手5頭目を過去の2着馬と照合"}),
      el("p",{text:same ? who(last)+" のままです。" :
        "第1軸の最後の2,000円だけ、"+who(last)+" から "+who(alt)+" に替えた場合も比較します。第2軸の4点はそのままです。"}),
      el("p",{text:"未達条件が少ない順。同数なら単勝と父・コース成績で比較します。"}));
    for (const e of same?[last]:[last,alt]) {
      panel.append(el("p",{text:who(e)+"　未達 "+(c.misses[e.key].join("・")||"なし")}));
    }
    panel.append(el("p",{text:"2着馬の該当数　"+Object.entries(c.used).map(([n,v])=>n+" "+v.join("/")).join(" ／ ")}));
  } else {
    panel.append(el("p",{text:"相手5頭目の比較は保留です。"}));
  }
  const opposition=opponentPicks(d,picked,"両軸と相手候補の対戦実績");
  if (opposition) panel.append(opposition);
  return panel;
}

function mdSpreadPanel(d, byKey) {
  const m=d.md_forecast, spec=m.spread;
  const title=el("div",{class:"md-spread-title"},el("b",{text:"相手を広げる　計"+yen(spec.budget)}));
  const tabs=el("div",{role:"group","aria-label":"相手の頭数"});
  const body=el("div",{"aria-live":"polite"});
  const panel=el("section",{class:"md-spread"},title,body);
  const choices=[4,5,6].filter(w=>w<m.entries.length && spec.options?.[w]);
  const buttons=choices.map(w=>el("button",{class:"btn",type:"button",text:w+"頭",onclick:()=>{
    mdSpreadWidths.set(d,w);
    show(w);
  }}));
  tabs.append(...buttons);
  title.append(tabs);
  function show(w) {
    buttons.forEach((b,i)=>b.setAttribute("aria-pressed",String(choices[i]===w)));
    const plan=mdSpreadPlan(d,w);
    if (!plan) {
      body.replaceChildren(el("p",{text:S.forecasts?.loading ? "指定の軸・消しを読み込んでいます。" :
        S.forecasts?.failed ? "指定の軸・消しを取得できません。出馬表を更新してください。" :
        "この頭数では保留。指定の軸・消しと出馬表、オッズの時刻を確認してください。"}));
      return;
    }
    const {axis,alt,rows,units,key}=plan;
    const who=e=>e.umaban+" "+byKey.get(e.key).name;
    const first=m.ticket==="馬単" ? "1着固定" : "軸";
    const market=mdSpreadQuotes.get(d);
    const issue=()=>mdSpreadQuoteIssue(d) || mdSpreadBlock(d.race_id);
    const note=el("span",{class:"meta",role:"status",text:issue()});
    const read=el("button",{class:"btn",text:market?.prices ? "オッズを読み直す" : "オッズで収支を確認",onclick:async()=>{
      if (S.data!==d || S.view!=="race" || mdSpreadWidths.get(d)!==w || mdSpreadQuotes.get(d)?.loading) return;
      const largest=mdSpreadPlan(d,choices.at(-1)) || mdSpreadPlan(d,w);
      if (!largest || mdSpreadPlan(d,w)?.key!==key) { show(w); return; }
      const req={type:BET_CODE[m.ticket],mode:"form",cols:[[axis.umaban],largest.rows.map(e=>e.umaban)]};
      const pending={loading:true};
      mdSpreadQuotes.set(d,pending);
      show(w);
      let quotes=null;
      try {
        const reply=await kbApi(kbReqUrl(d.race_id,req)+"&fresh=1");
        if (mdSpreadPlan(d,largest.rows.length)?.key===largest.key) quotes=mdSpreadPrices(d,largest,reply);
      } catch { /* 次の再読込まで暫定値を使わない */ }
      if (mdSpreadQuotes.get(d)!==pending) return;
      mdSpreadQuotes.set(d,quotes || {error:true});
      if (S.data===d && S.view==="race") {
        if (panel.isConnected===false) kbRender();
        else show(mdSpreadWidths.get(d));
      }
    }});
    read.disabled=!!market?.loading;
    const put=el("button",{class:"btn on",text:"空の投票シートに入れる",onclick:()=>{
      if (S.data!==d || S.view!=="race" || mdSpreadWidths.get(d)!==w) return;
      const current=mdSpreadPlan(d,w);
      const stop=issue();
      if (stop || current?.key!==key) {
        note.textContent=stop || "予想の期限または内容が変わりました。出馬表を更新してください。";
        put.disabled=true;
        return;
      }
      const lines=kbLinesFromSheet(current.sheet).map(l=>({...l,o:"GⅠ 相手"+w+"頭（比較用）"}));
      if (usCanon(kbSheetOf(lines))!==usCanon(current.sheet) || !kbSave(d,lines,{})) {
        note.textContent="転記できませんでした。投票内容を確認してください。";
        return;
      }
      if (S.form?.race_id!==d.race_id) S.form=newForm(d);
      if (isNarrow()) S.mTab="buy";
      render();
      kbJump(".kb-cart");
    }});
    put.disabled=!!note.textContent;
    const row=(...xs)=>el("div",{class:"md-spread-row"},xs.map(text=>el("span",{text})));
    const ids=Object.keys(plan.sheet);
    const quoted=!mdSpreadQuoteIssue(d) && ids.every(id=>market?.prices?.has(id));
    const routes=rows.map((e,i)=>{
      const item=row(i<2?"本線":"押さえ",who(e),yen(units[i]*100),
        (Math.ceil(spec.budget/(units[i]*10))/10).toFixed(1)+"倍");
      if (quoted) {
        const {low,high}=market.prices.get(ids[i]);
        const net=odds=>Math.round(odds*units[i]*100)-spec.budget;
        const range=fn=>fn(low)+(high>low ? "〜"+fn(high) : "");
        item.append(el("small",{class:net(low)<0?"md-short":"",text:range(v=>v.toFixed(1))+"倍　単独的中 "+range(v=>signedYen(net(v)))}));
      }
      return item;
    });
    body.replaceChildren(
      el("b",{text:m.ticket+" "+w+"点　"+first+" "+who(axis)}),
      el("p",{text:"本線2頭に14,000円、押さえに6,000円。"+(alt?"前走GⅠ上位の"+who(alt)+"を本線に繰り上げ、▲は押さえ。":"")}),
      row("区分","相手","金額","必要倍率"),
      ...routes,
      el("p",{text:"必要倍率は1点だけの的中で合計2万円を回収できる目安です。"+
        (quoted ? market.at+"時点のオッズで、各組の払戻から全点の2万円を引いています。オッズは変動します。" : "")}),
      el("div",{class:"md-live-action"},read,put,note),
      el("p",{text:"転記のみで購入はしません。答え合わせでは相手"+spec.width+"頭の配分を固定して2点と比較します。"}));
    const opposition=opponentPicks(d,[axis,...rows],"軸と相手"+w+"頭の対戦実績");
    if (opposition) body.append(opposition);
    const comparison=mdPairNote(m,plan,who);
    if (comparison) body.append(comparison);
  }
  const width=mdSpreadWidths.get(d) ?? spec.width;
  mdSpreadWidths.set(d,width);
  show(width);
  return panel;
}

function mergedRuleNote(merged) {
  const rows = Object.entries(merged || {});
  if (!rows.length) return null;
  const labels = rows.map(([first, others]) => first + "に" +
    Object.entries(others).map(([key,[n,t]])=>key+" "+n+"/"+t).join("・")+"を統合");
  return el("p",{text:"重複を除き、同じ項目は1回だけ数えます。"+labels.join(" ／ ")});
}

function flowPreview(d) {
  const f = d.race_flow, entries = f?.entries;
  if (d.result || d.odds_meta?.status==="result" || !entries?.length) return null;
  const horses = runnersOf(d), byKey = new Map(horses.map(h=>[h.key,h]));
  if (entries.length !== horses.length || new Set(entries.map(e=>e.key)).size !== entries.length ||
      entries.some(e=>byKey.get(e.key)?.horse_id!==e.horse_id)) return null;
  const who = e => byKey.get(e.key).umaban+" "+byKey.get(e.key).name;
  const lead = entries.filter(e=>e.style==="逃げ候補");
  const nameList = list => list.map(who).join("、");
  const box = el("section", {class:"race-flow","aria-label":"展開と脚質"},
    el("div",{class:"flow-line"},el("b",{text:"展開と脚質"}),
      el("span",{class:"meta",text:"通過順あり "+f.known+"/"+f.total+"頭　うち1走だけ "+f.one_run+"頭"})));
  const line = (label, info) => el("div",{class:"flow-fact"},el("b",{text:label}),el("span",{text:info}));
  if (f.base && f.pace) {
    const labels = [["S","スロー"],["M","ミドル"],["H","ハイ"]];
    const row = (title,ps) => {
      const exact=labels.map(([k])=>ps[k]*100), frac=exact.map(Math.floor);
      const order=[0,1,2].sort((a,b)=>(exact[b]-frac[b])-(exact[a]-frac[a]));
      const left=100-frac.reduce((a,b)=>a+b,0);
      for(let i=0;i<left;i++) frac[order[i]]++;
      return el("tr",{},el("th",{scope:"row",text:title}),frac.map(n=>
        el("td",{class:n===Math.max(...frac)?"flow-high":"",text:n+"%"})));
    };
    box.append(el("table",{class:"flow-pace","aria-label":"想定ペースの比率"},
      el("thead",{},el("tr",{},el("th",{scope:"col",text:"想定ペース"}),
        labels.map(([,name])=>el("th",{scope:"col",text:name})))),
      el("tbody",{},row("コース・頭数",f.base),row("脚質込みの試算",f.pace))));
  } else {
    box.append(el("p",{class:"meta",text:"ペースは保留　"+(f.reason || "資料不足")}));
  }
  if (!f.known) return box;
  box.append(line("逃げ候補",lead.length ? nameList(lead) : "該当なし"));
  const missing=f.total-f.known;
  const contest=lead.length>1 ? "先頭を争う可能性があります。" :
    lead.length===1 ? "他馬が控えれば単騎で運べる可能性があります。" : "先頭を取る馬は絞れません。";
  box.append(el("p",{class:"meta",text:"逃げ候補と先行で"+f.front_count+"頭。"+contest+
    (missing ? "通過順不明の"+missing+"頭は判定外です。" : "")+" 印・買い目への加点なし。"}));
  const detail=el("details",{},el("summary",{text:"隊列の見込みと各馬の通過順"}));
  const stay=entries.filter(e=>["逃げ候補","先行"].includes(e.style) && e.held>=2);
  const close=entries.filter(e=>["中団","後方"].includes(e.style) && e.gain>=2);
  detail.append(line("前が残る場合",stay.length ? nameList(stay) : "該当なし"),
    line("前が競る場合",close.length ? nameList(close) : "該当なし"),
    el("p",{class:"meta",text:"前残りは逃げ・先行で4角前方3分の1から3着内、競る場合は中団・後方で4角から2つ以上順位を上げた実績が、それぞれ2走以上ある馬。"}));
  for (const group of ["逃げ候補","先行","中団","後方","不明"]) {
    const members=entries.filter(e=>e.style===group);
    if (!members.length) continue;
    const section=el("div",{class:"flow-group"},el("b",{text:group+"　"+members.length+"頭"}));
    for (const e of members) {
      const hints=[];
      if (e.runs.length===1) hints.push("1走のみ");
      if (e.variable) hints.push("位置に幅あり");
      if (e.runs.length && !e.nearby) hints.push("距離差が全走400m超");
      const heading=el("div",{class:"flow-line"},el("b",{text:who(e)}),
        el("span",{class:"meta",text:hints.join(" ／ ")}));
      const runText=e.runs.map(r=>r.place+r.distance+"m "+(r.pace||"—")+"　"+r.first+"→"+r.last+"→"+r.finish+"着（"+r.size+"頭）");
      section.append(el("div",{class:"flow-entry"},heading,el("div",{class:"flow-runs"},
        runText.length ? runText.map(text=>el("span",{text})) : el("span",{text:"条件に合う通過順なし"}))));
    }
    detail.append(section);
  }
  detail.append(el("p",{class:"meta",text:"新しい順に、最初の通過順位 → 4角 → 着順。過去の流れはSがスロー、Mがミドル、Hがハイ。保存結果を照合できない場合は — と表示。JRAの直近5走から同じ芝・ダートの完走を最大3走使用。半数以上で最初に先頭なら逃げ候補、それ以外は頭数に対する位置の中央値で前・中・後に分類。"}),
    el("p",{class:"meta",text:"コース・頭数は競馬場、芝・ダート、距離、頭数から推定。脚質込みでは各馬の先頭率と前方率も使用。脚質を加える効果は検証中です。"}));
  box.append(detail);
  return box;
}

// 過去の勝ち馬条件を、同じ重賞で翌年以降も比較できた回だけで見直す。
function mdFilterPanel(view, entries, byKey) {
  if (view?.version!=="grade-filter-20261216-v1" || !Array.isArray(view.keep)) return null;
  const labels={candidate:"確認候補",few:"比較3回未満",below:"単勝基準以下",fragile:"1回の影響大",
    market:"人気の基準",constant:"全馬で同じ"};
  const rows=Object.entries(view.rules||{});
  if (!rows.length || rows.some(([,s])=>!labels[s?.status] || !Number.isFinite(s.expected))) return null;
  const top=view.keep.length ? view.keep.join(" ／ ") : "該当なし";
  const details=el("details",{class:"md-filter"},el("summary",{text:"この重賞での確認候補　"+top}));
  details.append(el("p",{text:"当時までの条件をその後の同じ競馬場・距離・芝ダートで確認。3回以上比較でき、どの1回を外しても単勝からの見込みを上回る条件を表示します。効果は検証中です。"}));
  for (const [name,s] of rows.sort(([,a],[,b])=>Number(b.status==="candidate")-Number(a.status==="candidate"))) {
    const n=s.n ? s.n+"回で該当馬が"+s.wins+"勝 ／ 見込み"+s.expected.toFixed(2)+"勝" : "比較できた回なし";
    details.append(el("div",{class:"md-filter-line"},el("b",{text:name}),el("span",{text:labels[s.status]}),
      el("small",{text:n+(Number.isInteger(s.matched) ? "　今回"+s.matched+"頭該当":"")})));
  }
  const trial=entries?.[0]?.filter_check;
  if (trial?.version===view.version && trial.event===view.event && trial.through===view.through &&
      trial.head===entries[0].key && view.keep.length && JSON.stringify(view.keep)===JSON.stringify(trial.keep) &&
      byKey?.get(trial.pick)?.horse_id===trial.horse_id && entries.some(e=>e.key===trial.pick && e.horse_id===trial.horse_id)) {
    const h=byKey.get(trial.pick);
    details.append(el("p",{text:"候補だけで選んだ軸　"+[h.umaban,h.name].filter(Boolean).join(" ")+
      (trial.head===trial.pick ? "（現行と一致）":"（現行と異なります）")+"。検証用で、印・買い目は変えません。"}));
  }
  return details;
}

// 先着相手の「その後」を出走前までで確認。分母には後続の完走を確認できた相手だけを含める。
function opponentBrief(h) {
  const r=h?.opponent_review;
  if (!r?.matched) return r?.reason || "対戦データ未確認";
  const prefix=r.matched<r.runs ? r.matched+"/"+r.runs+"走照合　" : "";
  if (!r.beaten) return prefix+"照合した近走に先着相手なし";
  if (!r.followed) return prefix+"先着"+r.beaten+"頭、その後の完走未確認";
  return prefix+"先着"+r.beaten+"頭中、その後を確認"+r.followed+"頭 ／ 勝利"+r.winners+"・3着内"+r.top3+"・重賞3着内"+r.graded_top3+"頭";
}

function opponentDetail(h) {
  const r=h.opponent_review;
  if (!r) return null;
  const box=el("details",{class:"knowledge"},el("summary",{text:"先着相手のその後　"+opponentBrief(h)}));
  if (r.matched) box.append(el("p",{class:"meta",text:"対象"+r.runs+"走のうち"+r.matched+"走を照合。複数回先着した相手は直近の対戦から確認。"+(r.reason||"")}));
  for (const x of r.examples||[]) {
    box.append(el("div",{class:"opponent-history"},el("b",{text:x.name}),
      el("span",{text:x.date+" "+x.race_name+" "+x.finish+"着"+(Number.isInteger(x.own_finish) ? "（"+h.name+" "+x.own_finish+"着）" : "")}),
      el("span",{text:"その後　"+x.later_date+" "+x.later_name+" "+(x.later_grade||"")+" "+x.later_finish+"着"})));
  }
  if (r.beaten>r.followed) box.append(el("p",{class:"meta",text:(r.beaten-r.followed)+"頭はその後の完走未確認。未確認を敗戦として数えません。"}));
  return box;
}

function opponentPanel(d) {
  const s=d.opponent_summary;
  if (s?.version!=="opponents-20261216-v1" || d.result) return null;
  const panel=el("details",{class:"md-live opponent-panel"},
    el("summary",{text:"先着した相手のその後　"+s.checked+"／"+s.total+"頭の近走を照合"}));
  panel.append(el("p",{class:"meta",text:(s.reason ? s.reason+"。":"")+
    "中央近5走のうち新潟を除く平地で照合。今回出走しない相手も対象。"+(s.through ? s.through+"までの保存結果を使用。":"")+
    "成績は相手の実頭数です。勝利・重賞3着内は3着内に含みます。詳細は馬名を開いて確認できます。"}));
  for (const h of d.horses) {
    if (!h.opponent_review || ["cancelled","excluded"].includes(h.runner_status)) continue;
    panel.append(el("div",{class:"opponent-line"},el("b",{text:[h.umaban,h.name].filter(Boolean).join(" ")}),
      el("span",{text:opponentBrief(h)})));
  }
  return panel;
}

// 代替▲や相手頭数を変えたときは、現在の組み合わせに含まれる馬だけを照合。
function opponentPicks(d, picks, label) {
  if (d.opponent_summary?.version!=="opponents-20261216-v1" || d.result) return null;
  const horses=new Map(d.horses.map(h=>[h.key,h]));
  if (horses.size!==d.horses.length || !picks.every(e=>e.horse_id && horses.get(e.key)?.horse_id===e.horse_id)) return null;
  const box=el("details",{class:"opponent-picks"},el("summary",{text:label}));
  for (const key of new Set(picks.map(e=>e.key))) {
    const h=horses.get(key);
    box.append(el("p",{class:"meta",text:[h.umaban,h.name].filter(Boolean).join(" ")+"　"+opponentBrief(h)}));
  }
  return box;
}

function mdPreview(d) {
  const m = d.md_forecast;
  if (d.result) return null;
  if (!m?.entries?.length) {
    const w = d.md_waiting;
    if (!w) return null;
    if (!Object.keys(w.rules).length) return el("p",{class:"meta",
      text:w.name+"は過去"+w.years.length+"回で基準を満たす共通点がないため、比較用の2点はありません。"});
    return el("details",{class:"md-live"},
      el("summary",{text:w.name+"　勝ち馬の共通点（過去"+w.years.length+"回）"}),
      el("p",{text:Object.entries(w.rules).map(([k,[n,t]])=>k+" "+n+"/"+t).join(" ／ ")}),
      mergedRuleNote(w.merged),
      mdFilterPanel(w.shortlist),
      el("p",{text:"評価は保留中です。枠順と全頭の発売中オッズがそろってから出馬表を更新してください。"}));
  }
  const byKey = new Map(d.horses.map(h=>[h.key,h]));
  if (m.entries.some(e=>byKey.get(e.key)?.horse_id !== e.horse_id)) return null;
  const pct = n => (100*n).toFixed(1)+"%";
  const rules = Object.entries(m.common?.used || {});
  const pooled = m.course?.mode === "pooled";
  const box = el("section", {class:"md-live"},
    el("div", {class:"md-live-title"}, el("b",{text:m.ticket ? "血統＋市場＋重賞の共通点" : "血統＋市場の3着内見込み"}),
      el("span",{text:"検証中　"+m.at.slice(11,16)+"時点"})),
    el("div", {class:"md-live-picks"}, m.entries.slice(0,3).map(e=>el("div",{},
      el("b",{text:[e.mark,e.umaban,byKey.get(e.key).name].filter(Boolean).join(" ")}),
      el("span",{text:m.ticket ? "共通点 "+(rules.length-e.fails.length)+"/"+rules.length : "3着内 "+pct(e.top3)})))));
  const focus=mdFilterPanel(m.shortlist,m.entries,byKey);
  if (focus) box.append(focus);
  if (pooled) box.append(courseImpact(m));
  if (m.ticket && d.g1_budget) {
    const review=mdAxisReview(d,byKey);
    if (review) box.append(review);
    const [a,b,c] = m.entries, alt=mdPartnerPick(d);
    const line = el("b",{}), change=el("input",{type:"checkbox"});
    const note = el("span", {class:"meta", role:"status"});
    const button = el("button", {class:"btn", text:"比較用の2点を開く", onclick:()=>{
      if (S.data !== d || S.view !== "race") return;
      const alternate=!!change.checked;
      const shape = mdTrialShape(d, Date.now(), alternate);
      if (!shape) { note.textContent = "オッズを更新し、出走馬と指定の軸・消しを確認してください。"; return; }
      const origin=alternate?"GⅠ・相手入替（検証用）":"重賞の共通点（検証用）";
      S.form = kbNorm({race_id:d.race_id,...shape,origin,source:null,result:null,
        trial:{kind:"g1-md",alternate,key:mdTrialKey(d,alternate),origin}});
      if (isNarrow()) S.mTab="buy";
      render();
      kbShowBuilder();
    }});
    const picked=el("div",{});
    const refresh=()=>{
      const alternate=!!change.checked, second=alternate ? alt : c;
      const check=opponentPicks(d,[a,b,second],"この2点の対戦実績");
      picked.replaceChildren(...(check ? [check] : []));
      line.textContent=m.ticket+"　"+a.umaban+(m.ticket==="馬単"?" → ":" － ")+b.umaban+"・"+second.umaban;
      button.disabled=!mdTrialShape(d, Date.now(), alternate);
      note.textContent=button.disabled ? "更新時刻・出走馬・指定の軸と消しを確認するまで保留" : "";
    };
    if (alt && mdTrialShape(d, Date.now(), true)) {
      const who=e=>e.umaban+" "+byKey.get(e.key).name;
      change.addEventListener("change",refresh);
      box.append(el("div",{class:"course-impact"},
        el("label",{},change,el("b",{text:" 相手2頭目を替える　"+who(c)+" → "+who(alt)})),
        el("span",{text:"前走GⅠで3着以内。「"+alt.fails[0]+"」だけを外れ、単勝と産駒成績で比べると▲より上。◎・○と券種は固定し、選んだ2点だけを開きます。"})));
    }
    refresh();
    box.append(el("div", {class:"md-live-action"}, line,button,note),picked);
    if (m.spread && m.spread.budget===d.g1_budget) {
      box.append(mdSpreadPanel(d,byKey));
      const dual=mdDualPanel(d,byKey);
      if (dual) box.append(dual);
    }
  }
  const detail = el("details", {}, el("summary",{text:"全頭の3着内見込みと評価理由"}));
  if (m.common) {
    detail.append(el("p",{text:m.common.name+"の過去"+m.common.years.length+"回で、"+
      (rules.length ? "勝ち馬に共通した条件（該当数／確認数）" : "全頭を比較できる共通点がないため、比較用の2点はありません。")}));
    if (rules.length) detail.append(el("p",{text:rules.map(([k,[n,t]])=>k+" "+n+"/"+t).join(" ／ ")}));
    const merged=mergedRuleNote(m.common.merged);
    if (merged) detail.append(merged);
    if (m.common.omitted.length) detail.append(el("p",{text:"未確認の馬がいるため全頭の比較から外した条件　"+m.common.omitted.join("・")}));
  }
  if (m.ticket) detail.append(el("p",{text:"共通点が多い順。同数なら単勝からの見込みに父の成績を加味し、軸は1着、相手は3着内を重視。"+
    (pooled ? "資料を照合でき、同コース・同人気帯で他コースと比較できる産駒実績が10走以上ある馬は、距離と競馬場の個別補正をコース補正に置き換えます。ほかは従来どおりです。" : "")+
    (d.g1_budget ? "軸の単勝が2.9倍以下は馬単、3〜5.9倍は馬連、6倍以上はワイド。" : "GⅠ以外は評価の比較のみ。")+"利益は未確認です。"}));
  detail.append(el("p",{text:"3着内の表は全馬の単勝と頭数が基準。父の同人気帯が30走以上なら、出走数に応じて縮めた差の20%を反映します。"+
    (pooled ? "さらに対象馬は馬場不問のコース成績で補正します。合計300%に再配分するため、ほかの馬の確率も少し動きます。" : "全頭で合計300%に調整。")+"重賞の共通点はこの確率に含みません。"}));
  const tbody = el("tbody");
  for (const e of m.entries) {
    const h=byKey.get(e.key), info = e.n == null ? "未収録" : e.n+"走";
    const name=el("td",{text:(e.mark||"")+e.umaban+" "+h.name});
    if (pooled && Number.isFinite(e.course_factor)) name.append(el("span",{class:"course-applied",text:"コース補正"}));
    tbody.append(el("tr",{},name,
      el("td",{class:"n",text:pct(e.base)}),el("td",{class:"n",text:pct(e.top3)}),
      el("td",{text:(h.sire || h.sire_book?.name || "父不明")+" "+info}),
      m.ticket ? el("td",{class:"wrap",text:e.fails.join("・")||"すべて該当"}) : null));
  }
  detail.append(el("div",{class:"table-scroll"},el("table",{class:"pp"},
    thead(["馬名","市場基準","血統込み","父・同人気帯",...(m.ticket?["外れた条件"]:[])],[1,2]),tbody)));
  box.append(detail);
  return box;
}

// 同じ時点の従来方式との差を表示。相手2頭の順番だけが変わっても2点は同じ。
function courseImpact(m) {
  const rows=m.entries, n=m.course.applied;
  const note=el("div",{class:"course-impact"},
    el("b",{text:"コース補正（馬場不問）　"+n+"/"+rows.length+"頭に適用"}));
  if (!n) {
    note.append(el("span",{text:"対象馬がいないため従来方式で評価"}));
    return note;
  }
  if (!m.ticket || rows.length<3 || rows.some(e=>!Number.isInteger(e.course_baseline?.rank))) return note;
  const old=rows.slice().sort((a,b)=>a.course_baseline.rank-b.course_baseline.rank);
  const kind=old[0].course_baseline.ticket;
  if (!kind || old.some((e,i)=>e.course_baseline.rank!==i+1 || e.course_baseline.ticket!==kind)) return note;
  const changes=[];
  if (old[0].key!==rows[0].key) changes.push("◎ "+old[0].umaban+"番 → "+rows[0].umaban+"番");
  const before=old.slice(1,3), after=rows.slice(1,3);
  const diff=(a,b)=>a.filter(e=>!b.some(x=>x.key===e.key)).map(e=>e.umaban).join("・");
  const out=diff(before,after);
  if (out) changes.push("相手 "+out+"番 → "+diff(after,before)+"番");
  if (kind!==m.ticket) changes.push(kind+" → "+m.ticket);
  note.append(el("span",{text:changes.length ? "従来からの変更　"+changes.join(" ／ ") : "軸と2点は従来と同じ"}));
  return note;
}

// 人気帯はその時刻の単勝に対応するものを使う。切替は保存済み集計の閲覧に限定。
function coursePreview(d) {
  const c = d.md_forecast?.course, ctx = d.context;
  if (!c?.entries?.length || d.result || d.odds_meta?.status !== "middle" ||
      !["GI","G1"].includes(String(ctx?.grade).normalize("NFKC").trim().toUpperCase()) ||
      !["芝","ダート"].includes(c.surface) || c.surface !== ctx.surface ||
      c.venue !== ctx.venue || c.distance !== ctx.distance) return null;
  const horses = runnersOf(d), byKey = new Map(c.entries.map(e=>[e.key,e]));
  if (byKey.size !== c.entries.length || byKey.size !== horses.length ||
      horses.some(h=>!h.key || !h.horse_id || byKey.get(h.key)?.horse_id !== h.horse_id)) return null;

  const states = ["良","稍重","重","不良"], all = "馬場不問";
  const pooled = c.mode==="pooled";
  const initial = pooled ? all : [c.assumed,c.official].find(x=>states.includes(x)) || all;
  const course = c.venue+" "+c.surface+c.distance+"m";
  const panel = el("details",{class:"md-live course-panel"},
    el("summary",{text:"産駒のコース別成績　"+course}),
    el("p",{text:"父・競馬場・芝／ダート・距離・単勝人気帯が同じ産駒の実績です。新潟を除くJRA平地の全クラスが対象です。"+
      (pooled ? "予想には馬場不問を使います。馬場別は参考と検証用です。" : "印や買い目には反映しません。")}),
    el("p",{text:"他コースの目安は、同じ父・芝ダート・人気順位・頭数区分で比べた3着内の見込みです。比較できた走りが10走以上のときに表示します。"}),
    el("p",{text:(c.official ? "発表馬場は"+c.official+"。" : "発表馬場は未確認です。")+
      (c.assumed ? "想定の"+c.assumed+"は表示のみです。" : "")+
      (pooled ? "馬場を切り替えても印・買い目・投票シートは変わりません。" : "馬場を切り替えて比較できます。")}));
  const note = el("p",{role:"status"}), body = el("tbody");
  const buttons = [all,...states].map(state=>el("button",{
    type:"button",text:state,onclick:()=>show(state)
  }));
  const rate = (hits,n) => el("td",{},el("b",{text:(100*hits/n).toFixed(1)+"%"}),
    el("span",{text:hits+"/"+n}));
  function show(state) {
    for (const b of buttons) b.setAttribute("aria-pressed",String(b.textContent===state));
    let enough=0;
    body.replaceChildren();
    for (const h of horses) {
      const e=byKey.get(h.key), r=state===all ? e.all : e.by_going?.[state];
      const header=el("th",{scope:"row"}, el("b",{text:h.umaban+" "+h.name}),
        el("span",{text:"父 "+(e.sire || h.sire || "不明")+"　"+e.group}),
        e.through ? el("span",{text:e.through+"まで"}) : null);
      if (pooled && state===all && e.through) {
        if (e.verified===false) header.append(el("small",{text:"資料の照合待ち"}));
        else if (r?.n>=10 && r.matched<10) header.append(el("small",{text:"比較できるのは"+r.matched+"走"}));
      }
      const row=el("tr",{},header);
      if (!e.through || !r || ![r.n,r.wins,r.top3_n].every(Number.isInteger) ||
          r.wins<0 || r.wins>r.top3_n || r.top3_n>r.n || !r.n) {
        const reason = !e.through ? "父未収録" : r?.n===0 ? "該当0走" : "集計不明";
        row.append(el("td",{class:"course-none",colspan:2,text:reason}));
      } else {
        if (r.n<10) header.append(el("small",{text:"10走未満"}));
        else enough++;
        if (Number.isInteger(r.matched) && r.matched>=10 && r.matched<=r.n &&
            Number.isInteger(r.hits) && Number.isFinite(r.expected)) {
          header.append(el("span",{class:"course-comp",text:"比較可能な"+r.matched+"走で3着内"+r.hits+"回。ほかのコースなら"+r.expected.toFixed(1)+"回が目安"}));
        }
        row.append(rate(r.wins,r.n), rate(r.top3_n,r.n));
      }
      body.append(row);
    }
    note.textContent = (pooled && state===all ? all+"　補正を適用したのは"+c.applied+"/"+horses.length+"頭。" :
      state+"　10走以上の実績があるのは"+enough+"/"+horses.length+"頭。")+"分母は産駒の出走数です。";
  }
  panel.append(el("div",{class:"course-options",role:"group","aria-label":"比較する馬場状態"},buttons),note,
    el("table",{"aria-label":course+"の同じ人気帯の産駒成績"},
      el("thead",{},el("tr",{},["馬名・父・人気帯","勝率","3着内率"].map(text=>el("th",{scope:"col",text})))),
      body));
  show(initial);
  return panel;
}

function predictionPanel(d) {
  const f = latestForecast(d), fm = forecastMarks(d), user = getMarks(d.race_id);
  const rows = [];
  if (f) rows.push({ id: "saved", who: `${f.author || "Claude"}の予想`, ver: f.stage || f.file, when: fmtTime(f.created_at),
    marks: markList(d, (h) => fm.get(h.horse_id)),
    refs: f.references?.length ? f.references : ["参照の記録なし（「根拠を読む」の各馬の理由を参照）"], f });
  rows.push({ id: "engine", who: "血統エンジン", ver: "アプリの自動評価",
    marks: markList(d, (h) => h.form_ai?.mark),
    refs: ["近走で戦った相手と着順から計算した力の点、産駒資料の条件別成績、資料の騎手欄", "点数の計算ではオッズ（市場）は見ない"] });
  rows.push({ id: "market", who: "市場", ver: "アプリの主予想",
    marks: markList(d, (h) => h.ai?.mark),
    refs: [d.prediction?.ready
      ? `主予想：市場基準。単勝オッズの人気順（${d.odds_meta?.official_datetime || "時刻不明"}）。主予想は人気順のまま、血統を加えた効果は別に集計`
      : `主予想は保留：${d.prediction?.reason || "オッズ未取得"}` +
        (d.market_summary?.source === "yoso" ? "（予想オッズは市場実測ではないので、各馬の「予想オッズの目安」を参考に）" : "")] });
  if (Object.values(user).includes("◎")) rows.push({ id: "user", who: "あなたの印", ver: "画面で付けた印",
    marks: markList(d, (h) => user[horseKey(h)]), refs: ["各馬の印ボタンで付けたもの"] });
  const canSheet = d.horses.every((h) => h.umaban || (h.runner_status && h.runner_status !== "entered"));
  const srcIds = new Set(sheetSources(d).map((x) => x.id));
  const panel = el("section", { class: "preds" }, el("h3", { text: "予想（誰の予想か・何を参照したか）" }));
  const guide = kbSavedGuide(d);
  if (guide) panel.append(guide);
  const checked=opponentPanel(d);
  if (checked) panel.append(checked);
  const md = mdPreview(d);
  if (md) panel.append(md);
  else if (d.md_forecast_error) panel.append(el("p", {class:"meta",text:d.md_forecast_error}));
  const course = coursePreview(d);
  if (course) panel.append(course);
  else if (d.md_forecast?.course_error) panel.append(el("p",{class:"meta",text:d.md_forecast.course_error}));
  const flow = flowPreview(d);
  if (flow) panel.append(flow);
  else if (d.flow_error) panel.append(el("p",{class:"meta",text:d.flow_error}));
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
        title: ok ? (guide && r.f ? "印をすべて使用。△・☆も相手に含めます" : "この印で欄を埋めた状態で買い目を組む画面を開きます（フォーメーション・ボックス）") : "◎が1頭あり、馬番が決まると組めます",
        text: "この印で買い目を組む", onclick: () => autoTickets(d, r.id) })));
    if (r.id === "engine") {
      const review = engineReview(d);
      if (review) row.append(review);
    }
    if (r.f) {
      if (guide && ok) row.append(el("span", { class: "refs kb-all-note", text: "印から組む場合は押さえも含みます" }));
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
  if (isNarrow()) S.mTab = "buy";   // スマホは買い目のタブへ（2026-12-12）
  render();
  kbShowBuilder();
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
  // 口数の変更・再表示では比較案の照合を続ける。手で組み替えた時や別の本線に切り替えた時は解除。
  if (f.trial && f.origin !== f.trial.origin) delete f.trial;
  lsSet(formKey(f.race_id), JSON.stringify({ type: f.type, mode: f.mode, cols: f.cols, axisPos: f.axisPos || 1, multi: !!f.multi,
    unit: f.unit || 1, source: f.source && { id: f.source.id, label: f.source.label }, trial: f.trial }));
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
    if (typeof old.trial?.key === "string" && (old.trial.kind==="g1-md" || /^比較案 /.test(old.trial.origin)))
      Object.assign(form, {trial:old.trial, origin:old.trial.origin, trialOpen:old.trial.kind!=="g1-md"});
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
const KB = { race: null, win: null, winError: null, odds: new Map(), at: new Map(), meta: {}, resp: new Map(), axes: new Map(), auto: {} };
function kbOddsFor(rid) {
  if (KB.race !== rid) {
    kbAutoStop();
    kbLiveStop();
    KB.win = null;
    KB.winError = null;
    Object.assign(LIVE, { busy: false, last: 0, err: null, gap: KB_LIVE_MS });
    KB.race = rid; KB.odds = new Map(); KB.at = new Map(); KB.meta = {}; KB.resp = new Map(); KB.axes = new Map(); KB.auto = {};
  }
  return KB;
}
function kbAutoStop() {
  if (typeof clearTimeout !== "function") return;
  for (const k of ["sheetT", "axisT", "cartT"]) if (KB.auto[k] != null) clearTimeout(KB.auto[k]);
}
// 組別オッズの受信で入力欄を作り直すと、入力途中でキーボードが閉じてしまう。
// 取得は続け、表示は編集の終了まで待つ。change で描画済みの欄は更新不要。
const kbEditing = new WeakSet();
function kbRender() {
  if (S.view !== "race" || !S.data) return;
  const field = document.activeElement;
  if (!field?.matches?.(".kb-in,.kb-sel")) return render();
  if (kbEditing.has(field)) return;
  kbEditing.add(field);
  field.addEventListener("blur", () => {
    kbEditing.delete(field);
    setTimeout(() => { if (field.isConnected) kbRender(); }, 0);
  }, {once:true});
}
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
  LIVE.busy = f;
  let failure = null;
  try { await kbLiveRead(d, f); } catch (e) { failure = e; }
  if (LIVE.busy !== f) return;  // 別のレースの読み直しを止めない
  LIVE.busy = false;
  if (S.form !== f || S.data !== d) { kbRender(); return; }
  if (failure) {
    LIVE.err = { at: Date.now(), msg: failure.message };
    LIVE.gap = Math.min(LIVE.gap * 2, KB_LIVE_MAX);
  } else {
    LIVE.err = null;
    LIVE.gap = KB_LIVE_MS;
    LIVE.last = Date.now();
  }
  kbRender();
  if (S.form === f) kbLiveStart();
}
// 発表日時は同じ提供元の日本時間。発売中から予想オッズに戻る応答も古いものとして扱う。
const KB_WIN_STATUS = ["yoso", "middle", "result"];
function kbWinOlder(w, base) {
  if (!base) return false;
  return KB_WIN_STATUS.indexOf(w.status) < KB_WIN_STATUS.indexOf(base.status)
    || (base.official_datetime && (!w.official_datetime || w.official_datetime < base.official_datetime));
}
const kbValidWin = (price) => Number.isFinite(price) && price >= 1;

// 1回分：単勝・人気、見ている組、投票内容の組。maxAge は間隔の半分（ほかの道で直前に読んだ組は読み直さない）
async function kbLiveRead(d, f) {
  const rid = d.race_id, age = KB_LIVE_MS / 2;
  const current = () => S.data === d && S.form === f && KB.race === rid && S.view === "race";
  try {
    const w = await kbApi(`/api/win-odds?race_id=${rid}`);
    if (!current()) return;
    if (w.race_id !== rid || !KB_WIN_STATUS.includes(w.status)
        || !runnersOf(d).every((h) => kbValidWin(w.odds?.[h.umaban]?.odds))) {
      throw new Error("全出走馬の単勝オッズを確認できません");
    }
    if (kbWinOlder(w, KB.win) || kbWinOlder(w, d.odds_meta)) throw new Error("前回より古い単勝オッズを受信しました");
    KB.win = w;
    KB.winError = null;
  } catch (e) {
    if (!current()) return;
    KB.winError = e.message;
    throw e;
  }
  if (f.view === "odds") {
    const ax = f.axis;
    if (ax && KB.axes.has(ax) && f.oddsBusy == null) { await kbFetch(rid, kbAxisReqs(d, ax), age); if (KB.race === rid) KB.axes.set(ax, Date.now()); }
  } else if (f.result && !f.result.loading && !f.result.error) {
    const sig = kbFormSig(d, f);
    const rs = await kbFetch(rid, kbRequests(f), age);
    // 読んでいる間に組を変えたら差し替えない（変えた形は kbAuto が読む）
    if (S.form === f && kbFormSig(d, f) === sig && f.result && !f.result.loading && !f.result.error) f.result = kbBuildResult(f, rs);
  }
  if (!current()) return;
  const lines = kbState(d).lines;
  if (lines.length) await kbFetch(rid, lines.flatMap((l) => kbRequests(kbShape(l))), age);
}
// 買い目を組む画面で使う単勝・人気：リアルタイムの単勝（KB.win）があれば差し替えた写し（レースの画面の馬柱は解析のまま）
function kbLiveData(d) {
  if (KB.race !== d.race_id) return d;
  // 失敗時に出馬表の古い数字で補うと、取消馬や別時点の馬を1番人気にしてしまう。
  if (KB.winError) return { ...d, odds_meta: { winError: KB.winError },
    horses: d.horses.map((h) => ({ ...h, odds: null, win_ninki: null })) };
  const w = KB.win;
  if (!w || kbWinOlder(w, d.odds_meta)) return d;
  return { ...d, odds_meta: { ...d.odds_meta, status: w.status, official_datetime: w.official_datetime, live: true },
    horses: d.horses.map((h) => {
      const quote = w.odds[h.umaban];
      return { ...h, odds: quote?.odds ?? null, win_ninki: quote?.ninki ?? null };
    }) };
}
// 見出しの横の表示：自動で更新しているか・いつのオッズか・止めている理由
function kbLiveBadge(d, f) {
  const why = kbLiveWhyNot(d, f);
  if (why && why !== "closed") return el("span", { class: "meta kb-live off", text: why });
  const w = KB.race === d.race_id && !KB.winError ? KB.win : null;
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
const KB_VOID = new Set(["取", "消", "取消", "出走取消", "取り消し", "除", "除外", "競走除外", "出走除外"]);
function kbVoid(d, fin, u) {
  const f = fin?.get(u);
  if (KB_VOID.has(f)) return true;
  if (f !== undefined) return false;
  const h = d.horses.find((x) => x.umaban === u);
  return ["cancelled", "excluded"].includes(h?.runner_status);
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
// scripts/pnl.py の triple_verified と同様、1〜3着の同着全通りを払い戻し表と照合する。
function kbTriplesVerified(rows, ordered, pay) {
  const finish = new Map(rows.map(x => [String(x.umaban), Number(x.chakujun)]));
  if (finish.size !== rows.length) return false;
  const top = [...finish.keys()].filter(n => [1, 2, 3].includes(finish.get(n)));
  const places = top.map(n => finish.get(n)).sort(byNum).slice(0, 3);
  if (places.some(v => places.indexOf(v) + 1 !== v)) return false;
  if (top.length < 3) {
    // 着順表を省略した旧データでは、分かる着と矛盾しない1組だけ許す。
    if (pay.size !== 1 || new Set(places).size !== places.length) return false;
    const nums = pay.keys().next().value.split("-");
    return nums.every(n => !finish.has(n) || top.includes(n)) &&
      top.every(n => nums.includes(n) && (!ordered || nums[finish.get(n) - 1] === n));
  }
  const pools = places.map(v => top.filter(n => finish.get(n) === v));
  const expected = new Set();
  for (const a of pools[0]) for (const b of pools[1]) for (const c of pools[2]) {
    if (a === b || b === c || a === c) continue;
    expected.add((ordered ? [a, b, c] : [a, b, c].sort(byNum)).join("-"));
  }
  return expected.size === pay.size && [...expected].every(k => pay.has(k));
}
// 100円あたりの払戻。0円は外れ、null は払戻表が不完全で判定できない場合。
function kbPayouts(d, t) {
  const p = d.result?.payout?.[BET[t][0]];
  const [, size, ordered] = BET[t];
  if (d.result?.provisional || !Array.isArray(p?.result) || !Array.isArray(p?.payout) ||
      !p.payout.length || p.result.length !== p.payout.length * size) return null;
  const pay = new Map();
  for (const [i, value] of p.payout.entries()) {
    const amount = String(value).trim().match(/^([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)円?$/);
    const yen = amount && Number(amount[1].replaceAll(",", ""));
    const nums = p.result.slice(i * size, (i + 1) * size).map(String);
    if (!Number.isSafeInteger(yen) || yen <= 0 ||
        nums.some(n => !/^[1-9]\d?$/.test(n) || Number(n) > (isWaku(t) ? 8 : 18)) ||
        (!isWaku(t) && new Set(nums).size !== size)) return null;
    const key = (ordered ? nums : nums.sort(byNum)).join("-");
    if (pay.has(key)) return null;
    pay.set(key, yen);
  }
  if (size === 3 && !kbTriplesVerified(d.result.rows || [], ordered, pay)) return null;
  // 1、2着同着の払戻が1組丸ごと欠けた場合も外れ扱いしない。枠連は同じ枠の組をまとめる。
  if (["3", "4", "6"].includes(t)) {
    const rows = d.result.rows || [];
    const first = rows.filter(x => Number(x.chakujun) === 1);
    const second = first.length > 1 ? first : rows.filter(x => Number(x.chakujun) === 2);
    const frames = isWaku(t) && new Map(d.horses.map(h => [String(h.umaban), h.waku]));
    const expected = new Set();
    for (const a of first) for (const b of second) {
      if (a === b) continue;
      const ns = [a, b].map(x => frames ? frames.get(String(x.umaban)) : x.umaban);
      expected.add((ordered ? ns : ns.sort(byNum)).join("-"));
    }
    if (!expected.size || expected.size !== pay.size || [...expected].some(k => !pay.has(k))) return null;
  }
  return pay;
}
function kbPay(d, t, c, table = kbPayouts(d, t)) {
  if (!table) return null;
  return table.get((BET[t][2] ? c : [...c].sort(byNum)).join("-")) ?? 0;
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
  if (name === "三連単" && top(3) === 3) {
    const trio = pay("7", [...c].sort(byNum));
    if (trio == null) return "3頭とも3着内（三連複の払戻は確認待ち）";
    return trio > 0 ? "着順違い（三連複なら的中）" : "3頭とも3着内（同着で三連複も外れ）";
  }
  if (name === "三連単") return top(3) === 2 ? "2頭が3着内" : "";
  if (name === "三連複") return top(3) === 2 ? "2頭が3着内" : "";
  return "";
}

// 惜しいの近い順（行の印には一番近いものを出す）
const KB_NEAR_ORDER = ["裏", "着順違い", "3頭とも3着内", "1着は的中・相手が3着", "1頭が3着", "2頭が3着内", "2着は的中", "1着は的中", "1着に置いた馬が2着", "1着に置いた馬が3着", "1頭だけ2着内", "1つの枠だけ2着内", "1頭だけ3着内"];
const kbNearRank = (n) => { const i = KB_NEAR_ORDER.findIndex((p) => n.startsWith(p)); return i < 0 ? 99 : i; };

/* 保存予想の組だけを使う。印の一括入力や人気連動の候補とは独立。 */
function kbSavedPlan(d) {
  const f = latestForecast(d);
  if (!f || d.result) return null;
  const author = f.author || "Claude";
  if (f.pass || (!f.tickets?.length && /(?:^|・)見送り$/.test(f.stage || ""))) return { author, skip: true };
  // md-v3 は本線の馬単と比較用の馬連を併記。券種の指定がない混在記録は選ばない。
  const tickets = (f.tickets || []).map((t,i) => ({...t, entries:f.ticket_entries?.[i]}))
    .filter(t => !f.primary_type || t.type === f.primary_type);
  if (!tickets.length) return null;
  const type = BET_CODE[tickets[0].type];
  if (!type || isWaku(type) || !tickets.every(t => t.type === BET[type][0])) return null;
  const [, size, ordered] = BET[type];
  const run = runnersOf(d);
  const invalid = {author, issue: "出走馬と保存した組を照合できません。取消・変更や馬番をご確認ください。"};
  if (["error", "mismatch"].includes(d.card_update?.status) ||
      (f.ticket_entries && f.ticket_entries.length !== f.tickets.length)) return invalid;
  // 馬名しかない旧版は同じ予想の印から馬IDを確認。記録に番号があれば両方照合する。
  const user = getMarks(d.race_id);
  const pairs = [];
  for (const ticket of tickets) {
    if (ticket.members?.length !== size || (f.ticket_entries && ticket.entries?.length !== size)) return invalid;
    const hs = [];
    for (const [i, name] of ticket.members.entries()) {
      const saved = ticket.entries?.[i];
      const ms = (f.marks || []).filter(m => m.name === name);
      if (ms.length !== 1 || !ms[0].horse_id) return invalid;
      if (ms[0].mark === "消") return {author, issue: name+"は保存予想で「消」と本線が重なっています。セットを保留しました。"};
      const found = run.filter(h => h.horse_id === ms[0].horse_id && h.name === name);
      if (found.length !== 1 || !/^[1-9]\d?$/.test(found[0].umaban)) return invalid;
      if ((saved?.horse_id && saved.horse_id !== found[0].horse_id) ||
          (saved?.umaban != null && String(saved.umaban) !== found[0].umaban)) return invalid;
      if (user[horseKey(found[0])] === "消" || S.forecasts.axis?.excluded?.some(x => x.horse_id === found[0].horse_id))
        return {author, issue:"保存した本線にあなたの消・除外馬が含まれるため、セットを保留しました。"};
      hs.push(found[0]);
    }
    if (new Set(hs.map(h => h.umaban)).size !== size) return invalid;
    pairs.push(hs);
  }
  const nums = pairs.map(hs => hs.map(h => h.umaban));
  const axis = f.marks.find(m => m.mark === "◎")?.horse_id;
  const a = pairs[0].find(h => h.horse_id === axis)?.umaban;
  let mode = "form", cols = [0,1,2].map(i => i < size ? [...new Set(nums.map(c => c[i]))].sort(byNum) : []);
  if (size === 2 && !ordered && a && nums.every(c => c.includes(a))) {
    mode = "nagashi";
    cols = [[a], nums.map(c => c.find(u => u !== a)).sort(byNum), []];
    for (const hs of pairs) if (hs[0].umaban !== a) hs.reverse();
  }
  const shape = {type, mode, cols, axisPos: 1, multi: false};
  // 取り込みで組数が増減する場合や重複は一括入力しない。
  const keys = new Set(nums.map(c => (ordered ? c : [...c].sort(byNum)).join("-")));
  const expanded = kbExpand(shape);
  const exact = keys.size === nums.length && expanded.length === keys.size && expanded.every(c => keys.has(c.join("-")));
  return {author, type, pairs, shape: exact ? shape : null, file: f.file, at: f.created_at};
}

function kbShowBuilder() {
  if (isNarrow()) nkToTabs();
  else $(".formp")?.scrollIntoView?.({ block: "start" });
}

function kbUseSaved(rid, plan) {
  const d = S.data;
  if (!d || d.race_id !== rid || S.view !== "race") return;
  const current = kbSavedPlan(d);
  if (!current?.shape || current.file !== plan.file || current.at !== plan.at ||
      JSON.stringify(current.shape) !== JSON.stringify(plan.shape)) return;
  const f = S.form?.race_id === rid ? S.form : newForm(d);
  const src = sheetSources(d).find(x => x.id === "saved");
  Object.assign(f, current.shape, {view:"sheet", source:src || null, result:null, origin:current.author + "の本線"});
  S.form = f;
  if (isNarrow()) S.mTab = "buy";
  saveForm(f); // 下書きだけ。投票内容・あなたの印には触れない。
  render();
  kbShowBuilder();
}

function kbSavedGuide(d, form = null) {
  const plan = kbSavedPlan(d);
  if (!plan) return null;
  if (plan.issue) return el("p", {class:"kb-warn", text:plan.issue});
  if (plan.skip) return el("div", {class:"kb-pass"}, el("b", {text:"見送り"}), el("span", {text:plan.author+"の予想は印のみ"}));
  const {author, pairs, type, shape} = plan;
  const [kind,,ordered] = BET[type];
  const active = form && shape && !form.multi && form.type === type && form.mode === shape.mode &&
    JSON.stringify(usedCols(form)) === JSON.stringify(usedCols(shape));
  const box = el("section", {class:"kb-guide", "aria-label":author+"の本線", "data-active":String(!!active)});
  const head = el("div", {class:"kb-guide-head"}, el("span", {class:"kb-tag",text:active ? "本線を選択中" : "本線"}),
    el("b", {text:kind+" "+pairs.length+"点"}), el("span", {class:"kb-by",text:[author,plan.at && fmtTime(plan.at).slice(5)].filter(Boolean).join(" ・ ")}));
  const list = el("div", {class:"kb-routes"});
  const more = el("details", {class:"kb-more"}, el("summary", {text:"残りの組を見る"}));
  for (const [i, hs] of pairs.entries()) {
    const route = el("div", {class:"kb-route"}, hs.flatMap((h,j) => [
      j ? el("span",{class:"kb-link",text:ordered ? "→" : "−"}) : null,
      el("span",{class:"kb-runner"}, el("b",{class:"wk wk"+(h.waku||0),text:h.umaban}),el("span",{text:h.name}))
    ]));
    if (active) {
      const us = hs.map(h=>h.umaban);
      const key = (ordered ? us : us.sort(byNum)).join("-");
      const q = form.result?.combos?.find(c=>c.horses.join("-") === key);
      const quote = el("div",{class:"kb-quote"});
      if (q?.odds) {
        const high = q.odds_high && q.odds_high > q.odds;
        const value = odds => yen(odds * form.unit * 100);
        quote.append(el("b",{text:q.odds.toFixed(1)+(high ? "〜"+q.odds_high.toFixed(1) : "")+"倍"}),
          el("span",{text:"払戻目安 "+value(q.odds)+(high ? "〜"+value(q.odds_high) : "")}));
      } else quote.append(el("span",{text:!form.result || form.result.loading ? "オッズを読んでいます" : "オッズ未取得"}));
      route.append(quote);
    }
    (i < 3 ? list : more).append(route);
  }
  if (pairs.length > 3) list.append(more);
  box.append(head,list);
  const check=opponentPicks(d,pairs.flat(),"この本線の対戦実績（現在の出馬表で確認）");
  if (check) box.append(check);
  if (shape && !active) box.append(el("button", {class:"kb-use", type:"button",
    text:"本線"+pairs.length+"点をセット", onclick:()=>kbUseSaved(d.race_id,plan)}));
  return box;
}

/* ---------- どう買うか（今のオッズの1番人気で組む） ---------- */
const kbShinba = (d) => d.context?.grade === "新馬" || /新馬|メイクデビュー/.test(d.race_name || "");
function kbMarket(run) {
  if (!run.every((h) => kbValidWin(h.odds))) return [];
  // 表示の小数1桁が同じでも、票数による人気順は異なる。人気がない旧記録では馬番順。
  const ranked = run.every((h) => Number.isInteger(h.win_ninki) && h.win_ninki >= 1 && h.win_ninki <= run.length)
    && new Set(run.map((h) => h.win_ninki)).size === run.length;
  return [...run].sort((a, b) => a.odds - b.odds || (ranked ? a.win_ninki - b.win_ninki : byNum(a.umaban, b.umaban)));
}
function kbHowToBuy(d) {
  if (["error", "mismatch"].includes(d.card_update?.status) ||
      d.horses.some(h => h.runner_status && !["entered","cancelled","excluded"].includes(h.runner_status))) return null;
  const run = runnersOf(d);
  const mk = kbMarket(run);
  if (mk.length < 3 || run.length !== d.horses.filter(h => !h.runner_status || h.runner_status === "entered").length ||
      new Set(run.map(h => h.umaban)).size !== run.length) return null;
  const F = mk[0].umaban, shinba = kbShinba(d);
  const others = mk.slice(1);
  if (!shinba) {
    if (!others.every((h) => Number.isFinite(h.form_ai?.pts))) return null;
    others.sort((a, b) => b.form_ai.pts - a.form_ai.pts || byNum(a.umaban, b.umaban));
  }
  const picks = others.slice(0, 2).map((h) => h.umaban);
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
// 発走前の比較案。人気と点から決める規則は evaluate_predictions.ticket_plan と同じ。
function kbTrialRule(d) {
  const hb = kbHowToBuy(d);
  if (!hb || !hb.mk.every(h => Number.isFinite(h.form_ai?.pts))) return null;
  const rank = get => [...hb.mk].sort((a,b) => get(b)-get(a) || byNum(a.umaban,b.umaban)).map(h=>h.umaban);
  const engine = rank(h => h.form_ai.pts);
  const F = hb.F, first = hb.picks[0];
  const mixed = [first, hb.mk.slice(1,3).find(h=>h.umaban!==first).umaban];
  const partners = get => !hb.shinba && hb.mk.every(h=>Number.isFinite(get(h)))
    ? rank(get).filter(n=>n!==F).slice(0,2) : null;
  return {favorite:F, picks:hb.picks, mixed, matched:!hb.shinba && engine[0]===F, shinba:hb.shinba,
    plain:partners(h=>h.md_effect?.plain_pts), distance:partners(h=>h.md_distance_trial?.pts)};
}

function kbTrialTimes(d) {
  const race = S.races?.find(r=>r.race_id===d.race_id);
  const day = d.context?.date || "";
  const t = /^([01]?\d|2[0-3]):[0-5]\d$/.test(race?.time || "") && race.time.padStart(5,"0");
  const post = t && day.replaceAll("-","") === S.date ? Date.parse(day + "T" + t + ":00+09:00") : NaN;
  const stamp = Date.parse(String(d.odds_meta?.official_datetime || "").replace(" ","T") + "+09:00");
  return {cutoff:post - 120000, stamp, expiry:stamp + KB_STALE};
}

function kbTrialCheck(d, rule, now = Date.now()) {
  if (d.result) return "結果発表のため終了";
  if (!rule || d.odds_meta?.status !== "middle" || d.odds_meta.winError ||
      !["芝","ダート"].includes(d.context?.surface)) return "発売中の単勝と全馬の点を確認待ち";
  const {cutoff, stamp, expiry} = kbTrialTimes(d);
  if (!Number.isFinite(cutoff)) return "発走時刻を確認待ち";
  if (now > cutoff) return "発走2分前を過ぎたため終了";
  if (!Number.isFinite(stamp) || now < stamp - 60000 || now > expiry) return "単勝オッズの時刻を確認・更新してください";
  const run = runnersOf(d);
  if (!run.every(h=>h.horse_id && h.runner_status==="entered" && /^engine-v2-/.test(h.form_ai?.version)) ||
      new Set(run.map(h=>h.horse_id)).size!==run.length || new Set(run.map(h=>h.form_ai.version)).size!==1)
    return "出走情報・血統評価を確認待ち";
  if (rule.matched) return "見送り　評価1位と1番人気が一致";
  if (S.forecasts?.race_id !== d.race_id) return "保存予想の確認待ち";
  const saved = kbSavedPlan(d);
  if (saved?.issue || saved?.skip) return saved.issue || "保存予想は見送り";
  const marks = getMarks(d.race_id), previous = forecastMarks(d);
  if (run.some(h=>[rule.favorite,...rule.mixed].includes(h.umaban) &&
    (marks[horseKey(h)]==="消" || previous.get(h.horse_id)==="消" || h.form_ai.mark==="消" ||
      S.forecasts.axis?.excluded?.some(x=>x.horse_id===h.horse_id)))) return "消・除外馬を含むため保留";
  return "";
}

function kbTrialShapes(rule) {
  const F = rule.favorite, pair = [...rule.mixed].sort(byNum), three = [F,...pair].sort(byNum);
  return [["4","nagashi",[[F],pair,[]]], ["6","form",[pair,[F],[]]], ["7","box",[three,[],[]]],
    ["8","nagashi",[[F],pair,[]]], ["8","box",[three,[],[]]]].map(([type,mode,cols]) =>
      ({type,mode,cols,multi:false,axisPos:1,source:null}));
}

// BOXでは1番人気が入れ替わっても組自体は同じことがある。支持順・役割と馬IDもセット時に控える。
function kbTrialKey(d, rule) {
  const ids = new Map(runnersOf(d).map(h=>[h.umaban,h.horse_id]));
  return JSON.stringify([d.race_id,rule.shinba,...[rule.favorite,...rule.mixed].map(n=>[n,ids.get(n)])]);
}
function kbTrialIssue(d, f) {
  if (!f.trial) return "";
  if (f.trial.kind==="g1-md") {
    const alt=f.trial.alternate;
    const shape=mdTrialShape(d,Date.now(),alt);
    if (!shape || f.race_id!==d.race_id || f.trial.key!==mdTrialKey(d,alt) ||
        shape.type!==f.type || shape.mode!==f.mode || shape.axisPos!==f.axisPos || shape.multi!==f.multi ||
        JSON.stringify(kbNorm(shape).cols)!==JSON.stringify(f.cols))
      return "GⅠの2点を再確認してください。オッズの期限・出走馬・指定の軸と消しを照合できません。";
    return "";
  }
  const rule = kbTrialRule(d), issue = kbTrialCheck(d,rule);
  if (issue) return issue;
  if (kbTrialKey(d,rule) !== f.trial.key || !kbTrialShapes(rule).some(shape =>
    shape.type === f.type && shape.mode === f.mode && shape.axisPos === f.axisPos && shape.multi === f.multi &&
    JSON.stringify(shape.cols) === JSON.stringify(f.cols)))
    return "人気・評価・出走馬が変わりました。比較案を選び直してください。";
  return "";
}

// 次のオッズ取得を待たず、期限を過ぎた時点で入力中の比較案を確認する。
let kbTrialTimer = null;
function kbTrialWatch(d, trial) {
  if (typeof setTimeout !== "function" || typeof clearTimeout !== "function") return;
  if (kbTrialTimer != null) clearTimeout(kbTrialTimer);
  kbTrialTimer = null;
  if (!trial) return;
  const {cutoff,expiry}=kbTrialTimes(d);
  const end=trial.kind==="g1-md" ? Date.parse(d.md_forecast.valid_until) : Math.min(cutoff,expiry);
  kbTrialTimer = setTimeout(() => {
    kbTrialTimer = null;
    if (S.form?.trial === trial && S.form.view === "sheet" && S.view === "race" && S.data?.race_id === d.race_id)
      kbRender();
  }, Math.max(1, end - Date.now() + 1));
}

function kbTrialPanel(d,f) {
  if (d.result || !["芝","ダート"].includes(d.context?.surface)) return null;
  const rule = kbTrialRule(d), reason = kbTrialCheck(d, rule);
  const box = el("details", {class:"kb-shortcuts kb-trial", open:f.trialOpen ? "" : null,
    ontoggle:e=>{if(e.target.isConnected) f.trialOpen=e.target.open;}},
    el("summary", {}, el("b",{text:"比較案"}), el("span",{text:reason || "1番人気 "+rule.favorite+" ｜ 相手 "+rule.mixed.join("・")})));
  box.append(el("p",{class:"kb-note",text:"過去の結果から選んだ検証用です。新馬は人気の上位3頭、ほかは評価1位と1番人気が一致したら見送ります。相手は評価から1頭、残る人気上位から1頭です。"}));
  if (reason) return box;
  const key = kbTrialKey(d,rule);
  const [a,b] = rule.mixed, F = rule.favorite;
  if (!rule.shinba) box.append(el("p",{class:"kb-note",text:"馬単本線の1着候補　"+
    (rule.plain ? "MD補正前 "+rule.plain.join("・")+" → " : "")+"現行 "+rule.picks.join("・")+
    (rule.distance ? " ／ 距離別MDの試算 "+rule.distance.join("・") : "")}));
  box.append(el("p",{class:"kb-note",text:"比較案は馬単 "+a+"・"+b+"→"+F+"、3連単2点は "+F+"→"+a+"→"+b+" と "+F+"→"+b+"→"+a+"。BOXは同じ3頭の全順です。"}));
  const buttons = el("div",{class:"kb-chips"});
  const warn = el("p",{class:"kb-note", text:"ボタンで入力欄だけを切り替えます。投票内容への追加・購入の記録は行いません。"});
  for (const shape of kbTrialShapes(rule)) {
    const label = BET[shape.type][0]+(shape.mode==="box" && shape.type==="8" ? "BOX" : "")+kbExpand(shape).length+"点";
    buttons.append(el("button",{type:"button",class:"kb-chip",text:label,onclick:()=>{
      if (S.data?.race_id!==d.race_id || S.form!==f) return;
      const live = kbLiveData(S.data), check = kbTrialRule(live);
      const issue = kbTrialCheck(live, check);
      if (issue || kbTrialKey(live,check)!==key || JSON.stringify(check)!==JSON.stringify(rule)) {
        warn.textContent = issue || "人気・評価が変わりました。更新後の組を確認してください。";
        return;
      }
      const origin = "比較案 "+label;
      Object.assign(f,shape,{result:null, origin, trial:{key,origin}, trialOpen:true});
      saveForm(f);
      render();
    }}));
  }
  box.append(buttons, warn);
  return box;
}

function kbPresets(d, f) {
  const hb = kbHowToBuy(d);
  const bar = el("div", { class: "kb-chips" }, el("span", { class: "kb-lab", text: "どう買うか" }));
  const out = [bar];
  if (!hb) {
    const issue = d.odds_meta?.winError;
    bar.append(el("span", { class: issue ? "kb-warn" : "meta", text: issue ? `${issue}。本線の更新を保留しています。` : "出走馬の単勝オッズと評価がそろうと本線を組めます" }));
    return out;
  }
  const name = (u) => runnersOf(d).find((h) => h.umaban === u)?.name || "";
  const fav = `${hb.yoso ? "予想オッズの" : "今の"}1番人気 ${hb.F}`;
  const marks = getMarks(d.race_id);
  const excluded = new Set(runnersOf(d).filter(h => marks[horseKey(h)] === "消" ||
    (S.forecasts?.race_id === d.race_id && S.forecasts.axis?.excluded?.some(x => x.horse_id === h.horse_id))).map(h => h.umaban));
  const blocked = picks => [hb.F, ...picks].some(u => excluded.has(u));
  const blockMain = blocked(hb.picks), blockR6 = hb.r6 && blocked(hb.r6);
  if (blockMain || blockR6) out.push(el("p",{class:"kb-warn", text:"あなたの消・除外馬を含む組は保留しました。"}));
  const set = (type, mode, cols, origin) => {
    if (cols.flat().some(u => excluded.has(u))) return;
    Object.assign(f, { type, mode, cols: [...cols, [], []].slice(0, 3), multi: false, axisPos: 1, source:null }); lsSet("formType", type);
    f.result = null; f.origin = origin; saveForm(f); render(); };
  const main = hb.picks.map((u) => `${u}→${hb.F}`).join("・"), hit = hb.picks.map((u) => `${u}−${hb.F}`).join("・");
  bar.append(...[   // 無い押しボタン（r6 本線A）は入れない（DOM の append は null を「null」の文字にする）
    el("button", { class: "kb-chip fill", title: hb.shinba ? "新馬戦は人気だけの形（2番人気・3番人気→1番人気。2年585レースで当たり14.5%・回収93%）" : "エンジンの上位2頭（1番人気を除く）→1番人気（力の点で代えた2年5,871レースで当たり8.1%・回収79%）",
      disabled:blockMain ? "" : null, text: `本線 馬単 ${main}`, onclick: () => set("6", "form", [[...hb.picks].sort(byNum), [hb.F]], `本線（${fav}）`) }),
    el("button", { class: "kb-chip fill", title: hb.shinba ? "同じ組の馬連（2年585レースで当たり33.8%・回収93%）" : "同じ組の馬連（2年5,871レースで当たり20.9%・回収77%。馬単と回収はほぼ同じで、当たりは約2.6倍）",
      disabled:blockMain ? "" : null, text: `当てにいく 馬連 ${hit}`, onclick: () => set("4", "nagashi", [[hb.F], [...hb.picks].sort(byNum)], `当てにいく（${fav}）`) }),
    hb.r6 ? el("button", { class: "kb-chip fill", title: "r6 本線A：1番人気が1倍台で2番人気が2倍以上離れたとき、1番人気から2〜4番人気へ馬連",
      disabled:blockR6 ? "" : null, text: `r6 本線A 馬連 ${hb.r6.map((u) => `${hb.F}−${u}`).join("・")}`, onclick: () => set("4", "nagashi", [[hb.F], [...hb.r6].sort(byNum)], "r6 本線A") }) : null].filter(Boolean));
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
  return el("div", { class: "kb-tabs", role:"group", "aria-label":label }, el("span", { class: "kb-lab", text: label }),
    items.map(([k, n]) => el("button", { class: "kb-tab" + (cur === k ? " on" : ""), "aria-pressed": String(cur === k),
      disabled: disabled && disabled(k) ? "" : null, text: n, onclick: () => pick(k) })));
}
function kbJump(target) {
  const section = $(target);
  section?.scrollIntoView?.({block:"start"});
  section?.focus?.({preventScroll:true});
}
function kbCartLink(n) {
  return el("button", {class:"kb-cart-link", text:"投票内容 " + n + "行", onclick:()=>kbJump(".kb-cart")});
}
function kbPreview(f, n) {
  if (!n) return null;
  const wk = isWaku(f.type);
  const title = kbColHeads(f);
  return el("div",{class:"kb-preview"}, usedCols(f).map((col,i) =>
    el("span",{}, el("span",{class:"kb-pre-lab",text:title[i]}),
      el("b",{text:col.slice(0,6).join("・")+(col.length>6 ? " ほか"+(col.length-6) : "")+(wk ? "枠" : "")}))));
}
function formationPanel(d) {
  const f = kbNorm(S.form);
  const box = el("section", { class: "formp", tabindex:"-1" });
  const st = kbState(d);
  box.append(el("div", { class: "bar kb-head" }, el("b", { text: "買い目を組む" }),
    el("span", { class: "meta kb-source", text: f.origin || (f.source ? `${f.source.label}で埋めた形から` : "馬を選んで組む") }),
    el("span", { class: "kb-views" }, [["sheet", "出馬表から選ぶ"], ["odds", "オッズから選ぶ"]].map(([k, n]) =>
      el("button", { class: "kb-tab" + (f.view === k ? " on" : ""), "aria-pressed": String(f.view === k), text: n, onclick: () => { f.view = k; render(); } })),
      kbCartLink(st.lines.length)),
    kbLiveBadge(d, f),
    el("button", { class: "btn", text: "閉じる", onclick: () => { S.form = null; if (isNarrow()) S.mTab = "card"; render(); } })));
  const grid = el("div", { class: "kb-grid" });
  const dl = kbLiveData(d);   // 単勝・人気はリアルタイムの値（2026-11-28）
  const builder = f.view === "odds" ? kbOddsView(dl, f) : kbSheetView(dl, f);
  grid.append(builder, kbCartPanel(d, st));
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
  const guide = kbSavedGuide(d, f);
  if (guide) card.append(guide);
  const trial = kbTrialPanel(d,f);
  if (trial) card.append(trial);
  const shortcuts = el("details", { class:"kb-shortcuts", open:(f.shortcuts ?? !guide) ? "" : null,
    ontoggle:e=>{ if (e.target.isConnected) f.shortcuts=e.target.open; } },
    el("summary", {}, el("b",{text:"人気から組む・印で埋める"}), el("span",{text:"組み方を選ぶ"})),
    ...kbPresets(d, f));
  card.append(shortcuts);
  const srcs = sheetSources(d);
  shortcuts.append(el("div", { class: "kb-chips" }, el("span", { class: "kb-lab", text: "印で埋める" }),
    // Claude の予想は版の説明が長いので、ボタンには誰の予想かだけ（説明は title と「…で埋めた形から」に出る）
    srcs.length ? srcs.map((x) => el("button", { class: "kb-chip" + (f.source?.id === x.id ? " on" : ""), title: x.label,
      text: x.id === "saved" && x.label.includes("の予想（") ? x.label.slice(0, x.label.indexOf("の予想（") + 3) : x.label, onclick: () => { fillForm(f, d, x.id); formChanged(f); } }))
      : el("span", { class: "meta", text: "◎が1頭の予想がまだありません" })));
  if (guide && srcs.some(s=>s.id==="saved")) shortcuts.append(el("p",{class:"kb-note",text:"印で埋めると△・☆などの押さえも含みます。"}));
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
        "aria-pressed": String(!f.multi && f.axisPos === v), text: n, onclick: () => {
          if (f.trial && !f.multi && f.axisPos === v) return;
          f.axisPos = v; f.multi = false; formChanged(f); } })),
        el("button", { class: "kb-chip" + (f.multi ? " on" : ""), "aria-pressed": String(f.multi), text: "マルチ（軸の着を問わない）", onclick: () => { f.multi = !f.multi; formChanged(f); } })));
    }
    if (f.mode === "nagashi" && !ordered && size === 3) card.append(el("p", { class: "kb-note", text: "軸は1頭か2頭（軸2頭なら相手から1頭）" }));
  }
  const heads = kbColHeads(f), runners = runnersOf(d), fin = kbFinish(d);
  const n = kbExpand(f).length;
  card.append(el("div", {class:"kb-choice"},
    el("b",{text: n ? "選択中" : "馬を選ぶ"}), kbPreview(f,n),
    el("button",{class:"kb-reset",text:"全部クリア",onclick:()=>{f.cols=[[],[],[]];f.source=null;formChanged(f);}})));
  const wk = isWaku(f.type), unit = (h) => (wk ? String(h.waku || "") : h.umaban);
  const span = new Map(), firstOf = new Set();   // 枠連：枠の頭数（最初の行に選ぶ欄をまとめる）
  if (wk) for (const h of runners) span.set(unit(h), (span.get(unit(h)) || 0) + 1);
  if (wk) card.append(el("p", { class: "kb-note", text: "枠連は枠番で選びます（同じ枠の馬はまとめて）。同じ枠どうし（例 4−4）は、2頭以上いる枠を両方の欄に選んだときだけ組みます（ボックスには入りません）。" }));
  const marks = f.source?.marks || sheetSources(d)[0]?.marks || {};
  const pop = new Map(kbMarket(runners).map((h, i) => [h.umaban, i + 1]));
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
  const msg = n > 5000 ? el("span", { class: "note", text: "5000点までです" })
    : n ? null : el("span", { class: "meta", text: wk ? (ncolOf(f) === 1 ? "2つ以上の枠を選ぶと組めます" : f.mode === "nagashi" ? "軸の枠と相手の枠を選ぶと組めます"
      : f.mode === "normal" ? "各欄に1つずつ枠を選ぶと組めます" : "各欄に枠を入れると組めます（同じ枠どうしは2頭以上いる枠だけ）")
      : ncolOf(f) === 1 ? `${size === 1 ? 1 : size}頭以上選ぶと組めます`
      : f.mode === "nagashi" ? "軸と相手を選ぶと組めます" : f.mode === "normal" ? "各欄に1頭ずつ選ぶと組めます" : "各欄に馬を入れると組めます（同じ馬は1組に1回）" });
  if (msg) card.append(el("p", { class: "kb-hint" }, msg));
  const trialSelection = f.trial, trialIssue = kbTrialIssue(d,f);
  kbTrialWatch(d,trialIssue ? null : trialSelection);
  card.append(el("div", { class: "bar formfoot kb-foot", "data-empty":String(!n) }, el("b", { text: n > 5000 ? `${kbLabel(f)} 5000点超` : `${kbLabel(f)} ${n}点` }),
    kbUnitBox(f.unit, (v) => { f.unit = kbUnit(v); saveForm(f); render(); }, "1点"),
    el("span", { class: "kb-sum", text: `計 ${yen(n * f.unit * 100)}` }),
    trialIssue ? el("span", { class:"kb-pay kb-warn", role:"alert", text:"比較案の追加を保留　"+trialIssue }) : kbPayInfo(d, f, n),
    el("span", {class:"kb-read"},
      f.result?.combos?.length ? el("button",{class:"kb-detail-jump",text:"組別オッズ",onclick:()=>kbJump(".formres")}) : null,
      el("button", { class: "btn", title:"オッズを読み直す", disabled: n && n <= 5000 ? null : "", text: "オッズを読み直す", onclick: () => calcForm() })),
    el("button", { class: "btn primary kb-add", disabled: n && n <= 5000 && !trialIssue ? null : "", text: "投票内容に追加",
      onclick: () => {
        // 更新の受信から描画までの間や、画面を開いたまま締切を越えた場合も追加直前に照合。
        if (trialSelection || f.trial) {
          if (S.form !== f || trialSelection !== f.trial || S.data?.race_id !== d.race_id || S.view !== "race" || f.view === "odds") return;
          if (trialIssue || kbTrialIssue(kbLiveData(S.data),f)) { render(); return; }
        }
        kbAddLine(d, kbLineFromForm(f));
      } })));
  const r = f.result;
  if (r?.loading) card.append(el("p", {}, el("span", { class: "spin" }), " 計算中"));
  else if (r?.error) card.append(el("p", { class: "meta", text: "計算できない: " + (r.reason || r.error) }));
  else if (r) card.append(formResult(d, f, r));
  return card;
}

// 組んだ形のオッズの結果（組を変えると読む・「オッズを読み直す」）：組ごとのオッズ・的中確率・100円の払戻（金額はここでは入れない。入れるのは投票内容）。
function formResult(d, f, r) {
  const wrap = el("div", { class: "formres", tabindex:"-1" });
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
  card.append(el("div", { class: "kb-chips kb-axes" }, el("span", { class: "kb-lab", text: "軸" }),
    ms.map((h) => el("button", { class: "kb-chip" + (ax === h.umaban ? " on" : ""), "aria-pressed": String(ax === h.umaban),
      "aria-label": `${markOf(h)} ${h.umaban} ${h.name}を軸に`, text: `${markOf(h)} ${h.umaban}` + (isNarrow() ? "" : " " + h.name),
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
    return el("td", { class: "n kb-odd-cell" }, el("button", { class: "kb-oc" + (hit ? " hit" : ""), "aria-pressed": String(has(t, cc)), disabled: o?.odds ? null : "",
      "aria-label": `${BET[t][0]} ${cc.join(BET[t][2] ? "→" : "-")}`, onclick: () => flip(t, cc) },
      el("span",{class:"kb-odd-kind",text:t==="4" ? "馬連" : c[0]===ax ? "馬単 "+ax+"→"+c[1] : "馬単 "+c[0]+"→"+ax}),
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
  // 軸を替えても選択は残る。前の軸で選んだ組も、追加する前にここで外せる。
  const picks = isNarrow() && n ? el("div", {class:"kb-picks", role:"group", "aria-label":"選択済みの組"},
    f.picks.map(({t,c}) => {
      const label = BET[t][0] + " " + c.join(BET[t][2] ? "→" : "−");
      return el("button", {type:"button", text:label+" ×", "aria-label":label+"を外す", onclick:()=>flip(t,c)});
    })) : null;
  card.append(el("div", { class: "bar formfoot kb-foot", "data-empty":String(!n) }, el("b", { text: `選んだ組 ${n}点` }),
    picks,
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
// 組・行・合計で同じ判定を使う。返還が決まる組は該当券種の払戻表がなくても確定できる。
function kbLineResult(d, l, fin) {
  const cs = kbExpand(kbShape(l));
  const table = fin ? kbPayouts(d, l.t) : null;
  const voids = fin ? cs.map(x => isWaku(l.t) ? kbWakuVoid(d, fin, x) : x.some(u => kbVoid(d, fin, u))) : [];
  const pays = fin ? cs.map((x, j) => {
    const amount = voids[j] ? 100 : kbPay(d, l.t, x, table);
    return amount == null ? null : amount * l.u;
  }) : [];
  const payout = pays.includes(null) ? null : pays.reduce((sum, v) => sum + v, 0);
  const hitPay = pays.reduce((sum, v, j) => sum + (voids[j] || v == null ? 0 : v), 0);
  return { cs, voids, pays, payout, hitPay };
}
function kbLineView(d, l, i, st, fin, store, result) {
  const [name, size, ordered] = BET[l.t];
  const { cs, voids, pays, payout, hitPay } = result;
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
  const save = (lines) => { kbSave(d, lines, st.extras); render(); };
  const setU = (v) => save(st.lines.map((x, j) => (j === i ? { ...x, u: kbUnit(v) } : x)));
  let badge = null;
  if (fin) {
    if (payout == null) badge = el("span", { class: "kb-warn", text: "払戻確認待ち" });
    else if (hitPay > 0) badge = el("span", { class: "kb-stamp", text: "的中" });
    else if (payout > 0) badge = el("span", { class: "kb-miss", text: "返還あり" });
    else {
      const notes = [...new Set(cs.map((x) => kbNear(l.t, x, fw, payOf)).filter(Boolean))].sort((a, b) => kbNearRank(a) - kbNearRank(b));
      badge = notes.length ? el("span", { class: "kb-near", text: "惜しい：" + notes[0] + (notes.length > 1 ? ` ほか${notes.length - 1}` : "") }) : el("span", { class: "kb-miss", text: "外れ" });
    }
  }
  const rows = el("div", { class: "kb-cl" });
  cs.map((x, j) => ({ x, o: store.odds.get(kbKey(l.t, x)), pay: fin ? pays[j] : 0, vd: !!voids[j] }))
    .sort((a, b) => (b.vd ? 0 : b.pay) - (a.vd ? 0 : a.pay) || (a.o?.odds ?? 9e9) - (b.o?.odds ?? 9e9))
    .forEach(({ x, o, pay, vd }) => {
      rows.append(el("span", { class: pay && !vd ? "kb-hitrow" : "" }, combo(x)),
        el("span", { class: "n meta", text: o?.odds ? `${o.odds.toFixed(1)}倍` : "オッズ未取得" }),
        el("span", { class: "n" + (pay && !vd ? " kb-payb" : ""), text: fin ? (vd ? `返還 ${yen(pay)}` : pay == null ? "確認待ち" : pay ? yen(pay) : "—") : o?.odds ? yen(o.odds * l.u * 100) : "" }));
      if (fin && pay === 0) { const nn = kbNear(l.t, x, fw, payOf); if (nn) rows.append(el("span", { class: "kb-cn", text: `惜しい：${nn}` })); }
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
function kbCartPanel(d, st = kbState(d)) {
  const fin = kbFinish(d), store = kbOddsFor(d.race_id);
  const card = el("div", { class: "kb-card kb-cart", tabindex:"-1" });
  card.append(el("div", { class: "kb-cart-h" },
    isNarrow() ? el("button",{class:"kb-back",text:"‹ 買い目", "aria-label":"買い目に戻る", onclick:()=>kbJump(".formp")}) : null,
    el("b", { text: "投票内容" }),
    el("span", { class: "meta", text: st.lines.length ? `${st.lines.length}行` : "ここに入れた買い目だけを数える" }),
    st.lines.length ? el("button", { class: "kb-x", text: "全部消す", onclick: () => {
      if (confirm("このレースの投票内容を全部消しますか？（「買った」の記録は残ります）")) { kbSave(d, [], st.extras); render(); } } }) : null));
  if (st.rebuilt && st.lines.length) card.append(el("p", { class: "kb-note", text: "投票シートの金額が別の画面で変わっていたので、シートから行を作り直しました（金額はシートのまま）。" }));
  if (S.kbNote?.race_id === d.race_id) card.append(el("p", { class: "kb-warn", text: S.kbNote.msg }));
  if (!st.lines.length) card.append(el("p", { class: "empty", text: "「投票内容に追加」を押すと、ここで組ごとの金額を確認できます。" }));
  let pts = 0, stake = 0, payout = 0;
  st.lines.forEach((l, i) => {
    const result = kbLineResult(d, l, fin);
    pts += result.cs.length; stake += result.cs.length * l.u * 100;
    payout = payout == null || result.payout == null ? null : payout + result.payout;
    card.append(kbLineView(d, l, i, st, fin, store, result));
  });
  const extra = Object.entries(st.extras);
  if (extra.length) card.append(el("p", { class: "meta", text: "行にできない組（シートのまま）：" + extra.map(([id, v]) => `${id.replace(":", " ")} ${yen(v * 100)}`).join("・") }));
  if (st.lines.length) {
    const net = payout == null ? null : payout - stake;
    card.append(el("div", { class: "kb-cart-sum" }, el("span", { text: "合計" }), el("b", { text: `${pts}点` }), el("b", { text: yen(stake) }),
      fin ? el("span", { text: "払戻" }) : null, fin ? el("b", { text: payout == null ? "確認待ち" : yen(payout) }) : null,
      fin && net != null ? el("span", { text: "差し引き" }) : null, fin && net != null ? el("b", { class: net > 0 ? "plus" : net < 0 ? "minus" : "", text: signedYen(net) }) : null));
    // オッズのない組は、開くと読む（kbAuto、2026-11-27）。このボタンは最新に読み直すとき。
    card.append(el("div", { class: "bar" }, el("button", { class: "btn", text: "投票内容のオッズを読み直す", onclick: async (ev) => {
      if (ev?.currentTarget) ev.currentTarget.disabled = true;
      S.kbCartErr = null;
      try { await kbFetch(d.race_id, st.lines.flatMap((l) => kbRequests(kbShape(l)))); } catch (e) { S.kbCartErr = { race_id: d.race_id, msg: e.message }; }
      kbRender();
    } }), S.kbCartErr?.race_id === d.race_id ? el("span", { class: "meta", text: "読めない: " + S.kbCartErr.msg }) : null));
  }
  if (st.lines.length) card.append(jraBuyBox(d, st.lines, fin));   // JRAネット投票へ（2026-12-05。スマッピーのQRの欄は出さない）
  card.append(el("p", { class: "meta", text: `金額は${US.on ? "Macのファイルに保存し（ほかのブラウザやiPhoneアプリでも同じ金額）" : "このブラウザにだけ保存し"}、投票はしません。購入前に組と合計金額を確認してください。` }));
  card.append(boughtBox(d));   // 「買った」の記録（収支に使う。2026-11-21）
  card.append(el("button",{class:"kb-back",text:"買い目に戻る",onclick:()=>kbJump(".formp")}));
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
// GⅠの配分案は本人の操作で空のシートにだけ転記できる。画面では投票内容の行から作る（setUnits は組を直接変えるときの道具）。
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
// 0口は未選択。ほかは全組が登録できる場合だけ写す。一部だけを収支に残さない。
function sheetBets(sheet, horses = []) {
  const bets = {};
  const numbers = new Set(horses.filter(h => h.umaban).map(h => String(h.umaban)));
  const frames = horses.filter(h => h.waku).map(h => String(h.waku));
  for (const [id, v] of Object.entries(sheet || {})) {
    if (v === 0) continue;
    if (!BET_ID.test(id) || !Number.isInteger(v) || v < 1 || v > 99999) return null;
    const [name, combo] = id.split(":"), nums = combo.split("-"), type = BET_CODE[name];
    const waku = isWaku(type);
    if (nums.length !== BET[type][1] || nums.some(n => !/^[1-9]\d?$/.test(n) || +n > (waku ? 8 : 18))) return null;
    // 取消・除外前に買った組も記録できるよう出走取消馬を含めて確認する。
    if (waku) {
      const need = nums[0] === nums[1] ? 2 : 1;
      if (frames.length && nums.some(n => frames.filter(w => w === n).length < need)) return null;
    } else if (new Set(nums).size !== nums.length || (numbers.size && nums.some(n => !numbers.has(n)))) return null;
    bets[id] = v;
  }
  return bets;
}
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

function boughtUnsynced(id) {
  return !US.on || (id ? boughtKey(id) in US.pending : Object.keys(US.pending).some(k => k.startsWith("bought:")));
}
function refreshBoughtSync() {
  if (S.view === "pnl" && PN.data && PN.unsynced && !boughtUnsynced()) showPnl();
  if (S.view === "race" && S.data && !boughtUnsynced(S.data.race_id))
    $("#bought-sync")?.closest?.(".bought")?.replaceWith(boughtBox(S.data));
}
// レースごとの合計を照合。「記録し直す」場合も同一レースの旧記録を足さない。
function budgetCheck(d, sheet) {
  const limit = d.g1_budget;
  if (!Number.isSafeInteger(limit) || limit <= 0) return null;
  const left = limit - betsYen(sheet);
  return el("p", {class:left < 0 ? "kb-warn" : "meta", role:"status",
    text:"GⅠ 1レースの予算 "+yen(limit)+"　"+(left < 0 ? yen(-left)+"超過" :
      left ? "予算まで "+yen(left) : "予算と同額")});
}

function boughtBox(d) {
  const readBets = () => sheetBets(getSheet(d.race_id), d.horses);
  const sheet = readBets();
  const rec = getBought(d.race_id);
  const meta = S.races.find((r) => r.race_id === d.race_id) || {};
  const day = /^\d{8}$/.test(S.date || "") ? `${S.date.slice(0, 4)}-${S.date.slice(4, 6)}-${S.date.slice(6, 8)}` : "";
  const venue = (meta.kaisai || "").replace(/^\d+回|\d+日目/g, "");   // 「4回京都10日目」→「京都」（レースの帯と同じ）
  const label = [venue && meta.R ? `${venue}${meta.R}` : "", d.race_name || meta.name || ""].filter(Boolean).join(" ");
  const n = Object.keys(sheet || {}).length;
  const changed = () => usCanon(getBought(d.race_id)) !== usCanon(rec);
  const save = () => {
    if (!n || changed() || usCanon(readBets()) !== usCanon(sheet)) return render();
    usWrite(boughtKey(d.race_id), { at: new Date().toISOString(), date: day, label, bets: sheet });
    render();
  };
  const box = el("div", { class: "bought" + (rec ? " done" : "") });
  const unsynced = boughtUnsynced(d.race_id);
  if (sheet && !d.result) {
    const budget = budgetCheck(d, sheet);
    if (budget) box.append(budget);
  }
  if (unsynced && (rec || boughtKey(d.race_id) in US.pending)) box.append(el("p", { id: "bought-sync", class: "kb-warn",
    text: "購入記録がMacと未同期です。収支に反映されていない場合があります。" }));
  if (!sheet) box.append(el("p", { class: "kb-warn", text: "登録できない買い目があります。全組の番号と口数（1組1〜99,999口）を確認してください。購入記録は変更していません。" }));
  if (!rec) {
    box.append(
      el("button", { class: "btn primary", disabled: n ? null : "", onclick: save,
        text: !sheet ? "買った（シートを確認してください）" : n ? `買った（${n}点 ${yen(betsYen(sheet))}を収支に記録）` : "買った（シートに金額を入れると押せます）" }),
      el("span", { class: "meta", text: "実際に買ったときだけ押す。押した時点のシートを記録し、結果が出たら「収支」に払戻と差し引きが出ます。" }));
    return box;
  }
  box.append(el("div", {}, el("b", { text: `${unsynced ? "端末での記録" : "収支に記録済み"} ${Object.keys(rec.bets).length}点 ${yen(betsYen(rec.bets))}` }),
    el("span", { class: "meta", text: ` ${fmtAt(rec.at)}に記録` })));
  const tools = el("div", { class: "bar" });
  if (n && usCanon(rec.bets) !== usCanon(sheet))
    tools.append(el("button", { class: "btn", onclick: save, text: `今のシート（${n}点 ${yen(betsYen(sheet))}）で記録し直す` }));
  tools.append(
    el("button", { class: "btn", text: "収支を見る", onclick: () => showPnl() }),
    el("button", { class: "btn", text: "記録を消す", onclick: () => {
      if (changed()) return render();
      if (confirm("このレースの「買った」の記録を消しますか？（投票シートの金額は残ります）")) { usWrite(boughtKey(d.race_id), null); render(); }
    } }));
  box.append(tools);
  return box;
}

const PN = { data: null, period: "all", open: new Set(), version: 0, unsynced: false };
async function showPnl() {
  S.view = "pnl";
  PN.data = null;
  ++selectionVersion;
  const version = ++PN.version;
  renderTabs();
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }), " 読み込み中"));
  try {
    // まだ Mac に届いていない「買った」があれば先に送る（収支は Mac のファイルから計算する）。送信中なら終わるまで少し待つ
    if (!US.on) await usLoad();
    for (let i = 0; i < 30 && US.on && (US.posting || Object.keys(US.pending).length); i++) {
      if (US.posting) { await new Promise((ok) => setTimeout(ok, 100)); continue; }
      await usFlush();
      break;   // 送れなければ（つながらないなど）そこでやめて、Mac にある分で計算する
    }
    const unsynced = boughtUnsynced();
    const j = await api("/api/pnl");
    if (version !== PN.version || S.view !== "pnl") return;
    if (unsynced && !boughtUnsynced()) return showPnl();   // 取得中に送信完了したら確定分でもう一度読む
    PN.unsynced = boughtUnsynced();
    PN.data = j;
    renderPnl();
  } catch (e) {
    if (version !== PN.version || S.view !== "pnl") return;
    const sync = boughtUnsynced() ? "購入記録がMacと未同期です。" : "";
    $("#main").replaceChildren(el("p", { class: "empty", text: sync + "収支を読み込めませんでした。" + e.message }),
      el("button", { class: "btn", text: "再読み込み", onclick: showPnl }), pnlBack());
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
  // 旧サーバーで返還額が付いていない場合も、精算済みレースの明細から復元する。
  const refunds = done.map(r => r.refund ?? (r.bets || []).reduce((s, b) => s + (b.status === "refund" ? b.stake : 0), 0));
  const refund = refunds.reduce((s, n) => s + n, 0);
  const effectiveStake = stake - refund, effectivePayout = payout - refund;
  return { races: done.length, hit: done.filter((r) => r.hit).length, stake, payout, net: payout - stake,
    refund, effectiveStake, effectivePayout, effectiveRate: effectiveStake ? effectivePayout / effectiveStake : null,
    effectiveRaces: done.filter((r, i) => r.stake > refunds[i]).length,
    rate: stake ? payout / stake : null, pending: races.length - done.length,
    pendingStake: races.filter((r) => r.status !== "settled").reduce((s, r) => s + r.stake, 0) };
}
function pnlByKind(races) {
  // 期間の絞り込み後に再集計する。複数の組が当たっても同じレース・券種は1的中。
  const groups = new Map();
  for (const r of races) {
    if (r.status !== "settled") continue;
    const rows = new Map();
    for (const b of r.bets || []) {
      if (!rows.has(b.kind)) rows.set(b.kind, { status: "settled", hit: false, stake: 0, payout: 0, refund: 0 });
      const row = rows.get(b.kind);
      row.stake += b.stake;
      row.payout += b.payout;
      if (b.status === "refund") row.refund += b.stake;
      if (b.status === "hit") row.hit = true;
    }
    for (const [kind, row] of rows) {
      if (!groups.has(kind)) groups.set(kind, []);
      groups.get(kind).push(row);
    }
  }
  return Array.from(groups, ([kind, rows]) => [kind, pnlTotals(rows)]).sort(([a], [b]) => BET_CODE[a] - BET_CODE[b]);
}
const pnlRate = rate => rate == null ? "—" : (rate * 100).toFixed(1) + "%";
function pnlKindTable(groups) {
  const row = (tag, cells) => el("tr", {}, cells.map((text, i) => el(tag, { class: i ? "n" : "", text })));
  return el("div", { class: "table-scroll" }, el("table", { class: "pp", "aria-label": "券種別収支" },
    el("thead", {}, row("th", ["券種", "実質回収率", "差し引き", "的中 / 実質購入R", "実質購入", "実質払戻", "返還", "回収率"])),
    el("tbody", {}, groups.map(([kind, t]) => row("td", [kind, pnlRate(t.effectiveRate), signedYen(t.net),
      t.effectiveRaces ? `${t.hit} / ${t.effectiveRaces}` : "—", yen(t.effectiveStake), yen(t.effectivePayout), yen(t.refund), pnlRate(t.rate)])))));
}
const BET_STATUS = { hit: "的中", miss: "外れ", refund: "返還", pending: "結果待ち" };
// GⅠ実績は全期間。下の全レース集計で期間を変えても1レースの予算は変わらない。
function pnlBankroll(b) {
  const amount = (label, value) => el("div", {}, el("span", {text: label}), el("b", {text: value}));
  const panel = el("section", { class:"pnl-bank", "aria-label":"GⅠの予算と実績" },
    el("div", { class:"pnl-bank-top" },
      amount("GⅠ 1レースの予算", yen(b.per_race)),
      amount(b.year+"年のGⅠ確定損益", signedYen(b.annual_net))),
    el("div", { class:"pnl-bank-flow" },
      amount("累計購入", yen(b.stake)), amount("払戻・返還", yen(b.payout)),
      amount("結果待ち", yen(b.pending_stake)), amount("通算確定損益", signedYen(b.net))),
    el("p", {text:b.from_date+"以降のJRA平地GⅠのみ。確定"+b.settled_races+"レース、返還"+yen(b.refund)+"。結果待ちの購入分は確定損益から除外。"}),
    el("p", {text:"年間の純益目標は"+yen(b.annual_target)+"。払戻は通算し、次の予算は固定です。"}));
  if (b.over_budget) panel.append(el("p", {class:"pnl-bank-short",role:"status",
    text:"予算を超えた購入が"+b.over_budget+"レースあります。実際の記録額で集計しています。"}));
  if (b.unverified) panel.append(el("p", {class:"pnl-bank-short",role:"status",
    text:"日付・金額・格付けを確認できない"+b.unverified+"件はGⅠ集計から除外しました。"}));
  return panel;
}
function renderPnl() {
  const j = PN.data || { races: [] };
  const races = (j.races || []).filter((r) => pnlInPeriod(r.date, PN.period));
  const t = pnlTotals(races);
  const m = $("#main");
  m.replaceChildren();
  const sec = el("section", { class: "pnl" });
  sec.append(el("div", { class: "pnl-head" }, el("h2", { text: "収支" }),
    el("span", { class: "meta", text: "「買った」で記録した馬券の使った額・払戻・差し引き" })));
  if (PN.unsynced) sec.append(el("div", { class: "kb-warn", role: "status" },
    el("p", { text: "購入記録がMacと未同期です。Macに届いた記録だけを集計しています。" }),
    el("button", { class: "btn", text: "同期して再読み込み", onclick: showPnl })));
  else if (j.bankroll?.mode==="g1_per_race") {
    sec.append(pnlBankroll(j.bankroll), el("h3",{text:"全レースの収支"}));
  }
  sec.append(el("div", { class: "pnl-period", role: "tablist" }, ...[["all", "すべて"], ["month", "今月"], ["last", "先月"]].map(([k, lab]) =>
    el("button", { class: "chipbtn" + (PN.period === k ? " on" : ""), "aria-selected": String(PN.period === k),
      onclick: () => { PN.period = k; renderPnl(); }, text: lab }))));
  const card = (label, value) => el("div", { class: "pnl-card" }, el("span", { text: label }), el("b", { text: value }));
  sec.append(el("div", { class: "pnl-cards" },
    el("div", { class: "pnl-card big " + (t.net > 0 ? "plus" : t.net < 0 ? "minus" : "") },
      el("span", { text: "差し引き" }), el("b", { text: t.races ? signedYen(t.net) : "—" })),
    card("回収率", t.rate == null ? "—" : `${Math.round(t.rate * 100)}%`), card("実質回収率", pnlRate(t.effectiveRate)),
    card("的中", `${t.hit} / ${t.races}レース`), card("返還額", yen(t.refund)),
    card("使った額", yen(t.stake)), card("払戻", yen(t.payout)),
    card("実質購入", yen(t.effectiveStake)), card("実質払戻", yen(t.effectivePayout))));
  if (t.races) sec.append(el("p", { class: "meta", text: "実質回収率は購入額と払戻の両方から返還額を引いて計算します。全額返還のときは「—」です。" }));
  if (t.pending) sec.append(el("p", { class: "meta", text: `結果待ち ${t.pending}レース（${yen(t.pendingStake)}）は合計に入れていません。そのレースを開くと結果を読み込みます。` }));
  const groups = pnlByKind(races);
  if (groups.length) sec.append(el("h3", { text: "券種別収支" }), pnlKindTable(groups));
  if (!races.length && !PN.unsynced) {
    sec.append(el("p", { class: "empty", text: (j.races || []).length ? "この期間の記録はありません。"
      : "まだ記録がありません。レースの「買い目を組む」で金額を入れ、実際に買ったら「買った」を押すと、ここに収支が出ます。" }));
  }
  const byDay = new Map();
  for (const r of races) { if (!byDay.has(r.date)) byDay.set(r.date, []); byDay.get(r.date).push(r); }
  for (const [date, rs] of byDay) {
    const dt = pnlTotals(rs);
    const day = el("div", { class: "pnl-day" });
    day.append(el("div", { class: "pnl-dayhead" }, el("b", { text: pnlDayLabel(date) }),
      el("span", { class: "meta", text: dt.pending ? `精算済み${dt.races}レース・使った${yen(dt.stake)}（結果待ち${yen(dt.pendingStake)}を除く）`
        : `${dt.races}レース・使った${yen(dt.stake)}` }),
      el("b", { class: "pnl-net " + (dt.net > 0 ? "plus" : dt.net < 0 ? "minus" : ""), text: dt.races ? signedYen(dt.net) : "結果待ち" })));
    if (dt.races) day.append(el("div", { class: "pnl-bets meta",
      text: `回収率 ${pnlRate(dt.rate)}・実質回収率 ${pnlRate(dt.effectiveRate)}・返還 ${yen(dt.refund)}` }));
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
    if (S.date!==date) return;
    S.lockNote = `${ymd(date)} の予想を保存：${r.n_races}レース` +
      (r.races.length ? `（${r.races.map((x) => `${x.R} ${x.race_name}`).join("、")}）` : "") +
      (Object.keys(reasons).length ? `。保存しなかったレース：${Object.entries(reasons).map(([k, v]) => `${k} ${v}件`).join("／")}` : "");
    if (r.comparison) S.lockNote += "。"+(r.comparison.error ||
      "当日比較に "+r.comparison.n_races+"R を追加。すでに固定した組はそのままです。");
  } catch (e) {
    if (S.date===date) S.lockNote = "保存できない: " + e.message;
  }
  if (S.date===date && S.view==="race" && S.data) render();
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

// 同じ競走について、当日最初の記録と発走前最後の保存を混ぜない。
function fixedRaceDetail(x) {
  const title = x.time+"　"+x.venue+x.R+"R　"+x.name;
  const text = x.status==="settled" ? (x.matched ? "一致見送り" : "精算済み") : x.reason;
  const card = el("details",{class:"trial-race"},
    el("summary",{},el("span",{text:title}), el("span",{text})));
  const original = ({none:"記録なし", selected:"馬連2点", pass:"見送り", invalid:"照合保留"})[x.manual] || "記録なし";
  const time = s => s ? fmtTime(s).slice(-5) : "時刻不明";
  card.append(el("p",{class:"meta",text:"単勝 "+time(x.odds_at)+"　固定 "+time(x.locked_at)+"　産駒MD朝版 "+original}));
  if (x.status!=="settled") return card;
  const p = x.plan, [a,b] = p.mixed, f = p.favorite;
  const finish = Object.entries(x.finish).filter(([,v])=>v.length).map(([k,v])=>k+"着 "+v.join("・")).join("　");
  card.append(el("p",{text:"確定　"+finish+"（馬番）"}));
  const names = [["exacta","本線 "+p.picks.join("・")+"→"+f]];
  if (x.manual_tickets?.length) names.unshift(["md_plan","朝版 "+x.manual_tickets.map(c=>c.join("−")).join("・")]);
  if (x.matched) {
    card.append(el("p",{class:"meta",text:"評価と人気がともに"+f+"番を1位としたため選別案は見送り。下表の本線は見送らなかった場合の試算です。"}));
  } else {
    names.push(["select_quinella","馬連 "+f+"−"+a+"・"+b],["select_exacta","馬単 "+a+"・"+b+"→"+f],
      ["select_trio","3連複 "+p.mixed.concat(f).sort(byNum).join("−")],["select_trifecta","3連単 "+f+"→"+a+"⇄"+b],["select_box","3連単BOX 6点"]);
  }
  const body = el("tbody");
  for (const [key, name] of names) {
    const v = x.returns[key];
    const label = !v ? "照合保留" : !v.stake ? "全額返還" : v.payout>0 ? "的中" : "外れ";
    body.append(el("tr",{},el("td",{text:name}),[label,v?signedYen(v.payout-v.stake):"—",v?yen(v.stake):"—",v?yen(v.payout):"—",v?yen(v.refund):"—"]
      .map(t=>el("td",{class:"n",text:t}))));
  }
  card.append(el("div",{class:"table-scroll"},el("table",{class:"pp returns"},thead(["試算","結果","収支","実質購入","払戻","返還"],[1,2,3,4,5]),body)));
  return card;
}

function fixedComparisonPanel(morning, table, grid) {
  const dates=[...morning.dates].reverse();
  const box=el("section",{class:"trial-review"}), picker=el("select",{"aria-label":"固定記録の開催日"});
  const pane=el("div");
  const renderDay=day=>{
    const block=morning.by_day?.[day] || morning, all=block.all, md=block.manual;
    const list=(morning.details||[]).filter(x=>x.date===day);
    const settled=list.filter(x=>x.status==="settled"), unrun=list.filter(x=>x.reason==="発走前");
    const bars=el("div",{class:"trial-stats"});
    const progress=el("p",{class:"trial-progress"},
      el("span",{text:(day||"")+"　"+all.races+" / "+block.saved+"R 精算済み"}));
    if (list.length) progress.append(el("span",{text:"結果待ち・保留 "+(list.length-settled.length-unrun.length)+"R　発走前 "+unrun.length+"R"}));
    pane.replaceChildren(progress);
    for (const [key, name] of [["manual","産駒MD朝版"],["exacta","本線の馬単"],["select_quinella","選別の馬連"]]) {
      const s=key==="manual"?md?.stats:all.strategies?.[key];
      if (!s || (key==="manual" && !(md.selected+md.passes))) continue;
      bars.append(el("div",{},el("span",{text:name}),el("strong",{text:s.stake?s.roi.toFixed(1)+"%":"—"}),
        el("b",{text:s.stake?signedYen(s.payout-s.stake):"—"}),
        el("span",{text:s.stake?s.hits+"的中 / "+s.races+"R":"精算待ち"})));
    }
    if (bars.children.length) pane.append(bars,el("p",{class:"meta",text:"各100円で試算した回収率・収支・的中数。実購入は「収支」で確認できます。"}));
    if (md && (md.selected+md.passes+md.invalid)) pane.append(el("p",{class:"meta",text:"保存した産駒MD朝版は馬連 "+md.selected+"R、見送り "+md.passes+"R、精算待ち "+md.pending+"R。"+
      (md.invalid ? "照合できない原本 "+md.invalid+"R。" : "")}));
    pane.append(el("p",{class:"meta",text:"選別案は評価と人気の1位が一致したレースを除きます。一致見送り "+block.matched+
      "R。各案は独立した試算で、通常の保存・購入記録とは別集計です。"}));
    if (all.races) {
      const comp=el("details",{class:"trial-more"},el("summary",{text:"券種別の回収率・連敗・MD補正を見る"}));
      if (md?.selected && md.pending<md.selected) comp.append(grid(md,[["stats","産駒MD朝版 馬連"]]));
      comp.append(table(all));
      pane.append(comp);
    }
    if (list.length) {
      const raceList=el("details",{class:"trial-more"},el("summary",{text:"レースごとの着順・組み合わせ・払戻"}));
      const filter=el("select",{"aria-label":"レースの絞り込み"});
      const results=el("div");
      const filters=[["全レース",()=>true],["精算済み",x=>x.status==="settled"],["一致見送り",x=>x.matched],
        ["MD朝版の馬連",x=>x.manual==="selected"],["結果待ち・保留",x=>x.status!=="settled" && x.reason!=="発走前"]];
      for(const [i,[label,fn]] of filters.entries()) filter.append(el("option",{value:String(i),text:label+"　"+list.filter(fn).length+"R"}));
      const show=i=>results.replaceChildren(...list.filter(filters[i][1]).map(fixedRaceDetail));
      filter.addEventListener("change",()=>show(Number(filter.value)));
      show(0);
      raceList.append(filter,results);
      pane.append(raceList);
    }
  };
  const header=el("div",{class:"trial-head"},el("h4",{text:"当日最初の固定記録"}));
  if (dates.length>1 && morning.by_day) {
    for(const d of dates)picker.append(el("option",{value:d,text:d}));
    picker.addEventListener("change",()=>renderDay(picker.value));
    header.append(picker);
  }
  box.append(header,pane);
  renderDay(dates[0]);
  if (dates.length>1 && morning.all.races) box.append(el("details",{class:"trial-more"},
    el("summary",{text:"固定記録の通算 "+morning.all.races+"R"}),table(morning.all)));
  return box;
}

function ticketReturnPanel(data, morning) {
  const section = el("section", {class:"reference-panel"}, el("h3", {text:"血統エンジンの回収率（発走前の記録から試算）"}));
  const labels = [["exacta","本線の馬単"], ["quinella","同じ2組の馬連"], ["market_quinella","馬連 1番人気－2・3番人気"],
    ["skip_agree","馬単・一致見送り"], ["switch_agree","一致時は馬連"],
    ["mixed_quinella","相手を分ける馬連"], ["select_quinella","選別 馬連2点"], ["select_exacta","選別 馬単2点"],
    ["select_trio","選別 3連複1点"], ["select_trifecta","選別 3連単2点"], ["select_box","選別 3連単BOX6点"]];
  const pct = v => Number.isFinite(v) ? v.toFixed(1) + "%" : "—";
  const grid = (stats, names) => {
    const tb = el("tbody");
    for (const [key, name] of names) {
      const s = stats[key];
      if (!s) continue;
      tb.append(el("tr", {}, el("td", {text:name}),
        [pct(s.roi), s.hits + " / " + s.races, yen(s.payout - s.stake),
          s.max_losing_streak == null || !s.races ? "—" : s.max_losing_streak + "回",
          s.max_drawdown == null || !s.races ? "—" : yen(s.max_drawdown),
          s.days ? s.losing_days + " / " + s.days : "—", pct(s.roi_without_max),
          yen(s.stake), yen(s.payout), yen(s.refund)].map(text => el("td", {class:"n", text}))));
    }
    return el("div", {class:"table-scroll", tabindex:"0"}, el("table", {class:"pp returns"},
      thead(["買い方","回収率","的中 / 対象R","収支","最大連敗","最大下落","赤字 / 参加日","最大払戻なし","実質購入","払戻","返還"], [1,2,3,4,5,6,7,8,9,10]), tb));
  };
  const table = period => {
    const box = el("div", {}, grid(period.strategies, labels));
    const missing = Object.entries(period.triple_missing || {});
    if (missing.length) box.append(el("p", {class:"meta", text:"着順・払戻を確認できず券種ごとに除外　" +
      missing.map(([k,n]) => k+" "+n+"R").join(" ・ ")}));
    const md = period.md, ef = period.effects;
    if (period.avoided && period.matched) {
      const a=period.avoided.exacta;
      const delta=a.stake-a.payout;
      box.append(el("details",{},el("summary",{text:"一致した"+period.matched+"Rを見送った効果　馬単 "+signedYen(delta)}),
        el("p",{class:"meta",text:"見送った場合に節約した購入額から、逃した払戻を引いた金額です。表は見送らずに続けた場合の試算です。"}),
        grid(period.avoided,[["exacta","本線の馬単"],["mixed_quinella","相手を分けた馬連"]])));
    }
    if (md?.paired) box.append(el("details", {}, el("summary", {text:"MDを距離別に替えた馬単　同じ"+md.paired+"Rで相手が変わったのは"+md.changed+"R"}),
      el("p", {class:"meta", text:"新馬を除き、全馬の両方の点を発走前に保存したレースだけで比較。産駒の条件別の目安を、同じ路面の距離帯の実績を調整した値に替えました。"}),
      grid(md,[["current","現行MD"],["distance","距離別MD試算"]])));
    if (ef?.paired) box.append(el("details", {}, el("summary", {text:"MDの寄与を分けて比較　馬単 "+ef.paired+"R"}),
      el("p", {class:"meta", text:"新馬以外で相手が変わったのは産駒の条件補正で"+ef.sire_changed+"R、さらに騎手補正で"+ef.jockey_changed+"R。"}),
      grid(ef,[["plain","両補正なし"],["sire","産駒の条件補正まで"],["exacta","現行・騎手補正込み"]])));
    return box;
  };
  if (morning?.invalid) section.append(el("p", {class:"kb-warn", text:"当日比較の保存条件を確認できない "+morning.invalid+"件を除外しました。"}));
  if (morning?.saved) section.append(fixedComparisonPanel(morning,table,grid));
  const a = data.all;
  if (a.races) {
    section.append(el("h4",{text:"通常の保存　発走前の最終記録"}));
    section.append(el("p", {class:"meta", text:a.start + " 〜 " + a.end + "　" + a.days + "日・" + a.races +
      "R（前日以前に保存 " + a.previous_day + "R）。各100円、点数の記載がない場合は2点。返還額は購入・払戻の両方から除外。表を横に送ると連敗・下落額も確認できます。"}), table(a),
      el("p", {class:"meta", text:"本線は1番人気を除く評価上位2頭から1番人気への馬単。新馬は2・3番人気から。新馬以外で評価1位と1番人気が一致した" +
        a.matched + "Rを『選別』では見送ります。相手は評価上位1頭と残る人気上位1頭。馬単は相手→1番人気、3連単2点は1番人気を1着に固定します。新馬の相手は全案で2・3番人気です。"}),
      el("p", {class:"meta", text:"比較案は過去の結果を見て設定しました。最大下落は収支0円から発走順に精算し、それまでの最高額から下がった最大幅です。全額返還・見送りは連敗を区切りません。最大払戻なしは購入額を固定し最高額の1レース分を引いた回収率です。"}));
    const earlier = data.without_latest;
    if (earlier?.races) section.append(el("details", {}, el("summary", {text:"直近日（" + a.end +
      "）を除く " + earlier.races + "R　馬単 " + pct(earlier.strategies.exacta.roi)}), table(earlier)));
    for (const [version, part] of Object.entries(data.by_version || {})) {
      const label = ({"engine-v2-2026-11-03":"11月3日版", "engine-v2-2026-11-07-jockey":"11月7日版（騎手補正あり）",
        "engine-v2-2026-12-13-juvenile":"12月13日版（2歳の消し判定を修正）"})[version] || version;
      section.append(el("details", {}, el("summary", {text:label + "　" + part.races + "R　馬単 " +
        pct(part.strategies.exacta.roi)}), table(part)));
    }
    if (data.validation) {
      const label = data.validation_start + "以降の新しい開催だけで検証";
      section.append(data.validation.races ? el("details", {open:""}, el("summary", {text:label + "　" + data.validation.races + "R"}), table(data.validation))
        : el("p", {class:"meta", text:label + "。通常の保存はまだ精算できていません。"}));
      if (data.validation.races && data.historical?.races) section.append(el("details",{},
        el("summary",{text:"条件を決めた期間だけ　"+data.historical.races+"R"}),table(data.historical)));
    }
  }
  section.append(el("p", {class:"meta", text:"発走" + data.cutoff_minutes +
    "分前までの発売中の最終有効記録を1レース1件だけ使用。血統エンジン第2版の点数と保存時の単勝人気を、保存済みのJRA払戻と照合しています。実際の購入記録は「収支」で確認できます。"}));
  const reasons = Object.entries(data.skipped || {});
  if (reasons.length) section.append(el("p", {class:"meta", text:"照合対象外　" + reasons.map(([k,n]) => k+" "+n+"R").join(" ・ ")}));
  return section;
}

function mdForwardPanel(v) {
  const panel = el("section", {class:"md-live"},el("b",{text:"血統＋市場　発走前の記録"}));
  const line = text => panel.append(el("p",{class:"meta",text}));
  if (v.n_races) {
    line(`${v.n_races}レース・${v.n_horses}頭の3着内予測の誤差　市場基準 ${v.base_brier.toFixed(6)} ／ 血統込み ${v.top3_brier.toFixed(6)}（小さいほど良い）`);
  } else line("新しい評価はまだ結果との照合がありません。発売中に予想を保存すると集計されます。");
  const p = v.paired_top_pick, t = v.tickets, g = v.g1_fixed;
  if (g?.n_races) line("GⅠのみ・1レース"+yen(g.per_race)+"を2点均等で試算　"+g.hit_races+"/"+g.n_races+"的中・回収率"+pnlRate(g.return_rate)+"・"+signedYen(g.net)+"。実収支には含めません。");
  else if (g) line("GⅠの2点均等の試算は、発走2分前までに保存し公式払戻と照合できた分から集計します。");
  const overlap=v.deduplication, pace=v.pace, effect=v.course_effect;
  const partner=v.partner_effect;
  if (partner?.n_races) {
    line("GⅠ・軸を固定した相手比較　"+partner.n_races+"戦中"+partner.changed+"戦で入れ替え。的中は"+partner.before_hits+"戦 → "+partner.after_hits+"戦（追加 "+partner.gained+"戦、取り逃し "+partner.lost+"戦）。");
    line("各2万円での仮想収支　元の2点 "+signedYen(partner.before_net)+" ／ 相手入替 "+signedYen(partner.after_net));
  }
  const spread=v.spread_effect;
  if (spread?.n_races) {
    line(`GⅠ・同じ軸と相手順で各2万円、発走前の${spread.n_races}戦を比較。2点 → 相手を広げた配分で、的中 ${spread.before_hits} → ${spread.after_hits}戦、黒字 ${spread.before_plus} → ${spread.after_plus}戦、的中して赤字 ${spread.before_small} → ${spread.after_small}戦。`);
    line(`仮想収支 ${signedYen(spread.before_net)} → ${signedYen(spread.after_net)}。累計収支の最高点からの最大下落額 ${yen(spread.before_draw)} → ${yen(spread.after_draw)}。`);
  }
  for (const [trial,label] of [[v.dual_effect,"2頭から別々に流す9点"],[v.fifth_effect,"相手5頭目を2着条件で選ぶ5点"],[v.combined_effect,"両方を使う9点"]]) {
    if (trial?.n_races) line("GⅠ・標準5点 → "+label+"（各2万円、同じ"+trial.n_races+"戦）　的中 "+trial.before_hits+" → "+trial.after_hits+
      "戦、黒字 "+trial.before_plus+" → "+trial.after_plus+"戦、仮想収支 "+signedYen(trial.before_net)+" → "+signedYen(trial.after_net)+"。");
  }
  const missed=v.spread_outcomes, control=v.axis_controls, trial=v.pair_trial_effect;
  for (const [grade,label] of [["GI","GⅠ"],["GII","GⅡ"]]) {
    const r=v.filter_effect?.[grade];
    if (r?.n_races) line(label+"の条件絞り込み　発走前に候補があった"+r.n_races+"戦で軸変更"+r.changed+
      "戦。現行 → 絞り込みで1着 "+r.wins+" → "+r.trial_wins+"回、3着内 "+r.top3+" → "+r.trial_top3+"回。");
  }
  const effectRows=v.signal_effect, axes=effectRows?.axes;
  if (axes?.current?.n_races) {
    const total=axes.current.n_races;
    line("GⅠの軸を比較　発走前に4案が揃った同じ"+total+"戦。印と買い目は変更していません。");
    for (const [key,label] of [["current","現行"],["base","コース・頭数でペース想定"],["pace","脚質も含めてペース想定"],["simple","逃げ候補の頭数で判定"]]) {
      const a=axes[key];
      if (a?.n_races===total) line(label+"　"+a.wins+"勝・3着内"+a.top3+"回"+(key==="current" ? "" : " ／ 軸変更"+a.changed+"戦"));
    }
  }
  const ruleRows=Object.entries(effectRows?.rules||{});
  if (ruleRows.length) {
    const details=el("details",{},el("summary",{text:"勝ち馬の条件別成績　"+ruleRows.length+"条件"}),
      el("p",{class:"meta",text:"全馬で判定でき、該当・非該当の両方がいる場合だけ集計。見込みは保存単勝から計算。複数の条件に同じレースを含みます。"}));
    for (const [name,r] of ruleRows) details.append(el("p",{class:"meta",
      text:name+"　"+r.n_races+"戦で該当馬が"+r.wins+"勝（見込み"+r.expected.toFixed(1)+"勝）。この条件を外すと軸変更"+r.changed+"戦、軸の勝数 "+r.with_wins+" → "+r.without_wins+"。"}));
    panel.append(details);
  }
  if (spread?.n_races && missed) {
    line(`標準配分の外れの内訳　軸が3着外・中止など ${missed.outside}戦 ／ 軸は3着以内でも券種の着順に届かず ${missed.position}戦 ／ 軸が条件を満たし相手を逃した ${missed.partner}戦。`);
  }
  if (control?.n_races) line(`同じGⅠ${control.n_races}戦で軸が1着　単勝のみ ${control.favorite}勝 ／ レース傾向を追加 ${control.trend}勝 ／ 父・コースを追加 ${control.sire}勝 ／ 両資料を追加 ${control.axis}勝。`);
  if (trial?.n_races) {
    line(`相手同士の馬連を含めた試算（各2万円・同じ${trial.n_races}戦）　標準5点 → 馬連込み6点で、的中 ${trial.before_hits} → ${trial.after_hits}戦、黒字 ${trial.before_plus} → ${trial.after_plus}戦。収支 ${signedYen(trial.before_net)} → ${signedYen(trial.after_net)}。最大下落額 ${yen(trial.before_draw)} → ${yen(trial.after_draw)}。`);
  }
  for (const kind of ["馬単","馬連","ワイド"]) {
    const t=v.pair_trial_by_ticket?.[kind];
    if (t?.n_races) line(`本線が${kind}の${t.n_races}戦　標準 → 相手同士も含む案で、黒字 ${t.before_plus} → ${t.after_plus}戦、収支 ${signedYen(t.before_net)} → ${signedYen(t.after_net)}。`);
  }
  if (effect?.n_races) {
    line(`GⅠ・コース補正（馬場不問）を${effect.eligible}/${effect.n_horses}頭に適用。全${effect.n_races}戦のうち${effect.changed}戦で買い目が変わりました。`);
    line(`3着内予測の誤差　従来 ${effect.base.toFixed(6)} ／ 補正後 ${effect.trial.toFixed(6)}。各2万円の仮想収支　従来 ${signedYen(effect.before_net)} ／ 補正後 ${signedYen(effect.after_net)}。`);
  }
  for (const [key,label] of [["official","発表馬場と一致する実績"],["all","馬場未発表・馬場不問"]]) {
    const c=v.course?.[key];
    if (c?.n_races) {
      const [base,trial]=effect && key==="official" ? ["馬場不問","発表馬場のみ"] : ["現行","条件込み"];
      line(`GⅠ・産駒のコース条件（${label}）${c.n_races}戦で${c.eligible}/${c.n_horses}頭が比較対象。全頭の3着内予測誤差は${base} ${c.base.toFixed(6)} ／ ${trial} ${c.trial.toFixed(6)}。2万円ずつの仮想収支の差 ${signedYen(c.net_change)}。`);
    }
  }
  if (overlap?.n_races) line("同じGⅠ"+overlap.n_races+"戦で重複を除いた効果　買い目変更"+overlap.changed+"戦。変更前 "+signedYen(overlap.before_net)+" ／ 変更後 "+signedYen(overlap.after_net)+"（各2万円の試算）");
  if (pace?.n_races) line("ペースの3区分の予測誤差　保存済みの結果と照合した"+pace.n_races+"戦でコース・頭数 "+pace.base.toFixed(4)+" ／ 脚質込み "+pace.pace.toFixed(4)+"（小さいほど良い）");
  if (p.n_races) line(`重賞の◎を同じ${p.n_races}レースで比較　共通点＋産駒MD ${p.reference.wins}勝・3着内${p.reference.top3}回 ／ 市場 ${p.main.wins}勝・3着内${p.main.top3}回`);
  if (t.n_races) line(`参考・GⅠとGⅡの合計で2点を各100円と仮定　${t.hit_races}/${t.n_races}的中・回収率${pnlRate(t.return_rate)}・${signedYen(t.net)}。実収支には含めません。`);
  if (t.pending) line(`発走2分前までの保存や公式払戻を確認できない${t.pending}レースは回収率の対象外です。`);
  for (const [why,n] of Object.entries(v.skipped || {})) line(`${why}　${n}件`);
  return panel;
}

async function showScoreboard(fetchResults = false) {
  S.view = "score";
  const version = ++selectionVersion;
  renderTabs();
  $("#main").replaceChildren(el("p", { class: "empty" }, el("span", { class: "spin" }),
    fetchResults ? " JRAの確定結果と発走前の記録を照合中…" : " 保存済みの結果を集計中…"));
  let s;
  try { s = await api(`/api/scoreboard${fetchResults ? "?fetch=1" : ""}`); }
  catch (e) {
    if (S.view==="score" && version===selectionVersion) $("#main").replaceChildren(
      el("p", {class:"empty", text:"集計できない: "+e.message}),
      el("button",{class:"btn",text:"保存済みの結果を表示",onclick:()=>showScoreboard(false)}));
    return;
  }
  if (S.view !== "score" || version!==selectionVersion) return;
  const m = el("div", { class: "score" });
  m.append(el("div", { class: "rhead" }, el("h2", { text: "答え合わせ" })));
  const update=s.official_update;
  m.append(el("div",{class:"bar trial-actions"},
    el("button",{class:"btn on",text:"確定結果を取得して更新",onclick:()=>showScoreboard(true)}),
    el("span",{class:"meta",text:(s.generated_at ? fmtTime(s.generated_at)+" 集計　" : "")+
      (update?.added!=null?"JRA "+update.added+"R 追加":"保存済みの結果を使用")})));
  if (update?.warnings?.length) m.append(el("p",{class:"kb-warn",text:update.warnings.join("。")}));
  if (s.ticket_returns?.all) m.append(ticketReturnPanel(s.ticket_returns, s.morning_trial));
  if (s.dates.length) m.append(el("details",{class:"reference-panel"},
    el("summary",{text:"印を照合した開催日　"+s.dates.length+"日"}),
    el("p",{class:"meta",text:s.dates.map(x=>x.date+" "+x.races+"R").join("　")})));
  m.append(el("p", { class: "note", text: s.note }));
  for (const sys of s.systems) {
    if (!sys.table.races) continue;
    m.append(el("section", { class: "reference-panel" }, el("h3", { text: `${sys.label}　${sys.table.races}レース` }),
      scoreTable(sys.table),
      Object.keys(sys.table.skipped || {}).length ? el("p", { class: "meta", text: "対象外：" + Object.entries(sys.table.skipped).map(([k, v]) => `${k} ${v}件`).join("／") }) : null));
  }
  for (const [pr, who] of [[s.paired_top_pick_review, "血統エンジン12月13日版"], [s.paired_top_pick, "血統エンジン11月7日版"], [s.paired_top_pick_old, "騎手補正前の血統エンジン"]]) {
    if (pr?.n_races) m.append(el("p", { class: "status-note", text: `同じ${pr.n_races}レースの◎同士：${who} ${pr.reference.wins}勝・3着内${pr.reference.top3}回／主予想（市場） ${pr.main.wins}勝・3着内${pr.main.top3}回（同じ馬だったのは${pr.same_horse}レース）` }));
  }
  if (s.md_forward) m.append(mdForwardPanel(s.md_forward));
  for (const [mdTrial, version] of [[s.md_distance_trial_review, "12月13日版"], [s.md_distance_trial, "11月7日版"]]) {
    if (mdTrial?.n_races) m.append(el("p", { class: "status-note", text:
      `距離別MDの比較採点（${version}・${mdTrial.n_races}レース）。3着内率の誤差は本番 ${mdTrial.current_brier.toFixed(4)} ／ 試算 ${mdTrial.trial_brier.toFixed(4)}（小さいほど良い）。`
      + (mdTrial.paired ? ` ◎がそろう${mdTrial.paired}レースで本番${mdTrial.current_wins}勝、試算${mdTrial.trial_wins}勝。` : "") }));
  }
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
// 開催日の一覧（次の開催だけ・11/2の決定）は変えず、別の画面で見る。保存済みのJRA公式と結果ページを使用。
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
    if (version !== pastVersion || S.view !== "past") return;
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

const pastPending = b => b.status !== "refund" && b.hit == null;
function planOutcome(pl) {
  if (!pl.bets.length) return { cls: "tag", text: `${pl.system} 見送り` };
  if (pl.bets.every(b => b.status === "refund")) return { cls: "tag", text: `${pl.system} 全額返還` };
  const refund = pl.bets.some(b => b.status === "refund") ? "・一部返還" : "";
  if (pl.bets.some(pastPending)) return { cls: "tag warn", text: `${pl.system} 結果待ち${refund}` };
  const hits = pl.bets.filter((b) => b.hit);
  return hits.length
    ? { cls: "tag g", text: `${pl.system} 的中 ${hits.map((b) => `${b.type}${pastYen(b.yen)}`).join("・")}${refund}` }
    : { cls: "tag", text: `${pl.system} 外れ${refund}` };
}

function pastSummary(r) {
  const top = r.rows.filter((x) => ["1", "2", "3"].includes(String(x.chakujun)));
  const pick = (k) => (r.payout.find((p) => p.kind === k) ? payoutRows(r.payout.find((p) => p.kind === k)) : []);
  const pays = ["馬連", "馬単"].flatMap((k) => pick(k).map((x) => `${k} ${x.yen}`));
  return el("summary", { class: "past-sum" },
    el("b", { text: `${r.venue}${r.R}R` }), " ", el("span", { text: r.name }),
    r.grade ? el("span", { class: "tag g", text: r.grade }) : null,
    el("span", { class: "meta", text: ` ${r.course.replace(/\s+(芝 ダート|芝|ダート)$/, "")} ${r.baba}${r.n_field ? ` ${r.n_field}頭` : ""}` }),
    r.final ? (r.source ? el("span", { class: "tag", text: r.source }) : null)
      : el("span", { class: "tag warn", text: "速報・確定待ち" }),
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
    const detail = b => b.status === "refund" ? "（返還）" : pastPending(b) ? "（結果待ち）"
      : b.hit ? `（的中 ${pastYen(b.yen)}）` : "（外れ）";
    body.append(el("p", { class: "status-note", text:
      `${pl.system}（${pl.label}${t ? `・${t[1]}に確定` : ""}）　印 ${(pl.marks || []).map(([mk, u]) => `${mk}${u}`).join(" ") || "なし"}` +
      (pl.bets.length ? `　買い目 ${pl.bets.map((b) => `${b.type}${b.umaban.join(b.type === "馬単" ? "→" : "-")}${detail(b)}`).join("　")}` : "　買い目なし（見送り）") }));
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
    const s = sums.get(pl.system) || sums.set(pl.system, { races: 0, bought: 0, hit: 0, pending: 0, refunds: 0 }).get(pl.system);
    s.races++;
    if (!pl.bets.length) continue;
    if (pl.bets.some(pastPending)) { s.pending++; continue; }
    if (pl.bets.every(b => b.status === "refund")) { s.refunds++; continue; }
    s.bought++;
    if (pl.bets.some((b) => b.hit)) s.hit++;
  }
  if (sums.size)
    m.append(el("p", { class: "status-note", text: "その日の記録　" + [...sums].map(([k, s]) =>
      `${k}：${s.races}レース中 買い${s.bought}・的中${s.hit}` + (s.refunds ? `・全額返還${s.refunds}` : "") +
      (s.pending ? `・結果待ち${s.pending}` : "")).join("　") + "（発走前の最後の判定。買いは精算済みの馬連・馬単で全額返還を除く）" }));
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
  const { distance: dist, surface } = S.data?.context || {};
  const band = (surface || "同じ路面の") + (Number.isFinite(dist) ? `${dist - 200}〜${dist + 200}m` : "同距離帯");
  const recent = h.n_past > 0 ? `近${Math.min(h.n_past, 5)}走` : "近走";
  if (h.near_dist_runs === 0) out.push(el("span", { class: "bd minus", title: "今回の距離±200m・同じ路面・直近最大5走で集計", text: `${recent}に${band}の出走なし` }));
  else if (h.near_dist_in3 >= 2) out.push(el("span", { class: "bd plus", title: "今回の距離±200m・同じ路面・直近最大5走で集計", text: `${band}で3着内${h.near_dist_in3}回（${recent}）` }));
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

// レースの見出しの札（馬情報・出馬表・オッズ・馬場・結果）。Mac の見出しとスマホの見出しで同じものを使う
function statusTags(d, c, status, withGrade = true) {
  return [
    withGrade && c.grade ? el("span", { class: "tag g", text: c.grade }) : null,
    el("span", { class: "tag", text: d.horse_data_source === "keibalab" ? "馬情報：競馬ラボ" : "馬情報：旧保存データ" }),
    d.card_update?.status === "current" ? el("span", { class: "tag", text: "当日出馬表：更新済み" }) : null,
    status ? el("span", { class: "tag" + (status.phase === "card_ready" ? "" : " warn"), text: status.label })
      : d.waku_confirmed === false ? el("span", { class: "tag warn", text: "枠順未確定" }) : null,
    status?.odds_label ? el("span", { class: "tag", text: status.odds_label })
      : d.has_odds ? el("span", { class: "tag", text: `オッズ ${d.odds_meta.status === "yoso" ? "前日予想" : d.odds_meta.status}` })
               : el("span", { class: "tag warn", text: "オッズ未発売" }),
    c.baba_official ? el("span", { class: "tag", text: `馬場：${c.baba_official}` }) : null,
    d.result?.provisional ? el("span", { class: "tag warn", text: d.result.posted === false ? "結果待ち" : "結果は速報中" })
      : d.result ? el("span", { class: "tag g", text: "結果確定" }) : null,
  ];
}
// 提供された傾向・参考資料・種牡馬ランキング（予想の下に出す分）
function notesBlocks(d) {
  const out = [];
  if (d.race_notes) {
    out.push(el("p", { class: "note", text: `${d.race_notes.title}。各馬の詳細で実績と照合しています。${d.race_notes.warning}` }));
    const source = el("details", { class: "knowledge" }, el("summary", { text: "提供された傾向を読む" }));
    for (const claim of d.race_notes.claims || []) source.append(el("p", { class: "meta", text: claim.claim }));
    out.push(source);
  }
  if (d.reference_notes?.references?.length || d.reference_notes?.warnings?.length) out.push(referencePanel(d.reference_notes));
  if (d.sire_rankings) out.push(sireRankPanel(d.sire_rankings));
  return out;
}
const SORTS = [["umaban", "馬番"], ["ninki", "人気"], ["recent", "近走"], ["engine", "血統エンジン"], ["ai", "市場"]];
function sortList(d) {
  const sorts = [...SORTS];
  if (d.horses.some((h) => h.md_distance_trial)) sorts.push(["md_distance", "距離別MD試算"]);
  return sorts;
}
function sortedHorses(d) {
  const hs = [...d.horses];
  const key = {
    umaban: (x) => Number(x.umaban || x.order || 99),
    ninki: (x) => (x.odds == null ? 9999 : x.odds),
    recent: (x) => (x.avg_finish5 == null ? 99 : x.avg_finish5),
    ai: (x) => -((x.ai && x.ai.pts) || 0),
    engine: (x) => -((x.form_ai && x.form_ai.pts) ?? -99),
    md_distance: (x) => -(x.md_distance_trial?.pts ?? -99),
  }[S.sort] || ((x) => Number(x.umaban || x.order || 99));
  return hs.sort((a, b) => key(a) - key(b));
}
// データの更新・保存（控えめな行）
function toolsBar(d) {
  return [el("div", { class: "bar tools" },
    el("button", { class: "btn", text: "出馬表・オッズを更新", onclick: () => select(d.race_id) }),
    el("button", { class: "btn", text: "出馬表・馬情報を再同期",
      onclick: (ev) => syncRace(d.race_id, ev.currentTarget) }),
    el("button", { class: "btn", text: "この日の予想を保存（発走前のみ）", title: "発走前で、実オッズによる主予想ができたレースだけを保存します。答え合わせに使います。",
      onclick: (ev) => lockDay(ev.currentTarget) })),
    S.lockNote ? el("p", { class: "status-note", text: S.lockNote }) : null];
}

function render() {
  const d = S.data, c = d.context || {};
  const status = d.race_status;
  const m = $("#main");
  m.replaceChildren();
  const meta = S.races.find((x) => x.race_id === d.race_id) || {};
  if (isNarrow()) return renderMobile(d, c, status, meta, m);   // スマホ：ネット競馬のような形（2026-12-12）

  m.append(el("div", { class: "rhead" },
    meta.R ? el("span", { class: "nk-rno", text: meta.R }) : null,
    el("h2", { text: d.race_name || meta.name }),
    el("span", { class: "cond", text: `${c.venue || ""} ${c.surface || ""}${c.distance || ""}m　${meta.time || ""}　${status?.count_label || meta.count || ""}` }),
    ...statusTags(d, c, status)));
  const rl = resultLine(d);
  if (rl) m.append(rl);
  else if (d.result?.provisional || (!d.result && raceDone(meta)))
    m.append(el("p", { class: "status-note", text: "結果は発走から10分ほどで確定します。「出馬表・オッズを更新」で読み直します（未確定のあいだは1分おきに取り直し）。" }));
  for (const note of status?.notes || []) m.append(el("p", { class: "status-note", text: note }));

  m.append(predictionPanel(d));
  const participation = participationPanel(d);
  if (participation) m.append(participation);
  if (S.form && S.form.race_id === d.race_id) m.append(formationPanel(d));
  m.append(...notesBlocks(d));
  m.append(el("div", { class: "bar" },
    sortList(d).map(([k, lab]) => el("button", {
      class: "btn" + (S.sort === k ? " on" : ""), onclick: () => { S.sort = k; render(); }, text: lab })),
    el("span", { class: "sep" }),
    el("button", { class: "btn" + (S.form?.race_id === d.race_id ? " on" : ""), text: "買い目を組む（投票シート）",
      disabled: d.horses.some((h) => h.umaban) ? null : "", title: d.horses.some((h) => h.umaban) ? null : "馬番が決まると組めます",
      onclick: () => (S.form?.race_id === d.race_id ? (S.form = null, render()) : openForm(d)) })));
  // データの更新・保存は計算と分けて、控えめな2行目に置く。
  m.append(...toolsBar(d).filter(Boolean));
  m.append(paperTable(sortedHorses(d), c));
}

/* ---------------------------------------------------------------- スマホ：ネット競馬（netkeiba）のような形（2026-12-12） */
// ユーザー「ネット競馬みたいにして」。netkeiba のスマホ版の出馬表の並びにそろえた：
//   レース番号の大きな札・グレード・レース名、発走時刻/コース/頭数/馬場の1行、
//   「出馬表｜予想｜馬柱｜買い目｜結果」のタブ（今まで1ページに縦に積んでいたものを分けた）、
//   出馬表は 馬番（枠の色で塗る）・印（押すと選ぶ）・馬名（下に性齢と騎手・斤量）・オッズと人気（10倍未満は赤）・馬体重 の表。
// ロゴや色は使わない（色は血統エンジンの緑と白・タブは墨色）。Mac の幅は今までどおり。
// 同じ日のうちに、出馬表の各馬へ産駒資料の人気別・距離別と適正距離を常に出す形にし、馬柱のタブと「血統・資料」のリストは外した（本人「馬柱とか不要」）。
const M_TABS = [["card", "出馬表"], ["yoso", "予想"], ["buy", "買い目"], ["result", "結果"]];   // 馬柱のタブは外した（本人「馬柱とか不要」12/12）
function renderMobile(d, c, status, meta, m) {
  const done = !!(d.result || raceDone(meta));
  const tabs = M_TABS.filter(([k]) => k !== "result" || done);
  const tab = tabs.some(([k]) => k === S.mTab) ? S.mTab : "card";
  const rno = Number(String(d.race_id).slice(10, 12));
  m.append(el("div", { class: "nk-head" },
    el("div", { class: "nk-rno", text: `${rno || String(meta.R || "").replace("R", "")}R` }),
    el("div", { class: "nk-title" },
      el("div", { class: "nk-l1" }, c.grade ? el("span", { class: "nk-grade", text: c.grade }) : null, el("h2", { text: d.race_name || meta.name || "" })),
      el("div", { class: "nk-l2", text: [meta.time ? `${meta.time}発走` : "", `${c.venue || ""} ${c.surface || ""}${c.distance || ""}m`.trim(),
        status?.count_label || meta.count || "", c.baba_official ? `馬場 ${c.baba_official}` : ""].filter(Boolean).join("　") }))));
  // 札は注意が要るもの（枠順未確定・オッズ未発売・結果待ちなど）と結果確定だけ。馬場は上の1行に出す（詰め込みすぎない。2026-12-12）
  const tags = statusTags(d, c, status, false).filter((t) => t && /\b(warn|g)\b/.test(t.className) && !/^馬場/.test(t.textContent));
  if (tags.length) m.append(el("div", { class: "nk-tags" }, tags));
  for (const note of status?.notes || []) m.append(el("p", { class: "status-note", text: note }));
  m.append(el("div", { class: "nk-anchor" }));
  m.append(el("div", { class: "nk-tabs", role: "tablist" }, tabs.map(([k, n]) => el("button", {
    class: "nk-tab" + (k === tab ? " on" : ""), role: "tab", "aria-selected": String(k === tab), text: n,
    onclick: () => { if (S.mTab === k && k === tab) return; S.mTab = k; render(); nkToTabs(); } }))));
  const hs = sortedHorses(d);
  if (tab === "card") nkCard(m, d, c, hs);
  else if (tab === "yoso") { m.append(predictionPanel(d)); const p = participationPanel(d); if (p) m.append(p); m.append(...notesBlocks(d)); }
  else if (tab === "buy") nkBuy(m, d);
  else nkResult(m, d);
}
// タブを替えたとき、下までスクロールしていたら、タブのすぐ下から見せる
function nkToTabs() {
  const a = $(".nk-anchor");
  if (!a || typeof a.getBoundingClientRect !== "function" || typeof window.scrollTo !== "function") return;
  const top = a.getBoundingClientRect().top + window.scrollY - (parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--vh")) || 0);
  if (window.scrollY > top) window.scrollTo(0, top);
}
function nkCard(m, d, c, hs) {
  const plan = kbSavedPlan(d);
  if (plan?.pairs && plan.pairs.length <= 3) {
    const [kind,,ordered] = BET[plan.type];
    m.append(el("button",{class:"kb-quick", onclick:()=>{ S.mTab="buy"; render(); nkToTabs(); }},
      el("span",{class:"kb-tag",text:"本線"}),el("b",{text:kind+" "+plan.pairs.length+"点"}),
      el("span",{class:"kb-quick-nums",text:plan.pairs.map(pair=>pair.map(h=>h.umaban).join(ordered?"→":"−")).join("　")}),
      el("span",{text:"買い目へ ›"})));
  } else if (plan?.skip) m.append(el("div",{class:"kb-quick kb-skip",text:plan.author+"の予想　見送り（印のみ）"}));
  const sel = el("select", { class: "nk-sortsel", "aria-label": "並び順", onchange: (e) => { S.sort = e.target.value; render(); } },
    sortList(d).map(([k, n]) => el("option", { value: k, selected: S.sort === k ? "" : null, text: `${n}順`.replace("距離別MD試算順", "MD試算順") })));
  m.append(el("div", { class: "nk-subs" }, el("span", { class: "meta", text: "馬券内は産駒の過去の3着内率で、各馬の予測確率とは異なります。少数は30走未満です。" }), sel));
  m.append(nkTable(hs, d, c));
  m.append(...toolsBar(d).filter(Boolean));
}
// 出馬表（通常）：馬番・印・馬名/性齢/騎手/斤量・オッズ/人気・馬体重
function nkTable(hs, d, c) {
  const user = getMarks(d.race_id), fm = forecastMarks(d);
  const author = latestForecast(d)?.author || "Claude";
  const pop = new Map(kbMarket(runnersOf(d)).map((h, i) => [h.umaban, i + 1]));
  if (!S.mOpen) S.mOpen = new Set();
  const chip = (label, mk) => (MARKS.includes(mk) ? el("span", { class: "m-chip" + (mk === "消" ? " x" : mk === "◎" ? " hon" : ""), text: `${label}${mk}` }) : null);
  const box = el("div", { class: "nk-table" },
    el("div", { class: "nk-tr nk-th" }, el("div", { text: "馬番" }), el("div", { text: "印" }), el("div", { class: "l", text: "馬名　性齢 騎手 斤量　産駒資料" }),
      el("div", { text: "オッズ" })));
  for (const h of hs) {
    const key = `${d.race_id}|${horseKey(h)}`, picking = S.mPick === key, open = S.mOpen.has(key);
    const gone = h.runner_status && h.runner_status !== "entered";
    const nk = pop.get(h.umaban) || null;
    const um = user[horseKey(h)] || "";
    const wt = Number.isFinite(h.today_weight) && h.today_weight > 0;
    const name = el("div", { class: "nk-name", role: "button", tabindex: "0", "aria-expanded": String(open) },
      el("div", { class: "nk-nm" }, el("b", { text: h.name }), gone ? el("span", { class: "tag warn", text: h.runner_status_raw || "取消・除外" }) : null, finishTag(h)),
      el("div", { class: "nk-s2" }, el("span", { text: h.sexage || "" }), el("span", { text: [h.jockey, h.kinryo].filter(Boolean).join(" ") })),
      nkMdLine(h),
      sexLine(h),
      el("div", { class: "nk-ai" }, chip(author, fm.get(h.horse_id)), chip("血統", h.form_ai?.mark), chip("市場", h.ai?.mark), badges(h)));
    const flip = () => { if (S.mOpen.has(key)) S.mOpen.delete(key); else S.mOpen.add(key); render(); };
    name.addEventListener("click", (e) => { if (!e.target.closest("a")) flip(); });
    name.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); flip(); } });
    box.append(el("div", { class: "nk-tr" + (gone ? " gone" : "") + (open ? " open" : "") },
      el("div", { class: `nk-ban wk${h.waku || 0}`, text: h.umaban || "—" }),
      el("div", { class: "nk-mkc" }, el("button", { class: "nk-mk" + (um ? " on" : "") + (um === "消" ? " x" : ""), type: "button",
        "aria-label": `${h.name}の印${um ? `（今は${um}）` : ""}`, "aria-expanded": String(picking), text: um,
        onclick: () => { S.mPick = picking ? null : key; render(); } })),
      name,
      // 馬体重はオッズの下に（馬名の欄を広げて、産駒資料の行を折れにくくする）
      el("div", { class: "nk-odds" }, el("b", { class: h.odds && h.odds < 10 ? "hot" : "", text: fmtOdds(h.odds) }), el("span", { text: nk ? `${nk}人気` : "" }),
        el("span", { class: "wt", text: wt ? `${h.today_weight}(${h.today_weight_diff > 0 ? "+" : ""}${h.today_weight_diff ?? "?"})` : "" }))));
    if (picking) box.append(nkPicker(h));
    if (open) box.append(el("div", { class: "nk-detail" }, mobileDetail(h, c)));
  }
  box.append(el("p", { class: "meta m-hint", text: "印の欄を押すと印を選べます。馬名を押すと産駒資料・近5走・詳しい情報が開きます。" }));
  return box;
}
// 人気×路面×距離帯の実測を先に。同じ人気の全距離と、同じ距離帯の全人気を比較用に添える。
// 同時集計が無い旧記録は掲載されている行だけを使う。別々の率から交差した率を作らない。
const nkPct = (x) => (x == null ? "—" : x >= 0.1 ? `${Math.round(x * 100)}%` : `${(x * 100).toFixed(1)}%`);
function nkMdLine(h) {
  const b = h.sire_book;
  if (!b) return el("div", { class: "nk-md none", text: "産駒資料なし" });
  const pp = mdRateKnown(b.popularity) ? b.popularity : null;
  const j = mdJointRow(b);
  const fav = h.md_conditions?.favorite && mdRateKnown(b.fav) ? b.fav : null;
  const band = j || fav;
  const main = j?.row || fav || pp;
  const group = j?.group || (fav ? "1番人気" : pp?.group);
  const fc = b.popularity_source === "forecast";
  const dist = h.md_conditions?.distance;
  const label = group ? `${fc ? "予想" : ""}${group}` : b.tables?.popularity?.length ? "人気未確定" : "人気別の表なし";
  const noStarts = !band && b.joint?.group && b.joint.row?.n === 0;
  const sample = (n) => el("span", { class: "n" + (n < 30 ? " small" : ""), text: `（${n}走${n < 30 ? "・少数" : ""}）` });
  const sameBand = band && dist?.surface === band.surface && dist?.band === band.band;
  return el("div", { class: "nk-md" + (fc ? " provisional" : "") },
    el("div", { class: "s" }, `${b.name}産駒・${label}`, noStarts ? el("span", { class: "n", text: "（同条件0走）" }) : null),
    main ? el("div", { class: "v" },
      el("span", { text: band ? `${surfShort(band.surface)}${band.band}` : "全距離" }),
      el("span", { class: "k" }, "馬券内 ", el("b", { text: nkPct(main.top3) }), sample(main.n))) : null,
    el("div", { class: "v compare" },
      band && pp ? el("span", { class: "k" }, `${group === pp.group ? "" : pp.group + "・"}全距離 ${nkPct(pp.top3)}`, sample(pp.n)) : null,
      mdRateKnown(dist, "rate") ? el("span", { class: "k" }, `全人気${sameBand ? "" : "・" + surfShort(dist.surface) + dist.band} ${nkPct(dist.rate)}`, sample(dist.n)) : null));
}
function nkPicker(h) {
  const id = S.data.race_id, cur = getMarks(id)[horseKey(h)] || "";
  return el("div", { class: "nk-pick", role: "group", "aria-label": `${h.name}の印` },
    el("span", { class: "m-lab", text: `${h.umaban || ""} ${h.name}の印` }),
    ["", ...MARKS].map((mk) => el("button", { class: "mkb" + (cur === mk ? " on" : "") + (mk === "消" ? " x" : ""), type: "button",
      title: mk === "" ? "印なし" : mk, text: mk === "" ? "−" : mk, onclick: () => { setMark(id, horseKey(h), mk); S.mPick = null; render(); } })));
}
// 買い目：タブを開くと、買い目を組む画面と投票内容をそのまま出す
function nkBuy(m, d) {
  if (!d.horses.some((h) => h.umaban)) { m.append(el("p", { class: "empty", text: "馬番が決まると買い目を組めます" })); return; }
  if (!(S.form && S.form.race_id === d.race_id)) S.form = newForm(d);
  m.append(formationPanel(d));
}
function nkResult(m, d) {
  const rl = resultLine(d);
  m.append(rl || el("p", { class: "status-note", text: "結果は発走から10分ほどで確定します。「出馬表・オッズを更新」で読み直します（未確定のあいだは1分おきに取り直し）。" }));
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

// 産駒資料はこの馬の人気区分×路面×距離帯の3着内率を先に、次に人気別の表。2026-11-18 ユーザー「MDはその産駒の
// 人気ごとにどれくらいの確率でくるか？っていうものなのに、血統エンジンは一律で〇〇は四十四%」。
// 2026-11-20 ユーザー「ダッシュボードの表記の人気問わずは本当にいいのか？」「データが十分なのに使いこなせてない」：
//  ・予想オッズの間も予想の人気で人気別の行を引き「予想N番人気」と書く（10/25〜11/15 の122レースで予想と確定の人気の区分の一致は66〜72%）。
//  ・「人気だけなら」＝2年分6,807レースの人気の順位×頭数の3着内率。父別の表とは区分も対象も違う。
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
// （data/md_joint.json・scripts/md_joint.py。2つの表の合計と一致する父のみ）。表示だけ：点・印には使わない
// （2025・2026年の確定オッズで上乗せ0、当たり方は人気別の行と同じくらい〔AUC 0.773 対 0.771〕。debug/2026-11-21/md-joint/REPORT.md）。
const surfShort = (s) => (s === "ダート" ? "ダ" : s || "");
function mdRateKnown(row, field = "top3") {
  return Number.isInteger(row?.n) && row.n > 0 && Number.isFinite(row[field]) && row[field] >= 0 && row[field] <= 1;
}
function mdJointRow(b) {
  const j = b?.joint;
  return j?.group && j.surface && j.band && mdRateKnown(j.row) ? j : null;
}
// 1番人気の行は資料の「1番人気 距離別成績」の行（同じ出走・同じ帯・同じ数字）なので、馬柱でも馬の詳細でも重ねない
const jointSameAsFav = (b, j) => j?.group === "1番人気" && mdRateKnown(b?.fav) && b.fav.band === j.band && b.fav.surface === j.surface
  && b.fav.n === j.row?.n && b.fav.top3 === j.row?.top3;
function jointLine(b) {
  const j = mdJointRow(b);
  if (!j || jointSameAsFav(b, j)) return null;
  const fc = b.popularity_source === "forecast" ? "予想" : "";
  const other = mdRateKnown(j.other) ? `・他の距離 ${nkPct(j.other.top3)}（${j.other.n}走${j.other.n < 30 ? "・少数" : ""}）` : "";
  return el("div", { class: "meta mdjoint" + (j.row.n < 30 ? " small" : ""), text: `${fc}${j.group}×${surfShort(j.surface)}${j.band} ${nkPct(j.row.top3)}（${j.row.n}走${j.row.n < 30 ? "・少数" : ""}）${other}` });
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
  const pp = mdRateKnown(b.popularity) ? b.popularity : null, fc = b.popularity_source === "forecast", rk = popRankText(b);
  const joint = jointLine(b);
  const table = (b.tables?.popularity || []).filter((x) => x?.top3 != null);
  // 1番人気の馬は資料の「1番人気 距離別成績」（人気×距離の一番細かい行）も添える。人気別の表がない父（6頭）はこれを大きく出す。
  const fav = mdRateKnown(b.fav) ? b.fav : null;
  const favLine = fav ? el("div", { class: "meta", text: `1番人気・${fav.surface || ""}${fav.band || ""} ${pct0(fav.top3)}（${fav.n}走${fav.n < 30 ? "・少数" : ""}）` }) : null;
  let head;
  if (fav && (h.md_conditions?.favorite || jointSameAsFav(b, b.joint)) && !joint) {
    head = [el("div", { class: "mdbig" + (fc ? " provisional" : "") }, el("b", { text: pct0(fav.top3) }),
      el("span", { class: "meta", text: ` 3着内（${fc ? "予想" : ""}1番人気・${fav.surface}${fav.band}）` })),
      el("div", { class: "meta", text: `${fav.n}走${fav.n < 30 ? "（少数）" : ""}${fav.win != null ? `・勝率${pct0(fav.win)}` : ""}` })];
    if (pp) head.push(el("div", { class: "meta", text: `1番人気の全距離 ${pct0(pp.top3)}（${pp.n}走${pp.n < 30 ? "・少数" : ""}）` }));
  } else if (pp?.top3 != null) {
    // 簡易版の「5人気〜」は5番人気から最下位までをまとめた率（11/21 マイルCS 予想17番人気で13%、人気だけなら1%）。まとめた行だと書く。
    const lump = pp.group === "5人気〜" ? "・5番人気以下まとめ" : "";
    head = [el("div", { class: (joint ? "meta" : "mdbig") + (fc ? " provisional" : "") }, joint ? "全距離 " : null,
      el("b", { text: pct0(pp.top3) }), el("span", { class: "meta", text: ` 3着内（${rk ? `${rk}→` : ""}${pp.group}の行${lump}）` })),
      el("div", { class: "meta", text: `${pp.n}走${pp.n < 30 ? "（少数）" : ""}${pp.win == null ? "" : "・勝率" + pct0(pp.win)}` }), joint ? null : favLine];
  } else if (joint) {
    head = [];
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
    el("div", { class: "meta", text: `${b.name}産駒の3着内率` }),
    joint,
    ...head,
    mdRateKnown(h.md_conditions?.distance, "rate") ? el("div", { class: "meta", text: `全人気・${h.md_conditions.distance.surface}${h.md_conditions.distance.band} ${nkPct(h.md_conditions.distance.rate)}（${h.md_conditions.distance.n}走${h.md_conditions.distance.n < 30 ? "・少数" : ""}）` }) : null,
    h.md_conditions?.passages?.length ? el("div", { class: "meta", text: `本文一致 ${h.md_conditions.passages.length}件` }) : null,
    S.sort === "md_distance" && h.md_distance_trial ? el("div", { class: "meta", text: `試算 ${h.md_distance_trial.mark || "無印"} ${h.md_distance_trial.pts}点` }) : null,
    popBaseLine(h.pop_top3_base),
    ...items.filter(([k]) => b[k]?.rel_adj != null).map(([k, lab]) => {
      const r = b[k].rel_adj;
      return el("div", { class: "rel " + (r >= 1.03 ? "up" : r <= 0.97 ? "down" : "") ,
        text: `${lab(b[k])} ${r.toFixed(2)}${b[k].scoring_eligible === false ? " 参考" : ""}` });
    }));
}

/* ---------------------------------------------------------------- スマホの幅（2026-12-12） */
// ユーザー「血統エンジンのアプリモバイル使いやすくしたい全体的に」。幅640px以下は renderMobile（ネット競馬のような形）。
// ここには幅の判定と、馬名を押すと開く詳しい情報（印のボタン・母の産駒/厩舎などの行・産駒資料・詳しい情報）を置く。
const NARROW_Q = "(max-width: 640px)";
function isNarrow() {
  return typeof window !== "undefined" && typeof window.matchMedia === "function" && window.matchMedia(NARROW_Q).matches;
}
// td の中身を div に移す（馬柱の欄の作りをそのまま使う）
function cellBox(td, cls) {
  const box = el("div", { class: cls });
  if (td) box.append(...[...td.childNodes]);
  return box;
}
function mdEffectLine(h) {
  const e = h.md_effect, fa = h.form_ai;
  if (!e || !fa || e.version!==fa.version ||
      ![e.plain_pts,e.sire_delta,e.jockey_delta,fa.pts,e.rank_before,e.rank_after].every(Number.isFinite)) return null;
  const signed = x => (x>0 ? "+" : "")+x.toFixed(2);
  return el("div",{class:"md-effect"},
    el("b",{text:"MD補正での順位　"+e.rank_before+"位 → "+e.rank_after+"位"}),
    el("div",{text:"補正前 "+e.plain_pts.toFixed(2)+"点　産駒 "+signed(e.sire_delta)+"　騎手 "+signed(e.jockey_delta)+"　合計 "+fa.pts.toFixed(2)+"点"}),
    el("div",{class:"meta",text:(Number.isFinite(fa.md_est) ? "産駒の目安 "+(fa.md_est*100).toFixed(1)+"%" : "産駒の目安なし")+
      (fa.md_jockey ? "・騎手補正あり" : "・騎手補正なし")+"。各点は出走馬平均との差で、他馬の補正でも動きます。人気別の表は点に加えていません。"}));
}
function mobileDetail(h, ctx) {
  const body = el("div", { class: "m-body" });
  body.append(el("div", { class: "m-yours" }, el("span", { class: "m-lab", text: "あなたの印" }), markPicker(h)));
  body.append(el("div", { class: "m-info" },
    siblingLine(h), sexLine(h), trainerLine(h),
    el("div", { class: "meta", text: [h.sexage, h.kinryo, h.jockey, h.trainer].filter(Boolean).join("　") }),
    el("div", { class: "meta", text: [h.kyakushitsu ? `脚質${h.kyakushitsu}` : "", h.interval || "",
      Number.isFinite(h.today_weight) && h.today_weight > 0 ? `当日${h.today_weight}kg(${h.today_weight_diff > 0 ? "+" : ""}${h.today_weight_diff ?? "?"})` : "当日馬体重：未取得"].filter(Boolean).join("　") }),
    marketTag(h),
    el("div", { class: "badges" }, badges(h))));
  body.append(el("div", { class: "m-sec", text: "産駒資料" }), cellBox(mdCell(h), "m-md"));
  const effect = mdEffectLine(h);
  if (effect) body.append(effect);
  const more = el("div", { class: "m-more" });
  const label = () => (more.querySelector && more.querySelector(".det") ? "詳しい情報を閉じる" : "詳しい情報（取得元・血統表・成績）");
  const btn = el("button", { class: "btn", type: "button", text: label(), onclick: () => { toggle(more, h, ctx); btn.textContent = label(); } });
  body.append(el("div", { class: "bar" }, btn), more);
  return body;
}

function paperTable(hs, ctx) {
  const fm = S.data ? forecastMarks(S.data) : new Map();
  const author = (S.data && latestForecast(S.data)?.author) || "Claude";
  const pop = new Map(kbMarket(runnersOf({horses: hs})).map((h, i) => [h.umaban, i + 1]));
  const head = el("tr", {}, ["枠番", author, "血統", "市場", "馬名・血統・騎手", "オッズ", "産駒資料", "前走", "2走前", "3走前", "4走前", "5走前"]
    .map((t, k) => el("th", { class: k >= 1 && k <= 3 ? "mk-h" : "", text: t })));
  const body = el("tbody");
  for (const h of hs) {
    const mark = (m) => el("td", { class: "mkc" + (m === "◎" ? " hon" : "") + (m === "消" ? " x" : ""), text: m || "" });
    const nk = pop.get(h.umaban) || null;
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

function opponentSection(h) {
  if (!h.opponent_meetings?.length) return null;
  const box=el("details",{class:"knowledge"},el("summary",{text:"今回の出走馬に先着した近走　"+h.opponent_meetings.length+"戦"}));
  const dates=new Set();
  for (const race of h.opponent_meetings) {
    box.append(el("b",{text:race.date+"　"+race.race_name+"　"+h.name+" "+race.finish+"着"}));
    for (const other of race.behind) {
      const power=other.strength;
      if (power) dates.add(power.through);
      const label=power ? "　力 "+(power.relative>0?"+":"")+power.relative.toFixed(1) : "";
      box.append(el("p",{class:"meta",text:other.finish+"着　"+other.name+label}));
    }
  }
  box.append(el("p",{class:"meta",text:"双方の中央近5走で確認できた平地の対戦のみ。新潟・同着は除き、追加の加点はありません。"+
    (dates.size ? "力は"+[...dates].sort().join("・")+"までの成績による今回の出走馬平均との差です。" : "")}));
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

  const follow=opponentDetail(h);
  if (follow) det.append(follow);
  const opponents=opponentSection(h);
  if (opponents) det.append(opponents);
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
  const effect = mdEffectLine(h);
  if (effect) left.append(effect);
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
// スマホの見出し：収支・過去の結果・答え合わせ・一覧を更新は「メニュー」にまとめ、見出しは日付の1行だけにする（2026-12-12
// ユーザー「ひとつの画面に詰め込みすぎだと思う切り替えたりしてもいいから」）。押すと見出しの下に並び、選ぶと閉じて元のボタンを押す。
$("#menu")?.addEventListener("click", () => {
  const p = $("#hmenu"), b = $("#menu");
  if (!p) return;
  const open = !!p.hidden;
  if (open) p.replaceChildren(...[["pnl", "収支"], ["past", "過去の結果"], ["score", "答え合わせ"], ["refresh-races", "一覧を更新"]].map(([id, n]) =>
    el("button", { class: "btn", type: "button", text: n, onclick: () => { p.hidden = true; b.setAttribute("aria-expanded", "false"); $("#" + id)?.click(); } })));
  p.hidden = !open;
  b.setAttribute("aria-expanded", String(open));
});
if (typeof window !== "undefined" && window.addEventListener) {
  let width = window.innerWidth;
  window.addEventListener("resize", () => {
    stickyVars();
    if (width !== window.innerWidth) centerRaceTab($("#venues"));
    width = window.innerWidth;
  });
}
// スマホの幅とそれ以外をまたいだら、馬柱（リスト／表）とレースのタブを描き直す（2026-12-12）
if (typeof window !== "undefined" && typeof window.matchMedia === "function") {
  const mq = window.matchMedia(NARROW_Q);
  const onNarrow = () => { if (shownDay) renderDays(shownDay); renderTabs(); if (S.view === "race" && S.data) render(); };
  if (typeof mq.addEventListener === "function") mq.addEventListener("change", onNarrow);
}
loadRaces();
