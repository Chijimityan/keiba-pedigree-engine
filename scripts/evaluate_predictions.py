#!/usr/bin/env python3
"""発走前に保存した印だけを答え合わせする。印・配点の再計算や変更はしない。

python3 scripts/evaluate_predictions.py --date 20260912 [--refresh | --offline]
JSONを標準出力へ返す。結果HTML以外は書き込まない。
"""
import argparse
import collections
import datetime
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import sys
import unicodedata

import fetch_result
import pnl
import prediction
from lock_predictions import JST, post_datetime
from race_fields import finite_number, result_status

BASE = Path(__file__).resolve().parents[1]


def timestamp(value):
    parsed = datetime.datetime.fromisoformat(value)
    return parsed.replace(tzinfo=JST) if parsed.tzinfo is None else parsed.astimezone(JST)


# 答え合わせ用の軽い写し（2026-11-09）。保存した予想は1ファイル最大約40MB（各レースの分析結果を丸ごと持つ）で、
# 答え合わせのたびに全部（99ファイル・1.5GB）を読み直して約24秒かかっていた。答え合わせが使うのは
# レースの見出しと馬ごとの印・保存時のオッズだけなので、その部分だけを data/cache/locked_digest/ に控える。
# 保存ファイルは書き換えない記録なので、大きさと更新時刻が同じあいだは写しを使う（違えば作り直す）。
DIGEST_DIR = BASE / 'data' / 'cache' / 'locked_digest'
DIGEST_TOP_KEYS = ('schema_version', 'date', 'locked_at', 'model_files')
DIGEST_RACE_KEYS = ('race_id', 'kaisai', 'R', 'race_name', 'post_time', 'post_at', 'locked_at', 'prediction', 'horses',
                    'trial', 'shinba', 'sources', 'odds_at', 'odds_time')


def load_snapshot(path, slim=False, *, cache_write=True):
    """保存した予想を読む。slim=True は答え合わせ用の軽い写し（分析結果・入力を含まない）。"""
    path = Path(path)
    if not slim:
        return json.loads(path.read_text())
    st = path.stat()
    stamp = [st.st_size, st.st_mtime_ns]
    cache = DIGEST_DIR / path.name
    try:
        cached = json.loads(cache.read_text())
        if cached.get('_source') == stamp:
            return cached
    except (OSError, ValueError):
        pass
    data = json.loads(path.read_text())
    # 無いキーは写さない（元のファイルで KeyError になるものは写しでも同じく KeyError にする）
    digest = {k: data[k] for k in DIGEST_TOP_KEYS if k in data}
    digest['races'] = [{k: r[k] for k in DIGEST_RACE_KEYS if k in r} for r in data.get('races', [])]
    digest['_source'] = stamp
    if not cache_write:
        return digest
    try:
        DIGEST_DIR.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name('.%s.%d.tmp' % (path.name, os.getpid()))
        tmp.write_text(json.dumps(digest, ensure_ascii=False))
        os.replace(tmp, cache)
    except OSError:
        pass                       # 写しを置けなくても答え合わせはできる
    return digest


def select_snapshots(paths, date=None, slim=False):
    """結果を読む前に、各レース・モデル版の発走前最終保存を選ぶ。

    slim=True は答え合わせ用（レースの見出しと馬の印・保存時オッズだけを持つ軽い写しを使う）。
    学習（train_prediction）など分析結果そのものを読むところは既定の slim=False のまま。
    """
    selected, rejected, _ = _select_snapshots(paths, date, slim)
    return selected, rejected


def scoreboard_snapshots(paths, version, probability_version):
    """主予想とMD馬券は締切が違う。同じ版の再保存をまとめる前に両方を選ぶ。"""
    return _select_snapshots(paths, None, True, (version, probability_version))


def _select_snapshots(paths, date, slim, md_versions=None):
    chosen, rejected, md_bets = {}, [], {}
    for path in sorted(paths):
        data = load_snapshot(path, slim)
        if date and data.get('date') != date:
            continue
        for race in data.get('races', []):
            rid = race['race_id']
            try:
                when = timestamp(race.get('locked_at') or data['locked_at'])
                post = post_datetime(data['date'], race.get('post_time'))
                if post is None or when >= post or not race.get('horses'):
                    raise ValueError('発走前の保存を確認できない')
            except (KeyError, ValueError, TypeError) as error:
                rejected.append({'file': str(path), 'race_id': rid, 'reason': str(error)})
                continue
            model = data.get('model_files')
            model_id = hashlib.sha256(json.dumps(model, sort_keys=True).encode()).hexdigest()[:16] if model else 'legacy-unknown'
            entry = {'race': race, 'locked_at': when.isoformat(), 'file': str(path),
                     'model_id': model_id,
                     'prediction': race.get('prediction'),
                     'timing_evidence': 'per_race_completion' if data.get('schema_version') == 2 else 'legacy_start_only'}
            key = (rid, model_id)
            if key not in chosen or when > timestamp(chosen[key]['locked_at']):
                chosen[key] = entry
            if (md_versions and when <= post - TICKET_CUTOFF
                    and (rid not in md_bets or when > timestamp(md_bets[rid]['locked_at']))
                    and _valid_md_bet(entry, post, *md_versions)):
                md_bets[rid] = entry
    # 旧呼び出しの1モデル時はrace_idのキーを維持。複数版は明示的に区別する。
    counts = collections.Counter(rid for rid, _ in chosen)
    return {(rid if counts[rid] == 1 else rid + '@' + model): entry
            for (rid, model), entry in chosen.items()}, rejected, md_bets


def _valid_md_bet(entry, post, version, probability_version):
    """結果を読まずに、馬ごとのMD記録と解析完了時刻だけで対象を決める。"""
    race = entry['race']
    try:
        if (not race.get('locked_at') or (race.get('post_at') and timestamp(race['post_at']) != post)
                or (entry['prediction'] or {}).get('method') != 'market-baseline-v1'
                or sum(h.get('mark') == '◎' for h in race['horses']) != 1
                or not race['horses'][0].get('md_forecast')):
            return False
        return _md_saved_kind(dict(entry, horses=race['horses']), version, probability_version) is not None
    except (ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError):
        return False


def final_per_race(selected):
    """版ごとの発走前最終保存から、レースごとに最も遅い保存1件だけを残す。

    資料の取り込みで保存し直すと版（model_id）が変わり、同じレースが版の数だけ残る。
    通算の表で全部数えると同じ結果を重ねて数えることになる（10/25は24レースが84件）。
    戻り値は (race_id → 保存, 数えなかった古い版の件数)。
    """
    latest = {}
    for entry in selected.values():
        rid = entry['race']['race_id']
        if rid not in latest or timestamp(entry['locked_at']) > timestamp(latest[rid]['locked_at']):
            latest[rid] = entry
    return latest, len(selected) - len(latest)


def name_key(name):
    return ''.join(unicodedata.normalize('NFKC', name or '').split())


def match_result(race, result):
    """馬ID優先。中止・失格は敗戦、取消・除外は不出走として照合する。"""
    if result.get('provisional') or result.get('race_id') != race['race_id']:
        raise ValueError('未確定または別レースの結果')
    actual = result.get('rows') or []
    horses = race.get('horses') or []
    if not horses or len(actual) != len(horses):
        raise ValueError('保存時の頭数と結果の頭数が不一致（取消・欠落を含む）')
    ids, numbers = {}, {}
    for r in actual:
        if not r.get('horse_id') or not r.get('umaban') or r['horse_id'] in ids or r['umaban'] in numbers:
            raise ValueError('結果の馬ID・馬番が欠落または重複')
        if result_status(r.get('chakujun')) == 'unknown':
            raise ValueError('結果の着順・出走状態を確認できない')
        ids[r['horse_id']], numbers[r['umaban']] = r, r
    seen, joined = set(), []
    for h in horses:
        r = ids.get(h['horse_id']) if h.get('horse_id') else numbers.get(h.get('umaban'))
        if r is None or name_key(h['name']) != name_key(r['name']) or r['horse_id'] in seen:
            raise ValueError('馬の同一性を確認できない')
        seen.add(r['horse_id'])
        status = result_status(r['chakujun'])
        finish = finite_number(r['chakujun'], integer=True, positive=True) if status == 'finished' else None
        joined.append(dict(h, horse_id=r['horse_id'], finish=finish,
                           result_status=status, result_label=r['chakujun'],
                           started=status != 'void', win=finish == 1,
                           top3=finish is not None and finish <= 3))
    if not any(h['win'] for h in joined):
        raise ValueError('勝ち馬が存在しない')
    return joined


