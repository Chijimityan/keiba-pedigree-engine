"""参加レースと買い方の固定候補。取得・投票・金額配分・確率の補正はしない。

v2（2026-10-31）：人気集中の軸候補は単勝の形だけで決め、相手は単勝の2・3番人気。
資料・近走の確認で軸を外すのをやめ、資料は参考の一文にした。点検は debug/2026-10-31/improve/REPORT.md
（相手を参考総合点で選ぶと同じ30Rで馬連の的中5回・人気順なら13回。確認で外れた1番人気も3着内の率は同じか上）。
v3（2026-11-03）：人気集中の相手を単勝の2〜4番人気（3点）に。同じ条件のレースで3つの期間とも回収が上がった
（馬単 2点→3点 64.9→74.2%・69.3→74.8%・84.8→91.9%、通し530Rで72.0→79.3%、的中25→35%）。それでも100%未満。
1番人気のオッズの帯は期間で良し悪しが入れ替わるので変えない。点検は debug/2026-11-03/umatan-tune/。
v4（2026-11-09）：ユーザー「回収率が100に近づくようにしたい」。人気集中（軸は同じ条件）の相手を、単勝の2〜4番人気（3点）から
**力の点（近走×相手の強さ）の上位2頭（2点）**に。1番人気が抜けて強いと2着争いは混戦になり、人気の順番より力の点の方が
2着を当て、しかも配当は人気順で付くので割に合う。2026/1〜11/1の条件に合う379Rで 馬連 82.6%→103.1%（95%の範囲82〜126%）、
馬単 81.0%→92.8%、期間ごと（1〜4月・5〜6/20・6/21〜11/1）に馬連 86・124・115%、11/7〜8の12R（発走前のオッズ）で 60→79%。
新馬戦・力の点がそろわないレースは相手を選べないので見送り。点検は debug/2026-11-09/roi100/。
v5（2026-11-10 夜）：ユーザー「回収率を１００にしたい」「今のアプリをより精度高くして欲しいの」。v4 を決めたときに見ていない年（2025年の481R）で確かめると、
力の点の上位2頭の馬連は76.9%・来た回数は見込みの1.01倍（2026年は103%・1.18倍）で、上乗せは出なかった。相手を単勝の2〜4番人気（3点）に戻した
（2年とも82〜83%・的中45〜50%）。新馬戦・力の点がそろわないレースは確かめに入っていないので見送りのまま。点検は debug/2026-11-10/oos/。
同じ日の夜（11/9）、確定の馬連・馬単オッズ（本線Aの379R）と比べた（debug/2026-11-09/ev-method/）：この組が来た回数はオッズの見込みの
1.18倍で、100%に要る1.30倍（馬単1.34倍）に届かず、実力は9割台（103%は配当の大きい当たりの分が大きい）。AXIS_RECORD をこの見立てに直した。
"""
import math
import datetime
from itertools import permutations

VERSION = "participation-research-v5"
# 人気集中の型の過去の実績（2026-01-01〜11-01、条件に合う379R、確定オッズ・実際の払戻。debug/2026-11-09/roi100/final_numbers.txt）
AXIS_RECORD = ("相手=人気2〜4番の馬連3点は 2025年の481Rで的中45%・回収82%、2026年の379Rで的中50%・回収83%（馬単1着固定3点は82%・81%）。"
               "力の点の上位2頭（2点）は2026年に103%だったが、そのあと取った別の年（2025年）では77%で、上乗せは確かめられなかった。"
               "2年とも100%を超える買い方は、比べた272通りの中に無い。100%は保証されない")
