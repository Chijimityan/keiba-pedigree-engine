"""あなたの収支：投票シートを「買った」で記録したレースの、使った額・払戻・差し引き（2026-11-21）。

ユーザー「血統エンジンさ、いくら負けたか？とかまで記録できるようにしたい」。

記録は data/user_store.json の bought:<race_id>（画面の「買った」で書く。iPhoneアプリからも同じ）：
  {"at": "<押した時刻 ISO>", "date": "2026-11-21", "label": "福島11R 福島記念",
   "bets": {"馬連:3-13": 10, "馬単:13-3": 2}}      ← 1口=100円。馬単・三連単は着順どおりの並び
結果は、JRA公式の data/jra/<日付>.json（あれば）→ 保存済みの結果ページ data/cache/result_<race_id>.html の順に読む。
**通信はしない**（結果がまだ無いレースは「結果待ち」。レースを開くと画面が結果を取りに行く）。
取消・除外の馬を含む買い目は返還（使った額をそのまま戻す）。競走中止は返還しない（JRAの決まり）。
"""
import json
import os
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
    digits = re.sub(r"[^\d]", "", str(text))
    return int(digits) if digits else None


def _status(raw):
    """finished / void（取消・除外＝返還）/ dnf（中止）/ unknown"""
    import race_fields
    return race_fields.result_status(raw)


def result_from_jra(race_id, date):
    """JRA公式の結果ファイルから。払戻は {券種: [(馬番の組, 円)]}、void は返還になる馬番。"""
    path = os.path.join(BASE, "data", "jra", "%s.json" % date)
    if not date or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        races = json.load(f)
    race = next((r for r in races if r.get("race_id") == race_id), None)
    if not race or not race.get("payout"):
        return None
    pay = {}
    for kind, rows in race["payout"].items():
        kind = RENAME.get(kind, kind)
        pay[kind] = [(tuple(str(int(x)) for x in str(r.get("num", "")).split("-") if x.strip()), r.get("yen"))
                     for r in rows or [] if r.get("yen") is not None]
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
        size = SIZE.get(kind)
        if not size:
            continue
        nums, yens = p.get("result") or [], p.get("payout") or []
        pay[kind] = [(tuple(str(int(x)) for x in nums[i * size:(i + 1) * size]), _yen(yens[i]) if i < len(yens) else None)
                     for i in range(len(nums) // size)]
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
    want = tuple(nums) if kind in ORDERED else tuple(sorted(nums, key=int))
    for combo, yen in result["payout"].get(kind, []):
        got = tuple(combo) if kind in ORDERED else tuple(sorted(combo, key=int))
        if got == want and yen is not None:
            return dict(base, status="hit", payout=units * int(yen))
    return dict(base, status="miss", payout=0)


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
        "hit": (not pending) and any(b["status"] == "hit" for b in bets),
        "bets": sorted(bets, key=lambda b: (list(SIZE).index(b["kind"]), [int(x) for x in b["nums"]])),
    }


def totals(races):
    settled = [r for r in races if r["status"] == "settled"]
    stake = sum(r["stake"] for r in settled)
    payout = sum(r["payout"] for r in settled)
    return {
        "races": len(settled), "hit_races": sum(1 for r in settled if r["hit"]),
        "stake": stake, "payout": payout, "net": payout - stake,
        "return_rate": (payout / stake) if stake else None,
        "pending_races": len(races) - len(settled),
        "pending_stake": sum(r["stake"] for r in races if r["status"] == "pending"),
    }


def report(path=None, loader=load_result):
    bought = load_bought(path)
    races = [race_report(rid, rec, loader=loader) for rid, rec in bought.items()]
    races.sort(key=lambda r: (r["date"], r["race_id"]), reverse=True)
    days = {}
    for r in races:
        days.setdefault(r["date"], []).append(r)
    return {
        "races": races,
        "totals": totals(races),
        "days": [dict(date=d, **totals(rs)) for d, rs in sorted(days.items(), reverse=True)],
        "note": "記録は「買った」を押した時点の投票シート。結果は保存済みのものだけを読み、通信はしない。"
                "取消・除外を含む買い目は返還として使った額を戻す。",
    }


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, indent=1))
