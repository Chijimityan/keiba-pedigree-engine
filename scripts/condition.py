"""「好走した時の状態」と今を比べる。

考え方（ユーザー指定 2026-09-11）:
    その馬が**好走した時の馬体重・調教**を基準にして、今回がそこに近いかを見る。
    馬の絶対的な良し悪しではなく、**その馬自身のベスト状態からの距離**で測る。

馬体重は shutuba_past から既に取れている（追加取得は不要）。
調教は netkeiba の仕様上、**GIは前々日13時・それ以外は前日13時**公開。
しかも短評・評価・調子偏差値はプレミアム会員向けなので、無料で取れるのはタイムのみ。
"""
import statistics
from race_fields import is_start, finite_number


def weight_profile(past, good_max=3):
    """過去走の馬体重を「好走時」と「凡走時」に分けて集計する。

    good_max: 何着以内を好走とみなすか（既定は3着以内）
    """
    runs = [dict(x, weight=finite_number(x.get("weight"), integer=True, positive=True),
                 chakujun=finite_number(x.get("chakujun"), integer=True, positive=True),
                 weight_diff=finite_number(x.get("weight_diff"), integer=True))
            for x in past if is_start(x) and finite_number(x.get("weight"), integer=True, positive=True)]
    good = [x for x in runs if x.get("chakujun") and x["chakujun"] <= good_max]
    bad = [x for x in runs if x.get("chakujun") and x["chakujun"] > good_max]
    out = {"n_runs": len(runs), "n_good": len(good), "n_bad": len(bad)}
    if good:
        w = [x["weight"] for x in good]
        out["good_weight_mean"] = round(statistics.mean(w), 1)
        out["good_weight_min"] = min(w)
        out["good_weight_max"] = max(w)
        out["good_detail"] = [(x["date"], x["chakujun"], x["weight"], x["weight_diff"]) for x in good]
    if bad:
        w = [x["weight"] for x in bad]
        out["bad_weight_mean"] = round(statistics.mean(w), 1)
    if runs:
        out["last_weight"] = runs[0]["weight"]
        out["last_weight_diff"] = runs[0]["weight_diff"]
    # 好走時と凡走時で体重帯が分かれているか
    if good and bad and len(good) >= 2 and len(bad) >= 2:
        gap = out["good_weight_mean"] - out["bad_weight_mean"]
        out["weight_gap"] = round(gap, 1)
        out["weight_signal"] = ("好走時は重め" if gap >= 4 else
                                "好走時は軽め" if gap <= -4 else "体重差なし")
    return out


def judge(prof, today_weight=None):
    """今回の馬体重が『好走時の体重帯』に入っているか。
    当日発表なので today_weight は直前まで None になる。"""
    if not prof.get("n_good"):
        return {"status": "好走実績なし", "in_range": None}
    lo, hi = prof["good_weight_min"], prof["good_weight_max"]
    if today_weight is None:
        return {"status": "当日の馬体重待ち", "good_range": [lo, hi],
                "good_mean": prof["good_weight_mean"], "in_range": None}
    inr = lo - 4 <= today_weight <= hi + 4        # ±4kgまでは許容
    return {"status": "好走時の体重帯に入っている" if inr else "好走時の体重帯から外れている",
            "good_range": [lo, hi], "good_mean": prof["good_weight_mean"],
            "today": today_weight, "diff_from_mean": round(today_weight - prof["good_weight_mean"], 1),
            "in_range": inr}
