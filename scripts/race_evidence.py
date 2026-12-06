"""取得済み過去走から、格・距離・競馬場の事実を比較する。採点・通信なし。

for_race(race, date, context=...)のhorsesをkeyで参照できる。履歴の欠落を
通算成績や血統から補完せず、0件を生涯の実績なしとは解釈しない。
"""
import datetime
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from race_fields import JRA_VENUES, canonical_class, finite_number, norm, normalize_runs, result_status
import keibalab

BASE = Path(__file__).resolve().parents[1]

GRADED = frozenset(("GI", "GII", "GIII"))
FIELDS = ("date", "race_id", "race_name", "class", "place", "surface", "distance",
          "chakujun", "chakujun_raw", "result_status", "n_field", "last3f", "margin",
          "passage", "baba", "source", "source_url")
WARNING = "取得済みのJRA履歴による事実比較です。各馬の集計範囲を確認してください。予測優位性を示すものではなく、確率・配点・印を変更しません。"


def _surface(value):
    return {"芝": "芝", "ダ": "ダート", "ダート": "ダート", "障": "障害", "障害": "障害",
            "障芝": "障害", "障ダ": "障害", "障芝ダ": "障害"}.get(norm(value))


def _context(race, supplied):
    ctx = supplied if isinstance(supplied, dict) else race.get("context") or {}
    d1 = norm(race.get("data1"))
    match = re.search(r"(?:^|/)\s*(障(?:芝(?:[・/]?ダ)?|ダ|害)?|芝|ダート|ダ)\s*(\d+)\s*m", d1)
    surface = _surface(ctx.get("surface", race.get("surface")))
    if surface is None and match:
        surface = "障害" if match[1].startswith("障") else _surface(match[1])
    distance = finite_number(ctx.get("distance", race.get("distance")), integer=True, positive=True)
    if distance is None and match:
        distance = int(match[2])
    venue = norm(ctx.get("venue", race.get("venue")))
    if not venue:
        found = re.findall(r"(?:^|\s)(" + "|".join(sorted(JRA_VENUES)) + r")(?=\s|\d+日目|$)", norm(race.get("data2")))
        venue = found[0] if len(set(found)) == 1 else ""
    return {"surface": surface, "distance": distance, "venue": venue if venue in JRA_VENUES else None}


def _url(value):
    if not isinstance(value, str):
        return None
    try:
        parts = urlsplit(value)
        return value if parts.scheme in ("http", "https") and parts.hostname else None
    except ValueError:
        return None


def _records(horse, date):
    """入力の欠測・不正値を理由別に数え、実出走の正規化コピーを返す。"""
    excluded = dict.fromkeys(("invalid_record", "invalid_date", "at_or_after", "non_jra", "void",
                              "obstacle", "unknown_status", "duplicate", "conflicting_duplicate"), 0)
    original = horse.get("past")
    original = original if isinstance(original, (list, tuple)) else []
    rows, blocked = {}, set()
    for source in original:
        if not isinstance(source, dict):
            excluded["invalid_record"] += 1
            continue
        try:
            day = datetime.date.fromisoformat(str(source.get("date", "")))
        except (ValueError, TypeError):
            excluded["invalid_date"] += 1
            continue
        if day.isoformat() >= date:
            excluded["at_or_after"] += 1
            continue
        grade = canonical_class(source.get("race_name"), source.get("class"))
        rid = norm(source.get("race_id"))
        bad_id = bool(re.fullmatch(r"\d{12}", rid) and not 1 <= int(rid[4:6]) <= 10)
        if norm(source.get("place")) not in JRA_VENUES or grade.startswith("Jpn") or bad_id:
            excluded["non_jra"] += 1
            continue
        surface = _surface(source.get("surface"))
        if surface == "障害" or grade.startswith("J.G"):
            excluded["obstacle"] += 1
            continue
        raw = source.get("chakujun_raw")
        if raw is None or norm(raw) == "":
            raw = source.get("chakujun")
        # 正規化済みの中止・失格・取消という明示情報も保持する。
        if raw is None or norm(raw) == "":
            raw = {"dnf": "中止", "disqualified": "失格", "void": "取消"}.get(source.get("result_status"))
        status = result_status(raw)
        if status == "void":
            excluded["void"] += 1
            continue
        if status == "unknown":
            excluded["unknown_status"] += 1
            continue
        prepared = dict(source, date=day.isoformat(), chakujun_raw=raw)
        row = normalize_runs([prepared], as_of=date)[0]
        row.update(place=norm(source.get("place")), surface=surface, race_id=rid or None)
        identity = rid or (row["date"], row["place"], norm(row.get("race_name")), surface, row["distance"])
        if identity in blocked:
            excluded["conflicting_duplicate"] += 1
            continue
        if identity in rows:
            previous = rows[identity]
            keys = ("date", "place", "surface", "distance", "class", "chakujun", "result_status")
            if all(row.get(k) == previous.get(k) for k in keys):
                excluded["duplicate"] += 1
            else:
                excluded["conflicting_duplicate"] += 2
                del rows[identity]
                blocked.add(identity)
            continue
        rows[identity] = row
    return sorted(rows.values(), key=lambda r: (r["date"], r.get("race_id") or ""), reverse=True), excluded, len(original)


