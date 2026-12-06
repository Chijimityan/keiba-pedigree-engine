"""近走の生数値から学ぶ市場残差モデル。標準ライブラリ・通信なし。

既存の成績7:血統3の参考点/印/消基準を変更しない研究用モデル。
特徴の作成とfit/predictを同じ関数にし、対象日以降の走を常に除く。
学習済みでも優位性の確認とは別。自動で本番の印・EVへ適用しない。
"""
import datetime as dt
import hashlib
import math
from pathlib import Path
import re

from race_fields import canonical_class, normalize_runs

VERSION = "raw-form-softmax-v1"
FEATURES = ("finish_percentile", "best_finish_percentile", "margin_per_km",
            "past_popularity_percentile", "near_condition_finish", "class_change",
            "finish_trend", "late_position_gain", "history_count", "days_since_start")
TIERS = {"新馬": 0, "未勝利": 0, "1勝": 1, "2勝": 2, "3勝": 3,
         "OP": 4, "L": 4, "GIII": 5, "GII": 6, "GI": 7}
RIDGE = .1


def feature_manifest():
    """正規化処理の変更も、同じモデルでの予測と混同しない。"""
    return {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
            for name in ("empirical_model.py", "race_fields.py")}


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def clip(x, lo, hi):
    return max(lo, min(hi, x))


def features(horse, context):
    """近5実出走の事実だけ。着差0の中止を0秒差の好走へ読み替えない。"""
    day = dt.date.fromisoformat(context["date"])
    runs = [r for r in normalize_runs(horse.get("past"), as_of=day.isoformat())
            if r["surface"] in ("芝", "ダート")][:5]
    tier = TIERS.get(canonical_class(context.get("race_name"), context.get("grade")))
    sums = {key: [0., 0.] for key in FEATURES}
    finishes = []
    for i, r in enumerate(runs):
        n, rank = r.get("n_field"), r.get("chakujun")
        status = r["result_status"]
        if not number(n) or n < 2 or status == "unknown":
            continue
        if status == "finished" and (not number(rank) or not 1 <= rank <= n):
            continue
        finish = 1 - 2 * (rank - 1) / (n - 1) if rank else -1.
        weight = .8 ** i
        finishes.append((finish, weight))
        values = {"finish_percentile": finish}
        pop = r.get("ninki")
        if number(pop) and 1 <= pop <= n:
            values["past_popularity_percentile"] = 1 - 2 * (pop - 1) / (n - 1)
        distance = r.get("distance")
        # DNF/失格の印字margin=0.0は計測値として使わない。
        if status == "finished" and number(r.get("margin")) and number(distance) and distance > 0:
            values["margin_per_km"] = clip(-r["margin"] / (distance / 1000), -2, 1) / 2
        if (r["surface"] == context.get("surface") and number(distance)
                and number(context.get("distance")) and abs(distance - context["distance"]) <= 200):
            values["near_condition_finish"] = finish
        old_tier = TIERS.get(r.get("class"))
        if old_tier is not None and tier is not None:
            values["class_change"] = clip(old_tier - tier, -2, 2) / 2
        passage = [int(x) for x in re.findall(r"\d+", str(r.get("passage") or ""))]
        if status == "finished" and passage and 1 <= passage[-1] <= n:
            values["late_position_gain"] = (passage[-1] - rank) / (n - 1)
        for key, value in values.items():
            sums[key][0] += weight * value
            sums[key][1] += weight
    # 2走ぶん中立の事前値へ縮める。欠測は観測なしとして0に留め、頭数を別特徴へ。
    out = {key: total / (weight + 2) for key, (total, weight) in sums.items()}
    if finishes:
        out["best_finish_percentile"] = max(v for v, _ in finishes) * len(finishes) / (len(finishes) + 2)
        if len(finishes) >= 2:
            previous = sum(v * w for v, w in finishes[1:]) / sum(w for _, w in finishes[1:])
            out["finish_trend"] = (finishes[0][0] - previous) / 2
    out["history_count"] = len(runs) / 5
    out["days_since_start"] = (min((day - dt.date.fromisoformat(runs[0]["date"])).days, 180) / 180
                               if runs else 0.)
    return [out[key] for key in FEATURES]


