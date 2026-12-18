"""単勝からの3着内見込みに、同人気帯での父別の差を控えめに反映する。

発売中・平地・全頭が確定した出馬表で呼ぶ。券種ごとの期待値計算には使わない。
産駒MD更新後は python3 -B scripts/md_top3.py build で固定資料を作り直す。
検証と更新手順は debug/2026-12-16/md-calibration-audit/REPORT.md 参照。
"""
import datetime
import hashlib
import json
import math
from pathlib import Path

import bets

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'data/models/md_top3.json'
VERSION = 'md-top3-2026-12-16-v1'
MIN_RUNS = 30
WEIGHT = 0.20
SHRINK = 100
GROUPS = ["1番人気", "2〜4番人気", "5〜9番人気", "10番人気以下"]


def _group(rank):
    return 0 if rank == 1 else 1 if rank <= 4 else 2 if rank <= 9 else 3


def _factor(cell, pooled):
    """同人気帯の全父平均に対する比から、差の20%だけを残す。"""
    if cell is None:
        return 1.0, None
    n, hits = cell
    if n < MIN_RUNS:
        return 1.0, n
    total, top = pooled
    return 1 + WEIGHT * n / (n + SHRINK) * ((hits / n) / (top / total) - 1), n


def _align(ps):
    """全頭に共通のロジット切片を足し、0〜1の範囲で合計を3に保つ。"""
    odds = [p / (1 - p) for p in ps]
    lo, hi = 0., max(1., 3 / ((len(ps) - 3) * min(odds)))
    for _ in range(62):
        mid = (lo + hi) / 2
        if math.fsum(mid * o / (1 + mid * o) for o in odds) < 3:
            lo = mid
        else:
            hi = mid
    return [mid * o / (1 + mid * o) for o in odds]


def _calibrated(prices, beta):
    """単勝逆数の正規化→通常のHarville→2024年11〜12月で学習した較正。"""
    inv = [1 / price for price in prices]
    total = math.fsum(inv)
    # bets.top3_probs の数値キーはこの関数内だけの連番。実際の馬番は用いない。
    raw = bets.top3_probs({i: w / total for i, w in enumerate(inv)}, lam=1., tau=1.)
    n = len(prices)
    shift = 0. if n <= 8 else beta[2] if n <= 12 else beta[3] if n <= 16 else beta[4]
    out = []
    for i in range(n):
        h = min(.9999, max(.0001, raw[f'{i:02}']))
        z = beta[0] + beta[1] * math.log(h / (1 - h)) + shift
        out.append(1 / (1 + math.exp(-z)))
    return out


def _probabilities(prices, factors, beta):
    ps = _calibrated(prices, beta)
    return _align(ps), _align([min(.999999, p*f) for p, f in zip(ps, factors)])


def _day(s):
    day = datetime.date.fromisoformat(s)
    if day.isoformat() != s:
        raise ValueError('開催日が YYYY-MM-DD 形式ではありません')
    return day


def _validate(d):
    if (d['version'] != VERSION or len(d['beta']) != 5
            or not all(type(b) in (int, float) and math.isfinite(b) for b in d['beta'])):
        raise ValueError('較正係数が不正です')
    if d['groups'] != GROUPS or d['columns'] != ['出走', '3着以内']:
        raise ValueError('集計の列または人気帯の順序が不正です')
    cutoff = _day(d['as_of'])
    if not _day(d['train_start']) <= _day(d['train_end']) <= cutoff or not d['sires']:
        raise ValueError('資料の期間が不正です')
    pooled = [[0, 0] for _ in range(4)]
    for item in d['sires'].values():
        if not _day(item['start']) <= _day(item['end']) <= cutoff or len(item['counts']) != 4:
            raise ValueError('父の期間または区分が不正です')
        for pair, (n, top) in zip(pooled, item['counts']):
            if type(n) is not int or type(top) is not int or not 0 <= top <= n:
                raise ValueError('出走数と3着内数が不整合です')
            pair[0] += n
            pair[1] += top
    if pooled != d['pooled'] or any(not 0 < top <= n for n, top in pooled):
        raise ValueError('全父の集計が一致しません')
    return cutoff


