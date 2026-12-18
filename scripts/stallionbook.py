"""種牡馬ごとの詳細データ（data/stallions/*.json）を引く。

送られてきた「◯◯産駒完全データ」を取り込んだもの。netkeiba の距離別集計より
細かく、**競馬場別・馬場状態別・クラス別・1番人気時の成績**まで持っている。

引き方:
  look(父名, venue=..., surface=..., distance=..., baba=..., cls=..., ninki=...)
  → その条件での成績と、全体平均との比（rel）を返す。relが1.15なら得意条件。
"""
import os, re, json, glob, unicodedata
import jockey_names

BASE = os.path.expanduser("~/keiba")
DIR = os.path.join(BASE, "data", "stallions")
_DB = None
_ALIASES = None
# 資料の目安の土台（その路面の産駒の3着内率）に使う最小の走数。路面合計の代用・騎手欄と同じ20走（2026-11-13）
MIN_BASE_N = 20


def norm(s):
    s = unicodedata.normalize("NFKC", (s or "").replace(" ", " ")).strip()
    return re.sub(r"\s*\((米|英|仏|愛|独|伊|加|豪|新|香|南|伯|亜)\)\s*$", "", s).strip()


def db():
    global _DB
    if _DB is None:
        _DB = {}
        for f in glob.glob(os.path.join(DIR, "*.json")):
            with open(f, encoding="utf-8") as source:
                d = json.load(source)
            _DB[norm(d["name"])] = d
    return _DB


def resolve_sire(name, note=None):
    """保存出馬表にも、資料に明記された種牡馬の日英対応を適用する。"""
    key = norm(name)
    if not key or not key.isascii():
        return key
    global _ALIASES
    if _ALIASES is None:
        with open(os.path.join(BASE, "data", "stallion_aliases.json"), encoding="utf-8") as f:
            _ALIASES = {norm(row["name_en"]).casefold(): row for row in json.load(f)["aliases"]}
    entry = _ALIASES.get(key.casefold())
    born = re.search(r"(\d{4})年度産", note or "")
    if entry and not (entry.get("born") and born and int(born[1]) != entry["born"]):
        return norm(entry["name"])
    return key


def has(sire):
    return norm(sire) in db()


def canonical_race_name(value):
    """JRA重賞の確認済み別名だけを揃える。部分一致や春秋の推測はしない。

    2026-11-13：netkeiba の出馬表は「武蔵野ステークス」「まほろばステークス」のような正式名と「デイリー杯2歳S」のような略称が
    混ざり、資料（rules の参考資料・産駒資料の得意重賞）は略称で書く。「カップ」→「C」と、netkeiba のレース一覧の略称
    （2024年11〜12月：マイルCS・東スポ杯2歳S・朝日杯FS・ジャパンC・チャンピオンズC・阪神JF）に合わせる別名を足した。
    """
    value = re.sub(r"\s+", "", norm(value)).replace("ステークス", "S").replace("カップ", "C")
    return {"天皇賞・秋": "天皇賞(秋)", "天皇賞秋": "天皇賞(秋)",
            "天皇賞・春": "天皇賞(春)", "天皇賞春": "天皇賞(春)",
            "ヴィクトリアマイル": "ヴィクトリアM",
            "日本ダービー": "東京優駿", "ダービー": "東京優駿",
            "阪神ジュベナイルフィリーズ": "阪神JF",
            "マイルチャンピオンシップ": "マイルCS",
            "東京スポーツ杯2歳S": "東スポ杯2歳S",
            "朝日杯フューチュリティS": "朝日杯FS"}.get(value, value)


# 2026年版の資料・検算済み集計・公開データから作った資料の距離帯。内側の「〜X」は「前の帯の上〜X」の意味。
CANON_BANDS = {"芝": ("〜1200", "1400", "〜1600", "〜1800", "2000", "〜2400", "2500〜"),
               "ダート": ("〜1300", "〜1600", "〜1900", "2000〜")}


def pick_band(rows, surface, distance):
    """距離の行を選ぶ（距離別・1番人気の距離別）。2026-11-14：表がこの標準の帯だけでできているときは、標準の帯で
    今日の距離の帯を決めてから同じ名前の行を引き、その帯の行が無ければ None にする。出走が無かった帯の行は表に無いので、
    並び順で最初に当たる行を取ると、ダート1200mに「〜1600」（1301〜1600m）の行を当てる飛び越しが起きていた
    （Frankel・キセキなど走数の少ない父の表）。両端つきの帯（「1000〜1200」）などの形は、今までどおり並び順で最初に当たる行。"""
    mine = [x for x in rows if x.get("surface") == surface]
    canon = CANON_BANDS.get(surface)
    if canon and mine and all(x.get("band") in canon for x in mine):
        want = next((b for b in canon if _band_match(b, distance)), None)
        return next((x for x in mine if x["band"] == want), None)
    return next((x for x in mine if _band_match(x["band"], distance)), None)


