"""開催途中の確定済みレースだけを保存する。全日分の集計・近走の学習には混ぜない。"""
import collections
import datetime as dt
import fcntl
import json
from pathlib import Path
import re

import jra
from keibalab import atomic_write


def verified_dir(root):
    return Path(root).parent / 'cache' / 'jra_verified'


def _read_file(path, date):
    try:
        rows = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else []
        if not isinstance(rows, list) or any(r.get('date') != date or not r.get('race_id') for r in rows):
            return {}
        races = {r['race_id']: r for r in rows}
        if len(races) != len(rows):
            return {}
        return {k: r for k, r in races.items() if not r.get('provisional') and r.get('final') is not False}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def read_day(date, root=None):
    """同じIDでは全日分を優先。日付・IDの取り違えがあるファイルは読まない。"""
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date or ''):
        return {}
    root = Path(root) if root is not None else jra.OUT
    name = date + '.json'
    return {**_read_file(verified_dir(root) / name, date), **_read_file(root / name, date)}


def _meetings(date, venues, today):
    """開催当日は今週の結果を使う。日付・場が一致する掲載リンクだけをたどる。"""
    if date != today:
        for code in jra.days(date, date):
            if code[:2] in venues:
                yield code, jra.day_page(code)
        return
    top = jra.fetch(jra.TOP, keep=False)
    for token in sorted(set(re.findall(r'pw01srl00\d{10}' + date.replace('-', '') + r'/[0-9A-F]{2}', top))):
        code = token[9:27]
        if code[:2] not in venues:
            continue
        listing = jra.fetch(token, keep=False)
        link = re.search(r'pw01ses01' + code + r'/[0-9A-F]{2}', listing)
        if link:
            yield code, jra.fetch(link[0], keep=False)


def _accept(actual, entry, now):
    import evaluate_predictions as ev
    when, date, race, _, _ = entry
    start = ev.post_datetime(date.replace('-', ''), str(actual.get('start') or '').zfill(5))
    if actual.get('date') != date or race['race_id'] != actual.get('race_id'):
        raise ValueError('日付またはIDが不一致')
    if not start or start > now or when > start - ev.TICKET_CUTOFF:
        raise ValueError('発走・記録時刻の不整合')
    result = ev._ticket_result(race, actual)
    winners = {str(h['umaban']) for h in actual['runners'] if h.get('finish') == 1}
    win = result['payout'].get('単勝') or []
    if (not winners or len(win) != len(winners) or {n for n, _ in win} != {(n,) for n in winners}
            or any(type(y) is not int or y <= 0 for _, y in win)):
        raise ValueError('単勝の払戻が未確定')
    if any(not ev._triple_verified(kind, result, actual) for kind in ('三連単', '三連複')):
        raise ValueError('3連単・3連複の払戻が未確定')


def refresh(entries, *, now=None, root=None):
    """発走済みで未精算の固定記録に対応する開催を更新する。複数端末の同時更新を防ぐ。"""
    import evaluate_predictions as ev
    now = now or dt.datetime.now(jra.JST)
    root = Path(root or jra.OUT)
    folder = verified_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    report = dict(added=0, pending=0, warnings=[], checked_at=now.isoformat(timespec='seconds'))
    needed = collections.defaultdict(dict)
    for rid, entry in entries.items():
        date, race = entry[1:3]
        post = ev.post_datetime(date.replace('-', ''), race['post_time'])
        if post and post + dt.timedelta(minutes=3) <= now:
            needed[date][rid] = entry
    with (folder / '.update.lock').open('a') as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            report['warnings'].append('別の画面でJRA結果を更新中です')
            return report
        for date, target in sorted(needed.items(), reverse=True):
            missing = target.keys() - read_day(date, root).keys()
            if not missing:
                continue
            path = folder / (date + '.json')
            saved = _read_file(path, date)
            if path.exists() and not saved:
                report['warnings'].append(date + 'の保存に異常があり上書きを保留しました')
                continue
            venues = {rid[4:6] for rid in missing}
            added = {}
            failed = False
            try:
                for code, text in _meetings(date, venues, now.date().isoformat()):
                    rows = jra.parse_day(text)
                    if len(rows) != len({r['race_id'] for r in rows}):
                        report['warnings'].append(date + 'の同一開催に重複レースがあります')
                        continue
                    for r in rows:
                        rid = r['race_id']
                        if rid not in missing or rid[4:6] != code[:2]:
                            continue
                        try:
                            _accept(r, target[rid], now)
                        except (ValueError, KeyError, TypeError, AttributeError):
                            continue  # 上位5頭の速報・払戻未確定・出馬表との不一致は次回再照合
                        added[rid] = r
            except (jra.Blocked, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                failed = True
                report['warnings'].append(date + 'のJRA取得を中断しました（' + type(exc).__name__ + '）')
            if added:
                saved.update(added)
                encoded = json.dumps([saved[k] for k in sorted(saved)], ensure_ascii=False)
                atomic_write(path, encoded.encode('utf-8'))
                report['added'] += len(added)
            report['pending'] += len(missing) - len(added)
            if failed:
                break
    return report
