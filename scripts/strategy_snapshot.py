"""発走前の選別・買い目・実組オッズを不変保存する（取得・購入はしない）。

build() は解析/組オッズの実行時刻を呼出元から受け取る。now はテスト用の時計注入。
save() は完成JSONをhard linkで公開し、上書き・締切通過・途中書込みを防ぐ。
価格が揃っても独自の予測優位性は証明されないので、全記録は金額0の研究用。
"""
import copy
import datetime as dt
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import lock_predictions
import participation

VERSION = "strategy-snapshot-v1"
JST = dt.timezone(dt.timedelta(hours=9))
ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / "ledger" / "strategy_snapshots"
SIZES = {"1": 1, "4": 2, "5": 2, "6": 2, "7": 3, "8": 3}
ORDERED = {"6", "8"}
MAX_ODDS_AGE_SECONDS = 300


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False).encode("utf-8")


def digest(value):
    return hashlib.sha256(_json(value)).hexdigest()


def _time(value, *, official=False):
    if isinstance(value, str):
        try:
            value = dt.datetime.fromisoformat(value)
        except ValueError:
            raise ValueError("日時が不正") from None
    if not isinstance(value, dt.datetime):
        raise ValueError("日時が必要")
    if value.tzinfo is None or value.utcoffset() is None:
        if not official:
            raise ValueError("取得時刻にはタイムゾーンが必要")
        value = value.replace(tzinfo=JST)  # netkeiba official_datetimeはJST表記
    return value.astimezone(JST)


def _now(now):
    return _time(now() if callable(now) else now) if now is not None else dt.datetime.now(JST)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _number_key(value):
    if not isinstance(value, str) or not value.isdigit() or str(int(value)) != value or not 1 <= int(value) <= 18:
        raise ValueError("馬番が未確定または不正")
    return value


def _runners(analysis):
    horses = analysis.get("horses") or []
    ids, keys, nums, runners = set(), set(), set(), {}
    for h in horses:
        hid, key = h.get("horse_id"), h.get("key")
        if not isinstance(hid, str) or not hid or hid in ids or not isinstance(key, str) or not key or key in keys:
            raise ValueError("馬ID/keyが欠落または重複")
        ids.add(hid); keys.add(key)
        if h.get("runner_status") not in ("entered", "cancelled", "excluded"):
            raise ValueError("出走状態が未確認")
        num = _number_key(h.get("umaban"))
        if num in nums:
            raise ValueError("馬番が重複")
        nums.add(num)
        if h["runner_status"] == "entered":
            if not _number(h.get("odds")) or h["odds"] < 1:
                raise ValueError("全出走馬の単勝オッズが必要")
            runners[num] = hid
    if len(runners) < 3:
        raise ValueError("出走馬が不足")
    return runners


def _combos(rows, code, runners, field):
    out = {}
    if not isinstance(rows, list) or not rows:
        raise ValueError("買い目が必要")
    for row in rows:
        nums = row.get(field) if field else row
        if not isinstance(nums, list) or len(nums) != SIZES[code]:
            raise ValueError("式別と買い目頭数が不一致")
        nums = [_number_key(x) for x in nums]
        if len(set(nums)) != len(nums) or any(x not in runners for x in nums):
            raise ValueError("買い目に不出走馬・未知馬・同一馬が含まれる")
        key = tuple(nums if code in ORDERED else sorted(nums, key=int))
        if key in out:
            raise ValueError("買い目が重複")
        out[key] = row
    return out


def _odds_time(value, completed, deadline):
    when = _time(value, official=True)
    if when > completed or when >= deadline or when.date() != deadline.date():
        raise ValueError("オッズ発表時刻が取得/発走時刻と不整合")
    return when


