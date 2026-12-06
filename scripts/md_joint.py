"""産駒資料の「人気の区分×芝・ダート×距離帯」の同時集計（2026-11-21）。

資料（data/stallions）の人気別の表と距離別の表は別々の表で、2番人気以下の馬では「その人気の区分で、今日の路面・
距離帯」の率を引けなかった（Codex 11/21 の再調査「2番人気以下は、人気帯と距離帯が別々の表」）。資料の表を作った
のと同じ出走明細（sources/research/*/*/starts.json）から同時に数えた表を data/md_joint.json に置き、馬柱と馬の詳細に添える。

**表示だけ。** 点・印・消し・穴馬・選定・前向き記録の候補には使わない。2023〜2025年で当てはめて2025年・2026年で
測ると、確定オッズの3着内の見込みに足しても上乗せは0（ダートでも 2年まとめて Brier の差 +0.00001〔−0.00005〜+0.00006〕）、
表示する数字としての当たり方は人気別の行と同じくらい（AUC 0.773・0.774 対 0.771）。debug/2026-11-21/md-joint/REPORT.md。

入れる父は、同時集計を足し合わせると資料の人気別の表（区分ごとの走数・勝ち・3着内）と距離別の表（路面・帯ごとの走数・勝ち・
3着内）に**完全に一致する**ものだけ（＝資料と同じ出走を数えている）。一致しない父は入れずに理由を残す。

  python3 -B scripts/md_joint.py build   # 出走明細から作り直して照合し、合う父だけ data/md_joint.json に書く（通信しない）
  python3 -B scripts/md_joint.py check   # 今の data/md_joint.json を資料と照合し直すだけ（書かない）
"""
import datetime
import glob
import hashlib
import json
import os
import sys

BASE = os.path.expanduser("~/keiba")
sys.path.insert(0, os.path.join(BASE, "scripts"))
import stallionbook as sb  # noqa: E402  帯の決め方は資料と同じ関数（CANON_BANDS・_band_match）

OUT = os.path.join(BASE, "data", "md_joint.json")
GROUPS = ("1番人気", "2〜4番人気", "5〜9番人気", "10番人気以下")
SURF = {"芝": "芝", "ダ": "ダート"}
JST = datetime.timezone(datetime.timedelta(hours=9))


def group_of(ninki):
    n = int(ninki)
    return GROUPS[0] if n == 1 else GROUPS[1] if n <= 4 else GROUPS[2] if n <= 9 else GROUPS[3]


def band_of(surface, distance):
    return next((b for b in sb.CANON_BANDS.get(surface, ()) if sb._band_match(b, distance)), None)


def _load(path):
    with open(path, encoding="utf-8") as fp:
        return json.load(fp)


def sha(path):
    with open(path, "rb") as fp:
        return hashlib.sha256(fp.read()).hexdigest()


def _sire_name(path, d):
    s = d.get("sire")
    if isinstance(s, dict) and s.get("name"):
        return s["name"]
    # 上位20頭＋3頭（leading-refresh）は sire に名前がないので、同じ包みの targets.json から引く
    targets = os.path.join(os.path.dirname(os.path.dirname(path)), "targets.json")
    if os.path.exists(targets):
        slug = os.path.basename(os.path.dirname(path))
        for t in _load(targets):
            if t.get("slug") == slug:
                return t["name"]
    return s if isinstance(s, str) else None


def count(path):
    """出走明細1つ → (父の名前, セルの数 {"芝|〜1600|1番人気": [走, 1着, 2着, 3着]}, 期間, 走数, 数えなかった数)"""
    d = _load(path)
    cells, dates, skipped, seen = {}, [], {}, set()
    for r in d.get("rows") or []:
        key = (r.get("race_id"), r.get("horse_id"))
        surface = SURF.get(r.get("surface"))
        why = ("重複" if key in seen else "芝・ダート以外" if surface is None else "人気なし" if not r.get("ninki")
               else "距離帯なし" if not (r.get("distance") and band_of(surface, r["distance"])) else None)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        seen.add(key)
        c = cells.setdefault("%s|%s|%s" % (surface, band_of(surface, r["distance"]), group_of(r["ninki"])), [0, 0, 0, 0])
        c[0] += 1
        rank = r.get("rank")
        if rank in (1, 2, 3):
            c[rank] += 1
        dates.append(r["date"])
    return _sire_name(path, d), cells, (min(dates), max(dates)) if dates else (None, None), len(seen), skipped


