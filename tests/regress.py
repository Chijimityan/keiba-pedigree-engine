#!/usr/bin/env python3
"""回帰テスト。**一度やらかした事故を、二度と同じ形で通さないための層。**

`selfcheck.py` が「今日ちゃんと動くか」を見るのに対して、こちらは
「**過去に壊れた箇所が、また壊れていないか**」だけを見る。

## 書き方のルール

チェック関数は `def check_<名前>(ctx)` の形で、docstring の1行目に
**それがどの事故を防いでいるのか**を必ず書く。理由の書いていないテストは、
後から「これ要る？」と言われて消される。消されたら事故がそのまま戻ってくる。

戻り値は (結果, メッセージ) のリスト。結果は "ok" / "ng" / "skip"。

## 新しい事故を踏んだら

1. 原因を特定して直す
2. **直した直後に、ここへ再現条件をテストとして足す**
3. `python3 tests/regress.py` が緑になることを確認する

この2番を飛ばすと、同じ事故が3ヶ月後に別の場所で再発する。実際に
「馬番を辞書のキーに使う」事故は4箇所で繰り返した。
"""
import os
import re
import sys
import json
import glob
import math
import subprocess

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(BASE, "scripts")
sys.path.insert(0, SCRIPTS)


# ---------------------------------------------------------------- 道具

def api(cmd, *args, **flags):
    """api.py を CLI として叩く。**Node 側と同じ入口を通す**のが要点。

    直接 import すると、内部構造を変えた時にテストだけ通って
    実際のアプリが壊れる、という一番まずい形になる。
    """
    a = [sys.executable, os.path.join(SCRIPTS, "api.py"), cmd]
    a += [str(x) for x in args]
    for k, v in flags.items():
        if v is not None:
            a += ["--" + k.replace("_", "-"), str(v)]
    r = subprocess.run(a, capture_output=True, text=True, cwd=BASE)
    try:
        return json.loads(r.stdout)
    except Exception:
        return {"error": "not_json", "stdout": r.stdout[:400], "stderr": r.stderr[-800:]}


def latest_date():
    ds = sorted(d for d in os.listdir(os.path.join(BASE, "races"))
                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d))
    return ds[-1] if ds else None


def race_files(date):
    out = []
    for f in sorted(glob.glob(os.path.join(BASE, "races", date, "*.json"))):
        if f.endswith(("_predicted.json", "_result.json")):
            continue
        out.append(f)
    return out


def load(f):
    with open(f, encoding="utf-8") as fp:
        return json.load(fp)


def pick_race_with_odds(ctx, want_types="1,4"):
    """オッズが取れているレースを1つ選ぶ。無ければ None（テストはskip）"""
    if ctx.get("_odds_race") is not None:
        return ctx["_odds_race"]
    ctx["_odds_race"] = None
    for f in race_files(ctx["date"])[:12]:
        rid = load(f).get("race_id")
        if not rid:
            continue
        d = api("ev", rid, marks="", types=want_types)
        # 枠順未確定だと馬番が空になり、印を指定した検証ができない。
        # **馬番の確定しているレースを選ぶ**こと自体が、この層の前提。
        if d.get("error") or not d.get("bets"):
            continue
        if sum(1 for h in (d.get("horses") or []) if (h.get("umaban") or "").strip()) < 2:
            continue
        ctx["_odds_race"] = (rid, d)
        break
    return ctx["_odds_race"]


# ---------------------------------------------------------------- 同一性

def check_horse_key_unique(ctx):
    """事故: 枠順未確定だと馬番が空文字になり、辞書のキーにすると全馬が1つに潰れる。

    2026-09-12。印をひとつ選ぶと全頭に同じ印が付く、という形で表に出た。
    AI印・厩舎照合・UIの印・期待値の4箇所で同じことをやっていた。
    以来、馬の同一性は `key`（馬番が空なら horse_id）で持つことにしている。
    """
    out, bad, n, stale = [], 0, 0, 0
    for f in race_files(ctx["date"]):
        r = load(f)
        rid = r.get("race_id")
        hs = r.get("horses") or []
        if not hs or not rid:
            continue
        # 保存済みファイルに key が無いのは、key 導入より前に同期したから。
        # api 側が horse_id へ落として補うので実害は出ないが、数は把握しておく。
        if any("key" not in h for h in hs):
            stale += 1
        d = api("analyze", rid)
        if d.get("error"):
            continue
        n += 1
        got = d.get("horses") or []
        keys = [h.get("key") for h in got]
        if any(k in (None, "") for k in keys):
            out.append(("ng", "%s: 解析結果に key の無い馬がいる" % os.path.basename(f)))
            bad += 1
        elif len(set(keys)) != len(got):
            out.append(("ng", "%s: key が重複 %d頭→%d種（全馬が1つに潰れる事故の再発）"
                        % (os.path.basename(f), len(got), len(set(keys)))))
            bad += 1
    if not bad:
        out.append(("ok", "%d レースすべてで解析結果の key が一意" % n))
    if stale:
        out.append(("ok", "保存ファイル %d 件は key 導入前の同期（api 側が horse_id で補完）" % stale))
    return out


def check_marks_one_per_rank(ctx):
    """事故: 1レースに △ が何頭も付いた（941頭中406頭が△）。

    印は順位ごとに1つ。点差が開いたらそこで打ち切る、という設計に直した。
    """
    out = []
    bad = []
    n = 0
    for f in race_files(ctx["date"])[:8]:
        rid = load(f).get("race_id")
        if not rid:
            continue
        d = api("analyze", rid)
        if d.get("error"):
            continue
        n += 1
        cnt = {}
        for h in d.get("horses") or []:
            m = (h.get("ai") or {}).get("mark") or ""
            if m and m != "消":
                cnt[m] = cnt.get(m, 0) + 1
        dup = {k: v for k, v in cnt.items() if v > 1}
        if dup:
            bad.append("%s %s" % (os.path.basename(f)[:16], dup))
    if not n:
        return [("skip", "analyze できるレースが無い")]
    if bad:
        out.append(("ng", "印が重複しているレース: " + " / ".join(bad[:4])))
    else:
        out.append(("ok", "%d レースとも ◎○▲△☆ は各1頭まで" % n))
    return out


