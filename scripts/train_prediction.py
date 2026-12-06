#!/usr/bin/env python3
"""保存済み生近走の時系列学習・検証。通信も既存台帳の書換えもしない。

python3 scripts/train_prediction.py --output debug/2026-10-26/empirical
--candidate data/models/raw-form-v1.json は研究用モデルを別途保存する明示指定。
結果は既知期間の診断。本番採用はせず、次回の発走前記録へ比較モデルを供給する。
"""
import argparse
import collections
import contextlib
import hashlib
import json
import math
from pathlib import Path
import random
import re
import socket
from unittest.mock import patch

import empirical_model as model
import engine
import evaluate_predictions as ep
import fetch_result
import going_aptitude as ga
import netkeiba as nk
import past
from race_fields import finite_number, result_status

ROOT = Path(__file__).resolve().parents[1]
FOLDS = (("2026-09-05", {"2026-09-05", "2026-09-06"}),
         ("2026-09-12", {"2026-09-12", "2026-09-13"}),
         ("2026-10-03", {"2026-10-03", "2026-10-04"}),
         ("2026-10-18", {"2026-10-18", "2026-10-24", "2026-10-25"}))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def offline(url, key, encoding, force=False):
    if force:
        raise ValueError("研究中の再取得は禁止")
    return (ROOT / "data/cache" / key).read_bytes().decode(encoding, "replace")


@contextlib.contextmanager
def no_network():
    with patch.object(nk, "fetch", offline), patch.object(socket.socket, "connect", side_effect=RuntimeError("network prohibited")):
        yield


def label_rows(result):
    if result.get("provisional"):
        raise ValueError("速報結果")
    rows = [r for r in result["rows"] if result_status(r["chakujun"]) != "void"]
    if len(rows) < 5 or any(result_status(r["chakujun"]) == "unknown" for r in rows):
        raise ValueError("頭数不足または結果不明")
    if sum(str(r["chakujun"]) == "1" for r in rows) != 1:
        raise ValueError("単一勝者以外")
    if any(finite_number(r.get("odds"), positive=True) is None or float(r["odds"]) < 1 for r in rows):
        raise ValueError("全出走馬の確定単勝が必要")
    if len({r["horse_id"] for r in rows}) != len(rows):
        raise ValueError("結果ID重複")
    return rows


def win_payouts(result):
    p = result["payout"]["単勝"]
    if len(p["result"]) != len(p["payout"]):
        raise ValueError("払戻不整合")
    return {u: int(re.sub(r"[^0-9]", "", v)) for u, v in zip(p["result"], p["payout"])}


def raw_dataset():
    out, rejected = [], []
    for path in sorted((ROOT / "data/cache").glob("past_*.html")):
        rid = path.stem[5:]
        if not re.fullmatch(r"\d{12}", rid) or rid[4:6] == "04":
            continue
        try:
            nk.check_jra(rid)
            result_path = ROOT / "data/cache" / ("result_" + rid + ".html")
            text = result_path.read_text(encoding="utf-8")
            day = ga.TITLE_DATE.search(text)
            if not day:
                raise ValueError("開催日不明")
            date = f"{day[1]}-{int(day[2]):02d}-{int(day[3]):02d}"
            card, records, result = nk.shutuba(rid), past.fetch(rid), fetch_result.result(rid)
            # 未確定ページの馬番欄は並び順の仮番号。近走の結合は馬IDで行う。
            by_horse_id = {rec["horse_id"]: rec for rec in records.values()}
            if len(by_horse_id) != len(records):
                raise ValueError("近走の馬ID重複")
            ctx = engine.race_context(card, date)
            if ctx["surface"] not in ("芝", "ダート"):
                raise ValueError("平地以外")
            result_rows = label_rows(result)
            card_map = {h["horse_id"]: h for h in card["horses"]}
            if len(card_map) != len(card["horses"]) or set(card_map) != {h["horse_id"] for h in result["rows"]}:
                raise ValueError("出馬表と全結果のID集合不一致")
            pays, hs = win_payouts(result), []
            for r in result_rows:
                h = card_map[r["horse_id"]]
                rec = by_horse_id[h["horse_id"]]
                if (rec["horse_id"] != h["horse_id"] or r["umaban"] != h["umaban"]
                        or len({engine.norm(x["name"]) for x in (r, h, rec)}) != 1):
                    raise ValueError("近走・カード・結果の馬ID/馬名/馬番不一致")
                hs.append({"horse_id": h["horse_id"], "umaban": h["umaban"], "name": h["name"],
                           "x": model.features(rec, ctx), "odds": float(r["odds"]),
                           "finish": finite_number(r["chakujun"], integer=True, positive=True)
                           if result_status(r["chakujun"]) == "finished" else None,
                           "payout": pays.get(h["umaban"], 0)})
            total = sum(1 / h["odds"] for h in hs)
            for h in hs:
                h["p"] = 1 / h["odds"] / total
            out.append({"race_id": rid, "date": date, "context": ctx, "horses": hs,
                        "provider": "netkeiba_cached_raw", "odds_source": "final_diagnostic_only",
                        "source_sha256": {p.name: digest(p) for p in (path, result_path,
                            ROOT / "data/cache" / ("shutuba_" + rid + ".html"))}})
        except (ValueError, KeyError, TypeError, OSError) as error:
            rejected.append({"race_id": rid, "reason": str(error)})
    return sorted(out, key=lambda r: (r["date"], r["race_id"])), rejected


