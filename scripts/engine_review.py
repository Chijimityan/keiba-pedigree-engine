"""血統の参考評価で根拠の薄い消し材料を区別し、市場との食い違いを表示する。"""
import re

from race_fields import norm


def juvenile(h):
    return bool(re.fullmatch(r"[牡牝セ騸]\s*2", norm(h.get("sexage"))))


def first_dirt(h):
    """2歳の中央初ダート。直近5走が芝だけでも、新馬から追えない馬は断定しない。"""
    if not juvenile(h) or h.get("race_surface") != "ダート" or h.get("past_abroad"):
        return False
    # engine.apply_rules が取消・除外・対象日以降を除き、新しい順に正規化済み。
    rows = h.get("past") or []
    if not rows or len(rows) != h.get("n_past") or rows[-1].get("class") != "新馬":
        return False
    runs = (h.get("form_rating") or {}).get("runs")
    if isinstance(runs, int) and runs > len(rows):
        return False
    return all(r.get("surface") == "芝" for r in rows)


def single_weight(h):
    return juvenile(h) and (h.get("weight") or {}).get("n_good") == 1


def sparse_sire(h):
    return juvenile(h) and (h.get("sire_book") or {}).get("base_source") == "too_few"


def annotate(runners, formmap, market):
    """market は出走状態・全馬の単勝を照合済みの発売中予想だけ。得点・印決定後の注記。"""
    ordered = sorted(formmap.values(), key=lambda x: (-x["pts"], int(x["umaban"]) if str(x.get("umaban") or "").isdigit() else 0))
    ranks = {x["key"]: i for i, x in enumerate(ordered, 1)}
    for h in runners:
        key = h.get("key") or h.get("horse_id")
        score = formmap.get(key)
        if not score:
            continue
        score.pop("review", None)
        rank = ranks[key]
        pop = (market.get(key) or {}).get("rank")
        top = type(pop) is int and 1 <= pop <= 4
        conflict = top and (rank - pop >= 5 or score["mark"] == "消")
        switch = first_dirt(h)
        # 少なくとも3走で従来の距離による除外が発生。少ない走数でも人気上位は注意を表示。
        if not (conflict or (switch and (top or h["n_past"] >= 3))):
            continue
        reasons = []
        if conflict:
            reasons.append("人気上位でも血統評価は消" if score["mark"] == "消" else "人気より血統評価が5位以上低い")
        if switch:
            reasons.append(f"中央の初ダート。近走評価は芝{h['n_past']}走が根拠")
        if single_weight(h) and (h.get("weight_judge") or {}).get("in_range") is not None:
            reasons.append("好走時の馬体重は1走分で判定を保留")
        if sparse_sire(h):
            b = h["sire_book"]
            n = b.get("base_starts")
            size = f"{n}走" if n else "少数"
            dist = b.get("distance") or {}
            detail = ""
            if dist.get("n") and dist.get("top3") is not None:
                detail = f"、同距離帯は{dist['n']}走で3着内{dist['top3']:.0%}"
            reasons.append(f"父{b.get('name') or h.get('sire') or '未確認'}の{h.get('race_surface') or '同じ路面'}は{size}{detail}（参考）")
        score["review"] = dict(reasons=reasons, market_rank=pop, engine_rank=rank)
