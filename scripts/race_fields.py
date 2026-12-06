"""提供元の表記を、採点前の事実に正規化する。標準ライブラリのみ。

取消・除外は出走していない。中止・失格は出走したが着順は欠測として扱う。
原本・保存済みの過去走は変更せず、利用側へ正規化したコピーを返す。
"""
import datetime
import math
import re
import unicodedata

JRA_VENUES = frozenset(("札幌", "函館", "福島", "新潟", "東京", "中山", "中京", "京都", "阪神", "小倉"))


def norm(value):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str("" if value is None else value))).strip()


def finite_number(value, *, integer=False, positive=False):
    """欠測・真偽値・NaN/Infを数値として使わない。"""
    if value is None or isinstance(value, bool):
        return None
    text = norm(value).replace(",", "").replace("−", "-")
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", text):
        return None
    result = float(text)
    if not math.isfinite(result) or (positive and result <= 0):
        return None
    if integer:
        return int(result) if result.is_integer() else None
    return result


def result_status(raw):
    """finished/dnf/disqualified/void/unknown。voidだけが明示的な未出走。"""
    text = norm(raw)
    if finite_number(text, integer=True, positive=True) is not None:
        return "finished"
    if text in ("取", "消", "取消", "出走取消", "取り消し", "除", "除外", "競走除外", "出走除外"):
        return "void"
    if text in ("中", "中止", "競走中止"):
        return "dnf"
    if text in ("失", "失格"):
        return "disqualified"
    return "unknown"


def is_start(run):
    raw = run.get("chakujun_raw")
    if raw is None or norm(raw) == "":
        raw = run.get("chakujun")
    return result_status(raw) != "void"


def canonical_class(title, explicit=""):
    """既知の格を単語単位で照合する。GII/GIIIや11勝を部分一致しない。"""
    for value in (explicit, title):
        text = norm(value).upper()
        grade = re.search(r"(?<![A-Z0-9])(?:J[.・·]?G(?:III|II|I|[123])|JPN(?:III|II|I|[123])|G(?:III|II|I|[123]))(?![A-Z0-9])", text)
        if grade:
            token = grade.group()
            if token.startswith("JPN"):
                suffix = token[3:]
                return "Jpn" + {"1": "I", "2": "II", "3": "III"}.get(suffix, suffix)
            if token.startswith("J"):
                suffix = token.split("G", 1)[1]
                return "J.G" + {"1": "I", "2": "II", "3": "III"}.get(suffix, suffix)
            suffix = token[1:]
            return "G" + {"1": "I", "2": "II", "3": "III"}.get(suffix, suffix)
        if re.search(r"(?<![A-Z0-9])L(?![A-Z0-9])", text) or "リステッド" in text:
            return "L"
        if re.search(r"(?<![A-Z0-9])(?:OP|OPEN)(?![A-Z0-9])", text) or "オープン" in text:
            return "OP"
        for token in ("新馬", "未勝利", "3勝", "2勝", "1勝"):
            if re.search(r"(?<!\d)" + token, text):
                return token
    return ""


def normalize_runs(records, *, as_of=None, jra_only=True):
    """対象日前の出走を新しい順に返す。中止・失格は残し、除外・取消は除く。

    障害の『上り』は平地の上がり3Fと比較できないため、単位未確認の原値を別欄へ。
    """
    day = datetime.date.fromisoformat(as_of) if as_of else None
    out = []
    for source in records or []:
        if not is_start(source):
            continue
        if jra_only and norm(source.get("place")) not in JRA_VENUES:
            continue
        row = dict(source)
        date = datetime.date.fromisoformat(row["date"]) if row.get("date") else None
        if day and (date is None or date >= day):
            continue
        if date:
            row["date"] = date.isoformat()
        raw = row.get("chakujun_raw")
        if raw is None or norm(raw) == "":
            raw = row.get("chakujun")
        row["result_status"] = result_status(raw)
        row["chakujun"] = (finite_number(row.get("chakujun"), integer=True, positive=True)
                            if row["result_status"] == "finished" else None)
        if row["result_status"] == "finished" and row["chakujun"] is None:
            row["chakujun"] = finite_number(raw, integer=True, positive=True)
        row["class"] = canonical_class(row.get("race_name"), row.get("class"))
        row["surface"] = {"ダ": "ダート", "障": "障害"}.get(norm(row.get("surface")), norm(row.get("surface")))
        for key in ("distance", "n_field", "umaban", "ninki", "weight"):
            row[key] = finite_number(row.get(key), integer=True, positive=True)
        for key in ("last3f", "kinryo"):
            row[key] = finite_number(row.get(key), positive=True)
        row["weight_diff"] = finite_number(row.get("weight_diff"), integer=True)
        row["margin"] = finite_number(row.get("margin"))
        if row["surface"] == "障害":
            row.setdefault("obstacle_uphill_raw", row["last3f"])
            row["last3f"] = None
        out.append(row)
    out.sort(key=lambda row: (row.get("date") or "", row.get("race_id") or ""), reverse=True)
    return out