def build(analysis, plans, combo_observations, *, post_at, analysis_started_at,
          analysis_completed_at, now=None):
    """研究記録を作る。observationsは{plan_index,response,started_at,completed_at}の列。

    responseにはcmd_combosの既存項目に加えrunner_map={馬番:horse_id}が必要。
    不完全/欠落した組価格はholdとして保存する。別カード・別買い目・確定結果は拒否。
    """
    captured = _now(now)
    deadline, started, completed = map(_time, (post_at, analysis_started_at, analysis_completed_at))
    if not started <= completed <= captured < deadline or captured.date() != deadline.date():
        raise ValueError("発走前に解析・記録を完了する必要がある")
    rid = analysis.get("race_id")
    if (not isinstance(rid, str) or len(rid) != 12 or not rid.isdigit()
            or rid[4:6] not in {f"{i:02d}" for i in range(1, 11)} or rid[4:6] == "04"
            or rid[:4] != str(deadline.year)):
        raise ValueError("対象は新潟以外のJRA")
    ctx = analysis.get("context") or {}
    if ctx.get("surface") not in ("芝", "ダート") or ctx.get("date") != deadline.date().isoformat():
        raise ValueError("開催日・平地条件が不一致")
    if analysis.get("error") or analysis.get("result"):
        raise ValueError("解析失敗・結果ありの記録は不可")
    card = analysis.get("card_update") or {}
    if card.get("status") != "current" or not card.get("sha256"):
        raise ValueError("当日の出馬表更新の証跡が必要")
    card_at = _time(card.get("fetched_at"))
    if card_at > completed or (captured - card_at).total_seconds() > MAX_ODDS_AGE_SECONDS:
        raise ValueError("出馬表の取得時刻が不整合または古い")
    runners = _runners(analysis)
    odds_meta = analysis.get("odds_meta") or {}
    if odds_meta.get("status") != "middle":
        raise ValueError("単勝は発売中の実オッズが必要")
    win_at = _odds_time(odds_meta.get("official_datetime"), completed, deadline)
    reasons = []
    if (captured - win_at).total_seconds() > MAX_ODDS_AGE_SECONDS:
        reasons.append("単勝オッズの発表時刻が古い")
    plans = copy.deepcopy(list(plans))
    expected = []
    for plan in plans:
        code = str(plan.get("type"))
        if code not in SIZES:
            raise ValueError("複勝・対象外式別は保存しない")
        combos = _combos(plan.get("combos"), code, runners, None)
        if plan.get("points", len(combos)) != len(combos):
            raise ValueError("点数が不一致")
        expected.append((code, combos))
        plan["horse_id_combos"] = [[runners[n] for n in key] for key in combos]
    observations, seen = [], set()
    for source in combo_observations:
        i = source.get("plan_index")
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < len(plans) or i in seen:
            raise ValueError("plan_indexが不正または重複")
        seen.add(i)
        obs_start, obs_end = map(_time, (source.get("started_at"), source.get("completed_at")))
        if not started <= obs_start <= obs_end <= captured:
            raise ValueError("組オッズの取得開始/完了時刻が不整合")
        response = source.get("response") or {}
        code, combos = expected[i]
        if response.get("race_id") != rid or str(response.get("type")) != code:
            raise ValueError("別レース・別式別の組オッズ")
        if response.get("runner_map") != runners:
            raise ValueError("解析と組オッズの出走馬集合/馬番が不一致")
        if response.get("card_sha256") != card["sha256"]:
            raise ValueError("解析と組オッズの出馬表が不一致")
        got = _combos(response.get("combos"), code, runners, "horses")
        if set(got) != set(combos) or response.get("points") != len(got):
            raise ValueError("選定した買い目と取得した組オッズが不一致")
        status = response.get("odds_status")
        if status == "result":
            raise ValueError("確定オッズを発走前記録へ混ぜない")
        published = None
        if response.get("official_datetime"):
            published = _odds_time(response["official_datetime"], obs_end, deadline)
        priced = (status == "middle" and published is not None
                  and (captured - published).total_seconds() <= MAX_ODDS_AGE_SECONDS
                  and all(_number(x.get("odds")) and x["odds"] >= 1 for x in got.values()))
        observations.append({"plan_index": i, "started_at": obs_start.isoformat(),
            "completed_at": obs_end.isoformat(), "official_datetime": published.isoformat() if published else None,
            "prices_complete": priced, "response": copy.deepcopy(response),
            "response_sha256": digest(response),
            "price_check": participation.price_check(list(got.values()), status) if code in ("1", "4", "6") and priced else None})
        if not priced:
            reasons.append(f"型{i + 1}の発売中価格/発表時刻が不完全または古い")
    for i in set(range(len(plans))) - seen:
        reasons.append(f"型{i + 1}の組オッズ未取得")
    decision = (analysis.get("participation") or {}).get("decision")
    if decision == "pass" or not plans:
        decision = "pass"
        reasons.extend((analysis.get("participation") or {}).get("reasons") or ["候補なし"])
    else:
        decision = "hold"
    manifest = lock_predictions.model_manifest()
    out = {"schema_version": 1, "version": VERSION, "race_id": rid,
        "post_at": deadline.isoformat(), "analysis_started_at": started.isoformat(),
        "analysis_completed_at": completed.isoformat(), "captured_at": captured.isoformat(),
        "analysis": copy.deepcopy(analysis), "analysis_sha256": digest(analysis),
        "runner_map": runners, "plans": plans, "observations": observations,
        "model_files": manifest, "model_id": digest(manifest),
        "decision": decision, "reasons": reasons, "stake_yen": 0,
        "independent_edge_validated": False, "note": "金額0の発走前研究記録。購入許可・利益実証ではない"}
    out["content_sha256"] = digest(out)
    return out


def save(snapshot, *, directory=None, now=None):
    """締切・ハッシュを再確認して完成記録だけを公開。既存パスは上書きしない。"""
    recorded = _now(now)
    deadline = _time(snapshot.get("post_at"))
    if not _time(snapshot.get("captured_at")) <= recorded < deadline:
        raise ValueError("保存前に発走時刻を通過した")
    data = copy.deepcopy(snapshot)
    content_hash = data.pop("content_sha256", None)
    if not content_hash or digest(data) != content_hash:
        raise ValueError("記録内容がbuild後に変更された")
    if lock_predictions.model_manifest() != data["model_files"]:
        raise ValueError("記録作成中にモデル・資料が変更された")
    data["content_sha256"] = content_hash
    record = {"schema_version": 1, "recorded_at": recorded.isoformat(), "snapshot": data}
    payload = _json(record)
    directory = Path(directory) if directory is not None else DIRECTORY
    if not directory.resolve().is_relative_to(ROOT):
        raise ValueError("保存先はアプリ配下のみ")
    directory.mkdir(parents=True, exist_ok=True)
    stamp = _time(data["captured_at"]).strftime("%Y%m%d_%H%M%S_%f")
    path = directory / f"{data['race_id']}_{stamp}_{content_hash[:12]}.json"
    fd, staging = tempfile.mkstemp(prefix=".strategy-", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(payload)
            fp.flush()
            os.fsync(fp.fileno())
        if _now(now) >= deadline:
            raise ValueError("書込み中に発走時刻を通過した")
        os.link(staging, path)
    finally:
        os.unlink(staging)
    return {"path": str(path), "sha256": hashlib.sha256(payload).hexdigest(),
            "decision": data["decision"], "stake_yen": 0}
