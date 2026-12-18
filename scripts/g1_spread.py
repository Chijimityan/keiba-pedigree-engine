"""平地GⅠの比較案。前走GⅠ込みの相手順位を使い、券種を保ったまま2万円を配分する。"""
from pnl import G1_RACE_YEN

VERSION = "g1-spread-20261216-v1"
DEFAULT_WIDTH = 5


def allocations(width):
    """100円単位。本線2頭に7割、残りを均等配分する。"""
    if type(width) is not int or not 4 <= width <= 6:
        raise ValueError("相手は4〜6頭")
    return [70, 70] + [60 // (width - 2)] * (width - 2)


def build(entries, ticket):
    """全頭の発走前保存用と、同じ予算で幅を比べる表示用。手動の選択で検証条件を変えない。"""
    n = len(entries)
    if G1_RACE_YEN != 20000 or n < 5 or ticket not in ("馬単", "馬連", "ワイド"):
        return None
    if any(not isinstance(e.get("partner_check"), dict)
           or type(e["partner_check"].get("rank")) is not int
           or e["partner_check"].get("ticket") != ticket for e in entries):
        return None
    ordered = sorted(entries, key=lambda e:e["partner_check"]["rank"])
    if (ordered[:2] != entries[:2] or len({e["key"] for e in entries}) != n or
            any(e["partner_check"]["rank"] != i for i, e in enumerate(ordered, 1))):
        return None
    width = min(DEFAULT_WIDTH, n-1)
    options = {str(w):allocations(w) for w in range(4, min(6,n-1)+1)}
    units = [0] + options[str(width)]
    checks = {e["key"]:dict(version=VERSION, rank=i+1, ticket=ticket, width=width,
                            units=units[i] if i < len(units) else 0)
              for i,e in enumerate(ordered)}
    return checks, dict(version=VERSION, width=width, budget=G1_RACE_YEN, options=options)