def probability_summary(rows):
    """発走前保存の勝率だけを評価。結果オッズで補充・再正規化しない。"""
    skipped, methods, odds_statuses = collections.Counter(), collections.Counter(), collections.Counter()
    n, infinite, logloss, brier = 0, 0, 0.0, 0.0
    for row in rows:
        if row.get('timing_evidence') != 'per_race_completion':
            skipped['発走前の解析完了証拠がない'] += 1
            continue
        horses = row['horses']
        if any(h.get('runner_status') not in ('entered', 'cancelled', 'excluded') for h in horses):
            skipped['保存時の出走状態が不明'] += 1
            continue
        if any(h.get('result_status') == 'void' and h['runner_status'] == 'entered' for h in horses):
            skipped['保存後に取消・除外（再正規化しない）'] += 1
            continue
        started = [h for h in horses if h.get('result_status') != 'void']
        if not started or any(h['runner_status'] != 'entered' for h in started):
            skipped['保存時と結果の出走集合が不一致'] += 1
            continue
        if any(h.get('result_status') not in ('finished', 'dnf', 'disqualified') for h in started):
            skipped['結果の出走状態が不明'] += 1
            continue
        values = [h.get('p_win_at_lock') for h in started]
        if any(isinstance(p, bool) or not isinstance(p, (int, float))
               or not math.isfinite(p) or not 0 <= p <= 1 for p in values):
            skipped['保存勝率が欠測または有効範囲外'] += 1
            continue
        if abs(math.fsum(values) - 1) > 1e-9:
            skipped['保存勝率の総和が1ではない'] += 1
            continue
        winners = [i for i, h in enumerate(started) if h['finish'] == 1]
        if len(winners) != 1:
            skipped['単一勝者ではない（同着等）'] += 1
            continue
        winner = winners[0]
        n += 1
        probability = values[winner]
        if probability == 0:
            # 正当な確率0の破綻を隠さない。JSONにInfinityは書かない。
            infinite += 1
        else:
            logloss -= math.log(probability)
        brier += math.fsum((p - int(i == winner)) ** 2 for i, p in enumerate(values))
        metadata = row.get('prediction') or {}
        methods[metadata.get('method') or 'unknown'] += 1
        odds_statuses[metadata.get('odds_status') or 'unknown'] += 1
    return {'n_races': n, 'logloss': (logloss / n if n and not infinite else None),
            'brier': (brier / n if n else None), 'infinite_logloss_races': infinite,
            'brier_definition': '各レースのΣ(p_i-y_i)²をレース平均',
            'probability_source': '発走前保存のp_win_at_lock（結果オッズで補充しない）',
            'methods': dict(methods), 'odds_statuses': dict(odds_statuses), 'skipped': dict(skipped)}


def summarize(rows):
    marks = collections.defaultdict(lambda: {'n': 0, 'wins': 0, 'top3': 0})
    common = {'n_races': 0, 'ai': {'wins': 0, 'top3': 0}, 'market_favorite': {'wins': 0, 'top3': 0},
              'skipped': collections.Counter()}
    statuses = collections.Counter()
    for row in rows:
        hs = row['horses']
        for h in hs:
            statuses[h.get('result_status', 'finished')] += 1
            if h.get('result_status') == 'void':
                continue
            stats = marks[h.get('mark') or '印なし']
            stats['n'] += 1
            stats['wins'] += h['finish'] == 1
            stats['top3'] += h['finish'] is not None and h['finish'] <= 3
        top = [h for h in hs if h.get('mark') == '◎']
        # 保存時に既に不出走だった馬だけを候補集合から除く。
        # 結果を見た取消・除外は残し、当時の最人気をすり替えない。
        at_lock = [h for h in hs if h.get('runner_status') not in ('cancelled', 'excluded')]
        odds_ok = bool(at_lock) and all(isinstance(h.get('odds_at_lock'), (int, float))
                      and math.isfinite(h['odds_at_lock']) and h['odds_at_lock'] > 0 for h in at_lock)
        if len(top) != 1:
            common['skipped']['AIの◎が1頭ではない'] += 1
            continue
        if not odds_ok:
            common['skipped']['保存時の単勝オッズが不完全'] += 1
            continue
        # 不出走馬を見て次点に差し替えると、当時選んだ馬の検証でなくなる。
        favorite = min(at_lock, key=lambda h: (h['odds_at_lock'], int(h['umaban'])))
        if top[0].get('result_status') == 'void' or favorite.get('result_status') == 'void':
            common['skipped']['◎または保存時最人気が不出走'] += 1
            continue
        common['n_races'] += 1
        for key, h in (('ai', top[0]), ('market_favorite', favorite)):
            common[key]['wins'] += h['finish'] == 1
            common[key]['top3'] += h['finish'] is not None and h['finish'] <= 3
    for stats in marks.values():
        stats['win_rate'] = stats['wins'] / stats['n']
        stats['top3_rate'] = stats['top3'] / stats['n']
    common['skipped'] = dict(common['skipped'])
    return {'races': len(rows), 'marks': dict(marks), 'paired_top_pick': common,
            'runner_statuses': dict(statuses), 'void_horses': statuses['void'],
            'probability_metrics': probability_summary(rows),
            'reference_form': reference_summary(rows)}


def lock_probabilities(horses):
    """保存時の勝率（無ければ保存時の単勝オッズを正規化）。出走した全馬がそろわなければ None。"""
    started = [h for h in horses if h.get('result_status') != 'void']
    values = {h['umaban']: h.get('p_win_at_lock') for h in started}
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in values.values()):
        total = math.fsum(values.values())
        return {u: v / total for u, v in values.items()}
    odds = {h['umaban']: h.get('odds_at_lock') for h in started}
    if not odds or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0
                       for v in odds.values()):
        return None
    total = math.fsum(1 / v for v in odds.values())
    return {u: (1 / v) / total for u, v in odds.items()}


def market_adjusted(rows, mark_of):
    """印ごとに、3着内・勝利の実数を保存時の市場の見込み（較正済みHarville）と比べる。

    mark_of(h) が印の区分を返す。見込みは結果を見る前の保存時オッズだけから作る。
    z = (実数 − 見込み) / sqrt(Σp(1−p))。少数では偶然の幅が大きい。
    """
    import bets
    groups = collections.defaultdict(lambda: {'n': 0, 'top3': 0, 'top3_expected': 0.0, 'var3': 0.0,
                                              'wins': 0, 'wins_expected': 0.0, 'varw': 0.0})
    races, skipped = 0, collections.Counter()
    for row in rows:
        # probability_summary と同じく、保存後の取消・除外は割り直さずにレースごと外す。
        if any(h.get('runner_status') == 'entered' and h.get('result_status') == 'void' for h in row['horses']):
            skipped['保存後に取消・除外（再正規化しない）'] += 1
            continue
        probs = lock_probabilities(row['horses'])
        if not probs:
            skipped['保存時の勝率・オッズが不完全'] += 1
            continue
        races += 1
        top3 = bets.top3_probs(probs)          # all_probs(probs, {})['2'] と同じ値（2026-11-09 速くした）
        for h in row['horses']:
            if h.get('result_status') == 'void':
                continue
            p, q = probs[h['umaban']], top3['%02d' % int(h['umaban'])]
            g = groups[mark_of(h) or '印なし']
            g['n'] += 1
            g['top3'] += h['finish'] is not None and h['finish'] <= 3
            g['wins'] += h['finish'] == 1
            g['top3_expected'] += q
            g['var3'] += q * (1 - q)
            g['wins_expected'] += p
            g['varw'] += p * (1 - p)
    out = {}
    for key, g in groups.items():
        out[key] = {'n': g['n'], 'top3': g['top3'], 'top3_expected': round(g['top3_expected'], 2),
                    'top3_z': round((g['top3'] - g['top3_expected']) / math.sqrt(g['var3']), 2) if g['var3'] else None,
                    'wins': g['wins'], 'wins_expected': round(g['wins_expected'], 2),
                    'wins_z': round((g['wins'] - g['wins_expected']) / math.sqrt(g['varw']), 2) if g['varw'] else None}
    return {'races': races, 'skipped': dict(skipped), 'groups': out}


