#!/usr/bin/env python3
"""指定した過去開催日で、現在のシステムを丸ごと検証する。

測るもの:
  1. AI印の的中（◎○▲△☆ それぞれの勝率・複勝率）と、同じ人気帯の平均との差
  2. ルール別の lift（人気補正込み）
  3. AI印で買っていたら回収率はどうだったか（単勝・複勝）

**人気補正を必ず入れる。** ◎が人気馬に集中していれば複勝率は当然高い。
市場を上回ったかどうかだけが意味を持つ。
"""
import os, sys, csv, json, collections, statistics

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
BASE = os.path.expanduser("~/keiba")
import netkeiba as nk
import past as past_mod
import engine
import sireline as sl_mod
import condition
import aptitude
import siredata as sd_mod
import trainer as tr_mod
import fetch_race
import api as api_mod

NB = json.load(open(os.path.join(BASE, "data", "ninki_baseline.json"), encoding="utf-8"))


def exp_top3(n):
    v = NB.get(str(min(int(n), 18))) if n else None
    return v["top3_rate"] if v else None


def exp_win(n):
    v = NB.get(str(min(int(n), 18))) if n else None
    return v["win_rate"] if v else None


def build(dates):
    obs = list(csv.DictReader(open(os.path.join(BASE, "ledger", "observations.csv"), encoding="utf-8")))
    by = collections.defaultdict(list)
    for r in obs:
        if r["date"] in dates:
            by[r["race_id"]].append(r)
    out = []
    sdb, tdb = sd_mod.load_db(), tr_mod.load_db()
    for rid, hs in sorted(by.items()):
        try:
            race = nk.shutuba(rid)
            pp = past_mod.fetch(rid)
        except Exception:
            continue
        for h in race["horses"]:
            # 馬IDで引く。枠順前に保存したページのキーは並び順の仮番号で、馬番で引くと別の馬の近走になる（2026-11-08）
            rec = next((v for v in pp.values() if v["horse_id"] == h["horse_id"]), None)
            h["past"] = rec["past"] if rec else []
            h["kyakushitsu"] = rec["kyakushitsu"] if rec else ""
            h["interval"] = rec["interval"] if rec else ""
            try:
                h["pedigree"] = nk.pedigree(h["horse_id"])
            except Exception:
                h["pedigree"] = {}
            h["crosses"] = fetch_race.crosses(h["pedigree"])
            h["sireline"] = sl_mod.profile(h["pedigree"]) if h["pedigree"] else {}
        # 厩舎
        try:
            tmap = tr_mod.trainer_ids(rid)
        except Exception:
            tmap = {}
        ctx0 = engine.race_context(race, None)
        for h in race["horses"]:
            ent = tmap.get(h["umaban"])
            prof = tdb.get(ent[0]) if ent else None
            if prof:
                b = tr_mod.band(ctx0.get("distance") or 0)
                here = next((x for x in prof.get("best_bands", []) if x["band"] == b), None)
                h["trainer_profile"] = {"id": ent[0], "name": ent[1], "n_races": prof.get("n_races"),
                                        "overall_adj": prof.get("overall_adj"), "band_here": here,
                                        "bands": prof.get("best_bands", [])}
        ctx, applied = engine.apply_rules(race, hs[0]["date"])
        # netkeiba 距離別
        for h in race["horses"]:
            g1 = (h["pedigree"].get("gen1") or [None, None])
            g2 = (h["pedigree"].get("gen2") or [None] * 4)
            if g1[0] and g1[0].get("id"):
                h["sire_stats"] = sd_mod.lookup(sdb.get("sire:%s" % g1[0]["id"]), ctx.get("surface"), ctx.get("distance") or 0)
            if len(g2) > 2 and g2[2] and g2[2].get("id"):
                h["bms_stats"] = sd_mod.lookup(sdb.get("bms:%s" % g2[2]["id"]), ctx.get("surface"), ctx.get("distance") or 0)
        # AI印を出すために api と同じ形に整える
        flat = []
        for h in race["horses"]:
            f = h.get("features") or {}
            flat.append({"umaban": h["umaban"], "last_finish": f.get("last_finish"),
                         "in3_count": f.get("in3_count"), "double_digit_count": f.get("double_digit_count"),
                         "near_dist_in3": f.get("near_dist_in3"), "near_dist_runs": f.get("near_dist_runs"),
                         "same_venue_best": f.get("same_venue_best"), "n_past": f.get("n_past"),
                         "score": h.get("rule_score"), "hits": h.get("rule_hits"),
                         "sire_stats": h.get("sire_stats"), "bms_stats": h.get("bms_stats"),
                         "trainer_profile": h.get("trainer_profile")})
        ai = {x["umaban"]: x for x in api_mod.ai_marks(flat)}
        # 結果と人気
        wo = [r for r in hs if r["odds"]]
        wo.sort(key=lambda x: float(x["odds"]))
        rank = {r["umaban"]: i for i, r in enumerate(wo, 1)}
        res = {r["umaban"]: r for r in hs}
        for h in race["horses"]:
            r = res.get(h["umaban"])
            if not r:
                continue
            a = ai.get(h["umaban"]) or {}
            out.append({
                "race_id": rid, "umaban": h["umaban"], "name": h["name"],
                "mark": a.get("mark", ""), "pts": a.get("pts", 0),
                "score": h.get("rule_score", 0), "hits": [x["id"] for x in h.get("rule_hits", [])],
                "ninki": rank.get(h["umaban"]), "odds": float(r["odds"]) if r["odds"] else None,
                "chakujun": int(r["chakujun"]), "top3": int(r["top3"]), "win": int(r["win"]),
                "n_field": int(r["n_field"]),
            })
    return out
