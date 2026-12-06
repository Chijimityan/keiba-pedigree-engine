#!/usr/bin/env python3
"""単勝人気の順位×頭数ごとの3着内率（父を問わない）の表を作る・引く（2026-11-20 Claude）。

ユーザー「ダッシュボードの表記の人気問わずは本当にいいのか？」「データが十分なのに使いこなせてない」。
馬柱の産駒資料の欄で、資料の人気別の行と並べる「人気だけならX%」の数字。父ごとの違いが本物かを見比べるための土台。
2026-09-12〜11-15 の13日・3,421頭で、人気だけ（順位×頭数）は AUC 0.800・資料の人気別の行 0.763・人気を問わない目安 0.601
（debug/2026-11-20/md-display/analyze.md）。

  python3 -B scripts/popularity_top3.py build      # data/popularity_top3.json を作り直す（通信なし）
  python3 -B scripts/popularity_top3.py show       # 表を出す

材料（どれも手元の保存。通信しない）：
  debug/2026-11-10/oos/market/*.json・data/market/*.json（netkeiba の結果ページ。確定の人気・着順）
  data/jra/20*.json（JRA公式の結果。上と同じレースは上を優先）
平地の芝・ダートだけ。取消・除外・中止（着順なし）は数えず、完走6頭未満のレースは外す（debug/2026-11-14/after-day/carryover.py と同じ決まり）。
"""
import datetime as dt
import glob
import json
import os
import sys

BASE = os.path.expanduser("~/keiba")
OUT = os.path.join(BASE, "data", "popularity_top3.json")
SOURCES = ("debug/2026-11-10/oos/market", "data/market")
MIN_CELL = 30            # これより少ないセルは順位だけの率を使う
FIELD_LABELS = {0: "8頭以下", 1: "9〜12頭", 2: "13〜16頭", 3: "17頭以上"}


def field_bucket(n):
    return 0 if n <= 8 else 1 if n <= 12 else 2 if n <= 16 else 3


def load_races(base=BASE):
    races = {}
    for d in SOURCES:
        for f in sorted(glob.glob(os.path.join(base, d, "*.json"))):
            with open(f, encoding="utf-8") as fp:
                for r in json.load(fp)["races"]:
                    if r.get("surface") not in ("芝", "ダ"):
                        continue
                    run = [{"finish": x.get("finish"), "pop": x.get("win_pop") or x.get("result_pop")} for x in r["runners"]]
                    races[r["race_id"]] = {"race_id": r["race_id"], "date": r["date"], "runners": run}
    for f in sorted(glob.glob(os.path.join(base, "data", "jra", "20*.json"))):
        with open(f, encoding="utf-8") as fp:
            for r in json.load(fp):
                if r.get("surface") not in ("芝", "ダート") or r["race_id"] in races:
                    continue
                run = [{"finish": x.get("finish"), "pop": x.get("pop")} for x in r["runners"]]
                races[r["race_id"]] = {"race_id": r["race_id"], "date": r["date"], "runners": run}
    out = []
    for r in races.values():
        run = [x for x in r["runners"] if x["finish"] and x["pop"]]
        if len(run) >= 6:
            out.append(dict(r, run=run))
    return out


def build(base=BASE, out=OUT):
    races = load_races(base)
    cell, rank = {}, {}
    for r in races:
        b = field_bucket(len(r["run"]))
        for x in r["run"]:
            p = min(int(x["pop"]), 18)
            for d, k in ((cell, "%d|%d" % (p, b)), (rank, str(p))):
                c = d.setdefault(k, [0, 0])
                c[0] += 1
                c[1] += x["finish"] <= 3
    dates = sorted(r["date"] for r in races)
    data = {
        "version": "popularity-top3-v1",
        "built_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="seconds"),
        "what": "単勝人気の順位×頭数（完走頭数）ごとの3着内率。父・距離・馬場を問わない。",
        "sources": list(SOURCES) + ["data/jra"],
        "races": len(races), "runners": sum(len(r["run"]) for r in races),
        "period": [dates[0], dates[-1]] if dates else None,
        "min_cell": MIN_CELL, "field_labels": {str(k): v for k, v in FIELD_LABELS.items()},
        "cells": {k: {"n": n, "top3": round(h / n, 4)} for k, (n, h) in sorted(cell.items())},
        "by_rank": {k: {"n": n, "top3": round(h / n, 4)} for k, (n, h) in sorted(rank.items(), key=lambda kv: int(kv[0]))},
    }
    tmp = out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fp:
        json.dump(data, fp, ensure_ascii=False, indent=1)
        fp.write("\n")
    os.replace(tmp, out)
    return data


_CACHE = {}


def table(path=OUT):
    if path not in _CACHE:
        try:
            with open(path, encoding="utf-8") as fp:
                _CACHE[path] = json.load(fp)
        except (OSError, ValueError):
            _CACHE[path] = None
    return _CACHE[path]


def lookup(ninki, n_field, source=None, path=OUT):
    """人気の順位と頭数から3着内率。表が無い・人気が無いときは None。"""
    t = table(path)
    try:
        p, n = int(ninki), int(n_field)
    except (TypeError, ValueError):
        return None
    if not t or p < 1 or n < 1:
        return None
    p = min(p, 18)
    b = field_bucket(n)
    c = t["cells"].get("%d|%d" % (p, b))
    basis = "rank_field"
    if not c or c["n"] < t.get("min_cell", MIN_CELL):
        c = t["by_rank"].get(str(p))
        basis = "rank_only"
    if not c:
        return None
    return {"top3": c["top3"], "n": c["n"], "ninki": p, "field": n, "field_label": t["field_labels"][str(b)],
            "basis": basis, "source": source, "races": t["races"], "period": t["period"], "version": t["version"]}


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "show"
    if cmd == "build":
        d = build()
        print("%s：%dレース・%d頭（%s〜%s）→ %s" % (d["version"], d["races"], d["runners"], d["period"][0], d["period"][1], OUT))
    else:
        d = table()
        if not d:
            sys.exit("表がありません。build を先に。")
        print("%s %dレース（%s〜%s）" % (d["version"], d["races"], d["period"][0], d["period"][1]))
        print("人気 " + " ".join("%10s" % d["field_labels"][str(b)] for b in range(4)) + "   全体")
        for p in range(1, 19):
            cells = [d["cells"].get("%d|%d" % (p, b)) for b in range(4)]
            print("%3d  " % p + " ".join("%10s" % ("%.0f%%(%d)" % (100 * c["top3"], c["n"]) if c else "-") for c in cells)
                  + "   %.0f%%" % (100 * d["by_rank"][str(p)]["top3"]))
