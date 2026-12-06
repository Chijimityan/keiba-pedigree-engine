#!/usr/bin/env python3
"""スマッピー（JRA の購入用QR）を、血統エンジンの「投票内容」から作る。2026-11-28

ユーザー「買い目を決めた後、スマッピーのQRコードを出力できるようにしてほしい。そしたら現地ですぐ買えるから」。

しくみ（JRA の QR 作成サイト https://qrcode.jra.go.jp/ の公開スクリプト 982_260206.js・004_260206.js・983_221104.js を読んで確かめた）
- 買い目1件は27字の「Nb」：'1' '0' '00' 場(16進1字) レース(16進1字) 曜日(1=日〜7=土) 方式 式別 馬番の印(16進14字) 口数(16進4字)。
  方式：0 通常・1 フォーメーション・2 ボックス・3 ながし（馬単/三連単は1着ながし、三連複は軸1頭）・4 2着ながし・5 3着ながし・6 三連複の軸2頭。
  式別：1 単勝・2 複勝・3 枠連・4 馬連・5 ワイド・6 馬単・7 三連複・8 三連単（血統エンジンの番号と同じ）。
- 1枚のQRに入るのは 50件・マークカード7枚分（004 の CountQR）・合計1万口（100万円, 982 の g982_nMaxAmount）まで。
- **QR の中身（数字の列）は JRA のサーバー（pw_983_i.cgi）が作る。** 作成時刻と JRA が発行した番号（qrcodeid）が入るので、
  こちらで作らない（作れば偽造になる）。ここでは人が画面で操作するのと同じ3回（最初のページ→基本の購入→QR表示）だけ JRA に送る。
  QR を作るだけで購入にはならない（発売機で中身を確かめてから買う）。
- 締切・取消は最初のページの Jg（レースごとに「締切時刻・頭数・発売状況・各馬の発売可否2ビット」）で送る前に確かめる。

使い方（api.py から）：smappy.create(payload) / smappy.latest(race_id)。通信を差し替えられるので、テストは通信なしで回る。
"""
from __future__ import annotations

import datetime as dt
import http.cookiejar
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.path.expanduser("~/keiba")
STORE = os.path.join(BASE, "data", "smappy_qr.json")      # レースごとの最新のQR（画面で出し直す用）
LOG = os.path.join(BASE, "data", "smappy_log.jsonl")      # 作ったQRの控え（追記だけ）
LOCK = os.path.join(BASE, "data", "cache", "smappy_last_request")

TOP = "https://qrcode.jra.go.jp/"
UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
      "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1")   # スマートフォン専用のサイト
GAP = 1.2            # JRA へ続けて送るときの間隔（秒）。人が押すより遅い
MIN_FLOW_GAP = 5.0   # 作り直しを連打しても、QR を作る流れは5秒に1回まで（端末が2台でも同じファイルで見る）

MAX_NB, MAX_CARDS, MAX_UNITS, MAX_QRS = 50, 7, 10000, 6
BET_SIZE = {"1": 1, "2": 1, "4": 2, "5": 2, "6": 2, "7": 3, "8": 3}
BET_NAME = {"1": "単勝", "2": "複勝", "3": "枠連", "4": "馬連", "5": "ワイド", "6": "馬単", "7": "三連複", "8": "三連単"}
ORDERED = {"6", "8"}
VENUE = {1: "札幌", 2: "函館", 3: "福島", 4: "新潟", 5: "東京", 6: "中山", 7: "中京", 8: "京都", 9: "阪神", 10: "小倉"}
HOU_NAME = {"0": "通常", "1": "フォーメーション", "2": "ボックス"}
QR_FORMATS = {"4": (181, 5), "7": (484, 10), "1": (802, 14)}   # 先頭の1字 → (字数, QRの型番)。983 の CreateQRCode と同じ


class SmappyError(Exception):
    """画面にそのまま出す短い理由つきの失敗"""

    def __init__(self, code, reason):
        super().__init__(reason)
        self.code, self.reason = code, reason


# ---------------------------------------------------------------- 買い目 → Nb（982 の ConvBT・BETIN2 と同じ）
def _b3(u):   # 1欄の馬番（5桁の16進。01=0x80000 … 18=0x00004）
    return 0x80000 >> (int(u) - 1)


def _b4(u):   # 2欄まとめの前半（9桁の16進の上18ビット）
    return 0x800000000 >> (int(u) - 1)


