#!/usr/bin/env python3
"""種牡馬辞典の適性が実際に当たるかを、過去レースで測る。

観測データ(ledger/observations.csv)にあるレースを、キャッシュ済みHTMLから再構成して
  ・適性スコアと着順の関係
  ・ベースライン（3/頭数）に対する3着内率のlift
  ・**人気で層別したうえで、適性が情報を足しているか**（ここが本番）
を出す。ネットワークは使わない（すべてキャッシュ）。
"""
import os, sys, csv, collections, statistics

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.expanduser("~/keiba")
import netkeiba as nk
import aptitude

OBS = os.path.join(BASE, "ledger", "observations.csv")


def build():
    obs = list(csv.DictReader(open(OBS, encoding="utf-8")))
    by_race = collections.defaultdict(list)
    for r in obs:
        by_race[r["race_id"]].append(r)
    rows, skipped = [], 0
    for rid, hs in by_race.items():
        cache = os.path.join(BASE, "data", "cache", "shutuba_%s.html" % rid)
        if not os.path.exists(cache):
            skipped += 1
            continue
        try:
            race = nk.shutuba(rid)
        except Exception:
            skipped += 1
            continue
        hid = {h["umaban"]: h["horse_id"] for h in race["horses"] if h["umaban"]}
        surf = hs[0]["surface"]
        dist = int(hs[0]["distance"]) if hs[0]["distance"] else None
        n_field = int(hs[0]["n_field"])
        for r in hs:
            h = hid.get(r["umaban"])
            if not h:
                continue
            ped_cache = os.path.join(BASE, "data", "cache", "ped_%s.html" % h)
            if not os.path.exists(ped_cache):
                continue
            try:
                ped = nk.pedigree(h)
            except Exception:
                continue
            s = aptitude.score(ped, dist, surf)
            rows.append({
                "race_id": rid, "umaban": r["umaban"], "name": r["name"],
                "chakujun": int(r["chakujun"]), "top3": int(r["top3"]), "win": int(r["win"]),
                "ninki": None, "p_market": float(r["p_market"]) if r["p_market"] else None,
                "n_field": n_field, "surface": surf, "distance": dist,
                "apt": s["total"], "apt_dist": s["dist"], "apt_surf": s["surf"],
                "covered": 1 if s["hits"] else 0,
            })
    return rows, skipped


def bucket(v):
    if v <= -1.0:
        return "-- (≦-1.0)"
    if v < -0.01:
        return "-  (-1.0〜0)"
    if v <= 0.01:
        return "0  (該当なし/万能のみ)"
    if v < 1.0:
        return "+  (0〜1.0)"
    return "++ (≧1.0)"


def report(rows):
    n = len(rows)
    cov = sum(r["covered"] for r in rows)
    print("=" * 78)
    print("検証対象: %d頭 / %dレース" % (n, len({r["race_id"] for r in rows})))
    print("適性が判定できた馬: %d頭 (%.1f%%)  ← 29頭の辞典で3代以内に該当がある馬" % (cov, 100 * cov / max(1, n)))
    print("=" * 78)

    base = statistics.mean(3.0 / r["n_field"] for r in rows)
    print("\n■ 適性スコア別の3着内率（ベースライン %.1f%%）" % (base * 100))
    print("  %-22s %6s %8s %8s %7s %8s" % ("適性", "頭数", "3着内", "3着内率", "lift", "平均着順"))
    print("  " + "-" * 66)
    g = collections.defaultdict(list)
    for r in rows:
        g[bucket(r["apt"])].append(r)
    for k in ["++ (≧1.0)", "+  (0〜1.0)", "0  (該当なし/万能のみ)", "-  (-1.0〜0)", "-- (≦-1.0)"]:
        v = g.get(k)
        if not v:
            continue
        t3 = sum(x["top3"] for x in v)
        b = statistics.mean(3.0 / x["n_field"] for x in v)
        print("  %-22s %6d %8d %7.1f%% %6.2f %8.2f" % (
            k, len(v), t3, 100 * t3 / len(v), (t3 / len(v)) / b, statistics.mean(x["chakujun"] for x in v)))

    # 人気で層別（市場を上回る情報があるか）
    print("\n■ 市場（単勝オッズ）で層別したときの3着内率")
    print("  適性が市場の評価に情報を足しているかどうかが本番。人気が同じ馬同士で比べる。")
    have = [r for r in rows if r["p_market"]]
    have.sort(key=lambda x: -x["p_market"])
    q = len(have) // 4 or 1
    labels = ["人気上位25%", "中上位", "中下位", "人気下位25%"]
    print("\n  %-12s %-22s %6s %8s %7s" % ("市場層", "適性", "頭数", "3着内率", "差"))
    print("  " + "-" * 62)
    for i, lab in enumerate(labels):
        seg = have[i * q:(i + 1) * q] if i < 3 else have[3 * q:]
        if not seg:
            continue
        segbase = sum(x["top3"] for x in seg) / len(seg)
        sub = collections.defaultdict(list)
        for r in seg:
            sub["合致(>0)" if r["apt"] > 0.01 else ("逆行(<0)" if r["apt"] < -0.01 else "判定不能")].append(r)
        for key in ["合致(>0)", "判定不能", "逆行(<0)"]:
            v = sub.get(key)
            if not v:
                continue
            rate = sum(x["top3"] for x in v) / len(v)
            print("  %-12s %-22s %6d %7.1f%% %+6.1fpt" % (
                lab if key == "合致(>0)" else "", key, len(v), rate * 100, (rate - segbase) * 100))

    # 距離と馬場を分けて見る
    print("\n■ 距離適性 / 馬場適性 を分けたとき")
    for lab, key in [("距離適性", "apt_dist"), ("馬場適性", "apt_surf")]:
        pos = [r for r in rows if r[key] > 0.01]
        neg = [r for r in rows if r[key] < -0.01]
        for nm, v in [("合致", pos), ("逆行", neg)]:
            if not v:
                continue
            b = statistics.mean(3.0 / x["n_field"] for x in v)
            rate = sum(x["top3"] for x in v) / len(v)
            print("  %-8s %-6s n=%4d  3着内率 %5.1f%%  lift %.2f" % (lab, nm, len(v), rate * 100, rate / b))

    print("\n※ n が小さい区分は偶然。lift が 1.1〜0.9 の範囲ならベースラインと区別がつかない。")


if __name__ == "__main__":
    rows, skipped = build()
    if not rows:
        print("検証できるデータが無い（キャッシュ不足）。skipped=%d" % skipped)
    else:
        report(rows)
        if skipped:
            print("（出馬表キャッシュが無く除外したレース: %d）" % skipped)
