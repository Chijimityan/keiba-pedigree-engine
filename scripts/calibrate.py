#!/usr/bin/env python3
"""観測データから k（スコア→確率の傾き）を較正し、ルールの実力を測る。

モデル:
    p_i ∝ p_market_i × exp(k × score_i)
    p_market は確定単勝オッズの逆数をレース内で正規化したもの（控除率を除いた市場確率）
k は「市場を血統・傾向スコアでどれだけ傾けるか」。k=0 なら市場そのまま＝ルールは無価値。

    python3 scripts/calibrate.py              全データで較正
    python3 scripts/calibrate.py --split      前半で学習・後半で検証（過学習チェック）
    python3 scripts/calibrate.py --grade      重賞のみ

評価は勝ち馬の対数尤度。k=0 のときとの差が、ルールが持つ情報量そのもの。
"""
import os, sys, csv, math, argparse, collections, datetime

BASE = os.path.expanduser("~/keiba")
OBS = os.path.join(BASE, "ledger", "observations.csv")
LEDGER = os.path.join(BASE, "ledger", "rules_performance.csv")


def load_order(grade_only=False):
    """着順つきで読む。λ・τ（Harvilleの2着・3着補正）の較正に使う。"""
    records, _ = load_records(grade_only)
    out = []
    for record in records:
        hs = [{"p": h['p'], "c": h['c'], "u": h['umaban']} for h in record['horses']]
        if len(hs) < 5:
            continue
        order = sorted([h for h in hs if h['c'] is not None and h["c"] <= 3], key=lambda x: x["c"])
        if len(order) < 3 or [h["c"] for h in order] != [1, 2, 3]:
            continue
        out.append((hs, order))
    return out


def harville_ll(data, lam, tau):
    """観測された1-2-3着の並びの対数尤度（Harville + Lo-Bacon-Shone補正）"""
    ll = 0.0
    for hs, order in data:
        a, b, c = order
        pl = [(h["p"] ** lam) for h in hs]
        pt = [(h["p"] ** tau) for h in hs]
        idx = {id(h): i for i, h in enumerate(hs)}
        ia, ib = idx[id(a)], idx[id(b)]
        sl = sum(pl) - pl[ia]
        st = sum(pt) - pt[ia] - pt[ib]
        if sl <= 0 or st <= 0 or a["p"] <= 0:
            continue
        ll += math.log(max(a["p"], 1e-12))
        ll += math.log(max(pl[ib] / sl, 1e-12))
        ll += math.log(max(pt[idx[id(c)]] / st, 1e-12))
    return ll


def fit_harville(data):
    best = None
    grid = [0.4 + 0.05 * i for i in range(25)]     # 0.40〜1.60
    for lam in grid:
        for tau in grid:
            v = harville_ll(data, lam, tau)
            if best is None or v > best[0]:
                best = (v, lam, tau)
    return best


def load_records(grade_only=False):
    """旧ルールの観測を開催日順に読む。不完全な確率集合は再正規化しない。

    このCSVのscoreはengine.rule_scoreであり、現行AIのptsではない。
    中止馬が消えた旧CSVは確率の和が1にならないのでレースごと除外する。
    """
    if not os.path.exists(OBS):
        return [], []
    races = collections.OrderedDict()
    with open(OBS, encoding="utf-8") as fp:
        for r in csv.DictReader(fp):
            if grade_only and r["grade"] not in ("GI", "GII", "GIII"):
                continue
            races.setdefault(r["race_id"], []).append(r)
    out, rejected = [], []
    for rid, raw in races.items():
        try:
            dates = {r['date'] for r in raw}
            if len(dates) != 1:
                raise ValueError('レース内の日付が不一致')
            date = next(iter(dates))
            if len(date) != 8 or not date.isdigit():
                raise ValueError('開催日がYYYYMMDDではない')
            datetime.datetime.strptime(date, '%Y%m%d')
            hs = [{"score": float(r["score"] or 0), "p": float(r["p_market"]),
                   "win": int(r["win"]), "top3": int(r["top3"]),
                   "odds": float(r["odds"]) if r["odds"] else 0.0,
                   "name": r["name"], "grade": r["grade"], "n": int(r["n_field"]),
                   "umaban": r['umaban'], "date": date, "race_id": rid,
                   "c": int(r['chakujun']) if str(r['chakujun']).isdigit() else None} for r in raw]
            if len(hs) < 4 or any(h['n'] != len(hs) for h in hs):
                raise ValueError('頭数が不足または不一致')
            if len({h['umaban'] for h in hs}) != len(hs) or any(not h['umaban'] for h in hs):
                raise ValueError('馬番が欠落または重複')
            if any(not math.isfinite(h['p']) or h['p'] <= 0
                   or not math.isfinite(h['score']) or not math.isfinite(h['odds'])
                   or h['odds'] <= 0 for h in hs):
                raise ValueError('確率・スコア・オッズが欠測または非有限')
            # p_marketは6桁で保存される。全頭の丸め誤差だけを許す。
            if abs(sum(h['p'] for h in hs) - 1) > len(hs) * 0.0000005 + 1e-12:
                raise ValueError('確率総和が1でない（中止馬等の欠落を含む）')
            if any(h['win'] not in (0, 1) or h['top3'] not in (0, 1) for h in hs):
                raise ValueError('勝利・3着内フラグが不正')
            if sum(h['win'] for h in hs) != 1:
                raise ValueError('単一勝者の較正対象外（同着等）')
            out.append({'date': date, 'race_id': rid, 'horses': hs})
        except (KeyError, ValueError, TypeError) as error:
            rejected.append({'race_id': rid, 'reason': str(error)})
    return sorted(out, key=lambda r: (r['date'], r['race_id'])), rejected