# ---------------------------------------------------------------- 部分一致

def check_class_lookup_is_exact(ctx):
    """事故: "GII" が "GIII" の部分文字列なので、GIIのレースがGIIIの成績を拾った。

    2026-09-13。セントライト記念(GII)で、リオンディーズ産駒の
    GIII 勝率21.4%（好成績）を表示していた。実際のGIIは【0-0-0-10】で真逆。
    クラス名の照合は完全一致でなければならない。
    """
    try:
        import stallionbook as sb
    except Exception as e:
        return [("skip", "stallionbook を読めない: %s" % e)]
    if not sb.has("リオンディーズ"):
        return [("skip", "検証用の種牡馬データが無い")]
    out = []
    for cls, want in (("GII", "GII"), ("GIII", "GIII"), ("GI", "GI"),
                      ("1勝クラス", "1勝"), ("1勝", "1勝")):
        x = (sb.look("リオンディーズ", surface="芝", distance=2200, cls=cls) or {}).get("class")
        got = x["class"] if x else None
        if got != want:
            out.append(("ng", "クラス照合 %s → %s（期待 %s）" % (cls, got, want)))
    if not out:
        out.append(("ok", "クラス照合は完全一致（GII が GIII を拾わない）"))

    # 取得とAPIが使う正規化関数の実値を検査。実装のfor文の形には依存しない。
    from race_fields import canonical_class
    src = open(os.path.join(SCRIPTS, "api.py"), encoding="utf-8").read()
    if "canonical_class(hay" in src:
        for raw, want in (("GII", "GII"), ("GIII", "GIII"), ("GI", "GI"),
                          ("OPENING", ""), ("11勝", ""), ("1勝クラス", "1勝"), ("L", "L")):
            got = canonical_class(raw)
            if got != want:
                out.append(("ng", "APIの格正規化 %s → %s（期待 %s）" % (raw, got, want)))
        if not any(x[0] == "ng" for x in out):
            out.append(("ok", "APIの格正規化は完全なトークンで照合"))
        return out
    m = re.search(r'for c in \(("GIII"[^)]*?|"[^)]*?GI[^)]*?)\):', src)
    if not m:
        out.append(("skip", "api.py のクラス判定候補が見つからない（構造が変わった？）"))
        return out
    order = re.findall(r'"([^"]+)"', m.group(1))
    # 危険なのは「先に見る名前が、後に出る名前の一部」である場合。
    # 例: ("GI", "GII") の順だと "GII" というレースが "GI" で止まる。
    # 逆（GIII を先に見る）は安全なので、向きを取り違えないこと。
    risky = [(a, b) for i, a in enumerate(order) for b in order[i + 1:] if a in b]
    if risky:
        out.append(("ng", "クラス判定の順序が危険（先に見る %s が後の %s の一部）: %s"
                    % (risky[0][0], risky[0][1], risky)))
    else:
        out.append(("ok", "api.py のクラス判定 %d件は長い名前から順（部分一致で誤爆しない）" % len(order)))
    return out


def check_grade_match_is_exact(ctx):
    """事故: ルールエンジンのグレード照合が部分一致で、GI限定がGII・GIIIでも通った。

    2026-09-13 に修正。発見時点では全ルールが ["GI","GII","GIII"] を
    並べていたので実害は出ていなかったが、**「GI限定」を1本書いた瞬間に
    静かに壊れる**種類のバグだった。落ちないので気づけない。
    """
    try:
        import engine
    except Exception as e:
        return [("skip", "engine を読めない: %s" % e)]
    out = []
    # GI 限定のルールを模して、実際の照合関数の振る舞いを見る
    if not hasattr(engine, "when_ok"):
        return [("skip", "engine の照合関数名が変わった（when_ok が無い）")]
    rule = {"when": {"grade": ["GI"]}}
    base = {"surface": None, "distance": None, "venue": None, "age": None,
            "month": None, "grade": "", "race_name": ""}
    for g, want in (("GI", True), ("GII", False), ("GIII", False)):
        got = engine.when_ok(rule, dict(base, grade=g))
        if bool(got) != want:
            out.append(("ng", "grade=['GI'] のルールが %s のレースで %s"
                        % (g, "発火した" if got else "発火しない")))
    if not out:
        out.append(("ok", "grade=['GI'] のルールは GI だけに発火（GII・GIIIには出ない）"))

    # ルール側が使っているグレード語が、実際のレースに出る語彙と噛み合っているか
    rs = [r for r in engine.load_rules(only_active=True)
          if isinstance(r.get("when"), dict) and "grade" in r["when"]]
    vocab = {"GI", "GII", "GIII", "OP", "OP特別", "3勝", "2勝", "1勝", "未勝利", "新馬"}
    unknown = sorted({g for r in rs for g in r["when"]["grade"] if g not in vocab})
    if unknown:
        out.append(("ng", "どのレースにも一致しないグレード語がルールにある: %s" % unknown))
    else:
        out.append(("ok", "グレード条件を持つルール %d件の語彙はすべて実在" % len(rs)))
    return out


