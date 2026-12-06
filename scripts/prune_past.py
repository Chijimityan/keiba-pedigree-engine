"""過去の開催日の、答え合わせ・検証に使わないファイルを消す（2026-11-02 追加）。

ユーザー「過去のraceデータ見れるけどきみが把握しいればいいし、いらないと思う。7日と8日以外は必要な情報以外はけしてもいいよ」。
今日より前の races/<日付>/ から次の2つだけを消す。
  - <場><RR>R_<名前>.md … 目視確認用の写し。中身は同じ名前の .json にあり、fetch_race.to_md で作り直せる。
    MDにだけある行が1行でもあれば消さずに名前を出す（11/2の192件は0行）。読むコードはない。
  - .replaced/ … レース名が変わって退避した古い出馬表（fetch_race._retire_renamed）。使われているのは新しい方。
残す：出馬表の .json（検証・テスト・兄弟の検索・産駒の集計が読む）、*_result.json・*_predicted.json、
plans/・ledger/・data/（予想の保存・答え合わせ・前向き記録・キャッシュ）。

    python3 scripts/prune_past.py           # 消すものの一覧だけ
    python3 scripts/prune_past.py --apply   # 消して、消したファイル（大きさ・sha256）を debug/<今日>/prune-past/ に残す
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_race

BASE = os.path.expanduser("~/keiba")
JST = datetime.timezone(datetime.timedelta(hours=9))


def md_only_lines(md):
    """MDにあって、同じ名前の .json から作り直したMDにない行。"""
    with open(md[:-3] + ".json", encoding="utf-8") as fp:
        again = set(fetch_race.to_md(json.load(fp)).splitlines())
    with open(md, encoding="utf-8") as fp:
        return [line for line in fp.read().splitlines() if line not in again]


def targets(today):
    remove, keep = [], []
    for d in sorted(glob.glob(os.path.join(BASE, "races", "*"))):
        day = os.path.basename(d)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) or day >= today:
            continue
        for md in sorted(glob.glob(os.path.join(d, "*.md"))):
            if not os.path.exists(md[:-3] + ".json"):
                keep.append((md, "同じ名前の .json がない"))
            elif md_only_lines(md):
                keep.append((md, "MDにだけある行がある"))
            else:
                remove.append(md)
        remove += sorted(glob.glob(os.path.join(d, ".replaced", "*")))
    return remove, keep


def sha(path):
    with open(path, "rb") as fp:
        return hashlib.sha256(fp.read()).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--apply", action="store_true", help="実際に消す")
    a = ap.parse_args()
    now = datetime.datetime.now(JST)
    remove, keep = targets(now.strftime("%Y-%m-%d"))
    for path, why in keep:
        print("消さない（%s）: %s" % (why, os.path.relpath(path, BASE)))
    rows = [{"path": os.path.relpath(p, BASE), "bytes": os.path.getsize(p), "sha256": sha(p)} for p in remove]
    by_day = {}
    for r in rows:
        by_day.setdefault(r["path"].split("/")[1], []).append(r)
    for day, rs in by_day.items():
        print("%s  %d件 %.1fKB" % (day, len(rs), sum(r["bytes"] for r in rs) / 1024))
    print("合計 %d件 %.1fMB" % (len(rows), sum(r["bytes"] for r in rows) / 1e6))
    if not a.apply:
        print("（一覧だけ。消すときは --apply）")
        return
    if not rows:
        return
    out = os.path.join(BASE, "debug", now.strftime("%Y-%m-%d"), "prune-past")
    os.makedirs(out, exist_ok=True)
    log = os.path.join(out, "deleted-%s.json" % now.strftime("%H%M%S"))
    with open(log, "w", encoding="utf-8") as fp:
        json.dump({"at": now.isoformat(timespec="seconds"), "files": rows}, fp, ensure_ascii=False, indent=1)
    for p in remove:
        os.remove(p)
    for d in {os.path.dirname(p) for p in remove if os.path.basename(os.path.dirname(p)) == ".replaced"}:
        if not os.listdir(d):
            os.rmdir(d)
    print("消した。一覧：%s" % os.path.relpath(log, BASE))


if __name__ == "__main__":
    main()
