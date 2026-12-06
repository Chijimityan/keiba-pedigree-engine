"""対象レースの未検証参考資料を表示用に読む。通信・採点・保存はしない。

for_race(race, date, context=ctx, exclude_source_ids=...) のreferencesを表示する。
専用race_notesが同じsource_idを返した場合だけexclude_source_idsへ渡すと、
その詳細照合を維持したまま原文の重複表示を避けられる。原文はテキストとして扱う。
"""
import datetime
import math
from pathlib import Path
import re
import tomllib
import unicodedata

BASE = Path(__file__).resolve().parents[1]
VENUES = dict(zip((f'{i:02d}' for i in range(1, 11)),
                  ('札幌', '函館', '福島', '新潟', '東京', '中山', '中京', '京都', '阪神', '小倉')))
TARGET_FIELDS = {'target_date', 'target_date_start', 'target_date_end',
                 'target_race_name', 'target_race_id'}
WHEN_FIELDS = {'race_name', 'race_id', 'venue', 'surface', 'distance_min', 'distance_max',
               'date', 'date_min', 'date_max', 'grade', 'month', 'age', 'age_min', 'age_max'}


def _norm(value):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', str(value or ''))).strip()


def _date(value):
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        return value.isoformat()
    text = str(value)
    if re.fullmatch(r'\d{8}', text):
        text = f'{text[:4]}-{text[4:6]}-{text[6:]}'
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', text):
        raise ValueError('対象日はYYYY-MM-DDまたはYYYYMMDDで指定してください')
    return datetime.date.fromisoformat(text).isoformat()


def _values(value):
    return value if isinstance(value, list) else [value]


def _equal(actual, expected):
    return actual is not None and _norm(actual) in {_norm(v) for v in _values(expected)}


def _race(value):
    """レース名をそろえる（2026-11-13）。出馬表の「武蔵野ステークス」と資料の「武蔵野S」が一致せず、武蔵野Sに
    参考資料が出ていなかった。産駒資料の得意重賞と同じ stallionbook.canonical_race_name（確認済みの別名だけ）を使う。"""
    try:
        import stallionbook
    except ImportError:                      # scripts/ が読み込み先に無いとき（このファイルと同じ場所から読む）
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import stallionbook
    return stallionbook.canonical_race_name(_norm(value))


def _same_race(actual, expected):
    return actual is not None and _race(actual) in {_race(v) for v in _values(expected)}


def _context(race, context, date):
    ctx = dict(race.get('context') or {})
    for field in ('venue', 'surface', 'distance', 'grade', 'age'):
        if race.get(field) is not None:
            ctx[field] = race[field]
    rid = str(race.get('race_id') or '')
    if not ctx.get('venue'):
        ctx['venue'] = VENUES.get(rid[4:6])
    match = re.search(r'(芝|ダート|ダ|障害|障)\s*(\d{3,4})m\b', _norm(race.get('data1')))
    if match:
        ctx.setdefault('surface', {'ダ': 'ダート', '障': '障害'}.get(match[1], match[1]))
        ctx.setdefault('distance', int(match[2]))
    ctx.update(context or {})
    ctx.update(race_name=_norm(race.get('race_name')), race_id=rid,
               date=date, month=int(date[5:7]))
    return ctx


def _matches_meta(meta, ctx, date):
    unsupported = {key for key in meta if key.startswith('target_')} - TARGET_FIELDS
    if unsupported:
        raise ValueError('未対応の対象条件: ' + ', '.join(sorted(unsupported)))
    if 'target_race_name' in meta and not _same_race(ctx['race_name'], meta['target_race_name']):
        return False
    if 'target_race_id' in meta and not _equal(ctx['race_id'], meta['target_race_id']):
        return False
    if 'target_date' in meta and date != _date(meta['target_date']):
        return False
    if 'target_date_start' in meta and date < _date(meta['target_date_start']):
        return False
    if 'target_date_end' in meta and date > _date(meta['target_date_end']):
        return False
    return True


def _matches_when(when, ctx, date):
    if not isinstance(when, dict):
        raise ValueError('whenは条件テーブルである必要があります')
    unsupported = set(when) - WHEN_FIELDS
    if unsupported:
        raise ValueError('未対応のwhen条件: ' + ', '.join(sorted(unsupported)))
    if 'race_name' in when and not _same_race(ctx.get('race_name'), when['race_name']):
        return False
    for field in ('race_id', 'venue', 'surface', 'grade', 'month', 'age'):
        if field in when and not _equal(ctx.get(field), when[field]):
            return False
    for field in ('distance', 'age'):
        for suffix, lower in (('_min', True), ('_max', False)):
            key = field + suffix
            if key not in when:
                continue
            actual, limit = ctx.get(field), when[key]
            if (isinstance(actual, bool) or not isinstance(actual, (int, float))
                    or not math.isfinite(actual) or isinstance(limit, bool)
                    or not isinstance(limit, (int, float)) or not math.isfinite(limit)):
                return False
            if (actual < limit if lower else actual > limit):
                return False
    if 'date' in when and date != _date(when['date']):
        return False
    if 'date_min' in when and date < _date(when['date_min']):
        return False
    if 'date_max' in when and date > _date(when['date_max']):
        return False
    return True


