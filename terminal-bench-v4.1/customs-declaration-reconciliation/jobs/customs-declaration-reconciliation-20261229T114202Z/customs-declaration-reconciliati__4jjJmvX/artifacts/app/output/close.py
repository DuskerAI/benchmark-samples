"""South Quay valuation, preference filing and treasury account."""
from collections import Counter, defaultdict
import json
import sys

from claims import settle


def nearest(a, b):
    q, r = divmod(a, b)
    return q + int(2 * r > b or (2 * r == b and q % 2 == 1))


def instruments(notices, day):
    latest = {}
    for n in notices:
        if n['posted'] > day or n['status'] not in ('accepted', 'withdrawn'):
            continue
        k = n['key']
        if k not in latest or latest[k]['rev'] < n['rev']:
            latest[k] = n
    active = defaultdict(list)
    for n in latest.values():
        if n['status'] == 'accepted':
            active[n['type']].append(n)
    for kind in ('fx', 'tariff', 'price', 'proof'):
        active[kind].sort(key=lambda n: (n['rank'], n['posted'], n['key']), reverse=True)
    return active


def select(pool, landing, **criteria):
    return next((n for n in pool
                 if n['from'] <= landing <= n['to']
                 and all(n[k] == v for k, v in criteria.items())), None)


def merchandise(key, line, fact, active):
    _, count, day, _, _ = fact
    price = select(active['price'], day, line=key)
    charge = price['value'] if price else line['price']
    value = 0 if line['kind'] == 'warranty' else count * charge
    if line['kind'] in ('warranty', 'exchange'):
        prev = 0
        for end, unit_price in line['runs']:
            value += (min(end, count) - prev) * unit_price
            if end >= count:
                break
            prev = end
    for n in active['rebate']:
        if n['line'] == key:
            size = min(n['hi'], count) - max(n['lo'], 1) + 1
            value -= max(size, 0) * n['each']
    return max(value, 0)


def split(rows, facts, field, total, weights):
    denom = sum(weights.values())
    if not denom:
        weights = dict.fromkeys(weights, 1)
        denom = len(weights)
    rank = []
    left = total
    for key, weight in weights.items():
        amount, rem = divmod(total * weight, denom)
        rows[key][field] = amount
        left -= amount
        rank.append((-rem, facts[key][0], key))
    for _, _, key in sorted(rank)[:left]:
        rows[key][field] += 1


def returns(key, fact, day, pool):
    _, count, landing, condition, seal = fact
    units = set()
    if condition != 'X':
        for n in pool:
            if (n['line'] == key and landing <= n['out'] <= min(day, landing + 14)
                    and (n['mode'] == 'recall' or seal and n['mode'] == 'export')):
                units.update(range(max(n['lo'], 1), min(n['hi'], count) + 1))
    return units


def assess(taxable, count, rate, returned, label, strip, cut):
    head = nearest(taxable * strip, count)
    duty = refund = 0
    for offset, length, value, bp in (
            (0, strip, head, max(0, rate - cut)),
            (strip, count - strip, taxable - head, rate)):
        if length:
            charged = nearest(value * bp, 10000)
            duty += charged
            for j in returned:
                if offset < j <= offset + length:
                    k = j - offset
                    refund += nearest(charged * k, length) - nearest(charged * (k - 1), length)
    return dict(permit=label, strip=strip, duty=duty, refund=refund, net=duty-refund)


