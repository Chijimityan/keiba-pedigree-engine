"""JRA公式（www.jra.go.jp）のレース結果を読む（2026-11-02 追加）。

ユーザー「JRA公式のページからでもレース結果は取得できるよ」（netkeiba に止められていた日）。
開催日・場ごとの「全てのレースを表示」の1ページに、12レースぶんの着順・枠・馬番・馬（血統登録番号＝netkeibaの馬ID）・
性齢・斤量・騎手・単勝人気・馬場・払戻金がある。**単勝オッズと全馬の父はない**（父は勝ち馬の紹介だけ）。
race_id は netkeiba と同じ形（年＋場＋回＋日＋R）にそろえる。

    python3 scripts/jra.py days 2026-09-05 2026-11-01      # 期間の開催（場ごと）
    python3 scripts/jra.py results 2026-09-05 2026-11-01   # 期間の結果を data/jra/<日付>.json に

取り方：ページの間を3秒あける・取ったページは data/cache/jra/ に保存して取り直さない（今日以降の日と月の一覧は除く）・
1回200ページまで・400/403/429/5xx が返ったらその場で止める（2026-11-02 に netkeiba に止められた教訓）。
ページを開く鍵（cname）は JRA のページにあるリンクから拾う（末尾の2文字を作らない）。
"""
import datetime as dt
import html
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = Path(__file__).resolve().parents[1]
CACHE = BASE / "data" / "cache" / "jra"
OUT = BASE / "data" / "jra"
ORIGIN = "https://www.jra.go.jp"
UA = "Mozilla/5.0"
DELAY = 3.0
MAX_PAGES = 200
TOP = "pw01skl00999999/B3"          # レース結果の開催選択（今月）
JST = dt.timezone(dt.timedelta(hours=9))
VENUES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
          "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
BETS = {"win": "単勝", "place": "複勝", "wakuren": "枠連", "wide": "ワイド", "umaren": "馬連",
        "umatan": "馬単", "trio": "3連複", "tierce": "3連単"}
GRADES = {"g1": "GI", "g2": "GII", "g3": "GIII", "jg1": "J・GI", "jg2": "J・GII", "jg3": "J・GIII", "l": "L"}
LINK = re.compile(r"pw01(skl10|srl10|ses10)(\d+)/[0-9A-F]{2}")
_pages = 0


class Blocked(Exception):
    """取りに行くのをやめるとき（上限・400番台・想定外のページ）"""


def today():
    return dt.datetime.now(JST).strftime("%Y%m%d")


def _index_path():
    return CACHE / "index.json"


