"""2026-10-04毎日王冠だけの、ユーザー仮説と実績の参考照合。

通信・採点・印・確率の変更は行わない。負の結果は確認済みの全JRA履歴に
限ってunmatched。部分履歴や順位欠測はunknownとし、推測で埋めない。
"""
import datetime
import hashlib
import json
from pathlib import Path
import re
import tomllib

import keibalab as kb
from race_fields import canonical_class, finite_number, normalize_runs, result_status

BASE = Path(__file__).resolve().parents[1]
TARGET_DATE = "2026-10-04"
TARGET_RACE = "202605040211"
SOURCE_ID = "user-mainichi-okan-20261003"
SOURCE_FILE = "sources/user/2026-10-03-mainichi-okan.md"
RULE_FILE = BASE / "rules/mainichi_okan_20261004.toml"
WARNING = ("ユーザー提供の未検証の定性的情報。全項目は参考照合で、確率・配点・印へ反映しません。"
           "実績は対象日前のJRAのみ。海外GIは未照合。過去の上がりと今回の上がり予測は別です。")


def race_name(value):
    text = kb.norm(value)
    return re.sub(r"\s*\((?:G(?:III|II|I|[123])|J[.]?G(?:III|II|I|[123])|L|OP)\)\s*$", "", text)


def _history(horse, date, cache_dir):
    path = Path(cache_dir) / "keibalab" / ("horse_" + str(horse.get("horse_id", "")) + ".json")
    error = None
    try:
        cached = json.loads(path.read_text())
        source = cached["html"]
        if cached.get("source") != "keibalab" or hashlib.sha256(source.encode()).hexdigest() != cached.get("sha256"):
            raise ValueError("全履歴キャッシュの取得元・ハッシュを確認できない")
        parsed = kb.parse_horse(source, horse["horse_id"], date, horse.get("name"), include_history=True)
        records = normalize_runs(parsed["history"], as_of=date)
        return records, {"complete_jra_history": True, "source": "keibalab_cached_full_history",
                         "source_url": cached.get("url"), "fetched_at": cached.get("fetched_at"),
                         "sha256": cached["sha256"], "as_of": date, "n_starts": len(records),
                         "excluded_void": sum(result_status(r.get("chakujun_raw")) == "void" for r in parsed["history"]),
                         "excluded_non_jra": parsed["excluded_non_jra"],
                         "excluded_at_or_after": parsed["excluded_at_or_after"]}
    except (OSError, ValueError, KeyError, TypeError) as exc:
        error = str(exc)
    records = normalize_runs(horse.get("past") or [], as_of=date)
    return records, {"complete_jra_history": False, "source": "saved_partial_history",
                     "as_of": date, "n_starts": len(records),
                     "limitation": "保存された近走だけ。生涯の該当実績なしとは判定できません。",
                     "cache_error": error}


def _evidence(run, **extra):
    return {key: run.get(key) for key in
            ("date", "race_id", "race_name", "class", "place", "surface", "distance",
             "chakujun", "chakujun_raw", "last3f", "source_url")} | extra


def _check(identifier, label, status, evidence=(), reason=None):
    return {"id": identifier, "label": label, "status": status,
            "evidence": list(evidence), "reason": reason, "affects_prediction": False}


def _exists(identifier, label, records, complete, predicate):
    matched, unknown = [], []
    for run in records:
        value = predicate(run)
        if value is True:
            matched.append(_evidence(run))
        elif value is None:
            unknown.append(_evidence(run))
    if matched:
        return _check(identifier, label, "matched", matched)
    if unknown or not complete:
        return _check(identifier, label, "unknown", unknown,
                      "履歴または判定項目が不足しているため、該当なしとは断定できません。")
    return _check(identifier, label, "unmatched", reason="対象日前の全JRA出走履歴に該当実績なし。")


def _gi_top2(run):
    if run.get("surface") not in ("芝", "ダート"):
        return False
    grade = canonical_class(run.get("race_name"), run.get("class"))
    if grade != "GI":
        return False
    finish = run.get("chakujun")
    if finish is None and run.get("result_status", result_status(run.get("chakujun_raw"))) in ("dnf", "disqualified", "void"):
        return False
    return finish <= 2 if finish is not None else None


def _participation(run, names):
    if race_name(run.get("race_name")) not in names:
        return False
    status = run.get("result_status", result_status(run.get("chakujun_raw")))
    if status == "unknown":
        return None
    return status != "void"


def _turf33(run):
    if run.get("surface") != "芝" or run.get("result_status") != "finished":
        return False
    value = finite_number(run.get("last3f"), positive=True)
    return 33.0 <= value < 34.0 if value is not None else None


