"""Allocate a desk's time to orders that still need improvement."""
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED


def score(desk, o, decision):
    s = set(decision)
    assert len(s) == len(decision)
    if desk == 'align':
        n = len(o["fees"])
        assert s == set(range(n))
        return -sum(o["fees"][i][p]+sum(o["flow"][i][j]*o["distance"][p][decision[j]]
                                          for j in range(i)) for i, p in enumerate(decision))
    if desk == 'screen':
        groups = o["groups"]
        counts = [0]*len(o["quota"])
        for i in s:
            assert 0 <= i < len(groups)
            counts[groups[i]] += 1
        assert counts == o["quota"]
        totals = []
        for lost in o["losses"]:
            kept = s.difference(lost)
            total = 0
            for w, k, tests in o["pairs"]:
                for t in tests:
                    if t in kept:
                        k -= 1
                        if not k:
                            total += w
                            break
            totals.append(total)
        return min(totals)
    taken, customers = set(), set()
    benefit = 0
    for i in s:
        assert 0 <= i < len(o["plans"])
        v, rows, c = o["plans"][i]
        assert taken.isdisjoint(rows)
        taken.update(rows)
        customers.update(c)
        benefit += v
    return benefit-sum(o["fees"][c] for c in customers)


def decisions(desk, orders, deadline):
    if desk == 'align':
        from align import Solver
    elif desk == 'screen':
        from screen import Solver
    else:
        from docket import Solver
    solvers = [Solver(o, 37109+i*73) for i, o in enumerate(orders)]
    targets = [(-o["target"] if desk == 'align' else o["target"]) for o in orders]
    best = [(score(desk, o, s.initial), s.initial) for s, o in zip(solvers, orders)]
    # Jobs are short. Jobs for one order may run concurrently on both CPUs
    # when the other orders have met their bounds.
    elapsed = [0.]*len(orders)
    busy = [set() for _ in orders]
    attempts = [0]*len(orders)
    pending = {}
    def job(s, slot, attempt):
        start = time.monotonic()
        candidate = s.step(slot, attempt, deadline)
        return candidate, time.monotonic()-start
    with ThreadPoolExecutor(max_workers=2) as executor:
        while True:
            while len(pending) < 2 and time.monotonic() < deadline:
                available = [i for i, (value, _) in enumerate(best) if value < targets[i] and len(busy[i]) < 2]
                if not available:
                    break
                i = min(available, key=lambda x:(len(busy[x]), elapsed[x], x))
                slot = int(0 in busy[i])
                busy[i].add(slot)
                fut = executor.submit(job, solvers[i], slot, attempts[i])
                pending[fut] = i, slot
                attempts[i] += 1
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for fut in done:
                i, slot = pending.pop(fut)
                candidate, duration = fut.result()
                busy[i].remove(slot)
                elapsed[i] += min(2.0, duration)
                if candidate is not None:
                    decision = list(map(int, candidate))
                    val = score(desk, orders[i], decision)
                    if val > best[i][0]:
                        best[i] = val, decision
    return [x for _, x in best]
