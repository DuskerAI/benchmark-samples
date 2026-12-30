"""Shared time management and independent exact scoring of field orders."""
import time
from concurrent.futures import ThreadPoolExecutor


def score(desk, order, decision):
    if desk == 'align':
        p, f, d, c = decision, order['flow'], order['distance'], order['fees']
        assert sorted(p) == list(range(len(f)))
        return sum(c[i][x] + sum(f[i][j] * d[x][p[j]] for j in range(i))
                   for i, x in enumerate(p))
    assert len(set(decision)) == len(decision)
    if desk == 'screen':
        bought = set(decision)
        counts = [0] * len(order['quota'])
        for i in decision:
            counts[order['groups'][i]] += 1
        assert counts == order['quota']
        def revenue(lost):
            live = bought.difference(lost)
            return sum(w for w, k, tests in order['pairs'] if len(live.intersection(tests)) >= k)
        return min(map(revenue, order['losses']))
    used, active = set(), set()
    gross = 0
    for i in decision:
        value, rows, customers = order['plans'][i]
        assert not used.intersection(rows)
        used.update(rows)
        active.update(customers)
        gross += value
    return gross - sum(order['fees'][j] for j in active)


def decisions(req):
    stop = time.monotonic() + 172
    desk = req['desk']
    if desk == 'align':
        from align import Search
    elif desk == 'screen':
        from screen import Search
    else:
        from docket import Search
    orders = req['orders']
    jobs = [Search(o, 1763 + k * 179) for k, o in enumerate(orders)]
    pending = list(jobs)
    with ThreadPoolExecutor(max_workers=2) as pool:
        # Return unused search time to the other orders as soon as the
        # independent checker confirms a target.
        sweep = 0
        while pending and time.monotonic() < stop:
            for job in list(pending):
                left = stop - time.monotonic()
                if left <= 0:
                    break
                duration = min(left, 0.8 if sweep == 0 else 3.0, max(0.12, left / len(pending)))
                if not job.done:
                    job.advance(pool, duration)
                if job.done:
                    value = score(desk, job.order, job.answer)
                    assert value <= job.order['target'] if desk == 'align' else value >= job.order['target']
                    pending.remove(job)
            sweep += 1
    return [job.answer for job in jobs]
