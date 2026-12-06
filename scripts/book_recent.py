"""産駒資料の作業MDに、資料のあとの出走結果（アプリが取った日の確定結果）を父ごとに足す（2026-11-01 追加）。

ユーザー「今日と昨日分の成績産駒MDに加えて」。誌面の表・本文は書き換えない。各MDの末尾に
「## 追記：資料のあとの出走結果（原文外・アプリで集計）」の節を置き、取り込み（import_stallion_book.py）は
「## 追記：」から後を誌面と分けて addenda_markdown に入れる（点・印には使わない、画面の表示だけ）。

  python3 scripts/book_recent.py 2026-10-31 2026-11-01   # その日の結果を data/book_recent.json に入れ、MDを書き直す
  python3 scripts/book_recent.py --render                  # 保存済みの日だけでMDを書き直す

入力：races/<日付>/*.json（出馬表。父は競馬ラボの血統の gen1）と netkeiba の結果ページ（fetch_result、保存済みを使い、
速報中なら取り直す）。障害は対象外。結果が確定していないレースは入れずに名前を出す。
「全走を収録」と明示された期間と、検算済みの数値表で対象になった期間は、参考追記から除いて二重掲載を防ぐ。
"""
import glob
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fetch_result
import netkeiba as nk
from import_stallion_book import VERIFIED, split_addenda
from md_joint import GROUPS, group_of
import stallionbook as sb
from race_fields import result_status

BASE = os.path.expanduser("~/keiba")
SRC = os.path.join(BASE, "sources", "stallions")
STORE = os.path.join(BASE, "data", "book_recent.json")
HEAD = "## 追記：資料のあとの出走結果（原文外・アプリで集計）"
COVERED = re.compile(r"全走を収録：(\d{4}-\d{2}-\d{2})〜(\d{4}-\d{2}-\d{2})")
VERIFIED_PERIOD = re.compile(r"^> 集計期間: (\d{4}-\d{2}-\d{2})〜(\d{4}-\d{2}-\d{2})$", re.M)
PUBLIC_PERIOD = re.compile(r"^集計期間：(\d{4}-\d{2}-\d{2})〜(\d{4}-\d{2}-\d{2})。JRA平地", re.M)
GOING = {"良": "良", "稍": "稍重", "稍重": "稍重", "重": "重", "不": "不良", "不良": "不良"}
CLASS = (("新馬", "新馬"), ("未勝利", "未勝利"), ("１勝クラス", "1勝"), ("２勝クラス", "2勝"), ("３勝クラス", "3勝"),
         ("オープン", "OP"))
GRADE = {"1": "GI", "2": "GII", "3": "GIII", "15": "L"}


def race_info(race_id):
    """結果ページの見出しからコース・馬場・クラス。読めなければ None。"""
    path = os.path.join(nk.CACHE, "result_%s.html" % race_id)
    s = open(path, "rb").read().decode("utf-8", "replace")
    d1 = re.search(r'<div class="RaceData01">(.*?)</div>', s, re.S)
    d2 = re.search(r'<div class="RaceData02">(.*?)</div>', s, re.S)
    name = re.search(r'<h1 class="RaceName">(.*?)</h1>', s, re.S)
    if not (d1 and d2 and name):
        return None
    t = nk.strip(d1.group(1))
    course = re.search(r"(芝|ダ|障)\s*(\d+)m\s*([^/]*)/", t)
    going = (re.search(r'class="Item0\d">\s*(良|稍重|稍|重|不良|不)\s*<', d1.group(1))
             or re.search(r"馬場\s*:\s*(良|稍重|稍|重|不良|不)", t))
    if not (course and going):
        return None
    cls = next((v for k, v in CLASS if k in nk.strip(d2.group(1))), "")
    if cls == "OP":
        cls = next((GRADE[g] for g in re.findall(r"Icon_GradeType(\d+)", name.group(1)) if g in GRADE), "OP")
    return {"surface": course.group(1), "distance": int(course.group(2)),
            "turn": re.sub(r"[()]", "", course.group(3)).replace("\xa0", " ").strip(),
            "going": GOING[going.group(1)], "class": cls, "race_name": nk.strip(name.group(1))}


