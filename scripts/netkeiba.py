"""netkeiba 取得ユーティリティ（標準ライブラリのみ）

方針:
  - 取得したHTMLは ~/keiba/data/cache/ に生で保存し、2度目以降は再取得しない
  - リクエスト間隔を必ず空ける（既定1.5秒）。個人利用の範囲に留めること
  - race.netkeiba.com は UTF-8、db.netkeiba.com は EUC-JP
"""
import os, re, sys, time, html, json, fcntl, urllib.request, urllib.error
from datetime import datetime, timedelta, timezone

BASE = os.path.expanduser("~/keiba")
CACHE = os.path.join(BASE, "data", "cache")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
DELAY = 1.5
_last = [0.0]

# ---------------------------------------------------------------- 通信の関所（2026-11-09）
# netkeiba への通信は必ず gate() を通す（このファイルの fetch・odds._get・result_sp.result）。
# 1) 間隔をプロセスをまたいで数える。以前はプロセスごとに数えていたため、画面（呼ぶたびに別のPython）・
#    自動実行・答え合わせが同時に動くと合計の間隔が縮んでいた。最後に送った時刻を data/cache/.netkeiba_gate に置き、
#    ファイルロックで順番に通す。
# 2) 止められた合図（400・403・429）が返ったら、30分はどのプロセスからも送らない（data/cache/.netkeiba_block.json）。
#    11/2 は毎秒1.6回×70分で全ページ400になり、解けるまで約12時間かかった。決まり「止められたら即停止して
#    30分以上あけて1件だけ試す・UAや別ホストで回避しない」をコードで守る。30分たてば次の1件がそのまま試しになる。
#    止めている間は通信せずに Blocked（OSError の仲間）を出すので、保存済みのページを使う処理はそのまま動く。
BLOCK_CODES = (400, 403, 429)
COOLDOWN = 30 * 60


class Blocked(urllib.error.URLError):
    """netkeiba に止められた可能性があるので、通信せずに止めた。"""


def _gate_path():
    return os.path.join(CACHE, ".netkeiba_gate")


def _block_path():
    return os.path.join(CACHE, ".netkeiba_block.json")


def blocked():
    """止めている最中なら記録（dict）、そうでなければ None。"""
    try:
        d = json.load(open(_block_path(), encoding="utf-8"))
        return d if float(d.get("until", 0)) > time.time() else None
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def _raise_if_blocked():
    b = blocked()
    if b:
        raise Blocked("netkeiba が %s を返したため %s まで通信しない（%s）。解除は %s を消す"
                      % (b.get("code"), b.get("until_jst"), b.get("url", ""), _block_path()))


def gate(delay=None):
    """netkeiba へ1件送る直前に呼ぶ。止めている最中は Blocked。前の1件（どのプロセスでも）から delay 秒あける。"""
    _raise_if_blocked()
    delay = DELAY if delay is None else delay
    os.makedirs(CACHE, exist_ok=True)
    with open(_gate_path(), "a+") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.seek(0)
            try:
                last = float(f.read().strip() or 0)
            except ValueError:
                last = 0.0
            wait = min(delay, last + delay - time.time())    # 時計が戻っても delay より長くは待たない
            if wait > 0:
                time.sleep(wait)
            f.seek(0)
            f.truncate()
            f.write("%.6f" % time.time())
            f.flush()
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    _raise_if_blocked()                                      # 待っている間に別のプロセスが止められたかもしれない


def note_error(error, url):
    """止められた合図なら30分止める記録を書く。それ以外の失敗は何もしない（呼び出し側がそのまま例外を出す）。"""
    code = getattr(error, "code", None)
    if code not in BLOCK_CODES:
        return
    until = time.time() + COOLDOWN
    rec = {"code": code, "url": url, "at": datetime.now(JST).isoformat(timespec="seconds"),
           "until": until, "until_jst": datetime.fromtimestamp(until, JST).strftime("%Y-%m-%d %H:%M"),
           "rule": "止められたら即停止して30分以上あけて1件だけ試す（2026-11-02 の教訓）"}
    try:
        os.makedirs(CACHE, exist_ok=True)
        tmp = _block_path() + ".%d.tmp" % os.getpid()
        json.dump(rec, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, _block_path())
    except OSError:
        pass
    print("netkeiba が %d を返したので %s まで通信を止める（%s）" % (code, rec["until_jst"], url), file=sys.stderr)