def _band_match(band, distance):
    """「〜1200」「1400」「2500〜」のような表記に距離が入るか"""
    b = band.replace("m", "").strip()
    m = re.match(r"^〜(\d+)$", b)
    if m:
        return distance <= int(m.group(1))
    m = re.match(r"^(\d+)〜$", b)
    if m:
        return distance >= int(m.group(1))
    m = re.match(r"^(\d+)〜(\d+)$", b)
    if m:
        # 簡易版の「1400〜1600」（原表「芝14〜16」）。両端を含む
        return int(m.group(1)) <= distance <= int(m.group(2))
    m = re.match(r"^(\d+)$", b)
    if m:
        # 「1400」は1300超〜1400以下のような幅を指すことが多い
        v = int(m.group(1))
        return v - 100 < distance <= v
    return False


# ---------------------------------------------------------------- 他の父との比較（2026-10-24）
# 「その父の全体平均との比（rel）」は、条件そのものの有利不利も含む。GIはどの父でも全体平均より
# 走らず、長距離戦は頭数が少ないのでどの父でも3着内率が高い。資料のある馬だけが一律に上下しないよう、
# 資料のある全種牡馬で同じ条件の rel を平均し、それで割る（＝他の父と比べた向き不向き）。
# 走数が少ない区分は 1 に引き戻す（K 走ぶんの「平均並み」を足す）。
SHRINK_K = 60
_POOL = {}


def _surface_base(d, surface):
    rows = [x for x in d.get("distance", []) if x["surface"] == surface and x.get("top3") is not None]
    n = sum(x["n"] for x in rows)
    return (sum(x["top3"] * x["n"] for x in rows) / n, n) if n else (None, 0)


def _cond_rel(d, kind, surface, key):
    """その父の条件 key での (rel, 掲載走数)。未掲載の走数はNoneのまま返す。"""
    base, n_all = _surface_base(d, surface)
    if not base:
        return None, 0
    if kind == "venue":
        v = (d.get("venue", {}).get(key) or {}).get(surface)
        if not v or v.get("top3") is None:
            return None, 0
        return v["top3"] / base, v.get("n")
    if kind == "distance":
        x = pick_band(d.get("distance", []), surface, key)
        if x:
            return (x["top3"] / base, x["n"]) if x.get("top3") is not None else (None, 0)
        return None, 0
    if kind == "baba":
        for x in d.get("baba", []):
            if x["surface"] == surface and x["state"] == key and x.get("top3") is not None:
                return x["top3"] / base, x["n"]
        return None, 0
    if kind == "class":
        for x in d.get("class", []):
            if x["surface"] == surface and norm(x["class"]) == key and x.get("top3") is not None:
                return x["top3"] / base, x["n"]
        return None, 0
    return None, 0


def _pool_view(d):
    """他の父の平均に入れる数。通算の追記（book_site.py）がある父は誌面の数（book_only）で入れる。

    通算は開催ごとに増えるので、それで平均を動かすと、ほかの父の比が採点の境目（0.97〜1.03）をまたいで
    点・印が動いてしまう（2026-11-02、10/31東京10Rのレイデオロ 1.0276→1.0334 で+0.67点）。
    """
    if d.get("book_only") and d.get("scoring_basis_type") == "verified_snapshot":
        return d["book_only"]
    return dict(d, **d["book_only"]) if d.get("book_only") else d


def pool_rel(kind, surface, key):
    """同じ条件のrelを平均。実測0も含め、既知の走数20未満だけを除く。"""
    k = (kind, surface, key)
    if k not in _POOL:
        vals = [r for r, n in (_cond_rel(_pool_view(d), kind, surface, key) for d in db().values())
                if r is not None and (n is None or n >= 20)]
        _POOL[k] = (round(sum(vals) / len(vals), 4), len(vals)) if len(vals) >= 3 else (1.0, len(vals))
    return _POOL[k]


def adjusted(d, kind, surface, key):
    """他の父と比べた向き不向き（1が平均）。少ない走数は1へ引き戻す。戻り値 (adj, rel, pool, n)。"""
    rel, n = _cond_rel(d, kind, surface, key)
    if rel is None:
        return None
    pool, _ = pool_rel(kind, surface, key)
    if pool <= 0:
        return None  # 全父0%では比が定義できない。分母を推測して作らない。
    adj = rel / pool if n is None else 1 + (rel / pool - 1) * n / (n + SHRINK_K)
    return round(adj, 4), round(rel, 4), pool, round(n) if n is not None else None


