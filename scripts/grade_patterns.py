"""GⅠ・GⅡの過去の勝ち馬の共通点。発走前の事実だけで照合する。"""
import datetime as dt
from functools import lru_cache
import json
from pathlib import Path
import re

import jockey_names
import race_notes
from race_fields import norm, normalize_runs, canonical_class, finite_number

ROOT = Path(__file__).resolve().parents[1]
GRADED = {"GI", "GII", "GIII"}
HISTORY = {"GⅠ勝ちあり（海外を含む）", "重賞勝ちあり", "負けなし（全勝）",
           "同じ競馬場の芝で3着内あり", "同じ競馬場のダートで3着内あり",
           "距離±200メートルの重賞で3着内あり"}


@lru_cache(maxsize=1)
def patterns():
    path = ROOT / "data/models/grade_patterns.json"
    return json.loads(path.read_text(encoding="utf-8"))["races"]


def match(ctx):
    """天皇賞の春・秋や同名の別条件を混ぜない。古い資料は次の開催だけに使う。"""
    grade = canonical_class("", ctx.get("grade"))
    if grade not in ("GI", "GII"):
        return None
    name = race_notes.race_name(ctx.get("race_name") or "")
    name = re.sub(r"^第\d+回", "", name.replace(" ", "")).replace("ステークス", "S").replace("カップ", "C").upper()
    for event in patterns():
        if grade != event["grade"] or name not in event["aliases"]:
            continue
        if (event["surface"] == ctx.get("surface") and event["distance"] == ctx.get("distance")
                and (grade == "GI" or event["venue"] == ctx.get("venue"))
                and event["years"][-1] + 1 == int(ctx["date"][:4])):
            return event
    return None


def _verified_previous(h, day, runs):
    """中央以外の履歴があっても、馬柱先頭と日付・場所・着順が一致する実走は使える。"""
    from past import JRA_PLACES, NAR_PLACES
    first = h.get("card_previous") or {}
    if (not first.get("horse_id") or first["horse_id"] != h.get("horse_id")
            or not first.get("interval") or first["interval"] != h.get("interval")
            or not first.get("place") or first["place"] in NAR_PLACES):
        return {}
    try:
        card = normalize_runs([first], as_of=day, jra_only=False)
        more = normalize_runs(h.get("past_abroad"), as_of=day, jra_only=False)
    except (TypeError, ValueError, AttributeError):
        return {}
    if not card or card[0]["result_status"] != "finished":
        return {}
    row = card[0]
    data = runs + more
    if not data or max(x["date"] for x in data) != row["date"]:
        return {}
    same = [x for x in data if x["date"] == row["date"]]
    if len(same) != 1:
        return {}
    prev = same[0]
    if (prev["place"] != row["place"] or prev["chakujun"] != row["chakujun"]
            or (prev["place"] not in JRA_PLACES and prev.get("region") != "海外")
            or any(prev.get(k) and row.get(k) and prev[k] != row[k]
                   for k in ("race_id","surface","distance","class"))):
        return {}
    return prev


