"""発走前の血統評価。3着内の確率評価と、検証用の重賞の順序は別に保つ。"""
import datetime as dt
import math
import re
import traceback

import bets
import g1_dual
import g1_spread
import g1_review
import g1_signal
import grade_filter
import grade_patterns
import md_course
import md_top3
import popularity_top3
import race_flow
import strategy_snapshot
from race_fields import finite_number

PRIOR_VERSION = "md-common-2026-12-16-v2"
VERSION = "md-common-2026-12-16-v3"
PARTNER_VERSION = "g1-partners-20261216-v1"
PROBABILITY_VERSION = md_top3.VERSION + "+pooled-course-v1"
JST = dt.timezone(dt.timedelta(hours=9))


def rank_factor(h, size, day, table, *, course=None):
    """12/16の比較用の序列。人気帯だけ差を1/5とし、距離・場の平方根と全体の上限を維持。"""
    book = h.get("sire_book") or {}
    end = (book.get("scoring_period") or {}).get("end")
    if not end or end >= day:
        return 1.0
    rank = h["win_ninki"]
    group, ranks = (("1番人気", [1]) if rank == 1 else
                    ("2〜4番人気", range(2,5)) if rank <= 4 else
                    ("5〜9番人気", range(5,10)) if rank <= 9 else
                    ("10番人気以下", range(10, size+1)))
    band = [v for v in (book.get("tables") or {}).get("popularity", []) if v.get("group") == group]
    pr = dr = vc = 1.
    if len(band) == 1 and table and table["period"][-1] < day:
        row = band[0]
        rate = finite_number(row.get("top3"))
        n = finite_number(row.get("n"), integer=True, positive=True)
        bucket = popularity_top3.field_bucket(size)
        cells = [table["cells"].get(f"{r}|{bucket}") for r in ranks]
        rates = [v["top3"] for v in cells if v and type(v.get("top3")) in (int,float) and 0 <= v["top3"] <= 1]
        if rate is not None and 0 <= rate <= 1 and n and n >= 30 and sum(rates) > 0:
            pr += md_top3.WEIGHT * n / (n+100) * (rate / (sum(rates)/len(rates)) - 1)
    if course is not None:
        # 同じ出走を距離・場・同コースの3回使うのを避ける。
        return max(.75, min(1.33, pr * course))
    dist = (h.get("md_conditions") or {}).get("distance") or {}
    rate, other = (finite_number(dist.get(k)) for k in ("rate", "other"))
    n, other_n = (finite_number(dist.get(k), integer=True, positive=True) or 0 for k in ("n", "other_n"))
    if (min(n, other_n) >= 30 and rate is not None and other is not None
            and 0 <= rate <= 1 and 0 < other <= 1):
        dr = (n * rate / other + 200) / (n+200)
    venue = book.get("venue") or {}
    if venue.get("scoring_eligible") is not False:
        vc = finite_number(venue.get("rel_adj"), positive=True) or 1.
    return max(.75, min(1.33, pr * math.sqrt(dr) * math.sqrt(vc)))


def _grade_basis(runners):
    inv = [1/h["odds"] for h in runners]
    total = math.fsum(inv)
    win = {i:v/total for i,v in enumerate(inv)}
    return win, bets.top3_probs(win, lam=1., tau=1.)


def grade_order(runners, misses, factors):
    """同じ共通点数なら軸は勝率順、相手は3着内順。係数を掛けた値は確率として表示しない。"""
    keys = [h["key"] for h in runners]
    rank = {h["key"]:h["win_ninki"] for h in runners}
    win, top3 = _grade_basis(runners)
    def order(i, first):
        k = keys[i]
        p = win[i] if first else top3[f"{i:02}"]
        return (len(misses[k]), -p*factors[k], rank[k])
    head = min(win, key=lambda i:order(i, True))
    others = sorted((i for i in win if i != head), key=lambda i:order(i, False))
    return [keys[i] for i in [head] + others]


def ticket_type(price):
    return "馬単" if price <= 2.9 else "馬連" if price < 6 else "ワイド"


