"""Evaluate submitted commitments directly. There is no golden list of indices."""
import hashlib
import json
from pathlib import Path

import align_districts
import docket_districts
import screen_districts


DESKS = {'align':align_districts, 'screen':screen_districts, 'docket':docket_districts}


def batches(encode):
    path = Path(__file__).with_name('commitments.json')
    limits = json.loads(path.read_text())
    for desk, source in DESKS.items():
        names, orders = [], []
        for name, data in source.cases():
            entry = limits.pop(name)
            if entry['sha256'] != hashlib.sha256(encode(data)).hexdigest():
                raise RuntimeError(f'uncertified field order: {desk}.{name}')
            names.append(name.removeprefix(desk+'_'))
            orders.append(dict(data,target=entry['target']))
        yield names, {'desk':desk, 'orders':orders}
    if limits:
        raise RuntimeError('unmatched field commitments')


def assess(desk, order, choice):
    if not isinstance(choice, list) or not all(type(i) is int for i in choice):
        return 'expected a list of integer indices', None
    extent = {'align':'flow', 'screen':'groups', 'docket':'plans'}[desk]
    size = len(order[extent])
    if any(i < 0 or i >= size for i in choice):
        return 'invalid index', None
    if len(set(choice)) != len(choice):
        return 'duplicate index', None
    if desk == 'align':
        if len(choice) != size:
            return 'crosswalk incomplete', None
        flow, distance = order['flow'], order['distance']
        cost = sum(row[j] for row,j in zip(order['fees'],choice))
        for i, a in enumerate(choice):
            cost += sum(flow[i][j]*distance[a][choice[j]] for j in range(i))
        return None, cost
    if desk == 'screen':
        picked = [0]*len(order['quota'])
        for i in choice:
            picked[order['groups'][i]] += 1
        if picked != order['quota']:
            return 'group quota mismatch', None
        outcomes = []
        for outage in order['losses']:
            live = set(choice).difference(outage)
            outcomes.append(sum(weight for weight,k,tests in order['pairs']
                                if len(live.intersection(tests)) >= k))
        return None, min(outcomes)
    rows, recipients = set(), set()
    gross = 0
    for i in choice:
        benefit, claims, customers = order['plans'][i]
        if not rows.isdisjoint(claims):
            return 'reused source record', None
        gross += benefit
        rows.update(claims)
        recipients.update(customers)
    return None, gross - sum(order['fees'][i] for i in recipients)


def grade_batch(names, request, answer, blocked, audit):
    desk = request['desk']
    choices = answer.get('decisions')
    valid = isinstance(choices, list)
    complete = valid and len(choices) == len(names) and answer.keys() == {'decisions'}
    reason = 'blocked: ' + blocked if blocked else None
    yield desk + '.response', None if complete else reason or 'expected one decision per order'
    metric = {'align':'cost', 'screen':'guarantee', 'docket':'net'}[desk]
    for i,(name, order) in enumerate(zip(names, request['orders'], strict=True)):
        key = f'{desk}.{name}'
        choice = choices[i] if valid and i < len(choices) else None
        error, value = assess(desk, order, choice)
        error = reason or error
        yield key + '.legal', error
        target = order['target']
        if error:
            message = 'blocked: illegal decision' if not reason else reason
        else:
            audit[key] = dict(decision=choice, value=value, target=target)
            ok = value <= target if desk == 'align' else value >= target
            message = None if ok else f'{metric} {value}, target {target}'
        yield key + '.' + metric, message
