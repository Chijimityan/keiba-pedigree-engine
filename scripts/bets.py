"""各式別の市場オッズを独立に印で傾け、期待値と掛け金を求める。

evaluate は単勝から組合せ確率を作らない。triple_dist / aggregate は過去の
検証用の補助関数で、現在の期待値計算経路では使用しない。
ワイドの確率は通常3組的中する周辺確率の近似。複数券の同時分布は未推定。
"""
import itertools, os, json, math

# 較正済みの λ・τ。data/harville.json に置く（コードに直書きしない）
_CAL = None


def calibrated():
    """(lam, tau, meta) を返す。未較正なら (1.0, 1.0, None)"""
    global _CAL
    if _CAL is None:
        p = os.path.join(os.path.expanduser("~/keiba"), "data", "harville.json")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                _CAL = json.load(f)
        else:
            _CAL = {}
    return _CAL.get("lam", 1.0), _CAL.get("tau", 1.0), (_CAL or None)

TYPE_NAME = {"1": "単勝", "2": "複勝", "3": "枠連", "4": "馬連",
             "5": "ワイド", "6": "馬単", "7": "三連複", "8": "三連単"}
RANGED = {"2", "5"}          # 複勝・ワイドはオッズが幅を持つ（低い方を使う＝保守的）


def triple_dist(p, lam=None, tau=None):
    if lam is None or tau is None:
        cl, ct, _ = calibrated()
        lam = cl if lam is None else lam
        tau = ct if tau is None else tau
    """{馬番: 勝率} → {(a,b,c): 確率}。Harville（Lo–Bacon–Shone補正つき）。"""
    ids = [k for k, v in p.items() if v > 0]
    n = len(ids)
    if n < 3:
        return {}
    pw = {i: p[i] for i in ids}
    pl = {i: p[i] ** lam for i in ids}
    pt = {i: p[i] ** tau for i in ids}
    sum_l = sum(pl.values())
    sum_t = sum(pt.values())
    out = {}
    for a in ids:
        da = sum_l - pl[a]
        if da <= 0:
            continue
        for b in ids:
            if b == a:
                continue
            pab = pw[a] * (pl[b] / da)
            dt = sum_t - pt[a] - pt[b]
            if dt <= 0:
                continue
            for c in ids:
                if c == a or c == b:
                    continue
                out[(a, b, c)] = pab * (pt[c] / dt)
    s = sum(out.values())
    if s > 0:
        for k in out:
            out[k] /= s
    return out


def key2(x, y):
    return "%02d%02d" % (int(x), int(y))


def key3(x, y, z):
    return "%02d%02d%02d" % (int(x), int(y), int(z))


def all_probs(p, waku, lam=None, tau=None):
    """全式別の的中確率。戻り値 {式別コード: {組み合わせキー: 確率}}"""
    tri = triple_dist(p, lam, tau)
    P = {t: {} for t in TYPE_NAME}
    add = lambda t, k, v: P[t].__setitem__(k, P[t].get(k, 0.0) + v)
    for (a, b, c), q in tri.items():
        add("1", "%02d" % int(a), q)                             # 単勝
        for x in (a, b, c):
            add("2", "%02d" % int(x), q)                         # 複勝
        wa, wb = waku.get(a), waku.get(b)
        if wa and wb:
            add("3", key2(*sorted((wa, wb), key=int)), q)        # 枠連
        add("4", key2(*sorted((a, b), key=int)), q)              # 馬連
        add("6", key2(a, b), q)                                  # 馬単
        for x, y in itertools.combinations((a, b, c), 2):        # ワイド
            add("5", key2(*sorted((x, y), key=int)), q)
        add("7", key3(*sorted((a, b, c), key=int)), q)           # 三連複
        add("8", key3(a, b, c), q)                               # 三連単
    return P


def top3_probs(p, lam=None, tau=None):
    """3着以内の確率 {"01": 確率}。all_probs(p, waku)["2"]（複勝）と同じ値を、同じ順番で足して作る。

    答え合わせ（evaluate_predictions.market_adjusted）は複勝の列しか使わないのに、全式別の表を作って
    1回に約0.07秒かかっていた（351レースで約25秒、2026-11-09）。足す順番が同じなので小数の最後の桁まで一致する。
    """
    out = {}
    for (a, b, c), q in triple_dist(p, lam, tau).items():
        for x in (a, b, c):
            k = "%02d" % int(x)
            out[k] = out.get(k, 0.0) + q
    return out