def partner_order(runners, order, misses, factors, previous):
    """GⅠの比較専用。◎・○を固定し、共通点を一つだけ外した前走GⅠ好走馬を▲と比べる。"""
    keys = list(order)
    if len(keys) < 4 or misses[keys[2]]:
        return keys
    candidates = [k for k in keys[3:] if len(misses[k]) == 1]
    if not candidates:
        return keys
    _, top3 = _grade_basis(runners)
    # 同オッズの端数で入れ替えない。値は順位の比較専用で確率やEVには使わない。
    score = {h["key"]:round(top3[f"{i:02}"] * factors[h["key"]], 12)
             for i,h in enumerate(runners)}
    possible = [k for k in candidates if score[k] > score[keys[2]]]
    if any(type(previous.get(k)) is not bool for k in possible):
        return keys  # 比較に必要な前走が不明。欠測を「凡走」にしない。
    eligible = [k for k in possible if previous[k]]
    if eligible:
        chosen = max(eligible, key=score.get)
        keys.remove(chosen)
        keys.insert(2, chosen)
    return keys


def _course_plan(view, runners, day, misses, scores, table, *, going=None):
    """馬場不問と発表馬場は、どちらも補正前の同じ確率・順位を出発点にする。"""
    rows = {x["key"]: x for x in view["entries"]}
    if (len(rows) != len(runners) or len(view["entries"]) != len(rows)
            or any(rows[h["key"]]["horse_id"] != h["horse_id"] for h in runners)):
        raise ValueError("コースの出走馬が不一致")
    keys = [h["key"] for h in runners]
    matched, adjustments = {}, {}
    for k in keys:
        row = rows[k]
        cell = row["by_going"][going] if going else row["all"]
        matched[k] = cell["matched"] if row["verified"] else 0
        adjustments[k] = md_course.multiplier(cell) if row["verified"] else None
    probs = md_course.trial_probs([scores[k]["top3"] for k in keys], [adjustments[k] for k in keys])
    if misses is not None:
        factors = {h["key"]:rank_factor(h, len(runners), day, table, course=adjustments[h["key"]])
                   for h in runners}
        order = grade_order(runners, misses, factors)
    else:
        factors = {}
        pop = {h["key"]:h["win_ninki"] for h in runners}
        order = [k for k,p in sorted(zip(keys,probs), key=lambda pair:(-pair[1],pop[pair[0]]))]
    return order, factors, dict(zip(keys,probs)), adjustments, matched


def _comparison(order, probs, matched, bykey, through, version, graded, going=None):
    """全頭を同じ版・時刻で保存。軸が変われば比較用の券種もその軸で決め直す。"""
    ticket = ticket_type(bykey[order[0]]["odds"]) if graded else None
    return {k:dict(version=version, through=through, going=going,
                   matched=matched[k], rank=i, ticket=ticket, top3=probs[k])
            for i,k in enumerate(order,1)}


def _post(date, post_time):
    try:
        return dt.datetime.strptime(date+" "+post_time,"%Y-%m-%d %H:%M").replace(tzinfo=JST)
    except (ValueError, TypeError):
        return None


def position_preview(d, date, post_time, now=None):
    """出馬表の確定後、オッズの発売前でも位置取りを確認可能。"""
    post = _post(date, post_time)
    if (not post or (now or dt.datetime.now(JST)) >= post or d.get("result")
            or (d.get("odds_meta") or {}).get("status") == "result"
            or (d.get("card_update") or {}).get("status") in ("error", "mismatch")
            or (d.get("race_status") or {}).get("phase") != "card_ready"
            or (d.get("context") or {}).get("date") != date):
        return None
    view = race_flow.analysis(d["race_id"], d["context"], d["horses"])
    if view:
        for entry in view["entries"]:
            for r in entry["runs"]:
                r["pace"] = race_flow.result_pace(r["race_id"], past_date=r["date"], horse_id=entry["horse_id"])
    return view