def load(grade_only=False):
    records, _ = load_records(grade_only)
    return [r['horses'] for r in records]


def chronological_split(records):
    """開催日を分割境界にする。同日のレースが学習・検証の両方に入らない。"""
    dates = sorted({r['date'] for r in records})
    if len(dates) < 2:
        return [], []
    cut = dates[len(dates) // 2]
    return ([r for r in records if r['date'] < cut],
            [r for r in records if r['date'] >= cut])


def loglik(races, k):
    ll = 0.0
    for hs in races:
        w = [h["p"] * math.exp(k * h["score"]) for h in hs]
        t = sum(w)
        if t <= 0:
            continue
        for h, x in zip(hs, w):
            if h["win"]:
                ll += math.log(max(x / t, 1e-12))
    return ll


def best_k(races, lo=-1.0, hi=1.0, steps=401):
    grid = [lo + (hi - lo) * i / (steps - 1) for i in range(steps)]
    vals = [(loglik(races, k), k) for k in grid]
    return max(vals)[1], max(vals)[0]


def payout_at(races, k, min_ev):
    """EVがmin_evを超える馬に単勝100円ずつ買ったときの回収率と件数"""
    bets = hits = 0
    ret = 0.0
    for hs in races:
        w = [h["p"] * math.exp(k * h["score"]) for h in hs]
        t = sum(w) or 1
        for h, x in zip(hs, w):
            p = x / t
            if not h["odds"]:
                continue
            ev = p * h["odds"] - 1
            if ev > min_ev:
                bets += 1
                if h["win"]:
                    hits += 1
                    ret += h["odds"] * 100
    return bets, hits, (ret / (bets * 100) if bets else 0.0)


def rule_table():
    if not os.path.exists(LEDGER):
        return []
    agg = {}
    for r in csv.DictReader(open(LEDGER, encoding="utf-8")):
        a = agg.setdefault(r["rule_id"], {"id": r["rule_id"], "src": r["source"],
                                          "conf": r["confidence"], "eff": float(r["effect"]),
                                          "races": 0, "n": 0, "top3": 0, "win": 0,
                                          "base": 0.0, "ret": 0.0})
        a["races"] += 1
        n = int(r["n_hit"])
        a["n"] += n
        a["top3"] += int(r["hit_top3"])
        a["win"] += int(r["hit_win"])
        a["base"] += float(r["base_top3_rate"]) * n
        a["ret"] += float(r["ret_hit"]) * n
    out = []
    for a in agg.values():
        n = max(1, a["n"])
        a["top3_rate"] = a["top3"] / n
        a["base_rate"] = a["base"] / n
        a["lift"] = a["top3_rate"] / a["base_rate"] if a["base_rate"] else 0
        a["ret_rate"] = a["ret"] / n
        out.append(a)
    return sorted(out, key=lambda x: -x["lift"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", action="store_true")
    ap.add_argument("--grade", action="store_true")
    ap.add_argument("--harville", action="store_true",
                    help="組み合わせ馬券用の λ・τ を較正する")
    a = ap.parse_args()

    records, rejected = load_records(a.grade)
    races = [r['horses'] for r in records]
    nh = sum(len(r) for r in races)
    print("=" * 74)
    print("較正データ: %d レース / %d 頭%s" % (len(races), nh, "（重賞のみ）" if a.grade else ""))
    print("  対象は旧engine.rule_scoreと確定単勝オッズ。現行AI印・発走前精度の実績ではない。")
    print("  除外: %dレース（確率集合欠落・同着等）" % len(rejected))
    for reason, count in sorted(collections.Counter(r['reason'] for r in rejected).items()):
        print("    %dR: %s" % (count, reason))
    if len(races) < 20:
        print("**データが少なすぎる。** 最低でも100レース、できれば300レース欲しい。")
        if not races:
            return
    print("=" * 74)

    k0 = loglik(races, 0.0)
    k, ll = best_k(races)
    n = len(races)
    print("\n■ k の較正（全データで候補選択。精度検証とは区別）")
    print("  k = 0.000（市場そのまま）  LL = %9.2f   1レースあたり %.4f" % (k0, k0 / n))
    print("  k = %.3f（最良）           LL = %9.2f   1レースあたり %.4f" % (k, ll, ll / n))
    gain = (ll - k0) / n
    print("  改善 = %+.4f / レース" % gain)
    if abs(k) < 0.02:
        print("  → **k がほぼ0。ルールは市場に対して情報を足していない。**")
    elif k < 0:
        print("  → **k が負。スコアが高い馬ほど走っていない＝ルールが逆向き。**")
        print("     符号を反転させるか、ルール自体を疑うべき。")
    else:
        print("  → スコアが高い馬ほど実際に勝っている。ただし下の回収率も見ること。")

    print("\n■ 単勝回収率の参考値（同じデータで選んだk=%.3f、確定オッズ）" % k)
    print("  %-10s %6s %6s %8s" % ("EV下限", "点数", "的中", "回収率"))
    for mev in (0.0, 0.1, 0.2, 0.5):
        b, h, r = payout_at(races, k, mev)
        print("  EV>%+.0f%%    %6d %6d %7.1f%%" % (mev * 100, b, h, r * 100))
    b, h, r = payout_at(races, 0.0, 0.0)
    print("  （参考）k=0 で EV>0: %d点 回収率 %.1f%%" % (b, r * 100))
    print("  ※ JRAの単勝控除率は約20%。回収率100%を継続的に超えなければ意味がない。")

    if a.split and len(races) >= 40:
        train_records, test_records = chronological_split(records)
        tr, te = [r['horses'] for r in train_records], [r['horses'] for r in test_records]
        if not tr or not te:
            print("\n■ 時系列検証できない（異なる開催日が2日以上必要）")
            return
        kt, _ = best_k(tr)
        print("\n■ 過学習チェック（過去%dRで学習 → 後続%dRで検証）" % (len(tr), len(te)))
        print("  学習日: %s〜%s / 検証日: %s〜%s" % (
            train_records[0]['date'], train_records[-1]['date'],
            test_records[0]['date'], test_records[-1]['date']))
        print("  学習側の最良k = %.3f" % kt)
        print("  検証側 LL: k=0 → %.4f / k=%.3f → %.4f（1レースあたり）" % (
            loglik(te, 0) / len(te), kt, loglik(te, kt) / len(te)))
        b, h, r = payout_at(te, kt, 0.0)
        print("  検証側 EV>0 の回収率: %.1f%%（%d点／的中%d）" % (r * 100, b, h))

    if a.harville:
        data = load_order(a.grade)
        print("\n■ Harville補正（組み合わせ馬券の2着・3着確率）の較正")
        print("  対象: %d レース（1-2-3着が揃っているもの）" % len(data))
        if len(data) < 30:
            print("  **データ不足。** 最低100レース欲しい。")
        if data:
            base = harville_ll(data, 1.0, 1.0)
            v, lam, tau = fit_harville(data)
            print("  λ=1.00 τ=1.00（素のHarville） LL = %9.2f  1レース %.4f" % (base, base / len(data)))
            print("  λ=%.2f τ=%.2f（最良）          LL = %9.2f  1レース %.4f" % (v and lam, tau, v, v / len(data)))
            print("  改善 = %+.4f / レース" % ((v - base) / len(data)))
            if lam < 0.95:
                print("  → λ<1。**素のHarvilleは人気馬の2着確率を過大評価している**（既知の癖）。")
                print("     補正しないと組み合わせ馬券の期待値が大きく歪む。")
            elif lam > 1.05:
                print("  → λ>1。人気馬は市場が思うより2着に来やすい。")

    rows = rule_table()
    if rows:
        print("\n■ ルール別の実績（複勝率とベースラインの比＝lift）")
        print("  %-38s %4s %5s %6s %6s %7s" % ("rule_id", "R数", "延頭", "複勝率", "lift", "単回収"))
        print("  " + "-" * 72)
        for x in rows:
            flag = "  ←効いていない" if x["lift"] < 1.0 and x["eff"] > 0 else ""
            print("  %-38s %4d %5d %5.1f%% %6.2f %6.1f%%%s" % (
                x["id"][:38], x["races"], x["n"], x["top3_rate"] * 100,
                x["lift"], x["ret_rate"] * 100, flag))
        print("  ※ effect が正なのに lift が 1.0 未満のルールは、買い材料として機能していない。")


if __name__ == "__main__":
    main()