def _evidence(row, provenance):
    data = {key: row.get(key) for key in FIELDS}
    data["source_url"] = _url(row.get("source_url")) or _url(provenance.get("url"))
    return data


def _summary(label, rows, *, available=True, reason=None, unknown=0):
    # 判定項目が欠測の走があるなら、0件を『該当なし』にしない。
    known = available and (bool(rows) or not unknown)
    finishes = [r["chakujun"] for r in rows if r["chakujun"] is not None]
    if unknown:
        reason = f"判定項目が欠測の{unknown}走あり。確認できた実績の件数です。"
    return {"label": label, "status": "available" if known else "unavailable", "reason": reason,
            "unknown_criteria": unknown, "counts_are_minimum": bool(unknown),
            "starts": len(rows) if known else None, "wins": sum(f == 1 for f in finishes) if known else None,
            "top2": sum(f <= 2 for f in finishes) if known else None,
            "top3": sum(f <= 3 for f in finishes) if known else None,
            "best_finish": min(finishes) if known and finishes else None,
            "dnf": sum(r["result_status"] == "dnf" for r in rows) if known else None,
            "disqualified": sum(r["result_status"] == "disqualified" for r in rows) if known else None,
            "records": rows}


def _history(horse, date, cache_dir):
    """ID・馬名・取得元・ハッシュを照合した全履歴。失敗時は保存近走へ戻す。"""
    if cache_dir is None:
        return horse, None, None
    try:
        hid = str(horse.get("horse_id") or "")
        if not re.fullmatch(r"\d{10}", hid) or not horse.get("name"):
            raise ValueError("馬ID・馬名が未確認")
        path = Path(cache_dir) / "keibalab" / f"horse_{hid}.json"
        cached = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(cached, dict) or not isinstance(cached.get("html"), str):
            raise ValueError("全履歴キャッシュのHTML形式が不正")
        html = cached["html"]
        if (cached.get("source") != "keibalab"
                or cached.get("url") != f"https://www.keibalab.jp/db/horse/{hid}/"
                or hashlib.sha256(html.encode()).hexdigest() != cached.get("sha256")):
            raise ValueError("全履歴キャッシュの取得元・ハッシュが不一致")
        parsed = keibalab.parse_horse(html, hid, date, horse["name"], include_history=True)
        return dict(horse, past=parsed["history"]), cached, None
    except (OSError, ValueError, KeyError, TypeError) as error:
        return horse, None, str(error)


