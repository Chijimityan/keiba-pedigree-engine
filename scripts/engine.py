"""ルールを読み、レースに当て、期待値と掛け金まで出す。

流れ:
    出馬表+血統(fetch_race.py) ─┐
                               ├→ ルール適用 → スコア ─┐
    ルール(rules/*.toml)      ─┘                        ├→ 確率推定 → 期待値 → 掛け金
    オッズ(odds.py) ────────────────────────────────────┘

**確率推定の前提**: 市場（単勝オッズ）が示す確率を出発点にし、ルールのスコアで
傾ける。傾ける強さ k は較正パラメータで、レース結果の蓄積がないと決められない。
初期値 k=0.10 は根拠のない仮置き。ledger/ に結果が貯まるまで期待値は参考値。
"""
import os, re, sys, glob, json, math, tomllib, unicodedata, datetime
from race_fields import canonical_class, normalize_runs

BASE = os.path.expanduser("~/keiba")
K_DEFAULT = 0.10          # スコア→確率の傾き。未較正
KELLY_FRACTION = 0.25     # ケリー基準の何割を張るか

# confidence をスコアの重みとして効かせる。
#   high = 原文に実数の集計が印字されている（着度数・勝ち数の内訳など）
#   mid  = 具体例が複数挙がっているが母数の提示は無い
#   low  = 対談・印象論・抽象表現
# これまで confidence は表示だけの飾りだったが、出典の質を点数に反映させる。
CONF_WEIGHT = {"high": 1.5, "mid": 1.0, "low": 0.6}


def norm(s):
    s = unicodedata.normalize("NFKC", (s or "").replace(" ", " ")).strip()
    return re.sub(r"\s*\((米|英|仏|愛|独|伊|加|豪|新|香|南|伯|亜|チ|UAE)\)\s*$", "", s).strip()


# ---------------------------------------------------------------- ルール読み込み
def load_rules(only_active=True):
    rules = []
    for f in sorted(glob.glob(os.path.join(BASE, "rules", "*.toml"))):
        d = tomllib.load(open(f, "rb"))
        meta = d.get("meta", {})
        for r in d.get("rule", []):
            r["_source"] = meta.get("source_id", os.path.basename(f))
            r["_caveat"] = meta.get("caveat", "")
            if only_active and r.get("status") != "active":
                continue
            rules.append(r)
    return rules