# 人気集中の境目（2026-11-10、debug/2026-11-10/lock-drift・REPORT.md）：締切までに2番人気が売れる（発走12分前→確定で2番人気のオッズは
# 中央で約1割下がる・85R）ので、発走前に人気集中の形でも確定では崩れることがある（発走12分前に人気集中だった22Rのうち8R）。
# 確定で形が崩れていたレース（1番人気2.3倍未満・差1.7倍以上で人気集中でない195R）では、同じ相手の選び方で馬連の回収72%〔51〜93〕。
BOUNDARY = (1.8, 2.2)            # 1番人気がこの倍率以下・2番人気÷1番人気がこの倍率以上なら「境目から遠い」
BOUNDARY_NOTE = {
    "far": "境目から遠い（1番人気1.8倍以下・2番人気との差2.2倍以上）：締切までにオッズが動いても人気集中の形に残りやすい",
    "near": ("境目に近い（1番人気1.8倍超、または2番人気との差2.2倍未満）：締切までに2番人気が売れて、確定では人気集中の形から外れやすい"
             "（発走12分前に人気集中だった22Rのうち8Rが確定では外れた）。相手が人気2〜4番の形は、外れた先の2倍台でも回収はほぼ同じ約8割"),
}


def boundary(favorite_odds, second_odds):
    """人気集中の形が境目から遠いか（"far"）近いか（"near"）。"""
    return "far" if favorite_odds <= BOUNDARY[0] and second_odds / favorite_odds >= BOUNDARY[1] else "near"


NEWCOMER_NOTE = "新馬戦、または力の点がそろわない馬がいるレースは、2年分の確かめ（新馬を除く・力の点がそろうレース）に入っていないので見送り"
JST = datetime.timezone(datetime.timedelta(hours=9))


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def eligible(h):
    f = h.get("form_ai") or {}
    return bool(h.get("sire_book") and number(h.get("n_past")) and h["n_past"] >= 2
                and number(f.get("kill")) and f["kill"] < 2 and number(f.get("pts")))


def md_adverse(h):
    out = []
    for key, label in (("distance", "距離"), ("venue", "競馬場")):
        x = (h.get("sire_book") or {}).get(key) or {}
        # 未掲載n・旧n_est・自父比relを他父比へ読み替えない。
        if (x.get("scoring_eligible") is not False and number(x.get("n")) and x["n"] >= 20
                and number(x.get("top3")) and number(x.get("rel_adj")) and x["rel_adj"] <= .85):
            out.append(label)
    return out


def md_note(h):
    """軸の父の1番人気時の資料（参考の一文）。判断には使わない。"""
    b = h.get("sire_book") or {}
    # 人気別の1番人気の行は、簡易版「1人気」と検算済み集計「1番人気」の2通りの名前（2026-11-14）
    x = b.get("fav") or ((b.get("popularity") or {}) if (b.get("popularity") or {}).get("group") in ("1人気", "1番人気") else {})
    if not (number(x.get("top3")) and number(x.get("n"))):
        return None
    where = f"{x.get('surface', '')}{x.get('band', '')}" if b.get("fav") else "距離を問わず"
    return (f"資料（参考）：父{b.get('name') or h.get('sire') or ''}の1番人気時（{where}）3着内{x['top3']:.0%}・{int(x['n'])}走。"
            "10月・5月の実戦では、この率の高い父・低い父の1番人気に人気以上の差が出なかったので、軸の判断には使わない")