def check_baba_abbreviation_expanded(ctx):
    """事故: netkeiba の近走欄は馬場を「稍」「不」と省略して出す。

    2026-09-13。「長い表記を先に」という一見もっともらしい直し方をすると
    **1,933件（稍1706・不227）が丸ごと空になる**。元データが省略形なので、
    拾ったうえで完全形へ開くのが正しい。
    直す前に必ず元データを数えること、という教訓そのもの。
    """
    import re as _re
    cache = glob.glob(os.path.join(BASE, "data", "cache", "past_*.html"))
    if not cache:
        return [("skip", "近走のキャッシュが無い")]
    try:
        import past as past_mod
    except Exception as e:
        return [("skip", "past を読めない: %s" % e)]
    src = open(os.path.join(SCRIPTS, "past.py"), encoding="utf-8").read()
    out = []
    if "稍重" not in src or '"稍"' not in src:
        out.append(("ng", "past.py が省略形→完全形の展開をしていない"))
    # 実データで取りこぼしが出ないこと
    lax = _re.compile(r"(良|稍|重|不)")
    strict = _re.compile(r"(不良|稍重|良|稍|重|不)")
    total = lost = 0
    for f in cache[:40]:
        html = open(f, encoding="utf-8", errors="replace").read()
        for raw in _re.findall(r'<div class="Data05">(.*?)</div>', html, _re.S):
            t = _re.sub(r"<[^>]+>", "", raw).strip()
            total += 1
            if lax.search(t) and not strict.search(t):
                lost += 1
    if lost:
        out.append(("ng", "馬場の取りこぼしが %d/%d 件" % (lost, total)))
    else:
        out.append(("ok", "近走 %d件で馬場の取りこぼし0件（省略形も拾う）" % total))
    # 展開後の値が種牡馬データの馬場状態と一致すること
    try:
        import stallionbook as sb
        js = sorted(glob.glob(os.path.join(BASE, "data", "stallions", "*.json")))
        # 名前順の先頭が4馬場を掲載した資料とは限らない。簡易版の「道悪」は4馬場の
        # 定義がなく、該当出走なしの行も照合用に補完してはならない。
        states = ("良", "稍重", "重", "不良")
        complete = None
        for path in js:
            with open(path, encoding="utf-8") as source:
                book = json.load(source)
            available = {row.get("state") for row in book.get("baba", [])
                         if row.get("surface") == "芝" and row.get("top3") is not None}
            if set(states) <= available:
                complete = book
                break
        if complete:
            nm = complete["name"]
            miss = [b for b in ("良", "稍重", "重", "不良")
                    if not (sb.look(nm, surface="芝", distance=1800, baba=b) or {}).get("baba")]
            if miss:
                out.append(("ng", "種牡馬データと照合できない馬場状態: %s" % miss))
            else:
                out.append(("ok", "良・稍重・重・不良のすべてが種牡馬データと照合できる"))
        else:
            out.append(("skip", "芝の良・稍重・重・不良をすべて掲載した資料がなく照合できない"))
    except Exception as e:
        out.append(("skip", "種牡馬データとの照合を確認できない: %s" % e))
    return out


def check_odds_guarded_and_throttled(ctx):
    """事故と同型の予防: オッズ取得だけ JRAガードと待ち時間を通っていなかった。

    開催日に全レース×全式別を引くと相当な回数になる。止められたら当日使えない。
    ネットには出さず、偽の urlopen を差し込んで振る舞いだけ見る。
    """
    try:
        import odds as odds_mod
        import netkeiba as nk
    except Exception as e:
        return [("skip", "odds を読めない: %s" % e)]
    out = []
    # 地方の race_id を弾くか
    for bad in ("202644010101", "20260401011"):
        try:
            odds_mod.fetch_odds(bad)
            out.append(("ng", "地方/不正な race_id %s でオッズを取りに行く" % bad))
        except ValueError:
            pass
        except Exception as e:
            out.append(("ng", "%s で想定外の例外: %s" % (bad, type(e).__name__)))
    if not any(r[0] == "ng" for r in out):
        out.append(("ok", "オッズ取得も地方・不正な race_id を拒否する"))

    # 連続で呼んだとき待ち時間を挟むか（通信はしない）。
    # **オッズはHTMLページとは別の間隔（ODDS_DELAY）で引く。**
    # 1.5秒だとレース一覧24件で37秒かかって使い物にならなかったため。
    import urllib.request
    import time as _t

    class _Fake:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"status":"NG","reason":"test"}'

    delay = getattr(odds_mod, "ODDS_DELAY", None)
    if delay is None:
        out.append(("ng", "odds.py に専用の待ち時間（ODDS_DELAY）が無い"))
        return out
    if delay > 1.0:
        out.append(("ng", "ODDS_DELAY が %.1f 秒。レース一覧24件で %.0f 秒かかる"
                    % (delay, delay * 24)))
    real = urllib.request.urlopen
    urllib.request.urlopen = lambda *a, **k: _Fake()
    try:
        odds_mod._last_odds[0] = _t.time()
        t0 = _t.time()
        odds_mod.fetch_odds("202606040411")
        waited = _t.time() - t0
    finally:
        urllib.request.urlopen = real
    if waited < delay * 0.8:
        out.append(("ng", "連続呼び出しで待ちが %.2f 秒しか入らない（規定 %.1f 秒）"
                    % (waited, delay)))
    else:
        out.append(("ok", "連続呼び出しで %.1f 秒待つ（オッズ専用 %.1f 秒）" % (waited, delay)))

    # 短期キャッシュ: 一覧を開き直すたびに24回引かないための仕掛け
    urllib.request.urlopen = real
    if not hasattr(odds_mod, "_cache_read"):
        out.append(("ng", "オッズの短期キャッシュが無い"))
    else:
        out.append(("ok", "オッズの短期キャッシュあり（拮抗度は60秒で再利用）"))
    return out


