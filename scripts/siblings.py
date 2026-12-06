#!/usr/bin/env python3
"""母の産駒（兄弟馬）の成績を競馬ラボから調べる：GI勝ち・重賞勝ち・OP以上の勝ち（活躍馬）・勝ち上がり率。標準ライブラリのみ。

  python3 scripts/siblings.py build --date 2026-11-01           保存済みの出馬表の出走馬を調べる
  python3 scripts/siblings.py build --horse 2021106694 ...       馬IDを直接
  python3 scripts/siblings.py show 2021106694 [--as-of 2026-11-01]

2026-10-31 ユーザー指定：「予想する時に兄弟馬でG1勝っているかみたいなのも迷った時に入れよう」
「重賞勝ちとかでも」「母の産駒に活躍馬がいるかも重要になる」「産駒の勝ち上がり率」。
**参考表示と、予想で迷ったとき（オッズが近い並び）の順番決め（tiebreak_order）だけに使う。**
主予想（市場）・参考評価（血統エンジン）の点数と印には入れない。

兄弟の集め方（どちらも競馬ラボ）
  1. 母の繁殖牝馬ページの「主な産駒一覧」：産駒のID・性齢・父・中央の獲得賞金
  2. 馬ページの「兄弟馬」欄（競馬ラボが2頭まで載せる。手元の34組では30組が中央の賞金の多い順）。1に無ければ足す
成績：中央の賞金が FETCH_MIN 万円以上の兄弟だけ、馬ページの戦績表を読む。中央の1着は未勝利戦でも本賞金500万円以上なので、
  これ未満の兄弟は「中央で未勝利」と確定でき、取得しない。
  - GI勝ち：格が GI/JpnI の1着（競馬ラボは中央・地方交流・海外のGIをすべて「(GI)」と書く）。障害は数えない
  - 重賞勝ち：GII・GIII（JpnII・JpnIII、海外を含む）の1着。障害は数えない
  - 活躍馬：OP・リステッド以上の1着がある兄弟
  - 勝ち上がり率：対象日の年に3歳以上の兄弟のうち、中央で1勝以上（障害を含む）した割合。未出走・地方へ移った兄弟も分母に入る
数えるのは対象日より前の勝ちだけ（lookup の as_of）。兄弟の顔ぶれと賞金は取得した時点のもの。
保存先：data/sibling_g1.json。兄弟の馬ページは SIB_TTL 以内に取ったものを使い回す。取得は keibalab.fetch_page（1.5秒間隔）。
"""
import argparse
import datetime as dt
import fcntl
import glob
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keibalab as kl
from race_fields import canonical_class

BASE = Path(__file__).resolve().parents[1]
DB_PATH = BASE / "data" / "sibling_g1.json"
LOCK = BASE / "data" / ".sibling_g1.lock"
FETCH_MIN = 400           # 万円。これ以上の兄弟だけ戦績を読む（中央の1着は本賞金500万円以上）
SIB_TTL = 7 * 86400       # 兄弟の馬ページを使い回す期間
DAM_TTL = 30 * 86400      # 母のページ（産駒一覧）
FIRST, LATER = 1.10, 1.20  # 迷う並び：◎○▲の位置は先頭のオッズの1.10倍以内、△から下は1.20倍以内（10/31 r1と同じ）
SHRINK_K, SHRINK_P0 = 3, 0.30  # 勝ち上がり率を比べるときの引き戻し（3頭ぶんを3割へ）。少頭数の100%・0%で順番を決めない
G1 = ("GI", "JpnI")
GRADED = ("GII", "GIII", "JpnII", "JpnIII")
OPEN = ("L", "OP")
TIERS = {3: "兄弟にGI勝ち", 2: "兄弟に重賞勝ち", 1: "兄弟にOP以上の勝ち", 0: "兄弟にOP以上の勝ちなし"}
_DB = None


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _age(stamp):
    return time.time() - dt.datetime.fromisoformat(stamp).timestamp()


def page(kind, ident, ttl):
    """保存済みのページが ttl 秒以内ならそれを使う（ttl=None は古くても使う）。無い・古いときだけ取得する。"""
    path = kl.CACHE / f"{kind}_{ident}.json"
    if path.exists():
        cached = json.loads(path.read_text(encoding="utf-8"))
        if ttl is None or 0 <= _age(cached["fetched_at"]) < ttl:
            return cached["html"], cached["fetched_at"]
    html, meta = kl.fetch_page(ident, kind)
    return html, meta["fetched_at"]


