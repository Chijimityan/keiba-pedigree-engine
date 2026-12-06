"""過去のレースの確定オッズ（単勝・複勝・三連複）と着順・払戻を集める（2026-11-02 追加）。

ユーザー「ではまた精度について検証して稼げるツールに」。どの買い方なら控除率を超えるかを、アプリの出馬表ではなく
netkeiba の結果ページと確定オッズで、まとまった数のレースで確かめるための材料。

    python3 scripts/market_history.py collect 2026-06-21 2026-10-31 [--max-races=300]   # 日ごとに data/market/<日付>.json
    python3 scripts/market_history.py check                            # 日数・レース数・単勝オッズの食い違い

1日ぶんを取り終えてから書く（途中で止めても、次は続きの日から）。障害は入れない（本人「障害は分析不要」）。
取得間隔は結果ページ1.5秒（netkeiba.fetch）、オッズ0.5秒（odds._get）。確定オッズは変わらないので
data/cache/odds_final_<race_id>_t<式別>.json に置き、2度目からは引かない。

**取りすぎに注意（2026-11-02）**：11/2 11:00〜12:10の約70分で、結果ページ2,085・確定オッズ4,440回・レース一覧166（毎秒1.6回）を
続けて取ったところ、race.netkeiba.com が全ページに 400 を返すようになった（db.netkeiba.com は取れた）。
1回に取るのは --max-races（既定300レース）まで、レースの間に2秒あける。400・403・429 が返ったらその場で止める。
日を置いて続きから。
"""
import datetime
import glob
import json
import os
import re
import sys
import time
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_result
import netkeiba as nk
import odds as od

BASE = nk.BASE
OUT = os.path.join(BASE, "data", "market")
GOING = ("良", "稍重", "重", "不良")


