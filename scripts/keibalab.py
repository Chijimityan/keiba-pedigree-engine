"""競馬ラボの公開馬ページから基本情報・JRA戦績・5代血統を取得する。

標準ライブラリのみ。horse_id は登録番号、race_id/breed_id は提供元固有。
戦績は必ず対象レース日より前に限定する。解析失敗を空データで隠さない。
"""
from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata
import urllib.request
from urllib.parse import urlsplit
from race_fields import canonical_class, is_start

BASE = Path(__file__).resolve().parents[1]
CACHE = BASE / "data/cache/keibalab"
ORIGIN = "https://www.keibalab.jp"
DELAY = 1.5
VENUES = {"札幌": "01", "函館": "02", "福島": "03", "新潟": "04", "東京": "05",
          "中山": "06", "中京": "07", "京都": "08", "阪神": "09", "小倉": "10"}


class ParseError(ValueError):
    pass


def norm(value):
    value = unicodedata.normalize("NFKC", value or "").replace("’", "'")
    return re.sub(r"\s+", " ", value).strip()


def name_key(value):
    value = re.sub(r"^(?:(?:\([外地父市]\)|\[[外地父市]\]|[○◯][外地])\s*)+", "", norm(value))
    return re.sub(r"\s*\((米|英|仏|愛|独|伊|加|豪|新|香|南|伯|亜|チ|UAE)\)$", "", value)


class Node:
    def __init__(self, tag, attrs=()):
        self.tag, self.attrs, self.children = tag, dict(attrs), []

    def find(self, tag=None, cls=None, **attrs):
        for child in self.children:
            if not isinstance(child, Node):
                continue
            if ((tag is None or child.tag == tag)
                    and (cls is None or cls in child.attrs.get("class", "").split())
                    and all(child.attrs.get(k) == v for k, v in attrs.items())):
                yield child
            yield from child.find(tag, cls, **attrs)

    def direct(self, *tags):
        return [x for x in self.children if isinstance(x, Node) and x.tag in tags]

    def text(self):
        if self.tag in ("script", "style"):
            return ""
        if self.tag == "br":
            return "\n"
        return "".join(x.text() if isinstance(x, Node) else x for x in self.children)


class Page(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "wbr"}

    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack = [self.root]
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs)
        self.stack[-1].children.append(n)
        if tag not in self.VOID:
            self.stack.append(n)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def table_rows(table):
    """入れ子の通過順位表のtr/tdを、戦績の列として数えない。"""
    for x in table.children:
        if isinstance(x, Node):
            if x.tag == "tr":
                yield x
            elif x.tag in ("thead", "tbody", "tfoot"):
                yield from x.direct("tr")


def number(value, integer=False):
    value = norm(value).replace(",", "").replace("−", "-")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", value):
        return None
    n = float(value)
    return int(n) if integer and n.is_integer() else (n if not integer and math.isfinite(n) else None)


def validate_page(root, horse_id, suffix=""):
    if not re.fullmatch(r"\d{10}", str(horse_id)):
        raise ParseError("競走馬IDは10桁の登録番号で指定してください")
    expected = f"/db/horse/{horse_id}/{suffix}"
    canonical = next(root.find("link", rel="canonical"), None)
    if canonical is None or urlsplit(canonical.attrs.get("href", "")).path != expected:
        raise ParseError(f"競馬ラボのページIDが一致しません: {horse_id}")


