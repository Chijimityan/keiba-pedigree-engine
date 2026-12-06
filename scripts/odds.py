"""netkeiba のオッズ取得。

判明している制約（2026-09-11 実測）:
  - type=1（単勝）だけが発売前でも取れる。値は「前日予想オッズ」で status="yoso"
  - type=2以降（複勝・枠連・馬連・ワイド・馬単・三連複・三連単）は発売開始まで
    {"status":"NG", "reason":"empty free odds schedule"} を返す
  - つまりレース当日まで単勝以外は使えない
"""
import json, os, sys, time, math, urllib.request, urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk

TYPES = {1: "単勝", 2: "複勝", 3: "枠連", 4: "馬連", 5: "ワイド", 6: "馬単", 7: "三連複", 8: "三連単"}
# APIのレスポンス内 odds は {式別コード: {組み合わせキー: [最低, 最高, 人気]}}
# 単勝・馬連など確定1本のものは最低=最高=オッズ。複勝とワイドだけ範囲を持つ。
RANGED = {"2", "5"}                      # 複勝・ワイド
KEYLEN = {"1": 2, "2": 2, "3": 4, "4": 4, "5": 4, "6": 4, "7": 6, "8": 6}

# **オッズだけは netkeiba の 1.5 秒とは別の間隔で引く。**
# 1.5秒はHTMLページ用。オッズは軽いJSONで、しかもレース一覧で24レース分を
# まとめて引く（拮抗度の算出）。1.5秒だと一覧の表示が37秒かかって使えない。
# 0.5秒＝毎秒2回までなら十分に行儀がよく、一覧は12秒に収まる。
# さらに短期キャッシュを併用して、開き直すたびに引き直さないようにする。
ODDS_DELAY = 0.5
_last_odds = [0.0]
CACHE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "data", "cache")


def _throttle():
    wait = ODDS_DELAY - (time.time() - _last_odds[0])
    if wait > 0:
        time.sleep(wait)
    # プロセスをまたいだ間隔と、止められたときの30分停止（netkeiba.gate、2026-11-09）
    nk.gate(ODDS_DELAY)


def _cache_path(race_id, type_):
    return os.path.join(CACHE, "odds_%s_t%d.json" % (race_id, type_))


def _cache_read(race_id, type_, ttl):
    """ttl 秒以内に取ったものがあれば使う。**オッズは動くので短くすること。**"""
    p = _cache_path(race_id, type_)
    try:
        if time.time() - os.path.getmtime(p) <= ttl:
            d = json.load(open(p, encoding="utf-8"))
            return d.get("odds"), d.get("meta")
    except Exception:
        pass
    return None, None


def _cache_write(race_id, type_, o, meta):
    try:
        os.makedirs(CACHE, exist_ok=True)
        json.dump({"odds": o, "meta": meta}, open(_cache_path(race_id, type_), "w",
                                                  encoding="utf-8"), ensure_ascii=False)
    except Exception:
        pass


def _get(race_id, type_):
    """1式別のオッズの応答（JSON）。**発売中は action=update が最新。**

    2026-10-31 確認：action=init は発売中でも30〜50分前の値のまま返ることがあった
    （東京6R 11:59 に init は 11:35:49、update は 11:58:29。単勝 27.3→26.0倍）。update は全頭・全組を
    同じ形（下限・上限・人気）で返し、確定後も返す。update が NG か空のときだけ init を使う（予想オッズの段階など）。
    """
    d = None
    for action in ("update", "init"):
        url = ("https://race.netkeiba.com/api/api_get_jra_odds.html"
               "?race_id=%s&type=%d&action=%s" % (race_id, type_, action))
        req = urllib.request.Request(url, headers={
            "User-Agent": nk.UA,
            "Referer": "https://race.netkeiba.com/odds/index.html?race_id=%s" % race_id})
        _throttle()
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            nk.note_error(e, url)
            raise
        finally:
            _last_odds[0] = time.time()
        if d.get("status") != "NG" and ((d.get("data") or {}).get("odds") or {}).get(str(type_)):
            return d
    return d


