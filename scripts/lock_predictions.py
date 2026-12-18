#!/usr/bin/env python3
"""発走前に予想を確定保存する。後出しを防ぐための記録。

  python3 scripts/lock_predictions.py 20260912

保存先: ledger/locked/<日付>_<保存時刻>.json
レース結果が出たあと score_locked.py で答え合わせする。
"""
import os, sys, json, glob, subprocess, datetime, hashlib, re, uuid, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BASE = os.path.expanduser("~/keiba")
import netkeiba as nk
import prediction
JST = datetime.timezone(datetime.timedelta(hours=9))


def model_manifest():
    """後から別の配点・資料版と混ぜて集計しないための指紋。"""
    files = []
    for pattern in ('scripts/*.py', 'rules/*.toml', 'data/stallions/*.json',
                    'data/stallion_profiles.json', 'data/sire_stats.json', 'data/md_joint.json',
                    'data/popularity_top3.json', 'data/jockey_names.json', 'data/models/*.json'):
        files.extend(glob.glob(os.path.join(BASE, pattern)))
    hashes = {}
    for path in sorted(set(files)):
        with open(path, 'rb') as fp:
            hashes[os.path.relpath(path, BASE)] = hashlib.sha256(fp.read()).hexdigest()
    return hashes


def post_datetime(date, post):
    if not re.fullmatch(r'\d{2}:\d{2}', post or ''):
        return None
    try:
        return datetime.datetime.strptime(date + ' ' + post, '%Y%m%d %H:%M').replace(tzinfo=JST)
    except ValueError:
        return None


def md_rows(analysis, completed):
    """保存時も有効な比較結果だけを馬ID・key・馬番の3つで照合する。"""
    result = analysis.get("md_forecast") or {}
    if not result or (analysis.get("odds_meta") or {}).get("status") != "middle":
        return {}
    try:
        if not datetime.datetime.fromisoformat(result["at"]) <= completed < datetime.datetime.fromisoformat(result["valid_until"]):
            return {}
        runners = {h["key"]:(h["horse_id"], h["umaban"]) for h in analysis["horses"] if prediction.active(h)}
        entries = {x["key"]:x for x in result["entries"]}
        if len(entries) != len(result["entries"]) or {k:(x["horse_id"], x["umaban"]) for k,x in entries.items()} != runners:
            return {}
        meta = {k:result[k] for k in ("version", "probability_version", "ticket", "at", "valid_until")}
        return {k:dict(x, **meta) for k,x in entries.items()}
    except (ValueError, KeyError, TypeError):
        return {}


