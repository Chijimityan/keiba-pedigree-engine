#!/usr/bin/env python3
"""レースを選んで、ルール適用・オッズ・期待値・掛け金を出す。

使い方:
    python3 predict.py 202606040411              # 予算1万円の既定
    python3 predict.py 202606040411 --budget 30000
    python3 predict.py 202606040411 --k 0.2      # スコア→確率の傾き（未較正）
"""
import os, sys, json, glob, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine, odds as odds_mod
import g1_opponents
import prediction

BASE = os.path.expanduser("~/keiba")


def find_race(race_id):
    for f in glob.glob(os.path.join(BASE, "races", "*", "*.json")):
        if os.path.basename(f).startswith("odds_"):
            continue
        d = json.load(open(f, encoding="utf-8"))
        if d.get("race_id") == race_id:
            return d, os.path.dirname(f), os.path.basename(os.path.dirname(f))
    return None, None, None


def review_opponents(race, ctx):
    """旧CLIもアプリと同じ対戦点検を実行。入力の過去走はそのまま保存する。"""
    horses = [dict(h, key=h.get("key") or h.get("horse_id"), past=h.get("model_past") or [])
              for h in race["horses"]]
    summary, reviews, meetings = g1_opponents.inspect(
        race["race_id"], ctx, horses, prediction.states_known(horses))
    race["opponent_summary"] = summary
    for raw, horse in zip(race["horses"], horses, strict=True):
        for field, values in (("opponent_review", reviews), ("opponent_meetings", meetings)):
            raw.pop(field, None)
            if prediction.active(horse) and horse["key"] in values:
                raw[field] = values[horse["key"]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("race_id")
    ap.add_argument("--budget", type=int, default=10000)
    ap.add_argument("--k", type=float, default=engine.K_DEFAULT)
    ap.add_argument("--unit", type=int, default=100)
    a = ap.parse_args()

    race, outdir, date = find_race(a.race_id)
    if not race:
        print("race_id %s の出馬表が無い。先に fetch_race.py で取得すること。" % a.race_id)
        return 1

    ctx, applied = engine.apply_rules(race, date)
    review_opponents(race, ctx)
    o, ometa = odds_mod.fetch_odds(a.race_id, 1)
    has_odds = engine.probabilities(race, o, k=a.k) if o else None
    total = engine.stakes(race, a.budget, a.unit) if has_odds else 0

    print("■ %s  %s %s %dm  %s" % (race["race_name"], ctx["venue"], ctx["surface"],
                                   ctx["distance"] or 0, ctx["grade"]))
    print("  適用ルール %d件 / 登録 %d件（残りは条件外）" % (len(applied), len(engine.load_rules())))
    if o:
        print("  オッズ: 単勝 %s（%s時点）" % (ometa.get("status"), ometa.get("official_datetime")))
    else:
        print("  オッズ: 取得不可 — %s" % ometa.get("reason"))
    print()

    rows = sorted(race["horses"], key=lambda h: -(h.get("ev") if h.get("ev") is not None else -9))
    print("馬番 馬名             点   単勝   推定%   期待値   掛け金  効いたルール")
    print("-" * 108)
    for h in rows:
        ev = h.get("ev")
        print("%3s %-15s %+5.1f %6s %6s %8s %7s  %s" % (
            h["umaban"], h["name"][:15], h["rule_score"],
            ("%.1f" % h["odds"]) if h.get("odds") else "-",
            ("%.1f%%" % (h["p_model"] * 100)) if h.get("p_model") is not None else "-",
            ("%+.1f%%" % (ev * 100)) if ev is not None else "-",
            ("%d円" % h["stake"]) if h.get("stake") else "-",
            "、".join("%s%+g" % (x["id"].split("-", 1)[1], x["weighted_effect"])
                     for x in h["rule_hits"]) or "-"))
    print("-" * 108)
    print("合計掛け金: %d円 / 予算 %d円" % (total, a.budget))
    print()
    print("※ 期待値は未較正。スコア→確率の傾き k=%.2f は根拠のない仮置きで、" % a.k)
    print("  ledger/ に結果が貯まるまでこの数字を信用してはいけない。")

    s = race["opponent_summary"]
    if s:
        print("先着した相手のその後　%d/%d頭の近走を照合" % (s["checked"], s["total"]))
        for h in rows:
            r = h.get("opponent_review")
            if not r:
                continue
            detail = ("先着%d頭、その後の完走を確認%d頭（勝利%d頭・3着内%d頭・重賞3着内%d頭）" %
                      (r["beaten"], r["followed"], r["winners"], r["top3"], r["graded_top3"])
                      if r["matched"] else "")
            print("  ", h["name"], detail, r["reason"])
    race["context"] = ctx
    race["applied_rule_ids"] = [r["id"] for r in applied]
    race["odds_meta"] = ometa
    race["k"] = a.k
    json.dump(race, open(os.path.join(outdir, "%s_predicted.json" % a.race_id), "w",
                         encoding="utf-8"), ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
