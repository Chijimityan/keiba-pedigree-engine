#!/usr/bin/env python3
"""指定レースの出馬表・各馬の出生情報・5代血統・インブリードを取得して保存する。

使い方:
    python3 fetch_race.py 20260913            # その日の重賞だけ
    python3 fetch_race.py 20260913 --all      # その日の全レース（重いので注意）
    python3 fetch_race.py 202606040411        # race_id 直指定
出力:
    ~/keiba/races/<日付>/<レース名>.json  … 機械処理用
    ~/keiba/races/<日付>/<レース名>.md    … 目視確認用
"""
import os, sys, re, json, unicodedata, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk
import past as past_mod
import keibalab

BASE = os.path.expanduser("~/keiba")


def norm(s):
    return unicodedata.normalize("NFKC", (s or "").replace(" ", " ")).strip()


def crosses(ped):
    """5代血統表から同一祖先のクロス（インブリード）を検出。
    戻り値: [{"name":..., "gens":[3,3], "label":"3×3", "ratio":18.75}, ...]"""
    seen = {}
    for g in range(1, 6):
        for a in ped.get("gen%d" % g, []) or []:
            if not a:
                continue
            key = a["id"] or norm(a["name"])
            if not key:
                continue
            seen.setdefault(key, {"name": norm(a["name"]), "gens": []})["gens"].append(g)
    out = []
    for v in seen.values():
        if len(v["gens"]) < 2:
            continue
        gens = sorted(v["gens"])
        ratio = sum(100.0 / (2 ** g) for g in gens)
        out.append({"name": v["name"], "gens": gens,
                    "label": "×".join(str(g) for g in gens),
                    "ratio": round(ratio, 3)})
    out.sort(key=lambda x: -x["ratio"])
    return out


def verdict(cs):
    """武市『二十一世紀を支配する血脈』(2001) の許容範囲で仕分ける。

    原文の境界:
        ・2×3 よりも濃いインブリードは許容されない
        ・3×3、3×4 は「血の活性化」で弊害が相殺されれば問題ない
        ・4×4 よりも薄いラインブリードは許容してよい
        ・5代以内にクロスが全くないものが「近親繁殖のない健康な血統」

    原文は代数の組み合わせで語られているが、3×5 や 4×5×5 のような
    中間・多重クロスを機械的に扱うため、ここでは血量(%)に翻訳して判定する。
        2×3 = 37.5% / 3×3 = 25% / 3×4 = 18.75% / 4×4 = 12.5%
    したがって  >37.5%:不可   12.5%超〜37.5%:要活性化   12.5%以下:可
    ※この血量への翻訳は本書の記述そのものではなく、こちらの実装上の解釈。
    """
    if not cs:
        return "5代クロスなし", None
    worst = max(cs, key=lambda c: c["ratio"])
    r = worst["ratio"]
    if r > 37.5:
        lv = "不可"
    elif r > 12.5:
        lv = "要活性化"
    else:
        lv = "可"
    return lv, worst


