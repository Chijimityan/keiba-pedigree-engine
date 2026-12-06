#!/usr/bin/env python3
"""全体の自己診断。壊れている箇所を洗い出す。

  python3 scripts/selfcheck.py            9/12・9/13 を対象に全項目
  python3 scripts/selfcheck.py 20260913   日付指定
"""
import os, sys, json, glob, csv, subprocess, collections, traceback, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BASE = os.path.expanduser("~/keiba")
NG, WARN, OK = [], [], []


def ng(where, msg):
    NG.append("%s: %s" % (where, msg))


def warn(where, msg):
    WARN.append("%s: %s" % (where, msg))


def ok(msg):
    OK.append(msg)


def check_imports():
    mods = ["netkeiba", "past", "engine", "aptitude", "sireline", "condition",
            "siredata", "trainer", "odds", "bets", "course", "oikiri",
            "fetch_race", "fetch_result", "score", "api", "calibrate", "nicks",
            "race_evidence", "reference_notes", "race_status"]
    bad = []
    for m in mods:
        try:
            __import__(m)
        except Exception as e:
            bad.append("%s (%s)" % (m, e))
    if bad:
        ng("import", "読み込めないモジュール: " + ", ".join(bad))
    else:
        ok("全%dモジュールが読み込める" % len(mods))


def check_rules():
    import tomllib, engine
    ids, bad = collections.Counter(), []
    for f in sorted(glob.glob(os.path.join(BASE, "rules", "*.toml"))):
        try:
            d = tomllib.load(open(f, "rb"))
        except Exception as e:
            ng("rules", "%s が読めない: %s" % (os.path.basename(f), e))
            continue
        for r in d.get("rule", []):
            ids[r.get("id", "?")] += 1
            for k in ("id", "claim", "confidence", "kind", "effect", "status"):
                if k not in r:
                    bad.append("%s に %s が無い" % (r.get("id", "?"), k))
            if r.get("kind") == "compound" and not r.get("all"):
                bad.append("%s は compound なのに all が無い" % r["id"])
            if r.get("status") == "needs_data" and not r.get("missing"):
                bad.append("%s は needs_data なのに missing が無い" % r["id"])
    dup = [k for k, v in ids.items() if v > 1]
    if dup:
        ng("rules", "id重複: %s" % dup)
    if bad:
        ng("rules", "; ".join(bad[:5]))
    if not dup and not bad:
        ok("ルール %d件すべて形式OK（active %d）" % (len(ids), len(engine.load_rules())))


def check_data_files():
    need = {
        "data/stallion_profiles.json": "種牡馬辞典35頭",
        "data/sire_lines.json": "父系マスタ",
        "data/sire_stats.json": "netkeiba距離別",
        "data/trainer_profiles.json": "厩舎",
        "data/ninki_baseline.json": "人気基準表",
        # 2026-11-20 馬柱の「人気だけなら」（人気の順位×頭数の3着内率・2年分）。scripts/popularity_top3.py build で作る。
        "data/popularity_top3.json": "人気×頭数の3着内率の表",
        "data/harville.json": "λ・τ較正値",
        "ledger/observations.csv": "観測データ",
    }
    for p, lab in need.items():
        full = os.path.join(BASE, p)
        if not os.path.exists(full):
            ng("data", "%s (%s) が無い" % (p, lab))
            continue
        try:
            if p.endswith(".json"):
                d = json.load(open(full, encoding="utf-8"))
                n = len(d) if isinstance(d, (dict, list)) else 1
            else:
                n = sum(1 for _ in open(full, encoding="utf-8")) - 1
            ok("%s %d件" % (lab, n))
        except Exception as e:
            ng("data", "%s が壊れている: %s" % (p, e))


