#!/usr/bin/env python3
"""ニックス（父×母系の相性）を実測する。

判定は「父（または父系）が A」かつ「**母方に** B がいる」で行う。
ニックスは父方の血と母方の血の組み合わせなので、Bを血統表全体から探すと
父方に入っているだけの馬を拾ってしまい、意味が変わる。

評価は必ず人気補正込み。人気馬が集まる配合の複勝率が高いのは当たり前で、
それを「ニックスが効いている」と読むのは誤り。
    補正 = 実際の3着内数 ÷ 人気から期待される3着内数
"""
import os, sys, csv, json, collections, statistics

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.expanduser("~/keiba")
import netkeiba as nk
import aptitude

NINKI = os.path.join(BASE, "data", "ninki_baseline.json")
_NB = json.load(open(NINKI, encoding="utf-8")) if os.path.exists(NINKI) else {}


def exp_top3(ninki):
    v = _NB.get(str(min(int(ninki), 18))) if ninki else None
    return v["top3_rate"] if v else None


def dam_side(ped, within=5):
    """母方（母から下）の祖先だけを返す。gen g の index >= 2^(g-1) が母方。"""
    out = []
    for g in range(1, within + 1):
        lst = ped.get("gen%d" % g) or []
        half = 2 ** (g - 1)
        for i, a in enumerate(lst):
            if a and i >= half:
                out.append((g, aptitude.norm(a["name"])))
    return out


def sire_line(ped, within=4):
    out = []
    for g in range(1, within + 1):
        lst = ped.get("gen%d" % g) or []
        if lst and lst[0]:
            out.append(aptitude.norm(lst[0]["name"]))
    return out


def load_field():
    """観測データ（着順つき）に血統を結合して返す"""
    obs = list(csv.DictReader(open(os.path.join(BASE, "ledger", "observations.csv"), encoding="utf-8")))
    by = collections.defaultdict(list)
    for r in obs:
        by[r["race_id"]].append(r)
    rows = []
    for rid, hs in by.items():
        if not os.path.exists(os.path.join(BASE, "data", "cache", "shutuba_%s.html" % rid)):
            continue
        try:
            race = nk.shutuba(rid)
        except Exception:
            continue
        hid = {h["umaban"]: h["horse_id"] for h in race["horses"] if h["umaban"]}
        # 人気は単勝オッズの順で決める
        withodds = [r for r in hs if r["odds"]]
        withodds.sort(key=lambda x: float(x["odds"]))
        rank = {r["umaban"]: i for i, r in enumerate(withodds, 1)}
        for r in hs:
            h = hid.get(r["umaban"])
            if not h or not os.path.exists(os.path.join(BASE, "data", "cache", "ped_%s.html" % h)):
                continue
            try:
                ped = nk.pedigree(h)
            except Exception:
                continue
            rows.append({
                "name": r["name"], "top3": int(r["top3"]), "win": int(r["win"]),
                "chakujun": int(r["chakujun"]), "ninki": rank.get(r["umaban"]),
                "surface": r["surface"], "distance": int(r["distance"]) if r["distance"] else None,
                "sire": sire_line(ped, 1)[0] if sire_line(ped, 1) else "",
                "sireline": set(sire_line(ped, 4)),
                "dam": {n for g, n in dam_side(ped)},
                "dam_by_gen": dam_side(ped),
            })
    return rows


def measure(rows, label, sire_names, dam_names, sire_line_ok=False, dam_max_gen=5):
    sel = []
    for r in rows:
        s_ok = (any(x in r["sireline"] for x in sire_names) if sire_line_ok
                else r["sire"] in sire_names)
        if not s_ok:
            continue
        d_ok = any(n in dam_names for g, n in r["dam_by_gen"] if g <= dam_max_gen)
        if d_ok:
            sel.append(r)
    if not sel:
        return None
    n = len(sel)
    t3 = sum(x["top3"] for x in sel)
    w = sum(x["win"] for x in sel)
    e = [exp_top3(x["ninki"]) for x in sel if x["ninki"]]
    e = [x for x in e if x is not None]
    exp = sum(e)
    return {"label": label, "n": n, "top3": t3, "win": w,
            "top3_rate": t3 / n, "exp_rate": (exp / len(e)) if e else None,
            "adj": (t3 / exp) if exp > 0 else None,
            "horses": sel}


def show(res, detail=0):
    if not res:
        print("  該当なし")
        return
    a = "%.2f" % res["adj"] if res["adj"] else "-"
    e = "%.1f%%" % (res["exp_rate"] * 100) if res["exp_rate"] else "-"
    flag = ""
    if res["adj"]:
        flag = "  ★効いている" if res["adj"] >= 1.15 else ("  ×効いていない" if res["adj"] <= 0.85 else "")
    print("  %-34s n=%4d  3着内 %5.1f%% / 期待 %5s  補正 %s%s" % (
        res["label"], res["n"], res["top3_rate"] * 100, e, a, flag))
    if detail:
        for h in sorted(res["horses"], key=lambda x: x["chakujun"])[:detail]:
            print("      %-16s %2d着 %2s人気 %s%s" % (h["name"][:16], h["chakujun"], h["ninki"] or "-", h["surface"], h["distance"]))
