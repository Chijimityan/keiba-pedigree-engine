#!/usr/bin/env python3
"""Node側(web/server.mjs)から呼ばれるJSON API。計算はすべてここ（Python）でやる。

  api.py races <YYYYMMDD>              その日のレース一覧（軽い。出馬表は取らない）
  api.py sync  <race_id>               出馬表＋各馬の出生情報＋5代血統を取得（KAIRIの「同期」相当）
  api.py analyze <race_id> [--budget N] [--k F]   出馬表・市場基準の主予想・成績血統参考点（旧引数は互換用）
  api.py ev <race_id> --marks ...      印から期待値の参考計算。購入・金額提案はしない
  api.py rules                          登録ルール一覧
  api.py ledger                         ルール別の通算成績

標準出力はJSONのみ。進捗や警告は標準エラーへ。
"""
import os, re, sys, json, glob, argparse, traceback, contextlib, math

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
BASE = os.path.expanduser("~/keiba")
import netkeiba as nk
import engine
import engine_review
import odds as odds_mod
import condition
import aptitude
import sireline as sl_mod
import siredata as sd_mod
import stallionbook as sb_mod
import sa_g1 as sa_g1_mod
import overseas_book
import trainer_venue
import siblings as siblings_mod
import sire_sex as sire_sex_mod
import sire_rankings as sire_rank_mod
import popularity_top3 as pt_mod
import md_condition_guide
import md_joint
import md_market_trial
import bets as bets_mod
import prediction
import participation
import challenger
import card_state
import race_notes
import race_evidence
import reference_notes
import race_status
import going_aptitude
import form_rating
import past as past_mod
import abroad_rating
from race_fields import canonical_class, normalize_runs


def out(obj):
    json.dump(obj, sys.stdout, ensure_ascii=False)
    sys.stdout.write("\n")


def _pedcell(a):
    """血統表のセル。note には「2010 青鹿毛 Halo系 13-a」の形で入っている"""
    if not a:
        return None
    note = a.get("note", "") or ""
    yr = re.search(r"\b(19|20)\d{2}\b", note)
    line = re.search(r"([A-Za-zぁ-んァ-ヶ一-龠\.\' ]+系)", note)
    fam = re.search(r"\b(\d{1,2}-[a-z])\b", note)
    return {"name": engine.norm(a.get("name", "")),
            "year": yr.group(0) if yr else "",
            "line": line.group(1).strip() if line else "",
            "family": fam.group(1) if fam else "",
            "note": note}


def _stats_id(ancestor):
    """競馬ラボのbreed番号をnetkeibaの種牡馬IDとして使わない。"""
    if not ancestor:
        return None
    return ancestor.get("netkeiba_id") if ancestor.get("source") == "keibalab" else ancestor.get("id")


HEAD_RACE_ID = re.compile(r'^\s*\{\s*"race_id"\s*:\s*"(\d{12})"')


def _head_race_id(path):
    """先頭キーが race_id の保存形式なら、全体を読まずに race_id を返す。読めなければ None。"""
    try:
        with open(path, encoding="utf-8") as fp:
            m = HEAD_RACE_ID.match(fp.read(200))
        return m.group(1) if m else None
    except (OSError, UnicodeDecodeError):
        return None


def race_file(race_id):
    # 保存JSONは1件0.5MB前後ある。全件を読むとレース一覧（16レース×98件）で7秒かかっていた。
    # 先頭のrace_idで候補を絞り、形式が違うファイルだけ従来どおり全体を読む。
    later = []
    for f in glob.glob(os.path.join(BASE, "races", "*", "*.json")):
        b = os.path.basename(f)
        if b.endswith("_predicted.json") or b.endswith("_result.json"):
            continue
        head = _head_race_id(f)
        if head is None:
            later.append(f)
            continue
        if head != race_id:
            continue
        try:
            with open(f, encoding="utf-8") as fp:
                d = json.load(fp)
        except Exception:
            continue
        if d.get("race_id") == race_id:
            return f, d
    for f in later:
        try:
            with open(f, encoding="utf-8") as fp:
                d = json.load(fp)
        except Exception:
            continue
        if d.get("race_id") == race_id:
            return f, d
    return None, None


def cmd_races(date):
    rl = nk.race_list(date)
    for r in rl:
        f, _ = race_file(r["race_id"])
        r["synced"] = bool(f)
        r["comp"] = None  # 旧クライアント互換。未使用の拮抗度取得は廃止。
    out({"date": date, "races": rl})


def cmd_saved():
    """取得済みレースの一覧。開催のない日に、移動先として画面へ出す。

    出馬表JSONは1件0.5MB前後あるので全体を読まず、先頭のrace_idとファイル名だけを見る。
    """
    races = []
    for f in sorted(glob.glob(os.path.join(BASE, "races", "*", "*.json")), reverse=True):
        b = os.path.basename(f)
        day = os.path.basename(os.path.dirname(f))
        if b.endswith("_predicted.json") or b.endswith("_result.json") or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            continue
        rid = _head_race_id(f)
        n = re.fullmatch(r"(.+?)(\d{1,2})R_(.+)\.json", b)
        if not rid or not n:
            continue
        races.append({"date": day.replace("-", ""), "race_id": rid, "venue": n.group(1),
                      "R": n.group(2) + "R", "name": n.group(3)})
    out({"races": races})


def cmd_sync(race_id, date=None):
    import fetch_race
    nk.check_jra(race_id)
    old_argv = sys.argv
    sys.argv = ["fetch_race.py", race_id, "--force"]
    try:
        with contextlib.redirect_stdout(sys.stderr):
            fetch_race.main()
    finally:
        sys.argv = old_argv
    f, d = race_file(race_id)
    out({"race_id": race_id, "ok": bool(f),
         "horse_data_source": (d or {}).get("horse_data_source"),
         "horses": len(d["horses"]) if d else 0,
         "waku_confirmed": (d or {}).get("waku_confirmed"),
         "path": f})


GOING_NOTE = ("馬場・長距離の参考は、保存済みの戦績から対象日前だけで集計した事実です。"
              "過去の芝道悪72レースの検証で、市場オッズへの上積みは確認できていません"
              "（debug/2026-10-22/going/REPORT.md）。主予想の確率・参考評価の点数には加えません。")


_NICKS = None


def _nicks_for(sire, bms):
    """父×母父の参考（data/nicks_reference.json、2021年〜11/8のJRA平地・30走10頭以上の組だけ）。2026-11-14。

    添えるだけ（ユーザー指定）。点・印・消し・選定には使わない。名前は完全一致で引く（表記ゆれは
    going_aptitude.sire_key と英語名→日本名の別名だけ吸収し、部分一致にしない）。表が無い・組が無いときは None。
    """
    global _NICKS
    if _NICKS is None:
        try:
            with open(os.path.join(BASE, "data", "nicks_reference.json"), encoding="utf-8") as fp:
                _NICKS = json.load(fp)
        except (OSError, ValueError):
            _NICKS = {}
    s = (_NICKS.get("sires") or {}).get(sire or "")
    if not s or not bms:
        return None
    import going_aptitude as ga
    key = ga.sire_key(bms)
    key = (_NICKS.get("aliases") or {}).get(key, key)
    g = (s.get("groups") or {}).get(key)
    if not g:
        return None
    return dict(g, period=_NICKS.get("period"), sire_all=s.get("all_known"), note=_NICKS.get("note"))