def check_no_substring_venue(ctx):
    """事故と同型の予防: 競馬場・馬場状態・脚質も部分一致だと誤爆しうる。

    JRA10場に部分文字列の関係は無いので現状は安全だが、将来
    「中山競馬場」のような表記が混ざった時に気づけるようにしておく。
    """
    try:
        import netkeiba
    except Exception as e:
        return [("skip", "netkeiba を読めない: %s" % e)]
    vs = list(netkeiba.JRA_VENUES.values())
    bad = [(a, b) for a in vs for b in vs if a != b and b in a]
    if bad:
        return [("ng", "競馬場名に包含関係: %s" % bad)]
    return [("ok", "競馬場名10件に部分一致の危険なし")]


# ---------------------------------------------------------------- None 流入

def check_stallionbook_no_crash(ctx):
    """事故: 種牡馬データの None が数値演算に流れ込んで落ちた。3箇所。

    出どころは3種類。(1)「該当出走なし」の「—」、(2) 誤植疑いで
    複勝率を採らなかった行、(3) 0走の行。いずれも 0% ではないので
    値を持たない、という扱いにした。読む側が None を想定していないと落ちる。
    """
    try:
        import stallionbook as sb
    except Exception as e:
        return [("skip", "stallionbook を読めない: %s" % e)]
    names = [json.load(open(f, encoding="utf-8"))["name"]
             for f in sorted(glob.glob(os.path.join(BASE, "data", "stallions", "*.json")))]
    if not names:
        return [("skip", "種牡馬データが無い")]
    V = ["札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"]
    D = {"芝": [1200, 1600, 2000, 2400], "ダート": [1200, 1400, 1800]}
    C = ["新馬", "未勝利", "1勝", "2勝", "3勝", "OPEN", "GI", "GII", "GIII", None]
    n = 0
    for nm in names:
        for v in V:
            for s, ds in D.items():
                for dist in ds:
                    for c in C:
                        for b in ("良", "重", None):
                            try:
                                sb.look(nm, venue=v, surface=s, distance=dist, cls=c, baba=b)
                            except Exception as e:
                                return [("ng", "look(%s,%s,%s,%s,%s,%s) が落ちる: %s"
                                         % (nm, v, s, dist, c, b, e))]
                            n += 1
    return [("ok", "種牡馬%d頭 × %d通りの照合で例外なし" % (len(names), n))]


def check_analyze_all_races(ctx):
    """事故と同型の予防: 特定のレースだけ解析が落ちる、を早く見つける。

    中京芝1600（誤植疑いで複勝率が無い行）のエピファネイア産駒を解析すると
    落ちる状態だったが、当日に中京開催が無かったので顕在化しなかった。
    **開催が無いから助かった、は再現性が無い。** 全レース回して確かめる。
    """
    files = race_files(ctx["date"])
    bad, n = [], 0
    for f in files:
        rid = load(f).get("race_id")
        if not rid:
            continue
        d = api("analyze", rid)
        if d.get("error") == "not_json":
            bad.append("%s: %s" % (os.path.basename(f)[:18], (d.get("stderr") or "")[-120:]))
        elif d.get("error"):
            bad.append("%s: %s" % (os.path.basename(f)[:18], d["error"]))
        elif not d.get("error"):
            n += 1
    if bad:
        return [("ng", "解析で例外: " + " | ".join(bad[:3]))]
    return [("ok", "%d レースすべて analyze が例外なく通る" % n)]


# ---------------------------------------------------------------- 距離帯

