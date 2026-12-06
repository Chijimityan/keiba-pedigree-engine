"""新種牡馬の産駒資料（牡牝別の右ページ）に、資料のあとの成績を netkeiba から足す（2026-11-02 追加）。

ユーザー「このアプリじゃなくて普通にサイトから探せや」「エフフォーリアとカラヴァッジオだけでいいよ」
「この二つのMDの精度あげて」。新種牡馬は誌面の走数が少ない（エフフォーリア51走・カラヴァッジオ110走）ので、
資料のあとの全走を netkeiba で数えて足し、誌面＋資料のあとの通算を点に使う。

  python3 scripts/book_site.py collect エフフォーリア カラヴァッジオ --until 2026-11-08   # netkeibaから全走 → data/book_site/<父>.json
  python3 scripts/book_site.py crosscheck エフフォーリア カラヴァッジオ  # 競馬ラボの産駒成績一覧・各馬の戦績と1走ずつ照合
  python3 scripts/book_site.py sweep   エフフォーリア カラヴァッジオ   # 産駒一覧の全頭を競馬ラボで検索し、取りこぼしを探す
  python3 scripts/book_site.py cutoff  エフフォーリア カラヴァッジオ   # 誌面の表と全セル一致する締切を探す
  python3 scripts/book_site.py render  エフフォーリア カラヴァッジオ   # 作業MDの追記2つを書き直す（照合が通ったときだけ）

出どころ：種牡馬ごとの「出走レース」一覧（db.netkeiba.com/horse/select.html?id=<父>&year=<年>&mode=en&type=sire、
1ページ20走・新しい順）、産駒一覧（性・母父）、各レースの結果ページ（クラス・馬場・回り・着順・人気・単勝・払戻）。
一覧にまだ載っていない日（一覧の最新日の翌日〜END）は、その日のレース一覧→結果ページ→産駒一覧にいる馬、で拾う。
アプリの出馬表（競馬ラボの血統）は使わない。中央の平地だけ（地方・海外・障害は数えない）。
次の開催のあとも collect（--until に最後の開催日）→ crosscheck → sweep → render → 取り込み・公開・freeze の順で足す。

誌面の締切（SIRES の book_until）は、netkeiba で数え直して誌面の表（牡牝別の距離・クラス、人気別の着度数と回収率、
枠順別連対数）がすべて一致した日（`cutoff` で探す。2026-11-02：2頭とも8/30〜9/4の締切で全セル一致、本文・関係者コメントの
「8月末」「26年8月」から8/31）。render はその照合をやり直し、一つでも合わなければ書かない。
"""
import json
import os
import re
import sys
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_result
import netkeiba as nk
from race_fields import result_status

BASE = os.path.expanduser("~/keiba")
OUT = os.path.join(BASE, "data", "book_site")
SIRES = {
    "エフフォーリア": {"id": "2018105027", "years": [2026], "book_until": "2026-08-31"},
    "カラヴァッジオ": {"id": "000a014315", "years": [2021, 2022, 2023, 2024, 2025, 2026], "book_until": "2026-08-31",
                 # 誌面の本文にある「供用前の海外産・持込馬」と「日本産」の出走頭数を、生まれ年で分ける
                 # （日本で種付けした初年度は2024年生まれ。持込馬は日本生まれでも供用前の側）。
                 "crops": (("2024", "日本で種付けした産駒（2024年生まれ）"), (None, "供用前の産駒（海外産・持込馬）")),
                 "crop_note": "誌面の本文の「日本産【2-4-3-8】（10頭）」は、netkeibaで数えた2024年生まれの8/31までの18走 2-4-3-9"
                              "（10頭）と着外が1つ違う（この世代の唯一のダート、8/29中京ダ1800のミリオンカラー11着を除いた芝だけなら"
                              "2-4-3-8）。誌面の表はすべて一致している。"},
    # 2026-11-07 追加（ユーザー「ホットロッドチャーリーもないならMD作成」）。誌面p.19は19走で、ダートは7走しかなかった。
    "ホットロッドチャーリー": {"id": "000a01ba51", "years": [2026], "book_until": "2026-08-31"},
}
END =(date.today() - timedelta(days=1)).isoformat()   # 集める最後の日。collect に --until YYYY-MM-DD で指定できる
GOING = {"良": "良", "稍": "稍重", "稍重": "稍重", "重": "重", "不": "不良", "不良": "不良"}
GRADE = {"1": "GI", "2": "GII", "3": "GIII", "15": "L"}
CLASS = (("新馬", "新馬"), ("未勝利", "未勝利"), ("１勝クラス", "1勝"), ("２勝クラス", "2勝"), ("３勝クラス", "3勝"),
         ("オープン", "OP"))


def _text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _load(path):
    return json.loads(_text(path))


def _stamp():
    return date.today().strftime("%Y%m%d")


def _rows(s, cls):
    m = re.search(r'<table[^>]*%s[^>]*>(.*?)</table>' % cls, s, re.S)
    if not m:
        return None, []
    trs = re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S)
    head = [nk.strip(x) for x in re.findall(r"<th[^>]*>(.*?)</th>", trs[0], re.S)] if trs else []
    return head, trs[1:]