def parse_horse(source, horse_id, as_of, expected_name=None, *, include_history=False):
    day = dt.date.fromisoformat(as_of)
    root = Page(source).root
    validate_page(root, horse_id)
    n = next(root.find("span", cls="DBName"), None)
    if n is None:
        raise ParseError("競馬ラボの馬名欄が見つかりません")
    name = norm(n.text())
    if not name or (expected_name and name_key(name) != name_key(expected_name)):
        raise ParseError(f"馬IDと馬名が不一致: {horse_id} / {expected_name} / {name}")
    table = next(root.find("table", cls="ProfileTable"), None)
    history = next(root.find("table", id="HorseResultTable"), None)
    if table is None or history is None:
        raise ParseError(f"プロフィールまたは戦績表が見つかりません: {name}")
    profile = {"馬名": name}
    for row in table_rows(table):
        cells = row.direct("th", "td")
        if len(cells) == 2:
            profile[norm(cells[0].text())] = norm(cells[1].text())
    birth = re.search(r"(\d{4})年(\d{2})月(\d{2})日", profile.get("生年月日", ""))
    if not birth:
        raise ParseError(f"生年月日が読めません: {name}")
    profile["生年月日"] = "%s年%d月%d日" % (birth[1], int(birth[2]), int(birth[3]))
    if "生産者/産地" in profile:
        profile["生産者"], _, profile["産地"] = profile["生産者/産地"].partition("/")
    profile["獲得賞金 (中央)"] = profile.get("中央獲得賞金", "")
    profile["毛色等"] = profile.get("毛色", "")
    rows = list(table_rows(history))
    headers = [norm(x.text()).replace(" ", "") for x in rows[0].direct("th")] if rows else []
    required = ["年月日", "場", "コース", "馬場", "レース", "人気", "着", "騎手", "斤量",
                "頭数", "枠番", "馬番", "タイム", "着差", "上り", "馬体重", "通過順位", "勝ち馬(2着馬)"]
    if not set(required) <= set(headers):
        raise ParseError("競馬ラボの戦績表の列構成が変わっています")
    records, excluded, non_jra = [], 0, 0
    for row in rows[1:]:
        cells = row.direct("td")
        if not cells:
            continue
        # 新馬の「出走履歴なし」は、空の正常な戦績として扱う。
        if len(cells) == 1 and not re.search(r"\d{4}/\d{1,2}/\d{1,2}", cells[0].text()):
            if any(x in norm(cells[0].text()) for x in ("ありません", "未出走", "なし")):
                continue
        if len(cells) != len(headers):
            raise ParseError(f"戦績の列数が不一致: {name}")
        col = dict(zip(headers, cells))
        text = lambda key: norm(col[key].text())
        m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", text("年月日"))
        if not m:
            raise ParseError(f"戦績の日付が不正: {text('年月日')}")
        date = dt.date(*map(int, m.groups()))
        if date >= day:
            excluded += 1
            continue
        place = re.fullmatch(r"(\d+)回(" + "|".join(VENUES) + r")(\d+)(?:日目)?", text("場"))
        if not place:
            non_jra += 1
            continue
        link = next(col["レース"].find("a"), None)
        rid = re.fullmatch(r"/db/race/(\d{12})/", link.attrs.get("href", "")) if link else None
        if not rid or rid[1][:8] != date.strftime("%Y%m%d") or rid[1][8:10] != VENUES[place[2]]:
            raise ParseError(f"競馬ラボのレースIDと開催情報が不一致: {name} / {date}")
        # KeibaLab YYYYMMDD場R → netkeiba YYYY場開催回開催日R。相互流用しない。
        nk_id = f"{date.year}{VENUES[place[2]]}{int(place[1]):02}{int(place[3]):02}{rid[1][-2:]}"
        course = re.fullmatch(r"(芝|ダ|ダート|障)(\d+)", text("コース"))
        if not course:
            raise ParseError(f"未対応のコース表記: {text('コース')}")
        finish_raw = text("着")
        finish = number(finish_raw, integer=True)
        margin = number(text("着差"))
        if finish == 1 and margin is not None:
            margin = -abs(margin)  # このサイトは1着と2着の差を正数で印字する。
        weight = re.fullmatch(r"(\d{3})\(([^()]*)\)", text("馬体重"))
        passage = [norm(x.text()) for x in col["通過順位"].find("td", cls="juni")]
        passage = "-".join(x for x in passage if x.isdigit())
        title = text("レース")
        grade = canonical_class(title)
        records.append({"race_id": nk_id, "source_race_id": rid[1], "source": "keibalab",
                        "source_url": ORIGIN + link.attrs["href"], "date": date.isoformat(),
                        "place": place[2], "chakujun": finish, "chakujun_raw": finish_raw,
                        "race_name": title, "class": grade,
                        "surface": {"芝": "芝", "ダ": "ダート", "ダート": "ダート", "障": "障害"}[course[1]],
                        "distance": int(course[2]), "time": text("タイム"),
                        "baba": {"稍": "稍重", "不": "不良"}.get(text("馬場"), text("馬場")),
                        "n_field": number(text("頭数"), True), "umaban": number(text("馬番"), True),
                        "ninki": number(text("人気"), True), "jockey": text("騎手"),
                        "kinryo": number(text("斤量")), "passage": passage,
                        "last3f": number(text("上り")), "weight": int(weight[1]) if weight else None,
                        "weight_diff": number(weight[2], True) if weight else None,
                        "rival": text("勝ち馬(2着馬)").strip("()"), "margin": margin})
    records.sort(key=lambda x: (x["date"], x["race_id"]), reverse=True)
    if len({r["race_id"] for r in records}) != len(records):
        raise ParseError("同一レースの戦績が重複しています")
    # 除外・取消の注記は表示用に残すが、実際の直近5出走の枠を消費させない。
    recent, starts = [], 0
    for record in records:
        recent.append(record)
        starts += is_start(record)
        if starts >= 5:
            break
    data = {"horse_id": str(horse_id), "name": name, "profile": profile,
            "past": recent, "history_count_before": len(records),
            "history_start_count_before": sum(is_start(record) for record in records),
            "excluded_at_or_after": excluded, "excluded_non_jra": non_jra, "as_of": day.isoformat()}
    if include_history:
        data["history"] = records  # 参考条件の照合用。通常の過去5出走・採点入力は広げない。
    return data