def _b5(u):   # 2欄まとめの後半（下18ビット）
    return 0x20000 >> (int(u) - 1)


def _or(f, us):
    v = 0
    for u in us:
        v |= f(u)
    return v


def _h(v, n):
    """JS の toString(16) の下 n 桁と同じ（小文字・0埋め）"""
    return format(v, "x").rjust(n, "0")[-n:]


def _num(u):
    return str(int(u))


def _uniq(xs):
    return sorted({_num(u) for u in xs or [] if str(u).isdigit() and 1 <= int(u) <= 18}, key=int)


def _combos_of(line):
    """行を組に展開する（画面の kbExpand と同じ決まり）。点数と、通常の件に分けるときに使う"""
    from itertools import combinations, permutations, product
    t, m = line["t"], line["m"]
    size, ordered = BET_SIZE[t], t in ORDERED
    cols = [_uniq((line.get("c") or [[], [], []])[i] if i < len(line.get("c") or []) else []) for i in range(3)]
    norm = (lambda c: list(c)) if ordered else (lambda c: sorted(c, key=int))
    out = []
    if m == "pick":
        out = [norm([_num(u) for u in c]) for c in line.get("k") or [] if len(c) == size and len({_num(u) for u in c}) == size]
    elif size == 1:
        out = [[u] for u in sorted({u for c in cols for u in c}, key=int)]
    elif m == "box":
        pool = cols[0]
        out = [list(c) for c in (permutations(pool, size) if ordered else combinations(pool, size))]
    elif m == "form":
        for c in product(*cols[:size]):
            if len(set(c)) == size:
                out.append(norm(c))
    elif m == "normal":
        cs = cols[:size]
        if all(len(c) == 1 for c in cs) and len({c[0] for c in cs}) == size:
            out = [norm([c[0] for c in cs])]
    elif m == "nagashi":
        ax, ps = cols[0], [u for u in cols[1] if u not in cols[0]]
        if size == 2:
            if len(ax) == 1:
                for p in ps:
                    if not ordered:
                        out.append([ax[0], p])
                    elif line.get("mu"):
                        out += [[ax[0], p], [p, ax[0]]]
                    else:
                        out.append([p, ax[0]] if line.get("ap") == 2 else [ax[0], p])
        elif not ordered:
            if len(ax) == 1:
                out = [[ax[0], p, q] for p, q in combinations(ps, 2)]
            elif len(ax) == 2:
                out = [[ax[0], ax[1], p] for p in ps]
        elif len(ax) == 1:
            for pl in ([1, 2, 3] if line.get("mu") else [line.get("ap") or 1]):
                for p, q in permutations(ps, 2):
                    c = [p, q]
                    c.insert(pl - 1, ax[0])
                    out.append(c)
        out = [norm(c) for c in out]
    seen, res = set(), []
    for c in out:
        k = "-".join(c)
        if k not in seen:
            seen.add(k)
            res.append(c)
    return res


def _normal_entry(t, c):
    """通常（方式0）の1件の馬番の印（982 ConvBT の "01"〜"08"）"""
    if t in ("1", "2"):
        return _h(_b3(c[0]), 5) + "0" * 9
    if t in ("4", "5"):
        a, b = sorted(c, key=int)
        return _h(_b4(a) | _b5(b), 9) + "0" * 5
    if t == "6":
        return _h(_b4(c[0]) | _b5(c[1]), 9) + "0" * 5
    if t == "7":
        a, b, d = sorted(c, key=int)
        return _h(_b4(a) | _b5(b), 9) + _h(_b3(d), 5)
    if t == "8":
        return _h(_b4(c[0]) | _b5(c[1]), 9) + _h(_b3(c[2]), 5)
    raise SmappyError("bad_type", f"{BET_NAME.get(t, t)}はQRにできません")