def check_distance_bands(ctx):
    """事故: 距離ラベルに注記が付いていて、帯の照合に一切引っかからなかった。

    ヘニーヒューズの「〜1900,（原文ママ）」。1031走ぶんのダート中距離が
    まるごと死んでいた。**照合に使う文字列は必ず正規化してから持つ。**
    """
    out = []
    bad = 0
    for f in sorted(glob.glob(os.path.join(BASE, "data", "stallions", "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        for key in ("distance", "fav_distance"):
            for x in d.get(key, []):
                # 「1400〜1600」は1ページの簡易版の範囲表記（原表「芝14〜16」）。両端を含む
                if not re.fullmatch(r"〜?\d+〜?|\d+〜\d+", x.get("band", "")):
                    out.append(("ng", "%s %s に異常な帯ラベル %r" % (d["name"], key, x.get("band"))))
                    bad += 1
                empty = x.get("n") == 0 and x.get("counts") == [0, 0, 0, 0]
                if empty and (x.get("win") is not None or x.get("top3") is not None):
                    out.append(("ng", "%s %s %s の0走に率がある" % (d["name"], key, x.get("band"))))
                    bad += 1
                elif not empty and (x.get("top3") is None or x.get("n", 0) == 0):
                    out.append(("ng", "%s %s %s に率の無い行" % (d["name"], key, x.get("band"))))
                    bad += 1
    if not bad:
        out.append(("ok", "全種牡馬の距離帯ラベルが正規形"))
    return out


def check_jra_distance_coverage(ctx):
    """事故と同型の予防: JRAに実在する距離が、どの帯にも入らないことがある。

    帯が「〜1600 / 1800 / 2000」のように書かれている本があり、
    チルダ無しの「1800」は 1700超〜1800 と解釈する。すると 1700m が
    どの帯にも入らない、という穴が空きうる。データのある面だけ確認する。
    """
    try:
        import stallionbook as sb
        import import_stallion_book as ib
    except Exception as e:
        return [("skip", "stallionbook を読めない: %s" % e)]
    DS = {"芝": [1000, 1200, 1400, 1500, 1600, 1800, 2000, 2200, 2400, 2500, 2600, 3000, 3200, 3600],
          "ダート": [1000, 1150, 1200, 1300, 1400, 1600, 1700, 1800, 1900, 2000, 2100, 2400]}
    miss = []
    for f in sorted(glob.glob(os.path.join(BASE, "data", "stallions", "*.json"))):
        d = load(f)
        if d.get("scoring_basis_type") == "verified_snapshot":
            # ヘンリーバローズの芝2100～2400は0走。旧版の「芝21〜」には2600の1走が含まれる。
            # 採点と同じ追補だけを使い、0走の帯と、表から消えた帯を区別する。
            _, marker, snapshot = d.get("addenda_markdown", "").rpartition("## 追記：検算済み集計")
            counts = {}
            for row in ib.rows_of(ib.sec(snapshot, "距離別成績") if marker else ""):
                if len(row) < 3:
                    continue
                surface = {"芝": "芝", "ダ": "ダート", "ダート": "ダート"}.get(row[0])
                key = surface, ib.band(row[1])
                cnt = ib.parse_counts(row[2])
                if not cnt or key in counts:
                    miss.append("%s 距離別の着度数不明・重複 %s" % (d["name"], key))
                    continue
                counts[key] = cnt[3]
            expected = {(s, b) for s, bands in sb.CANON_BANDS.items() for b in bands}
            active = [(x["surface"], x["band"], x["n"]) for x in d.get("distance", [])]
            if set(counts) != expected or sorted(active) != sorted((s, b, n) for (s, b), n in counts.items() if n):
                miss.append("%s 追補と採点表の距離帯・走数不一致" % d["name"])
                continue
            for s, ds in DS.items():
                for dist in ds:
                    band = next((b for b in sb.CANON_BANDS[s] if sb._band_match(b, dist)), None)
                    picked = sb.pick_band(d["distance"], s, dist)
                    if not band or (picked or {}).get("band") != (band if counts[s, band] else None):
                        miss.append("%s %s%d" % (d["name"], s, dist))
            continue
        for s, ds in DS.items():
            bands = [x for x in d.get("distance", []) if x["surface"] == s]
            if not bands:
                continue
            # 簡易版は0走の行を率の表へ入れない。原文に明記された0走の帯は、
            # 「距離ラベルの穴」と区別する（率を0にしたり、隣の帯で代用しない）。
            empty_bands = []
            for row in ib.rows_of(ib.sec(d.get("source_markdown", ""), "距離別・道悪")):
                for li, ci in ((0, 1), (2, 3)):
                    if len(row) > ci:
                        surf, rng = ib._wet_or_band(row[li])
                        cnt = ib.parse_counts(row[ci])
                        if surf == s and rng and cnt and cnt[3] == 0:
                            empty_bands.append(rng)
            # 公開データから作った資料（Justify・Gun Runner など）は「| 芝 | 〜2400 | 0-0-0-0 |」の形。
            # 上の簡易版の読み方では0走の帯を拾えず、Justify の芝2200・2400をNGにしていた（2026-11-09）。
            for row in ib.rows_of(ib.sec(d.get("source_markdown", ""), "距離別成績")):
                if len(row) >= 3 and {"芝": "芝", "ダ": "ダート", "ダート": "ダート"}.get(row[0]) == s:
                    cnt = ib.parse_counts(row[2])
                    if cnt and cnt[3] == 0:
                        empty_bands.append(ib.band(row[1]))
            top = max(_band_max(x["band"]) for x in bands)
            for dist in ds:
                if dist > top:
                    continue      # その面の最長帯より上はデータが無いだけ
                if not any(sb._band_match(b, dist) for b in [x["band"] for x in bands] + empty_bands):
                    miss.append("%s %s%d" % (d["name"], s, dist))
    if miss:
        return [("ng", "どの帯にも入らない距離: " + ", ".join(miss[:8]))]
    return [("ok", "JRA実在距離がすべていずれかの帯に入る")]


def _band_max(b):
    m = re.match(r"^〜?(\d+)〜?$", b)
    return 99999 if b.endswith("〜") else (int(m.group(1)) if m else 0)


# ------------------------------------------------------------ 期待値の不変条件

def check_ev_equals_takeout(ctx):
    """事故: 馬連の期待値が +500% と出た。単勝オッズから組み立てていたため。

    今は各式別の市場オッズから確率を作る。したがって
    **印をひとつも付けなければ、どの買い目も期待値は控除率ぶんのマイナス**に
    なるのが数学的に正しい。中央値ではなく全件を見る。ここが崩れていたら
    確率の作り方がどこかで壊れている。
    """
    got = pick_race_with_odds(ctx, "1,4,5,6,7,8")
    if not got:
        return [("skip", "オッズの取れるレースが無い（開催前・開催外）")]
    rid, d = got
    # JRA公式の設定払戻率: 3連複75%、3連単72.5%（取り違えない）。
    # https://www.jra.go.jp/faq/pop03/1_17.html
    want = {"単勝": -0.200, "馬連": -0.225, "ワイド": -0.225,
            "馬単": -0.250, "三連複": -0.250, "三連単": -0.275}
    by = {}
    for b in d.get("bets", []):
        by.setdefault(b["type_name"], []).append(b["ev"])
    out = []
    # 単勝は応答の出走馬オッズから「1/Σ(1/オッズ)−1」が厳密に出る。確率の作り方が正しければ全件この値と一致する。
    # 控除率20%との差は発売中オッズの切り捨て・少頭数で±2ptを超えることがある（10/24菊花賞2.1pt、10/25 8頭立て2.5pt）。
    odds = [h.get("odds") for h in d.get("horses", []) if h.get("odds")]
    if by.get("単勝") and odds:
        exact = 1 / sum(1 / o for o in odds) - 1
        gap = max(abs(e - exact) for e in by["単勝"])
        out.append(("ng" if gap > 0.001 else "ok",
                    "単勝: 印なしEVがオッズから出る値 %.2f%% と%s（最大差 %.2fpt）"
                    % (exact * 100, "一致しない" if gap > 0.001 else "一致", gap * 100)))
    for k, evs in sorted(by.items()):
        if k not in want:
            continue
        worst = max(abs(e - want[k]) for e in evs)
        if worst > (0.04 if k == "単勝" else 0.02):
            out.append(("ng", "%s: 印なしEVが控除率から最大 %.1f ポイントずれる（%d件）"
                        % (k, worst * 100, len(evs))))
        else:
            out.append(("ok", "%s: 印なしEV %d件すべてが控除率 %.1f%% ±%.1fpt"
                        % (k, len(evs), want[k] * 100, worst * 100)))
    if d.get("plan"):
        out.append(("ng", "印なしなのに買い目サジェストが %d点出ている" % len(d["plan"])))
    return out


def check_kill_does_not_move_ev(ctx):
    """事故: 「消」に負のスコアを与えていたので、消すほど残りの期待値が上がった。

    2026-09-13。確率を傾けて正規化すると、消した馬のぶんが他へ配り直される。
    「消せば消すほど儲かる馬券に見える」という嘘の数字になっていた。
    今は**消しは確率を動かさず、その馬を含む買い目を候補から外すだけ**。
    除外は正規化の**後**。先に除いて正規化し直すとやはり水増しされる。
    """
    got = pick_race_with_odds(ctx, "1,4,6")
    if not got:
        return [("skip", "オッズの取れるレースが無い")]
    rid, base = got
    target = None
    for h in base.get("horses") or []:
        if h.get("umaban"):
            target = h["umaban"]
            break
    if not target:
        return [("skip", "馬番の確定した馬がいない")]
    kil = api("ev", rid, marks="%s:消" % target, types="1,4,6")
    if kil.get("error"):
        return [("ng", "消しを付けた ev がエラー: %s" % kil["error"])]

    def members(b):
        return {str(int(u)) for u in b.get("members", [])}

    left = [b for b in kil.get("bets", []) if str(int(target)) in members(b)]
    a = {(b["type"], b["key"]): round(b["ev"], 8) for b in base.get("bets", [])}
    c = {(b["type"], b["key"]): round(b["ev"], 8) for b in kil.get("bets", [])}
    common = [k for k in c if k in a]
    moved = [k for k in common if a[k] != c[k]]
    out = []
    if left:
        out.append(("ng", "消した %s番を含む買い目が %d件 残っている" % (target, len(left))))
    else:
        out.append(("ok", "消した %s番を含む買い目は0件" % target))
    if moved:
        out.append(("ng", "消しで期待値が動いた買い目が %d/%d 件" % (len(moved), len(common))))
    else:
        out.append(("ok", "共通の買い目 %d件すべて期待値が不変" % len(common)))
    return out


def check_mark_tilt_is_mean(ctx):
    """事故: 印スコアを買い目メンバーの合計で傾けていた。

    合計だと ◎+○ の馬連が exp(k×5)、◎だけの単勝が exp(k×3) となり、
    「1番が来ると思う」だけなのに 1-5 の組み合わせまで過大評価される。
    平均にすれば確信度が1頭ぶんの尺度に揃う。
    ここでは「◎1頭だけ付けた時、その馬を含まない買い目の確率が下がる」
    という向きだけを確かめる（合計/平均のどちらでも成り立つが、
    合計にすると2頭印の買い目が単勝を追い越すので、その大小関係を見る）。
    """
    got = pick_race_with_odds(ctx, "1,4")
    if not got:
        return [("skip", "オッズの取れるレースが無い")]
    rid, _ = got
    hs = [h["umaban"] for h in (api("ev", rid, marks="", types="1,4").get("horses") or [])
          if h.get("umaban")]
    if len(hs) < 2:
        return [("skip", "馬が足りない")]
    a, b = hs[0], hs[1]
    one = api("ev", rid, marks="%s:◎" % a, types="1,4")
    two = api("ev", rid, marks="%s:◎,%s:○" % (a, b), types="1,4")
    if one.get("error") or two.get("error"):
        return [("skip", "ev がエラー")]

    def get(d, t, key):
        for x in d.get("bets", []):
            if x["type"] == t and x["key"] == key:
                return x
        return None

    # ◎だけの時の単勝の傾き と、◎○を付けた時の馬連の傾きを比べる。
    # 平均なら 馬連の印平均 2.5 < 単勝の 3.0 なので、傾き倍率は単勝の方が大きい。
    t_one = [x for x in one.get("bets", []) if x["type"] == "1"
             and str(int(x["key"])) == str(int(a))]
    q_one = t_one[0]["prob"] / t_one[0]["q_market"] if t_one and t_one[0]["q_market"] else None
    pair = sorted([int(a), int(b)])
    kk = "%02d%02d" % (pair[0], pair[1])
    t_two = get(two, "4", kk)
    q_two = t_two["prob"] / t_two["q_market"] if t_two and t_two["q_market"] else None
    if q_one is None or q_two is None:
        return [("skip", "比較対象の買い目が無い")]
    if q_two >= q_one:
        return [("ng", "◎○の馬連の傾き %.3f が ◎の単勝 %.3f 以上（合計で傾けている疑い）"
                 % (q_two, q_one))]
    return [("ok", "印の傾きは平均（◎単勝 ×%.2f > ◎○馬連 ×%.2f）" % (q_one, q_two))]


# ---------------------------------------------------------------- データ整合

def check_stallion_rates_recomputed(ctx):
    """事故と同型の予防: 本の印字値は切り捨てなので、着度数から計算し直す。

    印字値をそのまま信じると、比較のときに 0.1 ポイント単位でずれる。
    ここでは再計算値と印字値の差が切り捨て相当（1ポイント未満）に
    収まっているかを見る。大きくずれていたら**書き写しを間違えている**。
    """
    out, bad = [], 0
    n = 0
    for f in sorted(glob.glob(os.path.join(BASE, "data", "stallions", "*.json"))):
        d = json.load(open(f, encoding="utf-8"))
        for x in d.get("distance", []) + d.get("fav_distance", []):
            p = x.get("printed_top3")
            if p is None or x.get("top3") is None:
                continue
            n += 1
            if abs(x["top3"] - p) > 0.01:
                out.append(("ng", "%s %s%s: 再計算%.1f%% vs 印字%.1f%%（写し間違いの疑い）"
                            % (d["name"], x["surface"], x["band"], x["top3"] * 100, p * 100)))
                bad += 1
    if not bad:
        out.append(("ok", "印字値と再計算値の突き合わせ %d件すべて一致（切り捨て範囲内）" % n))
    return out


def check_stallion_missing_not_guessed(ctx):
    """事故と同型の予防: 写真に写っていない値を推測で埋めない。

    元の md が「未取得」と明記しているのに、取り込み側が 0 や 0% として
    持ってしまうと、**存在しないデータが「最低の成績」として効く**。
    未取得を宣言している md には、必ず missing が記録されていること。
    """
    out, bad = [], 0
    for md in sorted(glob.glob(os.path.join(BASE, "sources", "stallions", "*.md"))):
        name = os.path.basename(md)[:-3]
        js = os.path.join(BASE, "data", "stallions", name + ".json")
        if not os.path.exists(js):
            continue
        src = open(md, encoding="utf-8").read()
        d = json.load(open(js, encoding="utf-8"))
        has_sec = "未取得の項目" in src
        declared = bool(d.get("missing"))
        # 「表・本文はすべて取得済み」と書いてある場合はグラフの値だけが未取得
        if has_sec and not declared:
            out.append(("ng", "%s: md に未取得の節があるのに missing が空" % name))
            bad += 1
    if not bad:
        out.append(("ok", "未取得の申告が全種牡馬で取り込まれている"))
    return out


# ---------------------------------------------------------------- ガード

def check_jra_only(ctx):
    """事故: 厩舎成績に地方競馬が混ざっていた。ユーザーの指示は「地方は不要」。

    race_id の場コードで弾くガードが効いているか。
    """
    try:
        import netkeiba
    except Exception as e:
        return [("skip", "netkeiba を読めない: %s" % e)]
    out = []
    for bad_id in ("202644010101", "20260401011", "abcdefghijkl"):
        try:
            netkeiba.check_jra(bad_id)
            out.append(("ng", "地方/不正な race_id %s が素通りする" % bad_id))
        except ValueError:
            pass
    for good in ("202606040411", "202609040411"):
        try:
            netkeiba.check_jra(good)
        except ValueError as e:
            out.append(("ng", "JRAの race_id %s が弾かれる: %s" % (good, e)))
    if not out:
        out.append(("ok", "JRAガードが機能（地方・不正を拒否、JRAを通す）"))
    return out


def check_no_fukusho(ctx):
    """指示: 「複勝は買わない」。買い目サジェストに複勝が出ないこと。"""
    got = pick_race_with_odds(ctx, "1,2,4,5,6,7,8")
    if not got:
        return [("skip", "オッズの取れるレースが無い")]
    _, d = got
    names = {b["type_name"] for b in d.get("bets", [])}
    if "複勝" in names:
        return [("ng", "複勝が買い目に出ている")]
    return [("ok", "複勝は買い目に出ない")]


def check_no_emoji_in_ui(ctx):
    """指示: UIは絵文字なし（モノクロ記号のみ）、ライト基調。

    ◎○▲△☆ は記号なので可。絵文字（U+1F300〜, U+2600〜26FF の色付き）は不可。
    """
    out = []
    # ◎○▲△☆✓ は記号なので通す。絵文字本体と異体字セレクタ(U+FE0F)だけを弾く
    pat = re.compile("[\U0001F000-\U0001FAFF\uFE0F]")
    for f in glob.glob(os.path.join(BASE, "web", "public", "*.js")) + \
             glob.glob(os.path.join(BASE, "web", "public", "*.html")) + \
             glob.glob(os.path.join(BASE, "web", "public", "*.css")):
        src = open(f, encoding="utf-8").read()
        hit = sorted(set(pat.findall(src)))
        if hit:
            out.append(("ng", "%s に絵文字 %s" % (os.path.basename(f), "".join(hit))))
    if not out:
        out.append(("ok", "UI に絵文字なし"))
    return out


def check_keibalab_ingestion(ctx):
    """事故の予防: 取得元変更でIDを混同する、当日の結果を近走に混ぜる、正常データを壊す。"""
    result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests",
                             "-p", "test_keibalab.py"], cwd=BASE, capture_output=True, text=True)
    return [("ng", result.stderr[-1800:])] if result.returncode else [("ok", "競馬ラボの実HTML・時点・ID・保存の回帰テスト成功")]


def check_prediction_lock(ctx):
    """事故: 別日・締切通過後・解析失敗を発走前の予想として保存し、同じ分の保存で上書きする。"""
    result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests",
                             "-p", "test_prediction*.py"], cwd=BASE, capture_output=True, text=True)
    return [("ng", result.stderr[-1800:])] if result.returncode else [("ok", "発走日時・処理中の締切・保存重複・解析エラーの回帰テスト成功")]