def reference_summary(rows):
    """保存時の参考評価（成績7割・血統3割）の印を、同じレースの主予想◎と比べる。

    印・点数は保存されたものをそのまま使い、再計算しない。参考評価を持たない旧保存は数えない。
    """
    marks = collections.defaultdict(lambda: {'n': 0, 'wins': 0, 'top3': 0})
    paired = {'n_races': 0, 'reference': {'wins': 0, 'top3': 0}, 'main': {'wins': 0, 'top3': 0},
              'same_horse': 0, 'skipped': collections.Counter()}
    for row in rows:
        hs = row['horses']
        if not any(h.get('reference_form') for h in hs):
            paired['skipped']['参考評価の保存なし（旧保存）'] += 1
            continue
        for h in hs:
            if h.get('result_status') == 'void':
                continue
            stats = marks[(h.get('reference_form') or {}).get('mark') or '印なし']
            stats['n'] += 1
            stats['wins'] += h['finish'] == 1
            stats['top3'] += h['finish'] is not None and h['finish'] <= 3
        ref = [h for h in hs if (h.get('reference_form') or {}).get('mark') == '◎']
        main = [h for h in hs if h.get('mark') == '◎']
        if len(ref) != 1 or len(main) != 1:
            paired['skipped']['参考評価または主予想の◎が1頭ではない'] += 1
            continue
        if ref[0].get('result_status') == 'void' or main[0].get('result_status') == 'void':
            paired['skipped']['◎が不出走'] += 1
            continue
        paired['n_races'] += 1
        paired['same_horse'] += ref[0]['horse_id'] == main[0]['horse_id']
        for key, h in (('reference', ref[0]), ('main', main[0])):
            paired[key]['wins'] += h['finish'] == 1
            paired[key]['top3'] += h['finish'] is not None and h['finish'] <= 3
    for stats in marks.values():
        stats['win_rate'] = stats['wins'] / stats['n']
        stats['top3_rate'] = stats['top3'] / stats['n']
    paired['skipped'] = dict(paired['skipped'])
    return {'marks': dict(marks), 'paired_top_pick': paired,
            'note': '参考評価は保存時の印。主予想は市場基準（10/3以降）。少数レースの比較で、優劣の証明ではない。'}


def md_distance_summary(rows, version):
    """同一の発走前保存にある現行・試算の3着内率をレース単位で比較する。"""
    scores = []
    ref_wins = trial_wins = paired = 0
    for row in rows:
        entered = [h for h in row["horses"] if h.get("runner_status", "entered") == "entered"]
        if not entered or any(h.get("result_status") == "void" for h in entered):
            continue
        current = [h.get("reference_form") or {} for h in entered]
        trial = [h.get("md_distance_trial") or {} for h in entered]
        if any(h.get("version") != version for h in trial):
            continue
        probs = [[finite_number(h.get("p_top3")) for h in m] for m in (current, trial)]
        if any(p is None or not 0 <= p <= 1 for group in probs for p in group):
            continue
        scores.append([math.fsum((p - h["top3"]) ** 2 for p, h in zip(group, entered)) / len(entered)
                       for group in probs])
        a, b = ([h for h, item in zip(entered, m) if item.get("mark") == "◎"] for m in (current, trial))
        if len(a) == len(b) == 1:
            paired += 1
            ref_wins += a[0]["win"]
            trial_wins += b[0]["win"]
    return {"n_races": len(scores), "paired": paired, "current_wins": ref_wins, "trial_wins": trial_wins,
            "current_brier": math.fsum(x[0] for x in scores) / len(scores) if scores else None,
            "trial_brier": math.fsum(x[1] for x in scores) / len(scores) if scores else None}


TICKET_CUTOFF = datetime.timedelta(minutes=2)
# 一致時の見送り・馬連への変更は12/12までの結果を見て選んだ。以後の開催だけでも検証する。
TICKET_VALIDATION_START = '2026-12-13'


def _md_saved_kind(row, version, probability_version):
    """発走前記録だけで検査できる項目。締切による選択と結果照合の両方で使う。"""
    import strategy_snapshot
    hs = row['horses']
    pred = row.get('prediction') or {}
    if (row.get('timing_evidence') != 'per_race_completion' or not pred.get('ready')
            or pred.get('provisional') or pred.get('odds_status') != 'middle'):
        raise ValueError('発走前の発売中の記録なし')
    if not 5 <= len(hs) <= 18 or any(h.get('runner_status') != 'entered' for h in hs):
        raise ValueError('出走状態不明・取消・除外')
    saved = [h.get('md_forecast') or {} for h in hs]
    if any(m.get('version') != version or m.get('probability_version') != probability_version for m in saved):
        raise ValueError('評価の欠落または版の混在')
    for k in ('key', 'horse_id', 'umaban'):
        ids = [h.get(k) for h in hs]
        if (not all(ids) or len(set(map(str, ids))) != len(hs)
                or any(m.get(k) != h[k] for m, h in zip(saved, hs))):
            raise ValueError('馬の識別情報の不一致')
    if len({(m['at'], m['valid_until'], m['ticket']) for m in saved}) != 1:
        raise ValueError('保存時刻・券種の不一致')
    when, at, end = map(strategy_snapshot._time, (row['locked_at'], saved[0]['at'], saved[0]['valid_until']))
    if not at <= when < end or (end - at).total_seconds() > strategy_snapshot.MAX_ODDS_AGE_SECONDS:
        raise ValueError('保存時点で対象外のオッズ')
    for name in ('base', 'top3'):
        ps = [m.get(name) for m in saved]
        if any(type(p) not in (int, float) or not 0 <= p <= 1 for p in ps) or abs(math.fsum(ps) - 3) > 1e-9:
            raise ValueError('保存確率の欠落または不整合')
    if (any(type(m.get('rank')) is not int for m in saved)
            or sorted(m['rank'] for m in saved) != list(range(1, len(hs) + 1))):
        raise ValueError('保存順位の不整合')
    kind = saved[0]['ticket']
    if (kind not in (None, '馬単', '馬連', 'ワイド')
            or any(m.get('mark', '') != ('◎○▲'[m['rank']-1:m['rank']] if kind else '') for m in saved)):
        raise ValueError('保存した印と順位・券種が不一致')
    return kind


def _md_forward_field(row, version, probability_version):
    """保存した確率を馬ごとに照合。後から欠測値を埋めたり、馬を除いて正規化したりしない。"""
    kind = _md_saved_kind(row, version, probability_version)
    hs = row['horses']
    if any(h.get('result_status') not in ('finished', 'dnf', 'disqualified') for h in hs):
        raise ValueError('出走状態不明・取消・除外')
    places = sorted(h['finish'] for h in hs if h.get('result_status') == 'finished')
    if (len(places) < 3 or any(places.index(v) + 1 != v for v in places[:3])
            or any((h['result_status'] == 'finished') != (type(h['finish']) is int)
                   or h['win'] != (h['finish'] == 1) or h['top3'] != (h['finish'] in (1, 2, 3)) for h in hs)):
        raise ValueError('確定着順の不整合')
    return kind, sorted(hs, key=lambda h: h['md_forecast']['rank'])


def _md_forward_return(row, kind, ordered, actual):
    """◎→○・▲を各100円。JRAの確定着順と該当券種の的中組・金額を全て照合する。"""
    if (row.get('md_cutoff_valid') is False or not actual
            or actual.get('race_id') != row['race_id'] or actual.get('date') != row['date']):
        return None
    start = post_datetime(row['date'].replace('-', ''), str(actual.get('start') or '').strip().zfill(5))
    if not start or timestamp(row['locked_at']) > start - TICKET_CUTOFF:
        return None
    result = pnl.jra_result(actual)
    if not result or result['void'] or actual.get('surface') == '障害':
        return None
    runners = actual['runners']
    saved = {str(h['umaban']): (h['horse_id'], h['result_status'], h['finish']) for h in ordered}
    if len(runners) != len(ordered) or {str(h['umaban']) for h in runners} != saved.keys():
        return None
    for h in runners:
        place = h.get('finish_raw') or h.get('finish')
        if saved[str(h['umaban'])] != (h['horse_id'], result_status(place), finite_number(place, integer=True, positive=True)):
            return None
    # 同着にも対応。ワイドは3着同着の2頭同士を除く。
    finish = {n: v[2] for n, v in saved.items() if v[2] in (1, 2, 3)}
    places = sorted(finish.values())[:3]
    ranks = set(itertools.combinations(places, 2)) if kind == 'ワイド' else {tuple(places[:2])}
    key = tuple if kind == '馬単' else frozenset
    expected = {key((a, b)) for a, b in itertools.permutations(finish, 2) if (finish[a], finish[b]) in ranks}
    paid = result['payout'].get(kind) or []
    if (not paid or len(paid) != len(expected) or {key(nums) for nums, _ in paid} != expected
            or any(len(nums) != 2 or type(yen) is not int or yen <= 0 for nums, yen in paid)):
        return None
    head, b, c = [str(h['umaban']) for h in ordered[:3]]
    return sum(pnl.judge(kind, (head, n), 1, result)['payout'] for n in (b, c))