def collect(date):
    """その日の産駒資料のある父の出走（確定したレースだけ）と、確定していないレース。"""
    books = sb.db()
    rows, pending = [], []
    for f in sorted(glob.glob(os.path.join(BASE, "races", date, "*.json"))):
        race = json.load(open(f, encoding="utf-8"))
        rid = race["race_id"]
        sires = {}
        for h in race.get("horses", []):
            g = (h.get("pedigree") or {}).get("gen1") or []
            key = sb.resolve_sire(g[0].get("name"), g[0].get("note")) if g and g[0] else ""
            if key in books:
                sires[h["horse_id"]] = (books[key]["name"], h)
        if not sires:
            continue
        res = fetch_result.result(rid)
        if res["provisional"]:
            res = fetch_result.result(rid, force=True)
        info = race_info(rid) if not res["provisional"] else None
        if res["provisional"] or not info:
            pending.append(rid)
            continue
        if info["surface"] == "障":
            continue
        for r in res["rows"]:
            if r["horse_id"] not in sires:
                continue
            sire, h = sires[r["horse_id"]]
            st = result_status(r["chakujun"])
            rows.append({"date": date, "race_id": rid, "venue": nk.JRA_VENUES[rid[4:6]], "R": int(rid[-2:]),
                         "race_name": info["race_name"], "class": info["class"], "surface": info["surface"],
                         "distance": info["distance"], "turn": info["turn"], "going": info["going"],
                         "sire": sire, "horse_id": r["horse_id"], "name": r["name"], "sexage": r["sexage"],
                         "jockey": r["jockey"], "ninki": int(r["ninki"]) if r["ninki"].isdigit() else None,
                         "odds": r["odds"] or None, "rank": int(r["chakujun"]) if st == "finished" else None,
                         "status": st, "raw": r["chakujun"]})
    return rows, pending


def counts(rows):
    c = [0, 0, 0, 0]
    for r in rows:
        if r["status"] == "void":
            continue
        c[r["rank"] - 1 if r["rank"] and r["rank"] <= 3 else 3] += 1
    return c


def _md(date):
    return "%d/%d" % (int(date[5:7]), int(date[8:10]))


def _table(head, body):
    return "\n".join(["| " + " | ".join(head) + " |", "| " + " | ".join("---" for _ in head) + " |"] +
                     ["| " + " | ".join(str(c) for c in r) + " |" for r in body])


def by_distance(rows):
    """アプリが参照する資料の距離区分ごとに、今回と参照資料の成績を並べる。"""
    groups = {}
    for r in rows:
        if r["status"] == "void":
            continue
        lk = sb.look(r["sire"], surface={"芝": "芝", "ダ": "ダート"}[r["surface"]], distance=r["distance"]) or {}
        x = lk.get("distance")
        key = ("%s%s" % (r["surface"], x["band"]) if x else "%s%d（資料に区分なし）" % (r["surface"], r["distance"]),
               "%d走 複勝%.1f%%" % (x["n"], 100 * x["top3"]) if x else "—")
        groups.setdefault(key, []).append(r)
    out = []
    for (label, book), part in sorted(groups.items(), key=lambda kv: (kv[1][0]["surface"] != "芝",
                                                                      min(r["distance"] for r in kv[1]))):
        c = counts(part)
        n = sum(c)
        out.append([label, "%d走 %s" % (n, "-".join(map(str, c))), "%.1f%%" % (100 * sum(c[:3]) / n), book])
    return out


