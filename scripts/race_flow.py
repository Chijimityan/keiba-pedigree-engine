"""事前の位置取りとペースの参考分析。通過順は当日より前のJRA平地だけを使う。"""
import datetime as dt
from functools import lru_cache
import json
import math
from pathlib import Path
import re
from statistics import median

from race_fields import norm, normalize_runs

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "data/models/pace.json"
VERSION = "position-20261216-v1"
LABELS = ("S", "M", "H")
TRACKS = ("札幌", "函館", "福島", "東京", "中山", "中京", "京都", "阪神", "小倉")


def passage(text, size):
    """最初の記録と4角を区別する。1地点だけのときは序盤として使わない。"""
    s = norm(text)
    if (type(size) is not int or not 2 <= size <= 18
            or not re.fullmatch(r"[0-9]{1,2}(?:[- ]+[0-9]{1,2}){1,3}", s.replace(" - ", "-"))
            or "--" in s.replace(" ", "")):
        return None
    values = [int(x) for x in re.split(r"[- ]+", s)]
    return values if all(1 <= x <= size for x in values) else None


def sample(h, ctx, rid):
    """直近5走を上限とし、同路面で通過順が分かる新しい3走まで。"""
    seen, days, records = set(), set(), []
    history = h.get("past")
    if not isinstance(history,(list,tuple)):
        return []
    for raw in history:
        if not isinstance(raw, dict):
            continue
        try:
            rows = normalize_runs([raw], as_of=ctx["date"])
        except (ValueError, TypeError, OverflowError):
            continue
        if rows:
            records.extend(rows)
    result = []
    for r in sorted(records, key=lambda x: x["date"], reverse=True):
        race_id = str(r.get("race_id") or "")
        if (race_id and (race_id == rid or race_id in seen)) or r["date"] in days:
            continue
        if len(days) >= 5:
            break
        days.add(r["date"])
        seen.add(race_id)
        if r["result_status"] != "finished" or r["surface"] != ctx["surface"]:
            continue
        n, finish = r["n_field"], r["chakujun"]
        order = passage(r.get("passage"), n)
        if not order or not finish or finish > n or not r["distance"]:
            continue
        result.append(dict(race_id=race_id, date=r["date"], place=r["place"], distance=r["distance"],
                           size=n, first=order[0], last=order[-1], finish=finish))
        if len(result) == 3:
            break
    return result


def profile(h, ctx, rid):
    runs = sample(h, ctx, rid)
    item = dict(key=h["key"], horse_id=h["horse_id"], style="不明", runs=runs)
    if not runs:
        return item
    early = [(r["first"]-1)/(r["size"]-1) for r in runs]
    leads = sum(r["first"] == 1 for r in runs)
    front = sum(x <= 1/3 for x in early)
    # 先頭を取ったのは何回か。1走だけの馬と位置取りに幅のある馬は画面上で区別。
    pos = median(early)
    style = ("逃げ候補" if leads*2 >= len(runs) else "先行" if pos <= 1/3 else
             "中団" if pos <= 2/3 else "後方")
    item.update(style=style, first_ratio=pos, leads=leads, front=front,
                variable=max(early)-min(early) >= .5,
                nearby=sum(abs(r["distance"]-ctx["distance"]) <= 400 for r in runs),
                gain=sum(r["last"]-r["finish"] >= 2 for r in runs),
                held=sum((r["last"]-1)*3 <= r["size"]-1 and r["finish"] <= 3 for r in runs))
    return item


def features(ctx, profiles, *, include_positions=True):
    """芝ダート・距離・場・頭数に、同路面での先頭率と前方率の2変数だけを追加。"""
    d = ctx["distance"]
    turf = float(ctx["surface"] == "芝")
    short, long = min(d-1600, 0)/400, max(d-1600, 0)/600
    x = [1., turf, short, long, short*turf, long*turf, (len(profiles)-12)/5]
    x.extend(float(ctx["venue"] == name) for name in TRACKS)
    if include_positions:
        known = [p for p in profiles if p["runs"]]
        if not known:
            return None
        for k, base in (("leads", .08), ("front", .35)):
            x.append((sum(p[k]/len(p["runs"]) for p in known)/len(known)-base)*5)
    return x