def cmd_analyze(race_id, budget, k, baba_assumed=None):
    if baba_assumed not in (None, "", "良", "稍重", "重", "不良"):
        out({"error": "invalid_baba", "reason": "馬場の想定は 良・稍重・重・不良 のいずれか"})
        return
    f, race = race_file(race_id)
    if not race:
        out({"error": "not_synced", "race_id": race_id})
        return
    date = os.path.basename(os.path.dirname(f))
    card_update = card_state.refresh(race, date)
    ctx, applied = engine.apply_rules(race, date)
    latest = {} if canonical_class("", ctx.get("grade")) == "GI" else None
    abroad = past_mod.abroad_from_cache(race_id, date, latest=latest)
    # netkeiba の距離別集計（父・母父）。全期間なので母数が大きい
    sdb = sd_mod.load_db()
    for h in race["horses"]:
        for field in ("sire_stats", "bms_stats", "sire_book"):
            h.pop(field, None)
        pd_ = h["pedigree"]
        g1 = pd_.get("gen1") or [None, None]
        g2 = pd_.get("gen2") or [None] * 4
        if ctx.get("surface") != "障害" and _stats_id(g1[0]):
            h["sire_stats"] = sd_mod.lookup(sdb.get("sire:%s" % _stats_id(g1[0])),
                                            ctx.get("surface"), ctx.get("distance") or 0)
        if ctx.get("surface") != "障害" and len(g2) > 2 and _stats_id(g2[2]):
            h["bms_stats"] = sd_mod.lookup(sdb.get("bms:%s" % _stats_id(g2[2])),
                                           ctx.get("surface"), ctx.get("distance") or 0)
    try:
        o, ometa = odds_mod.fetch_odds(race_id, 1)
    except Exception as e:
        o, ometa = {}, {"status": "ERR", "reason": str(e)}
    _record_forecast_odds(race_id, o, ometa)
    # 送られてきた「◯◯産駒完全データ」があれば、当日の条件で引いて付ける
    # 想定は表示用。公式値の資料照合と採点は想定の選択で変更しない。
    baba_official = going_aptitude.card_going(race.get("data1"), ctx.get("surface"))
    baba = baba_assumed or baba_official
    ctx["baba_official"], ctx["baba_assumed"], ctx["baba"] = baba_official, baba_assumed or None, baba
    # **長い名前から順に見る。** "GI" を先に判定すると "GII" も "GIII" も
    # GI 扱いになる（GII は GI を部分文字列に含むため）
    hay = engine.norm("%s %s %s" % (ctx.get("grade") or "", race.get("race_name") or "", race.get("data2", "")))
    cls = canonical_class(hay, ctx.get("grade") or "")
    cls = "OPEN" if cls in ("OP", "L") else cls or None
    cm = re.search(r"(?:芝|ダ)\d+m\s*\(?([^/)]*)", race.get("data1") or "")
    course_txt = cm.group(1) if cm else ""   # 「右 外 B」。最適コースの内外の照合に使う
    # 2026-11-20 ユーザー「ダッシュボードの表記の人気問わずは本当にいいのか？」「データが十分なのに使いこなせてない」：
    # 予想オッズ（前日まで）の間も、予想の人気で資料の人気別の行を引く（出どころ "forecast" を付けて画面で「予想N番人気」と書く）。
    # 9/12〜11/15 の13日：予想の人気で引いた行は AUC 0.72・人気を問わない目安は 0.60、予想と確定の人気の区分の一致は7割
    # （debug/2026-11-20/md-display/analyze.md）。エンジンの点（md_top3.est）は人気を使わないので不変。
    # 枠順の前は馬番が空でオッズと結び付かないので、人気なしのまま。
    pop_src = "forecast" if ometa.get("status") == "yoso" else "odds"
    n_field = sum(1 for h in race["horses"] if h.get("runner_status", "entered") not in ("cancelled", "excluded"))
    for h in race["horses"]:
        g1 = (h["pedigree"].get("gen1") or [None])
        sname = sb_mod.resolve_sire(engine.norm(g1[0]["name"]), g1[0].get("note")) if g1[0] else ""
        rank = (o.get(h["umaban"]) or {}).get("ninki") if h.get("umaban") else None
        live = h.get("runner_status", "entered") not in ("cancelled", "excluded")
        # 人気だけならの3着内率（2年分・人気の順位×頭数・父を問わない）。資料の人気別の行と並べて見る。
        h["pop_top3_base"] = pt_mod.lookup(rank, n_field, source=pop_src) if (rank and live and ctx.get("surface") != "障害") else None
        if ctx.get("surface") != "障害" and sname and sb_mod.has(sname):
            h["sire_book"] = sb_mod.look(sname, venue=ctx.get("venue"), surface=ctx.get("surface"),
                                         distance=ctx.get("distance"), baba=baba_official, cls=cls,
                                         ninki=rank if live else None,
                                         jockey=h.get("jockey"), race_name=race.get("race_name"))
            # 資料の馬場別を点にするのは発表された馬場のときだけ。想定の馬場は表示だけに使う。
            if h["sire_book"]:
                h["sire_book"]["popularity_source"] = pop_src if (rank and live) else None
                h["sire_book"]["ninki_used"] = rank if live else None
                h["sire_book"]["baba_official"] = bool(baba_official)
                if baba_assumed:
                    assumed_book = sb_mod.look(sname, surface=ctx.get("surface"), baba=baba_assumed)
                    for source_key, display_key in (("baba", "baba_assumed"),
                                                     ("baba_wet", "baba_wet_assumed")):
                        if assumed_book and assumed_book.get(source_key):
                            h["sire_book"][display_key] = assumed_book[source_key]
                # ニックス（父×母父）の参考。添えるだけで、点・印には使わない（2026-11-14 ユーザー「あくまでニックスは添えるだけ」）。
                g2 = h["pedigree"].get("gen2") or []
                nx = _nicks_for(h["sire_book"].get("name"), g2[2]["name"] if len(g2) > 2 and g2[2] else None)
                if nx:
                    h["sire_book"]["nicks"] = nx
                # 人気の区分×芝・ダート×距離帯の同時集計（資料の人気別・距離別の表と同じ出走から。data/md_joint.json）。
                # 2026-11-21：資料の2つの表は別々で、2番人気以下は「この人気の区分で今日の路面・距離帯」を引けなかった（Codex の再調査）。
                # 表示だけ。点・印・消し・穴馬・選定には使わない（2025・2026年の確定オッズで上乗せ0、debug/2026-11-21/md-joint/REPORT.md）。
                jt = md_joint.lookup(h["sire_book"].get("name"), ctx.get("surface"), ctx.get("distance"),
                                     rank if (rank and live) else None)
                if jt:
                    h["sire_book"]["joint"] = jt
    # 旧ルールスコアによる確率・掛け金計算は廃止。市場オッズだけを添える。
    has_odds = any((o.get(h["umaban"]) or {}).get("odds") for h in race["horses"])
    horses = []
    # 既定は馬番順。人気順・期待値順は画面側で並べ替える
    for h in sorted(race["horses"], key=lambda x: (int(x["umaban"]) if x["umaban"] else 99,
                                                   x.get("order", 0))):
        pd = h["pedigree"]
        g1 = pd.get("gen1") or [None, None]
        g2 = pd.get("gen2") or [None] * 4
        nm = lambda x: engine.norm(x["name"]) if x else ""
        pp = h.get("model_past") or []
        wp = condition.weight_profile(pp)
        f = h.get("features") or {}
        horses.append({
            "key": h.get("key") or h["horse_id"],
            "horse_id": h["horse_id"],
            "umaban": h["umaban"], "waku": h["waku"], "order": h.get("order"),
            "runner_status": h.get("runner_status", "entered"),
            "runner_status_raw": h.get("runner_status_raw", ""),
            "race_surface": ctx.get("surface"),
            "name": h["name"], "sexage": h["sexage"], "jockey": h["jockey"],
            "kinryo": h.get("kinryo", ""),
            "today_weight": h.get("today_weight"),
            "today_weight_diff": h.get("today_weight_diff"),
            "trainer": ("%s %s" % (h.get("belong", ""), h.get("trainer", ""))).strip(),
            # 厩舎の競馬場別の成績（2026-11-28 ユーザー「予想には厩舎の競馬場別の勝ち数・勝率とかも含みたい」）。表示だけで点・印には使わない
            "trainer_venue": (trainer_venue.lookup(h.get("belong"), h.get("trainer"), ctx.get("venue"), ctx.get("surface"))
                              if ctx.get("surface") != "障害" else None),
            "sire": nm(g1[0]), "dam": nm(g1[1]), "bms": nm(g2[2]), "sire_sire": nm(g2[0]),
            # ユーザー提供の南米GⅠ馬名鑑（両親まで一致したものだけ）。参考表示のみで点数には使わない。
            "sa_g1": sa_g1_mod.lookup(pd),
            # 海外の産駒資料を父の netkeiba ID で参照する。
            "overseas_book": (overseas_book.lookup(_stats_id(g1[0]) or (g1[0] or {}).get("id"))
                              if ctx.get("surface") != "障害" else None),
            # 母の産駒（兄弟馬）のGI・重賞・OP以上の勝ちと勝ち上がり率（競馬ラボ、レース日より前の勝ちだけ）。
            # ユーザー指定 2026-10-31「迷った時に入れよう」。参考表示と予想で迷ったときの順番決めだけで、点数には使わない。
            "siblings": siblings_mod.lookup(h["horse_id"], date),
            # 産駒資料の牡馬・牝馬の書き分け（最適コース・牡牝別の表・本文の記述）を、この馬の性別と今日のコースで引いたもの。
            # ユーザー指定 2026-10-31「MD産駒別成績牡馬や牝馬で得意なコースとか書いてあると思うから忘れないで」。
            "sire_sex": (sire_sex_mod.lookup(sb_mod.resolve_sire(nm(g1[0]), (g1[0] or {}).get("note")), h["sexage"], ctx.get("venue"), ctx.get("surface"),
                                             ctx.get("distance"), course_txt, cls)
                         if ctx.get("surface") != "障害" else None),
            # 書籍の種牡馬ランキング（p.250・252〜255、ユーザー提供MD 2026-11-09）。参考表示のみで点数・印には使わない。
            "sire_rank": _sire_rank(nm(g1[0]), ctx, h["sexage"], date,
                                    ((o.get(h["umaban"]) or {}).get("ninki") if ometa.get("status") != "yoso" else None),
                                    course_txt),
            "ped3": {"gen%d" % g: [_pedcell(a) for a in (pd.get("gen%d" % g) or [])]
                     for g in (1, 2, 3)},
            "birth": (h.get("profile") or {}).get("生年月日", ""),
            "farm": (h.get("profile") or {}).get("生産者", ""),
            "record": (h.get("profile") or {}).get("通算成績", ""),
            "prize": (h.get("profile") or {}).get("獲得賞金 (中央)", ""),
            # 近走まわり（ここが本体）
            "kyakushitsu": h.get("kyakushitsu", ""), "interval": h.get("interval", ""),
            "past": pp[:5],
            # 中央以外の走は別欄に保つ。GⅠの前走は馬柱先頭と照合する。
            "past_abroad": abroad.get(h["horse_id"], []),
            **({"card_previous":latest[h["horse_id"]]} if latest and h["horse_id"] in latest else {}),
            "past_annotations": [p for p in h.get("past") or [] if p not in pp],
            "n_past": f.get("n_past", len(pp)),
            "last_finish": f.get("last_finish"), "last_margin": f.get("last_margin"),
            "avg_finish5": f.get("avg_finish5"), "in3_count": f.get("in3_count"),
            "double_digit_count": f.get("double_digit_count"),
            "near_dist_runs": f.get("near_dist_runs"), "near_dist_best": f.get("near_dist_best"),
            "near_dist_in3": f.get("near_dist_in3"),
            "same_venue_runs": f.get("same_venue_runs"), "same_venue_best": f.get("same_venue_best"),
            "same_venue_in3": f.get("same_venue_in3"), "same_venue_rate": f.get("same_venue_rate"),
            "trouble": f.get("trouble"), "trouble_why": f.get("trouble_why"),
            "oikiri": h.get("oikiri"),
            "weeks": f.get("weeks"),
            "interval_reliable": f.get("interval_reliable", True),
            "weight": wp,
            "weight_judge": condition.judge(wp, h.get("today_weight")),
            "aptitude": aptitude.score(pd, ctx.get("distance"), ctx.get("surface")),
            "sireline": h.get("sireline") or {},
            "sire_stats": h.get("sire_stats"),
            "sire_book": h.get("sire_book"),
            "pop_top3_base": h.get("pop_top3_base"),
            "bms_stats": h.get("bms_stats"),
            "horse_data_provenance": h.get("horse_data_provenance"),
            "trainer_profile": None,  # 廃止済み。調教師名は trainer に残す。
            "crosses": h.get("crosses", []), "cross_verdict": h.get("cross_verdict"),
            "score": h.get("rule_score"), "hits": h.get("rule_hits", []),
            "odds": (o.get(h["umaban"]) or {}).get("odds"),
            "win_ninki": (o.get(h["umaban"]) or {}).get("ninki"),
            "p_model": None, "ev": None, "stake": 0,  # 旧レスポンス互換
        })
    # **識別は horse_id で行う。** 枠順未確定のレースは馬番が空文字になるため、
    # umaban をキーにすると全馬が同じキー("")になり、最後の1頭の結果が全馬に
    # 上書きされる（9/13の平場22レースがこの状態だった）。
    # 材料の厚みを測る。近走が無い（新馬戦）など、判断材料が薄いレースは
    # 印を出しても根拠が無い。**薄いレースは見送りと明示する。**
    n_past_ok = sum(1 for h in horses if (h.get("n_past") or 0) >= 2)
    thin = n_past_ok < max(3, len(horses) * 0.4)
    # 力の点（近走×そのとき戦った相手の強さ、2026-11-03）。手元の結果だけで出す（通信しない）。
    # 出せなければ空のまま（血統エンジンは着順の点で代用する）。
    try:
        hay = "%s %s" % (race.get("race_name") or "", race.get("data2") or "")
        ratings = form_rating.for_race([h["horse_id"] for h in horses], date,
                                       form_rating.race_class(hay, ctx.get("grade")), form_rating.race_age(hay))
    except Exception:
        traceback.print_exc(file=sys.stderr)
        ratings = {}
    # 海外の戦績で力の点を推定する（中央の結果がない馬で、保存済みの馬柱ページに海外の走があるものだけ）。
    # 2026-11-28 ユーザー「海外馬の戦績がうまく反映されてない」「海外馬の戦績直ってない」。点・印の計算そのものは変えず、入力だけ差し替える
    abroad_rated = []
    if ratings and abroad:
        try:
            abroad_rated = abroad_rating.apply(ratings, horses, abroad, form_rating.state(date)["levels"])
        except Exception:
            traceback.print_exc(file=sys.stderr)
    for h in horses:
        h["form_rating"] = ratings.get(h["horse_id"])
    active_horses = [h for h in horses if prediction.active(h)]
    odds_status = ometa.get("status")
    real_odds = odds_status in ("middle", "result")
    ai = ai_marks(active_horses, real_odds=real_odds)
    # 海外の戦績で推定した馬は、根拠の「力の点」の文をそのとおりに書き直す（_engine_points の文は「近N走×相手の強さ」のため）
    if abroad_rated:
        byk = {(h.get("key") or h["horse_id"]): h for h in active_horses}
        for x in ai:
            fr = (byk.get(x.get("key")) or {}).get("form_rating") or {}
            if fr.get("abroad") and isinstance(x.get("rating"), (int, float)):
                x["why"] = [("力の点 %+.0f（%s。このレースの平均比）" % (x["rating"], fr.get("basis", "")) if str(w).startswith("力の点 ") else w)
                            for w in x.get("why") or []]
    formmap = {x["key"]: x for x in ai}
    effects = md_effects(active_horses, formmap) if ctx.get("surface") in ("芝", "ダート") else {}
    distance_trial = {}
    if (ctx.get("surface") in ("芝", "ダート") and card_update["status"] not in ("error", "mismatch")
            and prediction.states_known(horses)
            and any(md_condition_guide.rate_row((h.get("sire_book") or {}).get("distance")) for h in active_horses)):
        for item in _distance_trial_marks(active_horses, real_odds=real_odds):
            distance_trial[item["key"]] = {k: item[k] for k in
                                           ("mark", "pts", "p_win", "p_top3", "md_est", "version")}
    aimap, prediction_meta = prediction.forecast(horses, o, ometa)
    if card_update['status'] in ('error', 'mismatch'):
        aimap = {}
        prediction_meta.update(ready=False, reason=card_update['reason'])
    elif ctx.get("surface") in ("芝", "ダート") and prediction.states_known(horses):
        # 人気は点・印が決まった後の照合だけ。予想オッズや確定人気で発走前の警告を作らない。
        engine_review.annotate(active_horses, formmap, aimap if odds_status == "middle" else {})
    notes = race_notes.for_race(race, date)
    evidence = race_evidence.for_race(race, date, context=ctx)
    references = reference_notes.for_race(race, date, context=ctx,
        exclude_source_ids=[notes["source_id"]] if notes else ())
    going = _going_reference(race, date, ctx, baba)
    market = _market_view(horses, o, ometa)
    for h in horses:
        h["market"] = market["horses"].get(h["key"]) if market else None
        h["ai"] = aimap.get(h["key"])
        h["form_ai"] = formmap.get(h["key"])
        if h["key"] in effects:
            h["md_effect"] = effects[h["key"]]
        if prediction.active(h) and h.get("sire_book"):
            h["md_conditions"] = md_condition_guide.read_horse(h, ctx, odds_status)
        if h["key"] in distance_trial:
            h["md_distance_trial"] = distance_trial[h["key"]]
        h["p_model"] = (h["ai"] or {}).get("p_win")
        h["race_notes"] = notes['horses'].get(h['key']) if notes else None
        h["evidence"] = evidence["horses"].get(h["key"])
        h["going"] = going["horses"].get(h["key"]) if going else None
    import pnl
    import g1_opponents
    opponent_summary, reviews, meetings = g1_opponents.inspect(
        race_id, ctx, horses, prediction.states_known(horses) and card_update.get("status") not in ("error", "mismatch"))
    for h in active_horses:
        if h["key"] in reviews:
            h["opponent_review"] = reviews[h["key"]]
        if h["key"] in meetings:
            h["opponent_meetings"] = meetings[h["key"]]
    response = {"race_id": race_id, "race_name": race.get("race_name"), "context": ctx,
         "opponent_summary": opponent_summary,
         "g1_budget": pnl.g1_race_budget(race_id, ctx),
         "horse_data_source": race.get("horse_data_source", "legacy"),
         "refreshed_at": race.get("refreshed_at"),
         "waku_confirmed": race.get("waku_confirmed"),
         "odds_meta": ometa, "has_odds": bool(has_odds),
         "prediction": prediction_meta,
         "reference_weights": {"version": ENGINE_VERSION, "rating": W_RATING, "rating_sd": RATING_SD,
                               "md": W_MD, "md_new": W_MD_NEW, "md_pool": MD_POOL},
         "card_update": card_update,
         "race_status": race_status.for_race(race, o, ometa, card_update),
         "race_notes": {k: v for k, v in notes.items() if k != 'horses'} if notes else None,
         "reference_notes": references,
         "sire_rankings": _sire_rank_race(ctx, horses),
         "evidence_summary": {key: value for key, value in evidence.items() if key != "horses"},
         "going_summary": {key: value for key, value in going.items() if key != "horses"} if going else None,
         "market_summary": {key: value for key, value in market.items() if key != "horses"} if market else None,
         "result": _race_result(race_id, date, (race.get("meta") or {}).get("time")),
         "thin": thin,
         "thin_reason": ("近走のある馬が %d/%d 頭しかいない（新馬戦など）。"
                         "血統以外の材料が無いので印の根拠が薄い。見送りを推奨。"
                         % (n_past_ok, len(horses))) if thin else None,
         "applied_rules": [{"id": r["id"], "claim": r["claim"], "confidence": r["confidence"],
                            "effect": r["effect"], "source": r["_source"],
                            "derived": r.get("derived", False)} for r in applied],
         "n_rules_total": len(engine.load_rules(only_active=False)),
         "k": k, "budget": budget, "total_stake": 0, "horses": horses,
         "recommendations_removed": True,
         "calibrated": False,
         "warning": "主予想は市場基準です。血統エンジン（力の点＋資料の目安、市場は見ない）は参考評価として表示します。独自の優位性・利益は未実証で、購入金額は提案しません。"}
    response["participation"] = participation.for_live(response, date, (race.get("meta") or {}).get("time"))
    response["challenger"] = challenger.forecast(horses, ctx, aimap)
    # 発走前に限る比較用の予想。式別の期待値・主予想・旧版の印は従来どおり独立。
    post_time = (race.get("meta") or {}).get("time")
    try:
        response["race_flow"] = md_market_trial.position_preview(response, date, post_time)
    except (OSError, KeyError, ValueError, AttributeError, ArithmeticError, TypeError):
        traceback.print_exc(file=sys.stderr)
        response["race_flow"] = None
        response["flow_error"] = "通過順位を確認できないため展開の評価を保留しました"
    try:
        response["md_forecast"] = md_market_trial.for_live(response, date, post_time)
        if not response["md_forecast"]:
            response["md_waiting"] = md_market_trial.waiting(response, date, post_time)
    except (OSError, KeyError, ValueError, AttributeError, ArithmeticError, TypeError):
        traceback.print_exc(file=sys.stderr)
        response["md_forecast"] = None
        response["md_forecast_error"] = "産駒資料か比較条件を確認できないため新評価を保留しました"
    out(response)


def _going_reference(race, date, ctx, baba):
    """馬場・長距離の参考（採点しない）。索引が無い・読めない場合も解析全体は止めない。"""
    try:
        histories = {}
        for h in race["horses"]:
            full, cached, _ = race_evidence._history(h, date, os.path.join(BASE, "data", "cache"))
            if cached:
                histories[h.get("key") or h["horse_id"]] = full["past"]
        result = going_aptitude.for_race(race, date, context=ctx, going=baba, histories=histories)
        result["note"] = GOING_NOTE
        if result.get("index") is None:
            result["reason"] = "索引 data/going_runs.json が未作成（python3 scripts/going_aptitude.py build）"
        return result
    except Exception as e:  # 参考情報の不具合で主予想・出馬表の表示を止めない
        traceback.print_exc(file=sys.stderr)
        return {"error": str(e), "horses": {}, "note": GOING_NOTE, "affects_prediction": False}


