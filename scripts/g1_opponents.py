"""中央平地の予想で、相手の強さを近走と発走前までの保存結果から点検する。追加加点なし。"""
from collections import Counter, defaultdict
from datetime import date
import json
from pathlib import Path
import re

from netkeiba import JRA_VENUES
from pnl import flat_g1
from race_fields import finite_number, norm

DATA = Path(__file__).resolve().parents[1] / "data"
VERSION = "opponents-20261216-v1"
GRADED = ("GI", "GII", "GIII")


def _day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def _race(rid, day, venue):
    return (isinstance(rid, str) and re.fullmatch(r"[0-9]{10}(?:0[1-9]|1[0-2])", rid)
            and _day(day) and rid[:4] == day[:4] and rid[6:8] != "00" and rid[8:10] != "00"
            and rid[4:6] in JRA_VENUES and rid[4:6] != "04" and JRA_VENUES[rid[4:6]] == venue)


def _strength(h, observed, day):
    # 表示するのは今回の出走馬平均との差。過去の対戦時点の点とは区別する。
    fr, ai = h.get("form_rating") or {}, h.get("form_ai") or {}
    if not isinstance(fr, dict) or not isinstance(ai, dict):
        return None
    last, through = fr.get("last"), fr.get("through")
    rating = finite_number(ai.get("rating"))
    if (rating is not None and fr.get("prior") is False and not fr.get("abroad")
            and type(fr.get("runs")) is int and fr["runs"] > 0
            and _day(last) and _day(through) and observed <= last <= through < day):
        return dict(relative=rating, through=through)
    return None


def meetings(race_id, ctx, horses):
    """APIの正規化済み直近5走を使用。馬番未定でも現在の識別はkey・馬IDで行う。"""
    day = ctx.get("date")
    if (not flat_g1(ctx.get("grade"), ctx.get("surface"))
            or not _race(race_id, day, ctx.get("venue"))):
        return {}
    for k in ("key", "horse_id"):
        ids = [h.get(k) for h in horses]
        if any(not isinstance(v, str) or not v.strip() for v in ids) or len(set(ids)) != len(ids):
            return {}
    return _meetings(_past(race_id, day, horses), day)


def _past(race_id, day, horses):
    shared = defaultdict(list)
    for h in horses:
        if (h.get("runner_status", "entered") != "entered" or not isinstance(h.get("past"), list)
                or not isinstance(h.get("name"), str) or not h["name"].strip()):
            continue
        for p in h["past"][:5]:
            if not isinstance(p, dict):
                continue
            rid, when = p.get("race_id"), p.get("date")
            finish, size, num = p.get("chakujun"), p.get("n_field"), p.get("umaban")
            if (not _race(rid, when, p.get("place")) or rid == race_id or when >= day
                    or p.get("surface") not in ("芝", "ダート") or p.get("abroad")
                    or p.get("horse_id", h["horse_id"]) != h["horse_id"]
                    or p.get("result_status") != "finished" or not norm(p.get("race_name"))
                    or any(type(v) is not int for v in (finish, size, num, p.get("distance")))
                    or not 2 <= size <= 18 or not 1 <= finish <= size or not 1 <= num <= 18
                    or p["distance"] <= 0):
                continue
            raw = norm(p.get("chakujun_raw"))
            if raw and finite_number(raw, integer=True) != finish:
                continue
            shared[rid].append((h, p))
    return shared


def _meetings(shared, day):
    out = defaultdict(list)
    for rid, group in shared.items():
        if len(group) < 2:
            continue
        group.sort(key=lambda v: v[1]["chakujun"])
        race = group[0][1]
        if (len(group) > race["n_field"] or len({h["key"] for h, _ in group}) != len(group)
                or len({p["umaban"] for _, p in group}) != len(group)
                or any(p[k] != race[k] for _, p in group
                       for k in ("date", "surface", "distance", "n_field", "race_name"))):
            continue
        for h, own in group:
            behind = [dict(key=r["key"], horse_id=r["horse_id"], name=r["name"],
                           finish=p["chakujun"], strength=_strength(r, race["date"], day))
                      for r, p in group if p["chakujun"] > own["chakujun"]]
            if behind:
                out[h["key"]].append(dict(race_id=rid, date=race["date"], race_name=race["race_name"],
                                           finish=own["chakujun"], behind=behind))
    return {k: sorted(v, key=lambda x: x["date"], reverse=True) for k, v in out.items()}


