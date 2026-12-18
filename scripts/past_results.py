#!/usr/bin/env python3
"""過去のレース結果を、保存済みのJRA公式と結果ページから読む。通信しない。

2026-11-09 ユーザー「過去のレース結果も見れるようにして データある分でいいから」。
開催日の一覧（画面）は次の開催だけのまま（11/2 の決定）。過去の日は別の画面「過去の結果」で見る。

- 日付・競馬場・レース番号は公式を優先し、無いときは結果ページの <title> から取る。
  レース一覧のページが無い日（2021年など）の結果も出せる。
- 速報（発走10分ほどの上位5頭だけ・ぼかし入り）のページは「速報のまま」と出す。取り直しはしない
  （netkeiba の取りすぎを避ける。当日のレースはレースの画面が取り直す）。
- その日の買い方の記録（本線＝selection-r4〜r5・MD＋エンジン＝md-v2。11/7〜）があれば、発走前の最後の判定と的中を添える。
"""
import glob
import html
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk
import fetch_result
import jra_progress
import pnl
from race_fields import result_status

BASE = os.path.expanduser("~/keiba")
CACHE = os.path.join(BASE, "data", "cache")
INDEX = os.path.join(CACHE, "past_results_index.json")
LEDGERS = (("本線", os.path.join(BASE, "debug", "2026-11-06", "selection", "ledger")),
           ("MD＋エンジン", os.path.join(BASE, "debug", "2026-11-07", "md-engine", "ledger")))
VENUE_ORDER = ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"]   # 画面（app.js）と同じ並び
RENAME = {"3連複": "三連複", "3連単": "三連単"}
PAY_ORDER = ["単勝", "複勝", "枠連", "馬連", "ワイド", "馬単", "三連複", "三連単"]
GRADE = {"1": "GI", "2": "GII", "3": "GIII", "4": "JpnI", "5": "OP", "15": "L",
         "16": "3勝", "17": "2勝", "18": "1勝", "19": "1勝"}
TITLE = re.compile(r"<title>\s*(.*?)\s*結果・払戻\s*\|\s*(\d{4})年(\d{1,2})月(\d{1,2})日\s*(\S+?)(\d{1,2})R", re.S)
NAME = re.compile(r"result_(\d{12})\.html$")


def _head(path):
    """<title> の行だけを読む（ページ全体は数十KB）。"""
    with open(path, "rb") as f:
        return f.read(6000).decode("utf-8", "replace")


def _entry(path):
    m = TITLE.search(_head(path))
    if not m:
        return None
    name, y, mo, d, venue, r = m.groups()
    return {"date": "%s-%02d-%02d" % (y, int(mo), int(d)), "venue": venue, "R": int(r),
            "name": nk.strip(name)}


def build_index():
    """race_id → 日付・競馬場・番号。ファイルの更新時刻と大きさが同じものは読み直さない。"""
    try:
        old = json.loads(Path(INDEX).read_bytes())
    except (OSError, ValueError):
        old = {}
    idx, changed = {}, False
    for path in glob.glob(os.path.join(CACHE, "result_*.html")):
        m = NAME.search(path)
        if not m:
            continue                                  # result_sp_* などは別の形
        rid, st = m.group(1), os.stat(path)
        stamp = "%d:%d" % (int(st.st_mtime), st.st_size)
        prev = old.get(rid)
        if prev and prev.get("stamp") == stamp:
            idx[rid] = prev
            continue
        e = _entry(path)
        changed = True
        if e:
            idx[rid] = dict(e, stamp=stamp)
    if changed or set(idx) != set(old):
        tmp = Path(f"{INDEX}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(idx, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, INDEX)
    return idx


def _venue_rank(v):
    return VENUE_ORDER.index(v) if v in VENUE_ORDER else len(VENUE_ORDER)


def _sources(day=None):
    """HTML索引とは別に公式を照合。速報ページがあっても1レースは1回だけ。"""
    pages = build_index()
    root = Path(CACHE).parent / "jra"
    dates = {day} if day else {p.stem for folder in (root, jra_progress.verified_dir(root))
                              for p in folder.glob("????-??-??.json") if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem)}
    out = {rid: (e, None, True) for rid, e in pages.items() if not day or e["date"] == day}
    for date in sorted(dates):
        for rid, race in jra_progress.read_day(date, root=root).items():
            if (not isinstance(rid, str) or not re.fullmatch(r"\d{12}", rid)
                    or not race.get("venue") or not race.get("R") or not race.get("runners")
                    or not isinstance(race.get("payout"), dict) or not race["payout"]
                    or race.get("final") is False):
                continue
            e = {"date": date, "venue": race["venue"], "R": race["R"], "name": race.get("name") or ""}
            page = pages.get(rid)
            same = page is not None and all(page.get(k) == e[k] for k in ("date", "venue", "R"))
            out[rid] = e, race, same
    return out