ODDS_LABEL = {"yoso": "予想オッズ（netkeibaの見込み）からの目安。市場実測ではありません",
              "result": "確定オッズからの値"}


def _record_forecast_odds(race_id, o, ometa):
    """予想オッズ（status=yoso）を発表時刻ごとに1回だけ記録する。

    予想オッズの当たり具合は、過去の値が残らないため検証できなかった。結果・確定オッズと
    後で比べられるよう、解析のたびに新しい発表分だけを ledger/forecast_odds/<race_id>.jsonl へ追記する。
    記録に失敗しても解析は止めない。
    """
    if ometa.get("status") != "yoso" or not o:
        return
    try:
        import datetime as dt
        stamp = ometa.get("official_datetime") or ""
        folder = os.path.join(BASE, "ledger", "forecast_odds")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "%s.jsonl" % race_id)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fp:
                for line in fp:
                    if line.strip() and json.loads(line).get("official_datetime") == stamp:
                        return
        record = {"race_id": race_id, "official_datetime": stamp,
                  "recorded_at": dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).isoformat(timespec="seconds"),
                  "odds": {u: x.get("odds") for u, x in sorted(o.items(), key=lambda kv: int(kv[0]))}}
        with open(path, "a", encoding="utf-8") as fp:
            fp.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        traceback.print_exc(file=sys.stderr)


def _market_view(horses, o, ometa):
    """単勝オッズを正規化した勝率と、較正済みHarville（λ・τ）の3着内率。全出走馬のオッズが揃うときだけ。"""
    act = [h for h in horses if prediction.active(h)]
    numbers = [h.get("umaban") for h in act]
    keys = [h.get("key") for h in act]
    if (not prediction.states_known(horses) or not act or not all(numbers)
            or len(set(numbers)) != len(numbers) or not all(keys) or len(set(keys)) != len(keys)
            or any(not str(u).isdigit() or int(u) < 1 for u in numbers)):
        return None
    withdrawn = {h.get("umaban") for h in horses if not prediction.active(h) and h.get("umaban")}
    if set(numbers) != set(o) - withdrawn:
        return None
    odds = {h["umaban"]: (o.get(h["umaban"]) or {}).get("odds") for h in act}
    if len(odds) != len(act) or any(not isinstance(v, (int, float)) or isinstance(v, bool)
                                    or not math.isfinite(v) or v < 1
                                    for v in odds.values()):
        return None
    inv = {u: 1.0 / v for u, v in odds.items()}
    total = sum(inv.values())
    p = {u: v / total for u, v in inv.items()}
    top3 = bets_mod.all_probs(p, {})["2"]
    lam, tau, _ = bets_mod.calibrated()
    status = ometa.get("status")
    return {"source": status, "official_datetime": ometa.get("official_datetime"),
            "label": ODDS_LABEL.get(status, "発売中のオッズからの値"),
            "calibration": {"lam": lam, "tau": tau},
            "horses": {h["key"]: {"win": round(p[h["umaban"]], 4),
                                  "top3": round(top3["%02d" % int(h["umaban"])], 4)} for h in act}}


def _sire_rank(sire, ctx, sexage, date, ninki, course_txt):
    """書籍の種牡馬ランキングを引く。資料が読めなくても分析は止めない（表示が出ないだけ）。"""
    try:
        ninki = int(ninki) if ninki not in (None, "") else None
    except (TypeError, ValueError):
        ninki = None
    try:
        return sire_rank_mod.lookup(sire, ctx, sexage, date, ninki, course_txt)
    except Exception as e:
        print("sire_rankings:", e, file=sys.stderr)
        return None


def _sire_rank_race(ctx, horses):
    try:
        return sire_rank_mod.for_race(ctx, horses)
    except Exception as e:
        print("sire_rankings:", e, file=sys.stderr)
        return None


def _cached_result(race_id):
    """保存済みの結果ページがあれば着順と払戻を返す。通信しない。速報中（未確定）は provisional。"""
    if not os.path.exists(os.path.join(BASE, "data", "cache", "result_%s.html" % race_id)):
        return None
    try:
        import fetch_result
        r = fetch_result.result(race_id)
    except Exception:
        return None
    if r.get("provisional"):
        return {"provisional": True, "posted": bool(r.get("rows"))}   # posted=False は結果ページにまだ着順がない
    import pnl
    keep = {name for name, _, _ in BET_TYPES.values()}
    # netkeiba の結果ページは「3連複」「3連単」と数字で書く。画面の式別名にそろえる。
    rename = {"3連複": "三連複", "3連単": "三連単"}
    payout = {rename.get(k, k): v for k, v in r.get("payout", {}).items()}
    # 同着の的中組の欠損・順序違いは、その券種のみ結果表示と購入の精算を保留。
    for kind in ("三連単", "三連複"):
        if kind in payout and not pnl.cached_payout_rows(kind, payout[kind], r["rows"]):
            del payout[kind]
    return {"provisional": False,
            "rows": [{k: x.get(k) for k in ("horse_id", "umaban", "chakujun", "ninki", "odds")} for x in r["rows"]],
            "payout": {k: v for k, v in payout.items() if k in keep}}


RESULT_WAIT = 3 * 60     # 発走から3分たったら結果ページを見に行く（入線速報は数分で出る）
RESULT_RETRY = 60        # 着順がまだない・速報中のページは1分あけて取り直す
RESULT_WINDOW = 24 * 3600


def _official_result(actual, previous=None):
    """JRAには単勝オッズがない。同着・取消を含む全着順が合った時だけ控えから補う。"""
    import pnl
    res = pnl.jra_result(actual)
    if not res:
        return None
    rows = [dict(horse_id=h["horse_id"], umaban=str(h["umaban"]),
                 chakujun=str(h.get("finish_raw") or h.get("finish") or ""),
                 ninki=str(h.get("pop") or ""), odds="") for h in actual["runners"]]
    old = (previous or {}).get("rows") or []
    identity = lambda h: (h.get("horse_id"), str(h.get("umaban")), str(h.get("chakujun")))
    if old and len(old) == len(rows) and {identity(h) for h in old} == {identity(h) for h in rows}:
        odds = {identity(h): h.get("odds") or "" for h in old}
        for h in rows:
            h["odds"] = odds[identity(h)]
    payout = {kind: dict(result=[n for combo, _ in lines for n in combo],
                         payout=[f"{yen:,}円" for _, yen in lines])
              for kind, lines in res["payout"].items() if kind in pnl.SIZE and lines
              and all(len(combo) == pnl.SIZE[kind] and type(yen) is int and yen > 0 for combo, yen in lines)}
    return dict(provisional=False, source="JRA公式", rows=rows, payout=payout)


def _race_result(race_id, date, post_time):
    """当日のレースの結果。発走から3分〜24時間で、結果ページが未取得か速報中なら netkeiba から取り直す。
    それ以外（発走前・古いレース・取れないとき）は保存済みの結果だけを読む。2026-11-01 ユーザー「当日のレース結果も見れるように」。"""
    import datetime as dt
    import time
    try:
        post = dt.datetime.strptime("%s %s" % (date, post_time), "%Y-%m-%d %H:%M").replace(
            tzinfo=dt.timezone(dt.timedelta(hours=9)))
    except (TypeError, ValueError):
        return _cached_result(race_id)
    since = (dt.datetime.now(dt.timezone.utc) - post).total_seconds()
    if since >= 0:
        import jra_progress
        actual = jra_progress.read_day(date, os.path.join(BASE, "data", "jra")).get(race_id)
        if actual:
            result = _official_result(actual, _cached_result(race_id))
            if result:
                return result
    if RESULT_WAIT <= since <= RESULT_WINDOW:
        cur = _cached_result(race_id)
        path = os.path.join(BASE, "data", "cache", "result_%s.html" % race_id)
        if cur is None or (cur.get("provisional") and time.time() - os.path.getmtime(path) >= RESULT_RETRY):
            try:
                import fetch_result
                fetch_result.result(race_id, force=True)
            except Exception:
                pass
    return _cached_result(race_id)


def cmd_forecasts(race_id):
    """plans/ にある手動予想とユーザー指定（軸・除外）。金額（example_stake_yen 等）は返さない。"""
    items, axis = [], None
    for path in sorted(glob.glob(os.path.join(BASE, "plans", "*.json"))):
        try:
            with open(path, encoding="utf-8") as fp:
                d = json.load(fp)
        except Exception:
            continue
        if not isinstance(d, dict) or d.get("race_id") != race_id:
            continue
        rel = os.path.relpath(path, BASE)
        if d.get("kind") == "user_confirmed_axis":
            axis = {"file": rel, "instruction": d.get("user_instruction"), "interpretation": d.get("interpretation"),
                    "axis": {k: (d.get("axis") or {}).get(k) for k in ("horse_id", "name")},
                    "excluded": [{"horse_id": x.get("horse_id"), "name": x.get("name"), "instruction": x.get("instruction")}
                                 for x in d.get("excluded_horses") or []]}
        elif d.get("kind") == "assistant_manual_forecast":
            changes = next((v for k, v in d.items() if k.startswith("changes_from")), [])
            selection = d.get("selection") or {}
            items.append({"file": rel, "created_at": d.get("created_at"), "stage": d.get("stage"),
                          "primary_type": selection.get("primary"),
                          "pass": selection.get("kind") == "pass" or
                                  (not d.get("example_tickets") and (d.get("stage") or "").endswith("見送り")),
                          "assumed_going": d.get("assumed_going"),
                          # 誰の予想で、何を参照したか（画面の「予想」欄に出す）
                          "author": d.get("author") or "Claude", "references": d.get("references") or [],
                          "user_instruction": d.get("user_instruction") or [],
                          "marks": [{"horse_id": x.get("horse_id"), "name": x.get("name"), "mark": x.get("mark"),
                                     "reason": x.get("reason")} for x in d.get("prediction") or []],
                          "partners": d.get("main_partners") or [], "watch": d.get("watch") or [],
                          "notes": d.get("scenario_notes") or [], "changes": changes,
                          "ticket_entries": [[{k: m.get(k) for k in ("horse_id", "umaban")} for m in t.get("members") or []]
                                             for t in d.get("example_tickets") or []],
                          "tickets": [{"type": t.get("type"), "members": [m.get("name") for m in t.get("members") or []]}
                                      for t in d.get("example_tickets") or []]})
    items.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    out({"race_id": race_id, "axis": axis, "forecasts": items})


def cmd_tickets(race_id, marks_raw):
    """人の印から作った買い目の的中確率。市場の確率をそのまま使い、印で傾けない。金額・期待値は出さない。"""
    from itertools import combinations
    nk.check_jra(race_id)
    f, race = race_file(race_id)
    if not race:
        out({"error": "not_synced", "race_id": race_id})
        return
    runners = [h for h in race["horses"] if prediction.active(h)]
    numbers = [h.get("umaban") for h in runners]
    if not numbers or not all(numbers) or len(set(numbers)) != len(numbers):
        out({"error": "waku_unconfirmed", "reason": "馬番が未確定のため、買い目の確率は出せません"})
        return
    o, ometa = odds_mod.fetch_odds(race_id, 1)
    view = _market_view([dict(h, key=h.get("key") or h["horse_id"]) for h in race["horses"]], o, ometa)
    if not view:
        out({"error": "no_odds", "reason": "全出走馬の単勝オッズが揃っていません"})
        return
    p = {h["umaban"]: view["horses"][h.get("key") or h["horse_id"]]["win"] for h in runners}
    tri = bets_mod.triple_dist(p)
    places = _place_count(race)
    names = {h["umaban"]: h["name"] for h in runners}
    marks = {}
    for part in (marks_raw or "").split(","):
        u, _, mk = part.partition(":")
        if u.strip() in p and mk in MARK_SCORE:
            marks[u.strip()] = mk
    axis = [u for u, mk in marks.items() if mk == "◎"]
    partners = sorted((u for u, mk in marks.items() if mk in ("○", "▲", "△", "☆", "✓")), key=int)
    prob = lambda pred: round(sum(q for t, q in tri.items() if pred(t)), 4)

    def wheel(a, S):
        """◎ a から相手 S への流し。S が空・1頭なら作れる式別だけ。"""
        other = lambda t, k: [x for x in t[:k] if x != a]
        out = []
        if S:
            out += [
                {"type": "馬連", "form": "◎から印へ流し", "points": len(S),
                 "hit": prob(lambda t: a in t[:2] and other(t, 2)[0] in S)},
                {"type": "馬単", "form": "◎1着固定・印が2着", "points": len(S),
                 "hit": prob(lambda t: t[0] == a and t[1] in S)},
                {"type": "ワイド", "form": "◎から印へ流し（1点以上的中）", "points": len(S),
                 "hit": prob(lambda t: a in t and any(x in S for x in other(t, 3)))}]
        if len(S) >= 2:
            out += [
                {"type": "三連複", "form": "◎1頭軸・印へ流し", "points": len(S) * (len(S) - 1) // 2,
                 "hit": prob(lambda t: a in t and all(x in S for x in other(t, 3)))},
                {"type": "三連単", "form": "◎1着固定・印が2・3着", "points": len(S) * (len(S) - 1),
                 "hit": prob(lambda t: t[0] == a and t[1] in S and t[2] in S)}]
        return out

    tickets, alternative = [], None
    if len(axis) == 1:
        a, S = axis[0], set(partners)
        tickets += [{"type": "単勝", "form": "◎", "points": 1, "hit": prob(lambda t: t[0] == a)},
                    {"type": "複勝", "form": "◎", "points": 1, "hit": prob(lambda t: a in t[:places])}]   # 7頭以下は2着まで
        tickets += wheel(a, S)
        # 比較用：同じ頭数の相手を、市場の勝率が高い順に選んだ場合（「消」の馬は選ばない）。
        # 印のずらしが的中率をどれだけ動かすかを見るためのもので、買い目の提案ではない。
        if S:
            killed = {u for u, mk in marks.items() if mk == "消"}
            top = [h["umaban"] for h in prediction.market_order(runners, o)
                   if h["umaban"] != a and h["umaban"] not in killed][:len(S)]
            if set(top) != S:
                alt = {(x["type"], x["form"]): x["hit"] for x in wheel(a, set(top))}
                for x in tickets:
                    if (x["type"], x["form"]) in alt:
                        x["market_top_hit"] = alt[(x["type"], x["form"])]
                alternative = [{"umaban": u, "name": names[u]} for u in sorted(top, key=int)]
    boxed = set(axis) | set(partners)
    if len(boxed) >= 3:
        tickets.append({"type": "三連複", "form": "印の馬のボックス", "points": len(list(combinations(boxed, 3))),
                        "hit": prob(lambda t: set(t) <= boxed)})
    combo_odds, combo_meta = _ticket_combos(race_id, tickets, axis, partners, boxed, p,
                                            {h["umaban"]: h.get("waku") for h in runners}, ometa, places=places)
    out({"race_id": race_id, "source": view["source"], "label": view["label"],
         "official_datetime": view["official_datetime"], "calibration": view["calibration"],
         "axis": [{"umaban": u, "name": names[u]} for u in axis],
         "partners": [{"umaban": u, "name": names[u]} for u in partners],
         "ignored": [{"umaban": u, "name": names[u], "mark": mk} for u, mk in marks.items() if mk == "消"],
         "tickets": tickets,
         "market_top_partners": alternative,
         "horses": {h["umaban"]: {"name": h["name"], "waku": h.get("waku"), "mark": marks.get(h["umaban"], "")}
                    for h in runners},
         "combo_odds": combo_odds,
         "note": "的中確率は単勝オッズから作った市場の確率（印では傾けない）。金額は提案しません（払戻は入力した金額での計算）。"
                 + ("◎が1頭でないため流しは計算していません。" if len(axis) != 1 else "")})