def line_entries(line):
    """投票内容の1行 → [(方式, 式別, 馬番の印14字, 点数, 説明)]。組めない行は SmappyError。"""
    t, m = str(line.get("t")), line.get("m")
    if t not in BET_SIZE:
        raise SmappyError("bad_type", f"式別 {BET_NAME.get(t, t)} はQRにできません")
    combos = _combos_of(line)
    if not combos:
        raise SmappyError("empty_line", f"{BET_NAME[t]}の行に組がありません")
    size = BET_SIZE[t]
    cols = [_uniq((line.get("c") or [[], [], []])[i] if i < len(line.get("c") or []) else []) for i in range(3)]
    if size == 1 or m in ("pick", "normal"):
        return [("0", t, _normal_entry(t, c), 1, "-".join(c)) for c in combos]
    n = len(combos)
    if m == "box":
        return [("2", t, _h(_or(_b3, cols[0]), 5) + "0" * 9, n, "・".join(cols[0]))]
    if m == "form":
        if size == 2:
            data = _h(_or(_b4, cols[0]) | _or(_b5, cols[1]), 9) + "0" * 5
        else:
            data = _h(_or(_b4, cols[0]) | _or(_b5, cols[1]), 9) + _h(_or(_b3, cols[2]), 5)
        return [("1", t, data, n, " → ".join("・".join(c) for c in cols[:size]))]
    if m == "nagashi":
        ax, ps = cols[0], [u for u in cols[1] if u not in cols[0]]
        multi = 1 if (line.get("mu") and t in ORDERED) else 0
        if t == "7" and len(ax) == 2:
            data = _h(_b4(ax[0]) | _b5(ax[1]), 9) + _h(_or(_b3, ps), 5)
            return [("6", t, data, n, f"軸 {'・'.join(ax)} 相手 {'・'.join(ps)}")]
        if len(ax) != 1:
            raise SmappyError("bad_axis", f"{BET_NAME[t]}のながしは軸1頭（三連複は2頭も可）です")
        hou = "3"
        if t in ORDERED and not multi:
            hou = {1: "3", 2: "4", 3: "5"}[line.get("ap") or 1]
        data = _h(_b3(ax[0]), 5) + "0000" + _h(_or(_b3, ps) | multi, 5)
        return [(hou, t, data, n, f"軸 {ax[0]} 相手 {'・'.join(ps)}")]
    raise SmappyError("bad_mode", f"方式 {m} はQRにできません")


def jra_weekday(date8):
    """YYYYMMDD → JRA の曜日の番号（1=日 2=月 … 7=土。982 の g982_caDay の並び）"""
    d = dt.date(int(date8[:4]), int(date8[4:6]), int(date8[6:8]))
    return (d.weekday() + 1) % 7 + 1


def nb_of(race_id, date8, hou, siki, data, units):
    if not (1 <= units <= 0xFFFF):
        raise SmappyError("bad_units", "1点の金額が大きすぎます")
    venue, race = int(race_id[4:6]), int(race_id[10:12])
    if not (1 <= venue <= 10 and 1 <= race <= 12):
        raise SmappyError("bad_race", "JRA のレースではありません")
    nb = "1000" + format(venue, "X") + format(race, "X") + str(jra_weekday(date8)) + hou + siki + data + format(units, "X").rjust(4, "0")
    assert len(nb) == 27, nb
    return nb


# ---------------------------------------------------------------- 1枚のQRに入るか（004 の CountQR・982 の SortQR と同じ）
def sort_key(nb, letter_of=None):
    """SortQR：開催（Mg の頭文字の順）→ レース → 方式 → 式別"""
    letter = (letter_of or {}).get((nb[4], nb[6]), "")
    return (letter, int(nb[5], 16), int(nb[7]), int(nb[8]))


def count_cards(sorted_nbs):
    """マークカード何枚分か（CountQR を写した。通常は同じレース・式別で片面4件・両面で1枚、ほかの方式は1件1枚）"""
    cnt = card = 0
    both = 0
    bk = (None, None, None, None)
    for nb in sorted_nbs:
        if card > 7:
            break
        hou, jyo, race, siki, week = nb[7], nb[4], nb[5], nb[8], nb[6]
        if hou == "0":
            if (jyo, race, week) == bk[:3]:
                if siki == bk[3]:
                    if cnt < 3:
                        cnt += 1
                    elif both == 0:
                        both, cnt = 1, 0
                    else:
                        both, cnt = 0, 0
                        card += 1
                else:
                    bk = (bk[0], bk[1], bk[2], siki)
                    if both == 0:
                        both, cnt = 1, 0
                    else:
                        both, cnt = 0, 0
                        card += 1
            else:
                bk = (jyo, race, week, siki)
                both, cnt = 0, 0
                card += 1
        else:
            card += 1
    return card


