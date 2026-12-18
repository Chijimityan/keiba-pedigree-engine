"""あなたの収支：投票シートを「買った」で記録したレースの、使った額・払戻・差し引き（2026-11-21）。

ユーザー「血統エンジンさ、いくら負けたか？とかまで記録できるようにしたい」。

記録は data/user_store.json の bought:<race_id>（画面の「買った」で書く。iPhoneアプリからも同じ）：
  {"at": "<押した時刻 ISO>", "date": "2026-11-21", "label": "福島11R 福島記念",
   "bets": {"馬連:3-13": 10, "馬単:13-3": 2}}      ← 1口=100円。馬単・三連単は着順どおりの並び
結果は、JRA公式の data/jra/<日付>.json（あれば）→ 保存済みの結果ページ data/cache/result_<race_id>.html の順に読む。
**通信はしない**（結果がまだ無いレースは「結果待ち」。レースを開くと画面が結果を取りに行く）。
取消・除外の馬を含む買い目は返還（使った額をそのまま戻す）。競走中止は返還しない（JRAの決まり）。
"""
import datetime as dt
import itertools
import json
import os
from pathlib import Path
import unicodedata
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, HERE)

# 1組あたりの馬の数。シートの券種名（画面の BET と同じ）
SIZE = {"単勝": 1, "複勝": 1, "枠連": 2, "馬連": 2, "ワイド": 2, "馬単": 2, "三連複": 3, "三連単": 3}
ORDERED = {"馬単", "三連単"}
RENAME = {"3連複": "三連複", "3連単": "三連単"}
BET_KEY = re.compile(r"^(単勝|複勝|枠連|馬連|ワイド|馬単|三連複|三連単):(\d{1,2}(?:-\d{1,2}){0,2})$")


def store_path():
    env = os.environ.get("KEIBA_USER_STORE")
    return os.path.abspath(env) if env else os.path.join(BASE, "data", "user_store.json")


def load_bought(path=None):
    """{race_id: 記録}。ファイルが無ければ空。"""
    try:
        with open(path or store_path(), encoding="utf-8") as f:
            items = (json.load(f) or {}).get("items") or {}
    except FileNotFoundError:
        return {}
    out = {}
    for k, v in items.items():
        m = re.fullmatch(r"bought:(\d{12})", k)
        if m and isinstance(v, dict) and isinstance(v.get("bets"), dict):
            out[m.group(1)] = v
    return out


def _yen(text):
    m = re.fullmatch(r"([0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)円?", str(text).strip())
    return int(m[1].replace(",", "")) if m else None


def _status(raw):
    """finished / void（取消・除外＝返還）/ dnf（中止）/ unknown"""
    import race_fields
    return race_fields.result_status(raw)


def triple_verified(kind, paid, runners, *, allow_partial=False):
    """同着を含む上位3枠から、三連単は順番通り、三連複は順不同で全的中組を照合。"""
    from race_fields import finite_number
    key = tuple if kind == "三連単" else frozenset
    if not paid or any(len(nums) != 3 or len(set(nums)) != 3 or type(yen) is not int or yen <= 0
                       or not all(re.fullmatch(r"[1-9]|1[0-8]", n) for n in nums) for nums, yen in paid):
        return False
    finish = {str(h.get("umaban")): finite_number(h.get("finish_raw") or h.get("finish") or h.get("chakujun"),
                                                  positive=True, integer=True) for h in runners}
    if len(finish) != len(runners):
        return False
    top = {n: v for n, v in finish.items() if v is not None and v <= 3}
    places = sorted(top.values())[:3]
    if any(places.index(v) + 1 != v for v in places):
        return False
    if len(top) < 3:
        # 旧形式で着順表が省略されている場合だけ、判明している着と矛盾しない単一の払戻を残す。
        if not allow_partial or len(paid) != 1 or len(set(places)) != len(places):
            return False
        nums = paid[0][0]
        return (not any(n in finish and n not in top for n in nums)
                and all(n in nums and (kind == "三連複" or nums[v - 1] == n) for n, v in top.items()))
    # 1・2・2なら2着同着の両順、1・1・3なら先頭2頭の両順。3着同着は該当馬ごとに1組。
    expected = {key(nums) for nums in itertools.permutations(top, 3)
                if [top[n] for n in nums] == places}
    return len(paid) == len(expected) and {key(nums) for nums, _ in paid} == expected