def _previous_ticket(horses):
    """保存に両方式がある時だけ比較。未記録のレースに過去の予想を補わない。"""
    ranks = [h['md_forecast'].get('previous_rank') for h in horses]
    kind = horses[0]['md_forecast'].get('previous_ticket')
    if (kind not in ('馬単', '馬連', 'ワイド')
            or any(h['md_forecast'].get('previous_ticket') != kind for h in horses)
            or any(type(rank) is not int for rank in ranks)
            or sorted(ranks) != list(range(1,len(horses)+1))):
        return None
    return kind, sorted(horses, key=lambda h:h['md_forecast']['previous_rank'])


def _partner_order(horses, day):
    """保存済みのGⅠ相手比較だけを使用。元の軸・券種は共通で、変更は相手に限る。"""
    import md_market_trial as mt
    main = horses[0]['md_forecast']
    if main['version'] != mt.VERSION or main['probability_version'] != mt.PROBABILITY_VERSION:
        return None
    checks = [h['md_forecast'].get('partner_check') for h in horses]
    if not all(isinstance(c, dict) and c.get('version') == mt.PARTNER_VERSION
               and c.get('ticket') == main['ticket'] and type(c.get('rank')) is int for c in checks):
        return None
    try:
        date = datetime.date.fromisoformat(day)
        through = datetime.date.fromisoformat(checks[0]['through'])
    except (KeyError, TypeError, ValueError):
        return None
    if (through >= date or through.year != date.year - 1
            or any(c.get('through') != through.isoformat() for c in checks)
            or checks[0]['rank'] != 1 or checks[1]['rank'] != 2
            or sorted(c['rank'] for c in checks) != list(range(1, len(horses) + 1))):
        return None
    ordered = sorted(horses, key=lambda h: h['md_forecast']['partner_check']['rank'])
    # 3位への繰り上げ以外の変更を認めない。過去の着順から新しい順位は作らない。
    candidate = ordered[2]
    if candidate is not horses[2]:
        alt = candidate['md_forecast']
        if (horses[2]['md_forecast'].get('fails') != []
                or alt['partner_check'].get('previous_g1_top3') is not True
                or not isinstance(alt.get('fails'), list) or len(alt['fails']) != 1):
            return None
    if ordered[3:] != [h for h in horses[2:] if h is not candidate]:
        return None
    return ordered


def _spread_return(ordered, kind, actual):
    """相手比較と同じ順で保存した全頭の口数を照合。券種の全払戻は _md_forward_return で検証済み。"""
    import g1_spread
    checks = [h['md_forecast'].get('spread_check') for h in ordered]
    if not all(isinstance(c, dict) and c.get('version') == g1_spread.VERSION and c.get('ticket') == kind
               and type(c.get('rank')) is int and c['rank'] == rank and type(c.get('width')) is int
               and type(c.get('units')) is int for rank, c in enumerate(checks, 1)):
        return None
    width = checks[0]['width']
    if width not in (4, 5, 6) or width >= len(ordered) or any(c['width'] != width for c in checks):
        return None
    units = [c['units'] for c in checks]
    if (units != [0, *g1_spread.allocations(width)] + [0] * (len(ordered) - width - 1)
            or sum(units) * 100 != pnl.G1_RACE_YEN):
        return None
    result = pnl.jra_result(actual)
    head = str(ordered[0]['umaban'])
    total = 0
    for h, count in zip(ordered, units):
        if count:
            paid = pnl.judge(kind, (head, str(h['umaban'])), count, result)
            if paid['status'] not in ('hit', 'miss'):
                return None
            total += paid['payout']
    return total


def _pair_trial_return(row, ordered, kind, actual, spread_pay, main_100):
    """標準の相手5頭と、発走前に同時に指定した相手同士の馬連だけを比較する。"""
    import g1_review
    check = ordered[0]['md_forecast']['spread_check']
    plan = check.get('pair_trial')
    if (check['width'] != 5 or not isinstance(plan, dict)
            or plan != g1_review.pair_trial([h['key'] for h in ordered], kind)
            or type(plan['pair_units']) is not int or any(type(x) is not int for x in plan['units'])):
        return None
    # 標準の券種が馬単・ワイドなら、馬連も独立に公式の全的中組・払戻額を確認する。
    if kind != '馬連' and _md_forward_return(row, '馬連', ordered, actual) is None:
        return None
    pair = tuple(str(h['umaban']) for h in ordered[1:3])
    extra = pnl.judge('馬連', pair, plan['pair_units'], pnl.jra_result(actual))
    if extra['status'] not in ('hit', 'miss'):
        return None
    # 標準配分の本線2組から各20口を引く。ワイドが両方当たれば両方を減額。
    removed = ordered[1]['md_forecast']['spread_check']['units'] - plan['units'][0]
    return spread_pay - removed * main_100 + extra['payout']


def _axis_comparison(ordered, kind):
    """発走前に各方式の軸が記録された同一母集団で、何頭1着になったかを数える。"""
    import g1_review
    info = ordered[0]['md_forecast'].get('axis_check')
    bykey = {h['key']: h for h in ordered}
    names = ('axis', 'favorite', 'trend', 'sire')
    if (not isinstance(info, dict) or info.get('version') != g1_review.VERSION
            or info.get('ticket') != kind or info.get('axis') != ordered[0]['key']
            or any(not isinstance(info.get(k), str) or info[k] not in bykey for k in names)
            or bykey[info['favorite']].get('win_ninki') != 1
            or info.get('axis_pop') != ordered[0].get('win_ninki')):
        return None
    return {name: int(bykey[info[name]]['win']) for name in names}


def _spread_summary(samples):
    """同じ発走前の記録を発走時刻順に比較する。払戻が購入額と同額なら黒字・赤字とも数えない。"""
    rows = sorted(samples, key=lambda x: x[:3])
    out = dict(n_races=len(rows))
    for index, label in ((3, 'before'), (4, 'after')):
        balance = peak = draw = hits = plus = small = 0
        for row in rows:
            paid = row[index]
            hits += paid > 0
            plus += paid > pnl.G1_RACE_YEN
            small += 0 < paid < pnl.G1_RACE_YEN
            balance += paid - pnl.G1_RACE_YEN
            peak = max(peak, balance)
            draw = max(draw, peak - balance)
        out.update({label + '_hits': hits, label + '_plus': plus, label + '_small': small,
                    label + '_net': balance, label + '_draw': draw})
    return out


def _course_pair(row, horses, actual, payout, *, baseline=False):
    """同じ発走前記録のGⅠ同士。発表時と結果の馬場が異なっても予測は差し替えない。"""
    import md_course
    import md_market_trial
    current = horses[0]['md_forecast']['version'] == md_market_trial.VERSION
    if baseline and not current:
        return None
    field = 'course_baseline' if baseline else 'course_check'
    version = md_market_trial.PRIOR_VERSION if baseline else md_course.VERSION
    checks = [h['md_forecast'].get(field) for h in horses]
    if not all(isinstance(c,dict) and c.get('version') == version for c in checks):
        return None
    try:
        first = checks[0]
        going, through, ticket = first['going'], first['through'], first['ticket']
        # v3の未発表時は本体がすでに馬場不問。同じ予測を別方式として数えない。
        if current and (going is None) != baseline:
            return None
        if (going not in (*md_course.GOING, None) or ticket not in ('馬単','馬連','ワイド')
                or datetime.date.fromisoformat(through) >= datetime.date.fromisoformat(row['date'])
                or any((c['going'],c['through'],c['ticket']) != (going,through,ticket)
                       or type(c['matched']) is not int or c['matched'] < 0 or type(c['rank']) is not int
                       or type(c['top3']) not in (int,float) or not 0 <= c['top3'] <= 1 for c in checks)
                or abs(math.fsum(c['top3'] for c in checks)-3) > 1e-9
                or sorted(c['rank'] for c in checks) != list(range(1,len(horses)+1))):
            return None
        ordered = sorted(horses, key=lambda h:h['md_forecast'][field]['rank'])
        paid = _md_forward_return(row,ticket,ordered,actual)
        if paid is None:
            return None
        main = math.fsum((h['md_forecast']['top3'] - int(h['top3']))**2 for h in horses)
        other = math.fsum((c['top3'] - int(h['top3']))**2 for c,h in zip(checks,horses))
        changed = (ticket != horses[0]['md_forecast']['ticket'] or ordered[0]['key'] != horses[0]['key']
                   or {x['key'] for x in ordered[1:3]} != {x['key'] for x in horses[1:3]})
        # 旧方式を比較元、採用方式を比較先に固定。発表馬場だけを使う別試算とは分ける。
        return dict(group='pooled' if baseline else 'official' if going else 'all', n=len(horses),
                    eligible=sum(c['matched']>=md_course.MIN_MATCH for c in checks),
                    base=other if baseline else main, trial=main if baseline else other,
                    before=paid if baseline else payout, after=payout if baseline else paid, changed=changed)
    except (ValueError, TypeError, KeyError, ArithmeticError, AttributeError):
        return None


