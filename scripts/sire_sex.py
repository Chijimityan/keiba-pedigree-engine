"""産駒資料の「牡馬・牝馬」の書き分けを、その馬の性別と今日のコースで引く（2026-10-31 追加）。

ユーザー「MD産駒別成績牡馬や牝馬で得意なコースとか書いてあると思うから忘れないで」。
取り込み済みの資料（data/stallions/*.json）にある次の3つを、その馬の性別で選ぶ。資料・取り込みの処理は変えない。
  - 最適コース：簡易版の表「最適コース」（牡・牝それぞれ1〜2コース、26頭）。今日の競馬場・芝ダ・距離が同じなら該当。
    資料に（内）（外）が付くコースは、出馬表の内外も同じときだけ該当（出馬表に「外」がなければ内回り）。
  - 牡牝別の表：新種牡馬の右ページ（4頭）の距離別・クラス別のうち、その性別の行。少頭数なので参考。
  - 本文の記述：本文・要点・図の見出しのうち、その性別（牡馬・牝馬）に触れた文。牝馬限定重賞の名前
    （阪神牝馬Sなど）・三冠牝馬・繁殖牝馬・種牡馬・牝系は数えない。原文についての注記の節は読まない。
セン馬は牡として引く（資料に去勢馬の区分がない）。資料の数字を新しい点数に置き換えない（最適コースには率の印字がない）。
"""
import re

import stallionbook as sb

SEX = {"牡": "牡", "セ": "牡", "騸": "牡", "牝": "牝"}
WORD = {"牡": "牡馬", "牝": "牝馬"}
SURF = {"芝": "芝", "ダート": "ダ", "ダ": "ダ"}
COURSE = re.compile(r"(札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)(芝|ダ)(\d{3,4})(?:[（(](内|外)[）)])?")
# 性別の話ではない「牡馬・牝馬」を消してから探す。「牝馬と相性」「牝馬との配合」は配合相手（繁殖牝馬）の話
NOT_SEX = re.compile(r"(阪神|府中|中山|京都|福島|小倉|愛知|東京|新潟|中京)?牝馬(S|ステークス)|三冠牝馬|二冠牝馬|"
                     r"牝馬三冠|牝馬二冠|輸入牝馬|繁殖牝馬|名牝|種牡馬|牝系|牝馬との?(?:相性|配合)")
# 父自身・個々の産駒・血統の節は「産駒の牡馬・牝馬の傾向」ではないので読まない
SKIP_SECTIONS = ("原文についての注記", "受領MDの注記", "代表産駒", "特注馬", "現役時代", "血統背景", "血統表", "クロス",
                 "種付け", "基本情報")


def sex_of(sexage):
    return SEX.get((sexage or "")[:1])


def inout_of(course_text):
    """出馬表の「芝1800m 右 外 B」から内外。外と書いていなければ内回り扱い。"""
    t = course_text or ""
    return "外" if re.search(r"(^|[\s(（/])外", t) else "内"


def match_course(text, venue, surface, distance, inout):
    m = COURSE.fullmatch(re.sub(r"\s+", "", text or ""))
    if not m or not venue or not distance:
        return False
    v, s, d, q = m.groups()
    return v == venue and s == SURF.get(surface) and int(d) == int(distance) and (q is None or q == inout)


def notes_of(md, sex):
    """本文のうち、その性別に触れた文（原文のまま、重複なし、出てきた順）。"""
    out, section, word = [], "", WORD[sex]
    for line in (md or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            section = s.lstrip("#").strip()
            if word in NOT_SEX.sub("", section):
                out.append({"section": section, "text": section})
            continue
        if not s or s.startswith("|") or any(k in section for k in SKIP_SECTIONS):
            continue
        s = re.sub(r"^[>\-*・\s]+", "", s).replace("**", "")
        for sent in re.split(r"(?<=。)", s):
            sent = sent.strip()
            if sent and word in NOT_SEX.sub("", sent):
                out.append({"section": section, "text": sent})
    seen, uniq = set(), []
    for x in out:
        if x["text"] not in seen:
            seen.add(x["text"]); uniq.append(x)
    # 見出しと本文の書き出しが同じ文（「牡馬はダ1800、牝馬はダ1700」と「牡馬はダ1800、牝馬はダ1700がいい…」）は長い方だけ
    return [x for x in uniq if not any(x is not y and x["text"] in y["text"] for y in uniq)]


def _row(rows, sex, pick):
    key = {"牡": "male", "牝": "female"}[sex]
    for r in rows or []:
        if pick(r["label"]):
            return {"label": r["label"], "own": r[key], "other": r[{"male": "female", "female": "male"}[key]]}
    return None


def lookup(sire, sexage, venue=None, surface=None, distance=None, course_text=None, cls=None):
    """その馬の性別で引いた資料の書き分け。資料がない・性別が分からないときは None。"""
    sex = sex_of(sexage)
    d = sb.db().get(sb.norm(sire or ""))
    if not d or not sex:
        return None
    other = "牝" if sex == "牡" else "牡"
    inout = inout_of(course_text)
    out = {"sire": d["name"], "sex": sex, "gelding": (sexage or "")[:1] in ("セ", "騸"), "best": None, "rows": None,
           "notes": notes_of(d.get("source_markdown"), sex)}
    best = d.get("best_courses") or {}
    if best.get(sex) or best.get(other):
        mine = best.get(sex) or []
        out["best"] = {"courses": mine, "other_courses": best.get(other) or [],
                       "match": next((c for c in mine if match_course(c, venue, surface, distance, inout)), None),
                       "other_match": next((c for c in best.get(other) or []
                                            if match_course(c, venue, surface, distance, inout)), None)}
    if d.get("distance_by_sex") or d.get("class_by_sex"):
        rows = {}
        if surface == "芝" and distance:
            rows["distance"] = _row(d.get("distance_by_sex"), sex, lambda lab: lab.replace("～", "〜") != "ダート" and
                                    sb._band_match(lab.replace("～", "〜").replace("芝", ""), int(distance)))
        elif surface == "ダート":
            rows["distance"] = _row(d.get("distance_by_sex"), sex, lambda lab: lab == "ダート")
        if cls:
            want = sb.norm(cls).replace("クラス", "")
            rows["class"] = _row(d.get("class_by_sex"), sex, lambda lab: sb.norm(lab).replace("クラス", "") == want)
        out["rows"] = {k: v for k, v in rows.items() if v} or None
    if not (out["best"] or out["rows"] or out["notes"]):
        return None
    return out


def tiebreak_flag(info):
    """Claudeの予想で迷ったときの並べ替えに使う：その性別の最適コースに今日が当たるか（1/0）。"""
    return 1 if info and (info.get("best") or {}).get("match") else 0
