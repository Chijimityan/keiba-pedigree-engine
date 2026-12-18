"""GⅠの同一コース・人気帯の産駒成績。馬場別の内訳は表示と発走前の比較記録専用。

python3 -B scripts/md_course.py build で検算済みの md_top3 と同じ明細を集計する。
比較は各走の人気順位・頭数区分を揃え、同じ父・同じ路面の他コースを対照とする。
"""
from collections import defaultdict
import hashlib
import json
import math
import sys

import md_top3
from popularity_top3 import field_bucket
from pnl import flat_g1

VERSION = "md-course-20261216-v1"
MODEL = md_top3.ROOT / "data/models/md_course.json"
TRACKS = ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")
GOING = ("良", "稍重", "重", "不良")
MIN_MATCH = 10
COLUMNS = ["走数", "勝ち", "3着内", "比較可能な走数", "その3着内", "対照の見込み"]


def read_runs(model):
    """集計前に明細のハッシュ・期間・人気帯の着度数・同一性を再確認。頭数不明は実数のみに使用。"""
    seen = set()
    for sire, src in model["sires"].items():
        raw = (md_top3.ROOT / src["source"]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != src["sha256"]:
            raise ValueError("出走明細が変更されています " + sire)
        totals = [[0, 0] for _ in md_top3.GROUPS]
        for r in json.loads(raw)["rows"]:
            day, rid, hid = r["date"], r["race_id"], r["horse_id"]
            venue, distance, going = r["venue"], r["distance"], r["going"]
            surface = {"芝": "芝", "ダ": "ダート"}[r["surface"]]
            place, pop = r["rank"], r["ninki"]
            if (not src["start"] <= day <= src["end"] or (rid, hid) in seen or not hid
                    or len(rid) != 12 or not rid.isascii() or not rid.isdigit()
                    or not 1 <= int(rid[4:6]) <= 10 or TRACKS[int(rid[4:6])-1] != venue
                    or going not in GOING or type(distance) is not int or distance <= 0
                    or type(pop) is not int or not 1 <= pop <= 18):
                raise ValueError((sire, rid, hid))
            seen.add((rid, hid))
            top = int(place in (1, 2, 3))
            cell = totals[md_top3._group(pop)]
            cell[0] += 1
            cell[1] += top
            size = str(r["raw"].get("頭数"))
            bucket = field_bucket(int(size)) if size.isdigit() and pop <= int(size) <= 18 else None
            yield day, sire, (venue, surface, distance), going, pop, bucket, int(place == 1), top
        if totals != src["counts"]:
            raise ValueError("産駒表と着度数が不一致 " + sire)


class History:
    """本番集計・過去日の再現で同じ処理を使う。"""
    def __init__(self):
        self.cells = defaultdict(dict)
        self.totals = defaultdict(lambda: [0, 0])
        self.through = {}
        self.count = 0

    def add(self, day, sire, course, going, pop, bucket, win, top):
        if course[0] == "新潟":
            return
        self.through[sire] = max(day, self.through.get(sire, ""))
        self.count += 1
        cell = self.cells[sire, course, md_top3._group(pop)]
        row = cell.setdefault((pop, bucket, going), [0, 0, 0])
        row[0] += 1
        row[1] += win
        row[2] += top
        total = self.totals[sire, course[1], pop, bucket]
        total[0] += 1
        total[1] += top

    def rows(self, sire, course, group):
        cell = self.cells.get((sire, course, group), {})
        local = defaultdict(lambda: [0, 0])
        for (pop, bucket, _), (n, _, top) in cell.items():
            local[pop, bucket][0] += n
            local[pop, bucket][1] += top
        out = {}
        for (pop, bucket, going), (n, wins, top) in cell.items():
            row = out.setdefault(going, [0, 0, 0, 0, 0, 0.])
            row[0] += n
            row[1] += wins
            row[2] += top
            # 着順や人気帯で絞る前に同コースを全馬場まとめて対照から外す。
            total, hits = self.totals[sire, course[1], pop, bucket]
            other = total - local[pop, bucket][0]
            if bucket is not None and other >= MIN_MATCH:
                row[3] += n
                row[4] += top
                row[5] += n * (hits - local[pop, bucket][1]) / other
        return out


def course_id(course):
    return "|".join(map(str, course))


def build():
    source = md_top3.MODEL.read_bytes()
    model = json.loads(source)
    md_top3._validate(model)
    history = History()
    for run in read_runs(model):
        history.add(*run)
    cells = {}
    for sire, course, group in sorted(history.cells):
        by_sire = cells.setdefault(course_id(course), {}).setdefault(sire, {})
        by_sire[str(group)] = history.rows(sire, course, group)
    if sum(r[0] for s in cells.values() for g in s.values() for b in g.values() for r in b.values()) != history.count:
        raise ValueError("合計不一致")
    result = dict(version=VERSION, sha256=hashlib.sha256(source).hexdigest(),
                  columns=COLUMNS, through=history.through, starts=history.count, courses=cells)
    tmp = MODEL.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False)+"\n", encoding="utf-8")
    tmp.replace(MODEL)
    return result


