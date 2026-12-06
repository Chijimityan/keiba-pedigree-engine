#!/usr/bin/env python3
"""過去レースでルールを回し、較正用の観測データと台帳を作る。

  python3 scripts/backtest.py 20260905 20260906
  python3 scripts/backtest.py --days 4          直近の開催日を新しい順に4日
  python3 scripts/backtest.py --range 20240901 20260910 --grade   期間内の重賞だけ
  python3 scripts/backtest.py --days 4 --grade  重賞だけ（速い）

出力:
  ledger/rules_performance.csv   ルール別の的中実績（score.py と同じ形式）
  ledger/observations.csv        1行=1頭。k の較正に使う生データ
      race_id, umaban, score, odds, p_market, chakujun, win, top3, n_field

**確定オッズを使う**（過去レースは netkeiba のオッズAPIが status=result を返す）。
既に処理済みのレースは飛ばすので、途中で止めて再開してよい。
"""
import os, re, sys, csv, json, time, datetime, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BASE = os.path.expanduser("~/keiba")
import netkeiba as nk
import engine
import odds as odds_mod
import fetch_result
import score as score_mod
from race_fields import finite_number, result_status

OBS = os.path.join(BASE, "ledger", "observations.csv")
OBS_COLS = ["date", "race_id", "race_name", "venue", "surface", "distance", "grade",
            "umaban", "name", "score", "odds", "p_market", "chakujun", "win", "top3", "n_field"]


def done_races():
    s = set()
    p = score_mod.LEDGER
    if os.path.exists(p):
        for r in csv.DictReader(open(p, encoding="utf-8")):
            s.add(r["race_id"])
    if os.path.exists(OBS):
        for r in csv.DictReader(open(OBS, encoding="utf-8")):
            s.add(r["race_id"])
    return s


def range_days(start, end, weekends_only=True):
    """期間内の開催日を返す。JRAは基本が土日なので既定で土日だけ見る
    （月曜の祝日開催を取りこぼすが、race_list の呼び出し回数を1/3以下に抑えられる）。"""
    a = datetime.date(int(start[:4]), int(start[4:6]), int(start[6:8]))
    b = datetime.date(int(end[:4]), int(end[4:6]), int(end[6:8]))
    out, x = [], a
    while x <= b:
        if not weekends_only or x.weekday() >= 5:
            out.append(x.strftime("%Y%m%d"))
        x += datetime.timedelta(days=1)
    return list(reversed(out))          # 新しい順


def recent_days(n):
    d, out = datetime.date.today(), []
    for i in range(1, 60):
        if len(out) >= n:
            break
        x = d - datetime.timedelta(days=i)
        s = x.strftime("%Y%m%d")
        try:
            if nk.race_list(s):
                out.append(s)
        except Exception:
            pass
    return out