def estimate(runners, date):
    """出走馬ごとに基準、補正後の3着内確率、再配分前の父の係数と走数を返す。"""
    if not isinstance(runners, (list, tuple)) or not 5 <= len(runners) <= 18:
        return {}
    try:
        model = json.loads(MODEL.read_text(encoding='utf-8'))
        if _day(date) <= _validate(model):
            return {}
        keys, prices, ranks, factors, counts = [], [], [], [], []
        for horse in runners:
            key, price, rank = horse['key'], horse['odds'], horse['win_ninki']
            if (horse.get('runner_status', 'entered') != 'entered' or
                    not isinstance(key, str) or not key.strip() or key in keys or
                    type(price) not in (int, float) or not math.isfinite(price) or price < 1 or
                    type(rank) is not int or not 1 <= rank <= len(runners) or rank in ranks):
                return {}
            sire = (horse.get('sire_book') or {}).get('name')
            item = model['sires'].get(sire)
            group = _group(rank)
            factor, runs = _factor(item['counts'][group] if item else None, model['pooled'][group])
            keys.append(key)
            prices.append(price)
            ranks.append(rank)
            factors.append(factor)
            counts.append(runs)
        base, top3 = _probabilities(prices, factors, model['beta'])
    except (OSError, ValueError, TypeError, AttributeError, KeyError, IndexError, ArithmeticError):
        # 資料破損やオッズ欠損時に一部の馬だけで確率を作らない。
        return {}
    return {k: {'base': b, 'top3': t, 'factor': f, 'n': n}
            for k, b, t, f, n in zip(keys, base, top3, factors, counts)}


def build():
    """検算済みMDと同じ出走明細の集計から人気帯だけを取り出し、固定する。"""
    import md_joint
    check = md_joint.check()
    if check['mismatch'] or check['source_changed']:
        raise ValueError('産駒資料と明細の照合に失敗しました')
    path = ROOT / 'data/md_joint.json'
    source = path.read_bytes()
    md = json.loads(source)
    if md['groups'] != GROUPS or len(md['sires']) < 110:
        raise ValueError('人気帯の定義、または集計対象を確認してください')
    train = ROOT / 'debug/2026-12-16/md-top3-accuracy/out/market_check.json'
    sires = {}
    pooled = [[0, 0] for _ in range(4)]
    for name, record in sorted(md['sires'].items()):
        period = record['period']
        totals = md_joint.totals(record['cells'], 'group')
        counts = [[totals[g][0], totals[g][2]] if g in totals else [0, 0] for g in md['groups']]
        if (not period['start'] <= record['first'] <= record['last'] <= period['end']
                or sum(n for n, _ in counts) != period['starts']):
            raise ValueError('期間または出走数が一致しません ' + name)
        sires[name] = dict(start=period['start'], end=period['end'], counts=counts,
                           source=record['source'], sha256=record['sha256'])
        for pair, (n, top) in zip(pooled, counts):
            pair[0] += n
            pair[1] += top
    d = dict(version=VERSION, train_start='2024-11-02', train_end='2024-12-31',
             training=str(train.relative_to(ROOT)), beta=json.loads(train.read_bytes())['beta'],
             as_of=max(s['end'] for s in sires.values()), source=str(path.relative_to(ROOT)),
             source_sha256=hashlib.sha256(source).hexdigest(), groups=md['groups'],
             columns=['出走', '3着以内'], pooled=pooled, sires=sires)
    _validate(d)
    temp = MODEL.with_suffix('.json.tmp')
    temp.write_text(json.dumps(d, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    temp.replace(MODEL)
    return d


if __name__ == '__main__':
    import sys
    if sys.argv[1:] != ['build']:
        sys.exit('python3 -B scripts/md_top3.py build')
    d = build()
    print(d['version'], d['as_of'], len(d['sires']), d['pooled'])