# 対象は中央競馬（JRA）のみ。地方競馬(NAR)は扱わない。
# race_id は YYYY + 場コード(2) + 回(2) + 日(2) + R(2)。JRAの場コードは01〜10。
JRA_VENUES = {"01": "札幌", "02": "函館", "03": "福島", "04": "新潟", "05": "東京",
              "06": "中山", "07": "中京", "08": "京都", "09": "阪神", "10": "小倉"}


def check_jra(race_id):
    """JRAのrace_idでなければ弾く。地方競馬を誤って取りに行かないためのガード。"""
    rid = str(race_id)
    if len(rid) != 12 or not rid.isdigit():
        raise ValueError("race_idの形式が不正: %s" % rid)
    code = rid[4:6]
    if code not in JRA_VENUES:
        raise ValueError(
            "中央競馬(JRA)以外のrace_idは対象外: %s（場コード%s）。"
            "このリポジトリは地方競馬(NAR)を扱わない。" % (rid, code))
    return JRA_VENUES[code]


def decode_page(raw, encoding):
    """既知のHTML文字コード宣言を優先する。dbにもUTF-8の実ページがある。

    宣言がない場合や未知のコードは従来どおり呼出側の指定で読む。文字化けを見ての推測はしない。
    """
    declared = re.search(br'<meta\b[^>]*charset\s*=\s*["\']?([A-Za-z0-9_-]+)', raw[:8192], re.I)
    if declared:
        value = declared[1].decode("ascii").lower()
        if value in ("utf-8", "utf8", "euc-jp", "euc_jp"):
            encoding = "utf-8" if value in ("utf-8", "utf8") else "euc-jp"
    return raw.decode(encoding, "replace")


def fetch(url, key, encoding, force=False):
    """URLを取得してキャッシュ。戻り値はデコード済み文字列。"""
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, key)
    if os.path.exists(path) and not force:
        return decode_page(open(path, "rb").read(), encoding)
    wait = DELAY - (time.time() - _last[0])
    if wait > 0:
        time.sleep(wait)
    gate()
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        note_error(e, url)
        raise
    finally:
        _last[0] = time.time()
    open(path, "wb").write(raw)
    return decode_page(raw, encoding)


def strip(x):
    x = re.sub(r"<!--.*?-->", " ", x or "", flags=re.S)   # HTMLコメントを先に除去
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", x))).strip()


# ---------------------------------------------------------------- 開催一覧
# 開催前の一覧は特別登録のレースだけで、出馬投票（木曜）のあとに全レースが載る。一度取った一覧を使い続けると
# 月曜に開いた日は土曜も15レースのままだった（2026-11-02）。今日以降の日は30分で取り直し、過去の日も
# 前日より前に取った一覧なら一度だけ取り直す（9/19は12レースのまま残っていた）。取れなければ保存済みを使う。
LIST_TTL = 30 * 60
JST = timezone(timedelta(hours=9))


def _list_stale(path, date):
    if not os.path.exists(path):
        return False
    fetched = os.path.getmtime(path)
    if date >= datetime.now(JST).strftime("%Y%m%d"):
        return time.time() - fetched > LIST_TTL
    eve = datetime.strptime(date, "%Y%m%d").replace(tzinfo=JST) - timedelta(days=1)
    return fetched < eve.timestamp()


