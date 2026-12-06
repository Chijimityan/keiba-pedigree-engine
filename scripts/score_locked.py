#!/usr/bin/env python3
"""確定保存した予想と、実際の結果を突き合わせる。

  python3 scripts/score_locked.py                  最新の locked を全レース照合
  python3 scripts/score_locked.py 202609040302     レース1つだけ
"""
import os, sys, json, glob, collections

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BASE = os.path.expanduser("~/keiba")
import fetch_result
import result_sp

NB = json.load(open(os.path.join(BASE, "data", "ninki_baseline.json"), encoding="utf-8"))


def exp_top3(n):
    v = NB.get(str(min(int(n), 18))) if n else None
    return v["top3_rate"] if v else None


def exp_win(n):
    v = NB.get(str(min(int(n), 18))) if n else None
    return v["win_rate"] if v else None


def latest_locked():
    fs = sorted(glob.glob(os.path.join(BASE, "ledger", "locked", "*.json")))
    return json.load(open(fs[-1], encoding="utf-8")) if fs else None


def one(race, quiet=False):
    # **スマホ版から取る。** PC版は確定直後に1着しか出さない（2着以下はぼかし画像）が、
    # スマホ版は同じタイミングで全着順を出している。
    try:
        res = result_sp.result(race["race_id"], force=True)
    except Exception as e:
        return None, "結果を取得できない: %s" % e
    rows = res["rows"]
    if not rows:
        return None, "まだ結果が出ていない"
    if res.get("provisional"):
        return None, "着順が %d 頭分しか出ていない" % len(rows)
    fin = {r["umaban"]: r for r in rows}
    n_field = len(rows)
    out = []
    for h in race["horses"]:
        r = fin.get(h["umaban"])
        if not r:
            continue
        out.append({"mark": h["mark"], "umaban": h["umaban"], "name": h["name"],
                    "pts": h["pts"], "chakujun": int(r["chakujun"]),
                    "ninki": int(r["ninki"]) if str(r["ninki"]).isdigit() else None,
                    "odds": float(r["odds"]) if r["odds"] else None,
                    "n_field": n_field, "why": h.get("why", [])})
    if not quiet:
        print("■ %s %s %s（%d頭）" % (race.get("kaisai", "")[3:5], race["R"], race["race_name"], n_field))
        print("  印 馬番 馬名              着 人気  単勝   判定")
        for h in sorted(out, key=lambda x: x["chakujun"]):
            if not h["mark"] and h["chakujun"] > 3:
                continue
            j = ""
            if h["mark"] and h["mark"] != "消":
                j = "的中" if h["chakujun"] <= 3 else "外れ"
            elif h["mark"] == "消":
                j = "**消しが来た**" if h["chakujun"] <= 3 else "消し成功"
            elif h["chakujun"] <= 3:
                j = "印なしが来た"
            print("  %-2s %3s %-16s %2d着 %2s人気 %6s  %s" % (
                h["mark"] or "−", h["umaban"], h["name"][:16], h["chakujun"],
                h["ninki"] or "-", ("%.1f" % h["odds"]) if h["odds"] else "-", j))
        print("  出典: %s" % res.get("source", "-"))
    return out, None


def summarize(all_rows):
    print()
    print("=" * 72)
    print("印別の成績（人気補正込み）")
    print("=" * 72)
    print("  %-4s %5s %8s %8s %7s %8s %7s" % ("印", "n", "複勝率", "期待", "補正", "勝率", "単回収"))
    for m in ["◎", "○", "▲", "△", "☆", "消"]:
        sel = [r for r in all_rows if r["mark"] == m]
        if not sel:
            continue
        t3 = sum(1 for r in sel if r["chakujun"] <= 3)
        w = sum(1 for r in sel if r["chakujun"] == 1)
        e3 = [exp_top3(r["ninki"]) for r in sel if r["ninki"]]
        e3 = [x for x in e3 if x is not None]
        ret = sum(r["odds"] * 100 for r in sel if r["chakujun"] == 1 and r["odds"]) / (len(sel) * 100)
        print("  %-4s %5d %7.1f%% %7.1f%% %7s %7.1f%% %6.1f%%" % (
            m, len(sel), 100 * t3 / len(sel),
            100 * sum(e3) / len(e3) if e3 else 0,
            ("%.2f" % (t3 / sum(e3))) if e3 and sum(e3) > 0 else "-",
            100 * w / len(sel), ret * 100))
    sel = [r for r in all_rows if not r["mark"]]
    if sel:
        t3 = sum(1 for r in sel if r["chakujun"] <= 3)
        e3 = [exp_top3(r["ninki"]) for r in sel if r["ninki"]]
        e3 = [x for x in e3 if x is not None]
        print("  %-4s %5d %7.1f%% %7.1f%% %7s" % ("印なし", len(sel), 100 * t3 / len(sel),
              100 * sum(e3) / len(e3) if e3 else 0,
              ("%.2f" % (t3 / sum(e3))) if e3 and sum(e3) > 0 else "-"))


def main():
    lk = latest_locked()
    if not lk:
        print("確定保存された予想が無い")
        return
    print("確定時刻: %s（%d レース）\n" % (lk["locked_at"], lk["n_races"]))
    want = sys.argv[1] if len(sys.argv) > 1 else None
    all_rows, done, waiting = [], 0, 0
    for race in lk["races"]:
        if want and race["race_id"] != want:
            continue
        rows, err = one(race, quiet=bool(want) is False and False)
        if err:
            waiting += 1
            if want:
                print("%s: %s" % (race["race_name"], err))
            continue
        done += 1
        all_rows += rows
        print()
    if all_rows and not want:
        summarize(all_rows)
        print("\n照合済み %d レース / 未確定 %d レース" % (done, waiting))


if __name__ == "__main__":
    main()
