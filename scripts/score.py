#!/usr/bin/env python3
"""レース結果でルールを答え合わせし、ledger/ に追記する。

**ルール単位で測る。** 総合スコアだけ見ていると、効くルールと足を引っ張るルールが
打ち消し合って見えなくなる（KAIRIでスコアが実リターンと逆相関していた原因）。

各ルールについて記録するもの:
    n_hit          そのルールが拾った頭数
    hit_top3_rate  拾った馬の複勝率
    base_top3_rate そのレースの全馬の複勝率（＝3/頭数。ベースライン）
    lift           hit_top3_rate / base_top3_rate。1.0超なら意味があった
    ret_hit        拾った馬に単勝100円ずつ買ったときの回収率
"""
import os, sys, csv, json, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine

BASE = os.path.expanduser("~/keiba")
LEDGER = os.path.join(BASE, "ledger", "rules_performance.csv")
COLS = ["date", "race_id", "race_name", "venue", "surface", "distance", "grade",
        "rule_id", "source", "confidence", "derived", "effect",
        "n_field", "n_hit", "hit_top3", "hit_win",
        "base_top3_rate", "hit_top3_rate", "lift", "ret_hit", "hit_chakujun"]


def find(race_id):
    pred = res = None
    for f in glob.glob(os.path.join(BASE, "races", "*", "*.json")):
        b = os.path.basename(f)
        if b == "%s_predicted.json" % race_id:
            pred = f
        elif b == "%s_result.json" % race_id:
            res = f
    return pred, res


def score(race_id):
    pf, rf = find(race_id)
    if not pf or not rf:
        return None, "predicted=%s result=%s のどちらかが無い" % (bool(pf), bool(rf))
    race = json.load(open(pf, encoding="utf-8"))
    result = json.load(open(rf, encoding="utf-8"))
    ctx = race.get("context") or {}
    fin = {}
    for r in result["rows"]:
        try:
            fin[r["umaban"]] = {"chakujun": int(r["chakujun"]), "odds": float(r["odds"] or 0)}
        except ValueError:
            continue          # 中止・除外
    n_field = len(fin)
    if not n_field:
        return None, "結果に有効な着順が無い"
    base_top3 = 3.0 / n_field

    by_rule = {}
    for h in race["horses"]:
        f = fin.get(h["umaban"])
        if not f:
            continue
        for hit in h.get("rule_hits", []):
            d = by_rule.setdefault(hit["id"], {"hit": hit, "horses": []})
            d["horses"].append((h["umaban"], h["name"], f["chakujun"], f["odds"]))

    rows = []
    for rid, d in by_rule.items():
        hs = d["horses"]
        n = len(hs)
        top3 = sum(1 for x in hs if x[2] <= 3)
        win = sum(1 for x in hs if x[2] == 1)
        ret = sum(x[3] * 100 for x in hs if x[2] == 1) / (n * 100) if n else 0
        rows.append({
            "date": ctx.get("date", ""), "race_id": race_id,
            "race_name": race.get("race_name", ""), "venue": ctx.get("venue", ""),
            "surface": ctx.get("surface", ""), "distance": ctx.get("distance", ""),
            "grade": ctx.get("grade", ""),
            "rule_id": rid, "source": d["hit"]["source"],
            "confidence": d["hit"]["confidence"], "derived": d["hit"].get("derived", False),
            "effect": d["hit"]["effect"],
            "n_field": n_field, "n_hit": n, "hit_top3": top3, "hit_win": win,
            "base_top3_rate": round(base_top3, 4),
            "hit_top3_rate": round(top3 / n, 4),
            "lift": round((top3 / n) / base_top3, 3) if base_top3 else "",
            "ret_hit": round(ret, 3),
            "hit_chakujun": "/".join(str(x[2]) for x in sorted(hs, key=lambda y: y[2])),
        })
    return rows, None


def append(rows):
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    new = not os.path.exists(LEDGER)
    with open(LEDGER, "a", newline="", encoding="utf-8") as fp:
        w = csv.DictWriter(fp, fieldnames=COLS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow(r)


def summary():
    if not os.path.exists(LEDGER):
        print("台帳がまだ無い。")
        return
    agg = {}
    for r in csv.DictReader(open(LEDGER, encoding="utf-8")):
        a = agg.setdefault(r["rule_id"], {"races": 0, "n": 0, "top3": 0, "win": 0,
                                          "ret": 0.0, "conf": r["confidence"], "src": r["source"]})
        a["races"] += 1
        a["n"] += int(r["n_hit"])
        a["top3"] += int(r["hit_top3"])
        a["win"] += int(r["hit_win"])
        a["ret"] += float(r["ret_hit"]) * int(r["n_hit"])
    print("%-40s %5s %5s %7s %7s %7s" % ("rule_id", "レース", "延べ頭", "複勝率", "勝率", "単回収"))
    print("-" * 82)
    for rid, a in sorted(agg.items(), key=lambda x: -(x[1]["top3"] / max(1, x[1]["n"]))):
        print("%-40s %5d %5d %6.1f%% %6.1f%% %6.1f%%" % (
            rid[:40], a["races"], a["n"], 100 * a["top3"] / max(1, a["n"]),
            100 * a["win"] / max(1, a["n"]), 100 * a["ret"] / max(1, a["n"])))
    print("\n※ 延べ頭数が少ないうちは偶然。最低でも数十レース貯めてから読むこと。")


if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] == "--summary":
        summary()
    else:
        rows, err = score(sys.argv[1])
        if err:
            print("エラー:", err)
            sys.exit(1)
        append(rows)
        print("%d ルール分を台帳に追記 → %s" % (len(rows), LEDGER))
        for r in sorted(rows, key=lambda x: -(x["lift"] or 0)):
            print("  %-40s n=%d 複勝%d/%d lift=%.2f 単回収%.0f%% 着順[%s]" % (
                r["rule_id"][:40], r["n_hit"], r["hit_top3"], r["n_hit"],
                r["lift"], r["ret_hit"] * 100, r["hit_chakujun"]))