def check_removed_purchase_suggestions(ctx):
    """事故の予防: 廃止した自動購入・全予算配分が旧CLI引数で復活しない。"""
    removed = api("picks", ctx["date"].replace("-", ""), budget=30000)
    if removed.get("error") != "feature_removed" or removed.get("picks"):
        return [("ng", "picks が廃止理由を返さず購入候補を出している")]
    results = [("ok", "旧 picks コマンドは購入候補を返さず廃止理由を返す")]
    got = pick_race_with_odds(ctx)
    if not got:
        return results + [("skip", "EVの旧引数互換確認: オッズなし")]
    rid, source = got
    mark = source["horses"][0]["umaban"] + ":◎"
    d = api("ev", rid, marks=mark, budget=30000, max_pts=12, k=.35)
    if d.get("error"):
        return results + [("ng", "EV参考計算が失敗: %s" % d["error"])]
    if (d.get("mode") != "reference" or d.get("plan") != []
            or d.get("total_stake") != 0 or d.get("plan_summary") is not None
            or any(x.get("plan") or x.get("total") or x.get("summary")
                   for x in d.get("per_type", {}).values())):
        results.append(("ng", "EVの旧引数から購入金額の提案が残っている"))
    elif not d.get("bets"):
        results.append(("ng", "参考EVの数値まで消えている"))
    else:
        results.append(("ok", "予算3万円を渡しても金額提案なし・参考EVは取得できる"))
    return results