TICKET_TYPE = {"単勝": "1", "複勝": "2", "馬連": "4", "ワイド": "5", "馬単": "6", "三連複": "7", "三連単": "8"}


def _ticket_combos(race_id, tickets, axis, partners, boxed, p, waku, ometa, places=3):
    """買い目の1組ずつに、その式別の実際のオッズと市場の的中確率を付ける（tickets を書き換える）。

    オッズは式別ごとの発売中オッズ（ワイド・複勝は幅）。確率は単勝オッズから作った市場の確率
    （bets.all_probs、印で傾けない）。予想オッズ（発売前）のときは組のオッズを取りに行かない。
    """
    from itertools import combinations, permutations
    k1 = lambda u: "%02d" % int(u)
    k2, k3 = bets_mod.key2, bets_mod.key3
    a = axis[0] if len(axis) == 1 else None
    S = sorted(partners, key=int)
    srt = lambda xs: sorted(xs, key=int)
    combos = {
        ("単勝", "◎"): [[a]] if a else [],
        ("複勝", "◎"): [[a]] if a else [],
        ("馬連", "◎から印へ流し"): [srt([a, s]) for s in S] if a else [],
        ("ワイド", "◎から印へ流し（1点以上的中）"): [srt([a, s]) for s in S] if a else [],
        ("馬単", "◎1着固定・印が2着"): [[a, s] for s in S] if a else [],
        ("三連複", "◎1頭軸・印へ流し"): [srt([a, x, y]) for x, y in combinations(S, 2)] if a else [],
        ("三連単", "◎1着固定・印が2・3着"): [[a, x, y] for x, y in permutations(S, 2)] if a else [],
        ("三連複", "印の馬のボックス"): [list(c) for c in combinations(srt(boxed), 3)],
    }
    key_of = lambda t, hs: k1(hs[0]) if t in ("1", "2") else k2(*hs) if len(hs) == 2 else k3(*hs)
    probs = bets_mod.all_probs(p, waku)
    if places != 3:   # 7頭以下の複勝は2着まで（_place_count）。all_probs の "2" は3着内の確率なので差し替える
        two = {}
        for (x, y, _z), q in bets_mod.triple_dist(p).items():
            for u in (x, y):
                two[k1(u)] = two.get(k1(u), 0.0) + q
        probs = dict(probs, **{"2": two})
    needed = sorted({TICKET_TYPE[x["type"]] for x in tickets}, key=int)
    if ometa.get("status") == "yoso" or not needed:
        table, meta = {}, {t: {"status": "yoso" if ometa.get("status") == "yoso" else "none"} for t in needed}
    else:
        try:
            table, meta = odds_mod.fetch_all(race_id, types=tuple(int(t) for t in needed))
        except Exception as e:
            table, meta = {}, {t: {"status": "ERR", "reason": str(e)} for t in needed}
    pool = {t: _pool_probs(t, table.get(t), (meta.get(t) or {}).get("status"), len(p)) for t in needed}
    for x in tickets:
        t = TICKET_TYPE[x["type"]]
        rows = []
        for hs in combos.get((x["type"], x["form"]), []):
            key = key_of(t, hs)
            o = (table.get(t) or {}).get(key) or {}
            rows.append({"horses": hs, "odds": o.get("low"),
                         "odds_high": o.get("high") if t in bets_mod.RANGED and o.get("high") != o.get("low") else None,
                         "ninki": o.get("ninki"), "prob": round(probs.get(t, {}).get(key, 0.0), 5),
                         "prob_market": round(pool[t].get(key, 0.0), 5) if pool.get(t) else None})
        x["type_code"] = t
        x["combos"] = rows
        m = meta.get(t) or {}
        x["odds_status"] = m.get("status")
        x["odds_time"] = m.get("official_datetime")
        if rows and not any(r["odds"] for r in rows):
            x["odds_note"] = ("予想オッズの段階のため組のオッズは発売後に出ます" if m.get("status") == "yoso"
                              else "この式別のオッズを取得できません" + ("（%s）" % m["reason"] if m.get("reason") else ""))
    return {t: (meta.get(t) or {}).get("status") for t in needed}, meta


# 売り場からの的中確率（その式別のオッズの逆数を全組で合計1にしたもの）を出す式別と、その根拠の一文。
MARKET_NOTE = {
    "7": ("売り場からの的中確率は、三連複オッズの逆数を全組で合計1にしたもの（控除分を除く）。"
          "過去246Rでは単勝からの計算より実際に近かった（人気1〜5のBOX：単勝から35%・売り場から38%・実際40%）。"),
    "4": ("売り場からの的中確率は、馬連オッズの逆数を全組で合計1にしたもの（控除分を除く）。"
          "1番人気が抜けた379R（2026/1〜11/1）では単勝からの計算より実際に近かった"
          "（1番人気−人気2〜4番の3点：単勝から44%・売り場から45%・実際50%／1番人気−5番人気以下の全部：28%・24%・実際23%）。"),
    "6": ("売り場からの的中確率は、馬単オッズの逆数を全組で合計1にしたもの（控除分を除く）。"
          "1番人気が抜けた379R（2026/1〜11/1）では単勝からの計算より実際に近かった"
          "（1番人気→人気2〜4番の3点：単勝から30%・売り場から33%・実際36%／1番人気→5番人気以下の全部：21%・19%・実際17%）。"),
}


def _pool_probs(t, tab, status, n_runners):
    """その式別の売り場の確率 {組の鍵: 確率}。発売中か確定のオッズが全組の95%以上そろうときだけ（馬連・馬単・三連複）。"""
    full = {"4": math.comb(n_runners, 2), "6": n_runners * (n_runners - 1), "7": math.comb(n_runners, 3)}.get(t)
    if not full or status not in ("middle", "result") or len(tab or {}) < 0.95 * full:
        return None
    return bets_mod.market_probs(tab)


# /api/combos が単勝と式別のオッズを覚えておく秒数（画面が組を変えるたびに呼ぶため。「読み直す」は --fresh で覚えを使わない）
COMBOS_ODDS_TTL = 20


def _place_count(race):
    """複勝が何着まで払うか：発売時の頭数が8頭以上なら3着まで、7頭以下なら2着まで（JRA）。発売時の頭数は出馬表に載った頭数
    （発売後の取消・除外も数に残る）。2026-11-27 点検：7頭以下でも3着まで当たりにしていた（data/jra 2026年の7頭以下50Rのうち
    48Rは2頭払い、残り2Rは発売後の除外で7頭になった8頭立てで3頭払い）。3着内率（3着以内に入る確率）は別のもので、変えない。"""
    return 3 if len(race.get("horses") or []) >= 8 else 2


# 枠連（"3"）は 2026-11-29 に足した（ユーザー「血統エンジン枠連ないから修正して」）。欄の中身は馬番でなく枠番。
BET_TYPES = {"1": ("単勝", 1, False), "2": ("複勝", 1, False), "3": ("枠連", 2, False), "4": ("馬連", 2, False), "5": ("ワイド", 2, False),
             "6": ("馬単", 2, True), "7": ("三連複", 3, False), "8": ("三連単", 3, True)}
MAX_COMBOS = 5000


def expand_combos(t, mode, cols, zoro=()):
    """フォーメーション（各欄の馬番）またはボックスを買い目の組に展開する。順序のある式別は並びのまま、ない式別は昇順で重複を除く。

    枠連（"3"）は欄の中身が枠番。同じ枠どうしの組（3-3 など）は、その枠に2頭以上いる枠（zoro）を2つの欄の両方に選んだときだけ作る。
    ボックスには同じ枠どうしを入れない（JRA の点数の早見表で、枠連のボックスは馬連と同じ点数：3つで3点・4つで6点）。"""
    from itertools import combinations, permutations, product
    name, size, ordered = BET_TYPES[t]
    if mode == "box" or size == 1:
        pool = sorted({u for col in cols for u in col}, key=int)
        if size == 1:
            return [[u] for u in pool]
        gen = permutations(pool, size) if ordered else combinations(pool, size)
        return [list(c) for c in gen]
    use = (cols + [[]] * size)[:size]
    seen, out = set(), []
    for c in product(*use):
        if len(set(c)) != size and not (t == "3" and c[0] == c[1] and c[0] in zoro):
            continue
        key = tuple(c) if ordered else tuple(sorted(c, key=int))
        if key not in seen:
            seen.add(key)
            out.append(list(key))
        if len(out) > MAX_COMBOS:
            break
    return out


def cmd_winodds(race_id):
    """買い目を組む画面のリアルタイムの単勝・人気（2026-11-28 ユーザー「リアルタイムで取れるようにしてよ」）。

    netkeiba の単勝オッズだけを返す。覚え（COMBOS_ODDS_TTL 秒）は /api/combos と同じファイル（odds_<race_id>_t1.json）を
    使うので、画面が30秒ごとに読んでも、端末が2台でも、netkeiba へは20秒に1回まで。
    """
    nk.check_jra(race_id)
    o, meta = odds_mod.fetch_odds(race_id, 1, use_cache=COMBOS_ODDS_TTL)
    out({"race_id": race_id, "status": meta.get("status"), "official_datetime": meta.get("official_datetime"),
         "reason": meta.get("reason"), "cached": bool(meta.get("cached")),
         "odds": {str(u): {"odds": v.get("odds"), "ninki": v.get("ninki")} for u, v in (o or {}).items()}})


def cmd_combos(race_id, t, mode, cols_raw, fresh=False):
    """フォーメーション・ボックスで組んだ買い目の、1組ずつの発売中オッズと市場の的中確率。金額は扱わない。

    的中確率は単勝オッズから作った市場の確率（bets.triple_dist）。全体の的中は「どれか1組でも当たる」確率を
    着順の全通りから数える（ワイド・複勝は同時に複数当たるので、各組の確率の和ではない）。
    """
    nk.check_jra(race_id)
    if t not in BET_TYPES or mode not in ("form", "box"):
        out({"error": "invalid_parameters", "reason": "式別は単勝・複勝・枠連・馬連・ワイド・馬単・三連複・三連単、方式はフォーメーションかボックス"})
        return
    f, race = race_file(race_id)
    if not race:
        out({"error": "not_synced", "race_id": race_id})
        return
    date = os.path.basename(os.path.dirname(f))
    card_update = card_state.refresh(race, date)
    if card_update.get("status") in ("error", "mismatch"):
        out({"error": "card_unconfirmed", "reason": card_update.get("reason"), "card_update": card_update})
        return
    if not prediction.states_known(race["horses"]):
        out({"error": "runner_status_unknown", "reason": "出走状態が未確認です"})
        return
    runners = [h for h in race["horses"] if prediction.active(h)]
    numbers = [h.get("umaban") for h in runners]
    if not numbers or not all(numbers) or len(set(numbers)) != len(numbers):
        out({"error": "waku_unconfirmed", "reason": "馬番が未確定のため、買い目は組めません"})
        return
    wakus = {}
    if t == "3":   # 枠連：欄の中身は枠番。出走する馬の枠番がそろっていないと組めない
        wakus = {h["umaban"]: str(h.get("waku") or "") for h in runners}
        if not all(w.isdigit() for w in wakus.values()):
            out({"error": "waku_unconfirmed", "reason": "枠番が未確定のため、枠連は組めません"})
            return
        present = sorted(set(wakus.values()), key=int)
        zoro = {w for w in present if list(wakus.values()).count(w) >= 2}
        cols = [[u for u in c.split(",") if u in present] for c in (cols_raw or "").split("|")]
        combos = expand_combos(t, mode, cols, zoro)
    else:
        cols = [[u for u in c.split(",") if u in numbers] for c in (cols_raw or "").split("|")]
        combos = expand_combos(t, mode, cols)
    if len(combos) > MAX_COMBOS:
        out({"error": "too_many", "reason": "点数が多すぎます（%d点まで）" % MAX_COMBOS})
        return
    ttl = 0 if fresh else COMBOS_ODDS_TTL
    o, ometa = odds_mod.fetch_odds(race_id, 1, use_cache=ttl or False)
    view = _market_view([dict(h, key=h.get("key") or h["horse_id"]) for h in race["horses"]], o, ometa)
    if not view:
        out({"error": "no_odds", "reason": "全出走馬の単勝オッズが揃っていません"})
        return
    p = {h["umaban"]: view["horses"][h.get("key") or h["horse_id"]]["win"] for h in runners}
    tri = bets_mod.triple_dist(p)
    places = _place_count(race)
    name, size, ordered = BET_TYPES[t]
    k1 = lambda hs: "%02d" % int(hs[0])
    key_of = (lambda hs: k1(hs)) if size == 1 else (lambda hs: "".join("%02d" % int(u) for u in hs))
    want = {key_of(c): c for c in combos}
    # 着順（1着,2着,3着）ごとに、その着順で当たる組の鍵を返す
    def hits(a, b, c):
        if t == "1":
            return [k1([a])]
        if t == "2":
            return [k1([x]) for x in (a, b, c)[:places]]   # 7頭以下は2着まで（_place_count）
        if t == "3":
            return [key_of(sorted([wakus[a], wakus[b]], key=int))]   # 枠連：1着・2着の馬の枠番の組
        if t == "4":
            return [key_of(sorted([a, b], key=int))]
        if t == "5":
            return [key_of(sorted(x, key=int)) for x in ((a, b), (a, c), (b, c))]
        if t == "6":
            return [key_of([a, b])]
        if t == "7":
            return [key_of(sorted([a, b, c], key=int))]
        return [key_of([a, b, c])]
    each, any_hit = {}, 0.0
    for (a, b, c), q in tri.items():
        hit = [k for k in hits(a, b, c) if k in want]
        if hit:
            any_hit += q
            for k in set(hit):
                each[k] = each.get(k, 0.0) + q
    table, meta = ({}, {}) if ometa.get("status") == "yoso" else odds_mod.fetch_all_cached(race_id, int(t), ttl)
    tab = table.get(t) or {}
    m = (meta.get(t) or {})
    # 売り場のオッズから出した確率の方が、単勝からの計算より実際に近かった（三連複：過去246R、
    # debug/2026-10-27/backtest-weeks/REPORT.md。馬連・馬単：1番人気が抜けた379R、debug/2026-11-10/market-prob/）。
    # 並べて出すだけで、prob・hit は変えない。
    trio = _pool_probs(t, tab, m.get("status"), len(runners))
    rows = []
    for k, hs in want.items():
        oo = tab.get(k) or {}
        rows.append({"horses": hs, "odds": oo.get("low"),
                     "odds_high": oo.get("high") if t in bets_mod.RANGED and oo.get("high") != oo.get("low") else None,
                     "ninki": oo.get("ninki"), "prob": round(each.get(k, 0.0), 5),
                     "prob_market": round(trio.get(k, 0.0), 5) if trio else None})
    price = participation.price_check(rows, m.get("status")) if t in ("1", "4", "6") else None
    out({"race_id": race_id, "type": t, "type_name": name, "mode": mode, "points": len(rows), "hit": round(any_hit, 5),
         "hit_market": round(sum(trio.get(k, 0.0) for k in want), 5) if trio else None,
         "market_note": MARKET_NOTE[t] if trio else None,
         "combos": rows, "label": view["label"], "source": view["source"],
         "runner_map": {h["umaban"]: h["horse_id"] for h in runners},
         "card_sha256": card_update.get("sha256"),
         "card_update": card_update,
         "official_datetime": m.get("official_datetime"),
         "odds_status": m.get("status"),
         "single_official_datetime": view.get("official_datetime"),
         "single_odds_status": ometa.get("status"),
         "price_check": price,
         "odds_note": None if any(r["odds"] for r in rows) or not rows else
         ("予想オッズの段階のため組のオッズは発売後に出ます" if ometa.get("status") == "yoso" else "この式別のオッズを取得できません"),
         "note": "的中確率は単勝オッズから作った市場の確率（印では傾けない）。全体の的中は、どれか1組でも当たる確率。金額は提案しません。"})