def cached_payout_rows(kind, p, runners):
    """結果ページの平坦な馬番列を分割。端数や金額の過不足を切り捨てない。"""
    size = SIZE.get(kind)
    if not size or not isinstance(p, dict):
        return []
    nums, yens = p.get("result"), p.get("payout")
    if (not isinstance(nums, list) or not isinstance(yens, list) or len(nums) != len(yens) * size
            or not all(re.fullmatch(r"[1-9]|1[0-8]", str(n)) for n in nums)):
        return []
    paid = [(tuple(map(str, nums[i * size:(i + 1) * size])), _yen(yen)) for i, yen in enumerate(yens)]
    if size == 3 and not triple_verified(kind, paid, runners, allow_partial=True):
        return []
    return paid


def result_from_jra(race_id, date):
    """JRA公式の結果ファイルから。払戻は {券種: [(馬番の組, 円)]}、void は返還になる馬番。"""
    path = os.path.join(BASE, "data", "jra", "%s.json" % date)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date or ""):
        return None
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            races = json.load(f)
        race = next((r for r in races if r.get("race_id") == race_id and r.get("date", date) == date), None)
        if race:
            return jra_result(race)
    import jra_progress
    race = jra_progress.read_day(date, os.path.dirname(path)).get(race_id)
    return jra_result(race)


def jra_result(race):
    """読み込み済みのJRA公式の1レースを judge 用に変換する。"""
    if not race or race.get("provisional") or race.get("final") is False or not race.get("payout"):
        return None
    pay = {}
    for kind, rows in race["payout"].items():
        kind = RENAME.get(kind, kind)
        pay[kind] = []
        for row in rows or []:
            # 同着の一部でも読めない場合は、その券種を外れにせず判定待ちにする。
            raw = str(row.get("num", "")).strip() if isinstance(row, dict) else ""
            if not re.fullmatch(r"\d{1,2}(?:\s*-\s*\d{1,2}){0,2}", raw):
                pay[kind].append(((), None))
                continue
            pay[kind].append((tuple(str(int(x)) for x in raw.split("-")), row.get("yen")))
        if SIZE.get(kind) == 3 and not triple_verified(kind, pay[kind], race.get("runners") or [], allow_partial=True):
            pay[kind] = []
    void = {str(x.get("umaban")) for x in race.get("runners") or []
            if _status(x.get("finish_raw") if x.get("finish_raw") is not None else x.get("finish")) == "void"}
    waku = {str(x.get("umaban")): str(x.get("waku")) for x in race.get("runners") or [] if x.get("umaban") and x.get("waku")}
    return {"final": True, "source": "JRA公式", "payout": pay, "void": void, "waku": waku}


def result_from_cache(race_id):
    """保存済みの結果ページ（netkeiba）から。ページが無ければ取りに行かずに None。"""
    if not os.path.exists(os.path.join(BASE, "data", "cache", "result_%s.html" % race_id)):
        return None
    import fetch_result
    r = fetch_result.result(race_id)          # 保存済みを読むだけ（force=False）
    pay = {}
    for kind, p in (r.get("payout") or {}).items():
        kind = RENAME.get(kind, kind)
        if kind in SIZE:
            pay[kind] = cached_payout_rows(kind, p, r.get("rows") or [])
    void = {str(row.get("umaban")) for row in r.get("rows") or [] if _status(row.get("chakujun")) == "void"}
    waku = {str(row.get("umaban")): str(row.get("waku")) for row in r.get("rows") or [] if row.get("umaban") and row.get("waku")}
    return {"final": not r.get("provisional"), "source": "結果ページ", "payout": pay, "void": void, "waku": waku}


def load_result(race_id, date):
    return result_from_jra(race_id, date) or result_from_cache(race_id)


def judge(kind, nums, units, result):
    """1つの買い目。status は hit / miss / refund / pending。払戻は円（1口100円の払戻×口数）。"""
    stake = units * 100
    base = {"kind": kind, "nums": list(nums), "units": units, "stake": stake}
    if not result or not result.get("final"):
        return dict(base, status="pending", payout=0)
    if kind == "枠連":
        # 枠連の数字は枠番（2026-11-29）。返還はその枠の馬が全部取消・除外のとき、同じ枠どうし（3-3）は残りが1頭以下のとき。
        # 枠の分かれが分からない古い結果では返還を見ない（枠番を馬番として見ると、取消の馬番と同じ数字の枠を誤って返還にする）。
        waku = result.get("waku") or {}
        if waku:
            live = {}
            for u, w in waku.items():
                if u not in result["void"]:
                    live[w] = live.get(w, 0) + 1
            need = {}
            for w in nums:
                need[w] = need.get(w, 0) + 1
            if any(live.get(w, 0) < k for w, k in need.items()):
                return dict(base, status="refund", payout=stake)
    elif any(n in result["void"] for n in nums):
        return dict(base, status="refund", payout=stake)
    rows = result["payout"].get(kind)
    if not rows or any(len(combo) != SIZE[kind] or "0" in combo or type(yen) is not int or yen <= 0
                       for combo, yen in rows):
        return dict(base, status="pending", payout=0)
    want = tuple(nums) if kind in ORDERED else tuple(sorted(nums, key=int))
    for combo, yen in rows:
        got = tuple(combo) if kind in ORDERED else tuple(sorted(combo, key=int))
        if got == want and yen is not None:
            return dict(base, status="hit", payout=units * int(yen))
    return dict(base, status="miss", payout=0)