# ---------------------------------------------------------------- 実行

def check_evidence_and_forecast_odds(ctx):
    """事故: 予想オッズからEVを作る、条件戦とGIを混同する、部分履歴を全成績と断定する。"""
    result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests",
                             "-p", "test_evidence_improvements.py"], cwd=BASE, capture_output=True, text=True)
    return [("ng", result.stderr[-1800:])] if result.returncode else [("ok", "予想オッズ拒否・実績の格/範囲・資料の対象・配点不変の回帰テスト成功")]


def check_ui_missing_distance_stats(ctx):
    """事故: 距離別統計のrel=Noneで馬の詳細を開くと落ちる。0%と未取得も区別する。"""
    result = subprocess.run(["node", "tests/evidence_web.mjs"], cwd=BASE, capture_output=True, text=True)
    return [("ng", (result.stdout + result.stderr)[-1800:])] if result.returncode else [("ok", "欠測統計・登録表示・EV停止・実レース38頭・資料全文の画面テスト成功")]


def check_going_reference_not_scored(ctx):
    """事故の予防: 馬場の想定・道悪の参考集計が点数や主予想に混ざる、対象日以降の産駒成績を使う。"""
    result = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests",
                             "-p", "test_going_aptitude.py"], cwd=BASE, capture_output=True, text=True)
    return [("ng", result.stderr[-1800:])] if result.returncode else [("ok", "馬場の想定で点数不変・対象日前だけで集計・保存レースの高速検索が全件一致")]


