#!/usr/bin/env python3
"""『母系に名を残す名種牡馬』の文字起こしMarkdownを構造化JSONにする。

入力: sources/notes/meishubokuba_p219-223.md
出力: data/stallion_profiles.json
"""
import os, re, json, sys

BASE = os.path.expanduser("~/keiba")
SRC = os.path.join(BASE, "sources", "notes", "種牡馬辞典_p219-224.md")
OUT = os.path.join(BASE, "data", "stallion_profiles.json")

APT = {"距離": {"短": "短距離", "短マ": "短〜マイル", "マ中": "マイル〜中距離",
                "短中": "短〜中距離", "中": "中距離", "中長": "中〜長距離", "万": "万能"},
       "馬場": {"芝": "芝", "ダ": "ダート", "万": "万能", "芝芝": "芝"},
       "性格": {"堅": "堅実", "普": "普通", "狂": "ムラ"},
       "成長力": {"早": "早熟", "普": "普通", "晩": "晩成", "強": "成長力강"}}


def clean(s):
    return re.sub(r"\s+", " ", (s or "")).strip().lstrip("＊*").strip()


def main():
    txt = open(SRC, encoding="utf-8").read()
    body = txt[txt.index("# P.219"):txt.index("## 収録馬一覧")]
    horses, page = [], None
    for blk in re.split(r"\n(?=# P\.\d+|## \d+\. )", body):
        m = re.match(r"# P\.(\d+)", blk)
        if m:
            page = int(m.group(1))
        h = re.match(r"## \d+\.\s*(.+)", blk)
        if not h:
            continue
        title = h.group(1).strip()
        eng = re.search(r"（([A-Za-z][^）]*)）", title)
        name = clean(re.sub(r"（[^）]*）", "", title))
        # 単一行フィールドは DOTALL を使わない（次の行まで飲み込むため）
        def g(pat):
            x = re.search(pat, blk)
            v = clean(x.group(1)) if x else ""
            return "" if v in ("（記載なし）", "（記載なし ※原文に戦績行が存在しない）") else v

        def gs(pat):                       # 複数行OK
            x = re.search(pat, blk, re.S)
            return clean(x.group(1)) if x else ""

        prof = g(r"\*\*プロフィール\*\*：(.+)")
        apt = re.findall(r"\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*(\S+)\s*\|\s*$",
                         blk.split("| 距離 | 馬場 | 性格 | 成長力 |")[-1], re.M) if "| 距離 |" in blk else []
        apt = apt[-1] if apt else ("", "", "", "")
        ped = g(r"\*\*血統\*\*：(.+)")
        sire = re.search(r"父\s*(.+?)\s*／", ped) if ped else None
        dam = re.search(r"母\s*(.+?)（", ped) if ped else None
        damsire = re.search(r"母の父\s*(.+?)\s*／", ped) if ped else None
        horses.append({
            "name": name,
            "name_en": clean(eng.group(1)) if eng else "",
            "page": page,
            "profile": prof,
            "born": (lambda x: int(x.group(1)) if x else None)(re.search(r"(\d{4})年生", prof or "")),
            "line": (lambda x: clean(x.group(1)) if x else "")(re.search(r"●\s*(.+?)\s*$", prof or "")),
            "country": (lambda x: clean(x.group(1)) if x else "日")(re.search(r"／\s*(\S+?)\s*●", prof or "")),
            "died": (lambda x: int(x.group(1)) if x else None)(re.search(r"(\d{2})年死亡", prof or "")),
            "sire": clean(sire.group(1)) if sire else "",
            "dam": clean(dam.group(1)) if dam else "",
            "damsire": clean(damsire.group(1)) if damsire else "",
            "record": g(r"\*\*戦績\*\*：(.+)"),
            "progeny": g(r"\*\*代表産駒\*\*[／、](.+)"),
            "as_bms": g(r"\*\*母の父\*\*[／：](.+)"),
            "comment": gs(r"\*\*解説\*\*\s*\n\s*\n> (.+?)\n"),
            "aptitude": {"距離": apt[0], "馬場": apt[1], "性格": apt[2], "成長力": apt[3]},
        })
    meta = {
        "source_id": "meishubokuba-p219-223",
        "title": "母系に名を残す名種牡馬",
        "pages": "P.219〜224",
        "book": "書籍名不明のムック／事典（要特定）",
        "note": "写真5枚からの文字起こし。適性アイコン(距離/馬場/性格/成長力)は主に産駒の適性を指すと読める。"
                "『母の父』欄はその馬をBMSに持つ活躍馬。解説は産駒の話とBMSの話が混在するので、"
                "ルール化するときは『母の父として』と明記された記述だけを bms ルールにすること。",
        "count": len(horses),
    }
    json.dump({"meta": meta, "stallions": horses}, open(OUT, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    print("%d頭 → %s" % (len(horses), OUT))
    for h in horses:
        print("  %s %-18s %-22s %s/%s/%s/%s  BMS実績:%s" % (
            h["page"], h["name"], h["line"], h["aptitude"]["距離"], h["aptitude"]["馬場"],
            h["aptitude"]["性格"], h["aptitude"]["成長力"], "あり" if h["as_bms"] else "なし"))


if __name__ == "__main__":
    main()