def predict(x, coefficients):
    scores = [math.fsum(a*b for a,b in zip(x, w, strict=True)) for w in coefficients]
    if len(scores) != 3 or not all(map(math.isfinite,scores)):
        raise ValueError("ペース推定の係数が不正です")
    values = [math.exp(v-max(scores)) for v in scores]
    return {key:v/sum(values) for key,v in zip(LABELS,values)}


@lru_cache(maxsize=1)
def model():
    return json.loads(MODEL.read_text(encoding="utf-8"))


def analysis(rid, ctx, horses):
    if (not re.fullmatch(r"[0-9]{4}(?:0[1-35-9]|10)[0-9]{6}", rid or "")
            or ctx.get("venue") not in TRACKS or ctx.get("surface") not in ("芝","ダート")
            or type(ctx.get("distance")) is not int or not 1000 <= ctx["distance"] <= 3600
            or ctx.get("straight_course")):
        return None
    try:
        day = dt.date.fromisoformat(ctx["date"]).isoformat()
    except (KeyError, ValueError, TypeError):
        return None
    if day != ctx["date"] or day[:4] != rid[:4]:
        return None
    if any(h.get("runner_status") not in ("entered", "cancelled", "excluded") for h in horses):
        return None
    runners = [h for h in horses if h["runner_status"] == "entered"]
    if not 5 <= len(runners) <= 18:
        return None
    for k in ("key", "horse_id"):
        ids = [h.get(k) for h in runners]
        if any(not isinstance(i,str) or not i.strip() for i in ids) or len(set(ids)) != len(ids):
            return None
    profiles = [profile(h, ctx, rid) for h in runners]
    profiles.sort(key=lambda p:(p.get("first_ratio",2), -len(p["runs"]), p["key"]))
    known = sum(bool(p["runs"]) for p in profiles)
    total = len(runners)
    result = dict(version=VERSION, entries=profiles, total=total, known=known,
                  one_run=sum(len(p["runs"]) == 1 for p in profiles),
                  lead_count=sum(p["style"] == "逃げ候補" for p in profiles),
                  front_count=sum(p["style"] in ("逃げ候補","先行") for p in profiles),
                  pace=None)
    if not known or known*10 < total*7:
        result["reason"] = "通過順のある馬が7割未満"
        return result
    try:
        m = model()
        if (m["version"] != VERSION or m["labels"] != list(LABELS)
                or dt.date.fromisoformat(m["through"]) >= dt.date.fromisoformat(day)):
            result["reason"] = "開催日前のモデルなし"
            return result
        base = predict(features(ctx, profiles, include_positions=False), m["base"])
        pace = predict(features(ctx, profiles), m["positions"])
        result.update(pace=pace, base=base, through=m["through"])
    except (OSError, KeyError, ValueError, TypeError, ArithmeticError):
        result["reason"] = "ペース推定の資料を確認できません"
    return result


def result_pace(rid, cache=None, *, past_date=None, horse_id=None):
    """保存済み結果の印。過去走の表示時はIDに加え日付・馬を検証。推定には渡さない。"""
    if not re.fullmatch(r"[0-9]{4}(?:0[1-9]|10)[0-9]{6}", rid or ""):
        return None
    try:
        raw = ((cache or ROOT/"data/cache") / ("result_"+rid+".html")).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    if ('rel="canonical" href="https://race.netkeiba.com/race/result.html?race_id='+rid+'"' not in raw
            or 'id="All_Result_Table"' not in raw):
        return None
    if past_date is not None:
        date = re.search(r'<title>[^<]*?(\d{4})年(\d{1,2})月(\d{1,2})日', raw)
        if not date or "%04d-%02d-%02d" % tuple(map(int, date.groups())) != past_date:
            return None
        table = raw.split('id="All_Result_Table"', 1)[1].split('</table>', 1)[0]
        if not horse_id or 'db.netkeiba.com/horse/'+horse_id+'"' not in table:
            return None
    marks = re.findall(r'RapPace_Title">ペース:\s*<span>([SMH])</span>', raw)
    return marks[0] if len(marks) == 1 else None