def collect(race_id, force=False, *, race_date=None, horse_source="keibalab"):
    print("  出馬表 %s ..." % race_id, flush=True)
    r = nk.shutuba(race_id, force=force)
    if horse_source not in ("keibalab", "netkeiba"):
        raise ValueError("未知の競走馬データ取得元")
    if horse_source == "keibalab":
        # 取得日を代用しない。過去レースへの結果混入を防ぐ。
        if not race_date:
            raise ValueError("競馬ラボの戦績取得には対象レース日が必要です")
        datetime.date.fromisoformat(race_date)
    ids = keibalab.ancestor_index() if horse_source == "keibalab" else {}
    # 出馬表に付随する脚質・出走間隔だけは従来のレース欄から補助取得する。
    # 競走馬の戦績そのものは競馬ラボから取得し、取得失敗時に混ぜない。
    try:
        pp = past_mod.fetch(race_id, force=force)
    except Exception as e:
        print("    (近走の取得に失敗: %s)" % e, flush=True)
        pp = {}
    for h in r["horses"]:
        hid = h["horse_id"]
        print("    %s %s" % (h["umaban"], h["name"]), flush=True)
        # 近走の突き合わせは horse_id で行う（馬番は未確定だと空になる）
        rec = next((v for v in pp.values() if v["horse_id"] == hid), None)
        h["kyakushitsu"] = rec["kyakushitsu"] if rec else ""
        h["interval"] = rec["interval"] if rec else ""
        if horse_source == "keibalab":
            data = keibalab.horse(hid, as_of=race_date, expected_name=h["name"], ids=ids, force=force)
            h["profile"], h["past"], ped = data["profile"], data["past"], data["pedigree"]
            h["horse_data_provenance"] = data["provenance"]
            h["horse_data_provenance"]["running_style"] = "netkeiba（出馬表の補助情報）"
            if ped is None:
                # 2026-11-20：競馬ラボに5代血統が無い馬（外国調教馬）は netkeiba のデータベースで補う。
                ped = nk.pedigree(hid)
                if not ped or not all((ped.get("gen1") or [None, None])[:2]):
                    raise keibalab.ParseError("%s の5代血統が競馬ラボにもnetkeibaにもありません" % h["name"])
                h["horse_data_provenance"]["pedigree_fallback"] = {
                    "provider": "netkeiba", "url": "https://db.netkeiba.com/horse/ped/%s/" % hid,
                    "reason": "競馬ラボの5代血統表に祖先の記載なし"}
                print("      （血統は netkeiba のデータベースから）", flush=True)
        else:
            # 過去検証用の明示指定だけに残す。通常CLI・UI同期では使わない。
            h["profile"] = {k: norm(v) for k, v in nk.profile(hid).items()}
            h["past"] = rec["past"] if rec else []
            ped = nk.pedigree(hid)
        for g in range(1, 6):
            for a in ped.get("gen%d" % g, []) or []:
                if a:
                    a["name"] = norm(a["name"])
                    a["note"] = norm(a["note"])
        h["pedigree"] = ped
        h["crosses"] = crosses(ped)
        h["cross_verdict"], h["cross_worst"] = verdict(h["crosses"])
    r["horse_data_source"] = horse_source
    r["refreshed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    return r


def to_md(r):
    L = []
    L.append("# %s" % norm(r["race_name"]))
    L.append("")
    L.append("- race_id: `%s`" % r["race_id"])
    L.append("- 競走馬の基本情報・近走・血統: %s" % r.get("horse_data_source", "旧保存データ"))
    L.append("- %s" % norm(r["data1"]))
    L.append("- %s" % norm(r["data2"]))
    L.append("")
    L.append("## 出馬表・出生情報")
    L.append("")
    L.append("| 枠 | 馬番 | 馬名 | 性齢 | 斤量 | 騎手 | 厩舎 | 生年月日 | 産地 | 生産者 | 馬主 |")
    L.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for h in r["horses"]:
        p = h["profile"]
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            h["waku"], h["umaban"], h["name"], h["sexage"], h["kinryo"], h["jockey"],
            (h.get("belong","")+" "+h["trainer"]).strip(), p.get("生年月日", ""), p.get("産地", ""),
            p.get("生産者", ""), p.get("馬主", "")))
    L.append("")
    L.append("## 血統（3代）とインブリード")
    L.append("")
    L.append("| 馬番 | 馬名 | 父 | 父父 | 母 | 母父 | クロス（血量%） | 武市判定 |")
    L.append("|---|---|---|---|---|---|---|---|")
    for h in r["horses"]:
        pd = h["pedigree"]
        g1 = pd.get("gen1") or [None, None]
        g2 = pd.get("gen2") or [None] * 4
        nm = lambda x: x["name"] if x else ""
        cs = "、".join("%s %s (%.2f%%)" % (c["name"], c["label"], c["ratio"]) for c in h["crosses"][:3]) or "なし"
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s |" % (
            h["umaban"], h["name"], nm(g1[0]), nm(g2[0]), nm(g1[1]), nm(g2[2]),
            cs, h["cross_verdict"]))
    L.append("")
    L.append("## 各馬の詳細")
    L.append("")
    for h in r["horses"]:
        p = h["profile"]
        pd = h["pedigree"]
        L.append("### %s %s" % (h["umaban"], h["name"]))
        L.append("")
        for k in ["生年月日", "産地", "生産者", "馬主", "調教師", "募集情報",
                  "セリ取引価格", "通算成績", "主な勝鞍", "近親馬", "獲得賞金 (中央)"]:
            if p.get(k):
                L.append("- %s: %s" % (k, p[k]))
        g = lambda n, i: (pd.get("gen%d" % n) or [None] * (2 ** n))[i]
        nm = lambda x: x["name"] if x else "?"
        L.append("- 3代: 父 %s（父父 %s / 父母 %s） × 母 %s（母父 %s / 母母 %s）" % (
            nm(g(1, 0)), nm(g(2, 0)), nm(g(2, 1)), nm(g(1, 1)), nm(g(2, 2)), nm(g(2, 3))))
        if h["crosses"]:
            L.append("- クロス: " + "、".join(
                "%s %s (%.2f%%)" % (c["name"], c["label"], c["ratio"]) for c in h["crosses"]))
        else:
            L.append("- クロス: 5代クロスなし")
        L.append("- 武市判定: **%s**" % h["cross_verdict"])
        L.append("")
    return "\n".join(L)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    arg = sys.argv[1]
    want_all = "--all" in sys.argv
    if len(arg) == 12:
        targets = [{"race_id": arg, "name": arg, "grade": "",
                    "kaisai": nk.JRA_VENUES.get(arg[4:6], ""), "R": "%dR" % int(arg[10:12])}]
        date = arg[:4] + "??"
    else:
        date = arg
        rl = nk.race_list(date)
        targets = rl if want_all else [r for r in rl if r["grade"] in ("GI", "GII", "GIII", "JpnI")]
        if not targets:
            print("重賞なし。--all で全レースを取得できます。")
            for r in rl:
                print("  ", r["R"], r["name"], r["race_id"])
            return
    if len(date) != 8:                      # race_id 直指定時は結果ページから開催日を取る
        try:
            import netkeiba as _nk
            _h = _nk.fetch("https://race.netkeiba.com/race/shutuba.html?race_id=%s" % arg,
                           "shutuba_%s.html" % arg, "utf-8")
            _m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", _h)
            if _m:
                date = "%04d%02d%02d" % tuple(int(x) for x in _m.groups())
        except Exception:
            pass
    if len(arg) == 12 and len(date) == 8:
        # race_id直指定の再同期でも、開催一覧の格・時刻を失わない。
        try:
            targets = [next((r for r in nk.race_list(date) if r["race_id"] == arg), targets[0])]
        except Exception:
            # 保存済みメタ情報があれば、一覧の通信障害でも維持する。
            import glob
            for path in glob.glob(os.path.join(BASE, "races", "*", "*.json")):
                if path.endswith(("_predicted.json", "_result.json")):
                    continue
                with open(path, encoding="utf-8") as fp:
                    old = json.load(fp)
                if old.get("race_id") == arg and old.get("meta"):
                    targets = [old["meta"]]
                    break
    outdir = os.path.join(BASE, "races", "%s-%s-%s" % (date[:4], date[4:6], date[6:8])
                          if len(date) == 8 else date)
    os.makedirs(outdir, exist_ok=True)
    for t in targets:
        print("■ %s %s %s" % (t.get("kaisai", ""), t.get("R", ""), t["name"]), flush=True)
        race_date = datetime.datetime.strptime(date, "%Y%m%d").date().isoformat()
        r = collect(t["race_id"], force="--force" in sys.argv, race_date=race_date)
        r["meta"] = t
        # 同日に「2歳未勝利」等が複数あるので、開催場+R番号を前置して衝突を防ぐ
        place = re.sub(r"^\d+回|\d+日目", "", norm(t.get("kaisai", ""))) or ""
        rno = norm(t.get("R", "")).replace("R", "").zfill(2)
        stem = norm(r["race_name"]) or norm(t["name"]) or t["race_id"]
        safe = re.sub(r"[/\\\\:]", "_", ("%s%sR_%s" % (place, rno, stem)) if place else stem)
        # 全頭の取得・変換が終わってから置換。途中失敗で正常な保存を壊さない。
        payload = json.dumps(r, ensure_ascii=False, indent=1).encode("utf-8")
        markdown = to_md(r).encode("utf-8")
        keibalab.atomic_write(os.path.join(outdir, safe + ".json"), payload)
        keibalab.atomic_write(os.path.join(outdir, safe + ".md"), markdown)
        print("  → %s/%s.{json,md}" % (outdir, safe), flush=True)
        _retire_renamed(outdir, t["race_id"], safe)


