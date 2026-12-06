"""当日の出馬表・体重・取消を更新する。競馬ラボの戦績・血統は保持する。

馬IDと名前の一致を確認してからコピーを更新する。集合変更・取得失敗は主予想保留。
保存済みレース・ロックは書き換えない。更新した入力はAPI/ロックへ添付する。
"""
import datetime as dt
import hashlib
from pathlib import Path
import time

import netkeiba

JST = dt.timezone(dt.timedelta(hours=9))
TTL = 60
FIELDS = ("umaban", "waku", "order", "sexage", "kinryo", "jockey", "trainer", "belong",
          "today_weight", "today_weight_diff", "runner_status", "runner_status_raw")


def refresh(race, date):
    if dt.date.fromisoformat(date) != dt.datetime.now(JST).date():
        return {"status": "saved", "reason": "当日以外は保存した出馬表を使用"}
    rid = race['race_id']
    path = Path(netkeiba.CACHE) / f'shutuba_{rid}.html'
    try:
        force = not path.exists() or time.time() - path.stat().st_mtime >= TTL
        card = netkeiba.shutuba(rid, force=force)
        old = race['horses']
        new = card['horses']
        ids = [h.get('horse_id') for h in new]
        if (card.get('race_id') != rid or not ids or not all(ids)
                or len(set(ids)) != len(ids) or len(new) != len(old)
                or set(ids) != {h.get('horse_id') for h in old}):
            return {'status': 'mismatch', 'reason': '当日の出馬表の馬ID集合が変わっています。再同期してください'}
        by_id = {h['horse_id']: h for h in new}
        if any(netkeiba.strip(h['name']) != netkeiba.strip(by_id[h['horse_id']]['name']) for h in old):
            return {'status': 'mismatch', 'reason': '当日の出馬表の馬名が一致しません。再同期してください'}
        # 証跡の読込も更新前に完了させる。読込失敗時に一部だけ新しくしない。
        fetched_at = dt.datetime.fromtimestamp(path.stat().st_mtime, dt.timezone.utc).isoformat()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        # 集合・名前を検査した後にだけ全頭を更新する。key/pedigree/past/provenanceは保持。
        for horse in old:
            current = by_id[horse['horse_id']]
            for field in FIELDS:
                if field in current:
                    horse[field] = current[field]
        for field in ('data1', 'data2', 'race_name', 'waku_confirmed'):
            if field in card:
                race[field] = card[field]
        return {'status': 'current', 'provider': 'netkeiba', 'cache_ttl_seconds': TTL,
                'url': f'https://race.netkeiba.com/race/shutuba.html?race_id={rid}',
                'fetched_at': fetched_at, 'sha256': digest, 'card': card}
    except Exception as error:
        return {'status': 'error', 'reason': '当日の出馬表を更新できません: ' + str(error)}