def cmd_strategy_lock(race_id, *, clock=None):
    """サーバーが取り直した判断と組価格を、発走前・金額0で不変記録する。"""
    import datetime as dt
    import io
    import lock_predictions
    import strategy_snapshot
    clock = clock or (lambda: dt.datetime.now(strategy_snapshot.JST))
    nk.check_jra(race_id)
    f, race = race_file(race_id)
    if not race:
        out({"error": "not_synced", "race_id": race_id})
        return
    date = os.path.basename(os.path.dirname(f))
    now = clock()
    if date != now.date().isoformat() or race_id[4:6] == "04":
        out({"error": "not_today", "reason": "新潟以外の当日レースを発走前に記録します"})
        return
    schedule = {r["race_id"]: r for r in nk.race_list(date.replace("-", ""))}
    deadline = lock_predictions.post_datetime(date.replace("-", ""), (schedule.get(race_id) or {}).get("time"))
    if deadline is None or now >= deadline:
        out({"error": "race_closed", "reason": "発走時刻不明または発走済み"})
        return
    manifest = lock_predictions.model_manifest()
    def capture(fn, *args):
        start = clock()
        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            fn(*args)
        completed = clock()
        value = json.loads(buffer.getvalue())
        if value.get("error"):
            raise ValueError(value.get("reason") or value["error"])
        return value, start, completed
    analysis, started, completed = capture(cmd_analyze, race_id, 10000, engine.K_DEFAULT)
    plans = analysis["participation"]["plans"]
    observations = []
    for i, plan in enumerate(plans):
        value, first, last = capture(cmd_combos, race_id, plan["type"], plan["mode"],
                                     "|".join(",".join(col) for col in plan["cols"]))
        observations.append({"plan_index": i, "response": value,
                             "started_at": first, "completed_at": last})
    if lock_predictions.model_manifest() != manifest:
        raise ValueError("記録中にモデル・資料が更新された")
    snapshot = strategy_snapshot.build(analysis, plans, observations, post_at=deadline,
        analysis_started_at=started, analysis_completed_at=completed, now=clock)
    saved = strategy_snapshot.save(snapshot, now=clock)
    out(dict(saved, race_id=race_id, reasons=snapshot["reasons"],
             observations=len(observations), note="参加判断を発走前に記録しました。購入・金額入力は行いません"))


def cmd_scoreboard(fetch=False):
    """発走前に保存した予想の答え合わせ。既定は保存済みの結果だけ。fetch=True で発走後のレースの結果を取りに行く。"""
    import datetime as dt
    from pathlib import Path
    import evaluate_predictions as ev
    import fetch_result
    # 答え合わせは印と保存時オッズだけ使うので、軽い写しで読む（全部読むと1.5GB・約24秒。2026-11-09）
    md_versions = md_market_trial.VERSION, md_market_trial.PROBABILITY_VERSION
    selected, rejected, md_bets = ev.scoreboard_snapshots(
        Path(BASE, "ledger", "locked").glob("*.json"), *md_versions)
    # 1レース1件（発走前の最後の保存）。版ごとに数えると同じ結果を重ねて数える。
    selected, superseded = ev.final_per_race(selected)
    # 主予想の最終保存と別の記録を使うレースだけ、MD用にもう一度馬IDを照合する。
    md_earlier = {rid: e for rid, e in md_bets.items() if e is not selected[rid]}
    md_rows = {}
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    data_root = Path(BASE, "data", "jra")
    trial_root = Path(BASE, "ledger", "ticket_trials")
    trial_files = sorted(trial_root.glob("morning_*.json"))
    fixed = ev._ticket_locks(trial_files)
    regular = ev._ticket_locks(Path(BASE, "ledger", "locked").glob("*.json"))
    update = None
    if fetch:
        import jra_progress
        try:
            update = jra_progress.refresh({**regular[0], **fixed[0]}, now=now, root=data_root)
        except OSError:
            update = {"warnings": ["JRAの結果を保存できませんでした。保存済みの結果を表示します。"]}
        now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    rows, pending, skipped = [], [], []
    official, official_count = {}, 0
    for _, entry in sorted(selected.items()):
        race = entry["race"]
        rid = race["race_id"]
        md = md_earlier.get(rid)
        post = dt.datetime.fromisoformat(race["post_at"]) if race.get("post_at") else None
        finished = post is not None and now > post + dt.timedelta(minutes=20)
        cached = os.path.exists(os.path.join(BASE, "data", "cache", "result_%s.html" % rid))
        # 旧形式の保存は post_at が無いので、保存ファイル名の先頭（YYYYMMDD）を日付に使う。
        day = (race.get("post_at") or "")[:10]
        if not day:
            m = re.match(r"(\d{4})(\d{2})(\d{2})_", os.path.basename(entry.get("file") or ""))
            day = "%s-%s-%s" % m.groups() if m else ""
        info = {"race_id": rid, "date": day, "R": race.get("R"), "race_name": race.get("race_name")}
        # 公式の確定結果があるときは結果HTMLの未取得や速報のままのレースも集計できる。
        if day and (post is None or now >= post):
            if day not in official:
                official[day] = ev.jra_day(day, Path(BASE, "data", "jra"))
            actual = official[day].get(rid)
            if actual:
                if md:
                    try:
                        md_rows[rid] = dict(md, race=None, race_id=rid, date=day,
                                            horses=ev.match_jra(md["race"], actual))
                    except (KeyError, ValueError, TypeError, AttributeError):
                        pass  # この記録を照合できなければ、遅い保存に差し替えない。
                try:
                    matched = ev.match_jra(race, actual)
                except (KeyError, ValueError, TypeError, AttributeError):
                    pass  # 海外馬の馬名短縮などは従来の結果HTMLで照合
                else:
                    rows.append(dict(entry, race=None, race_id=rid, date=day, horses=matched))
                    official_count += 1
                    continue
        if not cached and not (fetch and finished):
            pending.append(dict(info, reason="結果未取得" if finished else "発走前"))
            continue
        try:
            result = fetch_result.result(rid)
            if result.get("provisional") and fetch and finished:
                result = fetch_result.result(rid, force=True)
            if md and rid not in md_rows:
                try:
                    md_rows[rid] = dict(md, race=None, race_id=rid, date=day,
                                        horses=ev.match_result(md["race"], result))
                except (KeyError, ValueError, TypeError, AttributeError):
                    pass
            rows.append(dict(entry, race=None, race_id=rid, date=info["date"], horses=ev.match_result(race, result)))
        except (OSError, ValueError) as e:
            skipped.append(dict(info, reason=str(e)))
    current = [r for r in rows if r.get("timing_evidence") == "per_race_completion"
               and (r.get("prediction") or {}).get("method") == "market-baseline-v1"]
    # 締切前の別保存がなければ従来の行を使い、締切後だけなら仮想収支は保留のまま。
    for row in current:
        rid = row["race_id"]
        if rid not in md_earlier:
            md_rows[rid] = row if rid in md_bets else dict(row, md_cutoff_valid=False)
    legacy = [r for r in rows if r not in current]
    # 血統エンジンは 2026-11-03 に作り直した（ENGINE_VERSION）。直す前と後の印を混ぜて数えない。
    engine_of = lambda r: next(((h.get("reference_form") or {}).get("version") for h in r["horses"]
                                if (h.get("reference_form") or {}).get("version")), "engine-v1")
    ref_review = [r for r in current if engine_of(r) == ENGINE_VERSION]
    ref_new = [r for r in current if engine_of(r) == PRE_REVIEW_VERSION]
    ref_old = [r for r in current if engine_of(r) not in (PRE_REVIEW_VERSION, ENGINE_VERSION)]
    dates = {}
    for r in rows:
        dates.setdefault(r["date"], 0)
        dates[r["date"]] += 1
    out({"generated_at": now.isoformat(timespec="seconds"),
         "systems": [
             {"id": "main", "label": "主予想（市場基準・10/3〜）", "table": ev.market_adjusted(current, lambda h: h.get("mark"))},
             *([{"id": "reference_1213", "label": "血統エンジン（12/13版・2歳の消し判定を修正）",
                 "table": ev.market_adjusted(ref_review, lambda h: (h.get("reference_form") or {}).get("mark"))}] if ref_review else []),
             {"id": "reference_v2", "label": "血統エンジン（11/7版・力の点＋産駒資料＋騎手補正）",
              "table": ev.market_adjusted(ref_new, lambda h: (h.get("reference_form") or {}).get("mark"))},
             {"id": "reference", "label": "以前の血統エンジン（旧配点・騎手補正前の版）",
              "table": ev.market_adjusted(ref_old, lambda h: (h.get("reference_form") or {}).get("mark"))},
             {"id": "legacy", "label": "旧主予想（成績7割・血統3割の旧版・9/12）", "table": ev.market_adjusted(legacy, lambda h: h.get("mark"))}],
         "paired_top_pick": ev.reference_summary(ref_new)["paired_top_pick"],
         "paired_top_pick_review": ev.reference_summary(ref_review)["paired_top_pick"],
         "paired_top_pick_old": ev.reference_summary(ref_old)["paired_top_pick"],
         "md_distance_trial": ev.md_distance_summary(ref_new, MD_DISTANCE_TRIAL_VERSION),
         "md_distance_trial_review": ev.md_distance_summary(ref_review, MD_DISTANCE_TRIAL_VERSION),
         "md_forward": ev.md_forecast_summary(list(md_rows.values()), *md_versions),
         "ticket_returns": ev.ticket_returns(locks=regular, result_dir=data_root),
         "morning_trial": ev.morning_trial(trial_root, locks=fixed, result_dir=data_root, now=now) if trial_files else None,
         "official_update": update,
         "probability": ev.probability_summary(current),
         "dates": [{"date": k, "races": v} for k, v in sorted(dates.items())],
         "pending": pending, "skipped": skipped, "rejected": rejected, "superseded": superseded,
         "note": f"発走前の最後の印を1レース1件、JRA公式{official_count}件と結果ページ{len(rows)-official_count}件で照合。見込みは保存時のオッズから較正済みHarvilleで計算。"
                 "z が ±2 を超えても、区分が多くレースが少ないうちは偶然の可能性がある。"})


def cmd_lock(date):
    """発走前・主予想ができたレースだけを保存する（lock_predictions と同じ条件）。"""
    import datetime as dt
    import lock_predictions
    with contextlib.redirect_stdout(sys.stderr):
        res = lock_predictions.lock(date)
    comparison = None
    if res["path"] and date == dt.datetime.now(lock_predictions.JST).strftime("%Y%m%d"):
        import freeze_comparison
        try:
            frozen = freeze_comparison.freeze(date, res["path"])
            comparison = dict(n_races=frozen["n_races"], skipped=frozen["skipped"])
        except (OSError, ValueError, TypeError, KeyError) as err:
            comparison = dict(error="比較記録の追加を保留しました（" + type(err).__name__ + "）")
    out({"date": date, "path": os.path.relpath(res["path"], BASE) if res["path"] else None,
         "comparison": comparison,
         "n_races": res["n_races"],
         "races": [{"race_id": x["race_id"], "R": x.get("R"), "race_name": x.get("race_name"),
                    "post_time": x.get("post_time"), "locked_at": x.get("locked_at"),
                    "marks": [{"umaban": h["umaban"], "name": h["name"], "mark": h["mark"]}
                              for h in x["horses"] if h.get("mark")]} for x in res["races"]],
         "skipped": [{"R": a, "name": b, "post": c, "reason": d} for a, b, c, d in res["skipped"]]})


def cmd_picks(date, min_ev, budget, k):
    """廃止済みコマンド。CLIの引数は受け付け、理由をJSONで返す。"""
    out({"error": "feature_removed", "feature": "picks", "date": date,
         "picks": [], "total_stake": 0,
         "reason": "自動購入候補・掛け金の提案は廃止しました。出馬表と印の参考計算を使ってください。"})


# 産駒資料（ユーザー提供）の重み。2026-10-24「確かなエビデンスがあるのでかなり比重を大きく」。
# 資料の各条件は「資料のある全種牡馬の同じ条件」と比べた向き不向き（少ない走数は引き戻し）。
# 結果のある保存済み96レースで W を振った（debug/2026-10-24/book-weight/dose.json、資料は先読みを含む）:
#   W=0 ◎3着内43/87・1着14、0.3 43/95・18、0.5 41/96・17、0.7 38/96・18、1.1 34/96・15
# → 3着内を目立って落とさない最大の 0.5。競馬場・距離の効きは以前（血統3割の中）の約3倍。
BOOK_WEIGHT = 0.5
# 資料を足して点の幅が広がったぶん、印を配る「1位との点差」の基準も広げる。
# 同じ106レースで合計点のレース内ばらつきは 1.98（成績・血統だけ）→ 2.08（資料×0.5込み）＝1.05倍。
MARK_GAP_SCALE = 1.05


