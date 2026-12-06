#!/usr/bin/env python3
"""海外の戦績から力の点を推定する（2026-11-28 ユーザー「海外馬の戦績がうまく反映されてないよ」「海外馬の戦績直ってない」）。

中央（JRA）の結果が手元にない馬（form_rating の prior=True。海外調教馬など）で、保存済みの馬柱ページに海外の走
（past.abroad_from_cache の region="海外"）があるときだけ使う。

計算は力の点（form_rating）と同じ形：
  1走 = 相手の強さ ＋ 先着の点 SPREAD×(頭数−2×着順+1)/(頭数−1)
  新しい走ほど重く（DECAY）、今日のクラスの平均（prior）へ W0 で引き戻す。
ただし海外のレースの相手の強さは測れないので、**JRA の同じ格・年齢区分の平均**（form_rating の levels、
GI|3+ なら約1844）で代える。地域の差（欧州と南米など）は分けていない。相手を本当には測れない分、海外の走の重みは
半分（ABROAD_WEIGHT）にして今日のクラスの平均へ強めに寄せる。
格の分からない走（一般競走など）・頭数や着順の分からない走は使わない。地方の走は使わない（地方の格は中央と比べられない）。

点・印の計算そのもの（api.ai_marks・_engine_points・form_rating のクラスと関数）は変えない（承認版のテストで守っている）。
解析（api.cmd_analyze）で、エンジンに渡す力の点の入力だけをこの推定に差し替える。データで確かめられる頭数がない
（海外調教馬は2年分でも十数頭）ので、効くかどうかは前向きに見る。
"""
import form_rating as FR

ABROAD_WEIGHT = 0.5
GRADES = {"GI": "GI", "G1": "GI", "GII": "GII", "G2": "GII", "GIII": "GIII", "G3": "GIII", "L": "OP", "OP": "OP", "LISTED": "OP"}
# 南米などの重賞は格を2つ下げて数える（G1→GIII、GII・GIII→OP）。世界の格付けで南米のトップは欧州・日本・米国などの
# トップより下に置かれるのがふつうで、同じ格で数えるとチリの G1 勝ち馬（ジャパンCのテアオ、37.9倍）が欧州の G1 を3勝した馬
# （オンブズマン、4.8倍）より上に来た（2026-11-28）。粗い決めで、データで確かめてはいない。netkeiba の馬柱は南米を国名で出す。
LOWER_REGIONS = ("チリ", "ペルー", "アルゼンチン", "ブラジル", "ウルグアイ", "コロンビア", "ベネズエラ", "エクアドル", "パナマ", "メキシコ")
DOWN = {"GI": "GIII", "GII": "OP", "GIII": "OP", "OP": "OP"}


def _age_key(sexage):
    """馬の年齢から年齢区分（海外のレースの条件は分からないので、馬の年齢で代える）"""
    digits = "".join(ch for ch in str(sexage or "") if ch.isdigit())
    age = int(digits) if digits else 4
    return "2" if age <= 2 else "3+"


def _level(levels, cls, age):
    v = levels.get("%s|%s" % (cls, age))
    if v is None and age != "3+":
        v = levels.get("%s|3+" % cls)
    return v if v is not None else 1500.0 + 40.0 * FR.LADDER[cls]


def usable(runs):
    """推定に使える海外の走（新しい順・最大 KEEP 走）：格が分かり、頭数2以上、着順が1〜頭数"""
    out = []
    for r in runs or []:
        if r.get("region") != "海外":
            continue
        cls = GRADES.get(str(r.get("class") or "").upper().replace("Ⅰ", "I").replace("Ⅱ", "II").replace("Ⅲ", "III"))
        n, fin = r.get("n_field"), r.get("chakujun")
        if not cls or not isinstance(n, int) or n < 2 or not isinstance(fin, int) or not 1 <= fin <= n:
            continue
        if any(x in str(r.get("place") or "") for x in LOWER_REGIONS):
            cls = DOWN[cls]
        out.append((r, cls, n, fin))
    out.sort(key=lambda t: str(t[0].get("date") or ""), reverse=True)
    return out[:FR.KEEP]


def estimate(runs, levels, prior, sexage):
    """海外の走から推定した力の点。使える走がなければ None"""
    use = usable(runs)
    if not use:
        return None
    age = _age_key(sexage)
    num, den, w = FR.W0 * prior, FR.W0, 1.0
    for r, cls, n, fin in use:
        perf = _level(levels, cls, age) + FR.SPREAD * (n - 2 * fin + 1) / (n - 1)
        num, den, w = num + ABROAD_WEIGHT * w * perf, den + ABROAD_WEIGHT * w, w * FR.DECAY
    return {"rating": round(num / den, 2), "runs": len(use), "prior": False, "abroad": True, "abroad_runs": len(use),
            "last": use[0][0].get("date"), "class_prior": round(prior, 2),
            "basis": "海外の近%d走（%s）から。相手の強さはJRAの同じ格の平均で代用、重みは半分%s" % (
                len(use), "・".join("%s%d着" % (cls, fin) for _, cls, _, fin in use),
                "、南米などの重賞は格を2つ下げて数える" if any(any(x in str(r.get("place") or "") for x in LOWER_REGIONS) for r, _, _, _ in use) else "")}


def apply(ratings, horses, abroad, levels):
    """解析の力の点（{horse_id: {...}}）のうち、中央の結果がない馬（prior=True）で海外の走があるものを推定に差し替える。
    差し替えた馬の horse_id の一覧を返す。ratings は書き換える。"""
    done = []
    for h in horses:
        hid = h.get("horse_id")
        fr = ratings.get(hid)
        if not fr or not fr.get("prior") or not abroad.get(hid):
            continue
        est = estimate(abroad[hid], levels, fr["rating"], h.get("sexage"))
        if est:
            ratings[hid] = dict(fr, **est)
            done.append(hid)
    return done