def _results(start, day, race_id):
    """保存済みの該当期間だけを日付順に読む。同日の重複はJRA公式を優先。"""
    days = defaultdict(list)
    for source in ("market", "jra"):
        for path in (DATA / source).glob("20*.json"):
            when = path.stem
            if start <= when < day and _day(when):
                days[when].append((source, path))
    done = set()
    for when in sorted(days):
        rows = {}
        for source, path in days[when]:
            obj = json.loads(path.read_bytes())
            if source == "market":
                if obj["date"] != when:
                    raise ValueError("保存結果の日付が不一致")
                obj = obj["races"]
            seen = set()
            for r in obj:
                rid = r.get("race_id")
                if (rid == race_id or r.get("date") != when or not _race(rid, when, r.get("venue"))
                        or r.get("surface") not in ("芝", "ダート", "ダ") or r.get("final") is False
                        or r.get("provisional") or not (r.get("payout") or {}).get("単勝")
                        or not r.get("name") or not isinstance(r.get("runners"), list)):
                    continue
                if rid in seen or rid in done:
                    raise ValueError("保存結果に同じレースが重複")
                seen.add(rid)
                rows[rid] = r
        done.update(rows)
        yield from rows.values()


def _finishers(r):
    """実際に完走した馬だけで先着関係・後続成績を調べる。"""
    entries = r["runners"]
    ids = set()
    nums = set()
    finishers = {}
    for h in entries:
        hid, num, pos = h.get("horse_id"), h.get("umaban"), h.get("finish")
        if (not isinstance(hid, str) or not re.fullmatch("[0-9]{10}", hid)
                or hid in ids or type(num) is not int or not 1 <= num <= 18 or num in nums):
            return {}
        ids.add(hid)
        nums.add(num)
        if h.get("finish_raw") in ("取消", "除外", "中止", "失格"):
            if pos is not None:
                return {}
            continue
        if (type(pos) is not int or not 1 <= pos <= len(entries)
                or h.get("finish_raw") != str(pos) or not h.get("name")):
            return {}
        finishers[hid] = h
    places = sorted(x["finish"] for x in finishers.values())
    if not places or places[0] != 1 or any(n != i and n != places[i-2] for i, n in enumerate(places, 1)):
        return {}
    return finishers


def _match(r, finishers, hid, p):
    """過去の馬番だけで決めず、馬IDと結果の当事者を照合する。"""
    own = finishers.get(hid)
    if not own or (own["umaban"], own["finish"]) != (p["umaban"], p["chakujun"]):
        return False
    starters = sum(h["finish_raw"] not in ("取消", "除外") for h in r["runners"])
    return (r["date"] == p["date"] and r["distance"] == p["distance"]
            and ("ダート" if r["surface"] == "ダ" else r["surface"]) == p["surface"]
            and p["n_field"] in (starters, len(r["runners"])))


def _collect(race_id, day, shared):
    """照合した対戦から先着相手を追跡する。今回不出走の馬も馬IDで追う。"""
    start = min(p["date"] for group in shared.values() for _, p in group)
    matched = Counter()
    beaten, history = defaultdict(dict), defaultdict(list)
    targets = set()
    through = None
    for r in _results(start, day, race_id):
        through = r["date"]
        group = shared.get(r["race_id"], ())
        if not group and not any(h.get("horse_id") in targets for h in r["runners"]):
            continue
        finishers = _finishers(r)
        for hid in targets.intersection(finishers):
            history[hid].append((r, finishers[hid]["finish"]))
        seen = Counter(a["key"] for a, _ in group)
        for h, p in group:
            k = h["key"]
            if seen[k] != 1 or not _match(r, finishers, h["horse_id"], p):
                continue
            matched[k] += 1
            for hid, opp in finishers.items():
                if p["chakujun"] < opp["finish"]:
                    beaten[k][hid] = (r, opp, p["chakujun"])
                    targets.add(hid)
    return through, matched, beaten, history