def split_into_qrs(items, letter_of=None):
    """[(nb, 口数×点数)] を、1枚の決まり（50件・7枚分・1万口）に収まるように順に分ける"""
    items = sorted(items, key=lambda x: sort_key(x[0], letter_of))
    groups, cur = [], []
    for it in items:
        if it[1] > MAX_UNITS:
            raise SmappyError("too_much", "1つの行の合計が100万円を超えるのでQRにできません（行を分けてください）")
        trial = cur + [it]
        ok = (len(trial) <= MAX_NB and sum(x[1] for x in trial) <= MAX_UNITS
              and count_cards([x[0] for x in sorted(trial, key=lambda x: sort_key(x[0], letter_of))]) <= MAX_CARDS)
        if ok:
            cur = trial
        else:
            groups.append(cur)
            cur = [it]
    if cur:
        groups.append(cur)
    if len(groups) > MAX_QRS:
        raise SmappyError("too_many", f"QRが{len(groups)}枚になります（{MAX_QRS}枚まで）。投票内容を減らしてください")
    return groups


def build(races):
    """races=[{race_id, date, lines}] → {"items":[{nb, units_total, race_id, label}], "total_yen"}"""
    items = []
    for r in races:
        rid, date8 = str(r.get("race_id", "")), str(r.get("date", ""))
        if not re.fullmatch(r"\d{12}", rid) or not re.fullmatch(r"\d{8}", date8):
            raise SmappyError("bad_race", "レースか日付が不正です")
        for line in r.get("lines") or []:
            u = line.get("u")
            if not isinstance(u, int) or not (1 <= u <= 9999):
                raise SmappyError("bad_units", "1点の口数は1〜9999です")
            for hou, siki, data, pts, desc in line_entries(line):
                items.append({"nb": nb_of(rid, date8, hou, siki, data, u), "units": u * pts, "points": pts, "unit": u,
                              "race_id": rid, "label": f"{BET_NAME[siki]} {HOU_NAME.get(hou, 'ながし')} {desc}"})
    if not items:
        raise SmappyError("empty", "投票内容がありません")
    return items


# ---------------------------------------------------------------- JRA の最初のページ（開催・締切・取消）
def parse_top(html):
    mg = re.search(r'Mg = new Array\(([^)]*)\)', html)
    if not mg:
        raise SmappyError("jra_page", "スマッピーの受付ページを読めませんでした（受付時間外か、JRA のページが変わった）")
    meets = re.findall(r'"([0-9A-Za-z]{10})"', mg.group(1))
    jg = {}
    for i, r, v in re.findall(r'Jg\[(\d+)\]\[(\d+)\] = "([0-9A-Fa-f]{26})"', html):
        jg.setdefault(int(i), {})[int(r)] = v.upper()
    return meets, jg


def find_meet(meets, race_id, date8):
    """場・曜日・回・日が合う開催の番号と頭文字"""
    venue, kai, nichi = int(race_id[4:6]), race_id[6:8], race_id[8:10]
    wd = str(jra_weekday(date8))
    for i, m in enumerate(meets):
        if int(m[1], 16) == venue and m[2] == wd:
            if m[3:5] != kai or m[5:7] != nichi:
                raise SmappyError("other_meet", f"JRA の受付は{VENUE.get(venue)}{int(m[3:5])}回{int(m[5:7])}日の分です（このレースは{int(kai)}回{int(nichi)}日）")
            return i, m[0]
    return None, None