def section(rows):
    dates = sorted({r["date"] for r in rows})

    def stat(label, part):
        c = counts(part)
        n = sum(c)
        return [label, n, "-".join(map(str, c)), "%.1f%%" % (100 * c[0] / n) if n else "—",
                "%.1f%%" % (100 * sum(c[:3]) / n) if n else "—"]

    summary = [stat(_md(d), [r for r in rows if r["date"] == d]) for d in dates]
    summary.append(stat("合計", rows))
    turf = [r for r in rows if r["surface"] == "芝"]
    dirt = [r for r in rows if r["surface"] == "ダ"]
    for label, part in (("芝", turf), ("ダート", dirt)):
        if part and len(part) < len(rows):
            summary.append(stat("（うち%s）" % label, part))
    groups = [stat(group, [r for r in rows if r["ninki"] and group_of(r["ninki"]) == group]) for group in GROUPS]
    venues = [stat(f"{venue}・{surface}", [r for r in rows if (r["venue"], r["surface"]) == (venue, code)])
              for venue in sorted({r["venue"] for r in rows}) for code, surface in (("芝", "芝"), ("ダ", "ダート"))]
    body = [[_md(r["date"]), r["venue"], r["R"], r["race_name"], r["class"],
             "%s%d（%s）" % (r["surface"], r["distance"], r["turn"]) if r["turn"] else "%s%d" % (r["surface"], r["distance"]),
             r["going"], r["name"], r["sexage"], r["jockey"], r["ninki"] or "—",
             r["rank"] if r["status"] == "finished" else r["raw"], "%.1f" % float(r["odds"]) if r["odds"] else "—"]
            for r in sorted(rows, key=lambda x: (x["date"], x["venue"], x["R"], x["rank"] or 99))]
    providers = {row.get("source", "netkeiba") for row in rows}
    sources = "・".join(p for p in ("JRA公式", "netkeiba") if p in providers)
    return "\n".join([
        HEAD, "",
        "対象は父名を保存出馬表で照合した中央の平地確定成績（%s）。"
        "出典は%sの確定結果。単勝欄には取得済みの確定オッズを掲載。取消・除外は着度数の分母から除外。"
        "この追記は参考表示。" % ("・".join(_md(d) for d in dates), sources), "",
        _table(["日付", "出走", "着度数", "勝率", "複勝率"], summary), "",
        _table(["人気帯", "出走", "着度数", "勝率", "複勝率"], groups), "",
        _table(["競馬場・路面", "出走", "着度数", "勝率", "複勝率"], [row for row in venues if row[1]]), "",
        "距離別はアプリが参照する資料の区分で集計。", "",
        _table(["距離", "この期間", "複勝率", "参照資料の成績"], by_distance(rows)), "",
        _table(["日付", "場", "R", "レース", "クラス", "コース", "馬場", "馬名", "性齢", "騎手", "人気", "着順", "単勝"], body),
    ]) + "\n"


def render_md(md, rows):
    book, add = split_addenda(md)
    blocks = [b for b in re.split(r"(?m)^(?=## 追記：)", add) if b.strip()]
    others = [b for b in blocks if not b.startswith(HEAD)]
    covered = [m.groups() for b in others for m in COVERED.finditer(b)]
    covered.extend(m.groups() for b in others if b.split("\n", 1)[0] == VERIFIED
                   for m in VERIFIED_PERIOD.finditer(b))
    if "derived = true" in "\n".join(book.splitlines()[:8]):
        covered.extend(m.groups() for m in PUBLIC_PERIOD.finditer(book))
    rows = [r for r in rows if not any(a <= r["date"] <= z for a, z in covered)]
    parts = [b.rstrip("\n") + "\n" for b in others] + ([section(rows)] if rows else [])
    return book + "\n" + "\n".join(parts) if parts else book


def write_md(path, rows):
    path = Path(path)
    md = path.read_text(encoding="utf-8")
    new = render_md(md, rows)
    if new != md:
        path.write_text(new, encoding="utf-8")
        return True
    return False


def main(argv):
    store = json.load(open(STORE, encoding="utf-8")) if os.path.exists(STORE) else {}
    dates = [a for a in argv if re.fullmatch(r"\d{4}-\d{2}-\d{2}", a)]
    if not dates and "--render" not in argv:
        print(__doc__)
        return 2
    for d in dates:
        rows, pending = collect(d)
        store[d] = rows
        print("%s: %d走（%d頭の父）%s" % (d, len(rows), len({r["sire"] for r in rows}),
                                     "・確定していない %s" % " ".join(pending) if pending else ""))
    if dates:
        os.makedirs(os.path.dirname(STORE), exist_ok=True)
        json.dump(dict(sorted(store.items())), open(STORE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    by_sire = {}
    for d in sorted(store):
        for r in store[d]:
            by_sire.setdefault(r["sire"], []).append(r)
    changed = []
    for path in sorted(glob.glob(os.path.join(SRC, "*.md"))):
        name = os.path.splitext(os.path.basename(path))[0]
        if write_md(path, by_sire.get(name, [])):
            changed.append(name)
    print("書き直したMD %d件：%s" % (len(changed), "・".join(changed)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
