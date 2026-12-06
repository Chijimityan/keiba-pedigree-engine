#!/usr/bin/env python3
"""騎手名の書き方をそろえる（出馬表の略称・JRA公式の正式名・産駒資料の切れた名前）。

2026-11-28 ユーザー「なおして」（血統エンジンの分析で見つけた食い違い）：
出馬表（netkeiba）の騎手名は「ルメール」「坂井」「岩田望」「Ｍデムーロ」「△柴田裕」のような略称、
産駒資料の騎手ベスト5は「C.ルメール」「坂井瑠星」「岩田望来」や、5文字で切れた「M.デム」「佐々木大」「レーン」。
stallionbook.look は空白を除いた完全一致で比べていたので、実戦では資料のある1,682頭中22頭にしか騎手欄が付いていなかった
（当てはめ W_JOCKEY は JRA 公式の正式名で 7,075走中341走に付いた）。

  python3 scripts/jockey_names.py build   → data/jockey_names.json（出馬表×JRA公式を race_id＋horse_id で突き合わせ）

canon(名前) で正式名（空白なし）に寄せる：
  1. 正式名そのもの → そのまま
  2. 出馬表の略称 → 突き合わせの表（同じ略称で正式名が割れたら多数決。割れたものは conflicts に残す）
  3. 切れた名前・表にない略称 → 正式名の頭（または「C.」などの後ろ）が**ただ1人だけ**一致するときだけその人
     （「岩田」のように岩田康誠・岩田望来の2人に当たるものは寄せない＝同姓の別騎手の成績を流用しない）
"""
import collections
import glob
import json
import os
import re
import sys
import unicodedata

BASE = os.path.expanduser("~/keiba")
OUT = os.path.join(BASE, "data", "jockey_names.json")
MARKS = "▲△☆◇★◆□■●○"
_DB = None


def norm(s):
    s = unicodedata.normalize("NFKC", str(s or ""))
    s = re.sub(r"\s+", "", s)
    return s.lstrip(MARKS)


def build(base=BASE, out=OUT):
    official = {}
    for f in sorted(glob.glob(os.path.join(base, "data", "jra", "2*.json"))):
        for r in json.load(open(f, encoding="utf-8")):
            for x in r.get("runners") or []:
                if x.get("jockey") and x.get("horse_id"):
                    official[(str(r["race_id"]), str(x["horse_id"]))] = norm(x["jockey"])
    votes = collections.defaultdict(collections.Counter)
    for f in sorted(glob.glob(os.path.join(base, "races", "*", "*.json"))):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except (OSError, ValueError):
            continue
        rid = str(d.get("race_id") or "")
        for h in d.get("horses") or []:
            full = official.get((rid, str(h.get("horse_id") or "")))
            card = norm(h.get("jockey"))
            if full and card:
                votes[card][full] += 1
    card = {k: c.most_common(1)[0][0] for k, c in votes.items()}
    conflicts = {k: dict(c) for k, c in votes.items() if len(c) > 1}
    data = {"version": "jockey-names-v1", "card": dict(sorted(card.items())), "official": sorted(set(official.values())),
            "conflicts": conflicts, "joined": sum(sum(c.values()) for c in votes.values())}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
        fh.write("\n")
    return data


def _load():
    global _DB
    if _DB is None:
        try:
            _DB = json.load(open(OUT, encoding="utf-8"))
        except (OSError, ValueError):
            _DB = {"card": {}, "official": []}
        _DB["_official"] = set(_DB.get("official") or [])
    return _DB


def canon(name):
    """騎手名を正式名（空白なし）に寄せる。寄せられなければ整えた名前のまま"""
    s = norm(name)
    if not s:
        return ""
    db = _load()
    if s in db["_official"]:
        return s
    if s in db["card"]:
        return db["card"][s]
    if len(s) >= 2:
        hit = [o for o in db["_official"] if o.startswith(s) or o.split(".")[-1].startswith(s)]
        if len(hit) == 1 and (len(s) >= 3 or hit[0].split(".")[-1] == s):
            return hit[0]
    return s


def same(a, b):
    """同じ騎手か（略称・正式名・切れた名前を寄せてから比べる。寄せられないものは今までどおり完全一致）"""
    ca, cb = canon(a), canon(b)
    return bool(ca) and ca == cb


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "build":
        d = build()
        print(json.dumps({"card": len(d["card"]), "official": len(d["official"]), "conflicts": len(d["conflicts"]),
                          "joined": d["joined"]}, ensure_ascii=False))
    else:
        for x in sys.argv[1:]:
            print(x, "→", canon(x))