def one_race(meta, date):
    """1レース分を取得→ルール適用→結果照合。戻り値 (ledger行, 観測行)"""
    rid = meta["race_id"]
    nk.check_jra(rid)
    race = nk.shutuba(rid)
    if not race["horses"]:
        return [], []
    res = fetch_result.result(rid)
    if res.get('provisional') or res.get('race_id') != rid:
        raise ValueError('未確定または別レースの結果は観測に保存しない')
    results, fin, result_ids = {}, {}, set()
    for row in res.get('rows') or []:
        number, hid = row.get('umaban'), row.get('horse_id')
        status = result_status(row.get('chakujun'))
        if not number or not hid or number in results or hid in result_ids or status == 'unknown':
            raise ValueError('結果の馬ID・馬番・出走状態が不完全')
        results[number] = row
        result_ids.add(hid)
        if status != 'void':
            fin[number] = (finite_number(row['chakujun'], integer=True, positive=True)
                           if status == 'finished' else None)
    if not fin or not any(c == 1 for c in fin.values()):
        raise ValueError('出走馬または勝ち馬を確認できない')
    active = []
    for h in race['horses']:
        row = results.get(h.get('umaban'))
        if (row is None or row['horse_id'] != h.get('horse_id')
                or engine.norm(row['name']) != engine.norm(h.get('name'))):
            raise ValueError('出馬表と結果の馬の同一性が一致しない')
        if h['umaban'] in fin:
            active.append(h)
    if (len(active) != len(fin) or len({h['horse_id'] for h in active}) != len(fin)
            or {h['umaban'] for h in active} != set(fin)):
        raise ValueError('出馬表と結果の全出走馬集合が一致しない')
    # 中止・失格は出走した敗戦。不出走だけを市場確率の分母から除く。
    race['horses'] = active
    n_field = len(active)
    for h in race["horses"]:
        h["profile"] = {k: engine.norm(v) for k, v in nk.profile(h["horse_id"]).items()}
        ped = nk.pedigree(h["horse_id"])
        for g in range(1, 6):
            for a in ped.get("gen%d" % g) or []:
                if a:
                    a["name"] = engine.norm(a["name"])
        h["pedigree"] = ped
        h["crosses"] = _crosses(ped)
    race["meta"] = meta
    ctx, applied = engine.apply_rules(race, date)

    o, _ = odds_mod.fetch_odds(rid, 1)
    if any(finite_number((o.get(h['umaban']) or {}).get('odds'), positive=True) is None
           for h in active):
        raise ValueError('全出走馬の単勝オッズが揃っていない')
    engine.probabilities(race, o)

    obs = []
    for h in race["horses"]:
        c = fin[h["umaban"]]
        obs.append({
            "date": date, "race_id": rid, "race_name": race["race_name"],
            "venue": ctx["venue"], "surface": ctx["surface"], "distance": ctx["distance"],
            "grade": meta.get("grade", ""), "umaban": h["umaban"], "name": h["name"],
            "score": h.get("rule_score", 0), "odds": h.get("odds") or "",
            "p_market": round(h["p_market"], 6) if h.get("p_market") is not None else "",
            "chakujun": c if c is not None else results[h['umaban']]['chakujun'],
            "win": int(c == 1), "top3": int(c is not None and c <= 3), "n_field": n_field,
        })

    # ルール別台帳（score.py と同じ集計）
    by_rule, rows = {}, []
    for h in race["horses"]:
        c = fin[h["umaban"]]
        for hit in h.get("rule_hits", []):
            by_rule.setdefault(hit["id"], {"hit": hit, "horses": []})["horses"].append(
                (c, float(h.get("odds") or 0), results[h['umaban']]['chakujun']))
    base = 3.0 / n_field
    for rid_, d in by_rule.items():
        hs = d["horses"]
        n = len(hs)
        top3 = sum(1 for x in hs if x[0] is not None and x[0] <= 3)
        win = sum(1 for x in hs if x[0] == 1)
        ret = sum(x[1] * 100 for x in hs if x[0] == 1) / (n * 100) if n else 0
        rows.append({
            "date": date, "race_id": rid, "race_name": race["race_name"],
            "venue": ctx["venue"], "surface": ctx["surface"], "distance": ctx["distance"],
            "grade": meta.get("grade", ""), "rule_id": rid_, "source": d["hit"]["source"],
            "confidence": d["hit"]["confidence"], "derived": d["hit"].get("derived", False),
            "effect": d["hit"]["effect"], "n_field": n_field, "n_hit": n,
            "hit_top3": top3, "hit_win": win, "base_top3_rate": round(base, 4),
            "hit_top3_rate": round(top3 / n, 4), "lift": round((top3 / n) / base, 3) if base else "",
            "ret_hit": round(ret, 3),
            "hit_chakujun": "/".join(str(x[2]) for x in sorted(
                hs, key=lambda x: (x[0] if x[0] is not None else float('inf'), str(x[2])))),
        })
    return rows, obs


def _crosses(ped):
    import fetch_race
    return fetch_race.crosses(ped)


def append(path, cols, rows):
    if not rows:
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    new = not os.path.exists(path)
    with open(path, "a", newline="", encoding="utf-8") as fp:
        w = csv.DictWriter(fp, fieldnames=cols)
        if new:
            w.writeheader()
        w.writerows(rows)


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    grade_only = "--grade" in sys.argv
    if "--range" in sys.argv:
        i = sys.argv.index("--range")
        dates = range_days(sys.argv[i + 1], sys.argv[i + 2])
    elif "--days" in sys.argv:
        n = int(sys.argv[sys.argv.index("--days") + 1])
        dates = recent_days(n)
    else:
        dates = args
    if not dates:
        print(__doc__)
        return
    skip = done_races()
    print("対象日: %s  （処理済み %d レースは飛ばす）" % (",".join(dates), len(skip)), flush=True)
    t0 = time.time()
    nr = nh = 0
    for date in dates:
        try:
            rl = nk.race_list(date)
        except Exception as e:
            print("  ?? %s: %s" % (date, e), flush=True)
            continue
        if not rl:
            continue
        if grade_only:
            rl = [r for r in rl if r["grade"] in ("GI", "GII", "GIII")]
        for i, meta in enumerate(rl, 1):
            if meta["race_id"] in skip:
                continue
            try:
                rows, obs = one_race(meta, date)
            except Exception as e:
                print("  !! %s %s: %s" % (meta["race_id"], meta["name"], e), flush=True)
                traceback.print_exc(file=sys.stderr)
                continue
            append(score_mod.LEDGER, score_mod.COLS, rows)
            append(OBS, OBS_COLS, obs)
            nr += 1
            nh += len(obs)
            print("  %s %s %-3s %-18s %2d頭 ルール%d件 (%.0f分経過)" % (
                date, meta["kaisai"][:6], meta["R"], meta["name"][:18], len(obs), len(rows),
                (time.time() - t0) / 60), flush=True)
    print("完了: %d レース / %d 頭 / %.1f分" % (nr, nh, (time.time() - t0) / 60))


if __name__ == "__main__":
    main()