def listed(sire_id, year):
    """その年の出走レース一覧の全行（新しい順）。"""
    out, p = [], 1
    while True:
        url = "https://db.netkeiba.com/horse/select.html?id=%s&year=%d&mode=en&type=sire" % (sire_id, year)
        key = "sire_select_%s_%d_en_%s.html" % (sire_id, year, _stamp())
        if p > 1:
            url += "&page=%d" % p
            key = key.replace(".html", "_p%d.html" % p)
        head, trs = _rows(nk.fetch(url, key, "euc-jp"), "race_table_01")
        for tr in trs:
            r = dict(zip(head, [nk.strip(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]))
            rid = re.search(r"/race/(\w{12})/", tr)
            hid = re.search(r'/horse/(\w{10})/"[^>]*title="%s"' % re.escape(r.get("馬名", "")), tr)
            r["race_id"], r["horse_id"] = (rid.group(1) if rid else ""), (hid.group(1) if hid else "")
            out.append(r)
        if len(trs) < 20:
            return out
        p += 1


def offspring(sire_id):
    """産駒一覧：馬ID → 馬名・性・生年・母・母父・生産者。"""
    out, p = {}, 1
    while True:
        url = "https://db.netkeiba.com/horse/list.html?sire_id=%s&range=all" % sire_id + ("&page=%d" % p if p > 1 else "")
        s = nk.fetch(url, "sire_list_%s_%s_p%d.html" % (sire_id, _stamp(), p), "euc-jp")
        got = 0
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", s, re.S):
            m = re.search(r'/horse/(\w{10})/"[^>]*>(.*?)</a>', tr, re.S)
            cells = [nk.strip(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
            if not m or len(cells) < 11:
                continue
            got += 1
            out[m.group(1)] = {"name": nk.strip(m.group(2)), "sex": cells[2], "year": cells[3],
                               "dam": cells[7].replace("[ ]", "").strip(), "bms": cells[8].replace("[ ]", "").strip(),
                               "breeder": cells[10]}
        if got < 20:
            return out
        p += 1


def race_info(race_id):
    """結果ページの見出し：コース・回り・馬場・クラス（重賞・リステッドは格）。"""
    with open(os.path.join(nk.CACHE, "result_%s.html" % race_id), "rb") as f:
        s = f.read().decode("utf-8", "replace")
    d1 = re.search(r'<div class="RaceData01">(.*?)</div>', s, re.S).group(1)
    d2 = nk.strip(re.search(r'<div class="RaceData02">(.*?)</div>', s, re.S).group(1))
    name = re.search(r'<h1 class="RaceName">(.*?)</h1>', s, re.S).group(1)
    t = nk.strip(d1)
    course = re.search(r"(芝|ダ|障)\s*(\d+)m\s*([^/]*)/", t)
    going = (re.search(r'class="Item0\d">\s*(良|稍重|稍|重|不良|不)\s*<', d1)
             or re.search(r"馬場\s*:\s*(良|稍重|稍|重|不良|不)", t))
    cls = next((v for k, v in CLASS if k in d2), "")
    if cls == "OP":
        cls = next((GRADE[g] for g in re.findall(r"Icon_GradeType(\d+)", name) if g in GRADE), "OP")
    return {"surface": course.group(1), "distance": int(course.group(2)),
            "turn": re.sub(r"[()]", "", course.group(3)).replace("\xa0", " ").strip(),
            "going": GOING[going.group(1)], "class": cls, "race_name": nk.strip(name)}


def run_row(race_id, horse_id, kid, source):
    """結果ページから1走。障害・確定前は None。"""
    res = fetch_result.result(race_id)
    if res["provisional"]:
        res = fetch_result.result(race_id, force=True)
        if res["provisional"]:
            raise RuntimeError("確定していない: %s" % race_id)
    info = race_info(race_id)
    if info["surface"] == "障":
        return None
    me = next((x for x in res["rows"] if x["horse_id"] == horse_id), None)
    if not me:
        raise RuntimeError("結果ページに馬がいない: %s %s" % (race_id, horse_id))
    pay = {}
    for k in ("単勝", "複勝"):
        p = res["payout"].get(k) or {}
        pay[k] = {str(int(n)): int(re.sub(r"[^\d]", "", y)) for n, y in zip(p.get("result", []), p.get("payout", []))}
    st = result_status(me["chakujun"])
    rank = int(me["chakujun"]) if st == "finished" else None
    um = str(int(me["umaban"]))
    return {"date": None, "race_id": race_id,  # 日付は呼び出し側（一覧の日付・レース一覧の日）
            "venue": nk.JRA_VENUES[race_id[4:6]], "R": int(race_id[-2:]), "race_name": info["race_name"],
            "class": info["class"], "surface": info["surface"], "distance": info["distance"], "turn": info["turn"],
            "going": info["going"], "horse_id": horse_id, "name": me["name"],
            "sex": kid.get("sex") or me["sexage"][:1], "sexage": me["sexage"],
            "bms": kid.get("bms"), "breeder": kid.get("breeder"), "birth_year": kid.get("year"),
            "waku": int(me["waku"]), "umaban": int(me["umaban"]),
            "ninki": int(me["ninki"]) if me["ninki"].isdigit() else None,
            "odds": float(me["odds"]) if me["odds"] else None, "status": st, "rank": rank, "raw": me["chakujun"],
            "field": sum(1 for x in res["rows"] if result_status(x["chakujun"]) != "void"), "jockey": me["jockey"],
            "win_pay": pay["単勝"].get(um, 0) if rank == 1 else 0, "place_pay": pay["複勝"].get(um, 0),
            "source": source}


def collect(name):
    conf = SIRES[name]
    kids = offspring(conf["id"])
    starts, seen, newest = [], set(), None
    for y in conf["years"]:
        for r in listed(conf["id"], y):
            d = r["日付"].replace("/", "-")
            newest = max(newest or d, d)
            if d > END or not re.fullmatch(r"\d{12}", r["race_id"]) or r["race_id"][4:6] not in nk.JRA_VENUES:
                continue
            if r["距離"].startswith("障"):
                continue
            row = run_row(r["race_id"], r["horse_id"], kids.get(r["horse_id"]) or {}, "netkeiba出走レース一覧")
            if row:
                row["date"] = d
                starts.append(row)
                seen.add((r["race_id"], r["horse_id"]))
    # 一覧にまだ載っていない日：その日の全レースの結果ページで、産駒一覧にいる馬
    day = date.fromisoformat(newest) + timedelta(days=1)
    late = []
    while day.isoformat() <= END:
        for meta in nk.race_list(day.strftime("%Y%m%d")):
            res = fetch_result.result(meta["race_id"])
            for x in res["rows"]:
                if x["horse_id"] in kids and (meta["race_id"], x["horse_id"]) not in seen:
                    row = run_row(meta["race_id"], x["horse_id"], kids[x["horse_id"]], "netkeibaのレース一覧＋結果ページ＋産駒一覧")
                    if row:
                        row["date"] = day.isoformat()
                        late.append(row)
        day += timedelta(days=1)
    starts += late
    starts.sort(key=lambda s: (s["date"], s["race_id"], s["umaban"]))
    os.makedirs(OUT, exist_ok=True)
    data = {"name": name, "sire_netkeiba_id": conf["id"], "fetched": _stamp(), "until": END, "list_newest": newest,
            "from_list": len(starts) - len(late), "from_results": len(late), "offspring": len(kids), "starts": starts}
    with open(os.path.join(OUT, "%s.json" % name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("%s: 一覧%d走（最新%s）＋結果ページ%d走 = %d走（産駒%d頭）" % (
        name, data["from_list"], newest, len(late), len(starts), len(kids)))
    return data


# ---------------------------------------------------------------- 競馬ラボでの突き合わせ
KEIBALAB = {"エフフォーリア": "11202645", "カラヴァッジオ": "11202618", "ホットロッドチャーリー": "11202643"}
SIRE_EN = {"エフフォーリア": "Efforia", "カラヴァッジオ": "Caravaggio", "ホットロッドチャーリー": "Hot Rod Charlie"}


def _kl_fetch(path, key):
    """競馬ラボの任意のページ（keibalab.fetch_page と同じロック・間隔・キャッシュの形）。"""
    import keibalab as kl
    p = kl.CACHE / key
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))["html"]
    import datetime as dt
    import fcntl
    import hashlib
    import time
    import urllib.request
    with (kl.CACHE / ".request.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        stamp = kl.CACHE / ".last_request"
        last = float(stamp.read_text()) if stamp.exists() else 0
        time.sleep(max(0, kl.DELAY - (time.time() - last)))
        try:
            req = urllib.request.Request(kl.ORIGIN + path, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=25) as r:
                src = r.read().decode("utf-8-sig")
        finally:
            stamp.write_text(str(time.time()))
    kl.atomic_write(p, json.dumps({"source": "keibalab", "url": kl.ORIGIN + path,
                                   "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                   "sha256": hashlib.sha256(src.encode()).hexdigest(), "html": src},
                                  ensure_ascii=False).encode())
    return src


def _kl_cell(x):
    import html
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip()


def keibalab_history(breed_id, year):
    """競馬ラボの種牡馬ページ「産駒成績」の出走一覧（その年の全ページ）。"""
    rows, page = [], 1
    while True:
        path = "/db/breed/%s/history.html?year=%d" % (breed_id, year) + ("&page=%d" % page if page > 1 else "")
        src = _kl_fetch(path, "breedhistory_%s_%d_p%d_%s.json" % (breed_id, year, page, _stamp()))
        tbs = re.findall(r"<table[^>]*>(.*?)</table>", src, re.S)
        got = 0
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", tbs[1] if len(tbs) > 1 else "", re.S):
            tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
            if len(tds) < 15:
                continue
            got += 1
            c = [_kl_cell(x) for x in tds]
            hid = re.search(r"/db/horse/(\d{10})/", tds[9])
            y, m, d = (int(x) for x in c[0].split("/"))   # 競馬ラボは「2026/8/15」と0を付けない
            rows.append({"date": "%04d-%02d-%02d" % (y, m, d), "kaisai": c[1], "course": c[2], "R": c[3], "race": c[4],
                         "waku": c[5], "umaban": c[6], "ninki": c[7], "chakujun": c[8], "name": c[9],
                         "horse_id": hid.group(1) if hid else "", "sexage": c[10]})
        if got < 20:
            return rows
        page += 1


def keibalab_race_row(s):
    """競馬ラボのレース結果ページ（/db/race/<年月日><場><R>/）のその馬の行：着・枠・馬・人。ページになければ None。"""
    kid = s["date"].replace("-", "") + s["race_id"][4:6] + s["race_id"][-2:]
    src = _kl_fetch("/db/race/%s/" % kid, "race_%s_%s.json" % (kid, _stamp()))
    m = re.search(r"<table[^>]*>(.*?)</table>", src, re.S)
    head = [_kl_cell(x) for x in re.findall(r"<th[^>]*>(.*?)</th>", m.group(1), re.S)] if m else []
    if not all(h in head for h in ("着", "枠", "馬", "人")):
        return None
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
        if "/db/horse/%s/" % s["horse_id"] in tr:
            c = dict(zip(head, [_kl_cell(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]))
            return {k: c.get(k, "") for k in ("着", "枠", "馬", "人")}
    return None


def crosscheck(name):
    """netkeibaで集めた全走を競馬ラボで突き合わせ、結果を data/book_site/<父>.json の keibalab_check に入れる。

    2026年の走：種牡馬ページの出走一覧と1走ずつ（どちらかにしかない走、着順・人気・馬番・枠・コース・日付）。
    一覧にない走（2026年より前、海外産の産駒、一覧に未掲載の日）：各馬の戦績ページで。除外・取消は数えない。
    走った全馬の父（血統ページ）と産地も控える。
    """
    import keibalab as kl
    path = os.path.join(OUT, "%s.json" % name)
    data = _load(path)
    nk_2026 = {(s["race_id"], s["horse_id"]): s for s in data["starts"] if s["date"] >= "2026-01-01"}
    kl_2026, non_jra = {}, 0
    for r in keibalab_history(KEIBALAB[name], 2026):
        m = re.fullmatch(r"(\d+)回(%s)(\d+)日" % "|".join(kl.VENUES), r["kaisai"])
        if not m:
            non_jra += 1
            continue
        if r["course"].startswith("障") or r["date"] > data["until"]:
            continue
        rid = "%s%s%02d%02d%02d" % (r["date"][:4], kl.VENUES[m.group(2)], int(m.group(1)), int(m.group(3)), int(r["R"]))
        kl_2026[(rid, r["horse_id"])] = r
    diffs = []
    for k in kl_2026.keys() & nk_2026.keys():
        a, b = kl_2026[k], nk_2026[k]
        for f, x, y in (("着順", a["chakujun"], b["raw"]), ("人気", a["ninki"], str(b["ninki"] or "")),
                        ("馬番", a["umaban"], str(b["umaban"])), ("枠", a["waku"], str(b["waku"])),
                        ("コース", a["course"], "%s%d" % (b["surface"], b["distance"])), ("日付", a["date"], b["date"])):
            if x != y:
                diffs.append({"race_id": k[0], "name": b["name"], "field": f, "keibalab": x, "netkeiba": y})
    horses, sire_ng, old_diffs, old_missing, race_page = {}, [], [], [], []
    for hid in sorted({s["horse_id"] for s in data["starts"]}):
        info = kl.parse_horse(kl.fetch_page(hid, "horse")[0], hid, date.today().isoformat(), include_history=True)
        sire = (kl.parse_pedigree(kl.fetch_page(hid, "blood")[0], hid).get("gen1") or [{}])[0] or {}
        if kl.name_key(sire.get("name", "")) not in (name, SIRE_EN[name]):
            sire_ng.append({"horse_id": hid, "name": info["name"], "keibalab_sire": sire.get("name")})
        horses[hid] = {"name": info["name"], "産地": info["profile"].get("産地", ""), "生産者": info["profile"].get("生産者", "")}
        hist = {r["race_id"]: r for r in info.get("history", []) if r["surface"] != "障害" and r["date"] <= data["until"]}
        mine = {s["race_id"]: s for s in data["starts"] if s["horse_id"] == hid}
        for rid, s in mine.items():
            if (rid, hid) in kl_2026:
                continue  # 種牡馬ページの一覧で照合済み
            r = hist.get(rid)
            if not r:
                got = keibalab_race_row(s)   # 各馬のページが未更新の週末は、競馬ラボのレース結果ページで
                if got and got == {"着": s["raw"], "枠": str(s["waku"]), "馬": str(s["umaban"]), "人": str(s["ninki"] or "")}:
                    race_page.append({"race_id": rid, "name": s["name"], "date": s["date"]})
                else:
                    old_missing.append({"race_id": rid, "name": s["name"], "date": s["date"], "side": "netkeibaだけ",
                                        "keibalab_race_page": got})
                continue
            for f, x, y in (("着順", r["chakujun_raw"], s["raw"]), ("人気", r["ninki"], s["ninki"]),
                            ("馬番", r["umaban"], s["umaban"]), ("距離", r["distance"], s["distance"])):
                if x != y:
                    old_diffs.append({"race_id": rid, "name": s["name"], "field": f, "keibalab": x, "netkeiba": y})
        for rid, r in hist.items():
            if rid not in mine and result_status(str(r["chakujun_raw"])) != "void":   # 除外・取消は数えない
                old_missing.append({"race_id": rid, "name": info["name"], "date": r["date"], "side": "競馬ラボだけ"})
    res = {"checked": date.today().isoformat(), "keibalab_breed_id": KEIBALAB[name],
           "keibalab_2026_jra_flat": len(kl_2026), "netkeiba_2026": len(nk_2026),
           "both_2026": len(kl_2026.keys() & nk_2026.keys()), "keibalab_non_jra_rows": non_jra,
           "keibalab_only_2026": [dict(v, race_id=k[0]) for k, v in kl_2026.items() if k not in nk_2026],
           "netkeiba_only_2026": [{"race_id": k[0], "name": v["name"], "date": v["date"]}
                                  for k, v in nk_2026.items() if k not in kl_2026],
           "field_diffs_2026": diffs,
           "per_horse_runs": sum(1 for s in data["starts"] if (s["race_id"], s["horse_id"]) not in kl_2026),
           "per_horse_diffs": old_diffs, "per_horse_missing": old_missing, "race_page_confirmed": race_page,
           "horses": len(horses), "sire_mismatch": sire_ng, "horse_info": horses}
    data["keibalab_check"] = res
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("%s: 競馬ラボの一覧2026年 %d走・netkeiba %d走・両方 %d走、片方だけ %d/%d、項目の違い %d、一覧にない %d走は各馬の戦績で"
          "（違い%d・片方だけ%d）、父の不一致 %d頭" % (name, res["keibalab_2026_jra_flat"], res["netkeiba_2026"],
                                              res["both_2026"], len(res["keibalab_only_2026"]),
                                              len(res["netkeiba_only_2026"]), len(diffs), res["per_horse_runs"],
                                              len(old_diffs), len(old_missing), len(sire_ng)))
    return res


def sweep(name):
    """産駒一覧の全頭を1頭ずつ競馬ラボで検索し、netkeibaの集計にない中央の平地の出走がないかを見る。

    走った馬の照合は crosscheck。こちらは「一覧に載っていない出走」を拾うため、まだ走っていない馬も含めて全頭の戦績を見る。
    競馬ラボにページがない馬（未登録・未出走）は数だけ控える。結果は data/book_site/<父>.json の keibalab_sweep。
    """
    import keibalab as kl
    path = os.path.join(OUT, "%s.json" % name)
    data = _load(path)
    kids = offspring(SIRES[name]["id"])
    have = {(s["race_id"], s["horse_id"]) for s in data["starts"]}
    found, no_page, ran, extra = 0, [], 0, []
    for hid in sorted(kids):
        try:
            info = kl.parse_horse(kl.fetch_page(hid, "horse")[0], hid, date.today().isoformat(), include_history=True)
        except Exception as e:  # 競馬ラボにない馬（未出走の登録前など）
            no_page.append({"horse_id": hid, "name": kids[hid]["name"], "error": str(e)[:80]})
            continue
        found += 1
        runs = [r for r in info.get("history", []) if r["surface"] != "障害" and r["date"] <= END and is_jra(r)
                and result_status(str(r["chakujun_raw"])) != "void"]   # 除外・取消は数えない
        ran += bool(runs)
        for r in runs:
            if (r["race_id"], hid) not in have:
                extra.append({"horse_id": hid, "name": info["name"], "date": r["date"], "race_id": r["race_id"],
                              "chakujun": r["chakujun_raw"]})
    res = {"checked": date.today().isoformat(), "offspring": len(kids), "keibalab_pages": found,
           "no_page": len(no_page), "horses_with_jra_runs": ran, "runs_missing_from_netkeiba": extra,
           "no_page_list": no_page}
    data["keibalab_sweep"] = res
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print("%s: 産駒%d頭を検索（競馬ラボにページあり%d・なし%d）、中央の平地を走った馬%d頭、netkeibaの集計にない出走%d" % (
        name, len(kids), found, len(no_page), ran, len(extra)))
    return res


def is_jra(r):
    return r.get("place") in ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")


# ---------------------------------------------------------------- 誌面との照合
BANDS = ("〜芝1200", "芝1400", "〜芝1600", "芝1800〜", "ダート")
POP = ("1人気", "2〜4人気", "5人気〜")
FRAMES = ("1〜3枠", "4〜6枠", "7、8枠")
CLASS_LABEL = {"新馬": "新馬", "未勝利": "未勝利", "1勝": "1勝クラス", "2勝": "2勝クラス", "3勝": "3勝クラス",
               "OP": "OPEN", "L": "OPEN", "GIII": "OPEN", "GII": "OPEN", "GI": "OPEN"}
CLASS_ORDER = ("新馬", "未勝利", "1勝クラス", "2勝クラス", "3勝クラス", "OPEN")


def band_of(s):
    if s["surface"] == "ダ":
        return "ダート"
    x = s["distance"]
    return "〜芝1200" if x <= 1200 else "芝1400" if x <= 1400 else "〜芝1600" if x <= 1600 else "芝1800〜"


def sex_col(s):
    """誌面の「牡馬」「牝馬」列。セン馬は牡馬の列（誌面と数え直しが一致する分け方）。"""
    return "牝馬" if s["sex"] == "牝" else "牡馬"


def pop_of(s):
    n = s["ninki"]
    return "1人気" if n == 1 else "2〜4人気" if 2 <= n <= 4 else "5人気〜"


def frame_of(s):
    return "1〜3枠" if s["waku"] <= 3 else "4〜6枠" if s["waku"] <= 6 else "7、8枠"


def counts(rows):
    """着度数。取消・除外は数えない（中止・失格は着外）。"""
    c = [0, 0, 0, 0]
    for s in rows:
        if s["status"] == "void":
            continue
        c[s["rank"] - 1 if s["rank"] and s["rank"] <= 3 else 3] += 1
    return c


def ct(rows):
    return "-".join(map(str, counts(rows)))


def roi(rows, key):
    """回収率（誌面と同じく小数点以下切り捨て）。"""
    rows = [s for s in rows if s["status"] != "void"]
    return "%d%%" % (sum(s[key] for s in rows) * 100 // (100 * len(rows))) if rows else "—"


def tables(rows):
    """誌面と同じ形の表：{表題: {行: {列: 文字列}}}。"""
    rows = [s for s in rows if s["status"] != "void"]
    sexed = lambda f, k: {c: ct([s for s in rows if f(s) == k and sex_col(s) == c]) for c in ("牡馬", "牝馬")}
    return {
        "距離別成績": {k: sexed(band_of, k) for k in BANDS},
        "クラス別成績": {k: sexed(lambda s: CLASS_LABEL[s["class"]], k) for k in CLASS_ORDER
                    if any(CLASS_LABEL[s["class"]] == k for s in rows)},
        "人気別回収率": {k: {"単勝回収率": roi([s for s in rows if pop_of(s) == k], "win_pay"),
                         "複勝回収率": roi([s for s in rows if pop_of(s) == k], "place_pay"),
                         "着度数": ct([s for s in rows if pop_of(s) == k])} for k in POP},
        "枠順別連対数": {k: {"連対数": "%d回" % sum(1 for s in rows if frame_of(s) == k and s["rank"] and s["rank"] <= 2)}
                    for k in FRAMES},
    }


def verify(name, starts, until):
    """誌面の表の全セルと、netkeibaで数えた until までの同じ表を比べる。食い違いのリスト（空＝全部一致）。

    誌面にない行（カラヴァッジオの1勝〜3勝クラスなど）は比べない。誌面の距離別の合計が全走と同じかは別に見る。
    """
    from import_stallion_book import header_of, rows_of, sec, split_addenda
    book, _ = split_addenda(_text(os.path.join(BASE, "sources", "stallions", "%s.md" % name)))
    mine = tables([s for s in starts if s["date"] <= until])
    bad = []
    for title, cols in (("距離別成績", ("牡馬", "牝馬")), ("クラス別成績", ("牡馬", "牝馬")),
                        ("人気別回収率", ("単勝回収率", "複勝回収率", "着度数")), ("枠順別連対数", ("連対数",))):
        body = sec(book, title)
        head = [("着度数" if h == "成績" else h) for h in header_of(body)]
        for r in rows_of(body):
            for c in cols:
                v = r[head.index(c)].replace("～", "〜")
                got = mine[title].get(r[0].replace("～", "〜"), {}).get(c, "0-0-0-0")
                if v != got:
                    bad.append({"table": title, "row": r[0], "col": c, "book": v, "netkeiba": got})
    return bad


def cutoff(name):
    """誌面の表が全部一致する締切の候補（走のある日の区切り）。"""
    data = _load(os.path.join(OUT, "%s.json" % name))
    days = sorted({s["date"] for s in data["starts"]})
    ok = []
    for i, d in enumerate(days):
        if not verify(name, data["starts"], d):
            nxt = days[i + 1] if i + 1 < len(days) else None
            ok.append((d, nxt))
    for d, nxt in ok:
        print("%s: %s〜%sの前日まで（この間の締切なら誌面の全表と一致）" % (name, d, nxt or "—"))
    if not ok:
        best = min(days, key=lambda d: len(verify(name, data["starts"], d)))
        print("%s: 全部一致する締切なし。最も近いのは %s（食い違い %d）" % (name, best, len(verify(name, data["starts"], best))))
        for b in verify(name, data["starts"], best):
            print("  ", b)
    return ok


# ---------------------------------------------------------------- 作業MDへの書き出し
HEAD_AFTER = "## 追記：資料のあとの成績（原文外・netkeibaで集計）"
HEAD_TOTAL = "## 追記：通算（誌面＋資料のあと、原文外・netkeibaで集計・点に使う）"
# 2026-11-01 にエフフォーリアへ書いた節。同じ内容をこの形（出どころはすべてサイト）で置き換える。
REPLACES = ("## 追記：9月以降の2歳戦（原文外・netkeibaで集計）",)
# 誌面の本文の分け方を、資料のあとにも同じ分け方で数える（エフフォーリア：「勝ち馬10頭のうち6頭が母父SS系」）。
SS = {"ディープインパクト", "ダイワメジャー", "オルフェーヴル", "キズナ", "キンシャサノキセキ", "ヴィクトワールピサ",
      "ダノンシャンティ", "ディープスカイ", "ドリームジャーニー", "フジキセキ", "マンハッタンカフェ"}
BMS_GROUP = {"エフフォーリア": ("母父サンデー系", SS)}
VENUE_ORDER = ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")


def _md(d):
    return "%d/%d" % (int(d[5:7]), int(d[8:10]))


def _jp(d):
    return "%d年%d月%d日" % (int(d[:4]), int(d[5:7]), int(d[8:10]))


def _pct(a, n):
    return "—" if not n else "%.1f%%" % (100 * a / n)


def _table(head, rows):
    return "\n".join(["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"] +
                     ["| " + " | ".join(str(c) for c in r) + " |" for r in rows])


def _cls(s):
    return {"GI": "重賞（GI）", "GII": "重賞（GII）", "GIII": "重賞（GIII）", "L": "リステッド", "OP": "OP（特別）",
            "1勝": "1勝クラス", "2勝": "2勝クラス", "3勝": "3勝クラス"}.get(s["class"], s["class"])


def _book_tables(t):
    """tables() の結果を、誌面と同じ見出し・列のMDの表に。"""
    return [
        "### クラス別成績", "", _table(["クラス", "牡馬", "牝馬"], [[k, v["牡馬"], v["牝馬"]] for k, v in t["クラス別成績"].items()]),
        "", "### 距離別成績", "", _table(["距離", "牡馬", "牝馬"], [[k, v["牡馬"], v["牝馬"]] for k, v in t["距離別成績"].items()]),
        "", "### 人気別回収率", "", _table(["人気", "単勝回収率", "複勝回収率", "着度数"],
                                     [[k, v["単勝回収率"], v["複勝回収率"], v["着度数"]] for k, v in t["人気別回収率"].items()]),
        "", "### 枠順別連対数", "", _table(["枠順", "連対数"], [[k, v["連対数"]] for k, v in t["枠順別連対数"].items()]),
    ]


def _crosscheck_text(data):
    k = data.get("keibalab_check")
    if not k:
        return "競馬ラボでの照合はまだ（`python3 scripts/book_site.py crosscheck` で行う）。"
    same = not (k["keibalab_only_2026"] or k["field_diffs_2026"] or k["per_horse_diffs"] or k["per_horse_missing"]
                or k["sire_mismatch"])
    t = ("競馬ラボでの照合（%s）：種牡馬ページの産駒成績の一覧（2026年の中央の平地 %d走）と netkeiba の2026年の %d走を1走ずつ比べ、"
         "両方にある走 %d、片方だけ %d・%d、着順・人気・馬番・枠・コース・日付の違い %d件。" % (
             _md(k["checked"]), k["keibalab_2026_jra_flat"], k["netkeiba_2026"], k["both_2026"],
             len(k["keibalab_only_2026"]), len(k["netkeiba_only_2026"]), len(k["field_diffs_2026"])))
    if k["per_horse_runs"]:
        t += "一覧にない%d走（%s）は各馬の競馬ラボの戦績と比べ%s、違い %d件・片方だけ %d走（除外・取消は数えない）。" % (
            k["per_horse_runs"], "2026年より前・海外産の産駒・一覧に未掲載の日" if k["per_horse_runs"] > len(k["netkeiba_only_2026"])
            else "一覧に未掲載の日",
            "（戦績ページが未更新の%d走は競馬ラボのレース結果ページで着順・枠・馬番・人気が一致）" % len(k["race_page_confirmed"])
            if k.get("race_page_confirmed") else "", len(k["per_horse_diffs"]), len(k["per_horse_missing"]))
    t += "走った%d頭の父は競馬ラボの血統表でも同じ%s。" % (k["horses"], "（不一致 %d頭）" % len(k["sire_mismatch"])
                                                if k["sire_mismatch"] else "")
    w = data.get("keibalab_sweep")
    if w:
        late = {x["name"] for x in k.get("race_page_confirmed", [])} - {
            s["name"] for s in data["starts"] if {"race_id": s["race_id"], "name": s["name"], "date": s["date"]}
            not in k.get("race_page_confirmed", [])}
        t += "産駒一覧の全%d頭も競馬ラボで1頭ずつ検索し（ページあり%d頭）、中央の平地を走った%d頭%sの出走のうち netkeiba の" \
             "集計にないものは%d走（除外・取消は数えない）。" % (
                 w["offspring"], w["keibalab_pages"], w["horses_with_jra_runs"],
                 "（ほかに初出走が競馬ラボの各馬のページに未掲載の日の%d頭：%s）" % (len(late), "・".join(sorted(late))) if late else "",
                 len(w["runs_missing_from_netkeiba"]))
        same = same and not w["runs_missing_from_netkeiba"]
    return t + ("すべて一致。" if same else "違いは下の「照合で合わなかった所」。")


def _mismatch_row(x, starts):
    s = next((s for s in starts if s["race_id"] == x.get("race_id") and s["name"] == x.get("name")), None)
    race = "%s%dR" % (s["venue"], s["R"]) if s else x.get("race_id", "")
    day = s["date"] if s else x.get("date", "")
    if "field" in x:
        what = "%s：netkeiba %s・競馬ラボ %s" % (x["field"], x["netkeiba"], x["keibalab"])
        if x["field"] == "人気" and pop_of({"ninki": int(x["netkeiba"])}) == pop_of({"ninki": int(x["keibalab"])}):
            res = fetch_result.result(x["race_id"])
            me = next((r for r in res["rows"] if r["name"] == x["name"]), None)
            ties = [r for r in res["rows"] if me and r["odds"] == me["odds"]]
            what += "（%s人気別の表の区分は同じ）" % ("単勝%.1f倍で%d頭が並び、" % (float(me["odds"]), len(ties))
                                               if len(ties) > 1 else "")
    elif "keibalab_sire" in x:
        what = "父：競馬ラボでは %s" % x["keibalab_sire"]
    else:
        what = "%sにしかない" % (x.get("side") or "競馬ラボ")
    return [day.replace("-", "/") if day else "", race, x.get("name", ""), what]


def after_block(name, data, until):
    starts = data["starts"]
    start = (date.fromisoformat(until) + timedelta(days=1)).isoformat()
    book = [s for s in starts if s["date"] <= until]
    new = [s for s in starts if start <= s["date"] <= data["until"]]
    allr = [s for s in starts if s["date"] <= data["until"]]
    c = counts(new)
    n = sum(c)
    wins = [s for s in new if s["rank"] == 1]
    first = {}
    for s in sorted(allr, key=lambda x: (x["date"], x["race_id"])):
        if s["rank"] == 1:
            first.setdefault(s["horse_id"], s)
    new_w = [s for s in first.values() if s["date"] >= start]
    win_cls, win_dist = {}, {}
    for s in wins:
        win_cls[_cls(s)] = win_cls.get(_cls(s), 0) + 1
        k = "%s%d" % (s["surface"], s["distance"])
        win_dist[k] = win_dist.get(k, 0) + 1
    late = sorted({s["date"] for s in new if not s["source"].startswith("netkeiba出走")})
    t = [HEAD_AFTER, "", "全走を収録：%s〜%s" % (start, data["until"]), "",
         "誌面の表は%sまでの%d走（netkeibaで数え直すと、牡牝別の距離・クラス、人気別の着度数と回収率、枠順別連対数の"
         "全セルが一致）。ここには資料のあと（%s〜%s）の中央の平地の%d走を、誌面と同じ表の形で足す。誌面の表と本文は"
         "書き換えていない。誌面と合わせた通算は次の「通算」の追記にあり、点はそちらで計算する。" % (
             _jp(until), sum(counts(book)), _md(start), _md(data["until"]), n), "",
         "出どころ：netkeiba の種牡馬%s「出走レース」一覧（%sまで）%s。クラス・馬場・回り・着順・人気・払戻は各レースの"
         "結果ページ。回収率は払戻から計算し、誌面と同じく小数点以下を切り捨て。アプリの出馬表は使っていない。" % (
             name, _md(data["list_newest"]),
             "、一覧にまだない%sは netkeiba のレース一覧・結果ページで産駒一覧（%d頭）にいる馬を拾った" % (
                 "・".join(_md(d) for d in late), data["offspring"]) if late else ""), "",
         _crosscheck_text(data), "", "### 資料のあとのまとめ", "",
         "- %d走 %s（勝率%s・連対率%s・複勝率%s）。" % (n, "-".join(map(str, c)), _pct(c[0], n), _pct(c[0] + c[1], n),
                                               _pct(sum(c[:3]), n))]
    if wins:
        t.append("- 勝ち%d回：%s。勝ち鞍の距離：%s。" % (
            len(wins), "、".join("%s %d" % kv for kv in win_cls.items()),
            "、".join("%s %d勝" % kv for kv in sorted(win_dist.items(), key=lambda kv: (-kv[1], kv[0])))))
    t.append("- 初勝利（勝ち上がり）%d頭%s。%sまでの%d頭と合わせて%d頭。" % (
        len(new_w), "（%s）" % "・".join(s["name"] for s in new_w) if new_w else "",
        _md(until), len(first) - len(new_w), len(first)))
    graded = [s for s in new if s["class"] in ("GI", "GII", "GIII", "L", "OP")]
    if graded:
        t.append("- 重賞・リステッド・OP：%s。" % "、".join(
            "%s %s %s%s（%s番人気）" % (_md(s["date"]), s["race_name"].split(" ")[0], s["name"],
                                    "%d着" % s["rank"] if s["rank"] else s["raw"], s["ninki"]) for s in graded))
    if name in BMS_GROUP:
        lab, group = BMS_GROUP[name]
        a = [s for s in new if s["bms"] in group]
        b = [s for s in new if s["bms"] not in group]
        t.append("- %s（誌面の本文と同じ分け方：%s）：初勝利%d頭のうち%d頭。資料のあとの成績は%s %d走 %s、それ以外 %d走 %s。" % (
            lab, "・".join(sorted(group)), len(new_w), sum(1 for s in new_w if s["bms"] in group),
            lab, len(a), ct(a), len(b), ct(b)))
    crops = SIRES[name].get("crops")
    if crops:
        year = {h: v["year"] for h, v in offspring(SIRES[name]["id"]).items()}
        known = [y for y, _ in crops if y]
        part = lambda rows, y: [s for s in rows if (year.get(s["horse_id"]) == y if y else year.get(s["horse_id"]) not in known)]
        horses = lambda rows: len({s["horse_id"] for s in rows})
        t.append("- 世代別：" + "、".join("%s 資料のあと%d走 %s（%sまでは%d頭 %d走 %s）" % (
            lab, len(part(new, y)), ct(part(new, y)), _md(until), horses(part(book, y)), len(part(book, y)), ct(part(book, y)))
            for y, lab in crops) + "。" + SIRES[name].get("crop_note", ""))
    tb = tables(new)
    t += ["", "### 資料のあとのクラス別成績", "",
          _table(["クラス", "牡馬", "牝馬"], [[k, v["牡馬"], v["牝馬"]] for k, v in tb["クラス別成績"].items()]),
          "", "### 資料のあとの距離別成績", "",
          _table(["距離", "牡馬", "牝馬"], [[k, v["牡馬"], v["牝馬"]] for k, v in tb["距離別成績"].items()]),
          "", "### 資料のあとの人気別回収率", "",
          _table(["人気", "単勝回収率", "複勝回収率", "着度数"],
                 [[k, v["単勝回収率"], v["複勝回収率"], v["着度数"]] for k, v in tb["人気別回収率"].items()]),
          "", "### 資料のあとの枠順別連対数", "",
          _table(["枠順", "連対数"], [[k, v["連対数"]] for k, v in tb["枠順別連対数"].items()]),
          "", "### 資料のあとの競馬場別・馬場別・回り別", "",
          _table(["区分", "着度数"],
                 [[v, ct([s for s in new if s["venue"] == v])] for v in VENUE_ORDER if any(s["venue"] == v for s in new)] +
                 [["芝・良", ct([s for s in new if s["surface"] == "芝" and s["going"] == "良"])],
                  ["芝・稍重〜不良", ct([s for s in new if s["surface"] == "芝" and s["going"] != "良"])],
                  ["ダート（全馬場）", ct([s for s in new if s["surface"] == "ダ"])],
                  ["右回り", ct([s for s in new if "右" in s["turn"]])], ["左回り", ct([s for s in new if "左" in s["turn"]])]])]
    k = data.get("keibalab_check") or {}
    bad = (k.get("keibalab_only_2026", []) + k.get("field_diffs_2026", []) + k.get("per_horse_diffs", []) +
           k.get("per_horse_missing", []) + k.get("sire_mismatch", []) +
           (data.get("keibalab_sweep") or {}).get("runs_missing_from_netkeiba", []))
    if bad:
        t += ["", "### 照合で合わなかった所", "", _table(["日付", "レース", "馬名", "内容"], [_mismatch_row(x, starts) for x in bad])]
    t += ["", "### 資料のあとの全出走", "",
          _table(["日付", "場", "R", "レース", "クラス", "コース", "馬場", "馬名", "性", "母父", "人気", "着順", "頭数"],
                 [[_md(s["date"]), s["venue"], s["R"], s["race_name"].split(" ")[0], _cls(s),
                   "%s%d（%s）" % (s["surface"], s["distance"], s["turn"]) if s["turn"] else "%s%d" % (s["surface"], s["distance"]),
                   s["going"], s["name"], s["sex"], s["bms"] or "—", s["ninki"] or "—", s["rank"] or s["raw"], s["field"]]
                  for s in new])]
    return "\n".join(t) + "\n"


def total_block(name, data, until):
    starts = data["starts"]
    start = (date.fromisoformat(until) + timedelta(days=1)).isoformat()
    book = [s for s in starts if s["date"] <= until]
    new = [s for s in starts if start <= s["date"] <= data["until"]]
    allr = book + new
    extra_cls = [k for k in tables(allr)["クラス別成績"] if k not in ("新馬", "未勝利", "OPEN")]
    t = [HEAD_TOTAL, "",
         "誌面の表（%sまでの%d走）に、資料のあと（%s〜%s）の%d走を足した中央の平地の全走（%d走）。誌面の期間は netkeiba で"
         "数え直した数が誌面の表と全セル一致したので、この表の数＝誌面の数＋資料のあとの数。" % (
             _jp(until), sum(counts(book)), _md(start), _md(data["until"]), sum(counts(new)), sum(counts(allr))), "",
         "血統エンジンの資料の点（芝の距離別。人気別・クラス別・枠順は参考表示）はこの表で計算する（取り込みが誌面の表の"
         "代わりに使う）。誌面の表そのものは「資料の全文」に、資料のあとの内訳は前の追記にある。" +
         ("クラス別は誌面にない%sも netkeiba で数えて入れた（誌面の期間の分も含む）。" % "・".join(extra_cls) if extra_cls else ""),
         ""] + _book_tables(tables(allr))
    rows = [["合計", ct(book), ct(new), ct(allr)]]
    for sx in ("牡馬", "牝馬"):
        for k in BANDS:
            f = lambda rs: [s for s in rs if sex_col(s) == sx and band_of(s) == k]
            rows.append(["%s・%s" % (sx, k), ct(f(book)), ct(f(new)), ct(f(allr))])
    t += ["", "### 内訳（誌面・資料のあと・通算）", "",
          _table(["区分", "誌面（〜%s）" % _md(until), "資料のあと（%s〜%s）" % (_md(start), _md(data["until"])), "通算"], rows)]
    return "\n".join(t) + "\n"


def render(name):
    """作業MDの末尾に「資料のあとの成績」と「通算」の追記を書く（誌面の部分は1バイトも変えない）。"""
    from import_stallion_book import split_addenda
    import book_recent as br
    until = SIRES[name]["book_until"]
    data = _load(os.path.join(OUT, "%s.json" % name))
    bad = verify(name, data["starts"], until)
    if bad:
        raise SystemExit("%s: 誌面の表と netkeiba の%sまでの数が合わないので書かない：%s" % (name, until, bad[:3]))
    path = os.path.join(BASE, "sources", "stallions", "%s.md" % name)
    md = _text(path)
    book, add = split_addenda(md)
    blocks = [b for b in re.split(r"(?m)^(?=## 追記：)", add) if b.strip()]
    keep = [b.rstrip("\n") + "\n" for b in blocks if not b.startswith((HEAD_AFTER, HEAD_TOTAL) + REPLACES)]
    new = book + "\n" + "\n".join([after_block(name, data, until), total_block(name, data, until)] + keep)
    if new != md:
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
    # アプリで集計した日の節（book_recent）は、ここで全走を収録した日と重なる分を外す。
    store = _load(br.STORE) if os.path.exists(br.STORE) else {}
    br.write_md(path, [r for d in sorted(store) for r in store[d] if r["sire"] == name])
    print("%s: 書いた（誌面 %s まで＋資料のあと %s〜%s）" % (name, until, (date.fromisoformat(until) + timedelta(days=1)).isoformat(),
                                                   data["until"]))


def main(argv):
    global END
    if "--until" in argv:
        i = argv.index("--until")
        END = date.fromisoformat(argv[i + 1]).isoformat()
        argv = argv[:i] + argv[i + 2:]
    if len(argv) < 2 or argv[0] not in ("collect", "crosscheck", "sweep", "cutoff", "render"):
        print(__doc__)
        return 2
    if argv[0] in ("crosscheck", "sweep"):
        END = _load(os.path.join(OUT, "%s.json" % argv[1]))["until"]   # 集めたときの締め日に合わせる
    for name in argv[1:]:
        globals()[argv[0]](name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