FAV_ODDS = 2.0  # 2026-10-25 ユーザー「オッズ1倍台はみよう」：実オッズの単勝がこれ未満の馬は○以上に置く

# 2026-11-03 ユーザー「エンジンのダメな点を修正して、だってMDは参考になってるんでしょ」。
# 点の作り方を、資料の締切（8/31）より後の532R（9/5〜11/1、JRA公式の全レース）で当てはめ直した（debug/2026-11-03/engine-fix/）。
#   成績（着順を数えるだけ。GIの5着も未勝利の5着も同じ）→ 力の点（scripts/form_rating.py、近走×その時の相手の強さ）
#   資料（競馬場・距離・馬場・クラスの向き不向きの点。差の多くは偶然で、父の平均の高さを捨てていた）
#     → 資料の目安（父の産駒の今日の条件での3着内率＝stallionbook の md_top3.est）。近走が手元にない馬ほど重く効かせる。
#   血統（netkeiba の父・母父の距離・傾向ルール）→ 点に入れない（3着内AUC 0.51＝でたらめと同じ）。理由の欄と消・穴馬の判定には残す。
# 重みは1〜3着の順に選ばれる確率（順位のロジット）で全532Rに当てはめた値。9/5〜10/4で当てはめて10/5〜11/1で測ると、
# 着順だけ → 力の点で対数尤度 +0.24/R、力の点に資料の目安を足して +0.035/R〔+0.006〜+0.066〕。市場（オッズ）は今までどおり見ない。
# 2026-11-07 ユーザー「レース結果から精度上げて」：資料の騎手欄（その父の産駒でこの騎手の3着内率が父の平均の1.15倍以上・20走以上）を足し、
# 今の資料（検証期間の結果を含む公開データ由来の資料は除く）で4つの重みを532Rに当てはめ直した（debug/2026-11-07/accuracy/）。
# 9/5〜10/4で当てはめて10/5〜11/1で測ると騎手欄の上乗せ +0.054/R〔+0.026〜+0.082〕、1位の3着内 58.4→60.4%。
# 走数の少ない資料を平均へ寄せる形・性別の最適コース・条件の向き不向き・得意重賞・上位コースは上乗せなし（shrink.txt・parts.txt）。
PRE_REVIEW_VERSION = "engine-v2-2026-11-07-jockey"
ENGINE_VERSION = "engine-v2-2026-12-13-juvenile"
MD_DISTANCE_TRIAL_VERSION = "md-distance-2026-11-21-v1"
W_RATING = 0.83         # 力の点（レース平均との差）÷ RATING_SD あたり
RATING_SD = 60.9
W_MD = 0.39             # log(資料の目安 ÷ MD_POOL)。近走が手元にある馬
W_MD_NEW = 1.26         # 同じ。近走が手元にない馬（新馬・初めて見る馬。力の点がクラスの平均しかない）
W_JOCKEY = 0.68         # 資料の騎手欄に当たる騎手が乗る（1/0）
MD_POOL = 0.24          # 資料のない父の馬はこの目安と同じ扱い（当てはめで「資料のある父かどうか」の差は +0.06±0.06）
W_FORM_FALLBACK = 0.29  # 力の点が出せないレースだけ、前の成績（着順）の点で代用（着順だけの当てはめ 0.76 ÷ 2.6点）
PTS_SCALE = 2.5         # 点＝勝つ見込みの対数のレース平均との差×2.5（前の点と同じくらいの幅。印の点差の基準をそのまま使う）


def _pl_top3(p):
    """勝つ見込み p から、1〜3着の順に選ばれる形（Harville）で3着内の見込み"""
    n = len(p)
    if n <= 3:
        return [1.0] * n
    out = [0.0] * n
    for i in range(n):
        for j in range(n):
            if j == i:
                continue
            pij = p[i] * p[j] / max(1e-12, 1 - p[i])
            rest = max(1e-12, 1 - p[i] - p[j])
            for k in range(n):
                if k == i or k == j:
                    continue
                q = pij * p[k] / rest
                out[i] += q
                out[j] += q
                out[k] += q
    return out


def _engine_points(horses, scored):
    """力の点＋資料の目安 → 点・勝つ見込み・3着内の見込み（2026-11-03）。scored に書き込む。"""
    fr = [(h.get("form_rating") or {}) for h in horses]
    rated = [x["rating"] for x in fr if isinstance(x.get("rating"), (int, float))]
    mean_r = sum(rated) / len(rated) if rated else None
    util = []
    for h, x, s_ in zip(horses, fr, scored):
        why = []
        if mean_r is not None and isinstance(x.get("rating"), (int, float)):
            rel = x["rating"] - mean_r
            u = W_RATING * rel / RATING_SD
            s_["rating"], s_["rating_runs"] = round(rel, 1), x.get("runs") or 0
            if x.get("runs"):
                why.append("力の点 %+.0f（近%d走×その時の相手の強さ、このレースの平均比）" % (rel, min(x["runs"], 5)))
            else:
                why.append("力の点 %+.0f（2025年11月以降のJRA平地の近走が手元になく、クラスの平均から）" % rel)
        else:
            u = W_FORM_FALLBACK * s_["form"]
            s_["rating"], s_["rating_runs"] = None, None
            why.append("力の点が出せないため着順の点 %.1f で代用" % s_["form"])
        sbk = h.get("sire_book") or {}
        est = (sbk.get("md_top3") or {}).get("est")
        if isinstance(est, (int, float)) and est > 0:
            new = not (x.get("runs") or (mean_r is None and (h.get("n_past") or 0)))
            u += (W_MD_NEW if new else W_MD) * math.log(est / MD_POOL)
            s_["md_est"] = round(est, 4)
            why.append("資料の目安 %.0f%%（%s産駒の今日の条件での3着内率%s）" % (
                est * 100, sbk.get("name", ""), "。近走が手元にないので重く" if new else ""))
        else:
            s_["md_est"] = None
        j, bt = sbk.get("jockey") or {}, sbk.get("base_top3")
        if j.get("top3") is not None and (j.get("n") or 0) >= 20 and bt and j["top3"] / bt >= 1.15:
            u += W_JOCKEY
            s_["md_jockey"] = round(j["top3"] / bt, 2)
            why.append("資料の騎手欄 %s（%s産駒で%d走・3着内%.0f%%＝父の平均の%.2f倍）" % (
                j.get("jockey", ""), sbk.get("name", ""), j["n"], j["top3"] * 100, j["top3"] / bt))
        else:
            s_["md_jockey"] = None
        util.append(u)
        s_["why"] = why + s_["why"]
    if not util:
        return
    m, top = sum(util) / len(util), max(util)
    ex = [math.exp(u - top) for u in util]
    p = [e / sum(ex) for e in ex]
    for s_, u, pw, pt in zip(scored, util, p, _pl_top3(p)):
        s_["pts"] = round(PTS_SCALE * (u - m), 2)
        s_["p_win"], s_["p_top3"] = round(pw, 4), round(pt, 4)
        s_["version"] = ENGINE_VERSION


def md_effects(horses, formmap):
    """同じ全出走馬で資料の2項目を順番に外す。レース平均の移動を含む点差と順位。

    採点関数に渡す写しだけを変更。印の追加条件・旧点・買い目には使わない。
    """
    if not horses or any(h.get("key") not in formmap or not str(h.get("umaban") or "").isdigit()
                         for h in horses):
        return {}
    keys = [h["key"] for h in horses]
    if len(set(keys)) != len(keys):
        return {}
    def score(use_sire):
        changed = [dict(h, sire_book=dict(h.get("sire_book") or {}, jockey=None) if use_sire else {})
                   for h in horses]
        scored = [dict(form=formmap[k]["form"], why=[]) for k in keys]
        _engine_points(changed, scored)
        return {k: s["pts"] for k, s in zip(keys, scored)}

    def ranks(points):
        order = sorted(horses, key=lambda h: (-points[h["key"]], int(h["umaban"])))
        return {h["key"]: i for i, h in enumerate(order, 1)}

    plain, sire = score(False), score(True)
    live = {k: formmap[k]["pts"] for k in keys}
    rank_plain, rank_live = ranks(plain), ranks(live)
    return {k: dict(version=ENGINE_VERSION, plain_pts=plain[k], sire_pts=sire[k],
                    sire_delta=round(sire[k] - plain[k], 2), jockey_delta=round(live[k] - sire[k], 2),
                    rank_before=rank_plain[k], rank_after=rank_live[k]) for k in keys}


def _distance_trial_marks(horses, real_odds=False):
    """距離別MD試算（2026-11-21 Codex 作。表示と発走前の記録だけで、本番の点・印は ai_marks のまま）。

    資料の目安（md_top3.est）だけを md_condition_guide.distance_estimate（同じ路面の距離帯の実測を、その路面の
    産駒全体へ60走ぶん寄せた率）に替えた写しで、承認済みの ai_marks をそのまま回す。
    2026-11-21 Claude：Codex は ai_marks・_engine_points に distance_trial の引数を足して同じことをしていたため、
    承認版と比べるテスト（test_scoring_algorithm_only_changed_by_user_direction）が落ちていた → 関数の外へ出した。
    保存済みの958Rで、本番の印・点と試算の全項目が直す前と一致（debug/2026-11-21/md-joint/trial_equivalence.py）。
    """
    trial = []
    for h in horses:
        sbk = h.get("sire_book")
        if sbk:
            h = dict(h, sire_book=dict(sbk, md_top3={"est": md_condition_guide.distance_estimate(sbk)}))
        trial.append(h)
    out = ai_marks(trial, real_odds=real_odds)
    for x in out:
        x["version"] = MD_DISTANCE_TRIAL_VERSION
        x["why"] = [w.replace("資料の目安 ", "同じ路面の距離帯の実測を使った資料の試算 ", 1) if w.startswith("資料の目安 ") else w
                    for w in x.get("why", [])]
    return out


