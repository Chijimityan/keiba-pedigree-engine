#!/usr/bin/env python3
"""発走前に保存した印だけを答え合わせする。印・配点の再計算や変更はしない。

python3 scripts/evaluate_predictions.py --date 20260912 [--refresh | --offline]
JSONを標準出力へ返す。結果HTML以外は書き込まない。
"""
import argparse
import collections
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import unicodedata

import fetch_result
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
DIGEST_RACE_KEYS = ('race_id', 'kaisai', 'R', 'race_name', 'post_time', 'post_at', 'locked_at', 'prediction', 'horses')


def load_snapshot(path, slim=False):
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
    chosen, rejected = {}, []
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
    # 旧呼び出しの1モデル時はrace_idのキーを維持。複数版は明示的に区別する。
    counts = collections.Counter(rid for rid, _ in chosen)
    return {(rid if counts[rid] == 1 else rid + '@' + model): entry
            for (rid, model), entry in chosen.items()}, rejected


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