def parse_pedigree(source, horse_id):
    root = Page(source).root
    validate_page(root, horse_id, "blood.html")
    table = next(root.find("table", cls="HorseBloodTable"), None)
    if table is None:
        raise ParseError("競馬ラボの5代血統表が見つかりません")
    pedigree = {f"gen{g}": [None] * (2 ** g) for g in range(1, 6)}
    grid = {}
    rows = list(table_rows(table))
    if len(rows) != 32:
        raise ParseError(f"5代血統表の行数が不正: {len(rows)}")
    for r, row in enumerate(rows):
        c = 0
        for cell in row.direct("td"):
            while (r, c) in grid:
                c += 1
            if c >= 5:
                raise ParseError("5代血統表の列数が不正")
            span = int(cell.attrs.get("rowspan", "1"))
            if span != 2 ** (4 - c) or r % span:
                raise ParseError("血統の世代とrowspanが一致しません")
            for rr in range(r, r + span):
                grid[rr, c] = True
            a = next(cell.find("a"), None)
            if a:
                breed = re.fullmatch(r"/db/breed/(\d+)/", a.attrs.get("href", ""))
                if not breed:
                    raise ParseError("血統祖先のIDが不正")
                lines = [norm(x) for x in a.text().split("\n") if norm(x)]
                if not lines:
                    raise ParseError("血統祖先の名前が空です")
                pedigree[f"gen{c + 1}"][r // span] = {
                    "id": "keibalab:breed:" + breed[1], "name": lines[0], "note": " ".join(lines[1:]),
                    "source": "keibalab", "source_id": breed[1], "source_url": ORIGIN + a.attrs["href"]}
            c += 1
    if len(grid) != 160 or not all(pedigree["gen1"]):
        raise ParseError("血統表の欠落・世代配置の崩れを検知しました")
    return pedigree