def classify(analysis):
    """同じ発走前入力なら同じ分類。過去検証でも確定オッズへ差し替えない。"""
    out = {"version": VERSION, "kind": "pass", "label": "見送り条件", "reasons": [],
           "plans": [], "independent_edge_validated": False,
           "note": "型の候補であり、軸の的中や利益を保証するものではありません。"}
    rid = str(analysis.get("race_id") or "")
    ctx = analysis.get("context") or {}
    if len(rid) != 12 or not rid.isdigit() or rid[4:6] not in {f"{i:02d}" for i in range(1, 11)}:
        out["reasons"].append("JRAのレースを確認できない")
    elif rid[4:6] == "04":
        out["reasons"].append("新潟は対象外")
    if ctx.get("surface") not in ("芝", "ダート"):
        out["reasons"].append("平地の芝・ダート以外は対象外")
    # 近走の材料の薄さは、データで絞る人気拮抗の型だけの条件（人気集中の軸は単勝の形だけで決める）
    thin = analysis.get("thin") is not False
    if (analysis.get("card_update") or {}).get("status") in ("error", "mismatch"):
        out["reasons"].append("出馬表の更新を確認できない")
    meta = analysis.get("odds_meta") or {}
    if meta.get("status") != "middle":
        out["reasons"].append("発売中の実オッズが必要（予想・確定オッズは参加判断に使わない）")
    horses = analysis.get("horses") or []
    if any(h.get("runner_status") not in ("entered", "cancelled", "excluded") for h in horses):
        out["reasons"].append("出走状態が未確認")
    runners = [h for h in horses if h.get("runner_status") == "entered"]
    ids = [h.get("horse_id") for h in horses]
    nums = [h.get("umaban") for h in runners]
    if (not ids or not all(ids) or len(set(ids)) != len(ids) or not all(nums)
            or len(set(nums)) != len(nums) or any(not str(u).isdigit() or int(u) < 1 for u in nums)):
        out["reasons"].append("馬ID・馬番の未確定または重複")
    if len(runners) < 6:
        out["reasons"].append("6頭未満は今回の検証対象外")
    if any(not number(h.get("odds")) or h["odds"] < 1 for h in runners):
        out["reasons"].append("全出走馬の有効オッズが揃っていない")
    if out["reasons"]:
        return out
    market = sorted(runners, key=lambda h: (h["odds"], int(h["umaban"])))
    data_rank = sorted((h for h in runners if eligible(h)),
                       key=lambda h: (-h["form_ai"]["pts"], int(h["umaban"])))
    favorite = market[0]
    out["market_shape"] = {"favorite_odds": favorite["odds"],
        "second_to_first": round(market[1]["odds"] / favorite["odds"], 4),
        "third_to_first": round(market[2]["odds"] / favorite["odds"], 4)}
    pick = lambda h: {k: h.get(k) for k in ("horse_id", "umaban", "name")}
    def plan(code, label, combos, mode, cols, source="保存・解析時の血統エンジンの点（2026-11-03から力の点＋資料の目安）"):
        return {"type": code, "label": label, "mode": mode, "cols": cols,
                "combos": combos, "points": len(combos), "minimum_yen": 100 * len(combos),
                "price_check": "required", "selection_source": source}
    if favorite["odds"] < 2 and market[1]["odds"] / favorite["odds"] >= 2:
        out.update(kind="axis", label="人気集中・軸候補", axis=pick(favorite), partners=[])
        out["reasons"] = ["単勝2倍未満、2番人気とのオッズ差2倍以上"]
        out["boundary"] = boundary(favorite["odds"], market[1]["odds"])
        newcomer = "新馬" in str(analysis.get("race_name") or ctx.get("race_name") or "")
        rated = all(number((h.get("form_ai") or {}).get("rating")) for h in runners)
        if newcomer or not rated:
            out["reasons"].append(NEWCOMER_NOTE)
            return out
        # v5（2026-11-10）：相手は単勝の2〜4番人気（3点）。力の点の上位2頭（v4）は別の年（2025年）で上乗せが出なかった。
        partners = market[1:4]
        a, rest = favorite["umaban"], [h["umaban"] for h in partners]
        out["partners"] = [pick(h) for h in partners]
        pops = {h["umaban"]: i for i, h in enumerate(market, 1)}
        out["reasons"] += ["相手は単勝の2〜4番人気：" + "・".join(
            f"{h['umaban']} {h.get('name') or ''}（{pops[h['umaban']]}番人気）" for h in partners), AXIS_RECORD,
            BOUNDARY_NOTE[out["boundary"]]]
        note = md_note(favorite)
        if note:
            out["reasons"].append(note)
        src = "軸は1番人気、相手は単勝の2〜4番人気"
        out["plans"] = [plan("4", "馬連・相手3頭（人気2〜4番）", [sorted([a, b], key=int) for b in rest], "form", [[a], rest], src),
                        plan("6", "馬単1着固定・相手3頭（人気2〜4番）", [[a, b] for b in rest], "form", [[a], rest], src)]
    elif favorite["odds"] >= 3 and market[2]["odds"] / favorite["odds"] <= 2:
        if thin:
            out["reasons"].append("人気は拮抗しているが、近走の判断材料が薄い")
            return out
        selected = data_rank[:3]
        if len(selected) < 3:
            out["reasons"].append("人気は拮抗しているが、MD・近走を確認できる3頭が揃わない")
            return out
        nums = [h["umaban"] for h in selected]
        out.update(kind="balanced", label="人気拮抗・3頭候補", selected=[pick(h) for h in selected])
        out["reasons"] = ["1番人気3倍以上、上位3人気のオッズ差2倍以内", "MD資料と近走がある馬を血統エンジンの点（力の点＋資料の目安）の順で3頭に絞る"]
        out["plans"] = [plan("6", "馬単3頭ボックス", [list(c) for c in permutations(nums, 2)], "box", [nums])]
    else:
        out["reasons"].append("人気集中・上位拮抗のどちらの固定条件にも当てはまらない")
    return out