def centered(vectors):
    if not vectors or any(len(x) != len(FEATURES) or any(not number(v) for v in x) for x in vectors):
        raise ValueError("完全な有限特徴ベクトルが必要")
    means = [sum(x[j] for x in vectors) / len(vectors) for j in range(len(FEATURES))]
    return [[x[j] - means[j] for j in range(len(FEATURES))] for x in vectors]


def design(race, scales):
    return [[clip(v / s, -5, 5) for v, s in zip(x, scales)]
            for x in centered([h["x"] for h in race["horses"]])]


def probabilities(prior, vectors, beta):
    if len(prior) != len(vectors) or not prior or any(not number(p) or p <= 0 for p in prior):
        raise ValueError("全出走馬の正の市場確率が必要")
    logits = [math.log(p) + sum(b * v for b, v in zip(beta, x)) for p, x in zip(prior, vectors)]
    peak = max(logits)
    weights = [math.exp(v - peak) for v in logits]
    total = math.fsum(weights)
    return [v / total for v in weights]


def _solve(matrix, rhs):
    """小さな正則化Hessian用のピボット付き消去。"""
    a = [list(row) + [b] for row, b in zip(matrix, rhs)]
    n = len(rhs)
    for j in range(n):
        pivot = max(range(j, n), key=lambda i: abs(a[i][j]))
        a[j], a[pivot] = a[pivot], a[j]
        if abs(a[j][j]) < 1e-14:
            raise ValueError("特異な学習行列")
        divisor = a[j][j]
        a[j] = [x / divisor for x in a[j]]
        for i in range(n):
            if i != j:
                factor = a[i][j]
                a[i] = [v - factor * w for v, w in zip(a[i], a[j])]
    return [row[-1] for row in a]


def fit(races, *, use_market=True):
    if not races:
        raise ValueError("学習レースがない")
    dim = len(FEATURES)
    centered_rows = [x for r in races for x in centered([h["x"] for h in r["horses"]])]
    scales = [math.sqrt(sum(x[j] ** 2 for x in centered_rows) / len(centered_rows)) or 1. for j in range(dim)]
    data = []
    for r in races:
        wins = [i for i, h in enumerate(r["horses"]) if h["finish"] == 1]
        if len(wins) != 1:
            raise ValueError("学習は単一勝者の全出走馬が必要")
        data.append(([h["p"] if use_market else 1 / len(r["horses"]) for h in r["horses"]],
                     design(r, scales), wins[0]))
    def objective(beta, derivatives=False):
        value = RIDGE * sum(b * b for b in beta) / 2
        grad = [RIDGE * b for b in beta]
        hessian = [[RIDGE * (a == b) for b in range(dim)] for a in range(dim)]
        for prior, xs, winner in data:
            q = probabilities(prior, xs, beta)
            value -= math.log(max(q[winner], 1e-300)) / len(data)
            if derivatives:
                mean = [sum(p * x[j] for p, x in zip(q, xs)) for j in range(dim)]
                for a in range(dim):
                    grad[a] += (mean[a] - xs[winner][a]) / len(data)
                    for b in range(dim):
                        hessian[a][b] += sum(p * (x[a] - mean[a]) * (x[b] - mean[b]) for p, x in zip(q, xs)) / len(data)
        return (value, grad, hessian) if derivatives else value
    beta = [0.] * dim
    converged = False
    for iteration in range(50):
        value, grad, hessian = objective(beta, True)
        if max(abs(g) for g in grad) < 1e-8:
            converged = True
            break
        step = _solve(hessian, grad)
        rate = 1.
        while rate > 1e-8:
            new = [b - rate * s for b, s in zip(beta, step)]
            if objective(new) < value:
                beta = new
                break
            rate /= 2
        else:
            break
    return {"version": VERSION, "features": list(FEATURES), "ridge": RIDGE,
            "feature_code_sha256": feature_manifest(),
            "beta": beta, "scales": scales, "use_market": use_market,
            "train_races": len(races), "train_through": max(r["date"] for r in races),
            "converged": converged, "iterations": iteration + 1,
            "approved_for_live": False, "status": "research_only"}


def predict(race, model):
    if (model.get("version") != VERSION or model.get("features") != list(FEATURES)
            or model["train_through"] >= race["date"]):
        raise ValueError("モデル版・特徴・学習締切が不正")
    prior = [h["p"] if model["use_market"] else 1 / len(race["horses"]) for h in race["horses"]]
    return probabilities(prior, design(race, model["scales"]), model["beta"])
