#!/usr/bin/env python3
"""書籍の種牡馬ランキング（p.250・252〜255、ユーザー提供MD 2026-11-09）を、当日の条件で引く。参考表示だけ。

- 原本：sources/user/2026-11-09-sire-rankings-p250-255.md（ユーザーのMDと同じバイト）。毎回この原本を読む（MDが正）。
- コース別ベスト10：主要4場（東京・中山・阪神・京都）× 芝〜1600／ダート〜1600／ダート1700〜。集計 2021/1/1〜2026/6/30。
- 条件別上位20頭：短距離マイル率・芝率・穴率・晩成率・芝道悪率・ダート道悪率・平坦芝率・芝広いコース率（「率」は勝利数の内訳）。
- **主予想の確率・血統エンジンの点・印には使わない。** 資料のあと（2026/7/4〜11/7 の JRA 公式の結果）で確かめると、
  どの表も人気からの見込みどおりで上乗せは見えなかった（debug/2026-11-09/sire-rankings/REPORT.md、数字は data/sire_rankings_checked.json）。
"""
import functools
import json
import os
import re

BASE = os.path.expanduser("~/keiba")
SOURCE = os.path.join(BASE, "sources", "user", "2026-11-09-sire-rankings-p250-255.md")
CHECKED = os.path.join(BASE, "data", "sire_rankings_checked.json")
MAIN = ("東京", "中山", "阪神", "京都")
FLAT = ("札幌", "函館", "福島", "新潟", "小倉", "京都")      # 平坦芝率：中京を除くローカル＋京都
WET = ("稍重", "重", "不良")
PAGE_OF = {"芝": "p.250", ("ダート", "〜1600"): "p.252", ("ダート", "1700〜"): "p.253"}
# 条件別の表が「その条件」と言っているもの。applies(当日) が True なら今日はその条件。
TABLE_TEXT = {
    "短距離マイル率": "勝ちのうち1600m以下の割合",
    "芝率": "勝ちのうち芝の割合",
    "穴率": "勝ちのうち5番人気以下の割合",
    "晩成率": "勝ちのうち3歳9月以降の割合",
    "芝道悪率": "芝の勝ちのうち稍重・重・不良の割合",
    "ダート道悪率": "ダートの勝ちのうち稍重・重・不良の割合",
    "平坦芝率": "芝の勝ちのうち平坦（中京を除くローカル＋京都）の割合",
    "芝広いコース率": "芝の勝ちのうち広いコース（京都・阪神・新潟の外回り＋東京・中京）の割合",
}


def norm(name):
    return re.sub(r"\s+", "", str(name or "")).replace("（", "(").split("(")[0]


@functools.lru_cache(maxsize=1)
def load():
    """原本MDを読む。返り値は {"course": {(場, 芝ダ, 帯): [行…]}, "ratio": {表: [行…]}, "memo": {見出し: 文}}。"""
    text = open(SOURCE, encoding="utf-8").read()
    course, ratio, memo = {}, {}, {}
    page, sec, cols = "", "", None
    for line in text.splitlines():
        if line.startswith("## "):
            page = line[3:].strip()
        elif line.startswith("### "):
            sec, cols = line[4:].strip(), None
        elif line.startswith("**MEMO**"):
            memo[sec] = line.split("：", 1)[1].strip()
        elif line.startswith("|") and sec:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cols is None:
                cols = cells
                continue
            if set("".join(cells)) <= set("-: "):
                continue
            row = dict(zip(cols, cells))
            if "着別度数" in row:
                m = re.fullmatch(r"(.+)・(芝|ダート)(〜1600|1700〜)", sec)
                if not m:
                    continue
                a = [int(x) for x in re.split(r"[-/]", row["着別度数"])]
                course.setdefault(m.groups(), []).append({
                    "rank": int(row["順位"]), "sire": row["種牡馬"], "record": row["着別度数"],
                    "starts": a[4], "wins": a[0], "win": row["勝率"], "ren": row["連対率"], "fuku": row["複勝率"],
                    "graded": None if row["重賞勝"] in ("—", "-", "") else int(row["重賞勝"])})
            elif "種牡馬名" in row:
                keys = list(row)
                ratio.setdefault(sec.replace("ランキング", ""), []).append({
                    "rank": int(row["順位"]), "sire": row["種牡馬名"], "all": int(row[keys[2]]),
                    "part": int(row[keys[3]]), "rate": row["率"], "cols": keys[2:4]})
    return {"course": course, "ratio": ratio, "memo": memo}