def race_list(date):
    """date='20260913' → その日の全レースのメタ情報"""
    url, key = f"https://race.netkeiba.com/top/race_list_sub.html?kaisai_date={date}", f"racelist_{date}.html"
    try:
        s = fetch(url, key, "utf-8", force=_list_stale(os.path.join(CACHE, key), date))
    except OSError:
        if not os.path.exists(os.path.join(CACHE, key)):
            raise
        s = fetch(url, key, "utf-8")
    GRADE = {"1": "GI", "2": "GII", "3": "GIII", "4": "JpnI", "5": "OP",
             "15": "L", "16": "3勝", "17": "2勝", "18": "1勝", "19": "1勝"}
    out = []
    for blk in re.split(r'(?=<dl class="RaceList_DataList)', s):
        h = re.search(r'<p class="RaceList_DataTitle">(.*?)</p>', blk, re.S)
        if not h:
            continue
        kaisai = re.sub(r"\s+", "", strip(h.group(1)))
        for it in re.findall(r'<li class="RaceList_DataItem[^"]*">(.*?)</li>', blk, re.S):
            rid = re.search(r"race_id=(\d{12})", it)
            if not rid:
                continue
            race_id = rid.group(1)
            try:
                check_jra(race_id)
            except ValueError:
                continue
            number = int(race_id[-2:])
            if not 1 <= number <= 12:
                continue
            gr = [GRADE.get(g) for g in re.findall(r"Icon_GradeType(\d+)", it)]
            gr = [g for g in gr if g]
            get = lambda p: strip((re.search(p, it, re.S) or [None, ""])[1]) \
                if re.search(p, it, re.S) else ""
            out.append({
                "race_id": race_id,
                "kaisai": kaisai,
                # 確定/次発走はclassにRace_Fixed/Race_Nextが追加される。
                # 表示欄がない変種でも、検証済みJRA IDの末尾はレース番号。
                "R": (lambda m: re.sub(r"\s+", "", strip(m.group(1))) or "%dR" % number
                      if m else "%dR" % number)(
                    re.search(r'<div class="[^\"]*\bRace_Num\b[^\"]*">(.*?)</div>', it, re.S)),
                "name": get(r'<span class="ItemTitle">(.*?)</span>'),
                "time": get(r'<span class="RaceList_Itemtime">(.*?)</span>'),
                "dist": get(r'<span class="RaceList_ItemLong[^"]*">(.*?)</span>'),
                "count": get(r'<span class="RaceList_Itemnumber">(.*?)</span>'),
                "grade": "/".join(gr),
            })
    return out