def facts(h, ctx, names):
    """欠測は不明。直近5走に実績が見えないだけの馬を「実績なし」にしない。"""
    day = ctx["date"]
    prov = h.get("horse_data_provenance") or {}
    runs = normalize_runs(h.get("past"), as_of=day)
    complete = (prov.get("past_before") == day and prov.get("history_start_count_before") == len(runs))
    outside = bool(prov.get("excluded_non_jra") or h.get("past_abroad"))
    if not complete and HISTORY.intersection(names):
        full, info = race_notes._history(h, day, ROOT / "data/cache")
        if info["complete_jra_history"] and {x["race_id"] for x in runs} <= {x["race_id"] for x in full}:
            complete, runs = True, full
            outside |= bool(info.get("excluded_non_jra"))
    complete = complete and not outside
    prev = runs[0] if runs and h.get("interval_reliable", True) and not outside else {}
    if outside and h.get("interval_reliable") and canonical_class("",ctx.get("grade")) == "GI":
        prev = _verified_previous(h, day, runs)
    pos, pop, grade = prev.get("chakujun"), prev.get("ninki"), prev.get("class")
    sexage = re.fullmatch(r"[牡牝セ騸](\d+)", norm(h.get("sexage")))
    trainer = norm(h.get("trainer")).split()
    line = (h.get("sireline") or {}).get("line")
    jockey = jockey_names.canon(h.get("jockey")) if h.get("jockey") else ""
    weight = finite_number(h.get("today_weight"), positive=True)
    gate = finite_number(h.get("waku"), integer=True, positive=True)
    ranks = h["win_ninki"]

    def seen(test):
        if any(test(x) for x in runs):
            return True
        return False if complete and runs else None

    values = {
        "1〜3番人気": ranks <= 3, "5番人気以内": ranks <= 5,
        "1〜4枠": gate <= 4 if gate else None,
        "4〜5歳": int(sexage[1]) in (4, 5) if sexage else None,
        "栗東所属": trainer[0] == "栗東" if trainer and trainer[0] in ("美浦", "栗東") else None,
        "ノーザンファーム生産": norm(h.get("farm")) == "ノーザンファーム" if h.get("farm") else None,
        "父がサンデーサイレンス系": line == "サンデーサイレンス系" if line and line != "不明" else None,
        "外国出身の騎手（短期免許を含む）": "." in jockey if jockey else None,
        "馬体重460kg以上": weight >= 460 if weight else None,
        "馬体重480kg以上": weight >= 480 if weight else None,
        "前走が重賞（海外を含む）": grade in GRADED if grade else None,
        "前走がGⅠ（海外を含む）": grade == "GI" if grade else None,
        "前走1着": pos == 1 if pos else None,
        "前走3着以内": pos <= 3 if pos else None,
        "前走5着以内": pos <= 5 if pos else None,
        "前走1〜3番人気": pop <= 3 if pop else None,
        "前走から中6週以上": (dt.date.fromisoformat(day) - dt.date.fromisoformat(prev["date"])).days >= 49 if prev else None,
        "GⅠ勝ちあり（海外を含む）": seen(lambda x: x["class"] == "GI" and x["chakujun"] == 1),
        "重賞勝ちあり": seen(lambda x: x["class"] in GRADED and x["chakujun"] == 1),
        "負けなし（全勝）": all(x["chakujun"] == 1 for x in runs) if complete and runs else None,
        "距離±200メートルの重賞で3着内あり": seen(lambda x: x["surface"] == ctx["surface"]
            and x["class"] in GRADED and x["distance"] and abs(x["distance"]-ctx["distance"]) <= 200
            and x["chakujun"] in (1, 2, 3)),
    }
    for surface in ("芝", "ダート"):
        values[f"同じ競馬場の{surface}で3着内あり"] = seen(lambda x: x.get("place") == ctx["venue"]
            and x["surface"] == surface and x["chakujun"] in (1, 2, 3))
    return values


# 同じ事実を厳しい条件から並べる。前走人気と当日人気、近走と通算の実績は別。
NESTED_RULES = (
    ("前走1着", "前走3着以内", "前走5着以内"),
    ("1〜3番人気", "5番人気以内"),
    ("馬体重480kg以上", "馬体重460kg以上"),
    ("前走がGⅠ（海外を含む）", "前走が重賞（海外を含む）"),
    ("GⅠ勝ちあり（海外を含む）", "重賞勝ちあり"),
)


def distinct_rules(available):
    """全頭で確認できる条件のうち、同一指標は一度だけ数える。内訳は表示用に返す。"""
    merged = {}
    removed = set()
    for group in NESTED_RULES:
        active = [name for name in group if name in available]
        if len(active) > 1:
            merged[active[0]] = {name: available[name] for name in active[1:]}
            removed.update(active[1:])
    return {k: v for k, v in available.items() if k not in removed}, merged


def compare(runners, ctx):
    event = match(ctx)
    if not event:
        return None
    rules = event["rules"]
    values = {h["key"]: facts(h, ctx, rules) for h in runners}
    # 発走前は一部だけ馬体重未発表の時間もある。不明の馬が有利にならないよう共通の分母で比較。
    available = {n: v for n, v in rules.items() if all(row.get(n) is not None for row in values.values())}
    used, merged = distinct_rules(available)
    # 軸の条件や一致数とは別に、確認できた直近のGⅠ好走だけを相手の比較に渡す。
    def previous_g1(row):
        grade, top = row.get("前走がGⅠ（海外を含む）"), row.get("前走3着以内")
        return None if grade is None or top is None else grade and top

    return {"name": event["name"], "years": event["years"], "through":event.get("through"),
            "previous_g1":{k: previous_g1(row) for k,row in values.items()},
            "used": used, "merged": merged,
            "omitted": [n for n in rules if n not in available],
            "old_misses": {k: [n for n in available if not row[n]] for k,row in values.items()},
            "misses": {k: [n for n in used if not row[n]] for k,row in values.items()}}
