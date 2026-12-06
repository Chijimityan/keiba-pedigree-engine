#!/usr/bin/env python3
"""発走前に保存した学習候補だけを答え合わせ。再学習・再採点・通信なし。"""
import datetime as dt
import json
from pathlib import Path

import evaluate_predictions as ep
import fetch_result
import prediction
import strategy_snapshot as snapshots
import train_prediction as evaluation
from race_fields import finite_number, result_status

ROOT = Path(__file__).resolve().parents[1]


def _object(value, label):
    if not isinstance(value, dict):
        raise ValueError(label + 'はオブジェクトが必要')
    return value


def _aware(value):
    if not isinstance(value, str):
        raise ValueError('記録日時が欠落または不正')
    when = dt.datetime.fromisoformat(value)
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError('記録日時のタイムゾーンがない')
    return when


def _analysis(value):
    a = _object(value, '解析結果')
    rid = a.get('race_id')
    if not isinstance(rid, str) or len(rid) != 12 or not rid.isascii() or not rid.isdigit():
        raise ValueError('解析結果のレースIDが不正')
    horses = a.get('horses')
    if not isinstance(horses, list) or not horses or any(not isinstance(h, dict) for h in horses):
        raise ValueError('解析結果の出走馬一覧が不正')
    context = _object(a.get('context'), 'レース条件')
    dt.date.fromisoformat(context['date'])
    if a.get('challenger') is not None:
        candidate = _object(a['challenger'], '候補モデル情報')
        if 'ready' in candidate and not isinstance(candidate['ready'], bool):
            raise ValueError('候補モデルの準備状態が不正')
        if candidate.get('ready') and (not isinstance(candidate.get('model_sha256'), str)
                                       or not candidate['model_sha256']):
            raise ValueError('候補モデルの指紋が欠落または不正')
    return a


def _manifest(value):
    manifest = _object(value, 'モデル指紋')
    if not manifest or any(not isinstance(k, str) or not isinstance(v, str) or not k or not v
                           for k, v in manifest.items()):
        raise ValueError('モデル指紋が欠落または不正')
    return snapshots.digest(manifest)


def records():
    rejected, locked = [], {}
    for p in sorted((ROOT / 'ledger/locked').glob('*.json')):
        try:
            data = _object(json.loads(p.read_text()), '予想保存ファイル')
            if data.get('schema_version') != 2:
                continue
            manifest = _manifest(data.get('model_files'))
            day = dt.datetime.strptime(data['date'], '%Y%m%d').date()
            races = data['races']
            if not isinstance(races, list):
                raise ValueError('保存レース一覧が不正')
        except (ValueError, KeyError, TypeError, OSError) as error:
            rejected.append({'file': str(p), 'reason': str(error)})
            continue
        for race in races:
            try:
                race = _object(race, '保存レース')
                a = _analysis(race['analysis'])
                if a['race_id'] != race['race_id'] or a['context']['date'] != day.isoformat():
                    raise ValueError('保存レースと解析結果の同一性が不一致')
                post = _aware(race['post_at'])
                before = _aware(race['locked_at'])
                schedule = ep.post_datetime(data['date'], race['post_time'])
                if schedule is None or post != schedule or before >= post:
                    raise ValueError('発走前完了を確認できない')
                row = {'analysis': a, 'post_at': race['post_at'], 'completed_at': race['locked_at'],
                       'file': str(p), 'model_id': manifest}
                # 既存予想保存と同じく、候補のreadyを見る前にレース・版ごとの最終保存を選ぶ。
                key = (a['race_id'], manifest)
                if key not in locked or before > _aware(locked[key]['completed_at']):
                    locked[key] = row
            except (ValueError, KeyError, TypeError) as error:
                rejected.append({'file': str(p), 'reason': str(error)})
    rows = list(locked.values())
    for p in sorted((ROOT / 'ledger/strategy_snapshots').glob('*.json')):
        try:
            record = _object(json.loads(p.read_text()), '戦略保存ファイル')
            s = _object(record['snapshot'], '戦略記録')
            _analysis(s['analysis'])
            content = {k: v for k, v in s.items() if k != 'content_sha256'}
            if snapshots.digest(content) != s['content_sha256'] or snapshots.digest(s['analysis']) != s['analysis_sha256']:
                raise ValueError('保存記録のhash不一致')
            if not (_aware(s['captured_at']) <= _aware(record['recorded_at']) < _aware(s['post_at'])):
                raise ValueError('記録完了が発走前ではない')
            rows.append({'analysis': s['analysis'], 'post_at': s['post_at'],
                         'completed_at': record['recorded_at'], 'file': str(p),
                         'model_id': _manifest(s['model_files'])})
        except (ValueError, KeyError, TypeError, OSError) as error:
            rejected.append({'file': str(p), 'reason': str(error)})
    latest = {}
    for row in rows:
        try:
            a = row['analysis']; candidate = a.get('challenger') or {}
            if not candidate.get('ready'):
                continue
            model_hash = candidate['model_sha256']
            if not isinstance(model_hash, str) or not model_hash:
                raise ValueError('候補モデルの指紋が欠落または不正')
            key = (a['race_id'], model_hash, row['model_id'])
            before, post = _aware(row['completed_at']), _aware(row['post_at'])
            if before >= post or post.astimezone(snapshots.JST).date().isoformat() != a['context']['date']:
                raise ValueError('発走前完了または開催日を確認できない')
            if key not in latest or before > _aware(latest[key]['completed_at']):
                latest[key] = row
        except (ValueError, KeyError, TypeError) as error:
            rejected.append({'file': row['file'], 'reason': str(error)})
            continue
    return sorted(latest.values(), key=lambda r: (_aware(r['post_at']), r['file'])), rejected