def _rank(item):
    r, pos = item
    graded = pos <= 3 and r.get("grade") in GRADED
    return (not graded, pos, r["date"], r["race_id"])


def _record(beaten, history, runs, matched, error):
    """同じ相手に複数回先着した場合は直近の対戦を採用。後続実績は馬ごとに一度だけ集計。"""
    if not error and not runs:
        error = "対象の中央平地の完走記録なし"
    if not error and matched < runs:
        error = "近走の保存結果が不足、または馬柱と不一致"
    status = "unavailable" if not matched else "partial" if matched < runs else "ok"
    count = dict(followed=0, winners=0, top3=0, graded_top3=0)
    examples = []
    for hid, (meet, opp, own_finish) in beaten.items():
        after = [(r, n) for r, n in history.get(hid, []) if r["date"] > meet["date"]]
        if not after:
            continue
        count["followed"] += 1
        count["winners"] += any(n == 1 for _, n in after)
        count["top3"] += any(n <= 3 for _, n in after)
        count["graded_top3"] += any(n <= 3 and r.get("grade") in GRADED for r, n in after)
        r, pos = min(after, key=_rank)
        examples.append((_rank((r, pos)), dict(horse_id=hid, name=opp["name"], finish=opp["finish"], own_finish=own_finish,
                        race_id=meet["race_id"], date=meet["date"], race_name=meet["name"],
                        later_id=r["race_id"], later_name=r["name"], later_date=r["date"],
                        later_grade=r.get("grade") or "", later_finish=pos)))
    examples.sort(key=lambda pair: (pair[0], pair[1]["horse_id"]))
    return dict(status=status, reason=error, runs=runs, matched=matched, beaten=len(beaten),
                examples=[x for _, x in examples[:3]], **count)


def inspect(race_id, ctx, horses, ready):
    """全馬の対戦確認を予想時に実行。照合できない場合も未取得理由を返す。"""
    day = ctx.get("date")
    if (ctx.get("surface") not in ("芝", "ダート")
            or not _race(race_id, day, ctx.get("venue"))):
        return None, {}, {}
    entries = [h for h in horses if h.get("runner_status", "entered") not in ("cancelled", "excluded")]
    reason = ""
    if not ready or any(h.get("runner_status", "entered") != "entered" for h in entries):
        reason = "出走情報の照合待ち"
    for k in ("key", "horse_id"):
        ids = [h.get(k) for h in entries]
        if any(not isinstance(i, str) or not i.strip() for i in ids) or len(set(ids)) != len(ids):
            reason = "馬IDまたは識別子が不明・重複"
    shared = {} if reason else _past(race_id, day, entries)
    direct = _meetings(shared, day)
    runs = Counter()
    for group in shared.values():
        runs.update({h["key"] for h, _ in group})
    through, matched, beaten, history = None, Counter(), {}, {}
    if shared:
        try:
            through, matched, beaten, history = _collect(race_id, day, shared)
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            reason = "保存結果を照合できません"
    by = {}
    for h in entries:
        key = h.get("key")
        if isinstance(key, str):
            by[key] = _record(beaten.get(key, {}), history, runs[key], matched[key], reason)
    checked = sum(x["matched"] > 0 for x in by.values())
    ok = checked and all(x["status"] == "ok" for x in by.values())
    if not reason and not ok:
        reason = "一部の近走が照合できません" if checked else "照合できた近走なし"
    summary = dict(version=VERSION, status="ok" if ok else "partial" if checked else "unavailable",
                   total=len(entries), checked=checked, through=through, reason=reason)
    return summary, by, direct
