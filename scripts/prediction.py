"""主予想と参考点を分離する。後続検証で優位性のない確率補正は採用しない。

確率は全出走馬の単勝オッズの逆数を正規化するだけ。
これは市場基準であり、AI独自の優位性・利益を意味しない。
馬の識別はkey、馬番はオッズとの結合にのみ使う。
"""
import math

METHOD = "market-baseline-v1"
VOID = {"cancelled", "excluded"}
MARKS = ("◎", "○", "▲", "△", "☆")


def active(horse):
    return horse.get("runner_status", "entered") not in VOID


def states_known(horses):
    """旧保存の状態欄なしは互換扱い。明示された解析不能は出走と断定しない。"""
    return all(h.get("runner_status", "entered") in ("entered", "cancelled", "excluded")
               for h in horses)


def market_order(runners, odds=None):
    """単勝が同じ表示のときは配信人気順。全頭分の順位がない旧形式は従来の馬番順。"""
    def quote(h):
        return odds[h["umaban"]] if odds is not None else h
    rank = {h["umaban"]: quote(h).get("ninki" if odds is not None else "win_ninki") for h in runners}
    valid = (all(type(n) is int for n in rank.values())
             and set(rank.values()) == set(range(1, len(runners) + 1)))
    return sorted(runners, key=lambda h: (quote(h)["odds"],
                                          rank[h["umaban"]] if valid else int(h["umaban"])))


def forecast(horses, odds, odds_meta=None):
    """(key別予想, レース品質情報)。欠測馬を落として再正規化しない。"""
    meta = {"method": METHOD, "label": "市場基準", "ready": False,
            "independent_edge_validated": False, "odds_status": (odds_meta or {}).get("status"),
            "withdrawn": sum(not active(h) for h in horses)}
    if not states_known(horses):
        meta['reason'] = '出走状態が未確認の馬がいます。出馬表を再同期してください'
        return {}, meta
    if (odds_meta or {}).get("status") == "yoso":
        meta.update(provisional=True, reason="前日予想オッズは市場実測ではないため、主予想は当日オッズ待ちです")
        return {}, meta
    keys = [h.get("key") or h.get("horse_id") for h in horses]
    entered = [h for h in horses if active(h)]
    numbers = [h.get("umaban") for h in entered]
    if not keys or not all(keys) or len(set(keys)) != len(keys):
        meta["reason"] = "馬IDが未取得または重複しています"
        return {}, meta
    if not numbers or not all(numbers) or len(set(numbers)) != len(numbers):
        meta["reason"] = "馬番が未確定または重複しています"
        return {}, meta
    # 取消・除外の馬にも netkeiba は 999.9 などのオッズを返す（2026-10-25 京都3R）。照合から外す。
    # 出走する馬のオッズが欠けているとき・余計な馬番があるときは引き続き止める。
    withdrawn = {h.get("umaban") for h in horses if not active(h) and h.get("umaban")}
    if set(numbers) != {u for u in odds if u not in withdrawn}:
        meta["reason"] = "全出走馬のオッズが揃っていません。取消状況を含め再同期してください"
        return {}, meta
    values = [odds[u].get("odds") for u in numbers]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or
           not math.isfinite(v) or v < 1 for v in values):
        meta["reason"] = "有効な単勝オッズが揃っていません"
        return {}, meta
    total = math.fsum(1 / v for v in values)
    ranked = market_order(entered, odds)
    tied = len(ranked) > 1 and odds[ranked[0]["umaban"]]["odds"] == odds[ranked[1]["umaban"]]["odds"]
    out = {}
    for i, h in enumerate(ranked):
        key = h.get("key") or h.get("horse_id")
        p = (1 / odds[h["umaban"]]["odds"]) / total
        out[key] = {"key": key, "umaban": h["umaban"], "name": h["name"],
                    "mark": MARKS[i] if i < len(MARKS) else "", "rank": i + 1,
                    "pts": p * 100, "p_win": p, "method": METHOD,
                    "kill": 0, "ana": False,
                    "why": ["単勝市場を正規化した勝率 %.1f%%" % (p * 100),
                            "成績・血統の参考点による確率補正は未採用"]}
    meta.update(ready=True, reason=None, n_runners=len(ranked), top_tied=tied,
                provisional=(odds_meta or {}).get("status") == "yoso",
                top_probability=out[ranked[0].get("key") or ranked[0].get("horse_id")]["p_win"])
    return out, meta