def days():
    """結果がある日の一覧（新しい順）。"""
    by = {}
    for e, _, _ in _sources().values():
        x = by.setdefault(e["date"], {"date": e["date"], "n": 0, "venues": {}})
        x["n"] += 1
        x["venues"][e["venue"]] = x["venues"].get(e["venue"], 0) + 1
    out = []
    for d in sorted(by, reverse=True):
        x = by[d]
        out.append({"date": d, "n": x["n"],
                    "venues": [{"venue": v, "n": n} for v, n in sorted(x["venues"].items(), key=lambda kv: _venue_rank(kv[0]))]})
    return out


def _text(block):
    t = html.unescape(re.sub(r"<[^>]+>", " ", re.sub(r"<!--.*?-->", " ", block or "", flags=re.S)))
    return re.sub(r"\s+", " ", t.replace("-->", " ")).strip()


def _meta(race_id):
    """見出し：レース名・格・コース・馬場・条件・頭数。"""
    s = Path(CACHE, "result_%s.html" % race_id).read_text(encoding="utf-8", errors="replace")
    name = re.search(r'<h1 class="RaceName">(.*?)</h1>', s, re.S)
    grade = re.search(r"Icon_GradeType(\d+)", name.group(1)) if name else None
    d1 = re.search(r'<div class="RaceData01">(.*?)</div>', s, re.S)
    d2 = re.search(r'<div class="RaceData02">(.*?)</div>', s, re.S)
    p1 = [x.strip() for x in _text(d1.group(1) if d1 else "").split("/") if x.strip()]
    t2 = _text(d2.group(1) if d2 else "")
    field = re.search(r"(\d+)頭", t2)
    post = next((x.replace("発走", "") for x in p1 if x.endswith("発走")), "")
    course = next((x for x in p1 if re.match(r"(芝|ダ|障)", x)), "")
    # 天候はアイコンの aria-label、馬場は「稍」「不」の1文字で Item03/Item04 に入る（障害は芝とダートの2つ）。
    raw1 = d1.group(1) if d1 else ""
    w = re.search(r'Icon_Weather[^"]*"[^>]*aria-label="([^"]+)"', raw1)
    weather = w.group(1) if w else next((x.replace("天候:", "") for x in p1 if x.startswith("天候:")), "")
    full = {"良": "良", "稍": "稍重", "稍重": "稍重", "重": "重", "不": "不良", "不良": "不良"}
    babas = [full[v] for v in (_text(x) for x in re.findall(r'<span class="Item0[3-5]">(.*?)</span>', raw1, re.S)) if v in full]
    babas += [full[x.replace("馬場:", "")] for x in p1 if x.replace("馬場:", "") in full and not babas]
    surf = re.findall(r"(芝|ダート)", course) if course.startswith("障") else []
    if len(babas) == 2 and len(surf) == 2:
        baba = "・".join("%s%s" % ("芝" if a == "芝" else "ダ", b) for a, b in zip(surf, babas))
    else:
        baba = babas[0] if babas else ""
    cond = re.sub(r"\s*本賞金.*$", "", re.sub(r"^\d+回\s*\S+\s*\d+日目\s*", "", t2)).strip()
    # 馬ごとの通過順の欄はページ側が空のことが多い（2026-11 実測）。下のコーナー通過順位の表を使う。
    corners = []
    ct = re.search(r'<table[^>]*class="[^"]*Corner_Num[^"]*"[^>]*>(.*?)</table>', s, re.S)
    for th, td in re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", ct.group(1) if ct else "", re.S):
        if _text(td):
            corners.append({"corner": _text(th).replace(" ", ""), "order": _text(td).replace(" ", "")})
    return {"corners": corners, "name": _text(name.group(1)) if name else "", "grade": GRADE.get(grade.group(1), "") if grade else "",
            "post": post, "course": course, "baba": baba, "weather": weather,
            "cond": re.sub(r"\s*\d+頭$", "", cond).strip(), "n_field": int(field.group(1)) if field else None}