def check_freshness(today=None):
    """開催のあとに回す更新が済んでいるか・netkeiba への通信を止めていないか（2026-11-09）。"""
    try:
        import netkeiba as nk
        b = nk.blocked()
        if b:
            warn("netkeiba", "netkeiba が %s を返したため %s まで通信しない（解除は %s を消す）"
                 % (b.get("code"), b.get("until_jst"), nk._block_path()))
        else:
            ok("netkeiba への通信は止めていない")
    except Exception as e:
        warn("netkeiba", "止めているか確かめられない: %s" % e)
    try:
        import form_rating as fr
        today = today or datetime.date.today()
        span = fr.missing_days(today)
        weekend = []
        if span:
            d, end = datetime.date.fromisoformat(span[0]), datetime.date.fromisoformat(span[1])
            while d <= end:
                if d.weekday() >= 5:
                    weekend.append(d.isoformat())
                d += datetime.timedelta(days=1)
        st = json.load(open(os.path.join(BASE, "data", "form_rating.json"), encoding="utf-8"))
        have = sorted(f[:-5] for f in os.listdir(os.path.join(BASE, "data", "jra")) if f.startswith("20") and f.endswith(".json"))
        if weekend:
            warn("form_rating", "JRAの結果が %s の分まだない（力の点は %s まで）。開催のあとに python3 scripts/form_rating.py update"
                 % ("・".join(weekend), st.get("through")))
        elif have and (st.get("through") or "") < have[-1]:
            warn("form_rating", "力の点が %s まで（結果は %s まである）。python3 scripts/form_rating.py build" % (st.get("through"), have[-1]))
        else:
            ok("力の点は %s まで（JRAの結果の最後の日と同じ）" % st.get("through"))
    except Exception as e:
        warn("form_rating", "力の点の更新日を確かめられない: %s" % e)


def check_races(dates):
    import engine, api as api_mod
    for date in dates:
        d = os.path.join(BASE, "races", date)
        if not os.path.isdir(d):
            warn("races", "%s のディレクトリが無い" % date)
            continue
        files = [f for f in glob.glob(os.path.join(d, "*.json"))
                 if not f.endswith(("_predicted.json", "_result.json"))]
        if not files:
            warn("races", "%s にレースが無い" % date)
            continue
        stats = collections.Counter()
        for f in sorted(files):
            try:
                race = json.load(open(f, encoding="utf-8"))
            except Exception as e:
                ng("races", "%s が読めない: %s" % (os.path.basename(f), e))
                continue
            hs = race.get("horses") or []
            name = os.path.basename(f)[:-5]
            if not hs:
                ng("races", "%s に馬がいない" % name)
                continue
            keys = [h.get("key") or h.get("umaban") or h["horse_id"] for h in hs]
            if len(set(keys)) != len(hs):
                ng("races", "%s のkeyが重複 (%d/%d)" % (name, len(set(keys)), len(hs)))
            if len(set(h["horse_id"] for h in hs)) != len(hs):
                ng("races", "%s のhorse_idが重複" % name)
            stats["races"] += 1
            stats["horses"] += len(hs)
            stats["past"] += sum(1 for h in hs if h.get("past"))
            stats["ped"] += sum(1 for h in hs if (h.get("pedigree") or {}).get("gen1"))
            stats["prof"] += sum(1 for h in hs if h.get("profile"))
            # ルール適用でエラーが出ないか
            try:
                ctx, applied = engine.apply_rules(race, date)
            except Exception as e:
                ng("engine", "%s で例外: %s" % (name, e))
                continue
            if ctx.get("distance") is None:
                ng("engine", "%s の距離が取れていない" % name)
            if ctx.get("venue") is None:
                ng("engine", "%s の開催場が取れていない" % name)
        ok("%s: %dレース %d頭（近走%d / 血統%d / プロフィール%d）" % (
            date, stats["races"], stats["horses"], stats["past"], stats["ped"], stats["prof"]))