def locked_dataset():
    paths = [p for p in sorted((ROOT / "ledger/locked").glob("*.json"))
             if json.loads(p.read_text()).get("schema_version") == 2]
    selected, rejected = ep.select_snapshots(paths)
    latest = {}
    for e in selected.values():
        rid = e["race"]["race_id"]
        if rid not in latest or e["locked_at"] > latest[rid]["locked_at"]:
            latest[rid] = e
    rows = []
    for rid, e in sorted(latest.items()):
        if rid[4:6] == "04":
            continue
        try:
            saved = e["race"]
            a = saved["analysis"]
            if a["context"]["surface"] not in ("芝", "ダート"):
                continue
            result = fetch_result.result(rid)
            ep.match_result(saved, result)
            actual = {h["horse_id"]: h for h in label_rows(result)}
            active = [h for h in a["horses"] if h["runner_status"] == "entered"]
            if {h["horse_id"] for h in active} != set(actual):
                raise ValueError("保存後の取消あり。結果で次点へ差替えずレースを別記")
            odds = {h["horse_id"]: h["odds_at_lock"] for h in saved["horses"]}
            if any(not model.number(odds[h["horse_id"]]) or odds[h["horse_id"]] < 1 for h in active):
                raise ValueError("保存時オッズ不完全")
            pays, hs = win_payouts(result), []
            total = sum(1 / odds[h["horse_id"]] for h in active)
            for h in active:
                r = actual[h["horse_id"]]
                hs.append({"horse_id": h["horse_id"], "umaban": h["umaban"], "name": h["name"],
                           "x": model.features(h, a["context"]), "odds": odds[h["horse_id"]],
                           "p": 1 / odds[h["horse_id"]] / total, "payout": pays.get(h["umaban"], 0),
                           "finish": finite_number(r["chakujun"], integer=True, positive=True)
                           if result_status(r["chakujun"]) == "finished" else None})
            rows.append({"race_id": rid, "date": a["context"]["date"], "horses": hs,
                         "provider": "locked_keibalab_raw", "odds_source": "at_lock",
                         "locked_at": e["locked_at"], "source": e["file"], "source_sha256": digest(e["file"])})
        except (ValueError, KeyError, TypeError, OSError) as error:
            rejected.append({"race_id": rid, "reason": str(error)})
    return rows, rejected


def score(race, probs):
    hs = race["horses"]
    winner = next(i for i, h in enumerate(hs) if h["finish"] == 1)
    rank = sorted(range(len(hs)), key=lambda i: (-probs[i], int(hs[i]["umaban"])))
    best = hs[rank[0]]
    return {"date": race["date"], "race_id": race["race_id"],
            "logloss": -math.log(max(probs[winner], 1e-300)),
            "brier": sum((q - (i == winner)) ** 2 for i, q in enumerate(probs)),
            "top1_win": int(best["finish"] == 1),
            "top1_top3": int(best["finish"] is not None and best["finish"] <= 3),
            "winner_in_top3": int(winner in rank[:3]), "stake": 100, "return": best["payout"],
            "top_horse_id": best["horse_id"], "probabilities": dict(zip((h["horse_id"] for h in hs), probs))}


def aggregate(rows):
    if not rows:
        return {"races": 0}
    return {"races": len(rows), **{k: sum(r[k] for r in rows) / len(rows)
                for k in ("logloss", "brier", "top1_win", "top1_top3", "winner_in_top3")},
            "stake": sum(r["stake"] for r in rows), "return": sum(r["return"] for r in rows),
            "profit": sum(r["return"] - r["stake"] for r in rows),
            "recovery_percent": sum(r["return"] for r in rows) / sum(r["stake"] for r in rows) * 100}


def paired(base, candidate):
    if [(x["date"], x["race_id"]) for x in base] != [(x["date"], x["race_id"]) for x in candidate]:
        raise ValueError("比較対象が不一致")
    days = collections.defaultdict(list)
    for a, b in zip(base, candidate):
        days[a["date"]].append(b["logloss"] - a["logloss"])
    rng = random.Random(20261026)
    keys = sorted(days)
    samples = []
    for _ in range(5000):
        draw = [v for _ in keys for v in days[rng.choice(keys)]]
        samples.append(sum(draw) / len(draw))
    samples.sort()
    return {"logloss_diff_negative_is_better": sum(sum(v) for v in days.values()) / len(base),
            "date_block_bootstrap_95": [samples[124], samples[4874]], "date_blocks": len(days),
            "caution": "開催日が少なく、既知結果を用いた探索診断。未使用開催の実績ではない"}