def _json_value(value):
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('参考資料に非有限の数値があります')
    return value


def _original_text(base, original):
    if not isinstance(original, str) or '\\' in original or '\x00' in original:
        raise ValueError('原資料パスが不正です')
    relative = Path(original)
    if (relative.is_absolute() or '..' in relative.parts or not relative.parts
            or relative.parts[0] != 'sources' or relative.suffix.lower() != '.md'):
        raise ValueError('原資料はsources内のMarkdownだけを参照できます')
    source_root = (base / 'sources').resolve(strict=True)
    resolved = (base / relative).resolve(strict=True)
    if (not source_root.is_relative_to(base) or not resolved.is_relative_to(source_root)
            or not resolved.is_file()):
        raise ValueError('原資料がプロジェクトsourcesの外を参照しています')
    return resolved.read_text(encoding='utf-8')


def for_race(race, date, *, context=None, base_dir=BASE, exclude_source_ids=()):
    """参考資料と読込警告を返す。whenのmatchは仮説の説明で、馬の採点には使わない。"""
    result = {'references': [], 'warnings': [], 'affects_prediction': False}
    try:
        date = _date(date)
        base = Path(base_dir).resolve(strict=True)
        ctx = _context(race, context, date)
        rid = ctx['race_id']
        if not re.fullmatch(r'\d{12}', rid) or rid[4:6] not in VENUES:
            raise ValueError('JRAのrace_idを確認できません')
        rules_dir = (base / 'rules').resolve(strict=True)
        if not rules_dir.is_relative_to(base):
            raise ValueError('ルールの参照先がプロジェクト外です')
    except (OSError, ValueError, TypeError) as error:
        result['warnings'].append({'reason': str(error)})
        return result
    excluded = {exclude_source_ids} if isinstance(exclude_source_ids, str) else set(exclude_source_ids)
    seen_sources = set()
    for path in sorted(rules_dir.glob('*.toml')):
        try:
            if not path.resolve(strict=True).is_relative_to(rules_dir):
                raise ValueError('ルールファイルがrulesの外を参照しています')
            with path.open('rb') as fp:
                data = tomllib.load(fp)
            meta = data.get('meta') or {}
            if not isinstance(meta, dict):
                raise ValueError('metaは条件テーブルである必要があります')
            rules = [rule for rule in data.get('rule') or []
                     if isinstance(rule, dict) and rule.get('kind') == 'race_reference']
            if not rules or not _matches_meta(meta, ctx, date):
                continue
            source_id = meta.get('source_id')
            if not isinstance(source_id, str) or not source_id.strip():
                raise ValueError('source_idがありません')
            if source_id in excluded:
                continue
            # 原文タイトルやファイル名の部分一致で対象レースを推測しない。
            names = ({_race(name) for name in _values(meta['target_race_name'])}
                     if 'target_race_name' in meta else
                     {_race(name) for rule in rules for name in _values((rule.get('when') or {}).get('race_name', []))})
            if not names or _race(ctx['race_name']) not in names:
                continue
            items, seen_items = [], set()
            for rule in rules:
                effect = rule.get('effect')
                if (isinstance(effect, bool) or not isinstance(effect, (int, float)) or effect != 0
                        or rule.get('status') != 'needs_data'):
                    result['warnings'].append({'rule_file': str(path.relative_to(base)),
                                               'rule_id': rule.get('id'),
                                               'reason': 'effect=0/status=needs_data以外は参考表示対象外です'})
                    continue
                if not rule.get('when') and len(names) != 1 and not meta.get('target_race_id'):
                    continue  # 複数レースの原文にある対象不明の項目を他レースへ転用しない。
                if not _matches_when(rule.get('when') or {}, ctx, date):
                    continue
                identifier = rule.get('id')
                if not isinstance(identifier, str) or not identifier or identifier in seen_items:
                    raise ValueError('参考項目のidが欠落または重複しています')
                seen_items.add(identifier)
                item = _json_value(dict(rule))
                item.update(affects_prediction=False, validated=False)
                items.append(item)
            if not items:
                continue
            if source_id in seen_sources:
                raise ValueError('同じsource_idの参考資料が重複しています')
            text = _original_text(base, meta.get('original'))
            reference = _json_value(dict(meta))
            reference.update(source_id=source_id, title=meta.get('title') or source_id,
                             rule_file=str(path.relative_to(base)), original_text=text,
                             items=items, reference_only=True, affects_prediction=False, validated=False)
            result['references'].append(reference)
            seen_sources.add(source_id)
        except (OSError, ValueError, TypeError, KeyError) as error:
            result['warnings'].append({'rule_file': str(path.relative_to(base)), 'reason': str(error)})
    return result
