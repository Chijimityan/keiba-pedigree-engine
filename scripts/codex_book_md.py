#!/usr/bin/env python3
"""Codexが写真から書き起こした「<種牡馬>_詳細Markdown.md」を、取り込み用の産駒資料MDの形に並べ替える。

  python3 scripts/codex_book_md.py <詳細Markdown.md> <種牡馬名> <ページ表記> <受領MDの保存先> [--note 項目=注記 ...]

数値・本文は変えない。変えるのは見出しの階層、競馬場別の表の向き（1行に芝とダ）、クラス名の表記
（GⅢ→GIII）、ダッシュ（―→—）、太字の図注を引用行にすること、得意/不得意重賞を1つの表にすることだけ。
出力は標準出力。取り込みは import_stallion_book.py、検算は debug/2026-10-23/check_book.py で行う。
"""
import hashlib
import re
import sys


def sections(md):
    """見出し（##〜####）ごとに (階層, 題, 本文) を返す。"""
    out, cur = [], None
    for line in md.split("\n"):
        m = re.match(r"^(#{2,4})\s+(.*)$", line)
        if m:
            cur = [len(m.group(1)), m.group(2).strip(), []]
            out.append(cur)
        elif cur is not None:
            cur[2].append(line)
    return [(lv, t, "\n".join(b)) for lv, t, b in out]


def find(secs, pattern, level=None):
    for lv, t, b in secs:
        if re.search(pattern, t) and (level is None or lv == level):
            return b
    return ""


def table_rows(body):
    rows = []
    for line in body.split("\n"):
        s = line.strip()
        if not s.startswith("|") or re.fullmatch(r"\|[\s:|-]+\|?", s):
            continue
        rows.append([c.strip() for c in s.strip("|").split("|")])
    return rows[1:] if rows else []


def caption(body):
    """表の下などにある太字の図注（最初の1つ）。「原資料の図注：」は外す。"""
    for line in body.split("\n"):
        m = re.fullmatch(r"\s*(?:-\s*)?\*\*(.+?)\*\*\s*", line)
        if m and not re.match(r"(表題|縦軸|横軸)", m.group(1)):
            return re.sub(r"^原資料の図注[:：]\s*", "", m.group(1)).rstrip("。")
    return ""


def paras(body):
    """表・太字だけの行・注記（※）を除いた本文の段落。"""
    out = []
    for line in body.split("\n"):
        s = line.strip()
        if not s or s.startswith("|") or s.startswith("※") or re.fullmatch(r"\*\*.+\*\*", s):
            continue
        out.append(s)
    return out


def dash(s):
    return s.replace("―", "—").replace("～", "〜")


def grade(s):
    return s.replace("GⅢ", "GIII").replace("GⅡ", "GII").replace("GⅠ", "GI")


def point_bullets(body):
    """勝利へのポイントの太字行 → 「- ラベル：**値**」。"""
    out = []
    for line in body.split("\n"):
        m = re.fullmatch(r"\s*\*\*(.+?)\*\*\s*", line)
        if not m:
            continue
        s = m.group(1)
        parts = re.split(r"、(?=[^、]*／)", s) if s.count("／") > 1 else [s]
        for p in parts:
            if "【" in p:
                i = p.index("【")
                out.append("- %s：**%s**" % (p[:i].rstrip("／ "), p[i:]))
            elif "［" in p:
                i = p.index("［")
                out.append("- %s：**【%s】**" % (p[:i].rstrip("／ "), p[i + 1:].rstrip("］")))
            elif "／" in p:
                a, b = p.split("／", 1)
                out.append("- %s：**%s**" % (a, b))
            else:
                out.append("- **%s**" % p)
    return out


