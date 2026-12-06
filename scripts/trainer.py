"""調教師の距離別成績を実測で作る。

「友道は中距離」「中内田はマイル」のような厩舎の距離適性は、思い込みではなく
netkeiba の調教師成績ページから集計して出す。

  db.netkeiba.com/trainer/result/recent/<id>/?page=N   … 1ページ20走

出馬表HTMLに調教師IDが入っているので、そこから拾って引く。
取得したページはキャッシュするので2回目以降はネットワーク不要。
"""
import os, re, sys, html, json, collections

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk

BASE = os.path.expanduser("~/keiba")
DB = os.path.join(BASE, "data", "trainer_profiles.json")
NINKI = os.path.join(BASE, "data", "ninki_baseline.json")

# 人気→複勝率の全体基準。厩舎の成績から「人気の効果」を差し引くために使う。
# これを入れないと、良い馬（＝人気馬）が集まる距離帯の複勝率が高いのは当たり前で、
# 厩舎の実力を測ったことにならない。
_NB = None


def ninki_base():
    global _NB
    if _NB is None:
        _NB = json.load(open(NINKI, encoding="utf-8")) if os.path.exists(NINKI) else {}
    return _NB


def expected_top3(ninki):
    """その人気の馬が3着以内に来る確率（全体平均）"""
    nb = ninki_base()
    if not ninki:
        return None
    v = nb.get(str(min(int(ninki), 18)))
    return v["top3_rate"] if v else None

# 距離帯の区切り。中央競馬の実務的な分け方に合わせる
BANDS = [(0, 1300, "短距離"), (1301, 1600, "マイル"),
         (1601, 2000, "中距離"), (2001, 2400, "中長距離"), (2401, 9999, "長距離")]


def band(d):
    for lo, hi, lab in BANDS:
        if lo <= d <= hi:
            return lab
    return None


def trainer_ids(race_id):
    """出馬表HTMLから {馬番: (調教師ID, 名前)} を拾う"""
    s = nk.fetch("https://race.netkeiba.com/race/shutuba.html?race_id=%s" % race_id,
                 "shutuba_%s.html" % race_id, "utf-8")
    out = {}
    for tr in re.findall(r'<tr class="HorseList"[^>]*id="tr_(\d+)"[^>]*>(.*?)</tr>', s, re.S):
        order, body = tr
        m = re.search(r'trainer/result/recent/(\d+)/"[^>]*title="([^"]+)"', body)
        uma = re.search(r'<td class="Umaban\d+[^"]*"[^>]*>(\d+)</td>', body)
        if m:
            out[uma.group(1) if uma else order] = (m.group(1), m.group(2))
    return out


def fetch_results(tid, pages=10, force=False):
    """調教師の近走を pages ページぶん取る。1ページ20走。"""
    rows = []
    skipped_local = 0
    for p in range(1, pages + 1):
        url = "https://db.netkeiba.com/trainer/result/recent/%s/" % tid
        if p > 1:
            url += "?page=%d" % p
        try:
            s = nk.fetch(url, "trainer_%s_p%d.html" % (tid, p), "euc-jp", force=force)
        except Exception:
            break
        m = re.search(r'<table[^>]*race_table_01[^>]*>(.*?)</table>', s, re.S)
        if not m:
            break
        got = 0
        for tr in re.findall(r"<tr>(.*?)</tr>", m.group(1), re.S):
            c = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip()
                 for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
            if len(c) < 16 or not re.match(r"\d{4}/\d{2}/\d{2}", c[0]):
                continue
            # 開催場の列。中央は「4中山2」のように回次＋場名＋日目、地方は「門別」など場名のみ。
            # **地方競馬を混ぜると数字が壊れる**（少頭数・別基準・そもそも別集計）ので除外する。
            if not re.match(r"^\d+(札幌|函館|福島|新潟|東京|中山|中京|京都|阪神|小倉)\d*$", c[1]):
                continue
            dm = re.match(r"(芝|ダ|障)(\d+)", c[15])
            if not dm:
                continue
            try:
                chaku = int(c[11])
            except ValueError:
                continue          # 中止・除外
            rows.append({"date": c[0], "surface": {"芝": "芝", "ダ": "ダート", "障": "障害"}[dm.group(1)],
                         "distance": int(dm.group(2)), "chakujun": chaku,
                         "ninki": int(c[10]) if c[10].isdigit() else None,
                         "n_field": int(c[6]) if c[6].isdigit() else None})
            got += 1
        if got == 0:
            break
    return rows