def evaluate(raw, locked):
    forecasts = {"market": [], "raw_residual": [], "raw_only": []}
    fold_reports = []
    for before, dates in FOLDS:
        train = [r for r in raw if r["date"] < before]
        test = [r for r in raw if r["date"] in dates]
        if not train or not test:
            raise ValueError("固定foldに学習/検証データがない")
        fitted = {name: model.fit(train, use_market=(name == "raw_residual")) for name in ("raw_residual", "raw_only")}
        values = {k: [] for k in forecasts}
        for r in test:
            values["market"].append(score(r, [h["p"] for h in r["horses"]]))
            for name, fit in fitted.items():
                values[name].append(score(r, model.predict(r, fit)))
        for name, v in values.items():
            forecasts[name].extend(v)
        fold_reports.append({"train_through": max(r["date"] for r in train), "train_races": len(train),
                             "test_dates": sorted(dates), "test_races": len(test), "models": fitted,
                             "metrics": {k: aggregate(v) for k, v in values.items()}})
    # 保存時の別provider・実オッズでの診断。10月より前だけで固定学習し直す。
    locked_models = {name: model.fit([r for r in raw if r["date"] < "2026-10-03"],
                        use_market=(name == "raw_residual")) for name in ("raw_residual", "raw_only")}
    lock_scores = {k: [] for k in forecasts}
    for r in locked:
        lock_scores["market"].append(score(r, [h["p"] for h in r["horses"]]))
        for name, fit in locked_models.items():
            lock_scores[name].append(score(r, model.predict(r, fit)))
    metrics = {k: {"all_folds": aggregate(v), "by_date": {d: aggregate([r for r in v if r["date"] == d])
               for d in sorted({r["date"] for r in v})}} for k, v in forecasts.items()}
    comparisons = {k: paired(forecasts["market"], forecasts[k]) for k in ("raw_residual", "raw_only")}
    base, candidate = metrics["market"]["all_folds"], metrics["raw_residual"]["all_folds"]
    checks = {"logloss_ci_upper_below_zero": comparisons["raw_residual"]["date_block_bootstrap_95"][1] < 0,
              "brier_not_worse": candidate["brier"] <= base["brier"],
              "top1_win_not_worse": candidate["top1_win"] >= base["top1_win"],
              "at_least_100_test_races": candidate["races"] >= 100,
              "unseen_prospective_validation": False}
    return {"folds": fold_reports, "metrics": metrics, "comparisons": comparisons,
            "locked": {"models": locked_models, "metrics": {k: aggregate(v) for k, v in lock_scores.items()},
                       "comparisons": {k: paired(lock_scores["market"], lock_scores[k]) for k in ("raw_residual", "raw_only")}},
            "acceptance_checks": checks,
            "approved_for_live": False, "active_model": "market-baseline-v1",
            "reason": "既知結果の診断と発走前の未使用開催評価を区別。生特徴学習を自動で主予想へ採用しない"}, {"raw": forecasts, "locked": lock_scores}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="debug/2026-10-26/empirical")
    parser.add_argument("--candidate")
    args = parser.parse_args()
    directory = (ROOT / args.output).resolve()
    if not directory.is_relative_to(ROOT):
        raise ValueError("出力はアプリ配下のみ")
    directory.mkdir(parents=True, exist_ok=True)
    def write(name, value):
        (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False))
    with no_network():
        raw, rejected = raw_dataset()
        locked, lock_rejected = locked_dataset()
    write("dataset.json", raw)
    write("locked-dataset.json", locked)
    report, predictions = evaluate(raw, locked)
    report.update(raw_races=len(raw), raw_horses=sum(len(r["horses"]) for r in raw),
                  by_date=dict(collections.Counter(r["date"] for r in raw)), rejected=rejected,
                  locked_races=len(locked), locked_rejected=lock_rejected,
                  code_sha256={name: digest(ROOT / "scripts" / name) for name in ("empirical_model.py", "train_prediction.py", "race_fields.py")},
                  dataset_sha256=digest(directory / "dataset.json"))
    write("evaluation.json", report); write("predictions.json", predictions)
    if args.candidate:
        path = (ROOT / args.candidate).resolve()
        if not path.is_relative_to(ROOT):
            raise ValueError("モデル出力はアプリ配下のみ")
        fitted = model.fit(raw)
        fitted.update(code_sha256=digest(ROOT / "scripts/empirical_model.py"), dataset_sha256=report["dataset_sha256"],
                      evaluation_sha256=digest(directory / "evaluation.json"), independent_edge_validated=False,
                      diagnostic_gate=report["acceptance_checks"],
                      validation_status="rejected_on_diagnostic" if not all(report["acceptance_checks"].values()) else "research_only")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as fp:
            json.dump(fitted, fp, ensure_ascii=False, indent=2, allow_nan=False)
    print(json.dumps({k: report[k] for k in ("raw_races", "raw_horses", "by_date", "metrics", "comparisons", "locked", "approved_for_live")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
