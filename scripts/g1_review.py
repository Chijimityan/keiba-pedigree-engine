"""GⅠの軸の選択理由、比較用の相手同士の馬連、結果の切り分け。印や標準配分は変えない。"""
from pnl import G1_RACE_YEN

VERSION = "g1-review-20261216-v1"
NEEDED = {"馬単": 1, "馬連": 2, "ワイド": 3}
REASONS = ("outside", "position", "partner", "short", "even", "profit")


def axis_check(runners, entries, ticket, trend_key, sire_key):
    """全頭の単勝を固定して、レース条件と父・コース補正を片方ずつ外した場合を示す。"""
    market = sorted(runners, key=lambda h: h["win_ninki"])
    first, second = market[:2]
    head = entries[0]
    axis = next(h for h in market if h["key"] == head["key"])
    favorite = next(e for e in entries if e["key"] == first["key"])
    # 単勝の表示は0.1倍刻み。浮動小数の丸めで1.5倍の境界をまたがない。
    a, b = (round(h["odds"] * 10) for h in (first, second))
    reason = ("same" if first["key"] == axis["key"] else
              "rules" if len(favorite["fails"]) > len(head["fails"]) else "factor")
    return dict(version=VERSION, axis=axis["key"], favorite=first["key"], second=second["key"],
                axis_pop=axis["win_ninki"], axis_price=axis["odds"], first_price=first["odds"],
                second_price=second["odds"], close=2*b < 3*a, reason=reason, ticket=ticket,
                needed=NEEDED[ticket], trend=trend_key, sire=sire_key)


def pair_trial(ordered_keys, ticket):
    """相手5頭の標準案と同じ2万円。本線から各2千円を相手1・2位の馬連へ移す仮想案。"""
    if len(ordered_keys) < 6 or ticket not in NEEDED or G1_RACE_YEN != 20000:
        return None
    return dict(version=VERSION, keys=list(ordered_keys[:6]), ticket=ticket,
                units=[50, 50, 20, 20, 20], pair_ticket="馬連", pair_units=40)


def outcome(ticket, finish, paid):
    """的中時は損益、外れは軸の着順→券種が要求する着順→相手の順で1つに分類する。"""
    if paid > 0:
        return "profit" if paid > G1_RACE_YEN else "even" if paid == G1_RACE_YEN else "short"
    if finish not in (1, 2, 3):
        return "outside"
    return "position" if finish > NEEDED[ticket] else "partner"