def look(sire, venue=None, surface=None, distance=None, baba=None, cls=None, ninki=None, jockey=None, race_name=None):
    d = db().get(norm(sire))
    if not d:
        return None
    out = {"name": d["name"], "hits": [], "source_file": d.get("source_file"),
           "missing": d.get("missing", []), "warnings": d.get("warnings", [])}

    # 全体平均（距離別の合計から出す）
    tot_n = tot_t3 = 0
    for x in d.get("distance", []):
        if surface and x["surface"] != surface:
            continue
        if x.get("top3") is None:
            continue
        tot_n += x["n"]
        tot_t3 += x["top3"] * x["n"]
    base = (tot_t3 / tot_n) if tot_n else None
    # 2026-11-13 ユーザー「MDとかも問題とかないかチェックしといて」「より効果的なものに」：距離別の合計が20走未満なら
    # 土台にしない。Flightline のダート3走（3着内100%）・チュウワウィザードの芝6走（0%）など8件で、目安が上限0.85・
    # 下限0.02に張り付き、近走のない馬では点が大きく動いていた。下の路面合計の代用（20走以上）と同じ決まりにそろえる。
    if base is not None and tot_n < MIN_BASE_N:
        out["hits"].append("%s 距離別の合計 %d走（%d走未満なので資料の目安に使わない）" % (surface or "全体", tot_n, MIN_BASE_N))
        out["base_source"] = "too_few"
        out["base_starts"] = tot_n
        base = None
    # 新種牡馬の右ページはダートが全距離一括の1行だけで、距離別に入れていない。その路面の距離別が
    # 無いときだけ、20走以上ある路面合計を産駒全体の3着内率に使う（距離・クラスの代わりにはしない）。
    # 2026-11-07 ダート戦で資料の目安が出ていなかった（ウィルテイクチャージ・カラヴァッジオ）。
    if base is None and surface and d.get("scoring_basis_type") != "verified_snapshot":
        st = next((x for x in d.get("surface_totals", []) if x.get("surface") == surface), None)
        if st and st.get("top3") is not None and (st.get("n") or 0) >= MIN_BASE_N:
            base = st["top3"]
            out["base_source"] = "surface_total"
            out["base_starts"] = st["n"]
            out["hits"].append("%s全体 %d走 3着内%.1f%%（距離別の掲載なし）" % (surface, st["n"], st["top3"] * 100))
    out["base_top3"] = round(base, 4) if base is not None else None
    # 勝率の全体平均（クラス別は勝率しか印字がないので、比べる相手は勝率）
    wins = [(x["n"], x["win"]) for x in d.get("distance", [])
            if (not surface or x["surface"] == surface) and x.get("win") is not None]
    out["base_win"] = round(sum(n * w for n, w in wins) / sum(n for n, _ in wins), 4) if wins and sum(n for n, _ in wins) else None

    v = (d.get("venue", {}).get(venue) or {}).get(surface) if (venue and surface) else None
    if v and v.get("top3") is not None and v.get("win") is not None:
        out["venue"] = dict(v, rel=round(v["top3"] / base, 3) if base else None)
        a = adjusted(d, "venue", surface, venue)
        if a:
            out["venue"].update(rel_adj=a[0], pool=a[2], n=a[3],
                                sample_size_source="reported" if a[3] is not None else "not_published",
                                shrink_applied=a[3] is not None,
                                scoring_eligible=a[3] is not None)
        out["hits"].append("%s%s 勝率%.1f%% 複勝%.1f%%" % (venue, surface, v["win"] * 100, v["top3"] * 100))

    if surface and distance:
        x = pick_band(d.get("distance", []), surface, distance)
        if x and x.get("top3") is not None:   # 未取得の帯を、次の広い上限帯で代用しない。
            out["distance"] = dict(x, rel=round(x["top3"] / base, 3) if base else None)
            a = adjusted(d, "distance", surface, distance)
            if a:
                out["distance"].update(rel_adj=a[0], pool=a[2])
            out["hits"].append("%s%s %d走 複勝%.1f%%" % (surface, x["band"], x["n"], x["top3"] * 100))
        if ninki == 1:
            x = pick_band(d.get("fav_distance", []), surface, distance)
            if x and x.get("top3") is not None:
                out["fav"] = x
                out["hits"].append("1番人気時 %s%s 複勝%.1f%%" % (surface, x["band"], x["top3"] * 100))

    if surface and baba:
        for x in d.get("baba", []):
            if x["surface"] == surface and x["state"] == baba and x.get("top3") is not None:
                out["baba"] = dict(x, rel=round(x["top3"] / base, 3) if base else None)
                a = adjusted(d, "baba", surface, baba)
                if a:
                    out["baba"].update(rel_adj=a[0], pool=a[2])
                out["hits"].append("%s・%s %d走 複勝%.1f%%（参考）" % (surface, baba, x["n"], x["top3"] * 100))
                break
        # 簡易版は「道悪」ひとまとめ（含む馬場状態の定義なし）。稍重〜不良のときに参考表示だけ
        if "baba" not in out and baba in ("稍重", "重", "不良"):
            for x in d.get("baba_wet", []):
                if x["surface"] == surface:
                    out["baba_wet"] = x
                    out["hits"].append("%s・道悪（定義は資料になし） %d走 複勝%.1f%%（参考）" % (surface, x["n"], x["top3"] * 100))
                    break

    # 簡易版の「ローカル」は含む競馬場の定義がないので、個別の競馬場の成績として採点しない
    if venue and surface and "venue" not in out:
        for x in d.get("venue_group", []):
            if x["surface"] == surface:
                out["venue_group"] = x
                out["hits"].append("%s%s（4場以外の合計・定義は資料になし） %d走 複勝%.1f%%（参考）"
                                   % (x["venue"], surface, x["n"], x["top3"] * 100))
                break

    # 人気別（距離・馬場を問わない）。区分の名前は資料の形で2通りある：
    #   簡易版「1人気・2〜4人気・5人気〜」／検算済み集計（2026-11-14〜、上位23頭）「1番人気・2〜4番人気・5〜9番人気・10番人気以下」。
    # 2026-11-14 ユーザー「予想の根幹はMDの人気別・距離別の成績」：名前が合わず、上位23頭で人気別の行が黙って出ていなかった。
    # 名前は完全一致で引く（部分一致にしない）。
    if ninki:
        groups = (("1人気", "1番人気") if ninki == 1 else ("2〜4人気", "2〜4番人気") if ninki <= 4
                  else ("5人気〜", "5〜9番人気") if ninki <= 9 else ("5人気〜", "10番人気以下"))
        for x in d.get("popularity", []):
            if x["group"] in groups:
                out["popularity"] = x
                out["hits"].append("%s時（距離を問わず） %d走 複勝%.1f%%（参考）" % (x["group"], x["n"], x["top3"] * 100))
                break

    if surface and cls:
        # **部分一致は厳禁。** "GII" は "GIII" の部分文字列なので、
        # in で判定するとセントライト記念(GII)がGIIIの成績を拾ってしまう
        want = norm(cls).replace("クラス", "").replace("級", "")
        for x in d.get("class", []):
            if x["surface"] == surface and norm(x["class"]) == want and x.get("win") is not None:
                out["class"] = dict(x)
                a = adjusted(d, "class", surface, want)
                if a:
                    out["class"].update(rel_adj=a[0], pool=a[2])
                # 少走数の行は「勝率100%（2走）」のような数字が独り歩きするので必ず走数を添える
                out["hits"].append("%s%s %d走 勝率%.1f%%%s"
                                   % (x["class"], surface, x["n"], x["win"] * 100,
                                      "（少数につき参考）" if x["n"] < 20 else ""))
                break

    # 勝利数上位コース
    if venue and surface and distance:
        key = "%s%s%d" % (venue, {"ダート": "ダ", "障害": "障"}.get(surface, surface), distance)
        for x in d.get("top_courses", []):
            if x["course"].replace("外", "").replace("内", "") == key:
                out["top_course"] = x
                # 誤植疑いで複勝率を落とした行は勝率だけ出す
                if x.get("top3") is not None:
                    out["hits"].append("勝利数上位コース（%s %d走 複勝%.1f%%）"
                                       % (x["course"], x["n"], x["top3"] * 100))
                else:
                    out["hits"].append("勝利数上位コース（%s %d走 勝率%.1f%%）"
                                       % (x["course"], x["n"], (x.get("win") or 0) * 100))
                break

    # 資料の条件別3着内率の目安（2026-10-24 ユーザー「3着以内を考えるならMDで十分」）。
    # その父の産駒全体の3着内率に、今日の競馬場・距離・馬場・クラスへの向き不向き（他の父と比べ、
    # 少ない走数は引き戻した値）を掛ける。父の産駒全体の値で、この馬の確率ではない。
    if base:
        facs = []
        for key, lab in (("venue", "競馬場"), ("distance", "距離"), ("baba", "馬場"), ("class", "クラス")):
            x = out.get(key)
            if x and x.get("rel_adj") is not None and x.get("scoring_eligible") is not False:
                facs.append(("%s %s" % (lab, x.get("state") or x.get("class") or x.get("band") or venue), x["rel_adj"]))
        est = base
        for _, r in facs:
            est *= r
        out["md_top3"] = {"est": round(min(0.85, max(0.02, est)), 4), "base": round(base, 4),
                          "factors": [{"label": lab, "rel": round(r, 3)} for lab, r in facs]}

    # 全集計と原文を根拠として返す。既存の採点対象・重みは変えない。
    out["tables"] = {key: d[key] for key in
                     ("venue", "distance", "baba", "fav_distance", "class", "top_courses",
                      "good_races", "bad_races", "jockey_fav", "jockey_long", "jockey_all", "conditions",
                      "venue_group", "baba_wet", "popularity", "best_courses",
                      "distance_by_sex", "class_by_sex", "surface_totals", "frame_quinella_counts") if key in d}
    # 2026-11-21：検算済み集計（上位23頭など）は条件別勝利割合のうち穴率・道悪率だけを作り直し、平坦芝率・晩成率・
    # 芝広いコース率（計算式・母数が誌面にない項目）は book_only にだけ残っていて、返す表から消えていた（20頭。Codex の再調査）。
    # 誌面の値をそのまま別の名前で返す（表示だけ。点・印には使わない）。
    if (d.get("book_only") or {}).get("conditions"):
        out["tables"]["book_conditions"] = d["book_only"]["conditions"]
    out["source_markdown"] = d.get("source_markdown", "")
    if d.get("addenda_markdown"):
        out["addenda_markdown"] = d["addenda_markdown"]   # 原文外の追記。採点用表がある場合はscoring_basisで明示。
    if d.get("period_note"):
        out["period_note"] = d["period_note"]
    if d.get("scoring_basis"):
        out["scoring_basis"] = d["scoring_basis"]   # 点に使う表が誌面＋資料のあとの通算（book_site.py）
    for key in ("scoring_basis_type", "scoring_period"):
        if key in d:
            out[key] = d[key]
    # 2026-11-28 ユーザー「なおして」：出馬表の略称（「ルメール」「坂井」「岩田望」）と資料の正式名・切れた名前
    # （「C.ルメール」「坂井瑠星」「M.デム」）が完全一致せず、実戦で騎手欄がほとんど付いていなかった。
    # jockey_names.canon で正式名に寄せてから比べる（出馬表×JRA公式の突き合わせの表と、ただ1人に決まる頭の一致だけ）。
    same_jockey = jockey_names.same
    if jockey and ninki:
        category = "jockey_fav" if ninki <= 3 else "jockey_long"
        # 省略表記を曖昧一致しない。同姓の別騎手の成績を流用しない（「岩田」のように2人に当たる名前は寄せない）。
        for x in d.get(category, []):
            if same_jockey(x["jockey"], jockey):
                out["jockey"] = dict(x, category=category)
                out["hits"].append("資料騎手 %s %d走 複勝%.1f%%（参考）" % (x["jockey"], x["n"], x["top3"] * 100))
    # 2026年版の資料は人気で分けない表だけを持つ。人気が未確定でも引ける。
    if jockey and "jockey" not in out:
        for x in d.get("jockey_all", []):
            if same_jockey(x["jockey"], jockey):
                out["jockey"] = dict(x, category="jockey_all")
                out["hits"].append("資料騎手（人気を問わず） %s %d走 複勝%.1f%%（参考）" % (x["jockey"], x["n"], x["top3"] * 100))
    if race_name:
        for category in ("good_races", "bad_races"):
            for x in d.get(category, []):
                if canonical_race_name(x["race"]) == canonical_race_name(race_name):
                    out[category] = x
                    out["hits"].append("資料%s %s %d走 複勝%.1f%%（参考）" %
                                       ("得意重賞" if category == "good_races" else "不得意重賞", x["race"], x["n"], x["top3"] * 100))
        # 誌面の得意・不得意重賞の欄にあるが、着度数と向きが合わないので使っていない行（表示だけ。2026-11-21）
        for x in d.get("graded_unused", []):
            if canonical_race_name(x["race"]) == canonical_race_name(race_name):
                out["graded_unused"] = x
    out["notes"] = d.get("notes", [])
    out["text"] = d.get("text", [])
    return out
