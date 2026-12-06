"""父系（サイアーライン）を判定する。

出典: 種牡馬辞典 P.6-7「初心者のための父系入門 2022年版」の8分類。
血統表の父方一本（父→父父→父父父…）を遡り、最初に当たった始祖で分類する。
**判定順が重要**。たとえば Kingmambo は Mr. Prospector の子孫なので、
キングマンボ系を先に判定しないと全部ミスプロ系に吸われる。

「その4 トニービンを持つ種牡馬」は父系ではなく母系の影響を扱う項目なので、
父系分類とは別に has_tonybin として持つ。
"""
import os, re, sys, json, unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

def norm(s):
    s = unicodedata.normalize("NFKC", (s or "").replace(" ", " ")).strip()
    return re.sub(r"\s*\((米|英|仏|愛|独|伊|加|豪|新|香|南|伯|亜|チ|UAE)\)\s*$", "", s).strip()

# 判定は上から順に。先に当たったものを採用する。
LINES = [
    ("サンデーサイレンス系", ["サンデーサイレンス", "Sunday Silence", "Halo"]),
    ("キングマンボ系",       ["Kingmambo", "キングマンボ"]),
    ("ロベルト系",           ["Roberto", "ロベルト"]),
    ("サドラーズウェルズ系",  ["Sadler's Wells", "サドラーズウェルズ"]),
    ("ストームキャット系",    ["Storm Cat", "ストームキャット"]),
    ("ダンチヒ系",           ["Danzig", "ダンジグ", "Danehill", "デインヒル"]),
    ("エーピーインディ系",    ["A.P. Indy", "AP Indy", "Seattle Slew", "エーピーインディ"]),
    ("ミスタープロスペクター系", ["Mr. Prospector", "ミスタープロスペクター"]),
    # 上のどれにも当たらない場合の受け皿（辞典の8分類には無いが実データには出る）
    ("ノーザンダンサー系",    ["Northern Dancer", "ノーザンダンサー"]),
    ("ネイティヴダンサー系",  ["Native Dancer"]),
    ("ナスルーラ系",         ["Nasrullah", "ナスルーラ", "Grey Sovereign", "グレイソヴリン"]),
    ("ヘイルトゥリーズン系",  ["Hail to Reason"]),
]

# 父系ごとの傾向（P.6-7 の本文から。判定に使う条件は rules/sireline.toml 側で持つ）
TRAITS = {
    "サンデーサイレンス系": "末脚の切れ味・上がり3Fの速さ。直線1000mのスプリントは苦手",
    "キングマンボ系": "距離適性が広く自在。好位から差す優等生。芝ダート兼用",
    "ロベルト系": "スタミナ・長距離・ダート・道悪。能力の振り幅が大きい",
    "ミスタープロスペクター系": "ダート1000〜2000、小回り向き。高速上がりの芝重賞は勝ち切れない。直線重賞は得意",
    "サドラーズウェルズ系": "起伏があり時計の遅い競馬。平坦・高速の日本には本質的に向かない",
    "ダンチヒ系": "スピード。高速タイムに強い",
    "ストームキャット系": "2歳戦とダートのスピード競馬。ダート1200に強い",
    # 「ほぼダートのみ」は 2026-11-07 ユーザーの指示で削除（rules/sireline.toml の芝−3も削除）
    "エーピーインディ系": "ダート1400〜2100が得意",
}


def sire_path(ped, within=5):
    """父方一本（父, 父父, 父父父, …）"""
    out = []
    for g in range(1, within + 1):
        lst = ped.get("gen%d" % g) or []
        if lst and lst[0]:
            out.append(norm(lst[0]["name"]))
    return out


# 種牡馬名 → 父系 のマスタ。産駒の5代血統表では始祖に届かない種牡馬のために持つ。
# 例: シスキンの父系は First Defence → Unbridled's Song → Unbridled → Fappiano → Mr.Prospector
#     で5代目にやっと始祖が来るため、その産駒（さらに1代下）からは辿れない。
SIRE_MASTER_PATH = os.path.join(os.path.expanduser("~/keiba"), "data", "sire_lines.json")
_MASTER = None


def master():
    global _MASTER
    if _MASTER is None:
        _MASTER = (json.load(open(SIRE_MASTER_PATH, encoding="utf-8"))
                   if os.path.exists(SIRE_MASTER_PATH) else {})
    return _MASTER


def learn(sire_name, ped):
    """種牡馬自身の血統表から父系を判定してマスタに覚えさせる"""
    line, founder, gen = classify(ped, within=6, use_master=False)
    if line and line != "不明" and not line.startswith("netkeiba"):
        m = master()
        m[norm(sire_name)] = {"line": line, "founder": founder,
                              "path": sire_path(ped, 6)}
        return m[norm(sire_name)]
    return None


def save_master():
    os.makedirs(os.path.dirname(SIRE_MASTER_PATH), exist_ok=True)
    json.dump(master(), open(SIRE_MASTER_PATH, "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


def classify(ped, within=5, use_master=True):
    """(父系名, 当たった始祖, 何代目) を返す。判定できなければ ('不明', '', None)"""
    path = sire_path(ped, within)
    # まず父名でマスタを引く（5代で届かない種牡馬を救う）
    if use_master and path:
        hit = master().get(path[0])
        if hit:
            return hit["line"], hit["founder"], 1
    for line, founders in LINES:
        for i, nm in enumerate(path, 1):
            if nm in founders:
                return line, nm, i
    # netkeiba が父のセルに書いている系統ラベルを保険で使う
    g1 = ped.get("gen1") or [None]
    if g1[0]:
        m = re.search(r"([A-Za-zぁ-んァ-ヶ一-龠]+系)", g1[0].get("note", ""))
        if m:
            return "netkeiba:" + m.group(1), "", None
    return "不明", "", None


def has_ancestor(ped, names, within=5, dam_only=False):
    """指定の祖先が血統表にいるか。dam_only なら母方だけ探す。"""
    for g in range(1, within + 1):
        lst = ped.get("gen%d" % g) or []
        half = 2 ** (g - 1)
        for i, a in enumerate(lst):
            if not a:
                continue
            if dam_only and i < half:
                continue
            if norm(a["name"]) in names:
                return g
    return None


TONYBIN = {"トニービン", "Tony Bin"}


def profile(ped):
    line, founder, gen = classify(ped)
    return {
        "line": line, "founder": founder, "founder_gen": gen,
        "trait": TRAITS.get(line, ""),
        "tonybin_gen": has_ancestor(ped, TONYBIN),
        "sadler_dam_gen": has_ancestor(ped, {"Sadler's Wells"}, dam_only=True),
        "danzig_dam_gen": has_ancestor(ped, {"Danzig", "Danehill"}, dam_only=True),
        "stormcat_dam_gen": has_ancestor(ped, {"Storm Cat"}, dam_only=True),
        "sire_path": sire_path(ped),
    }
