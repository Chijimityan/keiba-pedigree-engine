#!/usr/bin/env python3
"""馬場状態（良／稍重・重・不良）と長距離への適性。保存済みの戦績だけで集計する参考情報。

主予想の確率・参考評価の点数には加えない。過去レースでの検証結果は
debug/2026-10-22/going/REPORT.md（市場オッズへの上積みは確認できていない）。

  python3 scripts/going_aptitude.py build                索引を作る（キャッシュだけ。通信しない）
  python3 scripts/going_aptitude.py show <race_id> [--baba 稍重]

■ 何を数えるか
  父・母父ごとに、産駒の各出走で「3着内(1/0) − 同じ人気・頭数帯の平均3着内率」を積む。
  これを「人気補正の差」と呼ぶ。0なら市場の見込みどおり、正なら人気以上に走っている。
  道悪で正、良で0付近なら「道悪で人気以上」。能力の絶対値ではなく、市場との差を見る量。
  出走数が少ない分は 0 へ縮める（擬似出走 PRIOR_RUNS 走ぶん 0 を足す）。

■ 時点
  集計は**対象日より前の出走だけ**。netkeiba の通算統計（siredata.py）は集計時点が
  不明で、過去レースの検証に未来の産駒成績が混ざる。この索引は出走日で切れる。

■ 索引の出所（data/cache 以下の保存済みページ）
  past_*.html     netkeiba 出馬表の各馬5走＋父・母父名
  keibalab/       競馬ラボの全戦績（horse_*.json）と5代血統（blood_*.json）
  result_*.html   netkeiba の結果ページ（着順・人気・確定単勝）＋ ped_*.html の父・母父
  キャッシュに入った馬の戦績だけなので、全産駒の成績ではない。母数は画面に出す。
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
sys.path.insert(0, str(HERE))
import keibalab
import netkeiba as nk
import past as past_mod
from race_fields import JRA_VENUES, finite_number, result_status

CACHE = BASE / "data" / "cache"
INDEX = BASE / "data" / "going_runs.json"
GOINGS = ("良", "稍重", "重", "不良")
WET = ("稍重", "重", "不良")
PRIOR_RUNS = 30          # 縮小推定の強さ。産駒30走ぶんの「市場どおり」を足す
LONG_DISTANCE = 2400     # 長距離の目安（芝2400m以上）
FIELD_BUCKETS = ((8, "-8"), (12, "9-12"), (16, "13-16"), (99, "17-"))
COUNTRY = re.compile(r"\s*[(（](?:米|英|愛|仏|独|伊|加|豪|新|香|南|伯|亜|チ|UAE|智|西|日|丁|瑞|墺|波|洪|典|諾|南ア|アイルランド)[)）]\s*$")
COLUMNS = ["date", "surface", "distance", "going", "finish", "n_field", "ninki",
           "sire", "bms", "horse_id", "race_id"]


def sire_key(name):
    """父・母父名の照合キー。提供元ごとの表記差（全角・NBSP・国名）だけを吸収する。"""
    text = unicodedata.normalize("NFKC", str(name or "")).replace(" ", " ")
    text = COUNTRY.sub("", re.sub(r"\s+", " ", text).strip())
    return text.casefold()


def field_bucket(n):
    for upper, label in FIELD_BUCKETS:
        if n <= upper:
            return label
    return FIELD_BUCKETS[-1][1]


def _going(value):
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    return {"稍": "稍重", "不": "不良"}.get(value, value) if value in ("良", "稍", "稍重", "重", "不", "不良") else None


def card_going(data1, surface):
    """出馬表の発表馬場。旧形式の「馬場:稍」と平地の新形式「/ 稍 /」を読む。"""
    text = unicodedata.normalize("NFKC", str(data1 or ""))
    if "予報" in text or "予想" in text:
        return None
    labelled = re.search(r"(?:^|[\s/])馬場\s*:\s*([^/\s]+)", text)
    if labelled:
        return _going(labelled[1])
    # 天候アイコンを除いた後は馬場だけが独立した欄になる。障害は芝・ダートの両方があり得る。
    if surface not in ("芝", "ダート"):
        return None
    values = [value for field in text.split("/")[1:] if (value := _going(field))]
    return values[0] if len(values) == 1 else None


def _surface(value):
    return {"芝": "芝", "ダ": "ダート", "ダート": "ダート"}.get(unicodedata.normalize("NFKC", str(value or "")).strip())


def _run(date, surface, distance, going, finish_raw, n_field, ninki, hid, race_id, place):
    """1出走を索引の行にする。障害・地方・海外・取消除外・項目欠測は None。"""
    status = result_status(finish_raw)
    surface, going = _surface(surface), _going(going)
    distance = finite_number(distance, integer=True, positive=True)
    if (status not in ("finished", "dnf", "disqualified") or not surface or not going or not distance
            or unicodedata.normalize("NFKC", str(place or "")).strip() not in JRA_VENUES):
        return None
    finish = finite_number(finish_raw, integer=True, positive=True) if status == "finished" else None
    if status == "finished" and finish is None:
        return None
    return {"date": date, "surface": surface, "distance": distance, "going": going, "finish": finish,
            "n_field": finite_number(n_field, integer=True, positive=True),
            "ninki": finite_number(ninki, integer=True, positive=True),
            "horse_id": str(hid), "race_id": str(race_id or "")}


def _past_pages(peds, runs, stats):
    for path in sorted(CACHE.glob("past_*.html")):
        race_id = path.stem.split("_", 1)[1]
        try:
            card = past_mod.fetch(race_id)          # キャッシュがあるので通信しない
        except Exception as error:                   # 1ページの破損で索引全体を止めない
            stats["past_errors"] += 1
            stats.setdefault("past_error_examples", []).append(f"{race_id}: {error}")
            continue
        stats["past_pages"] += 1
        for horse in card.values():
            hid = horse.get("horse_id")
            if not hid:
                continue
            peds.setdefault(hid, {}).setdefault("card", (horse.get("sire"), horse.get("bms")))
            for p in horse.get("past") or []:
                row = _run(p.get("date"), p.get("surface"), p.get("distance"), p.get("baba"),
                           p.get("chakujun_raw") if p.get("chakujun_raw") not in (None, "") else p.get("chakujun"),
                           p.get("n_field"), p.get("ninki"), hid, p.get("race_id"), p.get("place"))
                if row:
                    runs.append(row)


def _keibalab_pages(peds, runs, stats):
    folder = CACHE / "keibalab"
    for path in sorted(folder.glob("horse_*.json")):
        hid = path.stem.split("_", 1)[1]
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            parsed = keibalab.parse_horse(cached["html"], hid, "2100-01-01", include_history=True)
        except Exception as error:
            stats["keibalab_errors"] += 1
            stats.setdefault("keibalab_error_examples", []).append(f"{hid}: {error}")
            continue
        stats["keibalab_pages"] += 1
        for p in parsed.get("history") or []:
            row = _run(p.get("date"), p.get("surface"), p.get("distance"), p.get("baba"),
                       p.get("chakujun_raw"), p.get("n_field"), p.get("ninki"), hid, p.get("race_id"), p.get("place"))
            if row:
                runs.append(row)
        blood = folder / f"blood_{hid}.json"
        if blood.exists():
            try:
                pedigree = keibalab.parse_pedigree(json.loads(blood.read_text(encoding="utf-8"))["html"], hid)
                peds.setdefault(hid, {})["keibalab"] = (pedigree["gen1"][0]["name"],
                                                        (pedigree["gen2"][2] or {}).get("name"))
            except Exception:
                stats["keibalab_blood_errors"] += 1


RACE_DATA = re.compile(r'<div class="RaceData01">(.*?)</div>', re.S)
VENUE_CODES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
               "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}
TITLE_DATE = re.compile(r"<title>[^<]*?(\d{4})年(\d{1,2})月(\d{1,2})日")


def _result_pages(peds, runs, stats):
    import fetch_result
    for path in sorted(CACHE.glob("result_*.html")):
        race_id = path.stem.split("_", 1)[1]
        if not re.fullmatch(r"\d{12}", race_id):
            continue
        text = path.read_bytes().decode("utf-8", "replace")
        info = nk.strip(RACE_DATA.search(text).group(1)) if RACE_DATA.search(text) else ""
        course = re.search(r"(芝|ダ|障)\s*(\d+)m", info)
        going = re.search(r"馬場\s*:\s*(\S+)", info)
        day = TITLE_DATE.search(text)
        if not (course and going and day) or course[1] == "障":
            stats["result_skipped"] += 1
            continue
        date = datetime.date(int(day[1]), int(day[2]), int(day[3])).isoformat()
        place = VENUE_CODES.get(race_id[4:6], "")
        try:
            rows = fetch_result.result(race_id)["rows"]
        except Exception:
            stats["result_errors"] += 1
            continue
        stats["result_pages"] += 1
        starters = [r for r in rows if result_status(r.get("chakujun")) != "void"]
        for r in rows:
            row = _run(date, course[1], course[2], going[1], r.get("chakujun"), len(starters), r.get("ninki"),
                       r["horse_id"], race_id, place)
            if row:
                row["odds"] = finite_number(r.get("odds"), positive=True)
                runs.append(row)
            ped = CACHE / f"ped_{r['horse_id']}.html"
            if ped.exists() and "netkeiba" not in peds.get(r["horse_id"], {}):
                try:
                    p = nk.pedigree(r["horse_id"])     # キャッシュを読むだけ
                    peds.setdefault(r["horse_id"], {})["netkeiba"] = (p["gen1"][0]["name"], (p["gen2"][2] or {}).get("name"))
                except Exception:
                    stats["ped_errors"] += 1


def _pedigree_for(entry):
    for source in ("netkeiba", "keibalab", "card"):
        sire, bms = entry.get(source) or (None, None)
        if sire:
            return sire, bms
    return None, None


def baseline_table(runs, *, as_of=None):
    """人気×頭数帯の平均3着内率。少ない枠は人気だけの率へ寄せる。"""
    if as_of is not None:
        as_of = datetime.date.fromisoformat(as_of).isoformat()
    by_pop, by_cell = {}, {}
    for r in runs:
        if as_of is not None and r["date"] >= as_of:
            continue
        if not r["ninki"] or not r["n_field"]:
            continue
        pop = min(r["ninki"], 18)
        top3 = r["finish"] is not None and r["finish"] <= 3
        for table, key in ((by_pop, str(pop)), (by_cell, f"{pop}|{field_bucket(r['n_field'])}")):
            n, t = table.get(key, (0, 0))
            table[key] = (n + 1, t + top3)
    pop_rate = {k: t / n for k, (n, t) in by_pop.items()}
    cells = {}
    for key, (n, t) in by_cell.items():
        prior = pop_rate[key.split("|")[0]]
        cells[key] = round((t + 20 * prior) / (n + 20), 5)
    return {"by_popularity": {k: round(v, 5) for k, v in pop_rate.items()}, "cells": cells,
            "scope": "before_target_date" if as_of else "whole_index_diagnostic", "as_of": as_of}


def expected_top3(baseline, ninki, n_field):
    if not ninki or not n_field:
        return None
    pop = min(ninki, 18)
    if pop > n_field:
        return None
    cell = baseline["cells"].get(f"{pop}|{field_bucket(n_field)}")
    return cell if cell is not None else baseline["by_popularity"].get(str(pop))


def build():
    stats = {k: 0 for k in ("past_pages", "past_errors", "keibalab_pages", "keibalab_errors",
                            "keibalab_blood_errors", "result_pages", "result_errors", "result_skipped", "ped_errors")}
    peds, runs = {}, []
    _past_pages(peds, runs, stats)
    _keibalab_pages(peds, runs, stats)
    _result_pages(peds, runs, stats)
    # 同じ馬・同じ日は1走。人気・頭数のそろった行を優先する。
    best = {}
    for r in runs:
        key = (r["horse_id"], r["date"])
        score = (r["ninki"] is not None) + (r["n_field"] is not None) + (r.get("odds") is not None)
        if key not in best or score > best[key][0]:
            best[key] = (score, r)
    rows, no_ped = [], 0
    for _, r in best.values():
        sire, bms = _pedigree_for(peds.get(r["horse_id"], {}))
        if not sire:
            no_ped += 1
            continue
        r["sire"], r["bms"] = sire, bms
        rows.append(r)
    rows.sort(key=lambda r: (r["date"], r["race_id"], r["horse_id"]))
    stats.update(raw_runs=len(runs), unique_runs=len(best), runs_without_pedigree=no_ped, indexed_runs=len(rows),
                 horses=len({r["horse_id"] for r in rows}), first_date=rows[0]["date"] if rows else None,
                 last_date=rows[-1]["date"] if rows else None)
    for key in [k for k in stats if k.endswith("_examples")]:
        stats[key] = stats[key][:5]
    data = {"built_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "columns": COLUMNS, "stats": stats, "baseline": baseline_table(rows),
            "runs": [[r[c] for c in COLUMNS] for r in rows]}
    tmp = INDEX.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, INDEX)
    return stats


# ---------------------------------------------------------------- 集計
_LOADED = {}


class HistoryRows(list):
    """list互換。父別の抽出後も人気補正の全父母集団と締切を失わない。"""
    def __init__(self, population, baselines):
        super().__init__()
        self.population, self.baselines = population, baselines


def _make_index(rows, *, stats, built_at, as_of=None, diagnostic_baseline=None):
    selected = [r for r in rows if as_of is None or r["date"] < as_of]
    baseline = (dict(diagnostic_baseline, scope="whole_index_diagnostic", as_of=None)
                if as_of is None and diagnostic_baseline else baseline_table(selected, as_of=as_of))
    by, baselines = {"sire": {}, "bms": {}}, {as_of: baseline}
    copies = []
    for source in selected:
        run = dict(source)
        run["expected"] = expected_top3(baseline, run["ninki"], run["n_field"])
        copies.append(run)
        for role in ("sire", "bms"):
            if run[role]:
                key = sire_key(run[role])
                if key not in by[role]:
                    by[role][key] = HistoryRows(selected, baselines)
                by[role][key].append(run)
    stats = dict(stats)
    if as_of is not None:
        dates = [r["date"] for r in selected]
        stats.update(indexed_runs=len(selected), horses=len({r["horse_id"] for r in selected}),
                     first_date=min(dates, default=None), last_date=max(dates, default=None))
    return {"by": by, "baseline": baseline, "stats": stats, "built_at": built_at, "runs": copies}


def load(path=INDEX, *, as_of=None):
    """対象日を指定すれば、期待率の母集団も同日・未来を除外。無指定は全体診断専用。"""
    if as_of is not None:
        as_of = datetime.date.fromisoformat(as_of).isoformat()
    path = Path(path)
    if not path.exists():
        return None
    stamp = path.stat().st_mtime
    if (_LOADED.get("path") == str(path) and _LOADED.get("stamp") == stamp
            and _LOADED.get("as_of") == as_of):
        return _LOADED["index"]
    data = json.loads(path.read_text(encoding="utf-8"))
    cols = {c: i for i, c in enumerate(data["columns"])}
    rows = [{c: row[i] for c, i in cols.items()} for row in data["runs"]]
    index = _make_index(rows, stats=data["stats"], built_at=data["built_at"], as_of=as_of,
                        diagnostic_baseline=data["baseline"])
    _LOADED.update(path=str(path), stamp=stamp, as_of=as_of, index=index)
    return index


def _tally(runs):
    """出走数・3着内・人気補正の差。人気が無い走は差の計算から外し、件数を別に返す。"""
    n = len(runs)
    top3 = sum(1 for r in runs if r["finish"] is not None and r["finish"] <= 3)
    priced = [r for r in runs if r.get("expected") is not None]
    observed = sum(1 for r in priced if r["finish"] is not None and r["finish"] <= 3)
    expected = sum(r["expected"] for r in priced)
    excess = observed - expected
    return {"n": n, "top3": top3, "top3_rate": round(top3 / n, 4) if n else None,
            "n_priced": len(priced), "expected_top3": round(expected, 2),
            "excess_top3": round(excess, 2),
            # 縮小推定：擬似出走 PRIOR_RUNS 走ぶん「市場どおり(差0)」を足して割る
            "excess_rate": round(excess / (len(priced) + PRIOR_RUNS), 4)}


def condition_profile(runs, *, surface, as_of, going=None, long_distance=False):
    """対象日前・同じ路面の産駒戦績を、条件内と条件外（比較の基準）に分けて集計する。"""
    population = getattr(runs, "population", runs)
    baselines = getattr(runs, "baselines", {})
    if as_of not in baselines:
        baselines[as_of] = baseline_table(population, as_of=as_of)
    baseline = baselines[as_of]
    pool = [dict(r, expected=expected_top3(baseline, r["ninki"], r["n_field"]))
            for r in runs if r["surface"] == surface and r["date"] < as_of]
    if long_distance:
        inside = [r for r in pool if r["distance"] >= LONG_DISTANCE]
        outside = [r for r in pool if r["distance"] < LONG_DISTANCE]
        label = f"{surface}{LONG_DISTANCE}m以上"
    else:
        wanted = WET if going in (None, "道悪") else (going,)
        inside = [r for r in pool if r["going"] in wanted]
        outside = [r for r in pool if r["going"] == "良"]
        label = f"{surface}{'・'.join(wanted)}"
    a, b = _tally(inside), _tally(outside)
    return {"label": label, "baseline_label": f"{surface}良" if not long_distance else f"{surface}{LONG_DISTANCE}m未満",
            "inside": a, "outside": b,
            # 条件内で人気以上に走る度合いから、条件外の度合いを引く（父全体の過小評価を除く）
            "difference": round(a["excess_rate"] - b["excess_rate"], 4)}


def ancestor_profiles(index, name, role, *, surface, as_of, going):
    runs = index["by"][role].get(sire_key(name), []) if index and name else []
    return {"name": name, "role": role, "matched_runs": sum(r["date"] < as_of for r in runs),
            "going": condition_profile(runs, surface=surface, as_of=as_of, going=going),
            "long": condition_profile(runs, surface=surface, as_of=as_of, long_distance=True)}


def own_record(history, *, surface, as_of, baseline):
    """馬自身の対象日前のJRA平地戦績を馬場別に数える。人気補正の差も添える。"""
    if (not baseline or baseline.get("scope") != "before_target_date"
            or not baseline.get("as_of") or baseline["as_of"] > as_of):
        baseline = None
    rows = []
    for p in history or []:
        row = _run(p.get("date"), p.get("surface"), p.get("distance"), p.get("baba"),
                   p.get("chakujun_raw") if p.get("chakujun_raw") not in (None, "") else p.get("chakujun"),
                   p.get("n_field"), p.get("ninki"), "", p.get("race_id"), p.get("place"))
        if row and row["surface"] == surface and row["date"] < as_of:
            row["expected"] = expected_top3(baseline, row["ninki"], row["n_field"]) if baseline else None
            row["race_name"] = p.get("race_name")
            row["class"] = p.get("class")
            row["place"] = unicodedata.normalize("NFKC", str(p.get("place") or "")).strip()
            rows.append(row)
    by_going = {g: _tally([r for r in rows if r["going"] == g]) for g in GOINGS}
    wet = [r for r in rows if r["going"] in WET]
    return {"surface": surface, "starts": len(rows), "by_going": by_going, "wet": _tally(wet),
            "wet_records": [{k: r.get(k) for k in ("date", "place", "race_name", "class", "distance", "going", "finish",
                                                   "ninki", "n_field", "race_id")}
                            for r in sorted(wet, key=lambda r: r["date"], reverse=True)]}


def for_race(race, date, *, context, going=None, histories=None, index=None):
    """API用。horse key → {own, sire, bms}。採点しない。

    going は馬場の想定（良/稍重/重/不良）。None なら道悪全体（稍重・重・不良）を見る。
    histories は key → 全履歴（race_evidence の検証済み履歴）。無い馬は保存近走を使う。
    """
    surface = context.get("surface")
    as_of = datetime.date.fromisoformat(str(date)).isoformat()
    if index is None:
        index = load(as_of=as_of)
    elif index and index.get("baseline", {}).get("as_of") != as_of:
        # 注入済み索引も全期間のexpectedをそのまま使わない。
        rows = index.get("runs")
        if rows is None:
            rows = list({(r["horse_id"], r["date"]): r
                         for runs in index["by"]["sire"].values() for r in runs}.values())
        index = _make_index(rows, stats=index["stats"], built_at=index["built_at"], as_of=as_of)
    result = {"as_of": as_of, "surface": surface, "going": going, "affects_prediction": False,
              "index": None, "horses": {}}
    if index:
        s = index["stats"]
        result["index"] = {"built_at": index["built_at"], "runs": s.get("indexed_runs"), "horses": s.get("horses"),
                           "first_date": s.get("first_date"), "last_date": s.get("last_date"), "prior_runs": PRIOR_RUNS}
    if surface not in ("芝", "ダート"):
        result["reason"] = "平地の芝・ダート以外は集計しない"
        return result
    for h in race.get("horses") or []:
        key = h.get("key") or h.get("horse_id")
        pd = h.get("pedigree") or {}
        g1 = pd.get("gen1") or [None, None]
        g2 = pd.get("gen2") or [None] * 4
        sire = (g1[0] or {}).get("name")
        bms = (g2[2] or {}).get("name") if len(g2) > 2 else None
        history = (histories or {}).get(key)
        source = "full_history" if history is not None else "saved_recent"
        own = own_record(history if history is not None else h.get("past"), surface=surface, as_of=as_of,
                         baseline=index["baseline"] if index else None)
        own["source"] = source
        result["horses"][key] = {
            "own": own,
            "sire": ancestor_profiles(index, sire, "sire", surface=surface, as_of=as_of, going=going) if index else None,
            "bms": ancestor_profiles(index, bms, "bms", surface=surface, as_of=as_of, going=going) if index else None,
        }
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("build", "show"))
    ap.add_argument("race_id", nargs="?")
    ap.add_argument("--baba", choices=GOINGS)
    a = ap.parse_args()
    if a.cmd == "build":
        print(json.dumps(build(), ensure_ascii=False, indent=1))
        return
    import api
    import race_evidence
    f, race = api.race_file(a.race_id)
    if not race:
        sys.exit("未取得のレース")
    date = os.path.basename(os.path.dirname(f))
    import engine
    ctx = engine.race_context(race, date)
    histories = {}
    for h in race["horses"]:
        full, cached, _ = race_evidence._history(h, date, CACHE)
        if cached:
            histories[h.get("key") or h["horse_id"]] = full["past"]
    res = for_race(race, date, context=ctx, going=a.baba, histories=histories)
    for h in race["horses"]:
        x = res["horses"][h.get("key") or h["horse_id"]]
        own, s, b = x["own"], x["sire"], x["bms"]
        wet = own["wet"]
        print("%-12s 自身:道悪%d走3着内%d  父%s 道悪差%+.3f(%d走) 長距離差%+.3f(%d走) | 母父%s 道悪差%+.3f(%d走)" % (
            h["name"], wet["n"], wet["top3"], s["name"], s["going"]["difference"], s["going"]["inside"]["n"],
            s["long"]["difference"], s["long"]["inside"]["n"], b["name"], b["going"]["difference"], b["going"]["inside"]["n"]))


if __name__ == "__main__":
    main()