def _cached_last3f_rank(run, horse_id, cache_dir):
    """実績の明示順位、または全頭の確定上がりから競争順位を計算する。

    部分出走表、色/classの番号、時計なし、対象馬不一致から順位を推測しない。
    """
    rank = finite_number(run.get("last3f_rank"), integer=True, positive=True)
    if rank is not None:
        return rank, "戦績の明示された上がり順位"
    path = Path(cache_dir) / ("result_" + str(run.get("race_id", "")) + ".html")
    try:
        page = kb.Page(path.read_text()).root
    except (OSError, ValueError):
        return None, "上がり順位・全頭確定結果のキャッシュなし"
    table = next(page.find("table", id="All_Result_Table"), None)
    if table is None or any(table.find(cls="Bokashi_Img")) or any(table.find(cls="ResultFlash")):
        return None, "全頭の確定結果を確認できない"
    header = next((node for node in kb.table_rows(table) if node.direct("th")), None)
    columns = [kb.norm(x.text()) for x in header.direct("th")] if header else []
    if columns.count("後3F") != 1:
        return None, "確定結果の上がり列を確認できない"
    time_column = columns.index("後3F")
    rows, target = [], None
    for node in kb.table_rows(table):
        if "HorseList" not in node.attrs.get("class", "").split():
            continue
        cells = node.direct("td")
        rank_cell = next((x for x in cells if "Result_Num" in x.attrs.get("class", "").split()), None)
        if rank_cell is None:
            return None, "結果の着順欄が欠測"
        status = result_status(rank_cell.text())
        if status == "void":
            continue
        if status != "finished":
            return None, "全出走馬の確定上がりを比較できない"
        link = next((x for x in node.find("a") if re.search(r"db\.netkeiba\.com/horse/\w+", x.attrs.get("href", ""))), None)
        hid = re.search(r"db\.netkeiba\.com/horse/(\w+)", link.attrs["href"]) if link else None
        time_cell = cells[time_column] if len(cells) == len(columns) else None
        value = finite_number(time_cell.text(), positive=True) if time_cell else None
        if hid is None or value is None:
            return None, "馬IDまたは上がりタイムの欠測"
        rows.append((hid[1], value))
        if hid[1] == horse_id:
            target = (value, finite_number(rank_cell.text(), integer=True, positive=True))
    expected = finite_number(run.get("n_field"), integer=True, positive=True)
    if expected is None or len(rows) != expected or len({r[0] for r in rows}) != len(rows):
        return None, "結果の全出走馬集合を確認できない"
    previous_time = finite_number(run.get("last3f"), positive=True)
    if target is None or target[1] != run.get("chakujun") or previous_time is None or abs(target[0] - previous_time) > .05:
        return None, "対象馬の着順・上がりが戦績と一致しない"
    return 1 + sum(value < target[0] for _, value in rows), "全頭確定結果の上がりタイムから順位計算（同タイムは同順位）"


