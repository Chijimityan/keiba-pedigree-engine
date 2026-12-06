"""開催日の発走前のオッズ（単勝・複勝・三連複）を、発走10・5・2分前に記録する（2026-11-02 追加）。

確定オッズで決めた買い方も、実際には発走数分前のオッズで決めるしかない。11/2の照合では、発走12分前に保存した
単勝オッズは確定オッズと中央値で25%違った。どの時点のオッズで決めれば確定オッズで決めたときの成績に近いかを
測るための記録（scripts/market_history.py の確定オッズと突き合わせる）。

    nohup python3 scripts/odds_watch.py 20261107 20261108 >> data/market/live/watch.log 2>&1 &

記録：data/market/live/<日付>/<race_id>_<発走までの分>.json（APIの応答そのまま＋取った時刻）。障害は取らない。
取る時刻を1分以上過ぎていたら（起動が遅れた・Macがスリープしていた）その回は飛ばす。間隔は odds._get の0.5秒。
"""
import datetime as dt
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk
import odds as od

JST = dt.timezone(dt.timedelta(hours=9))
LEADS = (10, 5, 2)
TYPES = (1, 7)
OUT = os.path.join(nk.BASE, "data", "market", "live")


def log(msg):
    print(dt.datetime.now(JST).strftime("%m/%d %H:%M:%S"), msg, flush=True)


def schedule(date):
    out = []
    for r in nk.race_list(date):
        if r.get("dist", "").startswith("障") or "障害" in r.get("name", "") or not r.get("time"):
            continue
        h, m = map(int, r["time"].split(":"))
        post = dt.datetime(int(date[:4]), int(date[4:6]), int(date[6:]), h, m, tzinfo=JST)
        out += [(post - dt.timedelta(minutes=lead), lead, r["race_id"]) for lead in LEADS]
    return sorted(out)


def record(date, lead, race_id):
    folder = os.path.join(OUT, date)
    os.makedirs(folder, exist_ok=True)
    got = {}
    for t in TYPES:
        try:
            got[str(t)] = od._get(race_id, t)
        except Exception as e:                       # 1回の失敗で1日の記録を止めない
            got[str(t)] = {"status": "ERR", "reason": str(e)[:200]}
    path = os.path.join(folder, "%s_%02d.json" % (race_id, lead))
    with open(path + ".tmp", "w", encoding="utf-8") as fp:
        json.dump({"race_id": race_id, "lead_min": lead, "fetched_at": dt.datetime.now(JST).isoformat(timespec="seconds"),
                   "odds": got}, fp, ensure_ascii=False)
    os.replace(path + ".tmp", path)
    return {t: (d.get("data") or {}).get("official_datetime") for t, d in got.items()}


def main(dates):
    for date in dates:
        done = set()
        while True:
            # 出馬表が出る前（月〜木）の一覧は特別登録のレースだけなので、10分ごとに一覧から予定を作り直す
            now = dt.datetime.now(JST)
            todo = [e for e in schedule(date) if (e[2], e[1]) not in done]
            for at, lead, rid in [e for e in todo if (e[0] - now).total_seconds() < -60]:
                done.add((rid, lead))
                log("%s %d分前 飛ばした（%.0f秒遅れ）" % (rid, lead, (now - at).total_seconds()))
            todo = [e for e in todo if (e[2], e[1]) not in done]
            if not todo:
                log("%s 終わり（%d回）" % (date, len(done)))
                break
            at, lead, rid = todo[0]
            wait = (at - dt.datetime.now(JST)).total_seconds()
            if wait > 0:
                time.sleep(min(wait, 600))
                continue
            done.add((rid, lead))
            log("%s %d分前 %s" % (rid, lead, record(date, lead, rid)))


if __name__ == "__main__":
    main([d.replace("-", "") for d in sys.argv[1:]])