def main():
    src, name, pages, received = sys.argv[1:5]
    notes = [a.split("=", 1) for a in sys.argv[5:] if "=" in a]
    raw = open(src, "rb").read()
    md = raw.decode("utf-8")
    secs = sections(md)
    L = []
    en = re.search(r"^#\s+\S+（(.+?)）", md, re.M)
    L += ["# %s産駒傾向" % name, "",
          "> 種牡馬データ本「%s（%s）」のページ（%s）を写真（PDF）から書き起こした提供MD（Codex作成）を、取り込み用に他の2026年版と同じ見出し・表の形へ並べ替えたもの（`scripts/codex_book_md.py`）。" % (name, en.group(1) if en else "", pages),
          ">",
          "> - 提供MDの原本は `%s`（同一バイト、SHA256 %s）。数値・本文は原本のまま。変えたのは見出しの階層、表の向き（競馬場別を1行に芝とダ）、クラス名の表記（GⅢ→GIII）、太字の図注を引用行にしたことだけ" % (received, hashlib.sha256(raw).hexdigest()),
          "> - 着度数は「1着-2着-3着-着外」",
          "> - 集計期間は写真の範囲に記載なし（関係者コメントの時点は原本の資料概要を参照）",
          "> - グラフ（距離別芝／ダート別勝ち鞍・競馬場別の棒の長さ・コース特徴別・年齢季節別）は実数の印字がなく、提供MDも数値化していない", ""]
    chara = " ".join(paras(find(secs, r"^種牡馬キャラ$")))
    L += ["## 種牡馬キャラ", "", chara, ""]
    # 勝利へのポイント：太字行 → 箇条書き、続く段落、####の小見出し
    i = next(k for k, (lv, t, b) in enumerate(secs) if re.match(r"^勝利へのポイント", t))
    L += ["## 勝利へのポイント", ""] + point_bullets(secs[i][2]) + [""]
    for p in paras(secs[i][2]):
        L += [p, ""]
    for lv, t, b in secs[i + 1:]:
        if lv < 4:
            break
        L += ["### %s" % t, ""]
        for p in paras(b):
            L += [p, ""]
    # プロフィール
    L += ["## プロフィール（%s）" % pages.split("・")[0], ""]
    point = [re.sub(r"^\d+\.\s*", "", re.sub(r"\*\*", "", x)).strip() for x in find(secs, r"^POINT$").split("\n") if re.match(r"^\d+\.", x.strip())]
    L += ["### POINT", ""] + ["- %s" % x for x in point] + [""]
    for title in ("血統背景", "代表産駒", "産駒解説"):
        L += ["### %s" % title, ""]
        for p in paras(find(secs, "^%s$" % title)):
            L += [p, ""]
    quote = [re.sub(r"^>\s?", "", x).strip() for x in find(secs, r"^関係者コメント$").split("\n") if x.strip().startswith(">")]
    L += ["### 関係者コメント", "", "".join(q for q in quote if q), ""]
    special = []
    for x in find(secs, r"^特注馬$").split("\n"):
        m = re.match(r"^\s*\*\*(.+?)／\*\*\s*(.*)$", x)
        if m:
            special.append("- %s／%s" % (m.group(1).strip(), m.group(2).strip()))
    L += ["### 特注馬", ""] + special + [""]
    ped = find(secs, r"^血統表$")
    L += ["### 血統表", ""] + [x for x in ped.split("\n") if x.strip().startswith("|")] + [""]
    cross = re.search(r"\*\*(クロス[:：].+?)\*\*", ped)
    if cross:
        L += [cross.group(1).replace(":", "："), ""]
    L += ["### 種付け", ""] + [x for x in find(secs, r"^種付け年度表$").split("\n") if x.strip().startswith("|")] + [""]
    # データ
    L += ["## データ", ""]
    venue = find(secs, r"^競馬場別成績$")
    wide = {}
    for r in table_rows(venue):
        wide.setdefault(r[0], {})[r[1]] = (r[2], r[3])
    L += ["### 競馬場別成績", "", "> %s" % caption(venue), "",
          "| 競馬場 | 芝 勝率 | 芝 複勝率 | ダ 勝率 | ダ 複勝率 |", "|---|---:|---:|---:|---:|"]
    for v, d in wide.items():
        t, g = d.get("芝", ("—", "—")), d.get("ダ", ("—", "—"))
        L.append("| %s | %s | %s | %s | %s |" % (v, t[0], t[1], g[0], g[1]))
    L += ["", "※原本は横棒グラフと右側の勝率・複勝率。棒の実数（走数）は印字なし。", ""]
    course = find(secs, r"^コース特徴別")
    L += ["### コース特徴別勝ち鞍グラフ", "", "> %s" % caption(course), "", "※レーダーチャート。各軸の実数は印字なしで、数値化していない。", ""]
    for title, head, key in (("勝利数上位コース", "| 順位 | コース | 着度数 | 勝率 | 複勝率 |", r"^勝利数上位コース$"),
                             ("距離別成績", "| 馬場 | 距離 | 着度数 | 勝率 | 複勝率 |", r"^距離別成績$"),
                             ("1番人気 距離別成績", "| 馬場 | 距離 | 着度数 | 勝率 | 複勝率 |", r"^1番人気\s*距離別成績$"),
                             ("馬場状態別成績", "| 馬場 | 状態 | 着度数 | 勝率 | 複勝率 |", r"^馬場状態別成績$")):
        body = find(secs, key)
        L += ["### %s" % title, "", "> %s" % caption(body), "", head, "|---|---|---|---:|---:|"]
        L += ["| %s |" % " | ".join(dash(c) for c in r) for r in table_rows(body)] + [""]
    cls = find(secs, r"^クラス別成績$")
    L += ["### クラス別成績", "", "> %s" % caption(cls), "", "| クラス | 芝 着度数 | 芝 勝率 | ダ 着度数 | ダ 勝率 |", "|---|---|---:|---|---:|"]
    L += ["| %s |" % " | ".join(grade(dash(c)) for c in r) for r in table_rows(cls)] + [""]
    cond = find(secs, r"^条件別")
    L += ["### 条件別勝利割合", "", "> %s" % caption(cond), "", "| 項目 | 割合 |", "|---|---:|"]
    for r in table_rows(cond):
        for k in range(0, len(r) - 1, 2):
            if r[k]:
                L.append("| %s | %s |" % (r[k], dash(r[k + 1])))
    L += [""]
    good, bad = table_rows(find(secs, r"^得意重賞$", 4)), table_rows(find(secs, r"^不得意重賞$", 4))
    races = find(secs, r"^得意重賞・不得意重賞$")
    L += ["### 得意重賞・不得意重賞", "", "> %s" % caption(races + "\n" + find(secs, r"^不得意重賞$", 4)), "",
          "| 得意重賞 | 着度数 | 不得意重賞 | 着度数 |", "|---|---|---|---|"]
    for k in range(max(len(good), len(bad))):
        g = good[k] if k < len(good) else ["", ""]
        b = bad[k] if k < len(bad) else ["", ""]
        L.append("| %s | %s | %s | %s |" % (g[0], dash(g[1]), b[0], dash(b[1])))
    jockey = find(secs, r"^騎手ベスト5$")
    L += ["", "### 騎手ベスト5", "", "> %s" % caption(jockey), "", "| 順位 | 騎手 | 着度数 | 勝率 | 複勝率 |", "|---|---|---|---:|---:|"]
    L += ["| %s |" % " | ".join(r) for r in table_rows(jockey)] + [""]
    age = find(secs, r"^年齢・季節")
    L += ["### 年齢・季節別勝ち鞍グラフ", "", "> %s" % caption(age), "",
          "※折れ線グラフ。各点の数値ラベルはなく、数値化していない。「春」＝3、4、5月。「夏」＝6、7、8月。「秋」＝9、10、11月。「冬」＝12、1、2月。高齢＝5歳12月以降。", ""]
    L += ["## 原文についての注記", "", "| 項目 | 注記 |", "|---|---|"]
    for k, v in notes:
        L.append("| %s | %s |" % (k, v))
    L.append("| グラフ | 距離別芝／ダート別勝ち鞍・競馬場別の棒・コース特徴別・年齢季節別は実数の印字がなく、数値化していない |")
    L.append("| 条件別勝利割合 | 計算式・母数はこの欄に記載なし。名称と数値をそのまま転記 |")
    # ひとことが無い節は引用行を出さない（空の引用は次の行をひとことと読まれる）
    out = []
    for k, line in enumerate(L):
        if line == "> " and (k + 1 >= len(L) or L[k + 1] == ""):
            if out and out[-1] == "":
                continue
            continue
        out.append(line)
    print("\n".join(out))


if __name__ == "__main__":
    main()