def profile_siblings(html, horse_id):
    """馬ページの「兄弟馬」欄の馬（IDと名前）。欄が無ければ空。"""
    root = kl.Page(html).root
    kl.validate_page(root, horse_id)
    table = next(root.find("table", cls="ProfileTable"), None)
    if table is None:
        raise kl.ParseError(f"プロフィール欄が見つかりません: {horse_id}")
    for row in kl.table_rows(table):
        cells = row.direct("th", "td")
        if len(cells) == 2 and kl.norm(cells[0].text()) == "兄弟馬":
            out = []
            for a in cells[1].find("a"):
                m = re.fullmatch(r"/db/horse/(\d{10})/", a.attrs.get("href", ""))
                if m:
                    out.append({"id": m[1], "name": kl.norm(a.text())})
            return out
    return []


def dam_offspring(html):
    """母の繁殖牝馬ページの「主な産駒一覧」：産駒のID・名前・性齢・父・中央の獲得賞金（万円）。"""
    i = html.find("主な産駒一覧")
    if i < 0:
        return []
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", html[i:html.find("</table>", i)], re.S):
        tds = [kl.norm(re.sub(r"<[^>]+>", "", x)) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        m = re.search(r'href="/db/horse/(\d{10})/"', tr)
        if not m or len(tds) < 7:
            continue
        prize = re.fullmatch(r"([\d,]+)万円", tds[6])
        out.append({"id": m[1], "name": tds[0], "sexage": tds[1], "sire": tds[2],
                    "prize_man": int(prize[1].replace(",", "")) if prize else None})
    return out


JRA_PLACE = re.compile(r"\d+回(?:" + "|".join(kl.VENUES) + r")\d+(?:日目)?")


def wins_of(html, horse_id):
    """兄弟の馬ページの戦績表から1着のレース。(馬名, [{date, race, class, place, jra, jump}])。"""
    root = kl.Page(html).root
    kl.validate_page(root, horse_id)
    label = next(root.find("span", cls="DBName"), None)
    if label is None:
        raise kl.ParseError(f"馬名欄が見つかりません: {horse_id}")
    name = kl.norm(label.text())
    table = next(root.find("table", id="HorseResultTable"), None)
    if table is None:
        return name, []
    rows = list(kl.table_rows(table))
    heads = [kl.norm(x.text()).replace(" ", "") for x in rows[0].direct("th")] if rows else []
    if rows and not {"年月日", "場", "コース", "レース", "着"} <= set(heads):
        raise kl.ParseError(f"戦績表の列構成が変わっています: {name}")
    wins = []
    for row in rows[1:]:
        cells = row.direct("td")
        if len(cells) != len(heads):
            continue  # 「出走履歴なし」の1セル行など
        col = dict(zip(heads, cells))
        if kl.number(col["着"].text(), integer=True) != 1:
            continue
        m = re.fullmatch(r"(\d{4})/(\d{1,2})/(\d{1,2})", kl.norm(col["年月日"].text()))
        if not m:
            continue
        title = kl.norm(col["レース"].text())
        place = kl.norm(col["場"].text())
        # 格は単語単位で照合する（"(GII)" や "(GIII)" を GI と取り違えない）
        wins.append({"date": dt.date(*map(int, m.groups())).isoformat(), "race": title,
                     "class": canonical_class(title), "place": place, "jra": bool(JRA_PLACE.fullmatch(place)),
                     "jump": kl.norm(col["コース"].text()).startswith("障")})
    return name, sorted(wins, key=lambda w: w["date"])


def _read(path):
    db = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {}
    db.setdefault("horses", {})
    db.setdefault("siblings", {})
    return db


def load():
    global _DB
    if _DB is None:
        _DB = _read(DB_PATH)
    return _DB


def _merge(horse_id, horse_rec, sib_recs):
    """他のプロセス（別の日付の build）と同時に書いても消し合わないよう、ロックして読み直してから足す。"""
    global _DB
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    with LOCK.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        db = _read(DB_PATH)
        db["horses"][horse_id] = horse_rec
        db["siblings"].update(sib_recs)
        db["note"] = ("母の産駒（兄弟馬）の成績。scripts/siblings.py が競馬ラボから作る。"
                      "参考表示と、予想で迷ったときの順番決めだけに使い、点数には入れない")
        kl.atomic_write(DB_PATH, json.dumps(db, ensure_ascii=False, indent=1).encode())
        _DB = db


def check_horse(horse_id):
    """1頭の兄弟を集め、賞金 FETCH_MIN 万円以上の兄弟の勝ち鞍を確かめて保存する。戻り値はこの馬の記録。"""
    horse_id = str(horse_id)
    db = load()
    html, _ = page("horse", horse_id, None)
    profile = profile_siblings(html, horse_id)
    blood, _ = page("blood", horse_id, None)
    ped = kl.parse_pedigree(blood, horse_id)
    sire, mother = ped["gen1"][0], ped["gen1"][1]
    offspring = dam_offspring(page("breed", mother["source_id"], DAM_TTL)[0])
    sibs = {o["id"]: dict(o, via="母の産駒一覧") for o in offspring if o["id"] != horse_id}
    for s in profile:
        if s["id"] != horse_id and s["id"] not in sibs:
            sibs[s["id"]] = dict(s, sexage=None, sire=None, prize_man=None, via="兄弟馬欄")
    sib_recs = {}
    for sid, s in sibs.items():
        # 賞金が分からない（兄弟馬欄だけに載った）兄弟は、賞金上位なので読む
        if s["prize_man"] is not None and s["prize_man"] < FETCH_MIN:
            continue
        old = db["siblings"].get(sid)
        if old and _age(old["fetched_at"]) < SIB_TTL:
            continue
        shtml, at = page("horse", sid, SIB_TTL)
        name, wins = wins_of(shtml, sid)
        sib_recs[sid] = {"name": name, "fetched_at": at, "wins": wins}
    rec = {"checked_at": _now(), "sire": sire["name"], "dam": {"id": mother["source_id"], "name": mother["name"]},
           "dam_list_len": len(offspring), "dam_list_has_self": any(o["id"] == horse_id for o in offspring),
           "siblings": list(sibs.values())}
    _merge(horse_id, rec, sib_recs)
    return rec


def _relation(horse_id, sire, sib):
    """全兄・半妹などの呼び方。生年は登録番号の先頭4桁、性は性齢の先頭（騸馬は兄・弟）。"""
    kind = ""
    if sire and sib.get("sire"):
        kind = "全" if kl.name_key(sire) == kl.name_key(sib["sire"]) else "半"
    female = (sib.get("sexage") or "")[:1] == "牝"
    if sib["id"][:4] == str(horse_id)[:4]:
        return kind + "同年の兄弟"
    if sib["id"][:4] < str(horse_id)[:4]:
        return kind + ("姉" if female else "兄")
    return kind + ("妹" if female else "弟")


def lookup(horse_id, as_of=None):
    """保存済みの記録から、as_of（YYYY-MM-DD）より前の兄弟の成績。未調査なら None。"""
    db = load()
    rec = db["horses"].get(str(horse_id))
    if not rec:
        return None
    year = int((as_of or dt.date.today().isoformat())[:4])
    notable, n_eligible, n_won = [], 0, 0
    for s in rec.get("siblings", []):
        sr = db["siblings"].get(s["id"])
        wins = [w for w in (sr or {}).get("wins", []) if not as_of or w["date"] < as_of]
        if year - int(s["id"][:4]) >= 3:
            n_eligible += 1
            n_won += any(w["jra"] for w in wins)  # 読んでいない兄弟は賞金400万円未満＝中央未勝利
        flat = [w for w in wins if not w["jump"]]
        g1 = [w for w in flat if w["class"] in G1]
        graded = [w for w in flat if w["class"] in GRADED]
        opn = [w for w in flat if w["class"] in OPEN]
        if g1 or graded or opn:
            notable.append({"sibling": (sr or {}).get("name") or s["name"], "sibling_id": s["id"],
                            "relation": _relation(horse_id, rec.get("sire"), s), "sire": s.get("sire"),
                            "prize_man": s.get("prize_man"), "g1": g1, "graded": graded, "open": opn})
    tier = max([3 if x["g1"] else 2 if x["graded"] else 1 for x in notable], default=0)
    notable.sort(key=lambda x: (-len(x["g1"]), -len(x["graded"]), -len(x["open"]), -(x["prize_man"] or 0)))
    rate = n_won / n_eligible if n_eligible else None
    return {"tier": tier, "tier_label": TIERS[tier], "has_g1": tier == 3, "has_graded": tier >= 2,
            "notable": notable,
            "win_rate": {"n": n_eligible, "won": n_won, "rate": rate,
                         "shrunk": (n_won + SHRINK_K * SHRINK_P0) / (n_eligible + SHRINK_K)},
            "n_siblings": len(rec.get("siblings", [])), "dam": (rec.get("dam") or {}).get("name"),
            "dam_list_len": rec.get("dam_list_len"), "checked_at": rec["checked_at"],
            "source": "競馬ラボ（母の産駒一覧と兄弟馬欄。戦績は中央の賞金%d万円以上の兄弟だけ読む）" % FETCH_MIN}


def tiebreak_key(info):
    """迷ったときの並べ方：兄弟の格（GI＞重賞＞OP以上の勝ち＞なし）、同じなら勝ち上がり率（引き戻した値）の高い順。
    未調査・兄弟なしは「なし」と全体の3割の扱い。"""
    if not info:
        return (0, SHRINK_P0)
    return (info["tier"], info["win_rate"]["shrunk"])


def tiebreak_order(horses, key, first=FIRST, later=LATER):
    """人気順（単勝オッズの低い順、同じなら馬番順）を基本に、オッズが近い並びの中だけ母の産駒の成績がよい馬を前にする。

    近い並び＝並びの先頭の馬のオッズの first 倍以内（◎○▲の位置）、later 倍以内（△から下）。区切りは10/31のr1と同じ。
    key(h) が大きい馬を前へ。同じ値なら人気順のまま（安定ソート）。オッズの無い馬は渡さないこと。
    """
    base = sorted(horses, key=lambda h: (h["odds"], int(h["umaban"])))
    out, i = [], 0
    while i < len(base):
        limit = first if len(out) < 3 else later
        j = i + 1
        while j < len(base) and base[j]["odds"] <= base[i]["odds"] * limit:
            j += 1
        out += sorted(base[i:j], key=key, reverse=True) if j - i > 1 else base[i:j]
        i = j
    return out


def race_horses(date):
    """保存済み出馬表（races/<日付>/）の出走馬の (race_id, 馬ID, 馬名)。障害は除く。"""
    out = []
    for f in sorted(glob.glob(str(BASE / "races" / date / "*.json"))):
        if f.endswith(("_predicted.json", "_result.json")):
            continue
        race = json.loads(Path(f).read_text(encoding="utf-8"))
        if "障" in (race.get("data1") or "") or "障害" in (race.get("race_name") or ""):
            continue
        for h in race.get("horses", []):
            if h.get("runner_status", "entered") == "entered" and re.fullmatch(r"\d{10}", str(h.get("horse_id"))):
                out.append((race["race_id"], str(h["horse_id"]), h["name"]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--date", help="races/<YYYY-MM-DD>/ の出走馬")
    b.add_argument("--race", nargs="*", default=[], help="--date のうち、このレースだけ（race_id）")
    b.add_argument("--horse", nargs="*", default=[], help="馬IDを直接")
    b.add_argument("--horse-file", help="馬IDを1行1つ書いたファイル")
    b.add_argument("--refresh", action="store_true", help="調べ済みの馬も調べ直す")
    s = sub.add_parser("show")
    s.add_argument("horse_id")
    s.add_argument("--as-of")
    args = ap.parse_args()
    if args.cmd == "show":
        print(json.dumps(lookup(args.horse_id, args.as_of), ensure_ascii=False, indent=1))
        return
    todo = [(None, h, None) for h in args.horse]
    if args.horse_file:
        todo += [(None, x.strip(), None) for x in Path(args.horse_file).read_text().split() if x.strip()]
    if args.date:
        todo += [x for x in race_horses(args.date) if not args.race or x[0] in args.race]
    done = 0
    for i, (rid, hid, name) in enumerate(todo, 1):
        if not args.refresh and hid in load()["horses"]:
            continue
        try:
            check_horse(hid)
            got = lookup(hid, args.date)
            done += 1
            wr = got["win_rate"]
            print("%d/%d %s %s 兄弟%d頭 勝ち上がり%s %s" % (
                i, len(todo), rid or "", name or hid, got["n_siblings"],
                "%d/%d" % (wr["won"], wr["n"]) if wr["n"] else "-",
                "／".join("%s %s" % (x["sibling"], (x["g1"] or x["graded"] or x["open"])[-1]["race"])
                         for x in got["notable"][:3])), flush=True)
        except (OSError, ValueError, KeyError, IndexError) as e:
            print("%d/%d %s %s 取得・解析できず: %s" % (i, len(todo), rid or "", name or hid, e), flush=True)
    print("調べた馬 %d 頭（対象 %d 頭）" % (done, len(todo)))


if __name__ == "__main__":
    main()