def ai_marks(horses, real_odds=False):
    """血統エンジン（参考評価）：力の点＋資料の目安。市場（オッズ）は意図的に見ない（1倍台の扱いだけ実オッズを見る）。

    2026-11-03 から点は _engine_points（力の点・資料の目安、532Rで当てはめた重み）。
    成績7割・血統3割＋資料×0.5 の旧点は old_pts として残し、消・穴馬の判定（ユーザー指定）と表示に使う。
    後続期間で市場を上回る優位性は確認できていないため、主予想の確率には使用しない。
    各評価に根拠を添え、資料がない項目を0%の成績として補間しない。
    """
    scored = []
    for h in horses:
        pts, why = 0.0, []
        f = lambda k, d=None: h.get(k, d)

        # ========================================================
        # 配点の設計（ユーザー指定 2026-09-12）
        #   「成績（不利を考慮）や直近・その競馬場での戦績 7割 ／ 血統 3割」
        #   血統は距離・適性の判定に使い、消し要素と穴馬を見つける役割。
        # 成績パートと血統パートを別々に積んで、最後に 7:3 で合成する。
        # ========================================================
        form, ped, why = 0.0, 0.0, []
        book = 0.0   # ユーザー提供の産駒資料（2026-10-24 から成績・血統とは別枠で強く効かせる）

        # ---------- 成績（7割） ----------
        lf = f("last_finish")
        lm = f("last_margin")
        if lf == 1:
            form += 2.0; why.append("前走1着")
        elif lf in (2, 3):
            form += 1.4; why.append("前走%d着" % lf)
            if lm is not None and lm <= 0.3:
                form += 0.4; why.append("前走%.1f秒差" % lm)
        elif lf in (4, 5):
            form += 0.5; why.append("前走%d着" % lf)
            if lm is not None and lm <= 0.5:
                form += 0.4; why.append("前走%.1f秒差の善戦" % lm)
        elif lf and lf >= 10:
            form -= 1.5; why.append("前走%d着" % lf)
        elif lf and lf >= 6:
            form -= 0.5; why.append("前走%d着" % lf)

        av = f("avg_finish5")
        if av is not None:
            if av <= 3.0:
                form += 1.5; why.append("5走平均%.1f着" % av)
            elif av <= 5.0:
                form += 0.7; why.append("5走平均%.1f着" % av)
            elif av >= 9.0:
                form -= 2.0; why.append("5走平均%.1f着" % av)
            elif av >= 7.0:
                form -= 1.0; why.append("5走平均%.1f着" % av)

        n_past = f("n_past") or 0
        in3 = f("in3_count") or 0
        if n_past >= 3:
            if in3 / min(n_past, 5) >= 0.6:
                form += 1.2; why.append("近%d走で3着内%d回" % (min(n_past, 5), in3))
            elif in3 == 0:
                form -= 1.5; why.append("近%d走すべて着外" % min(n_past, 5))
        if (f("double_digit_count") or 0) >= 3:
            form -= 1.0; why.append("二桁着順%d回" % f("double_digit_count"))

        # **不利の考慮**。着順が悪くても不利があったなら割り引かない（=加点で戻す）
        tr = f("trouble") or 0
        if tr >= 0.5:
            form += min(tr, 1.2)
            tw = f("trouble_why") or []
            why.append("不利の疑い（%s）" % (tw[0] if tw else ""))

        # **その競馬場での戦績**
        svr = f("same_venue_runs") or 0
        if svr >= 2:
            rate = f("same_venue_rate") or 0
            if rate >= 0.5:
                form += 1.0; why.append("同競馬場%d走で3着内%d回" % (svr, f("same_venue_in3")))
            elif rate == 0:
                form -= 0.8; why.append("同競馬場%d走で3着内なし" % svr)
        elif f("same_venue_best") == 1:
            form += 0.6; why.append("同場で勝ち鞍")

        # 好走時の馬体重／調教（当日情報。出ていれば成績側に加える）
        wj = f("weight_judge") or {}
        # 2歳で比較できる体重が1走だけなら、範囲の内外を好悪の根拠にしない。
        single_weight = engine_review.single_weight(h)
        if single_weight and wj.get("in_range") is not None:
            why.append("2歳で好走時の馬体重は1走のみ。体重による加減点・消しを保留")
        elif wj.get("in_range") is True:
            form += 0.8; why.append("好走時の体重帯")
        elif wj.get("in_range") is False:
            form -= 1.2; why.append("好走時の体重帯から外れ（%+.1fkg）" % (wj.get("diff_from_mean") or 0))
        og = f("oikiri") or {}
        if og.get("grade") == "A":
            form += 1.0; why.append("追い切りA")
        elif og.get("grade") == "B":
            form += 0.4; why.append("追い切りB")
        elif og.get("grade") in ("D", "E"):
            form -= 1.0; why.append("追い切り%s" % og["grade"])

        # ---------- 血統（3割）：距離・適性を判定する ----------
        sbk = f("sire_book")
        # 2026-11-29：母父の距離別（netkeiba）は点・穴・消から外した。ユーザー「母父この距離 これ機能してないと思う 馬にもよるし邪魔かも」
        # → 手元の2年分28,862走で、人気からの見込み比が 0.85倍以下（消の材料）1.14倍・中立1.12倍・1.05倍以上1.15倍＝当たり外れを分けていない
        # （debug/2026-11-29/bms-distance/check.txt）。父の距離（資料に距離表がない父だけ）はそのまま。母父の距離別は馬の詳細に表示だけ残す。
        for lab, st, w in (("父", f("sire_stats"), 1.2),):
            if not st or st["n"] < 300 or st.get("rel") is None or st.get("top3_rate") is None:
                continue
            # 父の距離はユーザー提供の産駒資料を優先する（2026-10-24「渡した産駒傾向のデータを強く反映して」）。
            # 資料の距離表で採点した父は、netkeibaの距離別を重ねて数えない。
            if lab == "父" and sbk and (sbk.get("distance") or {}).get("rel") is not None:
                continue
            rel = st["rel"]
            if rel >= 1.05 or rel <= 0.95:
                ped += w * max(-1.5, min(1.5, (rel - 1.0) / 0.10))
                why.append("%sこの距離 %.2f倍（%d走 複勝%.0f%%）"
                           % (lab, rel, st["n"], st["top3_rate"] * 100))
        # 種牡馬の詳細データ（送られてきた「完全データ」）。
        # netkeiba の距離別より細かく、競馬場別・勝利数上位コースまで見られる。
        # 2026-10-24 ユーザー指定「馬の分析は渡した産駒傾向のデータを強く反映して」:
        # 血統（3割）の中で産駒資料を主役にする。競馬場・距離・上位コースの重みを上げ、
        # 馬場状態・クラス・資料の騎手・得意/不得意重賞も採点に入れる。7:3 の比は変えない。
        # 資料の「ローカル」「道悪」（簡易版）は定義がないので採点しない。
        sparse_sire = engine_review.sparse_sire(h)
        if sparse_sire:
            why.append("2歳で父の同じ路面の産駒資料は少数。参考表示のみ")
        elif sbk:
            clamp = lambda r0: max(-1.5, min(1.5, (r0 - 1.0) / 0.10))
            base_t3 = sbk.get("base_top3")
            # 比べる相手は「資料のある全種牡馬の同じ条件」。rel_adj＝他の父と比べた向き不向き（少ない走数は1へ引き戻し済み）。
            for key, lab, w in (("venue", "競馬場", 2.0), ("distance", "距離", 2.0), ("baba", "馬場", 1.5), ("class", "クラス", 1.0)):
                x = sbk.get(key)
                if x and x.get("scoring_eligible") is False:
                    continue  # 母数未掲載の会場率は参考表示。推定母数で点を作らない。
                if key == "baba" and not sbk.get("baba_official"):
                    continue  # 想定の馬場では点を動かさない（発表後に効く）
                if x and x.get("rel_adj") is not None and x.get("top3") is not None:
                    r0 = x["rel_adj"]
                    if r0 >= 1.03 or r0 <= 0.97:
                        book += w * clamp(r0)
                        why.append("%s %s%s 他の父比%.2f倍（複勝%.0f%%）" % (sbk["name"], lab,
                                   "（%s）" % (x.get("state") or x.get("class") or "") if key in ("baba", "class") else "",
                                   r0, x["top3"] * 100))
            j = sbk.get("jockey")
            if j and j.get("top3") is not None and j.get("n", 0) >= 20 and base_t3:
                r0 = j["top3"] / base_t3
                if r0 >= 1.15:
                    book += 0.8
                    why.append("%s 資料の騎手ベスト5 %s（%d走 複勝%.0f%%）" % (sbk["name"], j["jockey"], j["n"], j["top3"] * 100))
            for key, sign, lab in (("good_races", 1, "得意重賞"), ("bad_races", -1, "不得意重賞")):
                if sbk.get(key):
                    book += 0.6 * sign
                    why.append("%s 資料の%s %s" % (sbk["name"], lab, sbk[key]["race"]))
            # 勝利数上位コースは「多く走るコース」が並ぶだけなので、載っているだけでは加点しない。
            # そのコースの3着内率が父の全体平均よりどれだけ高いか（少ない走数は引き戻し）で評価する。
            # 誤植疑いで複勝率を落とした行（top3 が None）は採点しない。
            tc = sbk.get("top_course")
            if tc and tc.get("top3") is not None and base_t3:
                r0 = 1 + (tc["top3"] / base_t3 - 1) * tc["n"] / (tc["n"] + 60)
                if r0 >= 1.03 or r0 <= 0.97:
                    book += 1.0 * clamp(r0)
                    why.append("%s 勝利数上位コース %s（%d走 複勝%.0f%%、全体比%.2f倍）"
                               % (sbk["name"], tc["course"], tc["n"], tc["top3"] * 100, r0))

        rs = f("score") or 0
        if rs:
            ped += rs * 0.5
            hits = [x["claim"][:18] for x in (f("hits") or []) if x.get("weighted_effect")]
            if hits:
                why.append("傾向: " + "、".join(hits[:2]))
        sl = (f("sireline") or {}).get("line")
        if sl and sl != "不明" and not sl.startswith("netkeiba"):
            why.append("父系 %s" % sl)

        # 資料の「最適コース」が、この馬の性別（セン馬は牡）で今日のコースに当たる（scripts/sire_sex.py）。
        # ユーザー指定 2026-10-31「MD産駒別成績牡馬や牝馬で得意なコースとか書いてあると思うから忘れないで」。
        # 最適コースには率の印字がないので、得意重賞と同じ +0.6。過去242Rで◎が変わるのは3R・◎の3着内121→122
        # （debug/2026-10-31/sex-course/check_sex_course.txt）。前向き記録の候補が読む book は変えず book_sex に分け、
        # 点検した範囲（総合点の順位）に留めるため穴馬の判定（ped + book）には入れない。
        book_sex = 0.0
        sx = f("sire_sex") or {}
        if (sx.get("best") or {}).get("match"):
            book_sex = 0.6
            sx["best"]["scored"] = True
            why.append("%s 資料の%sの最適コース %s" % (sx["sire"], sx["sex"], sx["best"]["match"]))

        # ---------- 旧点（2026-11-03 から印には使わない。表示と穴馬の判定に残す） ----------
        # 成績7割・血統3割（ユーザー指定 2026-09-12）に、産駒資料を別枠で足す
        # （ユーザー指定 2026-10-24「確かなエビデンスがあるのでかなり比重を大きく」）。重みは BOOK_WEIGHT。
        old_pts = form * 0.7 + ped * 0.3 + (book + book_sex) * BOOK_WEIGHT
        h["_form"], h["_ped"], h["_book"] = round(form, 2), round(ped, 2), round(book, 2)

        # --- 消しの判定 ---
        # ユーザー指針（2026-09-12）:
        #   「レース傾向・血統・好走時馬体重・調教を全て考慮し、
        #    この戦績じゃ来ないというものを消す」
        # 単独の材料では消さない。**2つ以上が重なったときだけ消す**。
        kill, kw = 0, []
        # 戦績
        av = f("avg_finish5")
        if av is not None and av >= 9.0:
            kill += 1; kw.append("5走平均%.1f着" % av)
        if (f("double_digit_count") or 0) >= 3:
            kill += 1; kw.append("近5走で二桁着順%d回" % f("double_digit_count"))
        if f("in3_count") == 0 and (f("n_past") or 0) >= 4:
            kill += 1; kw.append("近%d走すべて着外" % f("n_past"))
        if engine_review.first_dirt(h):
            why.append("2歳の中央初ダート。芝の近走を評価し、ダートの距離実績がないことは消しに数えない")
        elif f("near_dist_runs") == 0 and (f("n_past") or 0) >= 3:
            # past.features の集計は同じ路面の近走に限定。別路面や以前の出走は否定しない。
            kill += 1
            kw.append("近%d走に今回と同じ路面で距離±200mの出走なし" % f("n_past"))
        # 血統（この条件が明確に不向き）
        sbk = f("sire_book") or {}
        for lab, st in (("父", f("sire_stats")),):   # 母父は 2026-11-29 に外した（上の旧点と同じ理由）
            if lab == "父" and (sbk.get("distance") or {}).get("rel") is not None:
                continue  # 父の距離は産駒資料で判定する
            if st and st["n"] >= 300 and st.get("rel") is not None and st["rel"] <= 0.85:
                kill += 1; kw.append("%sこの距離×%.2f" % (lab, st["rel"]))
        # 産駒資料で競馬場か距離がはっきり不向き（他の父比0.85倍以下）なら、消しの材料を1つ数える
        bad = [(lab, (sbk.get(k) or {}).get("rel_adj")) for k, lab in (("venue", "競馬場"), ("distance", "距離"))
               if (sbk.get(k) or {}).get("scoring_eligible") is not False
               and (sbk.get(k) or {}).get("rel_adj") is not None and sbk[k]["rel_adj"] <= 0.85]
        if bad and not sparse_sire:
            kill += 1; kw.append("%s 資料で%s" % (sbk.get("name", ""), "・".join("%s×%.2f" % x for x in bad)))
        # レース傾向（マイナスのルールが効いている）
        if (f("score") or 0) <= -2:
            kill += 1
            neg = [x["claim"][:20] for x in (f("hits") or []) if (x.get("weighted_effect") or 0) < 0]
            if neg:
                kw.append("傾向: " + "、".join(neg[:2]))
        # 好走時馬体重（当日の馬体重が出ていれば、好走時の帯から外れていないか）
        if not single_weight and wj.get("in_range") is False:
            kill += 1
            reason = "好走時の体重帯から外れている"
            n_good = (f("weight") or {}).get("n_good")
            if n_good and wj.get("good_range") and wj.get("today") is not None:
                lo, hi = wj["good_range"]
                ref = f"{lo}kg" if lo == hi else f"{lo}〜{hi}kg"
                count = "1走のみ" if n_good == 1 else f"{n_good}走"
                reason += f"（3着以内{count}、{ref}に対し今回{wj['today']}kg）"
            kw.append(reason)
        # 調教（未取得のレースが多い。取れていれば評価C/D以下を材料にする）
        og = f("oikiri") or {}
        if og.get("grade") in ("D", "E"):
            kill += 1; kw.append("追い切り評価%s" % og["grade"])

        # ---------- 穴馬の判定 ----------
        # ユーザー指定: 「距離や適性は血統で判断し、まずそれで消し要素や穴馬を見つける」
        # 成績は地味でも血統的にこの条件が合っている馬＝人気が落ちるが適性はある馬。
        ana, ana_why = False, []
        if ped + book >= 1.0 and form < 1.0 and kill < 2:
            ana = True
            ana_why = [w for w in why if "この距離" in w or "傾向:" in w or "父系" in w
                       or (f("sire_book") and w.startswith(f("sire_book")["name"]))]

        scored.append({"key": h.get("key") or h.get("horse_id") or h.get("name"),
                       "ana": ana, "ana_why": ana_why,
                       "umaban": h.get("umaban"), "name": h.get("name"),
                       "pts": None, "old_pts": round(old_pts, 2),
                       "form": round(form, 2), "ped": round(ped, 2), "book": round(book, 2),
                       "book_sex": round(book_sex, 2),
                       "why": why,
                       "kill": kill, "kill_why": kw})

    # 点（力の点＋資料の目安）。印はこの点の順に配る（2026-11-03）。
    _engine_points(horses, scored)

    # --- 印の配り方 ---
    # 印は**レース内で各1頭ずつ**。◎○▲△☆ を順位順に1頭だけ配る。
    # （以前は「点差0.5以内なら全部○」としていたため、1レースに○が複数、△が大量に付いていた）
    #
    # ただし順位だけで機械的に配らない。実測（先週72R）で「1位との点差」が効いていた:
    #   同点(1位) 1.32 / 0〜1点差 1.12 / 1〜2点差 0.88 / 3点差以上 0.88
    # よって**1位から離れすぎた馬には下位の印を付けない**。無印のままにする。
    scored.sort(key=lambda x: -x["pts"])
    for s_ in scored:
        s_["mark"] = ""

    # 消し: **材料が2つ以上重なった馬**だけを消す。単独材料では消さない。
    rest = []
    for s_ in scored:
        if s_.get("kill", 0) >= 2:
            s_["mark"] = "消"
            # 消しの理由は kill_why だけを出す。why にはプラス材料も混ざるため
            # 連結すると「消しなのに父この距離○」のような矛盾した表示になる。
            seen = set()
            s_["why"] = [x for x in s_["kill_why"] if not (x in seen or seen.add(x))]
        else:
            rest.append(s_)

    if rest:
        top = rest[0]["pts"]
        # (印, 1位との最大点差, 最低点)
        plan = [("◎", 0.0, 0.5), ("○", 1.0, 0.3), ("▲", 1.8, 0.0),
                ("△", 2.6, -0.5), ("☆", 3.4, -1.0)]
        for i, (mk, max_gap, min_pts) in enumerate(plan):
            if i >= len(rest):
                break
            cand = rest[i]
            if mk == "◎":
                if cand["pts"] >= min_pts:
                    cand["mark"] = "◎"
                continue
            gap = top - cand["pts"]
            if gap <= max_gap * MARK_GAP_SCALE and cand["pts"] >= min_pts:
                cand["mark"] = mk
            # 点差が開いたらそこで打ち切る（以降の印も付けない）
            else:
                break

    # 単勝1倍台の馬（実オッズのときだけ）は、無印・消し・▲以下にしない（ユーザー指定 2026-10-25）。
    # ◎は血統エンジンの判断のまま。◎がいれば○に入れ、元の○以下は1つずつ下げる（☆は外れる）。
    # 保存済み予想の答え合わせで、1倍台7頭のうち血統エンジン無印の3頭中2頭が1着だった。
    if real_odds:
        order = ["◎", "○", "▲", "△", "☆"]
        odds_of = {(h.get("key") or h.get("horse_id") or h.get("name")): h.get("odds") for h in horses}
        favs = sorted((s_ for s_ in scored if isinstance(odds_of.get(s_["key"]), (int, float))
                       and 1.0 <= odds_of[s_["key"]] < FAV_ODDS and s_["mark"] not in ("◎", "○")),
                      key=lambda s_: odds_of[s_["key"]])
        for fav in favs:
            marked = sorted((s_ for s_ in scored if s_["mark"] in order and s_ is not fav),
                            key=lambda s_: order.index(s_["mark"]))
            slot = 1 if marked and marked[0]["mark"] == "◎" else 0
            marked.insert(slot, fav)
            for s_ in scored:
                if s_["mark"] in order or s_ is fav:
                    s_["mark"] = ""
            for i, s_ in enumerate(marked[:len(order)]):
                s_["mark"] = order[i]
            fav["why"] = ["単勝%.1f倍（1倍台）：市場の強い支持で%sに置く（ユーザー指定）" % (odds_of[fav["key"]], fav["mark"])] + \
                [w for w in fav["why"] if not w.startswith("単勝")]
    return scored


    return scored