def _index():
    try:
        return json.loads(_index_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def remember(text):
    """ページにあるリンク（月・開催日・全レース）の cname を覚えておく"""
    idx = _index()
    new = {"%s:%s" % (m.group(1)[:3], m.group(2)): m.group(0) for m in LINK.finditer(text)}
    if any(idx.get(k) != v for k, v in new.items()):
        idx.update(new)
        CACHE.mkdir(parents=True, exist_ok=True)
        _index_path().write_text(json.dumps(idx, ensure_ascii=False, indent=0, sort_keys=True), encoding="utf-8")
    return idx


def fetch(cname, keep=True, page="accessS"):
    """cname のページ（結果は accessS、馬は accessU）を文字列で。keep=False は保存しない（今月の一覧など変わるもの）"""
    global _pages
    path = CACHE / (re.sub(r"[^0-9A-Za-z]+", "_", cname) + ".html")
    if keep and path.exists():
        return path.read_text(encoding="utf-8")
    if _pages >= MAX_PAGES:
        raise Blocked("1回の上限（%dページ）に達したので止める。続きは時間をあけて" % MAX_PAGES)
    CACHE.mkdir(parents=True, exist_ok=True)
    stamp = CACHE / ".last_request"
    try:
        last = float(stamp.read_text())
    except (OSError, ValueError):
        last = 0.0
    time.sleep(max(0.0, DELAY - (time.time() - last)))
    req = urllib.request.Request(ORIGIN + "/JRADB/%s.html" % page, headers={"User-Agent": UA},
                                 data=urllib.parse.urlencode({"cname": cname}).encode())
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (400, 403, 429) or e.code >= 500:
            raise Blocked("JRA が %d を返したので止める（%s）。時間をあけて1件だけ試すこと" % (e.code, cname))
        raise
    finally:
        _pages += 1
        stamp.write_text(str(time.time()))
    text = raw.decode("cp932", "replace")
    if "Japan Racing Association" not in text:
        raise Blocked("想定外のページが返ったので止める（%s）" % cname)
    if keep:
        path.write_text(text, encoding="utf-8")
    remember(text)
    return text


def _month_page(ym):
    """'202609' の開催一覧。今月はトップから、前の月はトップから前へたどる"""
    key = "skl:" + ym
    cname = _index().get(key)
    keep = ym < today()[:6]
    if cname:
        return fetch(cname, keep=keep)
    # 月のページには前月・翌月と前年・翌年の同じ月へのリンクがある。目当ての月より前へは行かない
    # （11/3、6月を探して前年の同じ月から2023年まで戻り、月のページを25回取った）。
    text = fetch(TOP, keep=False)
    # 月の初めでまだ今月の結果がないと、トップは「過去レース結果検索」のページになり今月の印がない（2026-12-04、12/1〜4）。
    # そのときだけ今月は「開催なし」として空を返す（ほかの形の違いは今までどおり止める）。
    if (ym == today()[:6] and not re.search(r'<div class="current"><span>\d{4}年\d{1,2}月</span>', text)
            and "過去レース結果検索" in text and not LINK.search(text.replace("pw01skl10", ""))):
        return ""
    for _ in range(24):
        here = re.search(r'<div class="current"><span>(\d{4})年(\d{1,2})月</span>', text)
        if not here:
            break
        cur = "%s%02d" % (here.group(1), int(here.group(2)))
        if cur == ym:
            return text
        idx = remember(text)
        if key in idx:
            return fetch(idx[key], keep=keep)
        step = sorted(k for k in idx if k.startswith("skl:") and ym <= k[4:] < cur)
        if not step:
            break
        text = fetch(idx[step[0]], keep=step[0][4:] < today()[:6])
    raise Blocked("%s の開催一覧がたどれない" % ym)


def parse_code(code):
    """'06202604010120260905' → 場・年・回・日・日付"""
    return {"venue_code": code[:2], "venue": VENUES.get(code[:2], code[:2]), "year": code[2:6],
            "kai": int(code[6:8]), "day": int(code[8:10]),
            "date": "%s-%s-%s" % (code[10:14], code[14:16], code[16:18])}


def days(start, end):
    """期間（'2026-09-05'〜）の開催（場ごと）の code を日付・場の順で"""
    s, e = start.replace("-", ""), end.replace("-", "")
    months, y, m = [], int(s[:4]), int(s[4:6])
    while "%04d%02d" % (y, m) <= e[:6]:
        months.append("%04d%02d" % (y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    found = set()
    for ym in months:
        text = _month_page(ym)
        found |= {mm.group(2) for mm in LINK.finditer(text) if mm.group(1) == "srl10"}
    return sorted((c for c in found if s <= c[10:18] <= e), key=lambda c: (c[10:18], c[:2]))


def day_page(code):
    """その開催日・場の「全てのレースを表示」のページ"""
    keep = code[10:18] < today()
    idx = _index()
    if "ses:" + code not in idx:
        if "srl:" + code not in idx:
            raise Blocked("%s のレース一覧の鍵がない（月の一覧を先に読む）" % code)
        fetch(idx["srl:" + code], keep=keep)
        idx = _index()
    if "ses:" + code not in idx:
        raise Blocked("%s の全レースのページの鍵が見つからない" % code)
    return fetch(idx["ses:" + code], keep=keep)


def _text(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def _cell(row, cls):
    m = re.search(r'<td class="%s"[^>]*>(.*?)</td>' % cls, row, re.S)
    return m.group(1) if m else ""


def _int(s):
    m = re.search(r"-?\d+", (s or "").replace(",", ""))
    return int(m.group(0)) if m else None


def _payouts(unit):
    out = {}
    # 2026年12月以降は見出し・金額などに aria-hidden が付く。属性順に依存しない。
    _, _, area = unit.partition('class="refund_area')
    for m in re.finditer(r'<li\b[^>]*\bclass="(\w+)"[^>]*>(.*?)</li>', area, re.S):
        kind = BETS.get(m.group(1))
        if not kind:
            continue
        lines = []
        for row in re.split(r'<div\b[^>]*\bclass="line"[^>]*>', m.group(2))[1:]:
            cells = dict(re.findall(r'<div\b[^>]*\bclass="(num|yen|pop)"[^>]*>(.*?)</div>', row, re.S))
            num = _text(cells.get("num"))
            yen = _int(_text(cells.get("yen")))
            if "num" in cells and "yen" in cells and not num and not _text(cells["yen"]):
                continue  # 少頭数の枠連など、発売のない式別の空行
            if not num or not yen:
                raise ValueError("%sの払戻行を読み取れません" % kind)
            lines.append({"num": num, "yen": yen, "pop": _int(_text(cells.get("pop")))})
        out[kind] = lines
    return out


def parse_day(text):
    """全レースのページ → レースの一覧（障害も入れる。surface='障害'）"""
    races = []
    parts = re.split(r'<div class="race_result_unit" id="race_result_(\d+)R">', text)
    for rno, unit in zip(parts[1::2], parts[2::2]):
        head = re.search(r'<div class="cell date">\s*(\d{4})年(\d{1,2})月(\d{1,2})日[^<]*?(\d+)回(\S+?)(\d+)日\s*</div>', unit)
        if not head:
            raise ValueError("%sR の日付の行が読めない" % rno)
        y, mo, d, kai, venue, day = head.groups()
        code = next((k for k, v in VENUES.items() if v == venue), None)
        course = re.search(r'<div class="cell course">(.*?)</div>', unit, re.S)
        ctext = _text(course.group(1)) if course else ""
        detail = re.search(r"（(.*?)）", ctext)
        detail = detail.group(1) if detail else ""
        # 阪神の平地芝3200mにも「芝・右 外→内」がある。矢印は芝→ダートのときだけ障害の根拠にする。
        jump = "障害" in _text(_cell_div(unit, "category")) or re.sub(r"\s+", "", detail) == "芝→ダート"
        surface = "障害" if jump else \
            "ダート" if detail.startswith("ダート") else "芝" if detail.startswith("芝") else ""
        baba = {k: _text(v) for k, v in re.findall(
            r'<li class="(weather|turf|durt)"><span class="inner"><span class="cap">[^<]*</span><span class="txt">(.*?)</span>', unit)}
        going = baba.get("durt") if surface == "ダート" else baba.get("turf")
        start = re.search(r"発走時刻：<strong>(\d+)時(\d+)分</strong>", unit)
        name = re.search(r'<span class="race_name">(.*?)</span>\s*</span>', unit, re.S)
        grade = re.search(r"icon_grade_(\w+)\.png", name.group(1) if name else "")
        r = {"race_id": "%s%s%02d%02d%02d" % (y, code, int(kai), int(day), int(rno)),
             "date": "%s-%02d-%02d" % (y, int(mo), int(d)), "venue": venue, "kai": int(kai), "day": int(day),
             "R": int(rno), "start": "%s:%s" % start.groups() if start else "",
             "name": _text(name.group(1)) if name else "",
             "category": _text(_cell_div(unit, "category")), "class": _text(_cell_div(unit, "class")),
             "rule": _text(_cell_div(unit, "rule")), "weight_rule": _text(_cell_div(unit, "weight")),
             "surface": surface, "distance": _int(ctext), "course_detail": detail,
             "turn": next((t for t in ("右", "左", "直線") if t in detail), ""),
             "grade": GRADES.get(grade.group(1), grade.group(1)) if grade else "",
             "weather": baba.get("weather", ""), "going": going or "", "runners": [],
             "payout": _payouts(unit)}
        body = unit[unit.find("<tbody>"):unit.find("</tbody>")]
        for row in re.findall(r"<tr>(.*?)</tr>", body, re.S):
            place = _text(_cell(row, "place"))
            horse = _cell(row, "horse")
            hid = re.search(r"pw01dud\d{2}(\d{10})/", horse)
            age = _text(_cell(row, "age"))
            waku = re.search(r'alt="枠(\d)', _cell(row, "waku"))
            hw = _text(_cell(row, "h_weight"))
            r["runners"].append({
                "finish": int(place) if place.isdigit() else None, "finish_raw": place,
                "waku": int(waku.group(1)) if waku else None, "umaban": _int(_text(_cell(row, "num"))),
                "horse_id": hid.group(1) if hid else None, "name": _text(horse),
                "sex": age[:1], "age": _int(age[1:]), "kinryo": float(_text(_cell(row, "weight")) or 0) or None,
                "jockey": _text(re.sub(r'<span[^>]*class="mark[^"]*"[^>]*>.*?</span>', "", _cell(row, "jockey"))),
                "trainer": _text(_cell(row, "trainer")), "weight": _int(hw.split("(")[0]) if hw else None,
                "weight_diff": _int(hw.split("(")[1]) if "(" in hw else None,
                "pop": _int(_text(_cell(row, "pop")))})
        sire = re.search(r'<span class="win_sire">父：(.*?)</span>', unit)
        r["winner_sire"] = _text(sire.group(1)) if sire else ""
        races.append(r)
    return races


def _cell_div(unit, cls):
    m = re.search(r'<div class="cell %s">(.*?)</div>' % cls, unit, re.S)
    return m.group(1) if m else ""


def results(start, end):
    """期間の結果を日付ごとに data/jra/<日付>.json へ。止められたらそこまでで返す"""
    OUT.mkdir(parents=True, exist_ok=True)
    try:
        codes = days(start, end)
    except Blocked as e:
        print(e)
        return False
    by_date = {}
    for c in codes:
        by_date.setdefault(parse_code(c)["date"], []).append(c)
    for date, cs in by_date.items():
        races = []
        past = date.replace("-", "") < today()
        path = OUT / ("%s.json" % date)
        try:
            for c in cs:
                meeting = parse_day(day_page(c))
                if past:
                    if not meeting or any(r["date"] != date or r["race_id"][4:6] != c[:2] for r in meeting):
                        raise ValueError("%s の開催を確認できません" % c)
                    for race in meeting:
                        if not any(x["finish"] == 1 for x in race["runners"]):
                            raise ValueError("%s の1着を確認できません" % race["race_id"])
                        if not all(race["payout"].get(k) for k in ("単勝", "馬連", "馬単")):
                            raise ValueError("%s の払戻が欠けています" % race["race_id"])
                races += meeting
            if past:
                # 一部の場・レースが取得できなかった日に保存済み結果を失わない。
                ids = {race["race_id"] for race in races}
                if len(ids) != len(races):
                    raise ValueError("%s のレースIDが重複しています" % date)
                if path.exists():
                    previous = json.loads(path.read_text(encoding="utf-8"))
                    if not isinstance(previous, list) or any(
                            not isinstance(r, dict) or r.get("race_id") not in ids for r in previous):
                        raise ValueError("%s の保存済みレースが欠けています" % date)
        except (Blocked, ValueError, OSError) as e:
            print(e)
            return False
        if past:
            from keibalab import atomic_write
            atomic_write(path, json.dumps(races, ensure_ascii=False).encode("utf-8"))
        print("%s %d場 %dレース（障害%d）" % (date, len(cs), len(races), sum(r["surface"] == "障害" for r in races)))
    return True


HORSE = re.compile(r"pw01dud\d{2}(\d{10})/[0-9A-F]{2}")


def horse_links(text):
    """ページにある馬のリンク {馬ID: cname}"""
    return {m.group(1): m.group(0) for m in HORSE.finditer(text)}


def parse_horse(text):
    """馬のページ → 父・母・母の父"""
    out = {}
    for label, key in (("父", "sire"), ("母", "dam"), ("母の父", "bms")):
        m = re.search(r"<dt>%s</dt>\s*<dd>(.*?)</dd>" % label, text, re.S)
        if m:
            # 登録のない母は名前がリンクなしで、後ろの「産駒」リンク（span.sanku）だけがリンク
            body = re.sub(r'<span class="sanku">.*?</span>', "", m.group(1), flags=re.S)
            a = re.search(r"<a[^>]*>(.*?)</a>", body, re.S)
            out[key] = _text(a.group(1) if a else body)
    return out


def parse_history(text):
    """馬のページの「出走レース」→ [{date, venue, race, surface, distance, going, n, pop, finish, kinryo}]（ページの順＝新しい順）。
    レース名はJRAの略称（「ステイヤーズ」など）。取消・除外・中止は finish=None"""
    m = re.search(r'<div class="main">出走レース</div>.*?<tbody>(.*?)</tbody>', text, re.S)
    out = []
    for row in re.findall(r"<tr>(.*?)</tr>", m.group(1) if m else "", re.S):
        cells = [_text(c) for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        d = re.match(r"(\d{4})年(\d{1,2})月(\d{1,2})日", cells[0]) if len(cells) >= 10 else None
        if not d:
            continue
        sd = re.match(r"(芝|ダ)\D*(\d{3,4})", cells[3])
        kin = re.search(r"\d+(?:\.\d)?", cells[9])
        out.append({"date": "%s-%02d-%02d" % (d.group(1), int(d.group(2)), int(d.group(3))), "venue": cells[1],
                    "race": cells[2], "surface": sd.group(1) if sd else "", "distance": int(sd.group(2)) if sd else None,
                    "going": cells[4], "n": _int(cells[5]), "pop": _int(cells[6]),
                    "finish": int(cells[7]) if cells[7].isdigit() else None,
                    "kinryo": float(kin.group(0)) if kin else None})
    return out


def horse_sires(links):
    """{馬ID: cname} の馬のページを読んで {馬ID: {父・母・母の父}}。止められたらそこまで"""
    out = {}
    for hid, cname in links.items():
        try:
            info = parse_horse(fetch(cname, page="accessU"))
        except Blocked as e:
            print(e)
            break
        if info.get("sire"):
            out[hid] = info
    return out


def load(start="0000-00-00", end="9999-99-99"):
    out = []
    for p in sorted(OUT.glob("*.json")):
        if start <= p.stem <= end:
            out += json.loads(p.read_text(encoding="utf-8"))
    return out


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] in ("days", "results"):
        if sys.argv[1] == "days":
            for c in days(sys.argv[2], sys.argv[3]):
                p = parse_code(c)
                print(p["date"], p["venue"], "%d回%d日" % (p["kai"], p["day"]))
        else:
            sys.exit(0 if results(sys.argv[2], sys.argv[3]) else 1)
    else:
        print(__doc__)
        sys.exit(2)
