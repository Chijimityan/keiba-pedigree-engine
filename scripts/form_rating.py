#!/usr/bin/env python3
"""力の点（近走×そのとき戦った相手の強さ）。血統エンジンの「成績」の代わり（2026-11-03）。

ユーザー「エンジンのダメな点を修正して」。今までの成績は着順を数えるだけで、GIの5着も未勝利の5着も同じだった。
近走の1走ごとに「その時の相手の強さ（同じレースの他の馬の点の平均）＋先着した頭数の割合×幅」を出し、
新しい走ほど重くして平均する。相手の強さは**今の**点で測り直す（負かした相手・負けた相手がその後どうなったか）。
初めて見る馬は、同じクラス・年齢区分で前に2走以上ある馬の点の平均から始める。
作り方・設定は debug/2026-11-03/form-rating/rating.py（1〜2月で決め、3月〜11/1で確かめた。幅200・減衰0.70・引き戻し0.5）と同じ。

材料は手元の結果だけ（通信しない）：
  data/market/<日付>.json  netkeiba の確定結果（2025-11〜2026-06-20、11/1）
  data/jra/<日付>.json     JRA公式の結果（2026-06-21〜）。開催のあとに `python3 scripts/form_rating.py update` で足す
障害は除く。予想に使うのは、そのレースの日より前の結果だけ。

    python3 scripts/form_rating.py build           # data/form_rating.json を作り直す
    python3 scripts/form_rating.py update          # 昨日までのJRAの結果で足りない開催日を取って作り直す（JRA公式、3秒間隔）
    python3 scripts/form_rating.py show <race_id>  # 出馬表の馬の力の点
"""
from collections import Counter, defaultdict
import datetime as dt
import json
import os
from pathlib import Path
import re
import sys

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "scripts"))
OUT = BASE / "data" / "form_rating.json"
VERSION = "form-rating-v2-dead-heat"
SPREAD, DECAY, W0, KEEP = 200.0, 0.70, 0.5, 5
ALPHA = 0.05
VOID = ("取消", "除外")
LADDER = {"新馬": 0, "未勝利": 1, "1勝": 2, "2勝": 3, "3勝": 4, "OP": 5, "GIII": 6, "GII": 7, "GI": 8}
WIDE = str.maketrans("０１２３４５６７８９", "0123456789")
JST = dt.timezone(dt.timedelta(hours=9))


def race_class(text, grade):
    """GI/GII/GIII・OP（リステッド・オープン）・3勝〜新馬。分からなければ None"""
    if grade in ("GI", "GII", "GIII"):
        return grade
    if grade in ("L", "listed", "OP", "OPEN") or "オープン" in (text or ""):
        return "OP"
    if grade in LADDER:
        return grade
    t = (text or "").translate(WIDE)
    return next((c for c in ("新馬", "未勝利", "1勝", "2勝", "3勝") if c in t), None)


def race_age(text):
    t = (text or "").translate(WIDE)
    return "2" if "2歳" in t else "3" if re.search(r"3歳(?!以上)", t) else "3+"


def _from_market(r):
    return {"race_id": r["race_id"], "date": r["date"], "surface": r["surface"],
            "cls": race_class(r.get("data02", ""), r.get("grade", "")), "age": race_age(r.get("data02", "")),
            "runners": [{"horse_id": x["horse_id"], "finish": x["finish"], "void": x["finish_raw"] in VOID}
                        for x in r["runners"]]}


def _from_jra(r):
    return {"race_id": r["race_id"], "date": r["date"], "surface": "ダ" if r["surface"] == "ダート" else r["surface"],
            "cls": race_class(r.get("class") or "", r.get("grade") or ""), "age": race_age(r.get("category") or ""),
            "runners": [{"horse_id": x["horse_id"], "finish": x["finish"], "void": x["finish_raw"] in VOID}
                        for x in r["runners"]]}


def sources():
    files = sorted((BASE / "data" / "market").glob("*.json")) + sorted((BASE / "data" / "jra").glob("20*.json"))
    return files