def _retire_renamed(outdir, race_id, keep):
    """同じレースの古い名前のファイルを片付ける（2026-10-31）。

    ファイル名はレース名から作るので、枠順確定の再同期で「紅葉S」→「紅葉ステークス」のように名前が変わると
    新しいファイルができ、古い出馬表（枠順なし）が残った。api.race_file は先に見つかった方を使うため
    古い方を読んでいた。消さずに races/<日付>/.replaced/ へ移す（races/*/*.json の検索には入らない）。
    """
    import glob
    import shutil
    for path in glob.glob(os.path.join(outdir, "*.json")):
        stem = os.path.basename(path)[:-5]
        if stem == keep or stem.endswith(("_predicted", "_result")):
            continue
        try:
            with open(path, encoding="utf-8") as fp:
                if json.load(fp).get("race_id") != race_id:
                    continue
        except (OSError, ValueError):
            continue
        dest = os.path.join(outdir, ".replaced")
        os.makedirs(dest, exist_ok=True)
        for ext in (".json", ".md"):
            if os.path.exists(os.path.join(outdir, stem + ext)):
                shutil.move(os.path.join(outdir, stem + ext), os.path.join(dest, stem + ext))
        print("  古い名前のファイルを %s/ へ移した: %s" % (dest, stem), flush=True)


if __name__ == "__main__":
    main()