def fetch_odds(race_id, type_=1, use_cache=False):
    """{馬番: {odds, ninki}} を返す。取れないときは空dict＋理由。

    **fetch_all と同じく、JRAガードと待ち時間を必ず通す。**
    ここだけ素通しだと、開催日に全レース×全式別を引いたときに
    netkeiba へ無制限に叩きに行くことになる。止められたら当日使えない。
    """
    nk.check_jra(race_id)
    if use_cache:
        ttl = use_cache if use_cache is not True else 60
        o, meta = _cache_read(race_id, type_, ttl)
        if o is not None:
            return o, dict(meta or {}, cached=True)
    d = _get(race_id, type_)
    if d.get("status") == "NG":
        ng = {"status": "NG", "reason": d.get("reason", ""), "type": TYPES.get(type_)}
        if use_cache:
            _cache_write(race_id, type_, {}, ng)
        return {}, ng
    blk = (d.get("data") or {}).get("odds", {}).get(str(type_), {})
    out = {}
    for uma, v in blk.items():
        # オッズは "1,234.5" のようにカンマ入りで来ることがある。
        # 0 や非数が来たら「取れなかった」扱いにする（0で割る側を守る）
        try:
            dec = float(str(v[0]).replace(",", ""))
            if not math.isfinite(dec) or dec <= 0:
                continue
            out[str(int(uma))] = {"odds": dec,
                                  "ninki": int(v[2]) if len(v) > 2 and str(v[2]).isdigit() else None}
        except (TypeError, ValueError, IndexError):
            continue
    meta = {"status": d.get("status"),
            "official_datetime": (d.get("data") or {}).get("official_datetime"),
            "type": TYPES.get(type_)}
    if use_cache:
        _cache_write(race_id, type_, out, meta)
    return out, meta


def fetch_all_cached(race_id, type_, ttl):
    """fetch_all(race_id, types=(type_,)) を ttl 秒だけ覚える（/api/combos 用、2026-11-27）。

    画面が組を変えるたびに /api/combos を呼ぶようになり、1回ごとに単勝とその式別を netkeiba へ読みにいっていた
    （点検：オッズから選ぶは1つの軸で単勝3回・同じ馬単2回）。読めなかった（ERR）ときは覚えない。ttl=0 なら必ず読む。
    """
    path = os.path.join(CACHE, "oddsall_%s_t%d.json" % (race_id, type_))
    if ttl:
        try:
            if time.time() - os.path.getmtime(path) <= ttl:
                d = json.load(open(path, encoding="utf-8"))
                return d["table"], dict(d["meta"])
        except Exception:
            pass
    table, meta = fetch_all(race_id, types=(type_,))
    if ttl and (meta.get(str(type_)) or {}).get("status") != "ERR":
        try:
            os.makedirs(CACHE, exist_ok=True)
            json.dump({"table": table, "meta": meta}, open(path, "w", encoding="utf-8"), ensure_ascii=False)
        except Exception:
            pass
    return table, meta


def fetch_all(race_id, types=(1, 2, 3, 4, 5, 6, 7, 8)):
    """全式別をまとめて取る。戻り値 {"1": {"01": {...}}, "4": {"0102": {...}}, ...}

    type=1 のレスポンスには単勝(1)と複勝(2)が同梱される。
    発売前は単勝以外が {"status":"NG","reason":"empty free odds schedule"} を返す。
    確定後は全式別が status=result で取れるのでバックテストには使える。
    """
    nk.check_jra(race_id)
    all_odds, meta = {}, {}
    for t in types:
        try:
            d = _get(race_id, t)
        except Exception as e:
            meta[str(t)] = {"status": "ERR", "reason": str(e)}
            continue
        if d.get("status") == "NG":
            meta[str(t)] = {"status": "NG", "reason": d.get("reason", "")}
            continue
        data = d.get("data") or {}
        meta[str(t)] = {"status": d.get("status"),
                        "official_datetime": data.get("official_datetime")}
        for code, block in (data.get("odds") or {}).items():
            if code != str(t):
                continue  # 各市場は自身の応答一つを使い、時刻の異なるブロックを混ぜない。
            tgt = all_odds[code] = {}
            for key, v in block.items():
                try:
                    lo = float(str(v[0]).replace(",", ""))
                except (TypeError, ValueError, IndexError):
                    continue
                if not math.isfinite(lo) or lo <= 0:
                    continue
                try:
                    hi = float(str(v[1]).replace(",", "")) or lo
                except (TypeError, ValueError, IndexError):
                    hi = lo
                if not math.isfinite(hi) or hi < lo:
                    hi = lo
                tgt[key] = {"low": lo, "high": hi,
                            "ninki": int(v[2]) if len(v) > 2 and str(v[2]).isdigit() else None}
    return all_odds, meta


def save(race_id, outdir, type_=1):
    o, meta = fetch_odds(race_id, type_)
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, "odds_%s_type%d.json" % (race_id, type_))
    json.dump({"meta": meta, "odds": o}, open(path, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)
    return path, o, meta


if __name__ == "__main__":
    rid = sys.argv[1]
    out = sys.argv[2] if len(sys.argv) > 2 else "."
    for t in (int(sys.argv[3]),) if len(sys.argv) > 3 else (1,):
        p, o, m = save(rid, out, t)
        print("%s  %s  %d頭分  → %s" % (m.get("type"), m.get("status") or m.get("reason"), len(o), p))