def _normalize(weights, mass=1.0):
    """正の重みを所定の確率総量へ。各券の上限は1、余剰は他へ配る。

    ワイドは通常3組的中するため周辺確率の総量が3になる。
    これは周辺確率の近似であり、券どうしの共同分布を推定するものではない。
    """
    pending = {key: v for key, v in weights.items() if math.isfinite(v) and v > 0}
    if not pending or len(pending) < mass:
        return {}
    result = {}
    while pending:
        scale = mass / sum(pending.values())
        capped = [key for key, v in pending.items() if v * scale >= 1.0]
        if not capped:
            result.update((key, v * scale) for key, v in pending.items())
            break
        for key in capped:
            result[key] = 1.0
            del pending[key]
        mass -= len(capped)
    return result


def market_probs(table, mass=1.0):
    """その式別のオッズから市場の確率を作る（控除率を除く）。

    q = (1/オッズ) / Σ(1/オッズ)
    こうすると q × オッズ = 1 - 控除率 になり、印を付けなければ
    **全ての買い目の期待値がちょうど控除率ぶんのマイナス**になる。これが正しい基準。
    """
    inv = {}
    for key, o in table.items():
        d = o["low"]
        if d and math.isfinite(d) and d >= 1.0:
            inv[key] = 1.0 / d
    tot = sum(inv.values())
    if tot <= 0:
        return {}
    return _normalize(inv, mass)


def _members(t, key, waku_of):
    """組み合わせキーに含まれる馬番を返す。枠連は枠番なので馬番に展開する。"""
    if t == "3":
        w1, w2 = key[:2], key[2:]
        return [u for u, w in waku_of.items() if w and ("%02d" % int(w)) in (w1, w2)]
    return [str(int(key[i:i + 2])) for i in range(0, len(key), 2)]


def expected_keys(t, ids, waku):
    """発売対象馬から必要なオッズの組合せを列挙する。欠落市場を正規化しない。"""
    ids = sorted(ids, key=int)
    if t == "1":
        return {"%02d" % int(u) for u in ids}
    if t == "3":
        return {key2(*sorted((waku[a], waku[b]), key=int))
                for a, b in itertools.combinations(ids, 2) if waku.get(a) and waku.get(b)}
    n = 3 if t in ("7", "8") else 2
    combinations = itertools.permutations(ids, n) if t in ("6", "8") else itertools.combinations(ids, n)
    return {"".join("%02d" % int(u) for u in parts) for parts in combinations}


def evaluate(p_marks, waku, odds, names=None, k=0.35, mark_score=None, exclude=None):
    """全式別の期待値を出す。

    **確率はその式別の市場オッズから作る。** 単勝オッズからHarvilleで組み立てて
    馬連オッズと比べる、というやり方はしない。単勝と馬連は別の市場で、
    モデルのズレがそのまま「期待値プラス」に化けてしまうため
    （実測で馬連の期待値が +500% を超えるなど、明らかな誤差が出た）。

    印は、その買い目に含まれる馬の印スコアの**平均**で市場を傾ける:
        p = q_market × exp(k × mean(印スコア)) / 正規化
    **合計ではなく平均**にするのが要点。合計にすると、◎と○の2頭を買う馬連が
    exp(k×5) で傾き、◎1頭の単勝 exp(k×3) より強く効いてしまう。
    「1番が来ると思う」だけなのに1-5の組み合わせまで過大評価される、という歪みが出る。
    平均にすれば、確信度は1頭ぶんの尺度に揃う。
    印を1つも付けなければ p = q_market となり、期待値は控除率ぶんのマイナスに揃う。

    exclude（消しの馬番）は**確率計算のあとで買い目を落とすだけ**。
    先に除いて正規化し直すと、残った買い目の確率が水増しされて期待値が
    勝手にプラスへ動く。消しは「買わない」の意思表示であって、
    残りの馬券が儲かる根拠にはならないので、数字は市場のまま動かさない。
    """
    import math
    names = names or {}
    mark_score = mark_score or {}
    rows = []
    for t, table in odds.items():
        if t not in TYPE_NAME:
            continue
        # 1レースで当たる組の数：ワイドは3組、複勝は8頭以上なら3頭・7頭以下なら2頭（2026-11-09 修正。以前は複勝も1で、
        # 確率が本来の1/3〜1/2になり期待値が大きくマイナスに出ていた。複勝は既定の計算対象外なので画面には出ていない）
        mass = 3.0 if t == "5" else ((3.0 if len(table) >= 8 else 2.0) if t == "2" else 1.0)
        q = market_probs(table, mass)
        if not q:
            continue
        tilt, keep = {}, {}
        for key, qq in q.items():
            mem = _members(t, key, waku)
            if not mem:
                continue
            sc = sum(mark_score.get(u, 0.0) for u in mem) / len(mem)
            tilt[key] = qq * math.exp(k * sc)
            keep[key] = mem
        probabilities = _normalize(tilt, mass)
        if not probabilities:
            continue
        for key, v in tilt.items():
            o = table[key]
            dec = o["low"]
            if not dec or dec < 1.0:
                continue
            prob = probabilities[key]
            ev = prob * dec - 1.0
            f = ev / (dec - 1.0) if dec > 1.0 else 0.0
            rows.append({
                "type": t, "type_name": TYPE_NAME[t], "key": key,
                "label": label_of(t, key, names),
                "prob": prob, "q_market": q[key], "odds": dec,
                "odds_high": o["high"] if t in RANGED else None,
                "ninki": o.get("ninki"), "ev": ev, "kelly": max(0.0, f),
                "members": keep[key],
            })
    if exclude:
        ex = {str(int(u)) for u in exclude if str(u).strip().isdigit()}
        rows = [r for r in rows if not (ex & {str(int(u)) for u in r["members"]})]
    rows.sort(key=lambda r: -r["ev"])
    return rows