def score_record(row, result):
    """保存された全出走馬集合を比較。取消後に次点へ差替えたり再正規化しない。"""
    a = row['analysis']; ep.match_result({'race_id': a['race_id'], 'horses': a['horses']}, result)
    active = [h for h in a['horses'] if prediction.active(h)]
    actual = {h['horse_id']: h for h in evaluation.label_rows(result)}
    if {h['horse_id'] for h in active} != set(actual):
        raise ValueError('保存後取消・除外があり確率比較から別記')
    if any(h.get('umaban') != actual[h['horse_id']].get('umaban') for h in active):
        raise ValueError('保存馬番と確定結果の馬番が不一致')
    candidate = a['challenger']['predictions']
    keys = [h['key'] for h in active]
    if set(candidate) != set(keys):
        raise ValueError('候補の全出走馬確率が揃っていない')
    priors = [h['ai']['p_win'] for h in active]
    q = [candidate[h['key']]['p_win'] for h in active]
    if any(candidate[h['key']]['horse_id'] != h['horse_id'] for h in active):
        raise ValueError('候補の馬ID不一致')
    for values in (priors, q):
        if any(not evaluation.model.number(p) or not 0 < p <= 1 for p in values) or abs(sum(values)-1)>1e-6:
            raise ValueError('保存確率が不正。再正規化せず拒否')
    pays = evaluation.win_payouts(result)
    race = {'race_id':a['race_id'],'date':a['context']['date'],'horses':[
        {'horse_id':h['horse_id'],'umaban':h['umaban'],'payout':pays.get(h['umaban'],0),
         'finish':finite_number(actual[h['horse_id']]['chakujun'],integer=True,positive=True)
         if result_status(actual[h['horse_id']]['chakujun'])=='finished' else None} for h in active]}
    return evaluation.score(race,priors), evaluation.score(race,q)


def main():
    rows, rejected = records(); groups = {}; pending = []
    with evaluation.no_network():
        for row in rows:
            a = row['analysis']; rid = a['race_id']
            if not (ROOT/'data/cache'/('result_'+rid+'.html')).exists():
                pending.append(rid);continue
            try:
                market, candidate = score_record(row, fetch_result.result(rid))
                key = a['challenger']['model_sha256'] + '@' + row['model_id']
                g = groups.setdefault(key, {'market':[], 'candidate':[],
                    'candidate_sha256':a['challenger']['model_sha256'], 'model_manifest_id':row['model_id']})
                g['market'].append(market);g['candidate'].append(candidate)
            except (ValueError,KeyError,TypeError) as error:
                rejected.append({'race_id':rid,'reason':str(error)})
    output = {'prospective_records':len(rows),'pending':pending,'rejected':rejected,'models':{}}
    for key,g in groups.items():
        output['models'][key]={'market':evaluation.aggregate(g['market']),
            'candidate':evaluation.aggregate(g['candidate']),
            'candidate_sha256':g['candidate_sha256'], 'model_manifest_id':g['model_manifest_id'],
            'comparison':evaluation.paired(g['market'],g['candidate'])}
        output['models'][key]['comparison']['caution']='発走前固定の記録だけを比較。少数開催の区間を過信しない'
    output['note']='保存時の確率だけを照合。0件なら精度・回収率は算出しない。採用を自動変更しない'
    print(json.dumps(output,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