@functools.lru_cache(maxsize=1)
def checked():
    try:
        return json.load(open(CHECKED, encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _surface(s):
    return {"芝": "芝", "ダ": "ダート", "ダート": "ダート"}.get(s or "")


def cell_of(ctx):
    """当日のレースに当たるコース別の表。主要4場の芝1600m以下・ダートだけ（芝1700m以上の表は資料にない）。"""
    venue, surf, dist = (ctx or {}).get("venue"), _surface((ctx or {}).get("surface")), (ctx or {}).get("distance") or 0
    if venue not in MAIN or not surf or not dist:
        return None
    band = "〜1600" if dist <= 1600 else "1700〜"
    key = (venue, surf, band)
    return key if key in load()["course"] else None


def _cell_name(key):
    return "%s・%s%s" % key


def _page(key):
    return PAGE_OF["芝"] if key[1] == "芝" else PAGE_OF[(key[1], key[2])]


def _applies(table, ctx, sexage, date, ninki, course_txt):
    """今日がその表の条件に当たるか。分からなければ None。"""
    surf, dist = _surface(ctx.get("surface")), ctx.get("distance") or 0
    venue, baba = ctx.get("venue"), ctx.get("baba_official") or ctx.get("baba")
    if table == "短距離マイル率":
        return dist <= 1600 if dist else None
    if table == "芝率":
        return surf == "芝" if surf else None
    if table == "穴率":
        return ninki >= 5 if ninki else None
    if table == "晩成率":
        m = re.search(r"(\d+)", sexage or "")
        if not m:
            return None
        age = int(m.group(1))
        return age >= 4 or (age == 3 and str(date or "")[5:7] >= "09")
    if table == "芝道悪率":
        return (surf == "芝" and baba in WET) if (surf and baba) else (False if surf == "ダート" else None)
    if table == "ダート道悪率":
        return (surf == "ダート" and baba in WET) if (surf and baba) else (False if surf == "芝" else None)
    if table == "平坦芝率":
        return surf == "芝" and venue in FLAT if surf else None
    if table == "芝広いコース率":
        if surf != "芝":
            return False if surf else None
        if venue in ("東京", "中京"):
            return True
        if venue in ("京都", "阪神", "新潟"):
            return "外" in (course_txt or "")
        return False
    return None


def lookup(sire, ctx, sexage="", date="", ninki=None, course_txt=""):
    """この馬の父がランキングに載っていれば、当日のコースの順位と条件別の順位を返す。載っていなければ None。"""
    s = norm(sire)
    if not s or (ctx or {}).get("surface") == "障害":
        return None
    data = load()
    out = {"course": None, "elsewhere": [], "ratio": []}
    key = cell_of(ctx)
    for k, rows in data["course"].items():
        r = next((x for x in rows if norm(x["sire"]) == s), None)
        if not r:
            continue
        item = dict(r, cell=_cell_name(k), page=_page(k))
        if k == key:
            out["course"] = item
        else:
            out["elsewhere"].append({"cell": item["cell"], "rank": r["rank"], "win": r["win"]})
    for t, rows in data["ratio"].items():
        r = next((x for x in rows if norm(x["sire"]) == s), None)
        if r:
            out["ratio"].append(dict(r, table=t, means=TABLE_TEXT.get(t, ""),
                                     applies=_applies(t, ctx or {}, sexage, date, ninki, course_txt),
                                     page="p.254" if t in ("短距離マイル率", "芝率", "穴率", "晩成率") else "p.255"))
    if not (out["course"] or out["elsewhere"] or out["ratio"]):
        return None
    out["note"] = "書籍のランキング（参考）。主予想の確率・血統エンジンの点・印には加えていません。"
    return out


def for_race(ctx, horses):
    """当日のコースのベスト10と、出走馬のうちその産駒。horses は [{"umaban","name","sire"}]。"""
    key = cell_of(ctx)
    if not key or (ctx or {}).get("surface") == "障害":
        return None
    data = load()
    rows = []
    for r in data["course"][key]:
        runners = [{"umaban": h.get("umaban"), "name": h.get("name")} for h in horses
                   if norm(h.get("sire")) == norm(r["sire"])]
        rows.append(dict(r, runners=runners))
    chk = checked()
    cell = _cell_name(key)
    return {"cell": cell, "page": _page(key), "rows": rows, "memo": data["memo"].get(cell, ""),
            "period": "2021/1/1〜2026/6/30",
            "checked": (chk.get("course_cells") or {}).get(cell), "checked_all": chk.get("course_all"),
            "checked_period": chk.get("period"),
            "note": "書籍に載った過去の成績です。主予想の確率・血統エンジンの点・印には加えていません。"}


if __name__ == "__main__":
    import sys
    d = load()
    print("コース別 %d表・条件別 %d表・MEMO %d" % (len(d["course"]), len(d["ratio"]), len(d["memo"])))
    if len(sys.argv) > 1:
        print(json.dumps(lookup(sys.argv[1], {"venue": "京都", "surface": "ダ", "distance": 1800, "baba": "良"},
                                "牡4", "2026-11-08", 6, "右"), ensure_ascii=False, indent=1))
