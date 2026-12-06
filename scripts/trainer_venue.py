#!/usr/bin/env python3
"""厩舎（調教師）の競馬場別の成績（2026-11-28 ユーザー「予想には厩舎の競馬場別の勝ち数・勝率とかも含みたい」）。表示だけ。

材料（通信しない）：
  1. 保存済みの netkeiba のレース結果ページ data/cache/result_<race_id>.html（着順・単勝人気・調教師のID・略称・美浦/栗東・馬ID）
  2. JRA 公式の結果 data/jra/<日付>.json（着順・人気・調教師の正式名・馬ID）。netkeiba の結果ページがない日（2026年6月以降に多い）を埋める
同じレースは netkeiba を使う。調教師は**正式名（空白なし）**でそろえる：netkeiba の ID → 正式名は、両方にあるレースで
同じ馬（race_id＋馬ID）の調教師を突き合わせて多数決。出馬表の略称（「友道」「伊藤圭」）→ 正式名も、出馬表（races/）と
JRA 公式を同じ馬で突き合わせて決める（騎手名と同じやり方、jockey_names.py）。
障害・取消・除外は数えない（中止は着外）。期間は MIN_DATE から。

  python3 scripts/trainer_venue.py build              → data/trainer_venue.json
  python3 scripts/trainer_venue.py show 栗東 友道 東京 芝

見込み：同じ材料の「単勝人気の順位×頭数」の勝率・3着内率。実際÷見込みが1より上なら、人気から思うより勝っている。
点・印・買い目には使わない（2026-09-13 に厩舎評価の点は外した。人気以上の情報かは確かめていない）。
"""
import collections
import glob
import html
import json
import os
import re
import sys

BASE = os.path.expanduser("~/keiba")
OUT = os.path.join(BASE, "data", "trainer_venue.json")
VENUES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京", "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
MIN_DATE = "2024-11-01"   # 直近2年（数枚だけ混じる古い結果ページは数えない）
_DB = None


