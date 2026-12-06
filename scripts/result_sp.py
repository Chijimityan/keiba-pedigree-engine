"""着順をスマホ版 netkeiba から取る。

PC版（race.netkeiba.com/race/result.html）は確定直後に「入線速報」となり、
1着だけ公開して2着以下をぼかし画像で隠す。確定まで数分〜十数分かかる。
**スマホ版（race.sp.netkeiba.com）は同じタイミングで全着順を出している**ので、
検証用にはこちらを使う。

  https://race.sp.netkeiba.com/?pid=race_result&race_id=...
"""
import os, re, sys, html

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import netkeiba as nk

SP_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
         "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")


def _text(s):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=re.S)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    return [x.strip() for x in t.split("\n") if x.strip()]


def result(race_id, force=False):
    """[{chakujun, waku, umaban, name, sexage, weight, jockey, kinryo, stable, time, odds, ninki}]"""
    nk.check_jra(race_id)
    url = "https://race.sp.netkeiba.com/?pid=race_result&race_id=%s" % race_id
    # スマホ版はUAで出し分けるので、専用UAで取る
    import urllib.request, urllib.error, time
    path = os.path.join(nk.CACHE, "result_sp_%s.html" % race_id)
    if os.path.exists(path) and not force:
        raw = open(path, "rb").read()
    else:
        wait = nk.DELAY - (time.time() - nk._last[0])
        if wait > 0:
            time.sleep(wait)
        nk.gate()                       # プロセスをまたいだ間隔と、止められたときの30分停止（2026-11-09）
        req = urllib.request.Request(url, headers={"User-Agent": SP_UA})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
        except urllib.error.HTTPError as e:
            nk.note_error(e, url)
            raise
        finally:
            nk._last[0] = time.time()
        os.makedirs(nk.CACHE, exist_ok=True)
        open(path, "wb").write(raw)
    s = raw.decode("utf-8", "replace")
    lines = _text(s)
    # 「1」「着」「枠」「馬番」「馬名」… の並びが続く
    rows, i = [], 0
    while i < len(lines) - 8:
        if lines[i].isdigit() and lines[i + 1] == "着":
            chaku = int(lines[i])
            j = i + 2
            nums = []
            while j < len(lines) and lines[j].isdigit() and len(nums) < 2:
                nums.append(lines[j])
                j += 1
            if len(nums) < 2:
                i += 1
                continue
            name = lines[j] if j < len(lines) else ""
            seg = lines[j:j + 10]
            odds = next((x for x in seg if re.fullmatch(r"\d+(\.\d+)?倍", x)), "")
            ninki = next((x for x in seg if re.fullmatch(r"\d+人気", x)), "")
            wt = next((x for x in seg if re.fullmatch(r"\d{3}kg\([-+]?\d+\)", x)), "")
            tm = next((x for x in seg if re.fullmatch(r"\d:\d\d\.\d", x)), "")
            rows.append({
                "chakujun": chaku, "waku": nums[0], "umaban": nums[1], "name": name,
                "weight": wt, "time": tm,
                "odds": odds.replace("倍", ""), "ninki": ninki.replace("人気", ""),
            })
            i = j + 1
        else:
            i += 1
    # 同じ着順が重複したら先勝ち
    seen, out = set(), []
    for r in rows:
        if r["chakujun"] in seen:
            continue
        seen.add(r["chakujun"])
        out.append(r)
    out.sort(key=lambda x: x["chakujun"])
    return {"race_id": race_id, "rows": out, "source": "netkeiba(sp)",
            "provisional": len(out) < 3}


if __name__ == "__main__":
    r = result(sys.argv[1], force="--force" in sys.argv)
    print("%d頭 / %s" % (len(r["rows"]), r["source"]))
    for x in r["rows"]:
        print("  %2d着 %2s番 %-18s %6s倍 %2s人気 %s %s" % (
            x["chakujun"], x["umaban"], x["name"][:18], x["odds"] or "-",
            x["ninki"] or "-", x["time"], x["weight"]))