def _ledger(date):
    """その日の買い方の記録。レースごとに発走前の最後の判定（final）だけ。"""
    out = {}
    for label, folder in LEDGERS:
        path = os.path.join(folder, date.replace("-", "") + ".jsonl")
        if not os.path.exists(path):
            continue
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not r.get("final") or not r.get("race_id"):
                continue
            out.setdefault(r["race_id"], {})[label] = r
    return out


def _official(race, page, meta):
    """JRAの着順を正とする。確定HTMLの詳細は馬番・馬ID・着順の照合が取れた時だけ使う。"""
    rows = []
    for h in race["runners"]:
        weight = str(h.get("weight") or "")
        if weight and h.get("weight_diff") is not None:
            weight += "(%+d)" % h["weight_diff"]
        rows.append(dict(chakujun=str(h.get("finish_raw") or h.get("finish") or ""),
                         waku=str(h.get("waku") or ""), umaban=str(h["umaban"]),
                         horse_id=h.get("horse_id"), name=h.get("name") or "",
                         sexage=(h.get("sex") or "") + str(h.get("age") or ""),
                         kinryo=str(h.get("kinryo") or ""), jockey=h.get("jockey") or "",
                         ninki=str(h.get("pop") or ""), weight=weight,
                         time="", last3f="", passage="", odds=""))

    def identity(x):
        place = x["chakujun"]
        status = result_status(place)
        return x["umaban"], x["horse_id"], place if status == "finished" else status

    extras = {identity(x): x for x in page.get("rows") or []}
    if (not page.get("provisional") and len(extras) == len(rows) and
            all(x["horse_id"] and identity(x) in extras for x in rows)):
        for x in rows:
            other = extras[identity(x)]
            for key in x:
                if not x[key]:
                    x[key] = other.get(key) or ""
    else:
        meta = {}
    surface = {"ダート": "ダ", "障害": "障"}.get(race.get("surface"), race.get("surface") or "")
    distance = str(race["distance"]) + "m" if race.get("distance") else ""
    course = (surface + distance + " " + (race.get("turn") or "")).strip()
    meta = dict(meta, name=race.get("name") or meta.get("name") or race.get("class") or "",
                grade=race.get("grade") or meta.get("grade") or "", n_field=len(rows),
                post=str(race["start"]).zfill(5) if race.get("start") else meta.get("post", ""),
                course=meta.get("course") or course, baba=(meta.get("baba") if surface == "障" else "")
                or race.get("going") or meta.get("baba") or "", weather=race.get("weather") or meta.get("weather") or "",
                corners=meta.get("corners") or [], cond=meta.get("cond") or race.get("category") or "")
    popularity = {RENAME.get(k, k): [str(x["pop"]) + "人気" if isinstance(x, dict) and x.get("pop") else "" for x in records or []]
                  for k, records in race["payout"].items()}
    return meta, rows, pnl.jra_result(race), popularity


def _from_page(page, meta):
    rows = page["rows"]
    raw = {RENAME.get(k, k): v for k, v in page.get("payout", {}).items()}
    final = not page.get("provisional")
    paid = {k: pnl.cached_payout_rows(k, p, rows) for k, p in raw.items()} if final else {}
    result = dict(source="結果ページ", final=final, payout=paid,
                  void={x["umaban"] for x in rows if result_status(x["chakujun"]) == "void"})
    return meta, rows, result, {k: v.get("ninki") or [] for k, v in raw.items()}


