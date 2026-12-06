"""種牡馬辞典の適性欄（距離／馬場）を、血統表全体に面で当てる。

個別に「母父◯◯なら＋2」とルールを書くやり方は密度が上がらない（630頭で十数頭しか当たらない）。
29頭ぶんの適性欄は構造化済みなので、**血統表の3代以内にいる収録馬すべてを見て**
当日の距離・馬場と噛み合うかを数える方が筋が通る。

注意:
  ・適性欄は「産駒（父として）」の適性。母父以降へ広げるのは外挿＝derived
  ・世代が下がるほど影響は薄まるので重みを落とす
  ・「万（万能）」はどの条件でも±0。差がつかないので判定に寄与しない
    （サンデーサイレンスは9/13の一致445件中254件を占めるが万／万なので無害）
"""
import os, re, json, unicodedata

BASE = os.path.expanduser("~/keiba")

# 適性欄の距離表記 → 実距離レンジ
DIST_RANGE = {
    "短":   (1000, 1400),
    "短マ": (1000, 1600),
    "短中": (1200, 2000),
    "マ中": (1400, 2000),
    "中":   (1800, 2200),
    "中長": (2000, 3600),
    "万":   None,           # 万能＝判定しない
}
# 馬場表記 → 対象。「芝芝」は原文の誤植（芝が2文字）
SURFACE = {"芝": "芝", "芝芝": "芝", "ダ": "ダート", "万": None}

# 血統表の位置ごとの重み。父がいちばん濃く、代が下がるほど薄い
POS_WEIGHT = {
    "父": 1.0, "母": 0.0,
    "父父": 0.5, "父母": 0.0, "母父": 0.8, "母母": 0.0,
    "父父父": 0.25, "父母父": 0.25, "母父父": 0.3, "母母父": 0.3,
}
POS = {1: ["父", "母"],
       2: ["父父", "父母", "母父", "母母"],
       3: ["父父父", "父父母", "父母父", "父母母", "母父父", "母父母", "母母父", "母母母"]}


def norm(s):
    s = unicodedata.normalize("NFKC", (s or "").replace(" ", " ")).strip()
    return re.sub(r"\s*\((米|英|仏|愛|独|伊|加|豪|新|香|南|伯|亜|チ|UAE)\)\s*$", "", s).strip()


_PROF = None


def profiles():
    global _PROF
    if _PROF is None:
        d = json.load(open(os.path.join(BASE, "data", "stallion_profiles.json"), encoding="utf-8"))
        _PROF = {s["name"]: s for s in d["stallions"]}
    return _PROF


def score(pedigree, distance, surface):
    """血統表 × 当日条件 → 適性スコアと内訳

    戻り値 {"dist": 距離適性, "surf": 馬場適性, "total": 合計, "hits": [...]}
    プラスは噛み合っている、マイナスは外れている。
    """
    prof = profiles()
    out = {"dist": 0.0, "surf": 0.0, "hits": []}
    for g in (1, 2, 3):
        lst = pedigree.get("gen%d" % g) or []
        for i, a in enumerate(lst):
            if not a:
                continue
            nm = norm(a["name"])
            p = prof.get(nm)
            if not p:
                continue
            pos = POS[g][i] if i < len(POS[g]) else None
            w = POS_WEIGHT.get(pos, 0.0)
            if w <= 0:
                continue
            ap = p["aptitude"]
            d_hit = s_hit = 0.0
            rng = DIST_RANGE.get(ap.get("距離"))
            if rng and distance:
                lo, hi = rng
                if lo <= distance <= hi:
                    d_hit = w
                else:
                    # 外れ幅が大きいほど強く引く（±400mまでを1段、それ以上を2段）
                    gap = (lo - distance) if distance < lo else (distance - hi)
                    d_hit = -w * (1.0 if gap <= 400 else 1.5)
            want = SURFACE.get(ap.get("馬場"))
            if want and surface and surface != "障害":
                s_hit = w if want == surface else -w
            if d_hit or s_hit:
                out["dist"] += d_hit
                out["surf"] += s_hit
                out["hits"].append({"name": nm, "pos": pos, "weight": w,
                                    "apt": "%s/%s" % (ap.get("距離"), ap.get("馬場")),
                                    "dist": round(d_hit, 2), "surf": round(s_hit, 2)})
    out["dist"] = round(out["dist"], 3)
    out["surf"] = round(out["surf"], 3)
    out["total"] = round(out["dist"] + out["surf"], 3)
    return out