def race_state(jg_entry, umaban_list):
    """Jg の1レース分 → 発売中か・締切時刻・取消の馬番"""
    if not jg_entry or set(jg_entry) == {"0"}:
        return {"on_sale": False, "deadline": None, "heads": 0, "scratched": []}
    deadline = f"{jg_entry[0:2]}:{jg_entry[2:4]}"
    heads = int(jg_entry[4:6])
    scratched = []
    for u in range(1, heads + 1):
        nib = int(jg_entry[17 + (u - 1) // 2], 16)
        ok = (nib & 0xC) == 0xC if u % 2 == 1 else (nib & 0x3) == 0x3   # 982 の UH（奇数は上2ビット、偶数は下2ビット）
        if not ok:
            scratched.append(str(u))
    return {"on_sale": jg_entry[6] == "0", "deadline": deadline, "heads": heads, "scratched": scratched}


# ---------------------------------------------------------------- QR の中身を読み戻す（作った QR に頼んだ買い目が入っているかの照合）
def qr_meta(qr):
    if not re.fullmatch(r"\d+", qr or ""):
        raise SmappyError("bad_qr", "JRA の返事にQRがありません")
    fmt = qr[0]
    if fmt not in QR_FORMATS or len(qr) != QR_FORMATS[fmt][0]:
        raise SmappyError("bad_qr", f"QRの形が想定と違います（先頭 {fmt}・{len(qr)}字）")
    size, version = QR_FORMATS[fmt]
    created = qr[2:16]
    qid = {"4": qr[161:169], "7": qr[464:472], "1": qr[782:790]}[fmt]
    return {"format": fmt, "version": version, "created": created, "qrcodeid": qid}


# ---------------------------------------------------------------- 通信（人が押すのと同じ3回）
def _opener():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    op.addheaders = [("User-Agent", UA), ("Accept-Language", "ja,en;q=0.5")]
    return op


def _fetch(op, url, data=None, referer=None):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data is not None else None)
    if referer:
        req.add_header("Referer", referer)
    with op.open(req, timeout=20) as r:
        if r.status != 200:
            raise SmappyError("jra_http", f"JRA の返事が {r.status} でした")
        return r.read().decode("euc-jp", errors="replace")


def _hidden(html, form_name):
    m = re.search(r'<FORM[^>]*NAME="%s"[^>]*>(.*?)</FORM>' % re.escape(form_name), html, re.S | re.I)
    if not m:
        raise SmappyError("jra_page", "スマッピーのページの形が想定と違います（JRA のページが変わった）")
    return re.findall(r'NAME=(\w+) VALUE="([^"]*)"', m.group(1), re.I)


def _page_error(html):
    for tag, msg in (("<!--OutOfService-->", "スマッピーの受付時間外です（土曜分は金曜18:30〜、日曜分は土曜19:30〜。GIの前日発売は金曜18:30〜土曜17:30）"),
                     ("<!--ServerBusy-->", "JRA のスマッピーが混み合っています。少し待ってもう一度"),
                     ("<!--Err_Qr-->", None), ("<!--Errret_Qr-->", None)):
        if tag in html:
            if msg:
                return msg
            txt = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", "", html)
            txt = re.sub(r"(?s)<[^>]+>", "\n", txt)
            lines = [x.strip() for x in txt.split("\n") if x.strip() and not x.strip().startswith(("var ", "//"))]
            pick = [x for x in lines if re.search(r"[ぁ-んァ-ン一-龥]", x) and "JavaScript" not in x and "JRA" != x]
            return "JRA のスマッピーが受け付けませんでした：" + "／".join(pick[:3])[:160]
    return None


def _throttle():
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    try:
        last = os.path.getmtime(LOCK)
    except OSError:
        last = 0
    wait = MIN_FLOW_GAP - (time.time() - last)
    if wait > 0:
        time.sleep(wait)
    with open(LOCK, "w") as f:
        f.write(str(time.time()))


class JraClient:
    """人が画面で押すのと同じ順に3回送る。テストでは fetch を差し替える。"""

    def __init__(self, fetch=None, sleep=time.sleep, throttle=_throttle):
        self.op = None if fetch else _opener()
        self.fetch = fetch or (lambda url, data=None, referer=None: _fetch(self.op, url, data, referer))
        self.sleep, self.throttle = sleep, throttle
        self.top_html = None

    def top(self):
        if self.top_html is None:
            self.throttle()
            html = self.fetch(TOP)
            err = _page_error(html)
            if err:
                raise SmappyError("jra_closed", err)
            self.top_html = html
        return self.top_html

    def create(self, nbs):
        """Nb の並び（50件まで）→ (QR の数字の列, JRA が返した Nb)"""
        html0 = self.top()
        form0 = _hidden(html0, "FORM0")
        self.sleep(GAP)
        html1 = self.fetch(TOP + "pw_982_i.cgi", form0, referer=TOP)
        err = _page_error(html1)
        if err:
            raise SmappyError("jra_refused", err)
        hid = [(k, v) for k, v in _hidden(html1, "s") if not re.fullmatch(r"\d\d", k)]
        fields = []
        for i in range(MAX_NB):
            fields.append(("%02d" % (i + 1), (nbs[i][:2] + "%02d" % i + nbs[i][4:]) if i < len(nbs) else "0"))   # 982 の ToSend
        self.sleep(GAP)
        html2 = self.fetch(TOP + "pw_983_i.cgi", fields + hid, referer=TOP + "pw_982_i.cgi")
        err = _page_error(html2)
        if err:
            raise SmappyError("jra_refused", err)
        m = re.search(r'\bQr = "(\d+)"', html2)
        if not m:
            raise SmappyError("jra_no_qr", "JRA の返事にQRがありませんでした（締切・取消・受付時間外の可能性）")
        echo = [v for _, v in sorted((int(i), v) for i, v in re.findall(r'\bNb\[(\d+)\] = "([0-9A-Za-z]+)"', html2)) if v != "0"]
        self.top_html = None   # 次の1枚は最初のページから（番号を取り直す）
        return m.group(1), echo


# ---------------------------------------------------------------- 返ってきた QR を確かめる（頼んだものと違えば画面に出さない）
CARD_KIND = {"0": "01", "2": "02", "1": "04"}            # 方式 → QR のブロックのカードの種類（3〜8 のながしは 03）
CARD_BET = {"1": "1", "2": "2", "4": "5", "5": "7", "6": "6", "7": "8", "8": "9"}   # 式別 → カードの式別の数字（単勝・複勝は未確認）


def _blocks(qr, cards):
    return [qr[36 + 106 * i: 36 + 106 * (i + 1)] for i in range(cards)]


def verify(sent, qr, echo, races, now=None):
    """作った QR が頼んだ買い目のものかを確かめる。合わなければ SmappyError。

    1. JRA が受け取った Nb（並べ替えて返す）が、送った Nb と同じ集まり（Nb の3〜4字目の通し番号を除く）
    2. QR の形・字数・作成時刻（今から±15分）、2字目のカード枚数が CountQR と同じ
    3. QR の各ブロックの場・年・回・日・月日・レースが頼んだレースのどれか（全部のレースが出てくる）
    4. 通常以外の件は、カードの種類と式別の組がブロックと1対1で合う
    """
    meta = qr_meta(qr)
    strip = lambda nb: nb[:2] + nb[4:]
    if sorted(map(strip, sent)) != sorted(map(strip, echo)):
        raise SmappyError("mismatch", "JRA が受け取った買い目が送ったものと違います（QRは出しません）")
    cards = count_cards(sorted(sent, key=sort_key))
    if qr[1] != str(cards):
        raise SmappyError("mismatch", f"QRのカード枚数（{qr[1]}）が想定（{cards}）と違います")
    now = now or dt.datetime.now()
    try:
        made = dt.datetime.strptime(meta["created"], "%Y%m%d%H%M%S")
    except ValueError:
        raise SmappyError("bad_qr", "QRの作成時刻が読めません")
    if abs((made - now).total_seconds()) > 900:
        raise SmappyError("bad_qr", "QRの作成時刻が今とずれています")
    want = {}
    for r in races:
        rid, d8 = r["race_id"], r["date"]
        want[(rid[4:6], d8[2:4], rid[6:8], rid[8:10], d8[4:8], rid[10:12])] = rid
    seen, kinds = set(), []
    for b in _blocks(qr, cards):
        key = (b[6:8], b[8:10], b[10:12], b[12:14], b[14:18], b[18:20])
        if key not in want:
            raise SmappyError("mismatch", "QRに頼んでいないレースが入っています（QRは出しません）")
        seen.add(key)
        if b[4:6] not in ("01", "02", "03", "04"):
            raise SmappyError("mismatch", "QRのカードの種類が読めません")
        if b[4:6] != "01":
            kinds.append((want[key], b[4:6], b[25]))
    if seen != set(want):
        raise SmappyError("mismatch", "頼んだレースがQRに入っていません")
    exp = sorted((f"{int(nb[4], 16):02d}", CARD_KIND.get(nb[7], "03"), CARD_BET[nb[8]], nb[5]) for nb in sent if nb[7] != "0")
    got = sorted((rid[4:6], k, bet, format(int(rid[10:12]), "X")) for rid, k, bet in kinds)
    if exp != got:
        raise SmappyError("mismatch", "QRの買い方（フォーメーション・ながし・ボックス）が送ったものと合いません（QRは出しません）")
    return meta


# ---------------------------------------------------------------- 画面から呼ぶ入口
def signature(races):
    """投票内容が変わったかを見る指紋（レース・日付・行）"""
    norm = [{"race_id": r["race_id"], "date": r["date"], "lines": [{k: l[k] for k in sorted(l) if k != "o"} for l in r.get("lines") or []]}
            for r in sorted(races, key=lambda r: r["race_id"])]
    import hashlib
    return hashlib.sha1(json.dumps(norm, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def _read_store():
    try:
        with open(STORE, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_store(d):
    os.makedirs(os.path.dirname(STORE), exist_ok=True)
    tmp = STORE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STORE)


def latest(race_id):
    """そのレースで最後に作った QR（作り直さずに出し直す用）"""
    return _read_store().get(race_id)


def create(payload, client=None, now=None):
    """payload = {"races":[{race_id, date, lines}], "force": bool} → {"ok", "qrs":[...], ...} か {"error", "reason"}"""
    try:
        races = payload.get("races") or []
        if not races or len(races) > 12:
            raise SmappyError("bad_request", "レースは1〜12個です")
        sig = signature(races)
        key = races[0]["race_id"] if len(races) == 1 else "multi:" + ",".join(sorted(r["race_id"] for r in races))
        old = _read_store().get(key)
        if old and old.get("sig") == sig and not payload.get("force"):
            return {**old, "ok": True, "cached": True}
        items = build(races)
        client = client or JraClient()
        meets, jg = parse_top(client.top())
        letter_of = {(m[1], m[2]): m[0] for m in meets}
        for r in races:
            rid, d8 = r["race_id"], r["date"]
            i, _ = find_meet(meets, rid, d8)
            name = f"{VENUE.get(int(rid[4:6]), '')}{int(rid[10:12])}R"
            if i is None:
                raise SmappyError("not_on_sale", f"{name}は今スマッピーで受け付けていません（土曜分は金曜18:30〜、日曜分は土曜19:30〜。GIの前日発売は金曜18:30〜土曜17:30）")
            st = race_state(jg.get(i, {}).get(int(rid[10:12]) - 1), None)
            if not st["on_sale"]:
                raise SmappyError("not_on_sale", f"{name}は発売していません" + (f"（締切 {st['deadline']}）" if st["deadline"] else ""))
            used = {u for l in r.get("lines") or [] for c in _combos_of(l) for u in c}
            bad = sorted(used & set(st["scratched"]), key=int)
            if bad:
                raise SmappyError("scratched", f"{name}の{'・'.join(bad)}番は取消・除外です。投票内容から外してください")
        groups = split_into_qrs([(it["nb"], it["units"]) for it in items], letter_of)
        by_nb = {}
        for it in items:
            by_nb.setdefault(it["nb"], []).append(it)
        qrs = []
        for gi, g in enumerate(groups):
            sent = [nb for nb, _ in g]
            qr, echo = client.create(sent)
            meta = verify(sent, qr, echo, races, now=now)
            lab = []
            for nb in sorted(sent, key=lambda x: sort_key(x, letter_of)):
                it = by_nb[nb][0]
                lab.append({"race_id": it["race_id"], "label": it["label"], "points": it["points"], "unit": it["unit"], "yen": it["units"] * 100})
            qrs.append({"qr": qr, "version": meta["version"], "created": meta["created"], "cards": int(qr[1]),
                        "items": lab, "yen": sum(x["yen"] for x in lab), "count": len(sent)})
        deadlines = {}
        for r in races:
            i, _ = find_meet(meets, r["race_id"], r["date"])
            st = race_state(jg.get(i, {}).get(int(r["race_id"][10:12]) - 1), None)
            deadlines[r["race_id"]] = st["deadline"]
        res = {"ok": True, "sig": sig, "key": key, "races": [r["race_id"] for r in races], "deadlines": deadlines,
               "made_at": (now or dt.datetime.now()).strftime("%Y-%m-%d %H:%M:%S"), "qrs": qrs,
               "yen": sum(q["yen"] for q in qrs),
               "req": [{"race_id": r["race_id"], "date": r["date"], "lines": r.get("lines") or []} for r in races]}   # 画面が「投票内容が変わったか」を見る
        d = _read_store()
        d[key] = res
        _write_store(d)
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": res["made_at"], "key": key, "sig": sig, "yen": res["yen"],
                                "qrs": [{"qr": q["qr"], "count": q["count"], "yen": q["yen"]} for q in qrs]}, ensure_ascii=False) + "\n")
        return res
    except SmappyError as e:
        return {"error": e.code, "reason": e.reason}
    except (OSError, urllib.error.URLError) as e:   # JRA につながらない
        return {"error": "jra_unreachable", "reason": f"JRA のスマッピーにつながりません（{type(e).__name__}）。電波・Mac のネットを確かめてもう一度"}
