#!/usr/bin/env python3
"""種牡馬ごとの「完全データ」md を構造化して data/stallions/ に保存する。

  python3 scripts/import_stallion_book.py sources/stallions/ロードカナロア.md
  python3 scripts/import_stallion_book.py --all

同名の .audit.json があれば原本バイトの source_sha256 を照合し、
監査で確認した missing / warnings（文字列配列）を追加する。原本は変更しない。

MDの最初の「## 追記：」から後（資料のあとの出走結果など、原文外の追記。scripts/book_recent.py が書く）は
誌面と分ける：表・本文・注意の読み取りと source_markdown・監査のハッシュは追記の前までで行い、
追記は addenda_markdown にそのまま入れる（点・印には使わない、画面の表示だけ）。
例外は「## 追記：通算」の節（scripts/book_site.py が書く。新種牡馬の牡牝別の右ページだけ）：誌面の表と netkeiba で
数え直した数が全セル一致したうえで、誌面＋資料のあとを足した表。距離別・クラス別・人気別・枠順はこの表で読み、
誌面の表の読み取りは book_only に残す（2026-11-02、ユーザー「この二つのMDの精度あげて」）。
「## 追記：検算済み集計」は期間・JRA平地の対象・表間の着度数を検査した更新表。
元の本文・監査は保ち、更新した数値表と scoring_period を別に持つ。他の父の比較母集団は book_only で固定する。

想定する見出し（無い節は飛ばす）:
  ## 競馬場別成績 / ## 距離別成績 / ## 馬場状態別成績 / ## 1番人気距離別成績
  ## クラス別成績 / ## 勝利数上位コース / ## 得意重賞 / ## 不得意重賞
  ## 血統別騎手ベスト5… / ## 条件別勝利割合 / # 勝利へのポイント

**この手の本は「印字値＝切り捨て」があるので、着度数から再計算した値を正とする。**
"""
import os, re, sys, json, glob, hashlib, datetime

BASE = os.path.expanduser("~/keiba")
SRC = os.path.join(BASE, "sources", "stallions")
DST = os.path.join(BASE, "data", "stallions")


def rows_of(section):
    """markdown表の行を [セル,...] のリストで返す（ヘッダ・区切り行を除く）"""
    out = []
    for ln in section.split("\n"):
        ln = ln.strip()
        if not ln.startswith("|") or set(ln) <= set("|-: "):
            continue
        cells = [c.strip() for c in ln.strip("|").split("|")]
        out.append(cells)
    return out[1:] if out else []


def sec(md, title):
    m = re.search(r"^#{1,3}\s*%s.*?$(.*?)(?=^#{1,3}\s|\Z)" % re.escape(title), md, re.S | re.M)
    return m.group(1) if m else ""


def band(s):
    """距離ラベルから「〜1200」「1400」「2500〜」だけを取り出す。

    原文に `〜1900,（原文ママ）` のような注記付きの行があり、そのまま入れると
    距離の帯照合（_band_match）に一切引っかからなくなる。1031走ぶんの
    ダ中距離が丸ごと死ぬので、ラベルは必ず正規化してから持つ。
    """
    m = re.match(r"\s*(〜?\d+〜?)", (s or "").replace("～", "〜"))
    return m.group(1) if m else (s or "").strip()


def parse_counts(s):
    """`44-28-24／340` または `72-63-43-395` を (1着,2着,3着,総数) に

    **未取得・桁欠落は None を返す。** 写真に写っていない値を推測で埋めない
    （送られてくる md に「未取得」「?1-49-…（先頭桁欠落）」のような印がある）。
    """
    s = (s or "").replace("／", "/").replace(",", "").strip()
    if not s or "未取得" in s or "?" in s or "？" in s or "—" in s:
        return None
    m = re.match(r"(\d+)-(\d+)-(\d+)-(\d+)\s*/\s*(\d+)", s)
    if m:
        a, b, c, d, n = (int(x) for x in m.groups())
        return a, b, c, n
    m = re.match(r"(\d+)-(\d+)-(\d+)\s*/\s*(\d+)", s)
    if m:
        a, b, c, n = (int(x) for x in m.groups())
        return a, b, c, n
    m = re.match(r"(\d+)-(\d+)-(\d+)-(\d+)$", s)
    if m:
        a, b, c, d = (int(x) for x in m.groups())
        return a, b, c, a + b + c + d
    return None


def implausible(cnt):
    """**誤植の疑いがある着度数か。** 写真起こしなので数字の写し間違いが混じる。
    30走以上で複勝率7割超は競走馬の集計として現実的でないので、率は採らない
    （例：中京芝1600「14-13-52／85」＝複勝92.9%。3着だけ突出しており原文の誤植）。
    """
    if not cnt:
        return False
    a, b, c, n = cnt
    if n >= 30 and (a + b + c) / n > 0.70:
        return True
    # 3着数が1着+2着の3倍超も写し間違いを疑う
    if n >= 30 and c > (a + b) * 3:
        return True
    return False


