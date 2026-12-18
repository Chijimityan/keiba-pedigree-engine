"""JRA平地GⅠの比較用。2頭から別々に流し、第1軸の相手5頭目だけ別の基準でも記録する。"""
import datetime as dt
import json
from functools import lru_cache

import grade_filter
import grade_patterns as gp
import pnl

VERSION = 'g1-dual-20261217-v1'
SOURCE = 'g1-second-20261217-v1'
PATH = gp.ROOT / 'data/models/g1_second.json'


@lru_cache(maxsize=1)
def _model():
    return json.loads(PATH.read_text(encoding='utf-8'))


def second_rules(ctx):
    """前年分まで揃った同一重賞・コースだけに限定。欠測は通常の比較を妨げない。"""
    event = gp.match(ctx)
    if not event or event['grade'] != 'GI' or event['venue'] != ctx.get('venue'):
        return None
    source = _model()
    item = source['events'][event['key']]
    day = dt.date.fromisoformat(ctx['date'])
    if (source['version'] != SOURCE or item['signature'] != grade_filter.signature(event)
            or item['through'] != event['through']
            or dt.date.fromisoformat(item['through']).year + 1 != day.year):
        return None
    rules = item['rules']
    if not isinstance(rules, dict) or any(
            not name or not isinstance(v, list) or len(v) != 2
            or any(type(t) is not int for t in v)
            or not 0 < v[0] <= v[1] or 5*v[0] < 4*v[1] for name,v in rules.items()):
        return None
    return rules


def fifth(ordered, values, rules, strength):
    """上位4頭は動かさず、残りを2着馬条件の未達数、補正した3着内順位、人気で比較。"""
    available = {n:v for n,v in rules.items()
                 if all(type(values[k].get(n)) is bool for k in ordered)}
    used, _ = gp.distinct_rules(available)
    if not used:
        return None
    misses = {k:[n for n in used if not values[k][n]] for k in ordered[5:]}
    priority = sorted(misses, key=strength.get)
    pick = min(priority, key=lambda k:len(misses[k]))
    return dict(source=SOURCE, pick=pick, used=used, omitted=[n for n in rules if n not in available],
                misses=misses, priority=priority)


def pairs(ordered, kind):
    """各行は券種、軸key、相手key、100円単位の口数。A-Bは第1軸側の1点だけ。"""
    a, b = ordered[:2]
    left = [[kind, a, k, u] for k,u in zip(ordered[1:6], (40,40,20,20,20), strict=True)]
    right = [['馬連', b, k, u] for k,u in zip(ordered[2:6], (30,10,10,10), strict=True)]
    return left + right


def build(ordered, kind, runners, factors, ctx, basis):
    if len(ordered) < 6 or kind not in ('馬単','馬連','ワイド') or pnl.G1_RACE_YEN != 20000:
        return None
    plan = dict(version=VERSION, budget=pnl.G1_RACE_YEN, pairs=pairs(ordered, kind))
    try:
        rules = second_rules(ctx)
        if rules and len(ordered) > 6:
            values = {h['key']:gp.facts(h, ctx, rules) for h in runners}
            ranked = sorted(runners, key=lambda h:h['win_ninki'])
            _, top3 = basis(ranked)
            strength = {h['key']:(-round(top3[f'{i:02}']*factors[h['key']], 12), h['win_ninki'])
                        for i,h in enumerate(ranked)}
            choice = fifth(ordered, values, rules, strength)
            if choice:
                plan['second'] = choice
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ArithmeticError, IndexError):
        # 履歴・条件が揃わない場合、2着候補の入れ替えを記録しない。
        pass
    return plan


def _valid_choice(choice, keys):
    if not isinstance(choice, dict) or choice.get('source') != SOURCE:
        return False
    used, misses, pick = (choice.get(x) for x in ('used', 'misses', 'pick'))
    priority = choice.get('priority')
    if (not isinstance(priority, list) or not all(isinstance(k, str) for k in priority)
            or len(priority) != len(keys) - 5 or set(priority) != set(keys[5:])
            or not isinstance(used, dict) or not used or not isinstance(misses, dict)
            or set(misses) != set(keys[5:]) or pick not in keys[5:]):
        return False
    for names in misses.values():
        if (not isinstance(names, list) or not all(isinstance(n, str) and n in used for n in names)
                or len(names) != len(set(names))):
            return False
    return pick == min(priority, key=lambda k:len(misses[k]))


def settle(ordered, kind, result):
    """全出走馬・発走前保存・両券種の公式払戻を照合済みの時だけ呼ぶ。過去の選択を補わない。"""
    head = ordered[0]['md_forecast']['spread_check']
    plan = head.get('dual_trial')
    nums = {h['key']:str(h['umaban']) for h in ordered}
    keys = list(nums)
    if (head['width'] != 5 or len(keys) < 6 or not isinstance(plan, dict)
            or plan.get('version') != VERSION or type(plan.get('budget')) is not int
            or plan['budget'] != pnl.G1_RACE_YEN or plan.get('pairs') != pairs(keys, kind)
            or any(type(row[3]) is not int for row in plan['pairs'])):
        return None
    paid = []
    for ticket, a, b, units in plan['pairs']:
        value = pnl.judge(ticket, (nums[a], nums[b]), units, result)
        if value['status'] not in ('hit', 'miss'):
            return None
        paid.append(value['payout'])
    out = dict(dual=sum(paid), side=sum(paid[5:]))
    choice = plan.get('second')
    if _valid_choice(choice, keys):
        value = pnl.judge(kind, (nums[keys[0]], nums[choice['pick']]), 20, result)
        if value['status'] in ('hit', 'miss'):
            out.update(delta=value['payout']-paid[4], changed=choice['pick'] != keys[5])
    return out