# ---------------------------------------------------------------- 出馬表
def shutuba(race_id, force=False):
    check_jra(race_id)
    s = fetch(f"https://race.netkeiba.com/race/shutuba.html?race_id={race_id}",
              f"shutuba_{race_id}.html", "utf-8", force=force)
    head = strip(re.search(r'<div class="RaceList_NameBox">(.*?)</div>\s*</div>', s, re.S).group(1)) \
        if re.search(r'<div class="RaceList_NameBox">(.*?)</div>\s*</div>', s, re.S) else ""
    d1 = re.search(r'<div class="RaceData01">(.*?)</div>', s, re.S)
    d2 = re.search(r'<div class="RaceData02">(.*?)</div>', s, re.S)
    title = re.search(r'<h1 class="RaceName">(.*?)</h1>', s, re.S)
    horses = []
    for attrs, tr in re.findall(r'<tr\b([^>]*)>(.*?)</tr>', s, re.S):
        row_class = re.search(r'\bclass="([^\"]*)"', attrs)
        if not row_class or "HorseList" not in row_class.group(1).split():
            continue
        order_match = re.search(r'\bid="tr_(\d*)"', attrs)
        if not order_match:
            continue
        # 取消/除外はclass="HorseList Cancel"かつid="tr_"になる。
        # 行を落とさずID・馬番と明示された状態を保存する。
        order = int(order_match.group(1)) if order_match.group(1) else None
        tr = re.sub(r"<!--.*?-->", " ", tr, flags=re.S)
        hid = re.search(r"db\.netkeiba\.com/horse/(\w+)", tr)
        if not hid:
            continue                      # 非表示のテンプレート行を除外
        # 枠順確定前は Waku / Umaban が空になる。その場合でも馬は取る
        uma = re.search(r'<td class="Umaban\d+[^"]*"[^>]*>(\d+)</td>', tr)
        if order is None:
            order = int(uma.group(1)) if uma else len(horses) + 1
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        waku = re.search(r'<td class="Waku\d+[^"]*"[^>]*><span>(\d+)</span>', tr)
        nm = re.search(r'<span class="HorseName"><a[^>]*>(.*?)</a>', tr, re.S)
        barei = re.search(r'<td class="Barei[^"]*"[^>]*>(.*?)</td>', tr, re.S)
        if not barei:
            barei = re.search(r'<span class="Age">(.*?)</span>', tr, re.S)
        jk = re.search(r'<td class="[^\"]*\bJockey\b[^\"]*">.*?<a[^>]*>(.*?)</a>', tr, re.S)
        tr_belong = re.search(r'<td class="[^\"]*\bTrainer\b[^\"]*"><span class="Label\d">(.*?)</span>', tr, re.S)
        tr_name = re.search(r'<td class="[^\"]*\bTrainer\b[^\"]*">.*?<a[^>]*>(.*?)</a>', tr, re.S)
        # 斤量は td の並びで 6 番目（枠/馬番/印/馬名/性齢/斤量…）
        kin = ""
        for t in tds:
            v = strip(t)
            if re.fullmatch(r"\d{2}\.\d", v):
                kin = v
                break
        weight_cell = re.search(r'<td class="Weight[^\"]*"[^>]*>(.*?)</td>', tr, re.S)
        # 前走の体重がない（外国馬・海外帰りなど）と「500(前計不)」。体重は読み、増減は None（2026-11-29 ジャパンCで7頭を読み落としていた。
        # ユーザー「いや馬体重出てます」）。当日に量れなかった「計不」だけのときは体重も None のまま。
        weight = re.fullmatch(r"(\d{3})\s*\(([+\-]?\d+|前計不)\)", strip(weight_cell.group(1))) if weight_cell else None
        status_cell = re.search(r'<td class="[^\"]*\bCancel_Txt\b[^\"]*"[^>]*>(.*?)</td>', tr, re.S)
        status_raw = strip(status_cell.group(1)) if status_cell else ""
        status = {"取消": "cancelled", "出走取消": "cancelled",
                  "除外": "excluded", "競走除外": "excluded", "出走除外": "excluded"}.get(status_raw)
        if status is None:
            status = "unknown" if "Cancel" in row_class.group(1).split() else "entered"
        horses.append({
            # **key は必ず一意。** 枠順が未確定だと馬番が空文字になるため、
            # 馬番を辞書のキーに使うと全馬が同じキーに潰れて事故る
            # （AI印・画面の印・期待値の3箇所で実際に事故を起こした）。
            # 馬番があればそれを、無ければ horse_id を使う。
            "key": uma.group(1) if uma else hid.group(1),
            "waku": waku.group(1) if waku else "",
            "umaban": uma.group(1) if uma else "",
            "order": order,          # 枠順未確定時の暫定並び（出馬表の表示順）
            "horse_id": hid.group(1),
            "name": strip(nm.group(1)) if nm else "",
            "runner_status": status,
            "runner_status_raw": status_raw,
            "sexage": strip(barei.group(1)) if barei else "",
            "kinryo": kin,
            "today_weight": int(weight.group(1)) if weight else None,
            "today_weight_diff": int(weight.group(2)) if weight and weight.group(2) != "前計不" else None,
            "jockey": strip(jk.group(1)) if jk else "",
            "trainer": strip(tr_name.group(1)) if tr_name else "",
            "belong": strip(tr_belong.group(1)) if tr_belong else "",
        })
    confirmed = bool(horses) and all(h["umaban"] for h in horses)
    return {
        "race_id": race_id,
        "waku_confirmed": confirmed,
        "race_name": strip(title.group(1)) if title else "",
        "data1": strip(d1.group(1)) if d1 else "",
        "data2": strip(d2.group(1)) if d2 else "",
        "header": head,
        "horses": horses,
    }


# ---------------------------------------------------------------- 出生情報
PROF_KEYS = ["生年月日", "調教師", "馬主", "募集情報", "生産者", "産地", "セリ取引価格",
             "獲得賞金 (中央)", "獲得賞金 (地方)", "通算成績", "主な勝鞍", "近親馬"]


def profile(horse_id):
    s = fetch(f"https://db.netkeiba.com/horse/{horse_id}/", f"horse_{horse_id}.html", "euc-jp")
    prof = {}
    tbl = re.search(r'<table[^>]*class="[^"]*db_prof_table[^"]*"[^>]*>(.*?)</table>', s, re.S)
    if tbl:
        for tr in re.findall(r"<tr>(.*?)</tr>", tbl.group(1), re.S):
            th = re.search(r"<th[^>]*>(.*?)</th>", tr, re.S)
            td = re.search(r"<td[^>]*>(.*?)</td>", tr, re.S)
            if th and td:
                prof[strip(th.group(1))] = strip(td.group(1))
    name = re.search(r'<div class="horse_title">\s*<h1>(.*?)</h1>', s, re.S)
    prof["馬名"] = strip(name.group(1)) if name else ""
    sub = re.search(r'<p class="txt_01">(.*?)</p>', s, re.S)
    prof["毛色等"] = strip(sub.group(1)) if sub else ""
    return prof