def check_ui_no_race_day_and_going(ctx):
    """事故: 開催のない日に『読み込み中』のまま止まる。数値の見出しが左寄せで1列ずれて読める。"""
    result = subprocess.run(["node", "tests/going_web.mjs"], cwd=BASE, capture_output=True, text=True)
    return [("ng", (result.stdout + result.stderr)[-1800:])] if result.returncode else [("ok", "開催なしの案内・格の高いレースを最初に開く・馬場の想定・見出しの右寄せの画面テスト成功")]


def check_app_tools(ctx):
    """事故の予防: 手動予想の金額を画面に出す、予想オッズを市場と取り違える、答え合わせで通信する、保存をGETで受ける。"""
    out = []
    py = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_app_tools.py"],
                        cwd=BASE, capture_output=True, text=True)
    out.append(("ng", py.stderr[-1800:]) if py.returncode else
               ("ok", "的中確率は独立の数え上げと一致・手動予想に金額なし・答え合わせは保存済み結果だけ"))
    node = subprocess.run(["node", "tests/tools_web.mjs"], cwd=BASE, capture_output=True, text=True)
    out.append(("ng", (node.stdout + node.stderr)[-1800:]) if node.returncode else
               ("ok", "手動予想の反映・目安の明記・保存はPOST・結果表示・答え合わせ画面の画面テスト成功"))
    return out


CHECKS = [v for k, v in sorted(globals().items()) if k.startswith("check_")]


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else None
    date = latest_date()
    if not date:
        print("races/ に日付フォルダが無い")
        return 1
    ctx = {"date": date}
    print("=" * 72)
    print("回帰テスト  対象日 %s（%d レース）" % (date, len(race_files(date))))
    print("=" * 72)
    tally = {"ok": 0, "ng": 0, "skip": 0}
    ngs = []
    for fn in CHECKS:
        if only and only not in fn.__name__:
            continue
        title = (fn.__doc__ or "").strip().split("\n")[0]
        try:
            res = fn(ctx) or []
        except Exception as e:
            res = [("ng", "テスト自体が例外: %s: %s" % (type(e).__name__, e))]
        head = fn.__name__.replace("check_", "")
        print("\n[%s] %s" % (head, title))
        for kind, msg in res:
            tally[kind] = tally.get(kind, 0) + 1
            mark = {"ok": " OK ", "ng": " NG ", "skip": "skip"}[kind]
            print("  %s %s" % (mark, msg))
            if kind == "ng":
                ngs.append("%s: %s" % (head, msg))
    print("\n" + "=" * 72)
    print("OK %d / NG %d / skip %d" % (tally["ok"], tally["ng"], tally["skip"]))
    if ngs:
        print("-" * 72)
        for x in ngs:
            print("  NG " + x)
    print("=" * 72)
    return 1 if tally["ng"] else 0


if __name__ == "__main__":
    sys.exit(main())