def totals(cells, by):
    out = {}
    for key, c in cells.items():
        surface, band, group = key.split("|")
        k = {"group": group, "band": (surface, band)}[by]
        t = out.setdefault(k, [0, 0, 0])
        t[0] += c[0]
        t[1] += c[1]
        t[2] += c[1] + c[2] + c[3]
    return out


def reconcile(name, cells):
    """資料の人気別・距離別の表と、同時集計の合計を比べる。合わなければ理由の文字列、合えば None。"""
    path = os.path.join(sb.DIR, name + ".json")
    if not os.path.exists(path):
        return "資料なし"
    d = _load(path)
    pop = {x["group"]: x for x in d.get("popularity") or []}
    if not pop:
        return "人気別の表なし"
    # 資料の区分 → 同時集計の区分。簡易版の「5人気〜」は 5〜9番人気＋10番人気以下。出走のない区分は資料の表に行がない。
    alias = {"1人気": (GROUPS[0],), "2〜4人気": (GROUPS[1],), "5人気〜": (GROUPS[2], GROUPS[3])}
    members = {}
    for g in pop:
        if g in GROUPS:
            members[g] = (g,)
        elif g in alias:
            members[g] = alias[g]
        else:
            return "人気別の表に知らない区分：%s" % g
    covered = [m for v in members.values() for m in v]
    if len(covered) != len(set(covered)):
        return "人気別の表の区分が重なる：%s" % "・".join(pop)
    got = totals(cells, "group")
    for g in GROUPS:
        if g not in covered and got.get(g, [0])[0]:
            return "人気別 %s：資料に行なし ／ 明細 %d走" % (g, got[g][0])
    for g, ms in members.items():
        n, w, t3 = (sum(got.get(m, [0, 0, 0])[i] for m in ms) for i in range(3))
        x = pop[g]
        if x.get("n") != n or (n and (round(w / n, 4) != round(x["win"], 4) or round(t3 / n, 4) != round(x["top3"], 4))):
            return "人気別 %s：資料 %s走・勝率%s・3着内%s ／ 明細 %d走・%d勝・3着内%d" % (g, x.get("n"), x.get("win"), x.get("top3"), n, w, t3)
    dist = {(x["surface"], x["band"]): x for x in d.get("distance") or []}
    got = totals(cells, "band")
    for k in set(dist) | set(got):
        n, w, t3 = got.get(k, [0, 0, 0])
        x = dist.get(k)
        if x is None:
            if n:
                return "距離別 %s%s：資料に行なし ／ 明細 %d走" % (k[0], k[1], n)
            continue
        if x.get("n") != n or (n and (round(w / n, 4) != round(x["win"], 4) or round(t3 / n, 4) != round(x["top3"], 4))):
            return "距離別 %s%s：資料 %s走・勝率%s・3着内%s ／ 明細 %d走・%d勝・3着内%d" % (k[0], k[1], x.get("n"), x.get("win"), x.get("top3"), n, w, t3)
    sp = d.get("scoring_period") or {}
    if sp and sp.get("starts") not in (None, sum(c[0] for c in cells.values())):
        return "集計走数：資料 %s ／ 明細 %d" % (sp.get("starts"), sum(c[0] for c in cells.values()))
    return None


