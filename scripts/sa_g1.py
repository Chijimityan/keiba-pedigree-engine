#!/usr/bin/env python3
"""南米（と中米・カリブ海）のGⅠ馬名鑑（ユーザー提供のExcel）を読み、血統表の祖先と照合する。標準ライブラリのみ。

  python3 scripts/sa_g1.py build "sources/user/received/南米GI馬名鑑_20261024.xlsx"   → data/sa_g1.json

名鑑は1991年以降に南米6か国（アルゼンチン・ブラジル・チリ・ウルグアイ・ペルー・ベネズエラ）で開催された
GⅠの勝ち馬と、南米産馬の国外GⅠ勝ち馬、中米・カリブ海のダービー馬。3代血統・調教国・輸出先・勝ち鞍つき。

照合は欧字名（アクセント・国名の付記・記号を除く）か馬名のカナで行う。同名の別馬がいる
（例：愛国の大種牡馬 Galileo と南米GⅠ馬の GALILEO）ので、血統表に両親が載っている位置では
名鑑の父か母と一致したときだけ採用し、両親が載っていない5代目は南米の国名が付いているときだけ
「両親未確認」として残す。参考表示のみで、主予想・参考評価の点数には使わない。
"""
import datetime
import json
import os
import re
import sys
import unicodedata
import zipfile
from xml.etree import ElementTree as ET

BASE = os.path.expanduser("~/keiba")
OUT = os.path.join(BASE, "data", "sa_g1.json")
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
RID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
# 血統表の国名付記のうち南米以外（これが付いていれば南米GⅠ馬とは別馬）
NOT_SA = {"米", "英", "愛", "仏", "独", "伊", "加", "豪", "新", "香", "日", "UAE", "ア首", "南ア", "西", "瑞", "白", "丹", "諾", "典", "墺", "洪", "捷", "波", "露", "土"}
SA_MARK = {"亜", "伯", "智", "チ", "宇", "秘", "委", "ベ"}
_DB = None


def norm_en(s):
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s).upper()
    return re.sub(r"[^A-Z0-9]", "", s)


def norm_kana(s):
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s*\([^)]*\)\s*$", "", s)
    return re.sub(r"[\s・･]", "", s)


def suffix(s):
    m = re.search(r"\(([^)]*)\)\s*$", unicodedata.normalize("NFKC", s or ""))
    return m.group(1) if m else ""


def _col(ref):
    n = 0
    for ch in re.match(r"([A-Z]+)", ref).group(1):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _sheets(path):
    z = zipfile.ZipFile(path)
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall(NS + "si"):
            shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
    rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
    for s in ET.fromstring(z.read("xl/workbook.xml")).find(NS + "sheets"):
        part = "xl/" + rels[s.get(RID)].lstrip("/").replace("xl/", "")
        rows = []
        for _, el in ET.iterparse(z.open(part)):
            if el.tag != NS + "row":
                continue
            cells = {}
            for c in el.findall(NS + "c"):
                v = c.find(NS + "v")
                if c.get("t") == "s" and v is not None:
                    val = shared[int(v.text)]
                elif c.get("t") == "inlineStr":
                    val = "".join(x.text or "" for x in c.iter(NS + "t"))
                else:
                    val = v.text if v is not None else ""
                cells[_col(c.get("r"))] = val
            if cells:
                rows.append([cells.get(i, "") for i in range(max(cells) + 1)])
            el.clear()
        yield s.get("name"), rows


