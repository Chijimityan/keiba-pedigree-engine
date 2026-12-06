#!/usr/bin/env python3
"""確定後のレース結果を取得する。答え合わせの入力。"""
import os, re, sys, json, html
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk
from race_fields import finite_number, result_status

BASE = os.path.expanduser("~/keiba")


def result(race_id, force=False):
    """確定後の着順を返す。

    **確定直後は「入線速報」状態**で、1着だけ公開され2着以下はぼかし画像で隠れる
    （<span class="Bokashi_Img">）。公開頭数によらず未確定の行があれば、
    provisional=True を立てて呼び出し側が判別できるようにする。
    正式確定（数分後）になると全着順が入る。
    """
    nk.check_jra(race_id)
    s = nk.fetch("https://race.netkeiba.com/race/result.html?race_id=%s" % race_id,
                 "result_%s.html" % race_id, "utf-8", force=force)
    # 広告や別表のclass名を結果の状態として使わない。
    table = re.search(r'<table\b(?=[^>]*\bid="All_Result_Table")[^>]*>(.*?)</table>', s, re.S)
    result_table = table.group(1) if table else ""
    result_table = re.sub(r"<!--.*?-->", "", result_table, flags=re.S)
    provisional = bool(re.search(r'<[^>]+\bclass="[^"]*\b(?:Bokashi_Img|ResultFlash)\b[^"]*"',
                                 result_table))
    g = lambda pat, t: (lambda m: nk.strip(m.group(1)) if m else "")(re.search(pat, t, re.S))
    rows = []
    for tr in re.findall(r'<tr[^>]*class="[^"]*HorseList[^"]*"[^>]*>(.*?)</tr>', result_table, re.S):
        hid = re.search(r"db\.netkeiba\.com/horse/(\w+)", tr)
        if not hid:
            continue
        row = {
            "chakujun": g(r'<td class="Result_Num">\s*<div class="Rank">(.*?)</div>', tr),
            "waku": g(r'<td class="Num Waku\d+[^"]*">\s*<div>(.*?)</div>', tr),
            "umaban": g(r'<td class="Num Txt_C">\s*<div>(.*?)</div>', tr),
            "name": g(r'<span class="HorseNameSpan">(.*?)</span>', tr),
            "horse_id": hid.group(1),
            "sexage": g(r'<span class="Lgt_Txt Txt_C">(.*?)</span>', tr),
            "kinryo": g(r'<span class="JockeyWeight">(.*?)</span>', tr),
            "jockey": g(r'<span class="JockeyNameSpan">(.*?)</span>', tr),
            "time": g(r'<span class="RaceTime">(.*?)</span>', tr),
            "ninki": g(r'<span class="OddsPeople">(.*?)</span>', tr),
            "odds": "",
            # 上がり3F。netkeiba は上位3頭のセルだけ色（class="Time BgOrange" など）を付け、ほかは class="Time "。
            # 以前は色付きのセルしか拾えず、4位以下が空だった（2026-11-09）。タイム・着差のセル（RaceTime）とは別。
            "last3f": (lambda m: m.group(1) if m else "")(re.search(r'<td class="Time\b[^"]*">\s*(\d{2}\.\d)\s*</td>', tr)),
            "passage": g(r'<td class="PassageRate">(.*?)</td>', tr),
            "weight": g(r'<td class="Weight">(.*?)</td>', tr),
        }
        if not row["umaban"]:
            continue                    # 着順表以外のHorseListブロックを除外
        # 単勝オッズは人気によってspanのclassが付かない。人気欄(Txt_C)と混同せず、
        # オッズのセル全体(Txt_R)を読み、有限の正の数値だけ採用する。
        for classes, cell in re.findall(r'<td\b[^>]*\bclass="([^"]*)"[^>]*>(.*?)</td>', tr, re.S):
            if {"Odds", "Txt_R"} <= set(classes.split()):
                value = finite_number(nk.strip(cell), positive=True)
                row["odds"] = format(value, ".15g") if value is not None else ""
                break
        if result_status(row["chakujun"]) == "unknown":
            provisional = True
        rows.append(row)
    # 発走から10分ほどのページは上位5頭だけで、ぼかし画像も着順の空欄もない（2026-11-08 実測：
    # 10/31〜11/8の26R。答え合わせと産駒の追記が確定として使っていた）。見出しの頭数より
    # 着順の行が少なければ未確定にして、呼び出し側に取り直させる。取消・除外も行に出るので頭数とそろう。
    data2 = re.search(r'<div class="RaceData02">(.*?)</div>', s, re.S)
    field = re.search(r"(\d+)頭", re.sub(r"<[^>]+>", " ", data2.group(1))) if data2 else None
    if field and len(rows) < int(field.group(1)):
        provisional = True
    pay = {}
    for tb in re.findall(r'<table[^>]*class="Payout_Detail_Table"[^>]*>(.*?)</table>', s, re.S):
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tb, re.S):
            th = re.search(r"<th[^>]*>(.*?)</th>", tr, re.S)
            res = re.search(r'<td class="Result">(.*?)</td>', tr, re.S)
            pyo = re.search(r'<td class="Payout">(.*?)</td>', tr, re.S)
            nin = re.search(r'<td class="Ninki">(.*?)</td>', tr, re.S)
            if not (th and pyo):
                continue
            nums = [nk.strip(x) for x in re.findall(r"<span>(.*?)</span>", res.group(1), re.S)] if res else []
            pay[nk.strip(th.group(1))] = {
                "result": [x for x in nums if x],
                "payout": [nk.strip(x) for x in re.split(r"<br\s*/?>", pyo.group(1)) if nk.strip(x)],
                "ninki": [nk.strip(x) for x in re.findall(r"<span>(.*?)</span>", nin.group(1), re.S)] if nin else []}
    return {"race_id": race_id, "rows": rows, "payout": pay,
            "provisional": provisional or not rows}


if __name__ == "__main__":
    rid = sys.argv[1]
    r = result(rid, force="--force" in sys.argv)
    print("着順取得: %d頭" % len(r["rows"]))
    for x in r["rows"][:5]:
        print("  %2s着 %2s番 %-14s %s" % (x["chakujun"], x["umaban"], x["name"], x["time"]))
    print("払戻:", ", ".join("%s=%s" % (k, "/".join(v["payout"])[:20]) for k, v in list(r["payout"].items())[:4]))
    out = os.path.join(BASE, "races")
    for d in os.listdir(out):
        p = os.path.join(out, d)
        if os.path.isdir(p) and any(rid in f for f in os.listdir(p)):
            json.dump(r, open(os.path.join(p, "%s_result.json" % rid), "w", encoding="utf-8"),
                      ensure_ascii=False, indent=1)
            print("→", os.path.join(p, "%s_result.json" % rid))
            break