def _pace_score(row, horses):
    import race_flow
    import g1_signal
    pair = horses[0]['md_forecast'].get('pace_check')
    if not g1_signal.valid_pace(pair, row.get('date')):
        return None
    actual = race_flow.result_pace(row['race_id'])
    if not actual:
        return None
    return {k: sum((p - int(s == actual))**2 for s,p in pair[k].items()) for k in ('base','pace')}


def md_forecast_summary(rows, version, probability_version):
    """発走前の最終保存と結果を結合した行から、同じ出走馬の予測誤差・同じ重賞の◎を比較する。"""
    errors = {'base': [], 'top3': []}
    pair = {'n_races': 0, 'reference': {'wins': 0, 'top3': 0}, 'main': {'wins': 0, 'top3': 0}, 'same_horse': 0}
    skipped, days, returns = collections.Counter(), {}, []
    g1_returns, flow_scores, prior_pairs = [], [], []
    import g1_review
    import g1_signal
    import grade_filter
    import g1_dual
    dual_pairs, fifth_pairs, combined_pairs = [], [], []
    filtered = []
    signals = []
    partner_pairs, spread_pairs = [], []
    cover_by_kind = collections.defaultdict(list)
    reasons = dict.fromkeys(g1_review.REASONS, 0)
    axes = dict(n_races=0, axis=0, favorite=0, trend=0, sire=0)
    course_pairs = collections.defaultdict(list)
    n = 0
    for row in rows:
        if not any(isinstance(h.get('md_forecast'), dict) and h['md_forecast'].get('version') == version
                   for h in row['horses']):
            continue  # 旧版に後から予想を付けない
        try:
            kind, hs = _md_forward_field(row, version, probability_version)
        except (ValueError, KeyError, TypeError, AttributeError, OverflowError) as e:
            skipped[str(e) if isinstance(e, ValueError) else '保存項目の欠落・形式不正'] += 1
            continue
        n += 1
        for k in errors:
            errors[k].extend((h['md_forecast'][k] - int(h['top3'])) ** 2 for h in hs)
        flow = _pace_score(row, hs)
        if flow is not None:
            flow_scores.append(flow)
        if not kind:
            continue
        main = [h for h in hs if h.get('mark') == '◎']
        if len(main) != 1:
            skipped['主予想の◎が不明'] += 1
            continue
        pair['n_races'] += 1
        pair['same_horse'] += int(main[0]['horse_id'] == hs[0]['horse_id'])
        for name, horse in [('main', main[0]), ('reference', hs[0])]:
            pair[name]['wins'] += int(horse['win'])
            pair[name]['top3'] += int(horse['top3'])
        try:
            date = row['date']
            if date not in days:
                days[date] = jra_day(date)
            actual = days[date].get(row['race_id'])
            payout = _md_forward_return(row, kind, hs, actual)
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError):
            payout = None
        if payout is not None:
            returns.append(payout)
            check = grade_filter.measure(date,actual.get("grade"),hs)
            if check is not None:
                filtered.append(check)
            if pnl.g1_race_budget(row['race_id'], actual):
                units = pnl.G1_RACE_YEN // 200
                g1_returns.append(payout * units)
                alternate = _partner_order(hs, date)
                if alternate:
                    trial_pay = _md_forward_return(row, kind, alternate, actual)
                    if trial_pay is not None:
                        changed = {h['key'] for h in hs[1:3]} != {h['key'] for h in alternate[1:3]}
                        partner_pairs.append((payout * units, trial_pay * units, changed))
                        spread_pay = _spread_return(alternate, kind, actual)
                        if spread_pay is not None:
                            signal = g1_signal.measure(date, hs)
                            if signal is not None:
                                signals.append(signal)
                            start = str(actual['start']).strip().zfill(5)
                            spread_pairs.append((date, start, row['race_id'], trial_pay * units, spread_pay))
                            reasons[g1_review.outcome(kind, alternate[0]['finish'], spread_pay)] += 1
                            controls = _axis_comparison(alternate, kind)
                            if controls is not None:
                                axes['n_races'] += 1
                                for label, value in controls.items():
                                    axes[label] += value
                            # 第2軸は馬連。保存日・全頭・全的中組の一致を両券種とも確認する。
                            if (alternate[0]['md_forecast']['spread_check'].get('dual_trial')
                                    and (kind == '馬連' or _md_forward_return(row, '馬連', alternate, actual) is not None)):
                                check = g1_dual.settle(alternate, kind, pnl.jra_result(actual))
                                if check is not None:
                                    base = (date, start, row['race_id'], spread_pay)
                                    dual_pairs.append((*base, check['dual']))
                                    if 'delta' in check:
                                        fifth_pairs.append((*base, spread_pay + check['delta']))
                                        combined_pairs.append((*base, check['dual'] + check['delta']))
                            extra_pay = _pair_trial_return(row, alternate, kind, actual, spread_pay, trial_pay)
                            if extra_pay is not None:
                                cover_by_kind[kind].append((date, start, row['race_id'], spread_pay, extra_pay))
                for baseline in (True,False):
                    course = _course_pair(row, hs, actual, payout, baseline=baseline)
                    if course:
                        course_pairs[course['group']].append(course)
                previous = _previous_ticket(hs)
                if previous:
                    old_kind, old_order = previous
                    old_pay = _md_forward_return(row, old_kind, old_order, actual)
                    if old_pay is not None:
                        def picks(hs):
                            return hs[0]['key'], frozenset(h['key'] for h in hs[1:3])
                        prior_pairs.append((old_pay*units, payout*units, picks(old_order) != picks(hs)))
    compared = dict(n_races=len(prior_pairs), changed=sum(changed for _,_,changed in prior_pairs),
                    before_net=sum(v-pnl.G1_RACE_YEN for v,_,_ in prior_pairs),
                    after_net=sum(v-pnl.G1_RACE_YEN for _,v,_ in prior_pairs))
    partner_effect = dict(n_races=len(partner_pairs), changed=sum(c for _,_,c in partner_pairs),
                          before_hits=sum(a > 0 for a,_,_ in partner_pairs),
                          after_hits=sum(b > 0 for _,b,_ in partner_pairs),
                          before_net=sum(a-pnl.G1_RACE_YEN for a,_,_ in partner_pairs),
                          after_net=sum(b-pnl.G1_RACE_YEN for _,b,_ in partner_pairs),
                          gained=sum(a == 0 < b for a,b,_ in partner_pairs),
                          lost=sum(b == 0 < a for a,b,_ in partner_pairs))
    flow_review = dict(n_races=len(flow_scores))
    if flow_scores:
        for name in ('base','pace'):
            flow_review[name] = math.fsum(s[name] for s in flow_scores)/len(flow_scores)
    course_review = {}
    for group, samples in course_pairs.items():
        size = sum(s['n'] for s in samples)
        course_review[group] = dict(n_races=len(samples), n_horses=size, eligible=sum(s['eligible'] for s in samples),
            base=math.fsum(s['base'] for s in samples)/size, trial=math.fsum(s['trial'] for s in samples)/size,
            net_change=sum(s['after']-s['before'] for s in samples)*(pnl.G1_RACE_YEN//200))
        if group == 'pooled':
            course_review[group].update(changed=sum(s['changed'] for s in samples),
                before_net=sum(s['before']-200 for s in samples)*(pnl.G1_RACE_YEN//200),
                after_net=sum(s['after']-200 for s in samples)*(pnl.G1_RACE_YEN//200))
    effect = course_review.pop('pooled',dict(n_races=0))
    g1_paid, g1_stake = sum(g1_returns), pnl.G1_RACE_YEN * len(g1_returns)
    g1_fixed = dict(n_races=len(g1_returns), hit_races=sum(v > 0 for v in g1_returns),
                    per_race=pnl.G1_RACE_YEN, stake=g1_stake, payout=g1_paid,
                    net=g1_paid-g1_stake, return_rate=g1_paid/g1_stake if g1_stake else None)
    stake, payout = 200 * len(returns), sum(returns)
    tickets = dict(n_races=len(returns), hit_races=sum(v > 0 for v in returns), stake=stake, payout=payout,
                   net=payout - stake, return_rate=payout / stake if stake else None, pending=pair['n_races'] - len(returns))
    count = len(errors['base'])
    return dict(version=version, probability_version=probability_version, n_races=n, n_horses=count,
                base_brier=math.fsum(errors['base']) / count if count else None,
                top3_brier=math.fsum(errors['top3']) / count if count else None,
                paired_top_pick=pair, tickets=tickets, g1_fixed=g1_fixed, skipped=dict(skipped),
                deduplication=compared, pace=flow_review, course=course_review, course_effect=effect,
                partner_effect=partner_effect, spread_effect=_spread_summary(spread_pairs),
                spread_outcomes=reasons, axis_controls=axes,
                dual_effect=_spread_summary(dual_pairs), fifth_effect=_spread_summary(fifth_pairs),
                combined_effect=_spread_summary(combined_pairs),
                signal_effect=g1_signal.summarize(signals),
                filter_effect=grade_filter.summarize(filtered),
                pair_trial_effect=_spread_summary(itertools.chain.from_iterable(cover_by_kind.values())),
                pair_trial_by_ticket={k: _spread_summary(v) for k,v in cover_by_kind.items()})


def _ticket_order(race):
    """発走前の出走馬だけで人気順・エンジン順を確定する。結果で相手を繰り上げない。"""
    meta = race.get('prediction') or {}
    if not meta.get('ready') or meta.get('provisional') or meta.get('odds_status') != 'middle':
        raise ValueError('発売中の単勝オッズなし')
    horses = race.get('horses') or []
    if any(h.get('runner_status') not in ('entered', 'cancelled', 'excluded') for h in horses):
        raise ValueError('出走状態不明')
    entered = [h for h in horses if prediction.active(h)]
    quotes = []
    for h in entered:
        form = h.get('reference_form') or {}
        if not str(form.get('version', '')).startswith('engine-v2-'):
            raise ValueError('血統エンジン第2版の保存なし')
        number = finite_number(h.get('umaban'), integer=True, positive=True)
        odds = finite_number(h.get('odds_at_lock'))
        pts = finite_number(form.get('pts'))
        if not number or not h.get('horse_id') or odds is None or odds < 1 or pts is None:
            raise ValueError('馬番・馬ID・オッズ・点数の欠落')
        quotes.append(dict(umaban=str(number), odds=odds, win_ninki=h.get('win_ninki'), pts=pts))
    if (len(quotes) < 3 or len({q['umaban'] for q in quotes}) != len(quotes)
            or len({h['horse_id'] for h in entered}) != len(entered)):
        raise ValueError('頭数不足または出走馬重複')
    if len({h['reference_form']['version'] for h in entered}) != 1:
        raise ValueError('同じレースに評価版が混在')
    market = [q['umaban'] for q in prediction.market_order(quotes)]
    engine = [q['umaban'] for q in sorted(quotes, key=lambda q: (-q['pts'], int(q['umaban'])))]
    return market, engine


def _ticket_locks(paths):
    """版をまたいで発走2分前までの最終有効記録を選び、後から結果と結合する。"""
    chosen, invalid = {}, collections.Counter()
    for path in sorted(paths, reverse=True):
        try:
            data = load_snapshot(path, slim=True, cache_write=False)
        except (OSError, ValueError, TypeError, AttributeError):
            invalid['保存ファイルを読めない'] += 1
            continue
        for race in data.get('races') or []:
            try:
                if data.get('schema_version') != 2 or not race.get('locked_at'):
                    raise ValueError('発走前の解析完了記録なし')
                rid = race['race_id']
                post = post_datetime(data['date'], race.get('post_time'))
                when = timestamp(race['locked_at'])
                if not post or not rid:
                    raise ValueError('レース・発走時刻不明')
                if race.get('post_at') and timestamp(race['post_at']) != post:
                    raise ValueError('発走時刻不一致')
                if when > post - TICKET_CUTOFF:
                    raise ValueError('発走2分前を過ぎた保存')
                fixed = Path(path).name.startswith('morning_')
                if rid in chosen and (when >= chosen[rid][0] if fixed else when <= chosen[rid][0]):
                    continue
                market, engine = _ticket_order(race)
                if fixed and (
                        type(race.get('shinba')) is not bool or
                        (race.get('odds_at') and timestamp(race['odds_at']) > when) or
                        race.get('trial') != ticket_plan(market, engine, race['shinba'])):
                    raise ValueError('朝の固定記録と選択条件が不一致')
            except ValueError as error:
                invalid[str(error)] += 1
                continue
            except (KeyError, TypeError, AttributeError):
                invalid['保存項目の欠落・形式不正'] += 1
                continue
            chosen[rid] = (when, post.date().isoformat(), race, market, engine)
    return chosen, dict(invalid)


def _ticket_result(race, actual):
    """外国馬などで公式馬名が短縮されるため、馬番と馬IDの両方で照合する。"""
    if actual.get('provisional') or actual.get('final') is False:
        raise ValueError('確定前の結果')
    if actual.get('surface') == '障害':
        raise ValueError('障害')
    runners = actual.get('runners') or []
    by_number = {str(h['umaban']): h['horse_id'] for h in runners}
    saved = {str(h['umaban']): h['horse_id'] for h in race['horses']}
    if (len(by_number) != len(runners) or len(saved) != len(race['horses']) or saved != by_number
            or not all(saved.values()) or len(set(saved.values())) != len(saved)):
        raise ValueError('馬ID・馬番・頭数の不一致')
    if any(result_status(h.get('finish_raw') or h.get('finish')) == 'unknown' for h in runners):
        raise ValueError('未確定の着順')
    result = pnl.jra_result(actual)
    if not result or any(not prediction.active(h) and str(h['umaban']) not in result['void']
                         for h in race['horses']):
        raise ValueError('払戻なし・出走状態不一致')
    for kind in ('馬単', '馬連'):
        lines = result['payout'].get(kind) or []
        if (not lines or len(lines) != len(actual['payout'][kind])
                or any(len(nums) != 2 or nums[0] == nums[1] or not set(nums) <= by_number.keys()
                       or result['void'].intersection(nums) or type(yen) is not int or yen <= 0
                       for nums, yen in lines)):
            raise ValueError('馬単・馬連の払戻不備')
    # 1着同着では馬単の両順が必要。2着同着で両券種から同じ組が欠けた場合も除く。
    finish = {str(h['umaban']): finite_number(h.get('finish_raw') or h.get('finish'), integer=True)
              for h in runners}
    first = [n for n, place in finish.items() if place == 1]
    second = first if len(first) > 1 else [n for n, place in finish.items() if place == 2]
    exacta = {(a, b) for a in first for b in second if a != b}
    quinella = {frozenset(pair) for pair in exacta}
    paid = result['payout']
    if (len(paid['馬単']) != len(exacta) or {nums for nums, _ in paid['馬単']} != exacta
            or len(paid['馬連']) != len(quinella) or {frozenset(nums) for nums, _ in paid['馬連']} != quinella):
        raise ValueError('着順と馬単・馬連の的中組が不一致')
    return result


def ticket_plan(market, engine, shinba):
    """購入候補だけを決定。発走後の情報で候補・順番を変えない。"""
    favorite, popular = market[0], market[1:3]
    picks = popular if shinba else [n for n in engine if n != favorite][:2]
    agree = not shinba and engine[0] == favorite
    mixed = [picks[0], next(n for n in popular if n != picks[0])]
    return dict(favorite=favorite, picks=picks, popular=popular, mixed=mixed, matched=agree)


def _triple_verified(kind, result, actual):
    """着順から同着の全通りを復元し、欠損がある券種だけ集計から外す。"""
    paid = result['payout'].get(kind) or []
    return (pnl.triple_verified(kind, paid, actual['runners'])
            and not any(result['void'].intersection(nums) for nums, _ in paid))


MD_DISTANCE_VERSION = 'md-distance-2026-11-21-v1'


def _md_partners(race, favorite, field='md_distance_trial', version=MD_DISTANCE_VERSION, point='pts'):
    trial = {}
    for h in race['horses']:
        if not prediction.active(h):
            continue
        candidate = h.get(field)
        if not isinstance(candidate, dict) or candidate.get('version') != version:
            return None
        pts = finite_number(candidate.get(point))
        if pts is None:
            return None
        trial[str(h['umaban'])] = pts
    return sorted((n for n in trial if n != favorite), key=lambda n: (-trial[n], int(n)))[:2]


def _ticket_row(entry, actual):
    when, date, race, market, engine = entry
    actual_start = post_datetime(date.replace('-', ''), str(actual.get('start') or '').strip().zfill(5))
    if actual_start and when > actual_start - TICKET_CUTOFF:
        raise ValueError('実発走の2分前を過ぎた保存')
    result = _ticket_result(race, actual)
    version = next(h['reference_form']['version'] for h in race['horses'] if prediction.active(h))
    name = race.get('race_name') or ''
    shinba = actual.get('class') == '新馬' or '新馬' in name or 'メイクデビュー' in name
    if 'trial' in race and race.get('shinba') != shinba:
        raise ValueError('朝の固定記録と新馬区分が不一致')
    plan = ticket_plan(market, engine, shinba)
    favorite, popular, picks = plan['favorite'], plan['popular'], plan['picks']
    agree, mixed = plan['matched'], plan['mixed']

    def settle(kind, combos):
        tickets = [pnl.judge(kind, combo, 1, result) for combo in combos]
        if any(t['status'] == 'pending' for t in tickets):
            raise ValueError('払戻確認待ち')
        refund = sum(t['stake'] for t in tickets if t['status'] == 'refund')
        payout = sum(t['payout'] for t in tickets if t['status'] == 'hit')
        return {'stake': len(tickets) * 100 - refund, 'refund': refund, 'payout': payout}

    def pair(kind, others):
        return settle(kind, [(n, favorite) for n in others])

    exacta = pair('馬単', picks)
    quinella = pair('馬連', picks)
    mixed_q = pair('馬連', mixed)
    trio = [favorite, *mixed]
    tri_ok = _triple_verified('三連単', result, actual)
    trio_ok = _triple_verified('三連複', result, actual)
    alt = None if shinba else _md_partners(race, favorite)
    plain = None if shinba else _md_partners(race, favorite, 'md_effect', version, 'plain_pts')
    sire = None if shinba else _md_partners(race, favorite, 'md_effect', version, 'sire_pts')
    # JRAの時刻は「9:50」など。並べ替えにだけ使い、発走前の予想選択には使わない。
    start = str(actual.get('start') or '').strip().zfill(5)
    if post_datetime(date.replace('-', ''), start) is None:
        start = race['post_time']
    return {'date': date, 'start': start, 'race_id': race['race_id'],
            'version': version, 'previous_day': when.date().isoformat() < date, 'matched': agree,
            'exacta': exacta, 'quinella': quinella, 'market_quinella': pair('馬連', popular),
            'md_changed': set(alt) != set(picks) if alt else None,
            'md_current': exacta if alt else None, 'md_distance': pair('馬単', alt) if alt else None,
            'plain': pair('馬単', plain) if plain and sire else None,
            'sire': pair('馬単', sire) if plain and sire else None,
            'sire_changed': set(plain) != set(sire) if plain and sire else None,
            'jockey_changed': set(sire) != set(picks) if plain and sire else None,
            'mixed_quinella': mixed_q, 'select_quinella': None if agree else mixed_q,
            'select_exacta': None if agree else pair('馬単', mixed),
            'triple_missing': [k for k, ok in [('三連複', trio_ok), ('三連単', tri_ok)] if not ok and not agree],
            'select_trio': settle('三連複', [trio]) if trio_ok and not agree else None,
            'select_trifecta': settle('三連単', [trio, [favorite, *reversed(mixed)]]) if tri_ok and not agree else None,
            'select_box': settle('三連単', itertools.permutations(trio)) if tri_ok and not agree else None,
            'skip_agree': None if agree else exacta, 'switch_agree': quinella if agree else exacta}


def _ticket_stats(rows, key):
    """発走順に1Rずつ精算。全額返還・見送りは参加日にも連続不的中にも含めない。"""
    daily = collections.Counter()
    races = hits = stake = refund = payout = maximum = 0
    peak = drawdown = streak = longest = 0
    for row in rows:
        bet = row[key]
        if bet is None:
            continue
        refund += bet['refund']
        if not bet['stake']:
            continue
        races += 1
        stake += bet['stake']
        payout += bet['payout']
        maximum = max(maximum, bet['payout'])
        daily[row['date']] += bet['payout'] - bet['stake']
        balance = payout - stake
        peak = max(peak, balance)
        drawdown = max(drawdown, peak - balance)
        if bet['payout'] > 0:
            hits += 1
            streak = 0
        else:
            streak += 1
            longest = max(longest, streak)
    return {'races': races, 'hits': hits, 'stake': stake, 'refund': refund, 'payout': payout,
            'roi': round(100 * payout / stake, 1) if stake else None, 'max_payout': maximum,
            'roi_without_max': round(100 * (payout - maximum) / stake, 1) if stake else None,
            'days': len(daily), 'losing_days': sum(net < 0 for net in daily.values()),
            'max_losing_streak': longest, 'max_drawdown': drawdown}


def _ticket_period(rows):
    """収支0円からの累積損益の最高値とその後の底を比較。同時発走はレースID昇順に1Rずつ精算。"""
    rows = sorted(rows, key=lambda r: (r['date'], r['start'], r['race_id']))
    dates = sorted({r['date'] for r in rows})
    keys = ('exacta', 'quinella', 'market_quinella', 'skip_agree', 'switch_agree',
            'mixed_quinella', 'select_quinella', 'select_exacta', 'select_trio', 'select_trifecta', 'select_box')
    strategies = {key: _ticket_stats(rows, key) for key in keys}
    avoided = [row for row in rows if row['matched']]
    md = [r for r in rows if r['md_changed'] is not None]
    effects = [r for r in rows if r['sire_changed'] is not None]
    return {'start': dates[0] if dates else None, 'end': dates[-1] if dates else None,
            'avoided': {key: _ticket_stats(avoided, key) for key in ('exacta', 'mixed_quinella')},
            'triple_missing': dict(collections.Counter(k for r in rows for k in r['triple_missing'])),
            'md': {'paired': len(md), 'changed': sum(r['md_changed'] for r in md),
                   'current': _ticket_stats(md, 'md_current'), 'distance': _ticket_stats(md, 'md_distance')},
            'effects': {'paired': len(effects), 'sire_changed': sum(r['sire_changed'] for r in effects),
                        'jockey_changed': sum(r['jockey_changed'] for r in effects),
                        **{k: _ticket_stats(effects, k) for k in ('plain', 'sire', 'exacta')}},
            'days': len(dates), 'races': len(rows), 'matched': sum(r['matched'] for r in rows),
            'previous_day': sum(r['previous_day'] for r in rows), 'strategies': strategies}


def jra_day(date, root=None):
    import jra_progress
    return jra_progress.read_day(date, root or BASE / 'data' / 'jra')


def match_jra(race, actual):
    """JRAの着順だけを照合する。確定単勝人気やオッズで保存を補わない。"""
    if actual.get('provisional') or actual.get('final') is False or not (actual.get('payout') or {}).get('単勝'):
        raise ValueError('公式結果の確定を確認できない')
    rows = [{'horse_id': h.get('horse_id'), 'umaban': str(h.get('umaban') or ''),
             'name': h.get('name'), 'chakujun': h.get('finish_raw') or h.get('finish')}
            for h in actual.get('runners') or []]
    by_id = {x.get('horse_id'): x.get('umaban') for x in race['horses']}
    if any(not row['horse_id'] or str(by_id.get(row['horse_id'])) != row['umaban'] for row in rows):
        raise ValueError('公式結果の馬ID・馬番が不一致')
    return match_result(race, {'race_id': actual['race_id'], 'rows': rows})


def ticket_returns(paths=None, *, result_dir=None, locks=None):
    """血統エンジン第2版の保存から1点100円で試算。返還分を購入額から引く。

    保存時の人気・点数を用い、JRA公式の払戻で同着も精算する。最新開催日を除く集計も返す。
    """
    if paths is None:
        paths = (BASE / 'ledger' / 'locked').glob('*.json')
    chosen, invalid = locks if locks is not None else _ticket_locks(paths)
    root = Path(result_dir) if result_dir is not None else BASE / 'data' / 'jra'
    days, skipped, rows = {}, collections.Counter(), []
    for rid, entry in chosen.items():
        date = entry[1]
        if date not in days:
            days[date] = jra_day(date, root)
        actual = days[date].get(rid)
        if not actual:
            skipped['JRA結果未取得・読込不可'] += 1
            continue
        try:
            rows.append(_ticket_row(entry, actual))
        except (ValueError, TypeError, KeyError, AttributeError) as error:
            skipped[str(error)] += 1
    total = _ticket_period(rows)
    latest = total['end']
    return {'all': total, 'without_latest': _ticket_period([r for r in rows if r['date'] != latest]),
            'historical': _ticket_period([r for r in rows if r['date'] < TICKET_VALIDATION_START]),
            'by_version': {v: _ticket_period([r for r in rows if r['version'] == v])
                           for v in sorted({r['version'] for r in rows})},
            'validation_start': TICKET_VALIDATION_START,
            'validation': _ticket_period([r for r in rows if r['date'] >= TICKET_VALIDATION_START]),
            'latest_date': latest, 'skipped': dict(skipped), 'invalid_snapshots': invalid,
            'cutoff_minutes': int(TICKET_CUTOFF.total_seconds() // 60)}


def _morning_md(root, entry):
    """朝の手動予想の原本と馬IDを照合。印から買い目を推測しない。"""
    when, _, race, _, _ = entry
    source = race['sources']['plan']
    raw = (root / 'md_plans' / Path(source['file']).name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != source['sha256']:
        raise ValueError('朝予想が記録後に変更された')
    plan = json.loads(raw)
    if plan['race_id'] != race['race_id'] or timestamp(plan['created_at']) > when:
        raise ValueError('朝予想のIDまたは時刻が不一致')
    bets = plan['example_tickets']
    if not bets and '見送り' in plan['stage']:
        return []
    ids = {str(h['umaban']): h['horse_id'] for h in race['horses'] if prediction.active(h)}
    combos = []
    for ticket in bets:
        nums = [str(m['umaban']) for m in ticket['members'] if ids.get(str(m['umaban'])) == m['horse_id']]
        if ticket['type'] != '馬連' or len(ticket['members']) != 2 or len(set(nums)) != 2:
            raise ValueError('馬連の組と出走表が不一致')
        combos.append(tuple(sorted(nums, key=int)))
    if len(combos) != 2 or len(set(combos)) != 2:
        raise ValueError('朝予想の点数が不一致')
    return combos


def morning_trial(folder=None, *, result_dir=None, locks=None, now=None):
    """朝の固定試算は通常の発走前最終保存と重複しても合算しない。"""
    root = Path(folder) if folder else BASE / 'ledger' / 'ticket_trials'
    paths = sorted(root.glob('morning_*.json'))
    if not paths and not locks:
        return None
    chosen, invalid = locks if locks is not None else _ticket_locks(paths)
    now = now or datetime.datetime.now(JST)
    days, settled, details = {}, [], []
    skipped = collections.Counter()
    for rid, entry in sorted(chosen.items(), key=lambda kv: (kv[1][1], kv[1][2]['post_time'], kv[0])):
        when, date, race, *_ = entry
        plan = race['trial']
        combos = None
        record = dict(race_id=rid, date=date, time=race['post_time'], venue=race.get('kaisai', ''),
                      R=race.get('R'), name=race.get('race_name'), locked_at=when.isoformat(),
                      odds_at=race.get('odds_at') or race.get('odds_time'), matched=plan['matched'],
                      manual='none', status='pending')
        details.append(record)
        if race.get('sources'):
            try:
                combos = _morning_md(root, entry)
                record['manual'] = 'selected' if combos else 'pass'
            except (KeyError, AttributeError, OSError, ValueError, TypeError):
                record['manual'] = 'invalid'
        if date not in days:
            days[date] = jra_day(date, result_dir)
        actual = days[date].get(rid)
        post = post_datetime(date.replace('-', ''), race['post_time'])
        if now < post or not actual:
            record['reason'] = '発走前' if now < post else 'JRA結果待ち'
            skipped[record['reason']] += 1
            continue
        try:
            row = _ticket_row(entry, actual)
            if post_datetime(date.replace('-', ''), row['start']) > now:
                raise ValueError('実発走前')
            result = _ticket_result(race, actual)
        except (ValueError, TypeError, KeyError, AttributeError) as err:
            record.update(status='hold', reason=str(err))
            skipped[record['reason']] += 1
            continue
        row['md_plan'] = None
        if combos:
            tickets = [pnl.judge('馬連', combo, 1, result) for combo in combos]
            refund = sum(t['stake'] for t in tickets if t['status'] == 'refund')
            payout = sum(t['payout'] for t in tickets if t['status'] == 'hit')
            row['md_plan'] = dict(stake=200-refund, refund=refund, payout=payout)
        record.update(status='settled', plan=plan, manual_tickets=combos, start=row['start'],
                      finish={str(k): [str(h['umaban']) for h in actual['runners']
                                       if str(h.get('finish_raw') or h.get('finish')) == str(k)]
                              for k in (1, 2, 3)},
                      returns={key: row[key] for key in ('exacta','mixed_quinella','select_quinella',
                          'select_exacta','select_trio','select_trifecta','select_box','md_plan')})
        settled.append(row)
    settled.sort(key=lambda r: (r['date'], r['start'], r['race_id']))

    def period(items, rows):
        plans = collections.Counter(r['manual'] for r in items)
        manual = dict(selected=plans['selected'], passes=plans['pass'], invalid=plans['invalid'],
                      pending=plans['selected']-sum(bool(r['md_plan']) for r in rows),
                      stats=_ticket_stats(rows, 'md_plan'))
        return dict(saved=len(items), matched=sum(r['matched'] for r in items), manual=manual,
                    all=_ticket_period(rows))

    dates = sorted(days)
    per_day = {date: period([x for x in details if x['date'] == date], [r for r in settled if r['date'] == date])
               for date in dates}
    return dict(**period(details, settled), dates=dates, by_day=per_day, details=details,
                invalid=sum(invalid.values()), skipped=dict(skipped))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', help='保存対象日 YYYYMMDD')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--offline', action='store_true')
    mode.add_argument('--refresh', action='store_true')
    args = parser.parse_args()
    selected, rejected = select_snapshots((BASE / 'ledger/locked').glob('*.json'), args.date)
    rows, skipped, results = [], [], {}
    for _, entry in sorted(selected.items()):
        rid = entry['race']['race_id']
        try:
            if args.offline and not (BASE / f'data/cache/result_{rid}.html').exists():
                raise ValueError('結果キャッシュなし（offline）')
            if rid not in results:
                print('照合 ' + rid, file=sys.stderr, flush=True)
                results[rid] = fetch_result.result(rid, force=args.refresh)
            result = results[rid]
            rows.append(dict(entry, race=None, race_id=rid,
                             horses=match_result(entry['race'], result)))
        except (OSError, ValueError) as error:
            skipped.append({'race_id': rid, 'model_id': entry['model_id'], 'reason': str(error)})
    groups = {}
    for model in sorted({r['model_id'] for r in rows}):
        groups[model] = summarize([r for r in rows if r['model_id'] == model])
    print(json.dumps({'selection': '各レース・モデル版の発走前最終保存を結果取得前に選択',
                      'warning': '旧保存は解析開始時刻のみで、処理完了時刻・モデル版の証拠が不足。新モデルの精度証明には使用しない。中止・失格は敗戦、不出走は個体成績の分母外。◎や最人気が不出走なら次点へ差し替えず比較から除外する。',
                      'selected_races': len({e['race']['race_id'] for e in selected.values()}),
                      'selected_predictions': len(selected),
                      'evaluated_races': len({r['race_id'] for r in rows}),
                      'evaluated_predictions': len(rows),
                      'groups': groups, 'rejected_snapshots': rejected,
                      'skipped_races': skipped, 'rows': rows}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
