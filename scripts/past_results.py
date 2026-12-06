#!/usr/bin/env python3
"""過去のレース結果を、保存済みの結果ページ（data/cache/result_<race_id>.html）だけから読む。通信しない。

2026-11-09 ユーザー「過去のレース結果も見れるようにして データある分でいいから」。
開催日の一覧（画面）は次の開催だけのまま（11/2 の決定）。過去の日は別の画面「過去の結果」で見る。

- 日付・競馬場・レース番号は結果ページの <title>（「… | 2026年11月8日 京都11R …」）から取る。
  レース一覧のページが無い日（2021年など）の結果も出せる。
- 速報（発走10分ほどの上位5頭だけ・ぼかし入り）のページは「速報のまま」と出す。取り直しはしない
  （netkeiba の取りすぎを避ける。当日のレースはレースの画面が取り直す）。
- その日の買い方の記録（本線＝selection-r4〜r5・MD＋エンジン＝md-v2。11/7〜）があれば、発走前の最後の判定と的中を添える。
"""
import glob
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk
import fetch_result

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
        old = json.load(open(INDEX, encoding="utf-8"))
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
        tmp = INDEX + ".tmp"
        json.dump(idx, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, INDEX)
    return idx


def _venue_rank(v):
    return VENUE_ORDER.index(v) if v in VENUE_ORDER else len(VENUE_ORDER)


def days():
    """結果がある日の一覧（新しい順）。"""
    by = {}
    for rid, e in build_index().items():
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
    s = open(os.path.join(CACHE, "result_%s.html" % race_id), "rb").read().decode("utf-8", "replace")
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
        for line in open(path, encoding="utf-8"):
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if not r.get("final") or not r.get("race_id"):
                continue
            out.setdefault(r["race_id"], {})[label] = r
    return out


def _yen(v):
    try:
        return int(re.sub(r"[^\d]", "", v))
    except ValueError:
        return None


def _payout_sets(payout, kind, size):
    """払戻の組ごとに（馬番の組, 円）。同着で組が複数のときも分ける。"""
    p = payout.get(kind) or {}
    nums, yen = p.get("result") or [], p.get("payout") or []
    return [(nums[i * size:i * size + size], _yen(yen[i]) if i < len(yen) else None) for i in range(len(nums) // size)]


def _judge(bets, payout):
    """買い目ごとの的中。払戻表の組と照合する（同着も払戻表どおり）。"""
    out = []
    for b in bets or []:
        kind, um = b.get("type"), [str(x) for x in b.get("umaban") or []]
        if kind not in ("馬連", "馬単") or len(um) != 2:
            continue
        sets = _payout_sets(payout, kind, 2)
        win = next((y for nums, y in sets if (sorted(nums) == sorted(um) if kind == "馬連" else nums == um)), None)
        out.append({"type": kind, "umaban": um, "hit": win is not None, "yen": win})
    return out


def _plan(rec, payout, final):
    sel = rec.get("selection") or {}
    bets = (sel.get("bets") or []) + (sel.get("also") or [])
    judged = _judge(bets, payout) if final else []
    return {"label": sel.get("label") or sel.get("kind") or "", "kind": sel.get("kind") or "",
            "decided_at": rec.get("decided_at") or "",
            "marks": [m for m in rec.get("marks") or [] if m and m[0] != "消"],
            "bets": judged if final else [{"type": b.get("type"), "umaban": b.get("umaban"), "hit": None, "yen": None} for b in bets]}


def results(date):
    """date='2026-11-08' か '20261108' → その日の全レースの着順・払戻（保存済みの分だけ）。"""
    d = re.sub(r"\D", "", date or "")
    if not re.fullmatch(r"\d{8}", d):
        return {"error": "invalid_date", "reason": "日付は YYYYMMDD"}
    day = "%s-%s-%s" % (d[:4], d[4:6], d[6:])
    idx = build_index()
    plans = _ledger(day)
    races = []
    for rid, e in idx.items():
        if e["date"] != day:
            continue
        try:
            r = fetch_result.result(rid)               # 保存済みのページを読むだけ（force=False）
            meta = _meta(rid)
        except (OSError, ValueError) as err:
            races.append({"race_id": rid, "venue": e["venue"], "R": e["R"], "name": e["name"], "error": str(err)})
            continue
        payout = {RENAME.get(k, k): v for k, v in (r.get("payout") or {}).items()}
        final = not r.get("provisional")
        rows = [{k: x.get(k) for k in ("chakujun", "waku", "umaban", "name", "horse_id", "sexage", "kinryo",
                                       "jockey", "time", "passage", "last3f", "ninki", "odds", "weight")}
                for x in r.get("rows") or []]
        order = lambda x: (int(x["chakujun"]) if str(x["chakujun"]).isdigit() else 99, int(x["umaban"] or 99))
        rows.sort(key=order)
        races.append(dict(meta, race_id=rid, venue=e["venue"], R=e["R"], name=meta["name"] or e["name"],
                          final=final, rows=rows,
                          payout=[dict(kind=k, **payout[k]) for k in PAY_ORDER if k in payout],
                          plans=[dict(_plan(p, payout, final), system=label)
                                 for label, p in (plans.get(rid) or {}).items()]))
    races.sort(key=lambda x: (_venue_rank(x["venue"]), x["venue"], x["R"]))
    return {"date": day, "races": races,
            "note": "保存済みの結果ページから表示（通信なし）。速報のまま保存されているレースは着順が上位だけです。"}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "days":
        print(json.dumps(days(), ensure_ascii=False, indent=1)[:3000])
    else:
        print(json.dumps(results(sys.argv[1] if len(sys.argv) > 1 else ""), ensure_ascii=False, indent=1)[:4000])