# ---------------------------------------------------------------- 5代血統表
from html.parser import HTMLParser


class _BloodTable(HTMLParser):
    """5代血統表の <table class="blood_table detail"> を rowspan 込みで読む。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0          # blood_table の中にいるか
        self.rows = []          # [[(rowspan, horse_id, name, note), ...], ...]
        self.in_td = False
        self.cur = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table":
            cls = a.get("class", "")
            if "blood_table" in cls:
                self.depth = 1
            elif self.depth:
                self.depth += 1
            return
        if not self.depth:
            return
        if tag == "tr" and self.depth == 1:
            self.rows.append([])
        elif tag == "td" and self.depth == 1:
            self.in_td = True
            self.cur = {"rowspan": int(a.get("rowspan", 1) or 1),
                        "id": "", "name": "", "text": []}
        elif tag == "a" and self.in_td:
            m = re.search(r"/horse/(?:ped/|sire/)?(\w+)/?$", a.get("href", ""))
            # 馬名リンク（/horse/ID/）だけを採用。[血統][産駒]リンクは除外
            if m and "/ped/" not in a.get("href", "") and "/sire/" not in a.get("href", ""):
                if not self.cur["id"]:
                    self.cur["id"] = m.group(1)
                    self.cur["_capture"] = True

    def handle_endtag(self, tag):
        if tag == "table" and self.depth:
            self.depth -= 1
            return
        if not self.depth:
            return
        if tag == "td" and self.in_td:
            self.in_td = False
            if self.rows:
                self.rows[-1].append(self.cur)
            self.cur = None
        elif tag == "a" and self.in_td and self.cur is not None:
            self.cur.pop("_capture", None)

    def handle_data(self, data):
        if self.in_td and self.cur is not None:
            d = data.strip()
            if not d:
                return
            if self.cur.get("_capture") and not self.cur["name"]:
                self.cur["name"] = d
            else:
                self.cur["text"].append(d)


def pedigree(horse_id):
    """5代血統表を世代ごとに返す。
    gen1=[父,母] / gen2=[父父,父母,母父,母母] / gen3..gen5 も血統表の上から順。
    各要素 = {"id","name","note"}（noteは生年・毛色・系統・ファミリーナンバー）"""
    s = fetch("https://db.netkeiba.com/horse/ped/%s/" % horse_id,
              "ped_%s.html" % horse_id, "euc-jp")
    m = re.search(r'<table[^>]*class="blood_table detail".*?</table>', s, re.S)
    if not m:
        return {}
    p = _BloodTable()
    p.feed(m.group(0))
    rows = p.rows
    total = len(rows)
    if not total:
        return {}

    # rowspan を展開してグリッドを作る
    grid = {}
    occupied = {}   # col -> 残り行数
    for r, cells in enumerate(rows):
        col = 0
        for c in cells:
            while occupied.get(col, 0) > 0:
                occupied[col] -= 1
                col += 1
            grid[(r, col)] = c
            occupied[col] = c["rowspan"] - 1
            col += 1

    gens = {}
    for c in range(5):
        n = 2 ** (c + 1)
        step = total // n if total >= n else 1
        lst = []
        for k in range(n):
            cell = grid.get((k * step, c))
            if cell is None:
                lst.append(None)
                continue
            note = " ".join(x for x in cell["text"]
                            if x not in ("[", "]", "][", "血統", "産駒", "[血統]", "[産駒]"))
            note = re.sub(r"\s*\[\s*\]\s*", " ", note).strip()
            lst.append({"id": cell["id"],
                        "name": cell["name"] or (cell["text"][0] if cell["text"] else ""),
                        "note": note[:70]})
        gens["gen%d" % (c + 1)] = lst
    gens["_rows"] = total
    return gens
