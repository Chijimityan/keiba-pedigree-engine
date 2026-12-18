"""当日最初の有効な比較予想を、通常ロックとは別に保存する。通信は行わない。

python3 scripts/freeze_comparison.py YYYYMMDD 解析.json
python3 scripts/freeze_comparison.py YYYYMMDD 解析ディレクトリ
python3 scripts/freeze_comparison.py YYYYMMDD ledger/locked/通常ロック.json

発走2分前まで。元ファイルが発走前のものでも、現在時刻が期限を過ぎていれば採用しない。
"""
import argparse
from datetime import datetime
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile
import uuid

import evaluate_predictions as ev
from netkeiba import check_jra

OUT = Path(__file__).resolve().parents[1] / 'ledger' / 'ticket_trials'


def _now():
    return datetime.now(ev.JST)


def _day(value):
    text = str(value)
    if not re.fullmatch(r'\d{8}|\d{4}-\d{2}-\d{2}', text):
        raise ValueError('日付はYYYYMMDDまたはYYYY-MM-DDで指定してください')
    return datetime.strptime(text.replace('-', ''), '%Y%m%d').strftime('%Y%m%d')


def _read(source, day, skipped):
    """単独の解析結果、解析結果のフォルダ、通常ロック1件を読み込む。"""
    folder = not isinstance(source, dict) and Path(source).is_dir()
    inputs = sorted(Path(source).glob('*.json')) if folder else [source]
    for item in inputs:
        try:
            data = item if isinstance(item, dict) else json.loads(Path(item).read_bytes())
            if not isinstance(data, dict):
                raise ValueError('解析または通常ロックのJSONが必要です')
            if 'races' not in data:
                yield data, False
                continue
            if folder or data.get('schema_version') != 2 or not isinstance(data['races'], list):
                raise ValueError('通常ロックはschema_version 2の1ファイルを指定してください')
            if _day(data.get('date')) != day:
                raise ValueError('ロック日付の不一致')
            for race in data['races']:
                yield race, True
        except ValueError as error:
            skipped.append(dict(race_id='', reason=str(error)))


def _horse(h, locked):
    number = str(h['umaban'])
    if (not re.fullmatch(r'[1-9]|1[0-8]', number) or not h['horse_id'] or not h['name']):
        raise ValueError('馬番・馬ID・馬名の不備')
    form = h.get('reference_form' if locked else 'form_ai') or {}
    saved = dict(umaban=number, horse_id=h['horse_id'], name=h['name'], runner_status=h['runner_status'],
                 odds_at_lock=h.get('odds_at_lock' if locked else 'odds'), win_ninki=h.get('win_ninki'),
                 reference_form={key: form.get(key) for key in ('pts', 'version')})
    if h.get('md_distance_trial'):
        saved['md_distance_trial'] = {key: h['md_distance_trial'].get(key) for key in ('pts', 'version')}
    if h.get('md_effect'):
        saved['md_effect'] = h['md_effect']
    return saved


def _candidate(r, locked, day, now):
    a = r.get('analysis') or r
    rid, name = r['race_id'], r['race_name']
    venue = check_jra(rid)
    ctx = a.get('context') or r.get('context') or {}
    update = a.get('card_update') or {}
    card = update.get('card') or {}
    if (not isinstance(name, str) or not name.strip() or rid[:4] != day[:4] or not 1 <= int(rid[-2:]) <= 12
            or _day(ctx.get('date')) != day or ctx.get('venue', venue) != venue
            or ctx.get('surface') not in ('芝', 'ダート', 'ダ')
            or any(x.get('race_id', rid) != rid or x.get('race_name', name) != name for x in (a, card))
            or any(x.get('error') or x.get('result') for x in (r, a))):
        raise ValueError('対象日・平地・未確定レースを確認できない')
    status = a.get('race_status') or {}
    if (update.get('status', 'current') != 'current' or a.get('waku_confirmed') is False
            or status.get('phase', 'card_ready') != 'card_ready' or status.get('ev_available') is False):
        raise ValueError('当日の出馬表が未確認')
    match = re.match(r'\s*(\d{1,2}:\d{2})\s*発走', card.get('data1') or '')
    card_time = match.group(1).zfill(5) if match else None
    post_time = r.get('post_time') or card_time
    post = ev.post_datetime(day, post_time)
    if (not post or (card_time and post_time != card_time)
            or (r.get('post_at') and ev.timestamp(r['post_at']) != post)):
        raise ValueError('発走時刻の不備')
    if now > post - ev.TICKET_CUTOFF:
        raise ValueError('発走2分前を過ぎた')
    source_time = ev.timestamp(r['locked_at']) if locked else now
    meta = a.get('odds_meta') or {}
    stamp = meta.get('official_datetime') or r.get('odds_at') or r.get('odds_time')
    if (not stamp or meta.get('status', 'middle') != 'middle' or meta.get('type', '単勝') != '単勝'
            or r['prediction'].get('ready') is not True or 'trial' in r):
        raise ValueError('発売中の単勝オッズ・元の予想を確認できない')
    odds_at = ev.timestamp(stamp)
    summary = (a.get('market_summary') or {}).get('official_datetime')
    if (odds_at.date() != now.date() or not odds_at <= source_time <= now
            or (summary and ev.timestamp(summary) != odds_at)):
        raise ValueError('オッズ配信時刻または元のロック時刻が対象外')
    horses = [_horse(h, locked) for h in r['horses']]
    if any(len({h[key] for h in horses}) != len(horses) for key in ('horse_id', 'umaban')):
        raise ValueError('馬IDまたは馬番の重複')
    identity = {(h['horse_id'], h['umaban'], h['runner_status']) for h in horses}
    for source in (card, a if locked and a is not r else {}):
        if 'horses' in source and (len(source['horses']) != len(horses) or identity != {
                (h['horse_id'], str(h['umaban']), h['runner_status']) for h in source['horses']}):
            raise ValueError('出馬表と解析結果が不一致')
    if locked and a is not r:
        if a.get('prediction', r['prediction']) != r['prediction']:
            raise ValueError('元の解析とロックの予想が不一致')
        if 'horses' in a:
            by_number = {h['umaban']: h for h in horses}
            for h in a['horses']:
                saved = by_number[str(h['umaban'])]
                if h.get('odds') != saved['odds_at_lock'] or any(
                        (h.get('form_ai') or {}).get(k) != v for k, v in saved['reference_form'].items()):
                    raise ValueError('元の解析とロックのオッズ・点数が不一致')
    race = dict(race_id=rid, race_name=name, kaisai=venue, R=int(rid[-2:]), post_time=post_time,
                post_at=post.isoformat(), odds_time=stamp, odds_at=odds_at.isoformat(),
                prediction=r['prediction'], horses=horses)
    market, engine = ev._ticket_order(race)
    if r['prediction'].get('n_runners', len(market)) != len(market):
        raise ValueError('出走頭数が不一致')
    shinba = ctx.get('grade') == '新馬' or '新馬' in name or 'メイクデビュー' in name
    race.update(shinba=shinba, trial=ev.ticket_plan(market, engine, shinba))
    return race