def profile(tid, name="", pages=25):
    """距離帯 × 馬場 の成績を集計する"""
    rows = fetch_results(tid, pages)
    agg = collections.defaultdict(lambda: {"n": 0, "win": 0, "top3": 0, "exp": 0.0, "n_exp": 0})
    for r in rows:
        if r["surface"] == "障害":
            continue
        b = band(r["distance"])
        e = expected_top3(r.get("ninki"))
        for key in (("all", "all"), (r["surface"], "all"), ("all", b), (r["surface"], b)):
            a = agg[key]
            a["n"] += 1
            a["win"] += 1 if r["chakujun"] == 1 else 0
            a["top3"] += 1 if r["chakujun"] <= 3 else 0
            if e is not None:
                a["exp"] += e
                a["n_exp"] += 1
    out = {"id": tid, "name": name, "n_races": len(rows),
           "from": rows[-1]["date"] if rows else "", "to": rows[0]["date"] if rows else "",
           "stats": {}}
    for (surf, b), a in agg.items():
        if a["n"] < 5:
            continue
        d = {"n": a["n"], "win": a["win"], "top3": a["top3"],
             "win_rate": round(a["win"] / a["n"], 3), "top3_rate": round(a["top3"] / a["n"], 3)}
        if a["n_exp"] >= 5:
            # 人気から期待される複勝数と、実際の複勝数の比＝厩舎の上積み
            d["exp_top3"] = round(a["exp"], 1)
            d["exp_rate"] = round(a["exp"] / a["n_exp"], 3)
            d["adj"] = round(a["top3"] / a["exp"], 3) if a["exp"] > 0 else None
        out["stats"]["%s/%s" % (surf, b)] = d
    # 全体に対して複勝率が高い距離帯＝得意距離
    # 厩舎「全体」の人気補正。これが厩舎の総合力にあたる
    allv = out["stats"].get("all/all", {})
    out["overall_adj"] = allv.get("adj")
    best = []
    for k, v in out["stats"].items():
        surf, b = k.split("/")
        if b == "all" or surf != "all" or v["n"] < 15 or v.get("adj") is None:
            continue
        # **距離の得意不得意は、その厩舎の総合力を基準にして測る。**
        # 全体で弱い厩舎は全距離帯で数字が低く出るので、そのままだと
        # 「短距離が苦手」ではなく「厩舎が弱い」を拾ってしまう。
        rel = (v["adj"] / out["overall_adj"]) if out["overall_adj"] else None
        best.append((rel if rel is not None else v["adj"], b, v, rel))
    best.sort(reverse=True)
    out["best_bands"] = [{"band": b, "adj": v["adj"], "rel": round(rel, 3) if rel else None,
                          "n": v["n"], "top3_rate": v["top3_rate"], "exp_rate": v["exp_rate"]}
                         for _, b, v, rel in best]
    return out


def load_db():
    return json.load(open(DB, encoding="utf-8")) if os.path.exists(DB) else {}


def save_db(d):
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    json.dump(d, open(DB, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    ids = sys.argv[1:] or []
    db = load_db()
    for tid in ids:
        p = profile(tid)
        db[tid] = p
        print("%s %s  %d走 (%s〜%s)" % (tid, p["name"], p["n_races"], p["from"], p["to"]))
        for b in p.get("best_bands", []):
            print("    %-6s 人気補正 %.2f  実績%.1f%% / 期待%.1f%%  (n=%d)" % (
                b["band"], b["adj"], b["top3_rate"] * 100, b["exp_rate"] * 100, b["n"]))
    save_db(db)