def load_races(before=None):
    """平地の結果を日付順に。同じレースが両方にあれば netkeiba（確定オッズつき）を使う"""
    import jra
    import market_history as mh
    out = {}
    for r in jra.load("2026-06-21", "9999-99-99"):
        if r["surface"] == "障害":
            continue
        x = _from_jra(r)
        if x["cls"]:
            out[x["race_id"]] = x
    for r in mh.load("2025-11-01", "9999-99-99"):
        x = _from_market(r)
        if x["surface"] in ("芝", "ダ") and x["cls"]:
            out[x["race_id"]] = x
    races = sorted(out.values(), key=lambda r: (r["date"], r["race_id"]))
    return [r for r in races if before is None or r["date"] < before]


class Rating:
    """近走×相手・レースレベル（debug/2026-11-03/form-rating/rating.py の PR(retro=True) と同じ計算）"""

    def __init__(self):
        self.runs, self.base, self.level = defaultdict(list), {}, {}

    def prior(self, cls, age):
        v = self.level.get((cls, age))
        return v if v is not None else 1500.0 + 40.0 * LADDER[cls]

    def fwd(self, hid, prior):
        rs = self.runs.get(hid)
        if not rs:
            return prior
        num, den, w = W0 * prior, W0, 1.0
        for perf, _, _ in reversed(rs[-KEEP:]):
            num, den, w = num + w * perf, den + w, w * DECAY
        return num / den

    def parts(self, hid):
        """今の点の材料：(Σ重み×(相手の強さ＋先着の点), Σ重み)。prior を足して割れば今の点"""
        rs = self.runs.get(hid)
        if not rs:
            return 0.0, 0.0
        s = d = 0.0
        w = 1.0
        for _, opp, score in reversed(rs[-KEEP:]):
            field = sum(self.fwd(o, self.base[o]) for o in opp) / len(opp)
            s, d, w = s + w * (field + score), d + w, w * DECAY
        return s, d

    def update(self, race):
        p = self.prior(race["cls"], race["age"])
        fin = [(x, self.fwd(x["horse_id"], p)) for x in race["runners"] if x["finish"] and not x["void"]]
        n = len(fin)
        if n < 2:
            return
        est = [q for x, q in fin if len(self.runs.get(x["horse_id"], ())) >= 2]
        if len(est) >= 3:
            lk, m = (race["cls"], race["age"]), sum(est) / len(est)
            self.level[lk] = m if lk not in self.level else (1 - ALPHA) * self.level[lk] + ALPHA * m
        tot, ids = sum(q for _, q in fin), [x["horse_id"] for x, _ in fin]
        # 同着同士は引き分け。例：1・1・3着は1.5・1.5・3位として、全頭の加減点を相殺する。
        ties = Counter(x["finish"] for x, _ in fin)
        for x, q in fin:
            rank = x["finish"] + (ties[x["finish"]] - 1) / 2
            score = SPREAD * (n - 2 * rank + 1) / (n - 1)
            self.runs[x["horse_id"]].append(((tot - q) / (n - 1) + score, [i for i in ids if i != x["horse_id"]], score))
            self.base[x["horse_id"]] = p


def build(before=None):
    """before（YYYY-MM-DD）より前の結果で作る。返り値は保存する形（馬ごとの材料とクラスの段）"""
    races = load_races(before)
    rt = Rating()
    last = {}
    for r in races:
        rt.update(r)
        for x in r["runners"]:
            if x["finish"] and not x["void"]:
                last[x["horse_id"]] = r["date"]
    horses = {}
    for hid in rt.runs:
        s, d = rt.parts(hid)
        horses[hid] = [round(s, 4), round(d, 6), len(rt.runs[hid]), last.get(hid)]
    return {"version": VERSION, "params": {"spread": SPREAD, "decay": DECAY, "w0": W0, "keep": KEEP, "alpha": ALPHA},
            "through": races[-1]["date"] if races else None, "before": before, "n_races": len(races),
            "built_at": dt.datetime.now(JST).isoformat(timespec="seconds"),
            "source_mtime": max((p.stat().st_mtime for p in sources()), default=0),
            "levels": {"%s|%s" % k: round(v, 4) for k, v in rt.level.items()}, "horses": horses}