def lock(date):
    """発走前・解析完了のレースだけを保存し、結果を辞書で返す（画面・CLI共通）。

    戻り値: {"path": 保存先 or None, "n_races": 件数, "races": 保存した各レース, "skipped": [(R, 名前, 発走, 理由)]}
    時刻の取得順は main() 時代と同じ（テストが順番を固定して検証している）。
    """
    datetime.datetime.strptime(date, '%Y%m%d')
    now = datetime.datetime.now(JST)
    manifest = model_manifest()
    rl = {r["race_id"]: r for r in nk.race_list(date)}
    d = "%s-%s-%s" % (date[:4], date[4:6], date[6:8])
    locked, skipped = [], []
    for f in sorted(glob.glob(os.path.join(BASE, "races", d, "*.json"))):
        if f.endswith(("_predicted.json", "_result.json")):
            continue
        with open(f, 'rb') as fp:
            input_bytes = fp.read()
        race_input = json.loads(input_bytes)
        rid = race_input["race_id"]
        nk.check_jra(rid)
        meta = rl.get(rid, {})
        post = meta.get("time", "")
        # **発走済みのレースは保存しない。** 後出しになるため。
        deadline = post_datetime(date, post)
        started = datetime.datetime.now(JST)
        if deadline is None or started >= deadline:
            skipped.append((meta.get("R"), meta.get("name"), post,
                            "発走時刻不明" if deadline is None else "発走済み"))
            continue
        r = subprocess.run([sys.executable, os.path.join(HERE, "api.py"), "analyze", rid],
                           capture_output=True, text=True)
        try:
            a = json.loads(r.stdout)
        except Exception:
            skipped.append((meta.get("R"), meta.get("name"), post, "解析失敗"))
            continue
        if isinstance(a.get('prediction'), dict) and not a['prediction'].get('ready'):
            skipped.append((meta.get("R"), meta.get("name"), post,
                            "主予想保留: " + (a['prediction'].get('reason') or 'オッズ未取得')))
            continue
        if (r.returncode or a.get('error') or a.get('race_id') != rid or not a.get('horses')
                or any(not h.get('horse_id') or not h.get('key') or
                       (prediction.active(h) and not h.get('ai')) for h in a['horses'])
                or len({h['horse_id'] for h in a['horses']}) != len(a['horses'])
                or len({h['key'] for h in a['horses']}) != len(a['horses'])):
            skipped.append((meta.get("R"), meta.get("name"), post, "解析結果が不完全"))
            continue
        with open(f, 'rb') as fp:
            unchanged = input_bytes == fp.read()
        if not unchanged or model_manifest() != manifest:
            skipped.append((meta.get("R"), meta.get("name"), post, "解析中に入力・モデルが更新された"))
            continue
        completed = datetime.datetime.now(JST)
        if completed >= deadline:
            skipped.append((meta.get("R"), meta.get("name"), post, "解析中に発走時刻を通過"))
            continue
        md = md_rows(a, completed)
        locked.append({
            "race_id": rid, "kaisai": meta.get("kaisai"), "R": meta.get("R"),
            "race_name": a.get("race_name") or meta.get("name"), "post_time": post,
            "post_at": deadline.isoformat(), "analysis_started_at": started.isoformat(),
            "locked_at": completed.isoformat(),
            "input_sha256": hashlib.sha256(input_bytes).hexdigest(),
            "input": race_input, "analysis": a,
            "thin": a.get("thin"), "horse_data_source": a.get("horse_data_source", "legacy"),
            "prediction": a.get("prediction"),
            "context": a.get("context"),
            "horses": [{"key": h["key"], "horse_id": h["horse_id"], "umaban": h["umaban"], "name": h["name"],
                        "odds_at_lock": h.get("odds"),
                        "win_ninki": h.get("win_ninki"),
                        "p_win_at_lock": h.get("p_model"),
                        "runner_status": h.get("runner_status", "entered"),
                        "reference_form": h.get("form_ai"),
                        **({"md_forecast": md[h["key"]]} if h["key"] in md else {}),
                        **({"md_effect": h["md_effect"]} if h.get("md_effect") else {}),
                        **({"md_distance_trial": h["md_distance_trial"]} if h.get("md_distance_trial") else {}),
                        "mark": (h.get("ai") or {}).get("mark", ""),
                        "pts": (h.get("ai") or {}).get("pts"),
                        "kill": (h.get("ai") or {}).get("kill", 0),
                        "why": (h.get("ai") or {}).get("why", []),
                        "hits": [x["id"] for x in h.get("hits", [])]}
                       for h in a.get("horses", [])],
        })
    if not locked:
        return {"path": None, "n_races": 0, "races": [], "skipped": skipped}
    out = {
        "schema_version": 2,
        "date": date,
        "started_at": now.isoformat(),
        "locked_at": datetime.datetime.now(JST).isoformat(),
        "note": "各レースのlocked_atが発走前であることを確認。過去の予想・資料版は書き換えない。",
        "model_files": manifest,
        "n_races": len(locked),
        "races": locked,
        "skipped": skipped,
    }
    od = os.path.join(BASE, "ledger", "locked")
    os.makedirs(od, exist_ok=True)
    path = os.path.join(od, "%s_%s_%s.json" % (date, now.strftime("%H%M%S_%f"), uuid.uuid4().hex[:8]))
    payload = json.dumps(out, ensure_ascii=False, indent=1)
    fd, staging = tempfile.mkstemp(prefix='.prediction-', dir=od)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fp:
            fp.write(payload)
            fp.flush()
            os.fsync(fp.fileno())
        os.link(staging, path)  # 完成したJSONだけを公開。既存ファイルは上書きできない。
    finally:
        os.unlink(staging)
    return {"path": path, "n_races": len(locked), "races": locked, "skipped": skipped}


def main():
    date = sys.argv[1] if len(sys.argv) > 1 else datetime.date.today().strftime("%Y%m%d")
    res = lock(date)
    locked, skipped, path = res["races"], res["skipped"], res["path"]
    if not locked:
        print("保存対象なし（発走前・解析成功のレースがありません）")
        for x in skipped:
            print("  %s %s %s: %s" % tuple(str(v or '') for v in x))
        return
    print("確定保存: %d レース → %s" % (len(locked), path))
    for x in locked:
        ms = [h for h in x["horses"] if h["mark"] and h["mark"] != "消"]
        ng = [h for h in x["horses"] if h["mark"] == "消"]
        ms.sort(key=lambda h: -(h["pts"] or 0))
        print("  %s %-4s %s %-16s  %s%s" % (
            (x.get("context") or {}).get("venue") or nk.JRA_VENUES.get(x["race_id"][4:6], ""),
            x["R"], x["post_time"], (x["race_name"] or "")[:16],
            " ".join("%s%s" % (h["mark"], h["umaban"] or h["name"][:4]) for h in ms),
            ("  消:" + ",".join(h["umaban"] or h["name"][:4] for h in ng)) if ng else ""))
    if skipped:
        print("  （除外 %d レース: 発走済みなど）" % len(skipped))


if __name__ == "__main__":
    main()