def check_api(race_ids):
    for rid in race_ids:
        for cmd in (["analyze", rid], ["ev", rid, "--marks", ""], ["rules"], ["ledger"]):
            r = subprocess.run([sys.executable, os.path.join(HERE, "api.py")] + cmd,
                               capture_output=True, text=True)
            if r.returncode != 0:
                ng("api", "%s が異常終了: %s" % (" ".join(cmd[:2]), r.stderr.strip()[-120:]))
                continue
            try:
                d = json.loads(r.stdout)
            except Exception:
                ng("api", "%s の出力がJSONでない: %s" % (" ".join(cmd[:2]), r.stdout[:80]))
                continue
            if d.get("error") and d["error"] not in ("no_odds",):
                warn("api", "%s が error: %s" % (" ".join(cmd[:2]), d["error"]))
            if cmd[0] == "analyze":
                hs = d.get("horses") or []
                if not hs:
                    ng("api", "analyze %s に馬がいない" % rid)
                    continue
                if len({h["key"] for h in hs}) != len(hs):
                    ng("api", "analyze %s のkeyが重複" % rid)
                pts = {h["ai"]["pts"] for h in hs if h.get("ai")}
                if len(hs) >= 5 and len(pts) <= 1 and (d.get('prediction') or {}).get('ready', True):
                    ng("api", "analyze %s: AI点数が全馬同一" % rid)
                mk = collections.Counter(h["ai"]["mark"] for h in hs
                                         if h.get("ai") and h["ai"]["mark"] not in ("", "消"))
                if any(v > 1 for v in mk.values()):
                    ng("api", "analyze %s: 印が重複 %s" % (rid, dict(mk)))
        ok("api: %s の全コマンドが正常" % rid)


def check_ev_baseline(race_id):
    """印なしなら期待値は控除率ぶんのマイナスに揃うはず"""
    import statistics
    r = subprocess.run([sys.executable, os.path.join(HERE, "api.py"), "ev", race_id,
                        "--marks", "", "--types", "1,4"], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout)
    except Exception:
        ng("ev", "出力がJSONでない")
        return
    if d.get("error"):
        warn("ev", "期待値の検算ができない: %s" % d["error"])
        return
    g = collections.defaultdict(list)
    for b in d.get("bets", []):
        g[b["type_name"]].append(b["ev"])
    expect = {"単勝": -0.20, "馬連": -0.225}
    for k, want in expect.items():
        if k not in g:
            continue
        med = statistics.median(g[k])
        if abs(med - want) > 0.03:
            ng("ev", "%s の印なし中央EVが %.1f%%（控除率なら %.1f%%）" % (k, med * 100, want * 100))
        else:
            ok("ev: %s の印なし中央EV %.1f%%（控除率どおり）" % (k, med * 100))
    if d.get("plan"):
        ng("ev", "印なしなのに期待値プラスが %d点出ている" % len(d["plan"]))


def check_web():
    import urllib.request
    for path in ["/", "/icon.svg", "/api/rules", "/api/races?date=20260913"]:
        try:
            with urllib.request.urlopen("http://127.0.0.1:5177" + path, timeout=20) as r:
                if r.status != 200:
                    ng("web", "%s が %d" % (path, r.status))
        except Exception as e:
            warn("web", "%s に繋がらない（サーバ未起動？）: %s" % (path, e))
            return
    ok("web: 主要エンドポイントが200")


def main():
    try:
        dates = [datetime.date.fromisoformat(date).isoformat()
                 for date in (sys.argv[1:] or ["2026-09-12", "2026-09-13"])]
    except ValueError:
        print("日付はYYYYMMDDまたはYYYY-MM-DDで指定してください", file=sys.stderr)
        return 2
    check_imports()
    check_rules()
    check_data_files()
    check_freshness()
    check_races(dates)
    ids = []
    for date in dates:
        fs = [f for f in glob.glob(os.path.join(BASE, "races", date, "*.json"))
              if not f.endswith(("_predicted.json", "_result.json"))]
        if fs:
            with open(sorted(fs)[len(fs) // 2], encoding="utf-8") as source:
                ids.append(json.load(source)["race_id"])
    check_api(ids)
    if ids:
        check_ev_baseline(ids[0])
    check_web()

    print("=" * 70)
    print("自己診断  OK %d / 警告 %d / 異常 %d" % (len(OK), len(WARN), len(NG)))
    print("=" * 70)
    for x in OK:
        print("  OK   %s" % x)
    for x in WARN:
        print("  警告 %s" % x)
    for x in NG:
        print("  異常 %s" % x)
    return 1 if NG else 0


if __name__ == "__main__":
    sys.exit(main())