def filing(book, day, priority, previous):
    lines, facts = book['lines'], book['facts']
    active = instruments(book['notices'], day)
    permits = {n['name']: n for n in active['permit']}
    caps = [permits[p]['cap'] if p in permits else 0 for p in 'KR']
    rows, choices = {}, {}
    groups = Counter()
    loads = defaultdict(dict)
    for k, line in lines.items():
        sailing = k.split('/')[0]
        count, grade = facts[k][1], facts[k][3]
        if grade != 'X':
            groups[sailing, line['family'], line['origin']] += count
        loads[sailing][k] = count * line['mass']
        rows[k] = dict(merch=merchandise(k, line, facts[k], active))
    for sailing, weights in loads.items():
        voyage = book['sailings'][sailing]
        split(rows, facts, 'freight', voyage['freight'], weights)
        split(rows, facts, 'insurance', voyage['insurance'],
              {k: rows[k]['merch'] for k in weights})
        for k in weights:
            row = rows[k]
            line = lines[k]
            family, origin = line['family'], line['origin']
            _, count, when, grade, seal = facts[k]
            fx = select(active['fx'], when, currency=voyage['currency'])
            amount = row['merch'] + row['freight'] + row['insurance']
            border = nearest(amount * fx['num'], fx['den'])
            taxable = 0 if grade == 'X' else nearest(border * 3, 5) if grade == 'W' else border
            sched = select(active['tariff'], when, family=family)
            large = groups[sailing, family, origin] >= sched['threshold']
            code, rate = sched['large' if large else 'small']
            proof = next((n for n in active['proof']
                          if n['origin'] == origin and n['family'] in ('*', family)
                          and n['from'] <= when <= n['to']), None)
            returned = returns(k, facts[k], day, active['return'])
            row.update(border=border, taxable=taxable, code=code,
                       proof=proof['key'] if proof else None, returns=len(returned))
            choices[k] = {}
            for j, p in enumerate('KR-'):
                if p == '-':
                    size = cut = 0
                else:
                    if p not in permits or not proof or p not in proof['allows']:
                        continue
                    if p == 'K' and (not seal or grade == 'X') or p == 'R' and grade != 'C':
                        continue
                    size = min(count, line['lot'], permits[p]['limit'])
                    if size > caps[j]:
                        continue
                    cut = permits[p]['cut']
                choices[k][j] = assess(taxable, count, rate, returned, p, size, cut)

    result = settle(lines, rows, choices, previous, priority, caps, active['bond'])
    used = [0, 0]
    for k, row in rows.items():
        row['change'] = row['net'] - previous.get(k, {}).get('net', 0)
        if row['permit'] != '-':
            used['KR'.index(row['permit'])] += row['strip']
    totals = [sum(r[f] for r in rows.values())
              for f in ('border', 'taxable', 'duty', 'refund', 'net', 'change')]
    return dict(day=day, rows=rows, totals=totals, used=used, **result)


def close(book):
    facts = book['facts']
    priority = sorted(facts, key=lambda k: (facts[k][2], k.split('/')[0], facts[k][0], k))
    receipts = Counter()
    for day, amount in book['cash']:
        receipts[day] += amount
    previous = {}
    reports, lots = [], []
    deposit = late = 0
    for day in range(1, book['filings'][-1] + 1):
        deposit += receipts[day]
        if day in book['filings']:
            report = filing(book, day, priority, previous)
            previous = report['rows']
            for k, row in previous.items():
                credit = -row['change']
                if credit <= 0:
                    continue
                for lot in reversed(lots):
                    if lot[0] == k:
                        take = min(lot[2], credit)
                        lot[2] -= take
                        credit -= take
                        if not credit:
                            break
                deposit += credit
            for k in priority:
                change = previous[k]['change']
                if change > 0:
                    lots.append([k, day, change])
        for lot in lots:
            if not deposit:
                break
            take = min(deposit, lot[2])
            lot[2] -= take
            deposit -= take
        lots = [lot for lot in lots if lot[2]]
        overdue = sum(unpaid for _, raised, unpaid in lots if raised <= day - 3)
        late += nearest(7 * overdue, 10000)
        if day in book['filings']:
            report.update(open=[lot.copy() for lot in lots], deposit=deposit, late=late)
            reports.append(report)
    return {'filings': reports}


if __name__ == '__main__':
    json.dump(close(json.load(sys.stdin)), sys.stdout, separators=(',', ':'))