def _epsom(records, complete, horse_id, cache_dir):
    matched, unknown, evidence = [], [], []
    for run in records:
        if race_name(run.get("race_name")) not in ("エプソムC", "エプソムカップ"):
            continue
        finish = run.get("chakujun")
        if finish is None:
            unknown.append(_evidence(run, detail="着順不明"))
            continue
        if finish > 2:
            evidence.append(_evidence(run, detail="連対条件に非該当"))
            continue
        rank, source = _cached_last3f_rank(run, horse_id, cache_dir)
        item = _evidence(run, last3f_rank=rank, last3f_rank_source=source)
        if rank is not None and source.startswith("全頭確定結果"):
            path = Path(cache_dir) / ("result_" + str(run["race_id"]) + ".html")
            item.update(last3f_rank_source_url="https://race.netkeiba.com/race/result.html?race_id=" + str(run["race_id"]),
                        last3f_rank_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        if rank is None:
            unknown.append(item)
        elif rank <= 3:
            matched.append(item)
        else:
            evidence.append(item)
    if matched:
        return _check("epsom_top2_fast3", "エプソムC連対・上がり3位以内", "matched", matched)
    if unknown or not complete:
        return _check("epsom_top2_fast3", "エプソムC連対・上がり3位以内", "unknown", unknown + evidence,
                      "連対歴と上がり順位の両方を確認できる資料が不足。")
    return _check("epsom_top2_fast3", "エプソムC連対・上がり3位以内", "unmatched", evidence)


def _pedigree_cell(horse, generation, position):
    values = (horse.get("pedigree") or {}).get(generation)
    return values[position] if values and len(values) > position else None


def _blood_check(horse, identifier, label, generation, position, aliases, path):
    cell = _pedigree_cell(horse, generation, position)
    if not cell or not cell.get("name"):
        return _check(identifier, label, "unknown", reason="血統表の該当位置が未取得。")
    name = cell["name"]
    matched = kb.name_key(name).casefold() in {kb.name_key(x).casefold() for x in aliases}
    return _check(identifier, label, "matched" if matched else "unmatched",
                  [{"path": path, "name": name, "source_url": cell.get("source_url")}])


def for_race(race, date, *, cache_dir=None):
    """対象レースのみ参考照合を返す。raceと馬・戦績を変更しない。"""
    date = datetime.date.fromisoformat(date).isoformat()
    if date != TARGET_DATE or race.get("race_id") != TARGET_RACE or kb.norm(race.get("race_name", "")) != "毎日王冠":
        return None
    cache_dir = Path(cache_dir) if cache_dir is not None else BASE / "data/cache"
    result = {"race_id": TARGET_RACE, "date": date, "source_id": SOURCE_ID,
              "source_file": SOURCE_FILE, "title": "毎日王冠・ユーザー提供の参考条件",
              "warning": WARNING, "affects_prediction": False, "horses": {}}
    rules = tomllib.loads(RULE_FILE.read_text(encoding="utf-8"))["rule"]
    result["claims"] = [{"id": r["id"], "claim": r["claim"], "missing": [r["missing"]],
                         "status": r["status"], "effect": r["effect"], "confidence": r["confidence"]}
                        for r in rules]
    for horse in race.get("horses") or []:
        key = horse.get("key") or horse.get("horse_id")
        if not key or key in result["horses"]:
            raise ValueError("参考条件の馬IDが未取得または重複")
        records, coverage = _history(horse, date, cache_dir)
        complete = coverage["complete_jra_history"]
        gi = _exists("jra_gi_top2", "JRA平地GI連対歴", records, complete, _gi_top2)
        checks = [gi, _exists("turf33", "芝で33秒台の上がり実績", records, complete, _turf33)]
        for identifier, label, names in (
                ("yasuda_participation", "安田記念への出走経験", ("安田記念",)),
                ("nhk_participation", "NHKマイルCへの出走経験", ("NHKマイルC", "NHKマイルカップ", "NHKマイル")),
                ("takarazuka_participation", "宝塚記念への出走経験（提供情報では注意）", ("宝塚記念",))):
            checks.append(_exists(identifier, label, records, complete,
                                  lambda r, names=names: _participation(r, names)))
        checks.append(_epsom(records, complete, str(horse.get("horse_id", "")), cache_dir))
        style = kb.norm(horse.get("kyakushitsu", ""))
        if style not in ("逃", "先", "差", "追"):
            front = _check("front_gi_condition", "逃げ・先行馬のGI連対条件", "unknown",
                           [{"running_style_raw": style}], "脚質の明確な表記がないため判定しません。")
        elif style in ("逃", "先"):
            front = _check("front_gi_condition", "逃げ・先行馬のGI連対条件", gi["status"],
                           [{"running_style": style}] + gi["evidence"], "取得済み脚質とJRA GI実績の照合のみ。")
        else:
            front = _check("front_gi_condition", "逃げ・先行馬のGI連対条件", "unmatched",
                           [{"running_style": style}], "取得済み脚質が逃げ・先行ではありません。")
        checks += [front,
                   _blood_check(horse, "deep_direct_sire", "直父ディープインパクト", "gen1", 0,
                                ("ディープインパクト", "Deep Impact"), "父（gen1[0]）"),
                   _blood_check(horse, "storm_cat_bms", "母父ストームキャット", "gen2", 2,
                                ("ストームキャット", "Storm Cat"), "母→父（gen2[2]）")]
        checks.append(_check("tokyo1800_fit", "東京芝1800の戦績・距離適性", "unknown",
                             [_evidence(r) for r in records if r.get("place") == "東京" and r.get("surface") == "芝" and r.get("distance") == 1800],
                             "戦績は表示しますが、1800適性や秋天での苦戦の定量基準は未提示。"))
        checks.append(_check("takarazuka_rebound", "宝塚記念組のマイラー巻き返し例外", "unknown",
                             [_evidence(r) for r in records if race_name(r.get("race_name")) == "宝塚記念" or (r.get("surface") == "芝" and r.get("distance") == 1600)],
                             "2200が長過ぎたことや巻き返しを戦績だけで断定しません。"))
        result["horses"][key] = {"key": key, "horse_id": horse.get("horse_id"), "name": horse.get("name"),
                                 "history": coverage, "checks": checks}
    return result