def _publish(day, candidates, skipped):
    """日ごとに重複の確認から完成ファイルの公開までを排他処理する。"""
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / f'.morning_{day}.lock').open('a') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        seen, _ = ev._ticket_locks(OUT.glob(f'morning_{day}*.json'))
        for rid in list(candidates):
            if rid in seen:
                candidates.pop(rid)
                skipped.append(dict(race_id=rid, reason='当日分を保存済み'))
        while candidates:
            now = _now()
            for rid, race in list(candidates.items()):
                if now > ev.timestamp(race['post_at']) - ev.TICKET_CUTOFF:
                    candidates.pop(rid)
                    skipped.append(dict(race_id=rid, reason='保存中に発走2分前を過ぎた'))
            if not candidates:
                break
            races = sorted(candidates.values(), key=lambda r: (r['post_time'], r['race_id']))
            for race in races:
                race['locked_at'] = now.isoformat()
            data = dict(schema_version=2, date=day, locked_at=now.isoformat(), n_races=len(races), races=races,
                        note='当日最初の有効な比較専用記録。公式予想・購入記録とは別。')
            name = f'morning_{day}_{now:%H%M%S_%f}_{uuid.uuid4().hex[:8]}.json'
            with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', prefix='morning_',
                                             suffix='.tmp', dir=OUT) as stream:
                path = Path(stream.name)
                json.dump(data, stream, ensure_ascii=False, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
                check, invalid = ev._ticket_locks([path])
                if invalid or check.keys() != candidates.keys():
                    raise ValueError('比較記録の再読検証に失敗')
                if _now() > ev.timestamp(races[0]['post_at']) - ev.TICKET_CUTOFF:
                    continue  # 検証中に期限を越したレースを除き、残りを再作成する。
                os.link(path, OUT / name)
            return str(OUT / name), races
    return None, []


def freeze(date, source):
    """単独の解析dict・通常ロックdict、またはそのパス・解析ディレクトリを指定する。"""
    day, now = _day(date), _now()
    skipped, candidates = [], {}
    if now.strftime('%Y%m%d') != day:
        skipped.append(dict(race_id='', reason='当日分だけが対象'))
    else:
        for r, locked in _read(source, day, skipped):
            rid = str(r.get('race_id') or '') if isinstance(r, dict) else ''
            try:
                if rid in candidates:
                    raise ValueError('入力内で重複')
                candidate = _candidate(r, locked, day, now)
                json.dumps(candidate, allow_nan=False)  # 1Rの異常値で他のレースを巻き込まない。
                candidates[rid] = candidate
            except (KeyError, AttributeError, TypeError, ValueError, OverflowError) as error:
                skipped.append(dict(race_id=rid, reason=str(error)))
    path, races = _publish(day, candidates, skipped) if candidates else (None, [])
    return dict(path=path, n_races=len(races), races=races, skipped=skipped)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('date', help='当日 YYYYMMDD または YYYY-MM-DD')
    parser.add_argument('source', help='解析JSON、解析フォルダ、または通常ロックJSON 1ファイル')
    args = parser.parse_args()
    try:
        result = freeze(args.date, args.source)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({k: result[k] for k in ('path', 'n_races', 'skipped')}, ensure_ascii=False))