def _payouts(result, popularity, rows):
    """明細と旧判定で同じ払戻を使用。同着の的中組が欠けた券種は丸ごと保留。"""
    first = [x["umaban"] for x in rows if x["chakujun"] == "1"]
    second = first if len(first) > 1 else [x["umaban"] for x in rows if x["chakujun"] == "2"]
    pairs = {(a, b) for a in first for b in second if a != b}
    out = []
    for kind in PAY_ORDER:
        paid = result["payout"].get(kind) or []
        if not paid:
            continue
        valid = all(len(nums) == pnl.SIZE[kind] and type(yen) is int and yen > 0
                    and all(re.fullmatch(r"[1-9]|1[0-8]", n) for n in nums) for nums, yen in paid)
        if kind in ("馬単", "馬連"):
            key = tuple if kind == "馬単" else frozenset
            expected = {key(p) for p in pairs}
            valid = valid and len(paid) == len(expected) and {key(p) for p, _ in paid} == expected
        if not valid:
            del result["payout"][kind]
            continue
        out.append(dict(kind=kind, result=[n for nums, _ in paid for n in nums],
                        payout=[f"{yen:,}円" for _, yen in paid], ninki=popularity.get(kind, [])))
    return out


def _plan(rec, result):
    sel = rec.get("selection") or {}
    bets = (sel.get("bets") or []) + (sel.get("also") or [])
    judged = []
    for b in bets:
        kind, nums = b.get("type"), [str(x) for x in b.get("umaban") or []]
        if kind not in ("馬連", "馬単") or len(nums) != 2:
            continue
        ticket = pnl.judge(kind, nums, 1, result)
        status = ticket["status"]
        judged.append(dict(type=kind, umaban=nums, status=status,
                           hit={"hit": True, "miss": False}.get(status),
                           yen=ticket["payout"] if status == "hit" else None))
    return {"label": sel.get("label") or sel.get("kind") or "", "kind": sel.get("kind") or "",
            "decided_at": rec.get("decided_at") or "",
            "marks": [m for m in rec.get("marks") or [] if m and m[0] != "消"],
            "bets": judged}


def results(date):
    """date='2026-11-08' か '20261108' → その日の全レースの着順・払戻（保存済みの分だけ）。"""
    d = re.sub(r"\D", "", date or "")
    if not re.fullmatch(r"\d{8}", d):
        return {"error": "invalid_date", "reason": "日付は YYYYMMDD"}
    day = "%s-%s-%s" % (d[:4], d[4:6], d[6:])
    plans = _ledger(day)
    races = []
    for rid, (e, official, has_page) in _sources(day).items():
        page, meta = {}, {}
        if has_page:
            try:
                meta = _meta(rid)
                page = fetch_result.result(rid)
            except (OSError, ValueError) as err:
                if not official:
                    races.append(dict(e, race_id=rid, error=str(err)))
                    continue
        if official:
            meta, rows, result, popularity = _official(official, page, meta)
        else:
            meta, rows, result, popularity = _from_page(page, meta)
        payout = _payouts(result, popularity, rows)
        order = lambda x: (int(x["chakujun"]) if str(x["chakujun"]).isdigit() else 99, int(x["umaban"] or 99))
        rows.sort(key=order)
        races.append(dict(meta, race_id=rid, venue=e["venue"], R=e["R"], name=meta["name"] or e["name"],
                          final=result["final"], source=result["source"], rows=rows, payout=payout,
                          plans=[dict(_plan(p, result), system=label)
                                 for label, p in (plans.get(rid) or {}).items()]))
    races.sort(key=lambda x: (_venue_rank(x["venue"]), x["venue"], x["R"]))
    return {"date": day, "races": races,
            "note": "保存済みのJRA公式を優先し、結果ページで補足します。速報は払戻・判定を保留します。買い方の判定は発走前の記録で、実際の購入は「収支」で確認できます。"}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "days":
        print(json.dumps(days(), ensure_ascii=False, indent=1)[:3000])
    else:
        print(json.dumps(results(sys.argv[1] if len(sys.argv) > 1 else ""), ensure_ascii=False, indent=1)[:4000])