def counts(row):
    n, wins, top, m, hits, expected = row
    if (any(type(i) is not int for i in row[:5]) or not 0 <= wins <= top <= n
            or not 0 <= hits <= m <= n or not hits <= top <= n-m+hits or
            type(expected) not in (int, float) or not 0 <= expected <= m):
        raise ValueError("産駒成績の件数が不正です")
    return dict(n=n, wins=wins, top3_n=top, matched=m, hits=hits, expected=expected)


def split(rows):
    if not set(rows).issubset(GOING):
        raise ValueError("馬場不明")
    raw = [rows.get(g, [0]*6) for g in GOING]
    return counts([sum(column) for column in zip(*raw)]), {g:counts(row) for g,row in zip(GOING,raw)}


def multiplier(cell):
    """対照の見込み20頭分で縮小し、差の20%を反映。少数なら変更しない。"""
    if cell["matched"] < MIN_MATCH:
        return None
    ratio = 1 + .2 * (cell["hits"] - cell["expected"]) / (cell["expected"] + 20)
    return max(.75, min(1.33, ratio))


def trial_probs(ps, adjustments):
    """父×人気補正後のオッズ比に条件差だけを適用し、全頭で3着分に戻す。"""
    if not any(v is not None for v in adjustments):
        return list(ps)
    return md_top3._align([p * f / (1 - p + p * f) if f else p for p, f in zip(ps, adjustments, strict=True)])


def preview(rid, ctx, runners):
    """公式発表と手動想定を分離。日付はモデル全体で事前性を確認する。"""
    course = ctx.get("venue"), ctx.get("surface"), ctx.get("distance")
    if (not flat_g1(ctx.get("grade"), course[1]) or type(course[2]) is not int
            or TRACKS[int(rid[4:6])-1] != course[0] or course[0] == "新潟"):
        return None
    model = json.loads(MODEL.read_bytes())
    source = md_top3.MODEL.read_bytes()
    if (model["version"] != VERSION or model["columns"] != COLUMNS
            or model["sha256"] != hashlib.sha256(source).hexdigest()):
        raise ValueError("産駒資料の再集計が必要です")
    ref = json.loads(source)
    through = ref["as_of"]
    if md_top3._day(through) >= md_top3._day(ctx["date"]):
        return None
    cells = model["courses"].get(course_id(course), {})
    if (not set(cells).issubset(model["through"])
            or not set(model["through"]).issubset(ref["sires"])):
        raise ValueError("コースの父と集計期間の不一致")
    entries = []
    for h in runners:
        book = h.get("sire_book") or {}
        sire = book.get("name")
        end = model["through"].get(sire)
        record = ref["sires"].get(sire)
        verified = False
        if sire in model["through"]:
            if not record["start"] <= md_top3._day(end).isoformat() <= record["end"] <= through:
                raise ValueError("明細の期間不一致")
            period = book.get("scoring_period") or {}
            verified = (period.get("end") == record["end"] and period.get("start") == record["start"]
                        and period.get("starts") == sum(n for n,_ in record["counts"]))
        group = md_top3._group(h["win_ninki"])
        all_rows, by_going = split(cells.get(sire, {}).get(str(group), {}))
        if record and all_rows["n"] > record["counts"][group][0]:
            raise ValueError("コースの出走数が人気帯の総出走数を超過")
        entries.append(dict(key=h["key"], horse_id=h["horse_id"], sire=sire or h.get("sire"),
                            through=end, verified=verified,
                            group=md_top3.GROUPS[group], all=all_rows, by_going=by_going))
    official, assumed = ctx.get("baba_official"), ctx.get("baba_assumed")
    return dict(venue=course[0], surface=course[1], distance=course[2], through=through,
                official=official if official in GOING else None, assumed=assumed if assumed in GOING else None,
                entries=entries)


if __name__ == "__main__":
    if sys.argv[1:] != ["build"]:
        sys.exit("python3 -B scripts/md_course.py build")
    data = build()
    print(VERSION, len(data["through"]), "父", data["starts"], "走", len(data["courses"]), "コース")