def rate(cnt):
    if not cnt or cnt[3] == 0:
        return None, None
    a, b, c, n = cnt
    return round(a / n, 4), round((a + b + c) / n, 4)


def pct(s):
    if not s or "未取得" in s:
        return None
    m = re.search(r"([\d.]+)\s*%", s)
    return round(float(m.group(1)) / 100, 4) if m else None


def header_of(section):
    """表の見出し行のセル。列の位置を見出しの名前で引くために使う。"""
    for ln in section.split("\n"):
        ln = ln.strip()
        if ln.startswith("|") and not set(ln) <= set("|-: "):
            return [c.strip() for c in ln.strip("|").split("|")]
    return []


def _wet_or_band(label):
    """簡易版の「芝17〜20」「ダ20〜」「芝道悪」→ (路面, 距離帯 or None)。数字は百メートル単位の省略表記。"""
    m = re.fullmatch(r"(芝|ダ)(道悪|(\d+)〜(\d*))", re.sub(r"\s+", "", label.replace("～", "〜")))
    if not m:
        return None, None
    surface = {"芝": "芝", "ダ": "ダート"}[m[1]]
    if m[2] == "道悪":
        return surface, None
    return surface, "%d〜%s" % (int(m[3]) * 100, int(m[4]) * 100 if m[4] else "")


def parse_compact(md, d):
    """1ページの簡易版（最適コース・距離別・道悪・人気別回収率・コース別成績）。

    率の印字がないので、率はすべて着度数から計算する。「ローカル」「道悪」は資料に定義がないため、
    個別の競馬場・馬場状態の成績として扱わず別の表に持つ（参考表示のみ、採点に使わない）。
    """
    dist, wet = [], []
    for r in rows_of(sec(md, "距離別・道悪")):
        for li, ci in ((0, 1), (2, 3)):
            if len(r) <= ci:
                continue
            surface, rng = _wet_or_band(r[li])
            cnt = parse_counts(r[ci])
            if not surface or not cnt or cnt[3] == 0:
                continue
            w, t3 = rate(cnt)
            row = {"surface": surface, "n": cnt[3], "win": w, "top3": t3}
            if rng:
                dist.append(dict(row, band=rng))
            else:
                wet.append(dict(row, state="道悪"))
    if dist:
        d["distance"] = dist
    if wet:
        d["baba_wet"] = wet
    ven, group = {}, []
    for r in rows_of(sec(md, "コース別成績")):
        for surface, ci in (("芝", 1), ("ダート", 2)):
            cnt = parse_counts(r[ci]) if len(r) > ci else None
            if not cnt or cnt[3] == 0:
                continue
            w, t3 = rate(cnt)
            if r[0] in ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"):
                ven.setdefault(r[0], {})[surface] = {"win": w, "top3": t3, "n": cnt[3]}
            else:
                group.append({"venue": r[0], "surface": surface, "n": cnt[3], "win": w, "top3": t3})
    if ven:
        d["venue"] = ven
    if group:
        d["venue_group"] = group
    pop = []
    for r in rows_of(sec(md, "人気別回収率")):
        cnt = parse_counts(r[3]) if len(r) > 3 else None
        if cnt:
            w, t3 = rate(cnt)
            pop.append({"group": r[0], "n": cnt[3], "win": w, "top3": t3,
                        "roi_win": pct(r[1]), "roi_place": pct(r[2])})
    if pop:
        d["popularity"] = pop
    best = {r[0]: [x.strip() for x in r[1].split("、") if x.strip()] for r in rows_of(sec(md, "最適コース")) if len(r) > 1}
    if best:
        d["best_courses"] = best
    cond = {r[0]: pct(r[1]) for r in rows_of(sec(md, "条件別勝利割合")) if len(r) > 1 and pct(r[1]) is not None}
    if cond:
        d["conditions"] = cond
    start = re.search(r"^##\s*勝利へのポイント.*$", md, re.M)
    pt = md[start.end():].split("\n## ")[0] if start else ""
    for m in re.finditer(r"^\s*-\s*(.+?)：\*\*(.+?)\*\*", pt, re.M):
        d["notes"].append("%s：%s" % (m.group(1).strip(), m.group(2).strip()))
    lead = re.sub(r"\s+", " ", re.sub(r"^\s*-.*$", "", pt, flags=re.M)).strip()
    if lead:
        d["text"].append({"title": "勝利へのポイント", "body": lead})
    prof = re.search(r"^##\s*プロフィール.*?$(.*?)(?=^##\s|\Z)", md, re.S | re.M)
    if prof:
        for m in re.finditer(r"^###\s*(.+?)\s*\n(.*?)(?=^###\s|\Z)", prof.group(1), re.S | re.M):
            title, body = m.group(1).strip(), m.group(2)
            if "|" in body:
                continue
            if title == "POINT":
                d["notes"].extend(re.sub(r"^\s*-\s*", "", x).strip() for x in body.split("\n") if x.strip().startswith("-"))
                continue
            body = re.sub(r"\s+", " ", re.sub(r"^\s*[-*]\s*", "", body, flags=re.M)).strip()
            if body:
                d["text"].append({"title": "プロフィール：" + title, "body": body})
    period = re.search(r"集計期間[^\n]*", md)
    if period:
        d["period_note"] = period.group(0).strip()
    d["layout"] = "compact"
    for r in rows_of(sec(md, "原文についての注記")):
        if len(r) >= 2 and r[1]:
            d.setdefault("warnings", []).append("%s: %s" % (r[0], re.sub(r"\*\*", "", r[1]).strip()))
    # 公開出走から作った簡易形式の資料には、別の節に詳細表が載る。未取得の項目はその資料の監査に従う。
    header = "\n".join(md.splitlines()[:8])
    if "derived = true" not in header:
        d["missing"] = ["見開き版にある競馬場別（全場）・馬場状態別・クラス別・1番人気距離別・勝利数上位コース・騎手の表（1ページの簡易版のため掲載なし）"]
    return d