# 印 → スコア。◎がいちばん強い。市場確率をこの値で傾ける
# 印 → スコア。◎がいちばん強い。市場確率をこの値で傾ける。
# **消しは 0。** マイナスを与えると、その馬の確率が他へ配り直されて
# 「消しを付けるほど残りの期待値が上がる」という嘘の数字になる。
# 消しは傾けるのではなく、その馬を含む買い目を候補から外すことで効かせる。
MARK_SCORE = {"◎": 3.0, "○": 2.0, "▲": 1.0, "△": 0.5, "☆": 0.5, "✓": 0.25, "消": 0.0}


def cmd_ev(race_id, marks_raw, budget, k, min_ev, types_raw, max_pts=12):
    """人が付けた印から確率を作り、全式別の期待値を出す。

    p_i ∝ p_market_i × exp(k × 印スコア_i)
    印が無い馬は傾き0＝市場のまま。全馬を対象に計算し、印の付いた馬だけが上下する。
    """
    import math
    nk.check_jra(race_id)
    if budget < 0 or max_pts < 1 or not math.isfinite(k) or not 0 <= k <= 2 or not math.isfinite(min_ev):
        out({"error": "invalid_parameters", "reason": "予算は0円以上、点数は1以上、kは0〜2の有限値で指定してください"})
        return
    f, race = race_file(race_id)
    if not race:
        out({"error": "not_synced", "race_id": race_id})
        return
    date = os.path.basename(os.path.dirname(f))
    card_update = card_state.refresh(race, date)
    if card_update['status'] in ('error', 'mismatch'):
        out({"error": "card_refresh_failed", "reason": card_update['reason']})
        return
    if not prediction.states_known(race['horses']):
        out({"error": "runner_status_unconfirmed", "reason": "出走状態が未確認の馬がいます。出馬表を再同期してください"})
        return
    runners = [h for h in race["horses"] if prediction.active(h)]
    numbers = [h.get("umaban") for h in runners]
    if not numbers or not all(numbers) or len(set(numbers)) != len(numbers):
        out({"error": "waku_unconfirmed", "race_id": race_id,
             "reason": "馬番が未確定または重複しているため、出馬表を再同期してください"})
        return
    date = os.path.basename(os.path.dirname(f))
    ctx = engine.race_context(race, date)
    marks = {}
    for part in (marks_raw or "").split(","):
        if ":" in part:
            u, mk = part.split(":", 1)
            if mk in MARK_SCORE:
                marks[u.strip()] = mk
    all_odds, ometa_all = odds_mod.fetch_all(race_id)
    ometa = ometa_all.get("1", {})
    if ometa.get("status") == "yoso":
        out({"error": "forecast_odds", "reason": "予想オッズは市場実測ではないため、期待値の試算は発売後です",
             "odds_meta": ometa, "plan": [], "total_stake": 0})
        return
    o = {str(int(key)): {"odds": x["low"], "ninki": x.get("ninki")}
         for key, x in all_odds.get("1", {}).items()}
    marks = {str(int(u)): mk for u, mk in marks.items() if u.isdigit()}
    if not o:
        out({"error": "no_odds", "reason": ometa.get("reason", ""), "odds_meta": ometa})
        return
    # 取消・除外の馬のオッズ（999.9 など）は照合と計算から外す。
    withdrawn = {h["umaban"] for h in race["horses"] if not prediction.active(h) and h.get("umaban")}
    o = {u: v for u, v in o.items() if u not in withdrawn}
    if set(o) != set(numbers):
        out({"error": "stale_runners", "reason": "出馬表とオッズの馬番が一致しません。取消または取得不足を確認して再同期してください"})
        return

    # 市場確率（控除率を除く）→ 印で傾ける
    raw = {}
    for h in runners:
        oo = (o.get(h["umaban"]) or {}).get("odds")
        raw[h["umaban"]] = (1.0 / oo) if oo and oo > 0 else 0.0
    tot = sum(raw.values()) or 1.0
    p, names, waku = {}, {}, {}
    import math
    tilt = {}
    for h in runners:
        u = h["umaban"]
        if not u or raw[u] <= 0:
            continue
        pm = raw[u] / tot
        sc = MARK_SCORE.get(marks.get(u), 0.0)
        tilt[u] = pm * math.exp(k * sc)
        names[str(int(u))] = h["name"]     # label_of は int 化した馬番で引く
        waku[u] = h["waku"]
    t2 = sum(tilt.values()) or 1.0
    for u, v in tilt.items():
        p[u] = v / t2

    want = set((types_raw or "1,4,5,6,7,8").split(","))
    want.discard("2")  # 複勝は明示指定されても購入候補にしない。
    all_odds = {t: v for t, v in all_odds.items() if t in want}
    for t, table in list(all_odds.items()):
        if (ometa_all.get(t) or {}).get("status") == "yoso":
            del all_odds[t]
            continue
        expected = bets_mod.expected_keys(t, p, waku)
        if t != "3" and withdrawn:
            # 取消馬を含む組み合わせは発売されない（オッズは 999.9 など）。照合から外す。枠連は枠単位なので外さない。
            table = all_odds[t] = {k: v for k, v in table.items()
                                   if not any(str(int(m)) in withdrawn for m in bets_mod._members(t, k, waku))}
        if set(table) != expected:
            ometa_all[t] = dict(ometa_all.get(t) or {}, status="INCOMPLETE",
                               reason="オッズの組合せが不足または出馬表と不一致", expected=len(expected), received=len(table))
            del all_odds[t]
    ms = {u: MARK_SCORE.get(mk, 0.0) for u, mk in marks.items()}
    kill = {u for u, mk in marks.items() if mk == "消"}
    rows = (bets_mod.evaluate(p, waku, all_odds, names=names, k=k, mark_score=ms,
                              exclude=kill) if all_odds else [])
    # 参考計算だけを返す。予算配分・ケリー・全額配分はアプリから廃止。
    # 古いクライアント向け plan/total/summary は空のまま維持する。
    reference_rows = [{kk: vv for kk, vv in r.items() if kk not in ("horses", "kelly")}
                      for r in rows]
    per_type = {}
    for t, tn in bets_mod.TYPE_NAME.items():
        if t not in all_odds:
            continue
        type_rows = [r for r in reference_rows if r["type"] == t]
        per_type[t] = {"type_name": tn, "rows": type_rows[:20], "n_rows": len(type_rows),
                       "plan": [], "total": 0, "summary": None,
                       "n_candidates": sum(r["ev"] > min_ev for r in type_rows)}

    horses = []
    for h in runners:
        u = h["umaban"]
        if u not in p:
            continue
        oo = (o.get(u) or {}).get("odds")
        horses.append({"umaban": u, "name": h["name"], "waku": h["waku"],
                       "mark": marks.get(u, ""), "killed": u in kill, "odds": oo,
                       "p_market": round(raw[u] / tot, 5), "p": round(p[u], 5),
                       "ev_tansho": round(p[u] * oo - 1, 4) if oo else None})
    horses.sort(key=lambda x: -x["p"])
    out({"race_id": race_id, "race_name": race.get("race_name"), "context": ctx,
         "k": k, "budget": budget, "min_ev": min_ev, "marks": marks,
         "odds_status": {t: v.get("status") or v.get("reason") for t, v in ometa_all.items()},
         "odds_meta": ometa_all,
         "max_pts": max_pts,
         "n_candidates": sum(r["ev"] > min_ev for r in rows),
         "horses": horses,
         "bets": reference_rows[:80],
         "plan": [], "total_stake": 0,
         "per_type": per_type, "plan_summary": None,
         "mode": "reference", "recommendations_removed": True,
         "calibrated": False,
         "killed": sorted(kill, key=lambda x: int(x) if x.isdigit() else 99),
         "warning": ("参考計算・未検証。プラス表示は利益の実証ではなく、購入や金額の推奨ではありません。"
                     "確率は各式別の市場オッズから作り、印で傾けている。"
                     "無印では各式別内の期待値が揃う（オッズの丸め・レンジにより控除率と差がある）。"
                     "ワイドは通常3組的中として計算し、下限オッズを使う保守的な近似。"
                     "複数券・式別をまたぐ同時的中率は推定しない。"
                     "プラスが出るのは印がそのぶん市場より強く主張しているということ。"
                     "消しは期待値を動かさない——その馬を含む買い目を候補から外すだけ。")})


def cmd_rules():
    rs = engine.load_rules(only_active=False)
    out({"rules": [{"id": r["id"], "claim": r["claim"], "kind": r.get("kind"),
                    "confidence": r["confidence"], "effect": r["effect"],
                    "status": r["status"], "missing": r.get("missing", ""),
                    "source": r["_source"], "derived": r.get("derived", False),
                    "conflicts": r.get("conflicts", []),
                    "weight": engine.CONF_WEIGHT.get(r["confidence"], 1.0)} for r in rs]})


def cmd_ledger():
    import csv
    p = os.path.join(BASE, "ledger", "rules_performance.csv")
    rows = list(csv.DictReader(open(p, encoding="utf-8"))) if os.path.exists(p) else []
    agg = {}
    for r in rows:
        a = agg.setdefault(r["rule_id"], {"rule_id": r["rule_id"], "races": 0, "n": 0,
                                          "top3": 0, "win": 0, "ret": 0.0})
        a["races"] += 1
        a["n"] += int(r["n_hit"])
        a["top3"] += int(r["hit_top3"])
        a["win"] += int(r["hit_win"])
        a["ret"] += float(r["ret_hit"]) * int(r["n_hit"])
    for a in agg.values():
        n = max(1, a["n"])
        a["top3_rate"] = round(a["top3"] / n, 4)
        a["win_rate"] = round(a["win"] / n, 4)
        a["return"] = round(a["ret"] / n, 3)
    out({"rows": len(rows), "rules": sorted(agg.values(), key=lambda x: -x["top3_rate"])})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("arg", nargs="?")
    ap.add_argument("--budget", type=int, default=10000)
    ap.add_argument("--k", type=float, default=engine.K_DEFAULT)
    ap.add_argument("--min-ev", dest="min_ev", type=float, default=0.0)
    ap.add_argument("--marks", default="")
    ap.add_argument("--bet", default="4", help="combos: 式別（1単勝 2複勝 3枠連 4馬連 5ワイド 6馬単 7三連複 8三連単）。枠連の欄は枠番")
    ap.add_argument("--mode", default="form", choices=("form", "box"), help="combos: フォーメーションかボックス")
    ap.add_argument("--cols", default="", help="combos: 各欄の馬番。欄は | 、馬番は , で区切る（例 8|11,1|11,1,10）")
    ap.add_argument("--fresh", action="store_true", help="combos: オッズの短い覚え（COMBOS_ODDS_TTL）を使わず読む")
    ap.add_argument("--types", default="1,4,5,6,7,8")   # 複勝(2)は既定から外す（ユーザー指定 2026-09-12）
    ap.add_argument("--max-pts", dest="max_pts", type=int, default=12,
                    help="互換用。購入点数・掛け金の提案は廃止済み")
    ap.add_argument("--baba", default=None, choices=("良", "稍重", "重", "不良"),
                    help="馬場の想定。発表値は context.baba_official に残す")
    ap.add_argument("--fetch", action="store_true", help="scoreboard: 発走後のレースの結果を取りに行く")
    a = ap.parse_args()
    try:
        if a.cmd == "races":
            cmd_races(a.arg)
        elif a.cmd == "saved":
            cmd_saved()
        elif a.cmd == "forecasts":
            cmd_forecasts(a.arg)
        elif a.cmd == "tickets":
            cmd_tickets(a.arg, a.marks)
        elif a.cmd == "winodds":
            cmd_winodds(a.arg)
        elif a.cmd == "combos":
            cmd_combos(a.arg, a.bet, a.mode, a.cols, fresh=a.fresh)
        elif a.cmd == "strategy-lock":
            cmd_strategy_lock(a.arg)
        elif a.cmd == "scoreboard":
            cmd_scoreboard(a.fetch)
        elif a.cmd == "lock":
            if not re.fullmatch(r"\d{8}", a.arg or ""):
                out({"error": "invalid_date", "reason": "日付は YYYYMMDD"})
            else:
                cmd_lock(a.arg)
        elif a.cmd == "sync":
            cmd_sync(a.arg)
        elif a.cmd == "analyze":
            cmd_analyze(a.arg, a.budget, a.k, a.baba)
        elif a.cmd == "rules":
            cmd_rules()
        elif a.cmd == "ledger":
            cmd_ledger()
        elif a.cmd == "ev":
            cmd_ev(a.arg, a.marks, a.budget, a.k, a.min_ev, a.types, a.max_pts)
        elif a.cmd == "picks":
            cmd_picks(a.arg, a.min_ev, a.budget, a.k)
        elif a.cmd == "past-days":
            import past_results
            out({"days": past_results.days()})
        elif a.cmd == "past-results":
            import past_results
            out(past_results.results(a.arg or ""))
        elif a.cmd == "pnl":
            # あなたの収支（「買った」で記録したレースの使った額・払戻・差し引き）。通信しない。2026-11-21
            import pnl
            out(pnl.report())
        elif a.cmd == "smappy":
            # 投票内容から JRA スマッピーの購入用QRを作る（JRA へ3回送る。購入はしない）。2026-11-28
            import smappy
            try:
                payload = json.loads(a.arg or "{}")
            except ValueError:
                payload = None
            out(smappy.create(payload) if isinstance(payload, dict) else {"error": "bad_json", "reason": "JSON として読めません"})
        elif a.cmd == "smappy-latest":
            import smappy
            out({"latest": smappy.latest(a.arg or "") if re.fullmatch(r"\d{12}", a.arg or "") else None})
        elif a.cmd == "calibrate":
            import subprocess
            r = subprocess.run([sys.executable, os.path.join(HERE, "calibrate.py")],
                               capture_output=True, text=True)
            out({"text": r.stdout, "err": r.stderr[-2000:]})
        else:
            out({"error": "unknown_cmd", "cmd": a.cmd})
    except Exception as e:
        traceback.print_exc(file=sys.stderr)
        out({"error": str(e), "type": type(e).__name__})


if __name__ == "__main__":
    main()
