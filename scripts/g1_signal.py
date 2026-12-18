"""GⅠのレース条件と脚質の比較記録。主予想、印、買い目には使わない。"""
import datetime as dt
import math
import race_flow

VERSION = "g1-signal-20261216-v1"
LIMIT = 0.20


def position(p):
    """前方が+1、後方が−1。1走だけ・近い距離の経験なし・不明は調整しない。"""
    x = p.get("first_ratio")
    if (len(p.get("runs") or []) < 2 or not p.get("nearby")
            or type(x) not in (int, float) or not 0 <= x <= 1):
        return 0.
    return 1. - 2. * x


def valid_pace(flow, day):
    """保存時も照合時も、日付と2組の確率を同じ基準で確認する。"""
    try:
        if not isinstance(flow,dict) or flow.get("version") != race_flow.VERSION:
            return False
        cutoff = dt.date.fromisoformat(flow["through"])
        if cutoff >= dt.date.fromisoformat(day):
            return False
        for name in ("base","pace"):
            ps = flow[name]
            if (not isinstance(ps,dict) or set(ps) != set(race_flow.LABELS)
                    or any(type(x) not in (float,int) or not 0 <= x <= 1 for x in ps.values())
                    or abs(math.fsum(ps.values())-1) > 1e-9):
                return False
        return True
    except (ValueError, TypeError, KeyError):
        return False


def pace_head(rows, score, flow, day):
    """コース等のみの想定と脚質を加えた想定を同条件で比較。発走後のデータは使わない。"""
    if not valid_pace(flow,day):
        return None
    try:
        profiles = {p["key"]:p for p in flow["entries"]}
        if (len(profiles) != len(flow["entries"]) or set(profiles) != set(score)
                or sum(bool(p["runs"]) for p in profiles.values())*10 < 7*len(rows)):
            return None
        for r in rows:
            p = profiles[r["key"]]
            if (p["horse_id"] != r["horse_id"] or not r["horse_id"] or
                    any(dt.date.fromisoformat(x["date"]) >= dt.date.fromisoformat(day) for x in p["runs"])):
                return None
        loc = {k:position(p) for k,p in profiles.items()}
        check = dict(through=flow["through"], model=race_flow.VERSION)
        leads = sum(p["style"] == "逃げ候補" for p in profiles.values())
        if leads != flow["lead_count"]:
            return None
        check.update(leads=leads, simple=simple_head(rows,score,loc,leads))
        for name in ("base", "pace"):
            ps = flow[name]
            gap = ps["S"] - ps["H"]
            check[name] = pick(rows, {k:v*(1+LIMIT*gap*loc[k]) for k,v in score.items()})
        return check
    except (ValueError, TypeError, KeyError, AttributeError):
        return None


def simple_head(rows, scores, loc, leads):
    direction = 1 if leads <= 1 else -1
    return pick(rows, {k:v*(1+LIMIT*direction*loc[k]) for k,v in scores.items()})


def pick(rows, scores, exclude=None):
    return min(rows, key=lambda h:(len(h["fails"]) - (exclude in h["fails"]),
                                   -scores[h["key"]], h["win_ninki"]))["key"]


def comparison(rows, rules, flow, day):
    """rowsは現行の順位順。単勝の基準、補正、参照した条件を固定する。"""
    inv = {h["key"]: 1/h["odds"] for h in rows}
    total = math.fsum(inv.values())
    prob = {k:p/total for k,p in inv.items()}
    score = {h["key"]:prob[h["key"]]*h["order_factor"] for h in rows}
    if len(score) != len(rows) or pick(rows,score) != rows[0]["key"]:
        return None
    checks = {}
    for rule in rules:
        keys = [h["key"] for h in rows if rule not in h["fails"]]
        if 0 < len(keys) < len(rows):
            checks[rule] = dict(n=len(keys), expected=math.fsum(prob[k] for k in keys),
                                without=pick(rows,score,rule))
    return dict(version=VERSION, head=rows[0]["key"], rules=checks, used=len(rules),
                flow=pace_head(rows, score, flow, day))


def measure(day, horses):
    """発走前に記録した候補を照合。保存が欠けた馬の順位や候補は作り直さない。"""
    try:
        entry = horses[0]["md_forecast"]
        check = entry.get("signal_check")
        by = {h["key"]:h for h in horses}
        if (not check or check["version"] != VERSION or check["head"] != horses[0]["key"]
                or len(by) != len(horses) or sum(h["win"] for h in horses) != 1
                or any("signal_check" in h["md_forecast"] for h in horses[1:])
                or any(type(h.get("odds_at_lock")) not in (float,int)
                       or not 1 <= h["odds_at_lock"] < math.inf for h in horses)):
            return None
        inv = {k:1/h["odds_at_lock"] for k,h in by.items()}
        total = math.fsum(inv.values())
        fails = {k:h["md_forecast"]["fails"] for k,h in by.items()}
        if any(not isinstance(v,list) or len(set(v)) != len(v)
               or any(not isinstance(n,str) or not n for n in v) for v in fails.values()):
            return None
        names = set().union(*fails.values())
        if (type(check["used"]) is not int or check["used"] < max(len(names),1)
                or set(check["rules"]) != names.difference(set.intersection(*(set(v) for v in fails.values())))):
            return None
        head = horses[0]
        rules = {}
        for name, stored in check["rules"].items():
            yes = [k for k in by if name not in fails[k]]
            mass = math.fsum(inv[k] for k in yes)/total
            if (type(stored["n"]) is not int or stored["n"] != len(yes)
                    or type(stored["expected"]) not in (int,float)
                    or not math.isclose(mass,stored["expected"],abs_tol=1e-10)):
                return None
            alt = by[stored["without"]]
            rules[name] = dict(n_races=1, wins=sum(by[k]["win"] for k in yes), expected=mass,
                               changed=int(alt is not head), with_wins=int(head["win"]), without_wins=int(alt["win"]),
                               gained=int(head["win"] and not alt["win"]), lost=int(alt["win"] and not head["win"]))
        axes = {}
        flow = check["flow"]
        if flow is not None:
            stamp = entry["pace_check"]
            if (not valid_pace(stamp,day) or stamp["version"] != flow["model"]
                    or flow["through"] != stamp["through"]
                    or type(flow["leads"]) is not int or not 0 <= flow["leads"] <= len(by)):
                return None
            for method in ("current","base","pace","simple"):
                h = head if method == "current" else by[flow[method]]
                axes[method] = dict(n_races=1, changed=int(h is not head), wins=int(h["win"]), top3=int(h["top3"]))
        return rules, axes
    except (KeyError, ValueError, TypeError, AttributeError, ArithmeticError, IndexError):
        return None


def summarize(samples):
    def combine(items):
        result = {}
        for group in items:
            for name, values in group.items():
                agg = result.setdefault(name, {})
                for key, value in values.items():
                    agg[key] = agg.get(key, 0) + value
        return result
    return dict(n_races=len(samples), rules=combine(r for r,_ in samples), axes=combine(a for _,a in samples))