def parse_sex_split(md, d):
    """新種牡馬の右ページ。牡牝列を路面列と取り違えない。

    芝の距離行だけを着度数合算して既存形式へ渡す。路面別でないクラス、
    全距離一括のダート、分母のない枠順連対数は参照表に分離する。
    """
    # 人気・最適コース・本文・プロフィールは簡易版と共通の見出し。
    parse_compact(md, d)
    d["layout"] = "sex_split_right_page"
    d["missing"] = ["左ページのプロフィール（右ページのみ受領）",
                    "競馬場別・馬場状態別・路面別クラス・ダート距離別・騎手成績",
                    "枠順別の出走数（連対数だけ掲載）", "全表共通の集計起点・締切"]

    def stats(cnt):
        if cnt is None:
            return {"n": None, "win": None, "top3": None}
        a, b, c, n = cnt
        w, t3 = rate(cnt)
        return {"counts": [a, b, c, n - a - b - c], "n": n, "win": w, "top3": t3}

    def sex_rows(title):
        body = sec(md, title)
        head = header_of(body)
        if not all(x in head for x in ("牡馬", "牝馬")):
            raise ValueError("%s: 牡馬・牝馬の列が必要です" % title)
        mi, fi = head.index("牡馬"), head.index("牝馬")
        out = []
        for r in rows_of(body):
            if len(r) <= max(mi, fi):
                raise ValueError("%s: 列数不足 %r" % (title, r))
            male, female = parse_counts(r[mi]), parse_counts(r[fi])
            total = tuple(a + b for a, b in zip(male, female)) if male and female else None
            out.append({"label": r[0], "male": stats(male), "female": stats(female),
                        "combined": stats(total), "source_counts": {"牡馬": r[mi], "牝馬": r[fi]}})
        return out

    distance = sex_rows("距離別成績")
    d["distance_by_sex"] = distance
    bands = {"〜芝1200": "〜1200", "芝1400": "1400", "〜芝1600": "〜1600", "芝1800〜": "1800〜"}
    d["distance"] = []
    for row in distance:
        label = row["label"].replace("～", "〜")
        if label == "ダート":
            continue  # 距離の情報がない。父の距離別統計の代用にしない。
        if label not in bands:
            raise ValueError("未対応の牡牝別距離ラベル: %s" % label)
        d["distance"].append(dict(row["combined"], surface="芝", band=bands[label],
                                 source_label=row["label"], source_counts=row["source_counts"],
                                 derivation="牡馬・牝馬の着度数を合算"))
    d["surface_totals"] = []
    for surface, rows in (("芝", [r for r in distance if r["label"] != "ダート"]),
                          ("ダート", [r for r in distance if r["label"] == "ダート"])):
        counts = [r["combined"].get("counts") for r in rows]
        if counts and all(c is not None for c in counts):
            a, b, c, other = (sum(col) for col in zip(*counts))
            d["surface_totals"].append(dict(stats((a, b, c, a + b + c + other)),
                                            surface=surface, reference_only=True))
    d["class_by_sex"] = sex_rows("クラス別成績")
    frame = []
    for r in rows_of(sec(md, "枠順別連対数")):
        m = re.fullmatch(r"(\d+)回", r[1]) if len(r) > 1 else None
        frame.append({"frame": r[0], "quinella_count": int(m[1]) if m else None,
                      "source_count": r[1] if len(r) > 1 else None, "n": None, "rate": None})
    d["frame_quinella_counts"] = frame
    d.setdefault("warnings", []).extend([
        "牡牝別クラスは芝・ダート内訳なし。枠順は出走分母なし。いずれも参照表示のみ",
        "ダートは全距離一括のため距離別採点に使わない",
        "芝の距離表は掲載順の最初の適合行を使用。未掲載の距離下限・区分を補間しない"])
    return d


ADDENDUM = "\n## 追記："


def split_addenda(md):
    """(誌面の部分, 追記の部分)。追記は最初の「## 追記：」の行から後。"""
    i = md.find(ADDENDUM)
    return (md, "") if i < 0 else (md[:i], md[i + 1:])