def waiting(d, date, post_time, now=None):
    """発売・出馬表確定待ちは、条件だけを知らせる。"""
    post = _post(date, post_time)
    if (not post or (now or dt.datetime.now(JST)) >= post or d.get("result")
            or (d.get("odds_meta") or {}).get("status") == "result"
            or not re.fullmatch(r"\d{4}(?:0[1-35-9]|10)\d{6}", d.get("race_id") or "")):
        return None
    event = grade_patterns.match(d.get("context") or {})
    if event:
        rules, merged = grade_patterns.distinct_rules(event["rules"])
        return dict(name=event["name"], years=event["years"], rules=rules, merged=merged,
                    shortlist=grade_filter.shortlist(d["context"],rules))
    return None


def for_live(d, date, post_time, now=None):
    """発売中のスナップショットのみ。後日の確定値・未来の成績で当時の予想を再生成しない。"""
    now = now or dt.datetime.now(JST)
    meta = d.get("odds_meta") or {}
    prediction = d.get("prediction") or {}
    rid = d.get("race_id") or ""
    ctx = d.get("context") or {}
    if (d.get("result") or ctx.get("date") != date or ctx.get("surface") not in ("芝","ダート")
            or not re.fullmatch(r"\d{4}(?:0[1-35-9]|10)\d{6}", rid) or rid[:4] != date[:4]
            or (d.get("card_update") or {}).get("status") in ("error","mismatch")
            or (d.get("race_status") or {}).get("phase") != "card_ready"
            or not prediction.get("ready") or prediction.get("provisional")
            or prediction.get("odds_status","middle") != "middle" or meta.get("status") != "middle"):
        return None
    try:
        post = _post(date, post_time)
        stamp = strategy_snapshot._time(meta.get("official_datetime"), official=True)
        if not post or now >= post or not 0 <= (now-stamp).total_seconds() < strategy_snapshot.MAX_ODDS_AGE_SECONDS:
            return None
        strategy_snapshot._runners(d)
    except (TypeError, ValueError):
        return None
    runners = [h for h in d["horses"] if h["runner_status"] == "entered"]
    scores = md_top3.estimate(runners, date)
    if not scores:
        return None
    if any(h["win_ninki"] != i for i,h in enumerate(sorted(runners, key=lambda h:(h["odds"],h["win_ninki"])),1)):
        return None
    common = grade_patterns.compare(runners, ctx)
    graded = bool(common and common["used"])
    bykey = {h["key"]: h for h in runners}
    table = popularity_top3.table() if graded else None
    factors = {k:rank_factor(h, len(runners), date, table) for k,h in bykey.items()} if graded else {}
    keys = (grade_order(runners, common["misses"], factors) if graded
            else sorted(scores, key=lambda k:(-scores[k]["top3"],bykey[k]["win_ninki"])))
    extras = {}
    try:
        view = md_course.preview(rid, ctx, runners)
        if view:
            misses = common["misses"] if graded else None
            pooled = _course_plan(view, runners, date, misses, scores, table)
            order, new_factors, probs, adjustments, matched = pooled
            baseline = _comparison(keys, {k:x["top3"] for k,x in scores.items()}, matched,
                                   bykey, view["through"], PRIOR_VERSION, graded)
            going = view["official"]
            check_order, _, check_probs, _, check_matched = (
                _course_plan(view, runners, date, misses, scores, table, going=going)
                if going else pooled)
            checks = _comparison(check_order, check_probs, check_matched, bykey, view["through"],
                                 md_course.VERSION, graded, going)
            updated = {k:dict(scores[k], top3=probs[k], course_factor=adjustments[k],
                              course_baseline=baseline[k], course_check=checks[k]) for k in keys}
            extras["course"] = dict(view, mode="pooled", applied=sum(v is not None for v in adjustments.values()))
            # 全頭が揃ってから切り替える。破損時は従来の重賞予想だけを返す。
            keys, factors, scores = order, new_factors, updated
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError, AttributeError, IndexError):
        traceback.print_exc()
        extras["course_error"] = "コース別集計を確認できないため、従来の条件で評価しました。"
    if graded:
        # 重複除外の検証ではコース補正を固定し、条件の数え方だけを変える。
        old = grade_order(runners, common["old_misses"], factors) if common["merged"] else keys
        previous = {key: i for i, key in enumerate(old, 1)}
        old_ticket = ticket_type(bykey[old[0]]["odds"])
    partner_ranks = {}
    if graded and extras.get("course") and md_course.flat_g1(ctx.get("grade"), ctx["surface"]):
        try:
            through = dt.date.fromisoformat(common["through"])
        except (KeyError, TypeError, ValueError):
            through = None
        if through and through.isoformat() == common["through"] and through.year == int(date[:4])-1:
            alternate = partner_order(runners, keys, common["misses"], factors, common["previous_g1"])
            partner_ranks = {key:i for i,key in enumerate(alternate,1)}
    entries = []
    for i,k in enumerate(keys):
        h = bykey[k]
        entry = dict(key=k, horse_id=h["horse_id"], umaban=h["umaban"], rank=i+1, **scores[k])
        if graded:
            entry.update(fails=common["misses"][k], order_factor=factors[k], mark="◎○▲"[i:i+1],
                         previous_rank=previous[k], previous_ticket=old_ticket)
        if partner_ranks:
            entry["partner_check"] = dict(version=PARTNER_VERSION, through=common["through"],
                                          ticket=ticket_type(bykey[keys[0]]["odds"]), rank=partner_ranks[k],
                                          previous_g1_top3=common["previous_g1"][k])
        entries.append(entry)
    if graded:
        view = grade_filter.shortlist(ctx,common["used"],common["misses"])
        if view:
            extras["shortlist"] = view
            trial = grade_filter.trial(view,runners,common["misses"],factors,keys,grade_order)
            if trial:
                entries[0]["filter_check"] = trial
    if partner_ranks:
        spread = g1_spread.build(entries, ticket_type(bykey[keys[0]]["odds"]))
        if spread:
            checks, extras["spread"] = spread
            for entry in entries:
                entry["spread_check"] = checks[entry["key"]]
            # 軸の説明用。いずれも市場の基準は共通。比較用の順位で標準予想を上書きしない。
            kind = entries[0]["partner_check"]["ticket"]
            trend = grade_order(runners, common["misses"], dict.fromkeys(keys, 1.0))
            sire = grade_order(runners, {k: [] for k in keys}, factors)
            entries[0]["axis_check"] = g1_review.axis_check(runners, entries, kind, trend[0], sire[0])
            if extras["spread"]["width"] == 5:
                checks[keys[0]]["pair_trial"] = g1_review.pair_trial(alternate, kind)
                checks[keys[0]]["dual_trial"] = g1_dual.build(
                    alternate, kind, runners, factors, ctx, _grade_basis)
    # 全馬分の位置取りは分析本体に保存。軽い答え合わせ用の写しには確率を1組だけ残す。
    flow = d.get("race_flow")
    if partner_ranks and extras.get("spread"):
        rows = [dict(e, odds=bykey[e["key"]]["odds"], win_ninki=bykey[e["key"]]["win_ninki"]) for e in entries]
        check = g1_signal.comparison(rows, common["used"], flow, date)
        if check:
            entries[0]["signal_check"] = check
    if g1_signal.valid_pace(flow, date):
        entries[0]["pace_check"] = {k: flow[k] for k in ("version", "base", "pace","through")}
    return dict(version=VERSION, probability_version=PROBABILITY_VERSION, entries=entries,
                common={k:v for k,v in common.items() if k not in ("misses", "old_misses", "previous_g1")} if common else None,
                ticket=ticket_type(bykey[keys[0]]["odds"]) if graded else None,
                at=stamp.isoformat(), valid_until=min(post, stamp+dt.timedelta(seconds=strategy_snapshot.MAX_ODDS_AGE_SECONDS)).isoformat(),
                independent_edge_validated=False, **extras)