# ---------------------------------------------------------------- レース文脈
def race_context(race, date=None):
    d1, d2 = race.get("data1", ""), race.get("data2", "")
    m = re.search(r"(芝|ダ|障)\s*(\d+)m", d1)
    surface = {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(m.group(1)) if m else None
    # 枠順確定前の出馬表は障害戦でも「ダ3000m」と出る（2026-10-25 東京4R）。レース名・条件の「障害」を優先する。
    if "障害" in norm(race.get("race_name", "")) + norm(d2):
        surface = "障害"
    dist = int(m.group(2)) if m else None
    venue = None
    for v in ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"]:
        if v in d2:
            venue = v
            break
    age_match = re.search(r"(?<!\d)(\d+)歳(以上)?", norm(d2))
    age = int(age_match[1]) if age_match and not age_match[2] else None
    month = datetime.date.fromisoformat(date).month if date else None
    grade = canonical_class("", (race.get("meta") or {}).get("grade", ""))
    printed_class = canonical_class(d2)
    # 旧保存には一覧アイコン18を2勝と読んだメタ情報がある。出馬表の明記を優先。
    if printed_class in ("新馬", "未勝利", "1勝", "2勝", "3勝") or not grade:
        grade = printed_class or canonical_class(race.get("race_name", ""))
    ctx = {"surface": surface, "distance": dist, "venue": venue, "age": age,
           "age_min": int(age_match[1]) if age_match else None,
           "month": month, "grade": grade,
           "race_name": norm(race.get("race_name", "")), "date": date}
    try:
        import course as course_mod
        ctx["updown"] = course_mod.updown(venue)
        ctx["undulating"] = course_mod.is_undulating(venue)
        ctx["straight_course"] = course_mod.is_straight_course(venue, surface, dist)
    except Exception:
        pass
    # 想定ペース。出走馬の脚質から逃げ・先行の頭数を数える。
    # サラブレ『セントライト記念は例年ペースが緩む。緩まない年は淀みない流れを
    # 得意とする馬が浮上する』を判定するために要る。
    ks = [h.get("kyakushitsu", "") for h in race.get("horses", [])
          if h.get('runner_status', 'entered') not in ('cancelled', 'excluded')]
    known = [k for k in ks if k in ("逃", "先", "差", "追")]
    complete = bool(ks) and len(known) == len(ks)
    n = len(known) or 1
    nige = sum(1 for k in ks if k == "逃")
    senko = sum(1 for k in ks if k in ("逃", "先"))
    ctx["n_styles_known"] = len(known)
    ctx["n_styles_unknown"] = len(ks) - len(known)
    ctx["n_nige"] = nige if complete else None
    ctx["n_senko"] = senko if complete else None
    ctx["senko_rate"] = round(senko / n, 3) if complete else None
    # 逃げが2頭以上、または先行が4割超なら流れが速くなりやすい
    ctx["pace"] = (None if not complete else
                   "速い" if (nige >= 2 or senko / n >= 0.40) else ("遅い" if nige == 0 else "普通"))
    return ctx


def when_ok(rule, ctx, *, defer_horse_age=False):
    w = rule.get("when")
    if not w:
        return True
    if "surface" in w and ctx["surface"] != w["surface"]:
        return False
    if "distance_min" in w and (ctx["distance"] is None or ctx["distance"] < w["distance_min"]):
        return False
    if "distance_max" in w and (ctx["distance"] is None or ctx["distance"] > w["distance_max"]):
        return False
    if "venue" in w and ctx["venue"] not in (w["venue"] if isinstance(w["venue"], list) else [w["venue"]]):
        return False
    # **グレードは完全一致。** `in` で見ると "GI" が "GII"/"GIII" の
    # 部分文字列なので、GI限定のルールがGII・GIIIでも発火する。
    # 今のルールは全部 ["GI","GII","GIII"] を並べているので実害は出ていないが、
    # 「GI限定」を1本書いた瞬間に静かに壊れる。表記ゆれは engine.norm で吸収する。
    if "grade" in w and norm(ctx["grade"] or "") not in {norm(g) for g in w["grade"]}:
        return False
    if "race_name" in w and not any(n in ctx["race_name"] for n in w["race_name"]):
        return False
    if not defer_horse_age and "age" in w and ctx.get("age") != w["age"]:
        return False
    if not defer_horse_age and "age_min" in w and (ctx.get("age") is None or ctx["age"] < w["age_min"]):
        return False
    if "month_min" in w and (ctx["month"] is None or ctx["month"] < w["month_min"]):
        return False
    if "month_max" in w and (ctx["month"] is None or ctx["month"] > w["month_max"]):
        return False
    if "straight_course" in w and bool(ctx.get("straight_course")) != w["straight_course"]:
        return False
    if "undulating" in w and bool(ctx.get("undulating")) != w["undulating"]:
        return False
    if "updown_min" in w and (ctx.get("updown") is None or ctx["updown"] < w["updown_min"]):
        return False
    if "pace" in w and ctx.get("pace") not in (w["pace"] if isinstance(w["pace"], list) else [w["pace"]]):
        return False
    return True


# ---------------------------------------------------------------- 血統の参照
def gen(h, g):
    return h["pedigree"].get("gen%d" % g) or []


def ancestors(h, within=5):
    """[(世代, index, 正規化名)] を返す"""
    out = []
    for g in range(1, min(within, 5) + 1):
        for i, a in enumerate(gen(h, g)):
            if a:
                out.append((g, i, norm(a["name"])))
    return out


def bottom_line(h, within=5):
    """牝系（母→母母→母母母…）のみ。各世代の最終indexが母系の一番下"""
    out = []
    for g in range(1, min(within, 5) + 1):
        lst = gen(h, g)
        idx = 2 ** g - 1
        if idx < len(lst) and lst[idx]:
            out.append((g, norm(lst[idx]["name"])))
    return out


def sire_line(h, within=5):
    out = []
    for g in range(1, min(within, 5) + 1):
        lst = gen(h, g)
        if lst and lst[0]:
            out.append((g, norm(lst[0]["name"])))
    return out


def name_eq(a, b):
    # フォーティナイナーとフォーティナイナーズサンは別の種牡馬。
    a, b = norm(a).replace("’", "'").casefold(), norm(b).replace("’", "'").casefold()
    return bool(a and b) and a == b


# ---------------------------------------------------------------- 判定
def match_horse(rule, h):
    """(ヒットしたか, 説明文) を返す"""
    k, m = rule.get("kind"), rule.get("match", {})
    if k == "compound":
        # 複数条件のAND。金満のような「血統 かつ ローテ」を表現するため
        whys = []
        for sub in rule.get("all", []):
            ok, why = match_horse(sub, h)
            if sub.get("negate"):          # 条件の否定（「前走が◯◯でない」）
                if ok:
                    return False, ""
                whys.append(sub.get("label") or "左記に該当せず")
                continue
            if not ok:
                return False, ""
            if why:
                whys.append(why)
        return True, " / ".join(whys)
    if k == "ancestor":
        for g, i, nm in ancestors(h, m.get("within_gen", 5)):
            if name_eq(nm, m["name"]):
                return True, "%s @%d代" % (nm, g)
    elif k == "ancestor_any":
        for g, i, nm in ancestors(h, m.get("within_gen", 5)):
            for want in m["names"]:
                if name_eq(nm, want):
                    return True, "%s @%d代" % (nm, g)
    elif k == "sire":
        g1 = gen(h, 1)
        if g1 and g1[0] and name_eq(g1[0]["name"], m["name"]):
            return True, "父%s" % norm(g1[0]["name"])
    elif k == "bms":
        g2 = gen(h, 2)
        if len(g2) > 2 and g2[2] and name_eq(g2[2]["name"], m["name"]):
            return True, "母父%s" % norm(g2[2]["name"])
    elif k == "sireline":
        if "line" in m:                       # p6-7 の父系分類に一致するか
            sl = h.get("sireline") or {}
            if sl.get("line") == m["line"]:
                return True, "父系 %s" % sl["line"]
        elif "name" in m:                     # 父方の上流に特定の馬がいるか
            for g, nm in sire_line(h, m.get("within_gen", 5)):
                if name_eq(nm, m["name"]):
                    return True, "父系%s @%d代" % (nm, g)
    elif k == "female_family":
        for g, nm in bottom_line(h, m.get("within_gen", 5)):
            if name_eq(nm, m["name"]):
                return True, "牝系%s @%d代" % (nm, g)
    elif k == "inbreeding":
        cs = h.get("crosses") or []
        if not cs:
            return False, ""
        top = max(cs, key=lambda c: c["ratio"])
        r = top["ratio"]
        ok = True
        if "ratio_gt" in m and not r > m["ratio_gt"]:
            ok = False
        if "ratio_lte" in m and not r <= m["ratio_lte"]:
            ok = False
        if "ratio_between" in m:
            lo, hi = m["ratio_between"]
            ok = ok and (lo < r <= hi)
        if ok:
            return True, "%s %s (%.2f%%)" % (top["name"], top["label"], r)
    elif k == "lastrace":
        # 前走の条件。past[0] が前走
        pp = h.get("model_past") if "model_past" in h else normalize_runs(h.get("past") or [])[:5]
        if not pp:
            return False, ""
        lr = pp[0]
        if "race_in" in m and not any(x in (lr.get("race_name") or "") for x in m["race_in"]):
            return False, ""
        if "race_not_in" in m and any(x in (lr.get("race_name") or "") for x in m["race_not_in"]):
            return False, ""
        if "class_in" in m and (lr.get("class") or "") not in m["class_in"]:
            return False, ""
        if "venue_in" in m and (lr.get("place") or "") not in m["venue_in"]:
            return False, ""
        if "surface" in m and lr.get("surface") != m["surface"]:
            return False, ""
        c = lr.get("chakujun")
        if "finish_max" in m and (c is None or c > m["finish_max"]):
            return False, ""
        if "finish_min" in m and (c is None or c < m["finish_min"]):
            return False, ""
        if "distance_min" in m and (not lr.get("distance") or lr["distance"] < m["distance_min"]):
            return False, ""
        if "distance_max" in m and (not lr.get("distance") or lr["distance"] > m["distance_max"]):
            return False, ""
        return True, "前走 %s %s着" % ((lr.get("race_name") or "")[:12], c)
    elif k == "record":
        # 近走の集計値。足切り（消し）に使う
        f = h.get("features") or {}
        for key, op in (("in3_rate_max", "<="), ("in3_rate_min", ">="),
                        ("avg_finish_min", ">="), ("avg_finish_max", "<="),
                        ("double_digit_min", ">="), ("n_past_min", ">="),
                        ("near_dist_runs_max", "<="), ("weeks_min", ">="), ("weeks_max", "<=")):
            if key not in m:
                continue
            base = key.rsplit("_", 1)[0]
            base = {"avg_finish": "avg_finish5", "double_digit": "double_digit_count"}.get(base, base)
            v = f.get(base)
            if v is None:
                return False, ""
            if op == "<=" and not v <= m[key]:
                return False, ""
            if op == ">=" and not v >= m[key]:
                return False, ""
        return True, "近走 平均%s着 3着内%s回 二桁%s回" % (
            f.get("avg_finish5"), f.get("in3_count"), f.get("double_digit_count"))
    elif k == "dam_ancestor":
        # 母方だけを探す。ニックスは父方×母方の組み合わせなので父方は見ない
        want, lim = m["name"], m.get("within_gen", 5)
        for g in range(1, min(lim, 5) + 1):
            lst = gen(h, g)
            half = 2 ** (g - 1)
            for i, a in enumerate(lst):
                if a and i >= half and name_eq(a["name"], want):
                    return True, "母方に %s @%d代" % (norm(a["name"]), g)
    elif k == "trainer_distance":
        # **rel（その厩舎の総合力との比）で見る。**
        # adj をそのまま使うと、強い厩舎は全距離帯で「得意」、弱い厩舎は全距離帯で
        # 「不得意」と出てしまい、距離の得意不得意を測ったことにならない。
        t = h.get("trainer_profile") or {}
        b = t.get("band_here")
        if not b or b.get("rel") is None:
            return False, ""
        lo, hi = m.get("rel_min"), m.get("rel_max")
        if lo is not None and b["rel"] < lo:
            return False, ""
        if hi is not None and b["rel"] > hi:
            return False, ""
        if b["n"] < m.get("n_min", 30):
            return False, ""
        return True, "%s %s 相対%.2f (n=%d, 厩舎全体%.2f)" % (
            t.get("name", ""), b["band"], b["rel"], b["n"], t.get("overall_adj") or 0)
    elif k == "kyakushitsu":
        ks = h.get("kyakushitsu") or ""
        if ks and ks in m.get("in", []):
            return True, "脚質 %s" % ks
    elif k == "venue_bias":
        # 近走の開催場の偏り。『東京専門馬』のような判定に使う
        pp = h.get("model_past") if "model_past" in h else normalize_runs(h.get("past") or [])[:5]
        if len(pp) < m.get("n_min", 3):
            return False, ""
        target = m["venue"]
        hit = sum(1 for x in pp if x.get("place") == target)
        rate = hit / len(pp)
        if rate >= m.get("rate_min", 0.6):
            return True, "近%d走中%d走が%s" % (len(pp), hit, target)
    elif k == "last3f":
        # 上がり3Fの速さ。瞬発力勝負への適性
        f = h.get("features") or {}
        v = f.get("best_last3f")
        if v is None:
            return False, ""
        if "max" in m and v <= m["max"]:
            return True, "上がり最速 %.1f秒" % v
        if "min" in m and v >= m["min"]:
            return True, "上がり最速 %.1f秒" % v
    elif k == "no_cross":
        if not (h.get("crosses") or []):
            return True, "5代クロスなし"
    return False, ""


def apply_rules(race, date=None, rules=None):
    ctx = race_context(race, date)
    # 近走の特徴量を用意（lastrace / record 判定に使う）
    import sireline as sl_mod
    import past as past_mod
    for h in race["horses"]:
        h["sireline"] = sl_mod.profile(h["pedigree"])
        h["model_past"] = normalize_runs(h.get("past") or [], as_of=date)[:5]
        # 保存済みの集計は別距離・修正前の戦績に由来し得る。毎回現在入力から作る。
        h["features"] = past_mod.features(
            {"past": h.get("past") or [], "kyakushitsu": h.get("kyakushitsu", ""),
             "interval": h.get("interval", "")}, ctx)
    rules = rules if rules is not None else load_rules()
    applicable = [r for r in rules if when_ok(r, ctx, defer_horse_age=True)]
    for h in race["horses"]:
        hits, score = [], 0
        age_match = re.search(r"[牡牝セ騸]\s*(\d+)", norm(h.get("sexage", "")))
        horse_ctx = dict(ctx, age=int(age_match[1]) if age_match else ctx.get("age"))
        for r in applicable:
            if not when_ok(r, horse_ctx):
                continue
            ok, why = match_horse(r, h)
            if ok:
                w = CONF_WEIGHT.get(r["confidence"], 1.0)
                eff = r["effect"] * w
                hits.append({"id": r["id"], "claim": r["claim"], "effect": r["effect"],
                             "weight": w, "weighted_effect": round(eff, 2),
                             "confidence": r["confidence"], "source": r["_source"],
                             "why": why, "derived": r.get("derived", False)})
                score += eff
        h["rule_hits"] = hits
        h["rule_score"] = round(score, 2)
    return ctx, applicable


# ---------------------------------------------------------------- 確率と期待値
def probabilities(race, odds, k=K_DEFAULT):
    """市場確率を出発点に、ルールスコアで傾ける。"""
    # 検証用の旧モデルでも未確定馬番を辞書キーにして全馬を潰さない。
    numbers = [h.get("umaban") for h in race["horses"]]
    if not numbers or not all(numbers) or len(set(numbers)) != len(numbers):
        return None
    raw = {}
    for h in race["horses"]:
        o = (odds.get(h["umaban"]) or {}).get("odds")
        raw[h["umaban"]] = 1.0 / o if o and o > 0 else 0.0
    tot = sum(raw.values())
    if tot <= 0:
        return None
    for h in race["horses"]:
        u = h["umaban"]
        h["p_market"] = raw[u] / tot                      # 控除率を除いた市場確率
        h["_tilt"] = h["p_market"] * math.exp(k * h["rule_score"])
    t2 = sum(h["_tilt"] for h in race["horses"])
    for h in race["horses"]:
        h["p_model"] = h["_tilt"] / t2
        o = (odds.get(h["umaban"]) or {}).get("odds")
        h["odds"] = o
        h["ev"] = (h["p_model"] * o - 1.0) if o else None  # 100円あたりの期待収支率
        if o and o > 1:
            f = (h["p_model"] * o - 1.0) / (o - 1.0)       # ケリー
            h["kelly"] = max(0.0, f)
            h["stake_ratio"] = max(0.0, f) * KELLY_FRACTION
        else:
            h["kelly"] = h["stake_ratio"] = 0.0
        h.pop("_tilt", None)
    return True


def stakes(race, budget, unit=100):
    """予算を期待値プラスの馬にケリー比で配分し、単位に丸める。"""
    pos = [h for h in race["horses"] if (h.get("ev") or 0) > 0 and h.get("stake_ratio", 0) > 0]
    s = sum(h["stake_ratio"] for h in pos)
    for h in race["horses"]:
        h["stake"] = 0
    if s <= 0:
        return 0
    for h in pos:
        raw = budget * (h["stake_ratio"] / s)
        h["stake"] = int(raw // unit) * unit
    return sum(h["stake"] for h in race["horses"])