def label_of(t, key, names):
    """組み合わせキーを読める形に。names は {馬番: 馬名}"""
    nm = lambda u: names.get(str(int(u)), str(int(u)))
    if t in ("1", "2"):
        return "%s %s" % (int(key), nm(key))
    if t == "3":
        return "%d-%d 枠" % (int(key[:2]), int(key[2:]))
    parts = [key[i:i + 2] for i in range(0, len(key), 2)]
    sep = "→" if t in ("6", "8") else "-"
    return sep.join("%d %s" % (int(x), nm(x)) for x in parts)


# 同時に複数当たりうる式別（複勝は3頭、ワイドは3組が的中する）
MULTI_HIT = {"2", "5"}


def stake_plan(rows, budget, unit=100, fraction=0.25, max_bets=30, min_ev=0.0,
               types=None, spend_all=False):
    """買い目と金額を決める。

    fraction はケリー基準の何割を張るか（既定0.25）。ケリーそのままは振れ幅が
    大きすぎるので、実務では1/4程度に落とすのが通例。
    spend_all=True なら、期待値プラスの買い目に**予算を使い切る**形で配分する
    （式別を選んで「いくら買えばいいか」を知りたい用途向け）。
    """
    cand = [r for r in rows
            if r["ev"] > min_ev and r["kelly"] > 0 and (types is None or r["type"] in types)]
    cand = cand[:max(0, max_bets)]
    plan = []
    if not cand:
        return plan, 0
    tot = sum(r["kelly"] for r in cand)
    if tot <= 0:
        return plan, 0
    if not spend_all:
        # 相対配分にすると微小な優位性でも予算の25%を使ってしまう。
        # 各券の1/4ケリーを上限とし、100円未満は買わない。
        scale = min(1.0, 1.0 / (fraction * tot)) if fraction * tot > 0 else 0.0
        for r in cand:
            amount = int((max(0, budget) * fraction * r["kelly"] * scale) // unit) * unit
            if amount >= unit:
                plan.append(dict(r, stake=amount))
        return plan, sum(x["stake"] for x in plan)
    pool = budget if spend_all else budget * fraction
    if pool < unit:
        return [], 0
    cand = cand[:int(pool // unit)]
    tot = sum(r["kelly"] for r in cand)
    allocations = []
    for r in cand:
        amt = int((pool * (r["kelly"] / tot)) // unit) * unit
        allocations.append(dict(r, stake=amt))
    # 端数を期待値が高い順に積む
    spent = sum(x["stake"] for x in allocations)
    i = 0
    while allocations and pool - spent >= unit:
        allocations[i % len(allocations)]["stake"] += unit
        spent += unit
        i += 1
    plan = [x for x in allocations if x["stake"] >= unit]
    return plan, sum(x["stake"] for x in plan)


def plan_summary(plan):
    """その買い方の見込み。**投資額・期待回収・的中確率**を出す。

    単勝/枠連/馬連/馬単/三連複/三連単 は同時に1点しか当たらないので
    的中確率 = 買った組み合わせの確率の合計。
    複勝・ワイドは同時に複数当たるため、確率の合計は「期待的中本数」になる。
    """
    if not plan:
        return None
    spend = sum(x["stake"] for x in plan)
    ret = sum(x["prob"] * x["odds"] * x["stake"] for x in plan)
    types = {x["type"] for x in plan}
    p_any = sum(x["prob"] for x in plan)
    multi = len(types) > 1 or bool(types & MULTI_HIT)
    return {
        "n_bets": len(plan), "spend": spend,
        "expected_return": round(ret, 1),
        "expected_profit": round(ret - spend, 1),
        "roi": round(ret / spend - 1, 4) if spend else None,
        "hit_prob": None if multi and len(plan) > 1 else round(min(p_any, 1.0), 4),
        "expected_hits": round(p_any, 3),
        "best": max(plan, key=lambda x: x["ev"]),
        "max_payout": None if multi and len(plan) > 1 else round(max(x["odds"] * x["stake"] for x in plan), 0),
    }