def _effective_amounts(stake, payout, refund):
    """購入額と払戻の両方から返還を引く。実質購入がないとき、回収率は未定義。"""
    if refund is None:
        return {"refund": None, "effective_stake": None, "effective_payout": None, "effective_return_rate": None}
    paid, won = stake - refund, payout - refund
    return {"refund": refund, "effective_stake": paid, "effective_payout": won,
            "effective_return_rate": won / paid if paid else None}


def _refund(bets):
    return sum(b["stake"] for b in bets if b["status"] == "refund")


def race_report(race_id, rec, result=None, loader=load_result):
    date = str(rec.get("date") or "")
    res = result if result is not None else loader(race_id, date)
    bets = []
    for key, units in (rec.get("bets") or {}).items():
        m = BET_KEY.match(str(key))
        if not m or not isinstance(units, (int, float)) or units <= 0:
            continue
        nums = tuple(str(int(x)) for x in m.group(2).split("-"))
        if len(nums) != SIZE[m.group(1)]:
            continue
        bets.append(judge(m.group(1), nums, int(units), res))
    stake = sum(b["stake"] for b in bets)
    pending = any(b["status"] == "pending" for b in bets)
    payout = sum(b["payout"] for b in bets)
    return {
        "race_id": race_id, "date": date, "label": rec.get("label") or race_id, "at": rec.get("at") or "",
        "status": "pending" if pending else "settled",
        "source": (res or {}).get("source"),
        "stake": stake, "payout": 0 if pending else payout, "net": None if pending else payout - stake,
        **_effective_amounts(stake, payout, None if pending else _refund(bets)),
        "hit": (not pending) and any(b["status"] == "hit" for b in bets),
        "bets": sorted(bets, key=lambda b: (list(SIZE).index(b["kind"]), [int(x) for x in b["nums"]])),
    }


def _settled_totals(settled):
    stake = sum(r["stake"] for r in settled)
    payout = sum(r["payout"] for r in settled)
    # 返還額が付いていない旧形式の報告も明細から集計できる。
    refunds = [r["refund"] if "refund" in r else _refund(r.get("bets") or []) for r in settled]
    return {
        "races": len(settled), "hit_races": sum(1 for r in settled if r["hit"]),
        "effective_races": sum(r["stake"] > refund for r, refund in zip(settled, refunds)),
        "stake": stake, "payout": payout, "net": payout - stake,
        "return_rate": (payout / stake) if stake else None,
        **_effective_amounts(stake, payout, sum(refunds)),
    }


def totals(races):
    """券種別も精算済みレースのみ。同じ券種が同一レースで複数的中しても1R。"""
    settled = [r for r in races if r["status"] == "settled"]
    by_kind = {}
    for race in settled:
        groups = {}
        for bet in race.get("bets") or []:
            groups.setdefault(bet["kind"], []).append(bet)
        for kind, bets in groups.items():
            by_kind.setdefault(kind, []).append({
                "stake": sum(b["stake"] for b in bets), "payout": sum(b["payout"] for b in bets),
                "refund": _refund(bets), "hit": any(b["status"] == "hit" for b in bets),
            })
    return {
        **_settled_totals(settled),
        "by_kind": {kind: _settled_totals(rows) for kind, rows in by_kind.items()},
        "pending_races": len(races) - len(settled),
        "pending_stake": sum(r["stake"] for r in races if r["status"] == "pending"),
    }


# 1レースの予算は固定。払戻は実損益に含め、後続レースの枠を変えない。
BANKROLL_FROM = dt.date(2026, 12, 16)
G1_RACE_YEN = 20_000
ANNUAL_TARGET_YEN = 1_000_000


def flat_g1(grade, surface):
    """JRA平地のGⅠのみ。障害・地方交流・GⅡ・GⅢや未取得とは区別する。"""
    if surface not in ("芝", "ダート"):
        return False if surface == "障害" else None
    if not isinstance(grade, str):
        return None
    return unicodedata.normalize("NFKC", grade).strip().upper() in ("GI", "G1")