_CACHE = {}


def _save(st):
    from keibalab import atomic_write
    atomic_write(OUT, json.dumps(st, ensure_ascii=False).encode("utf-8"))


def state(before):
    """before の日より前の結果だけの状態。保存したもの（最新）が使えればそれ、だめなら作って覚える"""
    if before in _CACHE:
        return _CACHE[before]
    st = None
    if OUT.exists():
        try:
            st = json.loads(OUT.read_text(encoding="utf-8"))
        except ValueError:
            st = None
    fresh = st and st.get("version") == VERSION and st.get("source_mtime", 0) >= max(
        (p.stat().st_mtime for p in sources()), default=0)
    if not fresh:
        st = build()
        try:
            _save(st)
        except OSError:
            pass
    if st["through"] and st["through"] >= before:
        st = build(before)          # 過去のレースを解き直すとき：その日より後の結果を使わない
    _CACHE[before] = st
    return st


def for_race(horse_ids, date, cls, age):
    """出馬表の馬ごとの力の点。{horse_id: {"rating", "runs", "last", "prior"}}。クラスが分からなければ {}"""
    if cls not in LADDER or not date:
        return {}
    st = state(date)
    lv = st["levels"].get("%s|%s" % (cls, age))
    prior = lv if lv is not None else 1500.0 + 40.0 * LADDER[cls]
    out = {}
    for hid in horse_ids:
        s, d, n, last = st["horses"].get(hid) or (0.0, 0.0, 0, None)
        out[hid] = {"rating": round((W0 * prior + s) / (W0 + d), 2), "runs": n, "last": last,
                    "prior": n == 0, "through": st["through"]}
    return out


def missing_days(today=None):
    """昨日までで、JRAの結果ファイルがまだない土日（data/jra の最後の日より後）"""
    today = today or dt.datetime.now(JST).date()
    have = sorted(p.stem for p in (BASE / "data" / "jra").glob("20*.json"))
    start = dt.date.fromisoformat(have[-1]) + dt.timedelta(days=1) if have else dt.date(2026, 6, 21)
    end = today - dt.timedelta(days=1)
    return (start.isoformat(), end.isoformat()) if start <= end else None


def main(argv):
    if len(argv) >= 2 and argv[1] == "build":
        st = build()
        _save(st)
        print("力の点：%dR（%sまで）・%d頭 → %s" % (st["n_races"], st["through"], len(st["horses"]), OUT.relative_to(BASE)))
        return 0
    if len(argv) >= 2 and argv[1] == "update":
        span = missing_days()
        if span:
            import jra
            print("JRAの結果を取る：%s〜%s" % span)
            if not jra.results(*span):
                print("取得が止まった。作り直しは今ある結果だけで行う")
        st = build()
        _save(st)
        print("力の点：%dR（%sまで）・%d頭" % (st["n_races"], st["through"], len(st["horses"])))
        return 0
    if len(argv) == 3 and argv[1] == "show":
        import api
        f, race = api.race_file(argv[2])
        if not race:
            print("出馬表がない")
            return 1
        date = os.path.basename(os.path.dirname(f))
        hay = "%s %s" % (race.get("race_name") or "", race.get("data2") or "")
        import engine
        ctx = engine.race_context(race, date)
        res = for_race([h["horse_id"] for h in race["horses"]], date, race_class(hay, ctx.get("grade")), race_age(hay))
        for h in race["horses"]:
            x = res.get(h["horse_id"]) or {}
            print("%2s %-12s %8.1f  近走%2d（最後 %s）" % (h.get("umaban"), h["name"], x.get("rating", 0), x.get("runs", 0), x.get("last")))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