def _date(v):
    """Excel の通し日付は年月日に。「1987年」のような文字はそのまま。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return (v or "").strip()
    return (datetime.date(1899, 12, 30) + datetime.timedelta(days=int(f))).isoformat()


def build(xlsx):
    horses = {}
    for name, rows in _sheets(xlsx):
        if not rows or rows[0][:2] != ["馬名", "欧字"]:
            continue  # 説明シート
        head = rows[0]
        for r in rows[1:]:
            d = dict(zip(head, r))
            en = (d.get("欧字") or "").strip()
            if not en:
                continue
            key = "%s|%s" % (norm_en(en), _date(d.get("生年月日")))
            h = horses.setdefault(key, {
                "kana": (d.get("馬名") or "").strip(), "en": en, "country": d.get("調教国", ""),
                "birth": _date(d.get("生年月日")), "sex": d.get("性別", ""), "stud": d.get("種牡馬", ""),
                "export": d.get("輸出", ""), "breeder": d.get("生産者", ""),
                "wins": [x.strip() for x in (d.get("主な勝ち鞍") or "").split("\n") if x.strip()],
                "awards": [x.strip() for x in (d.get("受賞歴") or "").split("\n") if x.strip()],
                "rating": d.get("レーティング", ""),
                "sire": {"kana": d.get("父", ""), "en": d.get("父欧字", "")},
                "dam": {"kana": d.get("母", ""), "en": d.get("母欧字", "")},
                "damsire": {"kana": d.get("母父", ""), "en": d.get("母父欧字", "")},
                "inbreeding": d.get("インブリード", ""), "sheets": []})
            h["sheets"].append(name)
    return {"source": os.path.relpath(os.path.abspath(xlsx), BASE), "built_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "note": "ユーザー提供の名鑑。馬名のカナは読みの補助（名鑑の注記）。参考表示のみで点数には使わない。",
            "horses": list(horses.values())}


def db():
    global _DB
    if _DB is None:
        try:
            data = json.load(open(OUT, encoding="utf-8"))
        except (OSError, ValueError):
            data = {"horses": []}
        en, kana = {}, {}
        for h in data["horses"]:
            en.setdefault(norm_en(h["en"]), []).append(h)
            if h.get("kana"):
                kana.setdefault(norm_kana(h["kana"]), []).append(h)
        _DB = {"en": en, "kana": kana, "source": data.get("source")}
    return _DB


def _same(cell, ref):
    if not cell or not ref:
        return False
    name = cell.get("name") or ""
    if re.search(r"[A-Za-z]", name):
        return bool(ref.get("en")) and norm_en(name) == norm_en(ref["en"])
    return bool(ref.get("kana")) and norm_kana(name) == norm_kana(ref["kana"])


def lookup(pedigree):
    """5代血統表から名鑑の馬を探す。戻り値は [{gen, pos, name, kana, en, country, birth, sex, export, wins, confirmed}]。"""
    d = db()
    if not d["en"]:
        return []
    out = []
    for g in range(1, 6):
        cells = pedigree.get("gen%d" % g) or []
        parents = pedigree.get("gen%d" % (g + 1)) or []
        for i, cell in enumerate(cells):
            name = (cell or {}).get("name") or ""
            if not name or suffix(name) in NOT_SA:
                continue
            cands = (d["en"].get(norm_en(name)) if re.search(r"[A-Za-z]", name) else d["kana"].get(norm_kana(name))) or []
            for h in cands:
                sire, dam = (parents[2 * i] if 2 * i < len(parents) else None), (parents[2 * i + 1] if 2 * i + 1 < len(parents) else None)
                if sire or dam:
                    if not (_same(sire, h["sire"]) or _same(dam, h["dam"])):
                        continue  # 両親が違う＝同名の別馬
                    confirmed = True
                elif suffix(name) in SA_MARK:
                    confirmed = False
                else:
                    continue
                out.append({"gen": g, "pos": i, "name": name, "kana": h["kana"], "en": h["en"], "country": h["country"],
                            "birth": h["birth"], "sex": h["sex"], "export": h["export"], "wins": h["wins"][:3],
                            "awards": h["awards"][:2], "confirmed": confirmed})
                break
    return out


def position_label(gen, pos):
    """gen/pos を「母」「父の母」などに。"""
    path = []
    for _ in range(gen):
        path.append("父" if pos % 2 == 0 else "母")
        pos //= 2
    return "の".join(reversed(path)) if gen > 1 else path[0]


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "build":
        data = build(sys.argv[2])
        os.makedirs(os.path.dirname(OUT), exist_ok=True)
        with open(OUT, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=1)
        print("%d頭 → %s" % (len(data["horses"]), OUT))
    else:
        print(__doc__)