def g1_race_budget(race_id, ctx):
    if (not re.fullmatch(r"[0-9]{4}(?:0[1-35-9]|10)[0-9]{6}", race_id or "")
            or not flat_g1(ctx.get("grade"), ctx.get("surface"))):
        return None
    try:
        day = dt.date.fromisoformat(ctx.get("date"))
    except (TypeError, ValueError):
        return None
    if day < BANKROLL_FROM or str(day.year) != race_id[:4]:
        return None
    return G1_RACE_YEN


def saved_g1(rid, day):
    """確定結果を優先。発走前は同日・同じレースIDの出馬表を使い、表示名から推定しない。"""
    import jra_progress
    actual = jra_progress.read_day(day, Path(BASE) / "data/jra").get(rid)
    if actual:
        answer = flat_g1(actual.get("grade"), actual.get("surface"))
        if answer is not None:
            return answer
    found = []
    for path in (Path(BASE) / "races" / day).glob("*.json"):
        if path.name.endswith(("_result.json", "_predicted.json")):
            continue
        try:
            with path.open(encoding="utf-8") as stream:
                prefix = stream.read(160)
                m = re.match(r'\s*\{\s*"race_id"\s*:\s*"(\d{12})"', prefix)
                if m and m[1] != rid:
                    continue
                stream.seek(0)
                race = json.load(stream)
        except (OSError, ValueError):
            continue
        if not isinstance(race, dict) or race.get("race_id") != rid:
            continue
        meta = race.get("meta") or {}
        if not isinstance(meta, dict) or meta.get("race_id", rid) != rid:
            return None
        course = str(meta.get("dist") or "").strip()
        surface = "ダート" if course.startswith("ダ") else "芝" if course.startswith("芝") else "障害" if course.startswith("障") else None
        found.append(flat_g1(meta.get("grade"), surface))
    return found[0] if len(found) == 1 else None


def bankroll(races, *, today=None):
    """GⅠの実績だけを通算。費用の超過分も記録どおり残し、未確定の払戻は加えない。"""
    today = today or dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).date()
    settled = []
    held = held_count = unverified = over = excluded = 0
    for rid, r in {r["race_id"]: r for r in races}.items():
        if not re.fullmatch(r"[0-9]{4}(?:0[1-35-9]|10)[0-9]{6}", rid):
            continue
        try:
            day = dt.date.fromisoformat(r["date"])
        except (ValueError, TypeError):
            unverified += 1
            continue
        if day.isoformat() != r["date"] or rid[:4] != r["date"][:4] or r["stake"] <= 0:
            unverified += 1
            continue
        if day < BANKROLL_FROM:
            continue
        eligible = saved_g1(rid, r["date"])
        if eligible is None:
            unverified += 1
            continue
        if not eligible:
            excluded += 1
            continue
        over += r["stake"] > G1_RACE_YEN
        if day > today or r["status"] != "settled":
            held += r["stake"]
            held_count += 1
        else:
            settled.append(r)
    done = _settled_totals(settled)
    annual = sum(r["net"] for r in settled if r["date"].startswith(str(today.year)))
    return {
        "mode": "g1_per_race", "per_race": G1_RACE_YEN, "from_date": BANKROLL_FROM.isoformat(),
        "as_of": today.isoformat(), "year": today.year, "annual_target": ANNUAL_TARGET_YEN,
        "annual_net": annual, "stake": done["stake"] + held, "payout": done["payout"],
        "refund": done["refund"], "net": done["net"], "settled_races": len(settled),
        "pending_stake": held, "pending_races": held_count, "unverified": unverified,
        "over_budget": over, "excluded": excluded,
    }


def report(path=None, loader=load_result, *, today=None):
    bought = load_bought(path)
    races = [race_report(rid, rec, loader=loader) for rid, rec in bought.items()]
    races.sort(key=lambda r: (r["date"], r["race_id"]), reverse=True)
    days = {}
    for r in races:
        days.setdefault(r["date"], []).append(r)
    return {
        "races": races,
        "bankroll": bankroll(races, today=today),
        "totals": totals(races),
        "days": [dict(date=d, **totals(rs)) for d, rs in sorted(days.items(), reverse=True)],
        "note": "記録は「買った」を押した時点の投票シート。結果は保存済みのものだけを読み、通信はしない。"
                "取消・除外を含む買い目は返還として使った額を戻す。",
    }


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, indent=1))