def price_check(combos, odds_status):
    """1組だけ的中する馬単/馬連/単勝を100円ずつ買う場合の損益。EVではない。"""
    n = len(combos)
    out = {"points": n, "unit_yen": 100, "total_yen": 100 * n,
           "status": "unconfirmed", "profitable_strategy_validated": False}
    if odds_status != "middle" or not n or any(not number(x.get("odds")) or x["odds"] < 1 for x in combos):
        out["reason"] = "全組の発売中オッズが揃うまで購入判断は保留"
        return out
    prices = [x["odds"] for x in combos]
    non_profit = sum(x <= n for x in prices)
    out.update(minimum_hit_return_yen=round(min(prices) * 100, 2),
               minimum_hit_net_yen=round(min(prices) * 100 - 100 * n, 2),
               break_even_odds=n, non_profit_combos=non_profit,
               status="reconsider" if non_profit else "review", 
               reason=("的中しても利益が出ない組を含むため、形を見直すか見送る" if non_profit else
                       "的中時の収支条件は通過。的中確率や期待値の優位性は未検証"))
    return out


def for_live(analysis, date, post_time, now=None):
    """参加可能な時刻かを別に確認。過去の確定オッズで型を後付けしない。"""
    now = now or datetime.datetime.now(JST)
    if now.tzinfo is None:
        now = now.replace(tzinfo=JST)
    try:
        post = datetime.datetime.strptime(date.replace('-', '') + ' ' + post_time,
                                          '%Y%m%d %H:%M').replace(tzinfo=JST)
    except (ValueError, TypeError, AttributeError):
        post = None
    if post is None or now >= post or analysis.get('result'):
        return {'version': VERSION, 'kind': 'pass', 'label': '参加判断なし', 'plans': [],
                'reasons': ['発走時刻不明' if post is None else '終了済み。戦略の検証には発走前の保存データを使います'],
                'decision': 'pass', 'independent_edge_validated': False}
    result = classify(analysis)
    result['decision'] = 'pass' if result['kind'] == 'pass' else 'hold'
    if result['kind'] == 'balanced':
        # 型の探索診断は残すが、人気均衡だけでBOX購入へ進めない。
        result.update(decision='pass', label='人気拮抗・見送り優先', plans=[])
        result['reasons'].append('この3頭ボックスの利益優位性は確認できていないため、自動で購入候補にしません')
    # 分類だけで購入可にはしない。実組オッズと、未検証であることを別に確認する。
    if result['plans']:
        result['reasons'].append('利益優位性は未確認。型と実オッズの確認用です')
    return result