def final_odds(race_id, type_):
    """確定オッズの応答（status=result のときだけ保存して返す）。"""
    path = os.path.join(nk.CACHE, "odds_final_%s_t%d.json" % (race_id, type_))
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fp:
            return json.load(fp)
    d = od._get(race_id, type_)
    if d.get("status") != "result":
        return None
    with open(path + ".tmp", "w", encoding="utf-8") as fp:
        json.dump(d, fp, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    return d


def num(x):
    try:
        v = float(str(x).replace(",", ""))
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def conditions(race_id):
    with open(os.path.join(nk.CACHE, "result_%s.html" % race_id), encoding="utf-8", errors="replace") as fp:
        s = fp.read()
    g = lambda pat: (lambda m: nk.strip(m.group(1)) if m else "")(re.search(pat, s, re.S))
    d1, d2 = g(r'<div class="RaceData01">(.*?)</div>'), g(r'<div class="RaceData02">(.*?)</div>')
    m = re.search(r"(芝|ダ|障)\D{0,3}?(\d{3,4})m", d1)
    going = re.search(r"馬場:(\S+)", d1)
    going = going.group(1) if going else next((t for t in re.split(r"[\s/]+", d1) if t in GOING), "")
    return {"name": g(r'<h1 class="RaceName">(.*?)</h1>'), "data01": d1, "data02": d2,
            "surface": m.group(1) if m else "", "distance": int(m.group(2)) if m else None,
            "turn": next((t for t in ("右", "左", "直線") if t in d1), ""), "going": going,
            "start": (re.search(r"(\d{1,2}:\d{2})発走", d1) or [None, ""])[1]}


def race(meta, date):
    rid = meta["race_id"]
    res = fetch_result.result(rid)
    if res["provisional"]:
        res = fetch_result.result(rid, force=True)
    if res["provisional"]:
        return None, "結果が確定していない"
    o1 = final_odds(rid, 1)
    if not o1:
        return None, "確定オッズが取れない"
    blk = (o1.get("data") or {}).get("odds") or {}
    win, place = blk.get("1") or {}, blk.get("2") or {}
    runners = []
    for r in res["rows"]:
        key = "%02d" % int(r["umaban"])
        w, p = win.get(key) or [], place.get(key) or []
        runners.append({
            "umaban": int(r["umaban"]), "waku": int(r["waku"]) if r["waku"].isdigit() else None,
            "horse_id": r["horse_id"], "name": r["name"], "sexage": r["sexage"], "kinryo": r["kinryo"],
            "jockey": r["jockey"], "weight": r["weight"], "finish_raw": r["chakujun"],
            "finish": int(r["chakujun"]) if r["chakujun"].isdigit() else None,
            "win_odds": num(w[0]) if w else None, "win_pop": int(w[2]) if len(w) > 2 and str(w[2]).isdigit() else None,
            "place_min": num(p[0]) if p else None, "place_max": num(p[1]) if len(p) > 1 else None,
            "result_odds": num(r["odds"]), "result_pop": int(r["ninki"]) if r["ninki"].isdigit() else None})
    o7 = final_odds(rid, 7)
    return dict(conditions(rid), race_id=rid, date=date, venue=nk.JRA_VENUES[rid[4:6]], R=int(rid[-2:]),
                grade=meta.get("grade", ""), runners=runners, payout=res["payout"],
                trio=bool(o7 and ((o7.get("data") or {}).get("odds") or {}).get("7"))), None


def collect(start, end, max_races=300):
    os.makedirs(OUT, exist_ok=True)
    day = datetime.date.fromisoformat(start)
    done = 0
    while day.isoformat() <= end and done < max_races:
        path = os.path.join(OUT, day.isoformat() + ".json")
        if not os.path.exists(path):
            races, skipped = [], []
            try:
                for meta in nk.race_list(day.strftime("%Y%m%d")):
                    if meta.get("dist", "").startswith("障") or "障害" in meta.get("name", ""):
                        continue
                    r, why = race(meta, day.isoformat())
                    if r is None:
                        skipped.append({"race_id": meta["race_id"], "reason": why})
                    elif r["surface"] != "障":
                        races.append(r)
                    time.sleep(2)
            except urllib.error.HTTPError as e:
                if e.code in (400, 403, 429):
                    print("%s netkeiba が %d を返したので止める（%s の途中。日を置いて続きから）" % (
                        datetime.datetime.now().strftime("%H:%M"), e.code, day.isoformat()), flush=True)
                    return
                raise
            if races or skipped:
                with open(path + ".tmp", "w", encoding="utf-8") as fp:
                    json.dump({"date": day.isoformat(), "races": races, "skipped": skipped}, fp, ensure_ascii=False)
                os.replace(path + ".tmp", path)
                done += len(races)
                print("%s %dR（飛ばした %d）" % (day.isoformat(), len(races), len(skipped)), flush=True)
        day += datetime.timedelta(days=1)


def load(start="0000", end="9999"):
    out = []
    for f in sorted(glob.glob(os.path.join(OUT, "*.json"))):
        d = os.path.basename(f)[:-5]
        if start <= d <= end:
            with open(f, encoding="utf-8") as fp:
                out += json.load(fp)["races"]
    return out


def check():
    races = load()
    days = {r["date"] for r in races}
    bad = [(r["race_id"], x["umaban"], x["win_odds"], x["result_odds"]) for r in races for x in r["runners"]
           if x["finish"] is not None and x["win_odds"] != x["result_odds"]]
    print("日数 %d・レース %d・出走 %d・三連複オッズあり %d" % (
        len(days), len(races), sum(len(r["runners"]) for r in races), sum(r["trio"] for r in races)))
    print("単勝オッズが結果ページとAPIで違う出走: %d" % len(bad), bad[:5])


if __name__ == "__main__":
    if sys.argv[1:2] == ["collect"]:
        n = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--max-races=")), 300)
        collect(sys.argv[2], sys.argv[3], n)
    elif sys.argv[1:2] == ["check"]:
        check()
    else:
        print(__doc__)
