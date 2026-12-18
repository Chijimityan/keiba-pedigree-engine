"""出馬表の「過去5走」ページから、全頭の近走成績を1リクエストで取る。

    https://race.netkeiba.com/race/shutuba_past.html?race_id=...

1頭ずつ馬ページを叩くと頭数ぶんのリクエストが要るが、これなら**1レース1本**で済む。
取れるもの（1走ぶん）:
    日付 / 開催場 / 着順 / レース名 / クラス / 距離 / 馬場 / タイム /
    頭数 / 馬番 / 人気 / 騎手 / 斤量 / 通過順 / 上がり3F / 馬体重(増減) / 相手馬 / 着差
加えて 脚質（逃・先・差・追）と 出走間隔（中X週）。
"""
import os, re, sys, html, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk
from race_fields import is_start, normalize_runs

CLASS_ORDER = ["新馬", "未勝利", "1勝", "2勝", "3勝", "OP", "L", "GIII", "GII", "GI"]


def txt(x):
    x = re.sub(r"<!--.*?-->", " ", x or "", flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()


def _one_past(cell):
    """<td class="Past..."> の中身1走ぶんを辞書にする"""
    g = lambda p: (lambda m: m.group(1) if m else "")(re.search(p, cell, re.S))
    d01 = g(r'<div class="Data01">(.*?)</div>')
    if not d01.strip():
        return None
    date_place = txt(re.sub(r'<span class="Num">.*?</span>', "", d01, flags=re.S))
    m = re.match(r"(\d{4})\.(\d{2})\.(\d{2})\s*(\S+)", date_place)
    if not m:
        return None
    y, mo, dd, place = m.group(1), m.group(2), m.group(3), m.group(4)
    chaku = txt(g(r'<span class="Num">(.*?)</span>'))
    d02 = g(r'<div class="Data02">(.*?)</div>')
    rid = re.search(r"db\.netkeiba\.com/race/(\d{12})", d02 or "")
    cls = txt(g(r'<span class="Icon_GradeType[^"]*">(.*?)</span>'))
    rname = txt(re.sub(r"<span.*?</span>", "", d02, flags=re.S))
    d05 = txt(g(r'<div class="Data05">(.*?)</div>'))
    dm = re.match(r"(芝|ダ|障)(\d+)", d05)
    tm = re.search(r"(\d+:\d+\.\d+)", d05)
    # **この欄は netkeiba 側が省略形で出す。**（実測 9,334件: 稍1706 / 不227、
    # 「稍重」「不良」という完全形は1件も出てこない）
    # なので省略形を拾ったうえで完全形へ開く。長い表記を先に置くのは、
    # 将来 netkeiba が完全形に変えても壊れないようにするため。
    # ここを (不良|稍重|良|重) だけにすると 1,933件が丸ごと空になる。
    bm = re.search(r"(不良|稍重|良|稍|重|不)", d05)
    baba = {"稍": "稍重", "不": "不良"}.get(bm.group(1), bm.group(1)) if bm else ""
    d03 = txt(g(r'<div class="Data03">(.*?)</div>'))
    hm = re.match(r"(\d+)頭\s*(\d+)番\s*(\d+)人\s*(\S+)\s*([\d.]+)", d03)
    d06 = txt(g(r'<div class="Data06">(.*?)</div>'))
    pas = re.match(r"([\d\-]+)", d06)
    last3 = re.search(r"\(([\d.]+)\)", d06)
    wt = re.search(r"(\d{3})\(([-+]?\d+)\)", d06)
    d07 = txt(g(r'<div class="Data07">(.*?)</div>'))
    diff = re.search(r"\(([-+]?[\d.]+)\)", d07)
    return {
        "race_id": rid.group(1) if rid else "",
        "date": "%s-%s-%s" % (y, mo, dd), "place": place,
        "chakujun": int(chaku) if chaku.isdigit() else None,
        "chakujun_raw": chaku,
        "race_name": rname, "class": cls,
        "surface": {"芝": "芝", "ダ": "ダート", "障": "障害"}.get(dm.group(1)) if dm else None,
        "distance": int(dm.group(2)) if dm else None,
        "time": tm.group(1) if tm else "",
        "baba": baba,
        "n_field": int(hm.group(1)) if hm else None,
        "umaban": int(hm.group(2)) if hm else None,
        "ninki": int(hm.group(3)) if hm else None,
        "jockey": hm.group(4) if hm else "",
        "kinryo": float(hm.group(5)) if hm else None,
        "passage": pas.group(1) if pas else "",
        "last3f": float(last3.group(1)) if last3 else None,
        "weight": int(wt.group(1)) if wt else None,
        "weight_diff": int(wt.group(2)) if wt else None,
        "rival": txt(re.sub(r"\(.*?\)", "", d07)),
        "margin": float(diff.group(1)) if diff else None,   # 勝ち馬との差。1着なら負値
    }


def fetch(race_id, force=False):
    """{馬番: {horse_id, name, sire, dam, bms, kyakushitsu, interval, past:[...]}}

    **枠順の前に保存したページはキーが並び順の仮番号**（馬番の欄が空のため）。保存済みを読むので、
    枠順が出たあとも同じキーのまま。突き合わせは必ず horse_id で行う（2026-11-08 みやこSで実際にずれた）。
    """
    nk.check_jra(race_id)
    s = nk.fetch("https://race.netkeiba.com/race/shutuba_past.html?race_id=%s" % race_id,
                 "past_%s.html" % race_id, "utf-8", force=force)
    return parse(s)


def parse(s):
    """馬柱ページの HTML → {馬番（枠順の前は並び順の仮番号）: {horse_id, name, sire, …, past:[…]}}（fetch・abroad_from_cache が使う）"""
    out = {}
    for tr in re.findall(r'<tr class="HorseList"[^>]*>(.*?)</tr>', s, re.S):
        hid = re.search(r"db\.netkeiba\.com/horse/(\w+)", tr)
        uma = re.search(r'<td class="Waku"[^>]*>\s*(\d+)\s*</td>', tr)
        if not hid:
            continue
        g = lambda p: txt((lambda m: m.group(1) if m else "")(re.search(p, tr, re.S)))
        h06 = re.search(r'<div class="Horse06[^"]*">(.*?)</div>', tr, re.S)
        kyaku = txt((lambda m: m.group(1) if m else "")(
            re.search(r'<span class="kyakusitu">(.*?)</span>', tr, re.S)))
        interval = ""
        if h06:
            interval = txt(re.sub(r'<span class="kyakusitu">.*?</span>', "", h06.group(1), flags=re.S))
        past = []
        for cell in re.findall(r'<td class="Past[^"]*"[^>]*>(.*?)</td>', tr, re.S):
            p = _one_past(cell)
            if p:
                past.append(p)
        n = uma.group(1) if uma else str(len(out) + 1)
        out[n] = {
            "umaban": n, "horse_id": hid.group(1),
            "name": g(r'<div class="Horse02">\s*<a[^>]*>(.*?)</a>'),
            "sire": g(r'<div class="Horse01[^"]*">(.*?)</div>'),
            "dam": g(r'<div class="Horse03">(.*?)</div>'),
            "bms": g(r'<div class="Horse04">\((.*?)\)</div>'),
            "stable": g(r'<div class="Horse05">\s*<a[^>]*>(.*?)</a>'),
            "kyakushitsu": kyaku, "interval": interval,
            "past": past,
        }
    return out


# 中央の競馬場（これ以外の場は中央以外の走）と、地方の競馬場（中央以外のうち、これ以外は海外）
JRA_PLACES = ("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉")
NAR_PLACES = ("門別", "帯広", "盛岡", "水沢", "浦和", "船橋", "大井", "川崎", "金沢", "笠松", "名古屋", "園田", "姫路", "高知", "佐賀")


def abroad_from_cache(race_id, before, *, latest=None):
    """保存済みの馬柱ページ（data/cache/past_<race_id>.html）から、中央以外（海外・地方）の走を馬IDごとに返す。通信しない。

    2026-11-27 ユーザー「海外馬の戦績がうまく反映されてないよ」：近走は競馬ラボの中央の戦績だけを取り込むので、
    海外調教馬（ジャパンCのオンブズマンなど）は近走が空・着順の欄が「新」になり、日本馬の海外遠征も出ていなかった。
    latest 指定時はGⅠの前走確認用に、中央以外を抽出する前の馬柱先頭も馬IDで返す。
    before（YYYY-MM-DD）より前の走だけ。各走に abroad=True と region（"海外" か "地方"）を付ける。
    """
    path = os.path.join(nk.CACHE, "past_%s.html" % race_id)
    try:
        with open(path, encoding="utf-8") as fp:
            s = fp.read()
    except OSError:
        return {}
    out, seen = {}, set()
    for rec in parse(s).values():
        if latest is not None and rec["past"]:
            hid = rec["horse_id"]
            first = rec["past"][0]
            if hid in seen:
                latest.pop(hid, None)
            elif (before and first.get("date") and first["date"] < before and is_start(first)
                  and all((x.get("date") or "") < first["date"] for x in rec["past"][1:])):
                latest[hid] = dict(first, horse_id=hid, interval=rec["interval"])
            seen.add(hid)
        runs = [dict(r, abroad=True, region="地方" if r.get("place") in NAR_PLACES else "海外")
                for r in rec["past"]
                if r.get("date") and (not before or r["date"] < before) and r.get("place") not in JRA_PLACES]
        if runs:
            out[rec["horse_id"]] = runs
    return out


# ---------------------------------------------------------------- 特徴量
def trouble_score(run, field_last3f=None):
    """その1走に「不利があったかもしれない」兆候を点数で返す。

    netkeiba の無料範囲に『不利』『出遅れ』の明記は無い（短評は有料）。
    そこでデータから推定する:
      ・上がり3Fが速いのに着順が悪い → 展開が向かなかった/詰まった可能性
      ・通過順で大きく位置を下げた → 挟まれ・движ不利の可能性
      ・人気を大きく裏切った → 何かあった可能性
    あくまで推定なので、**強い材料としては使わない**。
    """
    if not run or not run.get("chakujun"):
        return 0.0, []
    score, why = 0.0, []
    c, l3, nk = run["chakujun"], run.get("last3f"), run.get("ninki")
    n = run.get("n_field") or 0
    # 上がりが速いのに負けた
    if l3 and run.get("surface") not in ("障", "障害") and c >= 5 and l3 <= 34.5:
        score += 0.6; why.append("上がり%.1fで%d着" % (l3, c))
    # 通過順で下げた（例: 3-3-8-10）
    # 通過順で大きく後退したか。序盤の位置より終盤で5つ以上後ろなら不利の可能性。
    # （最大-最小だと、前に行って下がった馬も、後ろから上がった馬も拾ってしまう）
    # 通過順は短距離だと2点（4角のみ→ゴール前）、長距離だと4点になる。
    # 点数に関わらず「序盤の位置 → 最終コーナーの位置」で後退を見る。
    p = [int(x) for x in (run.get("passage") or "").split("-") if x.isdigit()]
    if len(p) >= 2:
        early = min(p[:max(1, len(p) - 1)])
        late = p[-1]
        if late - early >= 5:
            score += 0.4; why.append("道中%d番手→%d番手に後退" % (early, late))
    # 人気を大きく裏切った（上位人気で二桁着順）
    if nk and nk <= 3 and c >= 10:
        score += 0.5; why.append("%d番人気で%d着" % (nk, c))
    return score, why


def features(rec, ctx):
    """近走から予想に使える数値を作る。ctx は {surface, distance, venue} """
    # 取消・除外は『前走』にも出走数にも含めない。原本は表示用に保持する。
    raw_past = rec.get("past") or []
    p = normalize_runs(raw_past, as_of=ctx.get("date"))[:5]
    interval = rec.get("interval") or ""
    # 出馬表の中X週が取消・除外の日を基準にしている場合、実出走間隔として使わない。
    # 地方等の実出走は身体的な出走間隔の根拠なので、JRA戦績と区別してそのまま使う。
    interval_reliable = not raw_past or is_start(raw_past[0])
    f = {"n_past": len(p), "kyakushitsu": rec.get("kyakushitsu", ""), "interval": interval,
         "interval_reliable": interval_reliable}
    weeks = re.search(r"中(\d+)週", interval)
    f["weeks"] = (int(weeks.group(1)) if weeks else (0 if "連闘" in interval else None)) if interval_reliable else None
    if not p:
        return f
    fin = [x["chakujun"] for x in p if x["chakujun"]]
    f["last_finish"] = p[0]["chakujun"]
    f["last_margin"] = p[0]["margin"]
    f["last_ninki"] = p[0]["ninki"]
    f["last_last3f"] = p[0]["last3f"]
    f["last_class"] = p[0]["class"]
    f["last_distance"] = p[0]["distance"]
    f["last_surface"] = p[0]["surface"]
    if ctx.get("date") and p[0].get("date"):
        f["days_since_last_start"] = (datetime.date.fromisoformat(ctx["date"]) -
                                      datetime.date.fromisoformat(p[0]["date"])).days
    f["avg_finish5"] = round(sum(fin) / len(fin), 2) if fin else None
    f["best_finish5"] = min(fin) if fin else None
    f["in3_count"] = sum(1 for c in fin if c <= 3)
    f["in3_rate"] = round(f["in3_count"] / len(p), 3)
    f["double_digit_count"] = sum(1 for c in fin if c >= 10)
    # 同じ条件での実績
    same = [x for x in p if x["surface"] == ctx.get("surface")]
    f["same_surface_best"] = min([x["chakujun"] for x in same if x["chakujun"]], default=None)
    d = ctx.get("distance")
    if d:
        near = [x for x in same if x["distance"] and abs(x["distance"] - d) <= 200]
        f["near_dist_runs"] = len(near)
        f["near_dist_best"] = min([x["chakujun"] for x in near if x["chakujun"]], default=None)
        f["near_dist_in3"] = sum(1 for x in near if x["chakujun"] and x["chakujun"] <= 3)
        f["dist_change"] = (d - p[0]["distance"]) if p[0]["distance"] else None
    v = ctx.get("venue")
    if v:
        sv = [x for x in same if x["place"] == v]
        f["same_venue_runs"] = len(sv)
        f["same_venue_best"] = min([x["chakujun"] for x in sv if x["chakujun"]], default=None)
    # 上がり3Fの相対（同レース内での速さは取れないので絶対値で代用）
    l3 = [x["last3f"] for x in p if x["last3f"]]
    f["best_last3f"] = min(l3) if l3 else None
    # 不利の推定（直近3走）
    tw, tscore = [], 0.0
    for x in p[:3]:
        sc, w = trouble_score(x)
        tscore += sc
        tw += ["%s %s" % (x["date"][5:], ", ".join(w))] if w else []
    f["trouble"] = round(tscore, 2)
    f["trouble_why"] = tw
    # その競馬場での成績（勝ち鞍だけでなく3着内率も）
    v = ctx.get("venue")
    if v:
        sv = [x for x in same if x["place"] == v]
        f["same_venue_runs"] = len(sv)
        f["same_venue_in3"] = sum(1 for x in sv if x["chakujun"] and x["chakujun"] <= 3)
        f["same_venue_rate"] = round(f["same_venue_in3"] / len(sv), 3) if sv else None
    return f