def atomic_write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="." + path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(data)
            fp.flush()
            os.fsync(fp.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def fetch_page(horse_id, kind, force=False):
    pattern = r"\d{8}" if kind == "breed" else r"\d{10}"
    if not re.fullmatch(pattern, str(horse_id)) or kind not in ("horse", "blood", "breed"):
        raise ValueError("競走馬IDまたはページ種別が不正")
    suffix = "blood.html" if kind == "blood" else ""
    url = f"{ORIGIN}/db/{'breed' if kind == 'breed' else 'horse'}/{horse_id}/{suffix}"
    path = CACHE / f"{kind}_{horse_id}.json"
    ttl = 30 * 86400 if kind in ("blood", "breed") else 86400
    CACHE.mkdir(parents=True, exist_ok=True)
    # 別CLI/画面から同時実行されても同じキャッシュと間隔を共有する。
    with (CACHE / ".request.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if path.exists() and not force:
            cached = json.loads(path.read_text(encoding="utf-8"))
            age = time.time() - dt.datetime.fromisoformat(cached["fetched_at"]).timestamp()
            if 0 <= age < ttl:
                return cached["html"], {k: v for k, v in cached.items() if k != "html"}
        stamp = CACHE / ".last_request"
        last = float(stamp.read_text()) if stamp.exists() else 0
        time.sleep(max(0, DELAY - (time.time() - last)))
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=25) as response:
                if urlsplit(response.url).hostname != "www.keibalab.jp":
                    raise ParseError("競馬ラボ以外への転送を検知しました")
                source = response.read().decode("utf-8-sig")
            canonical = next(Page(source).root.find("link", rel="canonical"), None)
            href = canonical.attrs.get("href", "") if canonical is not None else ""
            # 外国の登録の種牡馬ページは、日本の登録（別のbreed番号）を正規URLにしている
            # （例：American Pharoah 11406847→11202727）。同じ馬かは breed_alias が名前で確かめる。
            moved = kind == "breed" and re.fullmatch(re.escape(ORIGIN) + r"/db/breed/\d{8}/", href)
            if href != url and not moved:
                raise ParseError("取得したページのIDが要求と一致しません")
        finally:
            stamp.write_text(str(time.time()))
        meta = {"source": "keibalab", "url": url,
                "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
                "sha256": hashlib.sha256(source.encode()).hexdigest()}
        if href != url:
            meta["canonical"] = href
        atomic_write(path, json.dumps(dict(meta, html=source), ensure_ascii=False).encode())
        return source, meta


def ancestor_index(base=BASE):
    """既存の確認済み血統から一意に対応するnetkeiba IDだけを残す。取得はしない。"""
    index = {}
    for path in (Path(base) / "races").glob("*/*.json"):
        if path.name.endswith(("_predicted.json", "_result.json")):
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        for h in data.get("horses", []):
            for values in h.get("pedigree", {}).values():
                if not isinstance(values, list):
                    continue
                for a in values:
                    if not a:
                        continue
                    ident = a.get("netkeiba_id") if a.get("source") == "keibalab" else a.get("id")
                    if ident and not ident.startswith("keibalab:"):
                        index.setdefault(name_key(a.get("name")), set()).add(ident)
    return {name: next(iter(ids)) for name, ids in index.items() if len(ids) == 1}


def breed_alias(source, source_name):
    """同じ種牡馬ページに併記された別名だけを使う。類似名では照合しない。"""
    root = Page(source).root
    title = next(root.find("h1", itemprop="name"), None)
    label = next(title.find("span", cls="DBName"), None) if title else None
    if label is None:
        raise ParseError("種牡馬の名前が取得できません")
    name = norm(label.text())
    english = re.search(r"\(([^()]+)\)", title.text())
    allowed = {name_key(name)}
    if english:
        allowed.add(name_key(english[1]))
    if name_key(source_name) not in allowed:
        raise ParseError("種牡馬ページの別名と血統表が一致しません")
    return name


def name_ancestors(pedigree, ids=None, force=False):
    """血統表の祖先名を日英対応でそろえ、原表記は source_name に残す。(別名の確認元, 注意) を返す。"""
    # 書籍データに明記された日英の同名対応を使う。
    master = json.loads((BASE / "data/stallion_profiles.json").read_text(encoding="utf-8"))
    aliases = {name_key(x["name_en"]): x["name"] for x in master["stallions"] if x.get("name_en")}
    # 産駒資料に書かれた英名（大文字小文字は区別しない）。牡馬の位置だけで、生年があれば「◯年度産」と一致したときだけ。
    book = {name_key(x["name_en"]).casefold(): x for x in json.loads(
        (BASE / "data/stallion_aliases.json").read_text(encoding="utf-8"))["aliases"]}
    for values in pedigree.values():
        for i, a in enumerate(values):
            if a:
                a.setdefault("source_name", a["name"])
                a["name"] = aliases.get(name_key(a["name"]), a["name"])
                x = book.get(name_key(a["name"]).casefold()) if i % 2 == 0 else None
                year = re.search(r"(\d{4})年度産", a.get("note") or "")
                if x and not (x.get("born") and year and int(year[1]) != x["born"]):
                    a["name"] = x["name"]
                if (ids or {}).get(name_key(a["name"])):
                    a["netkeiba_id"] = ids[name_key(a["name"])]
    alias_sources, warnings = [], []
    # 距離別成績の参照に必要な父・母父だけ、未照合なら提供元の別名を確認する。
    for a in (pedigree["gen1"][0], pedigree["gen2"][2]):
        if a and ids and not a.get("netkeiba_id"):
            try:
                page, source_meta = fetch_page(a["source_id"], "breed", force=force)
                a["name"] = breed_alias(page, a["source_name"])
                alias_sources.append(source_meta)
                if name_key(a["name"]) in ids:
                    a["netkeiba_id"] = ids[name_key(a["name"])]
            except (OSError, ValueError) as e:
                warnings.append(f"{a['source_name']}の既存統計とのID照合は未取得: {e}")
            if not a.get("netkeiba_id"):
                warnings.append(f"{a['name']}のnetkeiba距離別統計は未照合（推測で補完しない）")
    return alias_sources, warnings


def pedigree_is_empty(source):
    """5代血統表はあるが祖先へのリンクが1つもない（外国調教馬など）なら True。表が無い・崩れは False。"""
    root = Page(source).root
    table = next(root.find("table", cls="HorseBloodTable"), None)
    if table is None or len(list(table_rows(table))) != 32:
        return False
    return not any(re.fullmatch(r"/db/breed/(\d+)/", a.attrs.get("href", ""))
                   for a in table.find("a"))


def horse(horse_id, *, as_of, expected_name=None, ids=None, force=False):
    source, meta = fetch_page(horse_id, "horse", force=force)
    data = parse_horse(source, horse_id, as_of, expected_name)
    blood, blood_meta = fetch_page(horse_id, "blood", force=force)
    try:
        data["pedigree"] = parse_pedigree(blood, horse_id)
    except ParseError:
        # 2026-11-20：外国調教馬（マイルCSのエルデナリ(FR)）は競馬ラボの血統表が枠だけで祖先が1頭もない。
        # 完全に空のときだけ None を返し、呼び出し側が別の取り先で補う。途中で崩れた表は今まで通り止める。
        if not pedigree_is_empty(blood):
            raise
        data["pedigree"] = None
        blood_meta = dict(blood_meta or {}, empty="競馬ラボの5代血統表に祖先の記載なし")
    alias_sources, warnings = (name_ancestors(data["pedigree"], ids, force)
                               if data["pedigree"] else ([], ["競馬ラボに5代血統なし"]))
    data["provenance"] = {"provider": "keibalab", "profile": meta, "past": meta,
                          "pedigree": blood_meta, "past_before": as_of,
                          "excluded_at_or_after": data["excluded_at_or_after"],
                          "excluded_non_jra": data["excluded_non_jra"],
                          "history_count_before": data["history_count_before"],
                          "history_start_count_before": data["history_start_count_before"],
                          "profile_as_of": "取得時点の通算情報（過去日の状態ではない）",
                          "ancestor_alias_sources": alias_sources, "warnings": warnings}
    return data


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("horse_id")
    parser.add_argument("--as-of", required=True, help="予想対象日 YYYY-MM-DD。当日以降の戦績は除外")
    parser.add_argument("--name", help="出馬表の馬名と完全照合")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    result = horse(args.horse_id, as_of=args.as_of, expected_name=args.name,
                   ids=ancestor_index(), force=args.force)
    print(json.dumps(result, ensure_ascii=False, indent=2))
