"""保存済みの血統エンジン解析JSONから、各馬に当たる産駒MDの行と本文をMarkdownにする。
使用例: python3 md_condition_guide.py analyze.json
発走前ロックのJSON（複数レース）も可。標準ライブラリのみ、通信不要。
"""
import argparse
import json
import math
from pathlib import Path

# 各条件には、対象馬の資料に実在する本文断片を結び付ける。
# 書籍が述べる傾向として表示し、馬自身の勝率への変換はしない。
# 公開版では空にしてある（手元の産駒資料の言い回しを並べた表のため）。自分の資料から
#   "父の名前": [("条件の名前", "資料の本文にある言い回し", lambda c: 条件), ...]
# の形で足す。c には surface・metres・venue・sex・rank・gate・prior_metres・prior_surface・weight が入る。
PASSAGES = {}


def number(x):
    try:
        value = float(x)
    except (ValueError, TypeError):
        return 0
    return int(value) if math.isfinite(value) and value.is_integer() else 0


def rate_row(row):
    if not isinstance(row, dict):
        return False
    pct = row.get("top3")
    return number(row.get("n")) > 0 and type(pct) in (float, int) and 0 <= pct <= 1


def distance_comparison(book, favorite):
    """同じ表・同じ路面で当該帯を除いた加重平均。出走数・率が欠けた対照は作らない。"""
    key, table = ("fav", "fav_distance") if favorite else ("distance", "distance")
    ref = book.get(key)
    if not rate_row(ref) or not ref.get("surface") or not ref.get("band"):
        return None
    band, surface = ref["band"], ref["surface"]
    result = dict(band=band, surface=surface, rate=ref["top3"], n=number(ref["n"]), other_n=0, other=None)
    rows = [row for row in (book.get("tables") or {}).get(table, []) if row.get("surface") == surface]
    bands = [row.get("band") for row in rows]
    if bands.count(band) != 1 or len(set(bands)) != len(bands) or any(not b for b in bands):
        return result
    this = next(row for row in rows if row["band"] == band)
    if not rate_row(this) or (number(this["n"]), this["top3"]) != (result["n"], result["rate"]):
        return result
    others = [row for row in rows if row["band"] != band and row.get("n") != 0]
    if not others or not all(rate_row(row) for row in others):
        return result
    n = sum(number(row["n"]) for row in others)
    result.update(other_n=n, other=sum(number(row["n"]) * row["top3"] for row in others) / n)
    return result


def distance_estimate(book):
    """候補モデル用。距離帯の行を同じ路面の産駒全体へ60走分寄せる。"""
    base = book.get("base_top3")
    if not isinstance(base, (int, float)) or not 0 < base <= 1:
        return None
    row = book.get("distance")
    if not rate_row(row):
        return base
    n = number(row["n"])
    return (n * row["top3"] + 60 * base) / (n + 60)


def prior_run(horse, date):
    dated = [r for r in horse.get("past", []) if r.get("date") and date and r["date"] < date
             and r.get("result_status") not in ("void", "unknown") and r.get("chakujun_raw") not in ("取消", "除外")]
    return max(dated, key=lambda r: r["date"], default={})


def read_horse(horse, context, odds_status):
    book = horse.get("sire_book") or {}
    rank = book.get("ninki_used")
    if rank is None and odds_status in ("middle", "result", "yoso"):
        # 古い保存では当時1番人気と照合した証拠は fav または人気別の該当行に残る。
        if book.get("fav") or (book.get("popularity") or {}).get("group") in ("1人気", "1番人気"):
            rank = 1
    rank = number(rank) if odds_status in ("middle", "result", "yoso") else 0
    prev = prior_run(horse, context.get("date"))
    c = dict(surface=context.get("surface"), metres=number(context.get("distance")), venue=context.get("venue"),
             sex=(horse.get("sexage") or "")[:1], rank=rank, gate=number(horse.get("waku")),
             prior_metres=number(prev.get("distance")), prior_surface=prev.get("surface"), weight=number(horse.get("today_weight")))
    matches = []
    for label, excerpt, test in PASSAGES.get(book.get("name"), []):
        if test(c):
            src = next((x for x in book.get("text", []) if excerpt in x.get("body", "")), None)
            if src:
                matches.append(dict(condition=label, section=src.get("title", ""), excerpt=excerpt))
    sex = horse.get("sire_sex") or {}
    best = (sex.get("best") or {}).get("match")
    return dict(sire=book.get("name") or horse.get("sire"), book=bool(book), popularity=book.get("popularity"),
                favorite=distance_comparison(book, True) if rank == 1 else None,
                distance=distance_comparison(book, False), rank=rank, sex_course=best, passages=matches,
                market=(horse.get("market") or {}).get("top3"), source=book.get("source_file"),
                price_source=odds_status)


