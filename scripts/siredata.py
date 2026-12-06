"""netkeiba の種牡馬ページから、産駒の距離別・コース別成績を取る。

自前集計（観測6,600頭）より桁違いに母数が大きい。キズナなら芝1,198走・ダート836走。

  父として  : db.netkeiba.com/horse/sire/<id>/?syusai=10&mode=1&type=2
  母父として: db.netkeiba.com/horse/sire/<id>/?syusai=10&**mode=2**&type=2
    mode=1 産駒（父として） / mode=2 産駒（母の父として）
    type=0 競走成績別 / type=1 コース・馬場別 / type=2 距離別

距離の刻みは netkeiba 固定で -1400 / -1800 / -2200 / -2600 / 2600- の5段階。
表は「1着 2着 3着 着外」の4列が距離帯ごとに並ぶ。
"""
import os, re, sys, html, json

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk

BASE = os.path.expanduser("~/keiba")
DB = os.path.join(BASE, "data", "sire_stats.json")


def _cells(tr):
    return [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip()
            for x in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]


def _parse_distance_table(tbl):
    """1つの距離別テーブル（芝 or ダート）を {距離帯: {1着,2着,3着,着外}} に"""
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.S)
    if len(rows) < 3:
        return None, None
    head = _cells(rows[0])
    if not head or head[0] != "年度":
        return None, None
    surface = None
    bands = []
    for h in head[1:]:
        m = re.match(r"(.+?)\((芝|ダート)\)", h)
        if m:
            bands.append(m.group(1))
            surface = {"芝": "芝", "ダート": "ダート"}[m.group(2)]
    tot = None
    for tr in rows[2:]:
        c = _cells(tr)
        if c and c[0] == "累計":
            tot = c[1:]
            break
    if not tot or not bands:
        return None, None
    out = {}
    for i, b in enumerate(bands):
        seg = tot[i * 4:(i + 1) * 4]
        if len(seg) < 4:
            continue
        try:
            w, p2, p3, out_ = [int(x.replace(",", "")) for x in seg]
        except ValueError:
            continue
        n = w + p2 + p3 + out_
        if n == 0:
            continue
        out[b] = {"n": n, "win": w, "top3": w + p2 + p3,
                  "win_rate": round(w / n, 4), "top3_rate": round((w + p2 + p3) / n, 4)}
    return surface, out


def fetch(horse_id, as_bms=False, force=False):
    """{'芝': {'-1400': {...}}, 'ダート': {...}} を返す"""
    mode = 2 if as_bms else 1
    url = ("https://db.netkeiba.com/horse/sire/%s/?syusai=10&mode=%d&type=2" % (horse_id, mode))
    s = nk.fetch(url, "%s_dist_%s.html" % ("bms" if as_bms else "sire", horse_id), "euc-jp", force=force)
    # 同じ見出しのテーブルが2セット出る（前半＝中央の累計、後半＝別集計）。
    # 先に出る方が母数が大きいので、**最初に見つかったものだけ**を採る。
    res = {}
    for tbl in re.findall(r'<table[^>]*class="[^"]*race_table_01[^"]*"[^>]*>(.*?)</table>', s, re.S):
        surf, d = _parse_distance_table(tbl)
        if surf and d and surf not in res:
            res[surf] = d
    return res


def band_of(distance):
    if distance <= 1400:
        return "-1400"
    if distance <= 1800:
        return "-1800"
    if distance <= 2200:
        return "-2200"
    if distance <= 2600:
        return "-2600"
    return "2600-"


def lookup(stats, surface, distance):
    """その馬場・距離での成績と、全体との比を返す"""
    sd = (stats or {}).get(surface)
    if not sd:
        return None
    b = band_of(distance)
    here = sd.get(b)
    if not here or here["n"] < 30:
        return None
    tot_n = sum(v["n"] for v in sd.values())
    tot_t3 = sum(v["top3"] for v in sd.values())
    if tot_n < 100:
        return None
    base = tot_t3 / tot_n
    return {"band": b, "n": here["n"], "top3_rate": here["top3_rate"],
            "surface_base": round(base, 4),
            "rel": round(here["top3_rate"] / base, 3) if base else None}


def load_db():
    return json.load(open(DB, encoding="utf-8")) if os.path.exists(DB) else {}


def save_db(d):
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    json.dump(d, open(DB, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    db = load_db()
    for hid in sys.argv[1:]:
        for as_bms in (False, True):
            k = "%s:%s" % ("bms" if as_bms else "sire", hid)
            try:
                st = fetch(hid, as_bms)
            except Exception as e:
                print("!!", k, e)
                continue
            if not st:
                continue
            db[k] = st
            print(k)
            for surf, d in st.items():
                tot = sum(v["n"] for v in d.values())
                print("   %s 計%d走  %s" % (surf, tot,
                      "  ".join("%s:%d走 複勝%.1f%%" % (b, v["n"], v["top3_rate"] * 100)
                                for b, v in sorted(d.items()))))
    save_db(db)
