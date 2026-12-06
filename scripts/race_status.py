"""出馬表と市場の準備状態。登録段階の掲載頭数を出走頭数と呼ばない。"""
import math

import prediction


def _number(value, upper):
    text = str(value or "")
    return text.isascii() and text.isdigit() and 1 <= int(text) <= upper


def for_race(race, odds, odds_meta=None, card_update=None):
    horses = race.get("horses") or []
    active = [h for h in horses if prediction.active(h)]
    counts = {"listed": len(horses), "planned": len(active),
              "cancelled": sum(h.get("runner_status") == "cancelled" for h in horses),
              "excluded": sum(h.get("runner_status") == "excluded" for h in horses),
              "unknown": sum(h.get("runner_status", "entered") not in
                             ("entered", "cancelled", "excluded") for h in horses)}
    numbers = [h.get("umaban") for h in active]
    valid_numbers = bool(numbers) and all(_number(u, 18) for u in numbers)
    valid_numbers = valid_numbers and len({int(u) for u in numbers}) == len(numbers)
    frames = bool(active) and all(_number(h.get("waku"), 8) for h in active)
    keys = [h.get("key") or h.get("horse_id") for h in horses]
    identities = bool(keys) and all(keys) and len(set(keys)) == len(keys)
    missing_numbers = bool(active) and any(not h.get("umaban") for h in active)
    if counts["unknown"] or not identities:
        phase, label = "unknown", "出馬表の確認が必要"
    elif missing_numbers or not frames or race.get("waku_confirmed") is False:
        phase, label = "unconfirmed", "登録・枠順未確定"
    elif not valid_numbers:
        phase, label = "unknown", "馬番の確認が必要"
    else:
        phase, label = "card_ready", "出馬表・枠順確定"
    count_label = (f"出走予定{len(active)}頭" if phase == "card_ready"
                   else f"掲載{len(horses)}頭（出走未確定）")
    withdrawn = counts["cancelled"] + counts["excluded"]
    if withdrawn:
        count_label += f" ／ 取消{counts['cancelled']}頭・除外{counts['excluded']}頭"
    status = (odds_meta or {}).get("status")
    odds_label = {"yoso": "予想オッズ（市場実測ではありません）", "middle": "当日オッズ",
                  "result": "確定オッズ（結果）"}.get(status, "オッズ未取得・未発売")
    values = [(odds.get(u) or {}).get("odds") for u in numbers]
    complete = set(odds) == set(numbers) and bool(values) and all(
        not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v) and v >= 1
        for v in values)
    reason = None
    if (card_update or {}).get("status") in ("error", "mismatch"):
        reason = (card_update or {}).get("reason") or "出馬表を更新できませんでした。再同期してください。"
    elif phase != "card_ready":
        reason = "出走馬・馬番・枠順が未確認のため、期待値の試算は出馬表確定後です。"
    elif status == "yoso":
        reason = "予想オッズは市場実測ではないため、期待値の試算は発売後です。"
    elif status not in ("middle", "result") or not complete:
        reason = "全出走馬の有効な市場オッズが揃うまで、期待値の試算を保留します。"
    notes = []
    if phase != "card_ready":
        notes.append("掲載馬は出走確定馬とは限りません。最終的な出走馬・馬番・枠順を再確認してください。")
    if phase == "unconfirmed":
        notes.append("展開表示は掲載馬の脚質からの仮説です。出走馬確定や当日の馬場で変わります。")
    return {"phase": phase, "label": label, "counts": counts, "count_label": count_label,
            "numbers_confirmed": bool(valid_numbers), "waku_confirmed": bool(frames),
            "odds_label": odds_label, "ev_available": reason is None, "ev_reason": reason,
            "notes": notes}
