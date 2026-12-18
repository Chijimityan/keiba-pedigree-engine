"""重賞別に前年までの勝ち馬条件を翌年に確認。軸との比較専用、印・相手・金額は維持する。"""
import datetime as dt
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path

import grade_patterns
from race_fields import canonical_class

VERSION = "grade-filter-20261216-v1"
PATH = Path(__file__).resolve().parents[1] / "data/models/grade_filter.json"
MARKET = {"1〜3番人気","5番人気以内"}


def signature(event):
    raw = json.dumps(event, ensure_ascii=False, sort_keys=True, separators=(",",":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@lru_cache(maxsize=1)
def model():
    return json.loads(PATH.read_text(encoding="utf-8"))


def assess(name, samples):
    """各年の該当馬の勝数と単勝からの見込みを比較。いずれか1年だけの差は残さない。"""
    wins = sum(x["won"] for x in samples)
    expected = math.fsum(x["mass"] for x in samples)
    gaps = [x["won"]-x["mass"] for x in samples]
    # 最も差が出た1年を外した値が、全ての1年除外のうち最小。
    rest = math.fsum(gaps) - max(gaps) if gaps else None
    if name in MARKET:
        status = "market"
    elif len(samples) < 3:
        status = "few"
    elif wins <= expected:
        status = "below"
    elif rest <= 1e-10:
        status = "fragile"
    else:
        status = "candidate"
    return dict(n=len(samples), wins=wins, expected=expected, status=status)


def select(rules, history, misses=None):
    """全頭の可否と入れ子の処理が済んだ条件のみ。買い目決定後に緩い条件を戻さない。"""
    stats = {}
    keep = []
    for name in rules:
        stat = assess(name, history.get(name, []))
        if misses is not None:
            count = sum(name not in failed for failed in misses.values())
            stat["matched"] = count
            if count in (0, len(misses)):
                stat["status"] = "constant"
        stats[name] = stat
        if stat["status"] == "candidate":
            keep.append(name)
    return stats, keep


def shortlist(ctx, rules, misses=None):
    """古い集計、別コース、当年以降の評価を参照しない。資料不整合時は比較だけ保留。"""
    try:
        event = grade_patterns.match(ctx)
        if not event or not rules:
            return None
        data = model()
        if data["version"] != VERSION or not set(rules) <= event["rules"].keys():
            return None
        src = data["events"][event["key"]]
        cutoff = dt.date.fromisoformat(event["through"])
        if (src["signature"] != signature(event) or ctx.get("venue") != event["venue"]
                or cutoff.year + 1 != dt.date.fromisoformat(ctx["date"]).year):
            return None
        for name in rules:
            rows = src["history"][name]
            years = [dt.date.fromisoformat(x["day"]).year for x in rows]
            if years != sorted(set(years)) or not set(years) <= set(event["years"]):
                return None
            if any(dt.date.fromisoformat(x["day"]) > cutoff or type(x["won"]) is not int
                   or x["won"] not in (0,1) or type(x["mass"]) not in (float,int)
                   or not 0 < x["mass"] < 1 for x in rows):
                return None
        stats, keep = select(rules,src["history"],misses)
        return dict(version=VERSION, event=event["key"], grade=event["grade"], through=event["through"],
                    rules=stats, keep=keep)
    except (KeyError, AttributeError, TypeError, OSError, ValueError, ArithmeticError):
        return None


def trial(view, runners, misses, factors, order, grade_order):
    """同じ単勝・父・コース補正で軸を比較。条件が残らない場合は代替軸を作らない。"""
    if not view or not view["keep"]:
        return None
    keys = set(view["keep"])
    narrowed = {k:[f for f in bad if f in keys] for k,bad in misses.items()}
    pick = grade_order(runners,narrowed,factors)[0]
    horses = {h["key"]:h["horse_id"] for h in runners}
    return dict(version=VERSION, event=view["event"], grade=view["grade"], through=view["through"],
                keep=view["keep"], head=order[0], pick=pick, horse_id=horses[pick])


def measure(day, grade, ordered):
    """同一出走馬・発走前の締切・公式結果の照合後、保存した2頭だけを比べる。"""
    try:
        head = ordered[0]
        r = head["md_forecast"].get("filter_check")
        if (not r or r["version"] != VERSION or not isinstance(r["event"],str) or not r["event"]
                or r["grade"] not in ("GI","GII") or canonical_class("",grade) != r["grade"]
                or dt.date.fromisoformat(r["through"]).year + 1 != dt.date.fromisoformat(day).year
                or head["key"] != r["head"] or sum(h["win"] for h in ordered)!=1
                or any("filter_check" in h["md_forecast"] for h in ordered[1:])):
            return None
        alt, = [h for h in ordered if h["key"]==r["pick"] and h["horse_id"]==r["horse_id"]]
        names = r["keep"]
        if (not isinstance(names,list) or not names or len(names)!=len(set(names))
                or any(not isinstance(name,str) or not name or name in MARKET for name in names)):
            return None
        for name in names:
            counts = sum(name in h["md_forecast"]["fails"] for h in ordered)
            if not 0 < counts < len(ordered):
                return None
        return dict(grade=r["grade"], changed=int(alt is not head), wins=int(head["win"]),
                    trial_wins=int(alt["win"]), top3=int(head["top3"]), trial_top3=int(alt["top3"]))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return None


def summarize(rows):
    out = {}
    for r in rows:
        group = out.setdefault(r["grade"],dict(n_races=0))
        group["n_races"] += 1
        for key,val in r.items():
            if key!="grade":
                group[key] = group.get(key,0)+val
    return out
