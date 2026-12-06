"""調教（追い切り）を取る。

  race.netkeiba.com/race/oikiri.html?race_id=...&type=1

公開時刻に注意:
  GIレース   … レース前々日13時
  それ以外   … レース前日13時
したがって当日のレースは前日13時を過ぎないと空になる。**過去レースは常に取れる**ので、
「好走した時の調教」を集めるのは今すぐできる。

短評（TrainingReview_Cell）とA〜D評価は、各場メイン・東西主場の特別・新馬に限って付く。
条件戦ではタイムだけになる。
"""
import os, re, sys, html

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk


def txt(x):
    x = re.sub(r"<!--.*?-->", " ", x or "", flags=re.S)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip()


def _work_row(tr):
    """1本ぶんの追い切り。ラップは <ul class="TrainingTimeDataList"> の <li> に入る。"""
    day = re.search(r'<td[^>]*class="Training_Day"[^>]*>(.*?)</td>', tr, re.S)
    if not day:
        return None
    cells = [txt(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
    laps, splits = [], []
    for li in re.findall(r"<li[^>]*>(.*?)</li>",
                         (re.search(r'<ul class="TrainingTimeDataList">(.*?)</ul>', tr, re.S) or
                          re.match("", "")).group(1) if re.search(r'<ul class="TrainingTimeDataList">', tr) else "",
                         re.S):
        base = txt(re.sub(r'<span class="RapTime">.*?</span>', "", li, flags=re.S))
        sp = re.search(r'<span class="RapTime">(.*?)</span>', li, re.S)
        laps.append(base)
        splits.append(txt(sp.group(1)).strip("()") if sp else "")
    load = re.search(r'<td[^>]*class="TrainingLoad"[^>]*>(.*?)</td>', tr, re.S)
    crit = re.search(r'<td[^>]*class="Training_Critic"[^>]*>(.*?)</td>', tr, re.S)
    rank = re.search(r'<td[^>]*class="Rank_[^"]*"[^>]*>\s*([A-E])\s*</td>', tr)
    awase = [c for c in cells if "併せ" in c or "先着" in c]
    return {
        "date": txt(day.group(1)),
        "course": cells[1] if len(cells) > 1 else "",
        "baba": next((c for c in cells if c in ("良", "稍", "重", "不")), ""),
        "rider": cells[3] if len(cells) > 3 else "",
        "laps": [x for x in laps if x and x != "-"],
        "splits": [x for x in splits if x],
        "stance": txt(load.group(1)) if load else "",
        "partner": " / ".join(awase),
        "note": txt(crit.group(1)) if crit else "",
        "grade": rank.group(1) if rank else "",
    }


def fetch(race_id, force=False):
    """{馬番: {horse_id, name, critic, rank, works:[...]}} を返す。
    works は新しい順の追い切り。"""
    nk.check_jra(race_id)
    s = nk.fetch("https://race.netkeiba.com/race/oikiri.html?race_id=%s&type=1" % race_id,
                 "oikiri_%s.html" % race_id, "utf-8", force=force)
    if "OikiriDataHead1" not in s:
        return {}
    # OikiriDataHead1 が1頭の先頭行。次の OikiriDataHead1 までが1頭ぶん
    # 1頭ぶんは <td class="Horse_Info"> から次の Horse_Info まで。
    # OikiriDataHead1 で切ると、馬名セルを持たない行から始まる馬を落とす。
    parts = re.split(r'(?=<td[^>]*class="Horse_Info)', s)
    out = {}
    for ch in parts[1:]:
        hid = re.search(r"db\.netkeiba\.com/horse/(\w+)", ch)
        if not hid:
            continue
        # 馬番は Horse_Info の前にあるので、分割片の直前を見る
        idx = parts.index(ch)
        prev = parts[idx - 1] if idx > 0 else ""
        uma = (re.findall(r'<td[^>]*class="Umaban"[^>]*>\s*(\d+)\s*</td>', prev) or [None])[-1]
        uma = re.match(r"(\d+)", uma) if uma else None
        nm = re.search(r'<div class="Horse_Name"><a[^>]*>(.*?)</a>', ch, re.S)
        review = re.search(r'<td[^>]*class="TrainingReview_Cell"[^>]*>(.*?)</td>', ch, re.S)
        works = []
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", ch, re.S):
            w = _work_row(tr)
            if w:
                works.append(w)
        key = uma.group(1) if uma else str(len(out) + 1)
        out[key] = {
            "horse_id": hid.group(1), "umaban": key,
            "name": txt(nm.group(1)) if nm else "",
            "critic": txt(review.group(1)) if review else "",
            "rank": works[0]["grade"] if works else "",
            "works": works,
        }
    return out


def for_horse(race_id, horse_id):
    """そのレースの調教から、指定の馬のぶんだけ取り出す"""
    d = fetch(race_id)
    for v in d.values():
        if v["horse_id"] == horse_id:
            return v
    return None