TOTAL = "## 追記：通算"
HISTORICAL_TOTAL = "## 追記：旧通算（参考）"
SCORED_BY_TOTAL = ("distance_by_sex", "distance", "surface_totals", "class_by_sex", "popularity", "frame_quinella_counts")
VERIFIED = "## 追記：検算済み集計"
VERIFIED_KEYS = ("venue", "distance", "baba", "fav_distance", "class", "top_courses", "jockey_all", "conditions", "popularity")


def _verified_snapshot(block, name):
    """期間・対象・走数と表の総数がそろった更新集計だけ読む。元資料は保持する。

    汎用の表示用追記や従来の牡牝別「通算」と混ぜない。競馬場も印字率でなく着度数から計算する。
    """
    period = re.search(r"^> 集計期間: (\d{4}-\d{2}-\d{2})〜(\d{4}-\d{2}-\d{2})$", block, re.M)
    total = re.search(r"^> 集計走数: (\d+)$", block, re.M)
    if not period or not total or not re.search(r"^> 対象: JRA平地（父・芝ダート）$", block, re.M):
        raise ValueError(name + ": 検算済み集計の期間・対象・走数が必要")
    start, end = map(datetime.date.fromisoformat, period.groups())
    if start > end:
        raise ValueError(name + ": 集計期間が逆順")
    n = int(total[1])
    if not n:
        raise ValueError(name + ": 出走のない更新集計")
    expected = {}
    for title in ("距離別成績", "馬場状態別成績", "クラス別成績", "競馬場別の着度数（参照）"):
        sums = {"芝": [0, 0, 0, 0], "ダ": [0, 0, 0, 0]}
        seen = set()
        for row in rows_of(sec(block, title)):
            if len(row) < (5 if title == "クラス別成績" else 3):
                raise ValueError(name + ": 更新集計の列不足: " + title)
            pairs = ((row[0], row[1], row[2]),) if title in ("距離別成績", "馬場状態別成績") else tuple((s, row[0], row[i]) for s, i in (("芝", 1), ("ダ", 3 if title == "クラス別成績" else 2)))
            for surface, label, value in pairs:
                cnt = parse_counts(value)
                key = surface, label
                if surface not in sums or key in seen or cnt is None or any(x < 0 for x in cnt) or sum(cnt[:3]) > cnt[3]:
                    raise ValueError(name + ": 更新集計の着度数/区分が不正: " + title)
                seen.add(key)
                sums[surface] = [a + b for a, b in zip(sums[surface], cnt)]
        if title == "距離別成績":
            labels = {(s, lab) for s, labs in (("芝", ("〜1200", "1400", "〜1600", "〜1800", "2000", "〜2400", "2500〜")),
                                              ("ダ", ("〜1300", "〜1600", "〜1900", "2000〜"))) for lab in labs}
        elif title == "馬場状態別成績":
            labels = {(s, g) for s in sums for g in ("良", "稍重", "重", "不良")}
        elif title == "競馬場別の着度数（参照）":
            labels = {(s, v) for s in sums for v in ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")}
        else:
            labels = {(s, c) for s in sums for c in ("新馬", "未勝利", "1勝", "2勝", "3勝", "OPEN", "GIII", "GII", "GI")}
            labels |= {(s, "重賞（格未記載）") for s in sums} & seen
        if seen != labels:
            raise ValueError(name + ": 更新集計の区分が不足または不正: " + title)
        if not seen or sum(c[3] for c in sums.values()) != n or (expected and sums != expected):
            raise ValueError(name + ": 更新集計の表間で着度数が不一致: " + title)
        expected = sums
    t = _parse_book(block, name)
    venues = {}
    for row in rows_of(sec(block, "競馬場別の着度数（参照）")):
        for surface, i in (("芝", 1), ("ダート", 2)):
            cnt = parse_counts(row[i])
            if cnt[3]:
                w, t3 = rate(cnt)
                venues.setdefault(row[0], {})[surface] = dict(win=w, top3=t3, n=cnt[3])
    t["venue"] = venues
    popularity = []
    for row in rows_of(sec(block, "人気別の成績（参照）")):
        cnt = parse_counts(row[1])
        if cnt and cnt[3]:
            w, t3 = rate(cnt)
            popularity.append(dict(group=row[0], n=cnt[3], win=w, top3=t3,
                                   roi_win=pct(row[4]), roi_place=None))
    if popularity:
        if sum(x["n"] for x in popularity) != n:
            raise ValueError(name + ": 更新集計の人気別走数が不一致")
        t["popularity"] = popularity
    t["scoring_period"] = dict(start=start.isoformat(), end=end.isoformat(), starts=n)
    return t


def parse(md, name):
    book, addenda = split_addenda(md)
    d = _parse_book(book, name)
    if not d.get("popularity"):
        pop = _reference_popularity(book)
        # 本文中の表は、同じ本文の距離別集計と母集団が合う場合に限って採用する。
        if pop and sum(x["n"] for x in pop) == sum(x["n"] for x in d.get("distance", [])):
            d["popularity"] = pop
    if addenda.strip():
        d["addenda_markdown"] = addenda
        blocks = re.split(r"(?m)^(?=## 追記：)", addenda)
        total = next((b for b in blocks if b.startswith(TOTAL)), None)
        if total:
            if d.get("layout") != "sex_split_right_page":
                raise ValueError("%s: 通算の追記は牡牝別の右ページの資料だけ" % name)
            t = parse_sex_split(total, {"name": name, "notes": [], "text": []})
            d["book_only"] = {k: d[k] for k in SCORED_BY_TOTAL if k in d}
            d.update({k: t[k] for k in SCORED_BY_TOTAL if k in t})
            d["scoring_basis"] = total.split("\n", 1)[0][3:].strip()
        verified = [b for b in blocks if b.split("\n", 1)[0] == VERIFIED]
        if verified:
            if total or len(verified) != 1:
                raise ValueError(name + ": 採点用集計が重複")
            t = _verified_snapshot(verified[0], name)
            if d.get("distance"):
                # 欠けていた表も含めて元の比較母集団を固定する。新しい表を他の父の平均へ紛れ込ませない。
                d["book_only"] = {k: d[k] for k in VERIFIED_KEYS + SCORED_BY_TOTAL if k in d}
            for key in VERIFIED_KEYS:
                d.pop(key, None)
                if key in t:
                    d[key] = t[key]
            historical = next((b for b in blocks if b.split("\n", 1)[0] == HISTORICAL_TOTAL), None)
            if historical and d.get("layout") == "sex_split_right_page":
                reference = parse_sex_split(historical, {"name": name, "notes": [], "text": []})
                for key in ("distance_by_sex", "class_by_sex", "frame_quinella_counts"):
                    d[key] = reference[key]
            d["scoring_basis_type"] = "verified_snapshot"
            d["scoring_basis"] = "検算済み集計（JRA平地）"
            d["scoring_period"] = t["scoring_period"]
    return d


def _reference_popularity(md):
    """本体の「人気別の成績（参照）」の表（区分は「1番人気・2〜4番人気・5〜9番人気・10番人気以下」）。

    公開データから作ったMD（Gun Runner・エスポワールシチー等）は本体にこの表を持つが、2026-11-14 まで検算済み集計の追記
    （_verified_snapshot）でしか読んでおらず、14頭で人気別の行が画面に出ていなかった（ユーザー「予想の根幹はMDの人気別・
    距離別の成績」）。表示だけ（stallionbook.look の popularity＝参考）で、点・印には使わない。0走の区分は持たない。
    """
    pop = []
    for r in rows_of(sec(md, "人気別の成績（参照）")):
        cnt = parse_counts(r[1]) if len(r) > 1 else None
        if cnt and cnt[3]:
            w, t3 = rate(cnt)
            pop.append(dict(group=r[0], n=cnt[3], win=w, top3=t3,
                            roi_win=pct(r[4]) if len(r) > 4 else None, roi_place=None))
    return pop


def _parse_book(md, name):
    d = {"name": name, "source_file": None, "notes": [], "text": [],
         "source_markdown": md, "schema_version": 2}
    # 1ページの簡易版は表の作りが別物。見開き版の処理を通さない。
    if sec(md, "距離別・道悪"):
        return parse_compact(md, d)
    sex_headers = header_of(sec(md, "距離別成績")) + header_of(sec(md, "クラス別成績"))
    if any(x in sex_headers for x in ("牡馬", "牝馬")):
        return parse_sex_split(md, d)
    # 全原文を保持する。見出し前の導入・図の注記・集計期間も欠落させない。
    # 数値化できない図や未取得箇所を、新しい点数に置き換えてはならない。
    # 2026年版の書き起こし（「種牡馬キャラ」「データ」節あり）は表の形が違う。
    # 旧版の7頭の出力を変えないよう、増やす処理はこの形のときだけ動かす。
    new_layout = bool(sec(md, "種牡馬キャラ"))

    # 競馬場別（芝/ダ × 勝率・複勝率）。旧版は1行＝競馬場×路面、2026年版は1行に芝とダが並ぶ。
    ven = {}
    body = sec(md, "競馬場別成績")
    head = header_of(body)
    wide = all(h in head for h in ("芝 勝率", "芝 複勝率", "ダ 勝率", "ダ 複勝率"))
    for r in rows_of(body):
        pairs = ((("芝", head.index("芝 勝率"), head.index("芝 複勝率")),
                  ("ダート", head.index("ダ 勝率"), head.index("ダ 複勝率"))) if wide
                 else ((({"芝": "芝", "ダ": "ダート"}.get(r[1], r[1]) if len(r) > 1 else None), 2, 3),))
        for surf, wi, ti in pairs:
            if len(r) <= max(wi, ti) or not surf:
                continue
            w, t3 = pct(r[wi]), pct(r[ti])
            if w is None and t3 is None:
                continue        # 「—」＝該当出走なし。0%ではないので持たない
            ven.setdefault(r[0], {})[surf] = {"win": w, "top3": t3}
    if ven:
        d["venue"] = ven

    # 距離別・馬場状態別・1番人気距離別（着度数から再計算）
    for titles, key, cols in ((("距離別成績",), "distance", ("surface", "band")),
                              (("馬場状態別成績",), "baba", ("surface", "state")),
                              (("1番人気距離別成績", "1番人気 距離別成績"), "fav_distance", ("surface", "band"))):
        lst = []
        body = next((sec(md, t) for t in titles if sec(md, t)), "")
        head = header_of(body)
        # 印字の複勝率は見出しで位置を引く（旧版は4列目、2026年版は勝率の次の5列目）
        pi = head.index("複勝率") if "複勝率" in head else 3
        for r in rows_of(body):
            if len(r) < 3:
                continue
            cnt = parse_counts(r[2])
            if not cnt or cnt[3] == 0:      # 0走の行（`0-0-0／0`）は率が出ないので持たない
                continue
            w, t3 = rate(cnt)
            lab = band(r[1]) if cols[1] == "band" else r[1]
            lst.append({cols[0]: {"芝": "芝", "ダ": "ダート"}.get(r[0], r[0]), cols[1]: lab,
                        "n": cnt[3], "win": w, "top3": t3,
                        "printed_top3": pct(r[pi]) if len(r) > pi else None})
        if lst:
            d[key] = lst

    # クラス別（芝・ダが1行に並ぶ）
    # クラス別。芝・ダが1行に並ぶ形（5列）と、ダのみの形（3列）の両方に対応する。
    # 片方の列が未取得でも、取れている側は使う。
    cls = []
    body = sec(md, "クラス別成績") or sec(md, "クラス別成績（ダートのみ・一部）")
    for r in rows_of(body):
        if len(r) < 3:
            continue
        pairs = (("芝", 1), ("ダート", 3)) if len(r) >= 5 else (("ダート", 1),)
        for surf, ci in pairs:
            if ci >= len(r):
                continue
            cnt = parse_counts(r[ci])
            if not cnt or cnt[3] == 0:
                continue
            w, t3 = rate(cnt)
            cls.append({"class": r[0], "surface": surf, "n": cnt[3], "win": w, "top3": t3})
    if cls:
        d["class"] = cls

    # 勝利数上位コース
    top = []
    for r in rows_of(sec(md, "勝利数上位コース")):
        if len(r) < 3:
            continue
        cnt = parse_counts(r[2])
        if not cnt:
            continue
        w, t3 = rate(cnt)
        if implausible(cnt):
            d.setdefault("warnings", []).append(
                "勝利数上位コース %s の着度数 %s は誤植の疑い。複勝率は採用しない" % (r[1], r[2]))
            t3 = None
        top.append({"course": r[1], "n": cnt[3], "win": w, "top3": t3})
    if top:
        d["top_courses"] = top

    # 得意／不得意重賞。旧版は2列の表が2つ、2026年版は1行に「得意 着度数 不得意 着度数」が並ぶ。
    unused = []
    for title, key in (("得意重賞", "good_races"), ("不得意重賞", "bad_races")):
        body = sec(md, title) or sec(md, "得意重賞 / 不得意重賞") or sec(md, "得意重賞")
        lst = []
        for r in rows_of(body):
            if len(r) < 2:
                continue
            race, counts = (r[2], r[3]) if len(r) >= 4 and key == "bad_races" else (r[0], r[1])
            cnt = parse_counts(counts)
            if cnt and (key == "good_races") == (cnt[0] + cnt[1] + cnt[2] > 0):
                w, t3 = rate(cnt)
                lst.append({"race": race, "n": cnt[3], "win": w, "top3": t3})
            elif cnt:
                # 2026-11-21：誌面の欄にあるのに着度数と向きが合わない行（得意なのに3着内0・不得意なのに3着内あり）。
                # 点・穴馬の判定には今までどおり使わず、掲載の区分と着度数だけ残して表示する（Codex の再調査。
                # 102頭でルヴァンスレーヴのレパードS・マーチS、ロードカナロアのターコイズS・オーシャンSの4行）。
                w, t3 = rate(cnt)
                unused.append({"side": title, "race": race, "counts": counts.strip(), "n": cnt[3], "win": w, "top3": t3,
                               "reason": "着度数に3着内がないので得意重賞としては使わない" if key == "good_races"
                               else "着度数に3着内があるので不得意重賞としては使わない"})
        if lst:
            d[key] = lst
    if unused:
        d["graded_unused"] = unused

    # 騎手（2026年版は人気で分けない「騎手ベスト5」1表）
    for title, key in (("血統別騎手ベスト5（3番人気以内）", "jockey_fav"),
                       ("血統別騎手ベスト5（4番人気以下）", "jockey_long"),
                       ("騎手ベスト5", "jockey_all")):
        lst = []
        for r in rows_of(sec(md, title)):
            if len(r) < 3:
                continue
            cnt = parse_counts(r[2])
            if cnt:
                w, t3 = rate(cnt)
                lst.append({"jockey": r[1], "n": cnt[3], "win": w, "top3": t3})
        if lst:
            d[key] = lst

    # 条件別勝利割合
    cond = {}
    for r in rows_of(sec(md, "条件別勝利割合")):
        for i in (0, 2):
            if len(r) > i + 1 and r[i]:
                v = pct(r[i + 1])
                if v is not None:
                    cond[r[i]] = v
    if cond:
        d["conditions"] = cond

    # 本文（勝利へのポイント）。▶で始まる小見出しごとに拾う
    # 「勝利へのポイント」以降の本文。### ▶見出し ごとに拾う。
    i = md.find("勝利へのポイント")
    pt = md[i:] if i >= 0 else ""
    # **未取得の項目／検算結果は本文ではない。** ここで切らないと
    # 「クラス別成績の芝の列」のような“欠けている物の名前”がメモに紛れ込む
    for stop in ("## 検算結果", "未取得の項目", "## 出典", "## 検証"):
        pt = pt.split(stop)[0]
    if new_layout:
        # 写真が届いていないページの節は「（p.75 未入手のため未記入）」のような書き置きだけになる。
        # これを本文として出さず、何が欠けているかとして残す。
        placeholder = lambda body: bool(re.fullmatch(r"\s*[（(][^）)]*(未入手|未記入)[^）)]*[）)]\s*", body or ""))
        lacking = []
        for m in re.finditer(r"^#{2,3}\s*(.+?)\s*\n(.*?)(?=^#{1,3}\s|\Z)", md, re.S | re.M):
            if placeholder(m.group(2)):
                lacking.append("%s %s" % (m.group(1).strip(), m.group(2).strip()))
        if lacking:
            d["missing"] = lacking
        # 本文は「## 勝利へのポイント」の見出しから読む。冒頭の注記（「勝利へのポイントは未入手」など）や
        # 書き起こした人の「要点まとめ」から読み始めると、誌面の本文でない文が混ざる。
        start = re.search(r"^#{1,3}\s*勝利へのポイント.*$", md, re.M)
        pt = md[start.start():] if start else ""
        for stop in ("## 検算結果", "未取得の項目", "## 出典", "## 検証"):
            pt = pt.split(stop)[0]
        # 2026年版は本文のあとに「## データ」や「## プロフィール」が続く。次の大見出しで本文を切る。
        pt = pt.split("\n## ")[0]
        # プロフィール（POINT・血統背景・関係者コメント・特注馬など）は本文として残す。
        # 血統表・種付け・グラフの読み取り表は文章ではないので、原資料全文の表示だけに残す。
        prof = re.search(r"^##\s*プロフィール.*?$(.*?)(?=^##\s|\Z)", md, re.S | re.M)
        profile_text = []
        if prof:
            for m in re.finditer(r"^###\s*(.+?)\s*\n(.*?)(?=^###\s|\Z)", prof.group(1), re.S | re.M):
                body = m.group(2)
                if "|" in body:
                    continue
                body = re.sub(r"\*\*", "", re.sub(r"^\s*[-*]\s*", "", body, flags=re.M))
                body = re.sub(r"\s+", " ", body).strip()
                if body:
                    profile_text.append({"title": "プロフィール：" + m.group(1).strip(), "body": body})
        lead = re.sub(r"^#+.*$|^\s*-.*$", "", pt.split("\n###")[0], flags=re.M)
        lead = re.sub(r"\s+", " ", lead).strip()
        character = re.sub(r"\s+", " ", sec(md, "種牡馬キャラ")).strip()
        if character and not placeholder(character):
            d["text"].append({"title": "種牡馬キャラ", "body": character})
        if lead and not placeholder(lead):
            d["text"].append({"title": "勝利へのポイント", "body": lead})
        # 見出しの箇条書き「3月の重賞：**13勝**」は、ラベルごと残さないと数字だけ浮く
        for m in re.finditer(r"^\s*-\s*(.+?)：\*\*(.+?)\*\*", pt, re.M):
            d["notes"].append("%s：%s" % (m.group(1).strip(), m.group(2).strip()))
        # 各データ表の見出し直下のひとこと（誌面のキャプション）
        for m in re.finditer(r"^###\s*(.+?)\s*\n+>\s*(.+?)\s*$", md[md.find("\n## データ"):], re.M):
            if m.group(2) not in d["notes"]:
                d["notes"].append(m.group(2))
        period = re.search(r"集計期間[^\n]*", md)
        if period:
            d["period_note"] = period.group(0).strip()
        # グラフを数値化していない資料（ドレフォン2026年版）には付けない。
        # 本文の「勝率で約5%の差」（ルヴァンスレーヴ）で付かないよう、データ節以降だけを見る
        data_i = md.find("\n## データ")
        if "約" in (md[data_i:] if data_i >= 0 else md):
            d.setdefault("warnings", []).append(
                "「約」の付いた値（競馬場別の1〜3着数・コース特徴別・年齢季節別）はグラフの読み取りで、数値計算には使わない")
        if "逆算" in md:
            d["warnings"].append("書き起こしで逆算した値（競馬場別の勝利・着数・出走数など）は誌面の数字ではないので、数値計算には使わない")
    for m in re.finditer(r"###\s*▶?\s*(.+?)\s*\n(.*?)(?=\n###|\Z)", pt if not new_layout else pt[pt.find("\n###"):] if "\n###" in pt else "", re.S):
        body = re.sub(r"^\s*>\s?", "", m.group(2), flags=re.M)
        body = re.sub(r"\s+", " ", body).strip()
        if body:
            d["text"].append({"title": m.group(1).strip(), "body": body})
    if new_layout:
        d["text"].extend(profile_text)
    # 太字のひとこと＋🐎のひとこと（2026年版は上で見出しの箇条書きとして拾い済み）
    for m in re.finditer(r"\*\*(.+?)\*\*", pt if not new_layout else ""):
        t = m.group(1).strip()
        if t and t not in d["notes"]:
            d["notes"].append(t)
    for m in re.finditer(r"🐎\s*\*\*(.+?)\*\*", md):
        t = m.group(1).strip()
        if t not in d["notes"]:
            d["notes"].append(t)
    # md 自身が書いている「原文についての注記」も警告として残す
    for r in rows_of(sec(md, "原文についての注記")):
        if len(r) >= 2 and r[1]:
            t = re.sub(r"\*\*", "", r[1]).strip()
            if t not in d.setdefault("warnings", []):
                d["warnings"].append("%s: %s" % (r[0], t))

    # 「未取得の項目」節があれば、何が欠けているかを残す
    miss = sec(md, "未取得の項目")
    if miss:
        d["missing"] = [re.sub(r"^\d+\.\s*", "", re.sub(r"\*\*", "", x)).strip()
                        for x in miss.split("\n") if re.match(r"^\d+\.", x.strip())]
    # メモから未取得項目の名前を除く（同じ太字が両方に出るため）
    if d.get("missing"):
        ng = " ".join(d["missing"])
        d["notes"] = [t for t in d["notes"] if t not in ng]
    return d


def _load_audit(source, source_bytes):
    """別の版の監査結果を混ぜないよう、任意サイドカーを原本バイトに結び付ける。"""
    path = os.path.splitext(source)[0] + ".audit.json"
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as fp:
            audit = json.load(fp)
    except (OSError, UnicodeError, ValueError) as e:
        raise ValueError("%s: 監査JSONを読めません: %s" % (path, e)) from e
    if not isinstance(audit, dict) or set(audit) - {"source_sha256", "missing", "warnings"}:
        raise ValueError("%s: 監査JSONは source_sha256 / missing / warnings のオブジェクトが必要です" % path)
    sha = audit.get("source_sha256")
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", sha):
        raise ValueError("%s: source_sha256 は64桁のSHA256が必要です" % path)
    if hashlib.sha256(source_bytes).hexdigest() != sha.lower():
        raise ValueError("%s: source_sha256 が原本MDと一致しません" % path)
    for key in ("missing", "warnings"):
        values = audit.get(key, [])
        if not isinstance(values, list) or any(not isinstance(x, str) for x in values):
            raise ValueError("%s: %s は文字列の配列が必要です" % (path, key))
    return audit


def main():
    files = (sorted(glob.glob(os.path.join(SRC, "*.md"))) if "--all" in sys.argv
             else [os.path.abspath(x) for x in sys.argv[1:] if x.endswith(".md")])
    prepared = []
    for f in files:
        name = os.path.splitext(os.path.basename(f))[0]
        with open(f, "rb") as fp:
            source_bytes = fp.read()
        # 監査は誌面の部分（追記の前まで）のバイトに結び付ける。追記を足しても書き起こしの監査は有効なまま。
        cut = source_bytes.find(ADDENDUM.encode("utf-8"))
        audit = _load_audit(f, source_bytes if cut < 0 else source_bytes[:cut])
        # 従来の open(..., encoding="utf-8").read() と同じ改行処理。
        # 監査のハッシュはこの変換前のバイトで照合する。
        md = source_bytes.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        d = parse(md, name)
        d["source_file"] = os.path.relpath(f, BASE)
        for key in ("missing", "warnings"):
            if audit.get(key):
                d[key] = list(dict.fromkeys(d.get(key, []) + audit[key]))
        prepared.append((name, d))
    # --all / 複数指定で後半の監査が不正でも、前半だけを書き換えない。
    os.makedirs(DST, exist_ok=True)
    for name, d in prepared:
        out = os.path.join(DST, name + ".json")
        with open(out, "w", encoding="utf-8") as fp:
            json.dump(d, fp, ensure_ascii=False, indent=1)
        keys = [k for k in ("venue", "distance", "baba", "fav_distance", "class",
                            "top_courses", "good_races", "bad_races", "jockey_fav",
                            "jockey_long", "jockey_all", "conditions") if k in d]
        print("%s → %s" % (name, out))
        print("   節: %s / 本文%d件 / メモ%d件" % (", ".join(keys), len(d["text"]), len(d["notes"])))


if __name__ == "__main__":
    main()