def build(write=True):
    sires, rejected = {}, {}
    for path in sorted(glob.glob(os.path.join(BASE, "sources", "research", "*", "*", "starts.json"))):
        name, cells, period, n, skipped = count(path)
        rel = os.path.relpath(path, BASE)
        if not name:
            rejected[rel] = "父の名前が分からない"
            continue
        why = reconcile(name, cells)
        if why:
            rejected.setdefault(name, []).append({"source": rel, "reason": why})
            continue
        if name in sires:
            rejected.setdefault(name, []).append({"source": rel, "reason": "同じ父の明細が2つ（先の %s を使う）" % sires[name]["source"]})
            continue
        d = _load(os.path.join(sb.DIR, name + ".json"))
        # 期間は資料の「点に使う集計」の期間（検算済み集計）。公開データ版の資料は期間の欄がないので明細の最初と最後の日。
        sires[name] = {"source": rel, "sha256": sha(path), "first": period[0], "last": period[1], "starts": n,
                       "period": d.get("scoring_period") or {"start": period[0], "end": period[1], "starts": n},
                       "skipped": skipped, "cells": dict(sorted(cells.items()))}
    out = {"version": 1, "built_at": datetime.datetime.now(JST).isoformat(timespec="seconds"),
           "groups": list(GROUPS), "bands": {k: list(v) for k, v in sb.CANON_BANDS.items()},
           "note": "資料の表を作ったのと同じ出走明細から、人気の区分×芝・ダート×距離帯を同時に数えた表（JRA平地・取消除外は分母外・中止は着外）。"
                   "表示だけで、点・印・消し・穴馬・選定には使わない（2025・2026年の確定オッズで上乗せなし）。",
           "sires": sires, "rejected": rejected}
    if write:
        tmp = OUT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(out, fp, ensure_ascii=False, indent=1, sort_keys=False)
            fp.write("\n")
        os.replace(tmp, OUT)
    return out


def check():
    d = _load(OUT)
    bad = {name: reconcile(name, s["cells"]) for name, s in d["sires"].items()}
    bad = {k: v for k, v in bad.items() if v}
    changed = {name: s["source"] for name, s in d["sires"].items()
               if not os.path.exists(os.path.join(BASE, s["source"])) or sha(os.path.join(BASE, s["source"])) != s["sha256"]}
    return {"sires": len(d["sires"]), "mismatch": bad, "source_changed": changed}


_CACHE = None


def lookup(sire, surface, distance, ninki=None):
    """今日の路面・距離帯の行（人気の区分ごと）と、人気が分かれば同じ区分・同じ路面の他の距離帯の合計。表が無ければ None。"""
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = _load(OUT)
        except (OSError, ValueError):
            _CACHE = {}
    s = (_CACHE.get("sires") or {}).get(sire or "")
    band = band_of(surface, distance) if surface in ("芝", "ダート") and distance else None
    if not s or not band:
        return None
    cells = s["cells"]

    def row(c):
        c = c or [0, 0, 0, 0]
        n, t3 = c[0], c[1] + c[2] + c[3]
        return {"n": n, "wins": c[1], "top3_n": t3, "win": round(c[1] / n, 4) if n else None,
                "top3": round(t3 / n, 4) if n else None}

    out = {"surface": surface, "band": band, "period": s.get("period"), "source": s.get("source"),
           "by_group": [dict(row(cells.get("%s|%s|%s" % (surface, band, g))), group=g) for g in GROUPS]}
    if ninki:
        g = group_of(ninki)
        other = [0, 0, 0, 0]
        for key, c in cells.items():
            sf, b, gg = key.split("|")
            if sf == surface and gg == g and b != band:
                other = [a + x for a, x in zip(other, c)]
        out.update(group=g, row=row(cells.get("%s|%s|%s" % (surface, band, g))), other=row(other))
    return out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    if cmd == "build":
        d = build()
        print(json.dumps({"sires": sorted(d["sires"]), "count": len(d["sires"]), "rejected": d["rejected"]}, ensure_ascii=False, indent=1))
    elif cmd == "check":
        print(json.dumps(check(), ensure_ascii=False, indent=1))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