def dist_text(x):
    if not x:
        return "―"
    value = f"{x['surface']}{x['band']} {x['rate']:.1%}（{x['n']}走）"
    if x["other"] is not None:
        value += f"／他帯 {x['other']:.1%}（{x['other_n']}走）"
    return value


def cell(x):
    return str(x).replace("|", "／").replace("\n", " ")


def joint_text(book, info, ctx):
    j = book.get("joint") or {}
    rank = info.get("rank") or 0
    if rank < 1 or not j.get("band") or j.get("surface") != ctx.get("surface"):
        return "―"
    group = "1番人気" if rank == 1 else "2〜4番人気" if rank <= 4 else "5〜9番人気" if rank <= 9 else "10番人気以下"
    if j.get("group") != group:
        return "―"
    row = j.get("row") or {}
    prefix = f"{group}・{j['surface']}{j['band']}"
    if row.get("n") == 0:
        return prefix + " 0走"
    if not rate_row(row):
        return "―"
    small = "・少数" if number(row["n"]) < 30 else ""
    return f"{prefix} {row['top3']:.1%}（{row['n']}走{small}）"


def effect_text(h):
    e = h.get("md_effect") or {}
    if not e.get("version") or e["version"] != (h.get("form_ai") or {}).get("version"):
        return "―"
    if not all(type(e.get(k)) in (float, int) and math.isfinite(e[k]) for k in
               ("rank_before", "rank_after", "sire_delta", "jockey_delta")):
        return "―"
    return (f"{e['rank_before']}→{e['rank_after']}位"
            f"（産駒 {e['sire_delta']:+.2f}点・騎手 {e['jockey_delta']:+.2f}点）")


def render(d):
    ctx = d["context"]
    title = f"{ctx.get('date','')} {ctx.get('venue','')} {d.get('race_name','')}（{d.get('race_id','')}）"
    if ctx.get("surface") not in ("芝", "ダート"):
        return f"## {title}\n\n平地の資料照合対象外。"
    meta = d.get("odds_meta") or {}
    kind = {"middle":"発売中", "yoso":"予想", "result":"確定"}.get(meta.get("status"), "未確認")
    lines = [f"## {title}", "", f"{ctx.get('surface')}{ctx.get('distance')}m。人気の出典は{kind}オッズ（{meta.get('official_datetime') or '時刻記録なし'}）。",
             "", "| 馬番・馬名 | 父 | 同じ人気帯・路面・距離帯 | 全距離の人気別 | 1番人気・同じ路面の距離比較 | 全人気・同じ路面の距離比較 | MD補正前後 | 本文や性別表で一致する条件 |",
             "|---|---|---|---|---|---|---|---|"]
    for h in d["horses"]:
        if h.get("runner_status", "entered") != "entered":
            continue
        row = read_horse(h, ctx, meta.get("status"))
        pop = row["popularity"]
        pp = f"{pop['group']} {pop['top3']:.1%}（{pop['n']}走）" if row["rank"] and rate_row(pop) else "―"
        notes = [f"{m['condition']}《{m['section']}》「{m['excerpt']}」" for m in row["passages"]]
        if row["sex_course"]:
            notes.append("性別表の最適コース一致 " + str(row["sex_course"]))
        values = [f"{h.get('umaban') or '枠順前'} {h.get('name','')}", row["sire"] or "不明",
                  joint_text(h.get("sire_book") or {}, row, ctx), pp, dist_text(row["favorite"]),
                  dist_text(row["distance"]), effect_text(h), "、".join(notes) or ("―" if row["book"] else "父の資料なし")]
        lines.append("| " + " | ".join(map(cell, values)) + " |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("json", type=Path, nargs="+", help="analyze または ledger/locked のJSON")
    args = parser.parse_args()
    print("# 出走馬と産駒MDの条件照合\n\n率は父の産駒の3着内率です。同条件30走未満には少数と表示します。他帯は同じ表・同じ路面に載った残りの距離帯の走数加重平均で、掲載率の丸めを含みます。人気別の表は参考用です。MD補正前後の点差には他馬の補正による平均との差の変化も含みます。―は該当行なし・不明です。\n")
    for path in args.json:
        data = json.loads(path.read_text(encoding="utf-8"))
        races = [r["analysis"] for r in data["races"] if r.get("analysis")] if "races" in data else [data]
        for d in races:
            if "context" not in d or "horses" not in d:
                parser.error(f"解析JSONを確認してください（{path}）")
            print(render(d), end="\n\n")


if __name__ == "__main__":
    main()