def _txt(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


def _full(s):
    return re.sub(r"\s+", "", str(s or ""))


def parse(path):
    """netkeiba の結果ページ1枚 → {race_id, date, venue, surface, runners:[{fin, ninki, tid, short, belong, horse_id}]}。障害・読めないものは None"""
    rid = re.search(r"result_(\d{12})\.html$", path)
    if not rid:
        return None
    rid = rid.group(1)
    s = open(path, "rb").read().decode("utf-8", "replace")
    t = re.search(r"<title>[^<]*?(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    d1 = re.search(r'class="RaceData01">(.*?)</div>', s, re.S)
    if not t or not d1:
        return None
    sm = re.search(r"(芝|ダ|障)\s*\d+m", _txt(d1.group(1)))
    if not sm or sm.group(1) == "障":
        return None
    runners = []
    for row in re.findall(r'<tr[^>]*class="[^"]*HorseList[^"]*"[^>]*>(.*?)</tr>', s, re.S):
        rank = re.search(r'<div class="Rank">\s*([^<\s]+)\s*</div>', row) or re.search(r'class="Result_Num"[^>]*>(.*?)</td>', row, re.S)
        tr = re.search(r'trainer/result/recent/(\d+)/"[^>]*title="([^"]*)"', row)
        bel = re.search(r'<td class="Trainer">\s*<span class="Label\d+">([^<]+)</span>', row)
        nk = re.search(r'<span class="OddsPeople">\s*(\d+)\s*</span>', row)
        hid = re.search(r'/horse/(\w{10})', row)
        if not rank or not tr:
            continue
        r = _txt(rank.group(1))
        if r.isdigit():
            fin = int(r)
        elif "中" in r:
            fin = 99
        else:
            continue          # 取消・除外
        runners.append({"fin": fin, "ninki": int(nk.group(1)) if nk else None, "tid": tr.group(1),
                        "short": html.unescape(tr.group(2)).strip(), "belong": bel.group(1).strip() if bel else "",
                        "horse_id": hid.group(1) if hid else None})
    if len(runners) < 2:
        return None
    return {"race_id": rid, "date": "%s-%02d-%02d" % (t.group(1), int(t.group(2)), int(t.group(3))),
            "venue": VENUES.get(rid[4:6]), "surface": "芝" if sm.group(1) == "芝" else "ダート", "runners": runners}


def jra_races(base=BASE):
    out = {}
    for f in sorted(glob.glob(os.path.join(base, "data", "jra", "2*.json"))):
        for r in json.load(open(f, encoding="utf-8")):
            if r.get("surface") not in ("芝", "ダート") or r.get("date", "") < MIN_DATE:
                continue
            runners = []
            for x in r.get("runners") or []:
                raw = str(x.get("finish_raw") or "")
                fin = x["finish"] if isinstance(x.get("finish"), int) else 99 if "中止" in raw else None
                if fin is None or not x.get("trainer"):
                    continue
                runners.append({"fin": fin, "ninki": x.get("pop"), "full": _full(x["trainer"]), "horse_id": str(x.get("horse_id") or "")})
            if len(runners) >= 2:
                out[str(r["race_id"])] = {"race_id": str(r["race_id"]), "date": r["date"], "venue": r.get("venue"),
                                          "surface": r["surface"], "runners": runners}
    return out


def bucket(n):
    return 0 if n <= 8 else 1 if n <= 12 else 2 if n <= 16 else 3


def build(base=BASE, out=OUT):
    nk = {r["race_id"]: r for r in (parse(p) for p in sorted(glob.glob(os.path.join(base, "data", "cache", "result_[0-9]*.html"))))
          if r and r["venue"] and r["date"] >= MIN_DATE}
    jra = jra_races(base)
    # netkeiba の調教師ID → 正式名（両方にあるレースの同じ馬で多数決）
    votes = collections.defaultdict(collections.Counter)
    for rid in set(nk) & set(jra):
        full = {x["horse_id"]: x["full"] for x in jra[rid]["runners"]}
        for x in nk[rid]["runners"]:
            if full.get(x["horse_id"]):
                votes[x["tid"]][full[x["horse_id"]]] += 1
    tid_full = {t: c.most_common(1)[0][0] for t, c in votes.items()}
    races = list(nk.values()) + [r for rid, r in jra.items() if rid not in nk]
    # 見込み（人気の順位×頭数の勝率・3着内率）
    cell = collections.defaultdict(lambda: [0, 0, 0])
    for r in races:
        n = len(r["runners"])
        for x in r["runners"]:
            if x.get("ninki"):
                c = cell[(min(x["ninki"], 18), bucket(n))]
                c[0] += 1; c[1] += x["fin"] == 1; c[2] += x["fin"] <= 3
    base_rate = {k: (v[1] / v[0], v[2] / v[0]) for k, v in cell.items() if v[0] >= 30}
    agg = collections.defaultdict(lambda: collections.defaultdict(lambda: [0, 0, 0, 0, 0.0, 0.0]))
    info = collections.defaultdict(dict)
    for r in races:
        n = len(r["runners"])
        for x in r["runners"]:
            key = x.get("full") or tid_full.get(x.get("tid")) or "id:%s" % x.get("tid")
            if x.get("tid"):
                info[key].setdefault("ids", set()).add(x["tid"])
                info[key]["belong"], info[key]["short"] = x["belong"], x["short"]
            e = base_rate.get((min(x.get("ninki") or 18, 18), bucket(n)))
            for k in ("全場", r["venue"], "%s%s" % (r["venue"], r["surface"])):
                a = agg[key][k]
                a[0] += 1
                if x["fin"] <= 3:
                    a[x["fin"]] += 1
                if e:
                    a[4] += e[0]; a[5] += e[1]
    trainers = {}
    for key, d in agg.items():
        trainers[key] = {"belong": info[key].get("belong", ""), "short": info[key].get("short", ""),
                         "ids": sorted(info[key].get("ids", ())),
                         "stats": {k: {"n": a[0], "w": a[1], "p2": a[2], "p3": a[3], "exp_w": round(a[4], 2), "exp_top3": round(a[5], 2)}
                                   for k, a in d.items()}}
    # 出馬表の略称 → 正式名（出馬表×JRA公式を同じ馬で突き合わせ）
    official = {}
    for r in jra.values():
        for x in r["runners"]:
            official[(r["race_id"], x["horse_id"])] = x["full"]
    card = collections.defaultdict(collections.Counter)
    for f in sorted(glob.glob(os.path.join(base, "races", "*", "*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for h in d.get("horses") or []:
            full = official.get((str(d.get("race_id") or ""), str(h.get("horse_id") or "")))
            if full and h.get("trainer"):
                card["%s|%s" % (h.get("belong", ""), h["trainer"].strip())][full] += 1
    for key, t in trainers.items():          # netkeiba の略称でも引けるように（出馬表の略称は netkeiba と同じ書き方）
        if t["short"] and not key.startswith("id:"):
            card["%s|%s" % (t["belong"], t["short"])][key] += 0
    card_map = {k: c.most_common(1)[0][0] for k, c in card.items() if len(c) == 1 or c.most_common(2)[0][1] > c.most_common(2)[1][1]}
    dates = sorted(r["date"] for r in races)
    data = {"version": "trainer-venue-v2", "what": "厩舎（調教師）の競馬場別・路面別の成績。netkeiba の結果ページと JRA 公式の結果から。障害・取消・除外は数えない",
            "races": len(races), "races_netkeiba": len(nk), "races_jra_only": len(races) - len(nk),
            "period": [dates[0], dates[-1]] if dates else None, "trainers": trainers, "card": card_map,
            "card_conflicts": {k: dict(c) for k, c in card.items() if len(c) > 1}}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
        fh.write("\n")
    return data


def _load():
    global _DB
    if _DB is None:
        try:
            _DB = json.load(open(OUT, encoding="utf-8"))
        except (OSError, ValueError):
            _DB = {"trainers": {}, "card": {}}
    return _DB


def _row(a):
    if not a or not a["n"]:
        return None
    top3 = a["w"] + a["p2"] + a["p3"]
    return {"n": a["n"], "w": a["w"], "p2": a["p2"], "p3": a["p3"], "win_rate": round(a["w"] / a["n"], 4),
            "top3_rate": round(top3 / a["n"], 4),
            "win_vs_exp": round(a["w"] / a["exp_w"], 2) if a.get("exp_w") else None,
            "top3_vs_exp": round(top3 / a["exp_top3"], 2) if a.get("exp_top3") else None}


def resolve(belong, short):
    """出馬表の所属（美浦/栗東）と略称 → 正式名。決まらなければ None"""
    db = _load()
    return db.get("card", {}).get("%s|%s" % ((belong or "").strip(), (short or "").strip()))


def lookup(belong, short, venue=None, surface=None):
    """出馬表の所属と略称 → {name, here（今日の場）, here_surface（今日の場×路面）, all, venues, period}。決まらなければ None"""
    db = _load()
    full = resolve(belong, short)
    t = db["trainers"].get(full) if full else None
    if not t:
        return None
    st = t["stats"]
    surf = "ダート" if surface in ("ダ", "ダート") else surface
    return {"name": full, "short": "%s %s" % ((belong or "").strip(), (short or "").strip()), "period": db.get("period"),
            "venue": venue, "surface": surf,
            "here": _row(st.get(venue)) if venue else None,
            "here_surface": _row(st.get("%s%s" % (venue, surf))) if venue and surf in ("芝", "ダート") else None,
            "all": _row(st.get("全場")),
            "venues": {v: _row(st[v]) for v in ("東京", "中山", "京都", "阪神", "中京", "新潟", "福島", "小倉", "札幌", "函館") if st.get(v)}}


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        d = build()
        print(json.dumps({k: d[k] for k in ("races", "races_netkeiba", "races_jra_only", "period")} |
                         {"trainers": len(d["trainers"]), "card": len(d["card"]), "card_conflicts": d["card_conflicts"]}, ensure_ascii=False))
    elif len(sys.argv) > 3 and sys.argv[1] == "show":
        print(json.dumps(lookup(sys.argv[2], sys.argv[3], *(sys.argv[4:6])), ensure_ascii=False, indent=1))