def horse_evidence(horse, date, *, context, cache_dir=None):
    """保存された過去走の範囲で1頭の事実を返す。入力は変更しない。"""
    date = datetime.date.fromisoformat(str(date)).isoformat()
    context = _context({}, context)
    key = norm(horse.get("key")) or norm(horse.get("horse_id"))
    if not key:
        raise ValueError("実績比較のkey/horse_idが未取得")
    history, cached, cache_error = _history(horse, date, cache_dir)
    rows, excluded, provided = _records(history, date)
    provenance = horse.get("horse_data_provenance") or {}
    provenance = provenance if isinstance(provenance, dict) else {}
    past_source = provenance.get("past") or {}
    past_source = past_source if isinstance(past_source, dict) else {}
    if cached:
        past_source = cached
    flat = [r for r in rows if r["surface"] in ("芝", "ダート")]
    surface = context["surface"]
    same = [_evidence(r, past_source) for r in flat if r["surface"] == surface]
    surface_known = surface in ("芝", "ダート")
    unknown_surface = sum(r["surface"] is None for r in rows)
    scope = (f"対象日前の取得済み全JRA履歴（平地{len(flat)}走、{surface or '路面未確認'}{len(same)}走）" if cached
             else f"保存された直近{len(flat)}走の範囲（JRA平地、{surface or '路面未確認'}{len(same)}走）")
    usable = surface_known and bool(rows)
    reason = None if usable else ("対象の平地路面が未確認。" if not surface_known else "対象日前の実出走履歴が未取得。")

    def group(label, predicate, field=None, available=True):
        unknown = unknown_surface + sum(r.get(field) in (None, "") for r in same) if field else unknown_surface
        selected = [r for r in same if predicate(r)]
        return _summary(label, selected, available=usable and available, reason=reason if not usable else None, unknown=unknown)

    groups = {
        "gi": group("GI", lambda r: r["class"] == "GI", "class"),
        "graded": group("重賞（GI・GII・GIII）", lambda r: r["class"] in GRADED, "class"),
    }
    for threshold in (2200, 2400, 2600):
        groups[f"distance_{threshold}_plus"] = group(f"{threshold}m以上", lambda r, t=threshold: r["distance"] is not None and r["distance"] >= t, "distance")
    venue, distance = context["venue"], context["distance"]
    groups["same_venue"] = group("同競馬場", lambda r: r["place"] == venue, available=venue is not None)
    groups["same_distance"] = group("同距離", lambda r: r["distance"] == distance, "distance", distance is not None)
    groups["same_course"] = group("同競馬場・同距離", lambda r: r["place"] == venue and r["distance"] == distance, "distance", venue is not None and distance is not None)
    for identifier, absent in (("same_venue", venue is None), ("same_distance", distance is None), ("same_course", venue is None or distance is None)):
        if absent:
            groups[identifier]["reason"] = "対象の競馬場または距離が未確認。"
    recent = same[:5]
    counts = {}
    for record in recent:
        grade = record["class"] or "不明"
        counts[grade] = counts.get(grade, 0) + 1
    return {"key": key, "horse_id": horse.get("horse_id"), "umaban": horse.get("umaban"), "name": horse.get("name"),
            "affects_prediction": False,
            "coverage": {"source": "keibalab_cached_full_history" if cached else "saved_past", "as_of": date,
                         "complete_history": bool(cached), "cache_error": cache_error,
                         "provided_rows": provided, "usable_starts": len(rows), "jra_flat_starts": len(flat),
                         "same_surface_starts": len(same), "unknown_surface_starts": unknown_surface,
                         "scope_label": scope, "excluded": excluded,
                         "limitation": ("取得時点の競馬ラボ掲載JRA履歴です。地方・海外・対象日以降は含みません。" if cached
                                        else "直近N走など保存された履歴だけです。生涯の該当実績なしとは断定できません。")
                                       + "取消・除外は分母外、中止・失格は実出走の分母内です。",
                         "past_source_url": _url(past_source.get("url")), "past_fetched_at": past_source.get("fetched_at"),
                         "past_sha256": past_source.get("sha256")},
            "groups": groups,
            "class_summary": {"label": "直近5走のクラス内訳", "scope_label": f"保存された同路面の直近{len(recent)}走の範囲",
                              "status": "available" if usable else "unavailable", "reason": reason,
                              "starts": len(recent) if usable else None, "counts": counts, "records": recent}}


def for_race(race, date, *, context=None, cache_dir=BASE / "data/cache"):
    """API/UI用。horseのkeyを保持し、空馬番を辞書のキーにしない。"""
    date = datetime.date.fromisoformat(str(date)).isoformat()
    ctx = _context(race, context)
    result = {"race_id": race.get("race_id"), "as_of": date, "context": ctx,
              "affects_prediction": False, "warnings": [WARNING], "horses": {}}
    ids = set()
    for horse in race.get("horses") or []:
        evidence = horse_evidence(horse, date, context=ctx, cache_dir=cache_dir)
        key, hid = evidence["key"], norm(evidence["horse_id"])
        if key in result["horses"] or (hid and hid in ids):
            raise ValueError("実績比較のkey/horse_idが重複")
        result["horses"][key] = evidence
        if hid:
            ids.add(hid)
    return result
