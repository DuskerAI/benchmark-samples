"""Couple releases through pinned transaction owners and gated observations."""
from functools import cache
from itertools import combinations

from diagrams import DD, pair_ranks, word


def pareto(a, b):
    if a == b:
        return a
    points = []
    for v in sorted(set(a).union(b)):
        if not any(all(x <= y for x,y in zip(u, v)) for u in points):
            points.append(v)
    return tuple(points)


def build(d, futures, req):
    W = len(futures)
    pins = set(req['pins'])
    dispatch = {d.pos[name] for name in req['dispatch']}
    cols = [[None]*d.n for _ in futures]
    # Variables shared by scenarios that are never distinguishable. Gated
    # distinctions between different classes are handled by implications.
    projected = []
    affected = []
    guards = []
    pin_items = [[] for _ in futures]
    for i, rows in enumerate(d.rows):
        for j in sorted(d.questions[i], key=lambda j: j not in dispatch):
            if j in dispatch:
                for col in cols:
                    col[j] = len(projected)
                projected.append(len(affected))
                affected.append(0)
                continue
            signals = req['channels'][d.public[j]['id']]
            classes = {}
            for w in range(W):
                signature = tuple(readings[w] for gate,b,readings in signals)
                if signature not in classes:
                    classes[signature] = len(projected)
                    projected.append(len(affected))
                    affected.append(0)
                k = cols[w][j] = classes[signature]
                affected[projected[k]] |= 1 << w
            for (a,x), (b,y) in combinations(classes.items(), 2):
                gates = set()
                for u, (gate, bit, readings) in enumerate(signals):
                    if a[u] != b[u]:
                        if gate is None:
                            break
                        gates.add((cols[0][d.pos[gate]], bit))
                else:
                    guards.append((x, y, gates))
        fields = [k for k,r in enumerate(rows) if r['id'] in pins]
        groups = [[tuple(s[k] for k in fields) for s in f.states[i]] for f in futures]
        common = set.intersection(*(set(group) for group in groups))
        width = max(0, len(common)-1).bit_length()
        code = {group: [(len(projected)+u, num >> u & 1) for u in range(width)]
                for num, group in enumerate(sorted(common))}
        projected.extend([None]*width)
        for w, group in enumerate(groups):
            pin_items[w].append([code.get(key) for key in group])

    raw = DD(len(projected))
    guard = 1
    for x, y, gates in reversed(guards):
        cond = raw.node(x, raw.bit(y, 0), raw.bit(y, 1))
        for gate, bit in gates:
            cond = raw.either(cond, raw.bit(gate, bit))
        guard = raw.both(guard, cond)
    roots = []
    for w, f in enumerate(futures):
        items = f.public_items(cols[w])
        for i, group in enumerate(pin_items[w]):
            for s, pin in enumerate(group):
                items[i][s] = items[i][s]+pin if pin is not None else None
        releases = f.release(raw, items)
        # 0 denotes impossible, otherwise the terminal is 1 + minimum excess.
        z = 0
        for k in reversed(range(len(releases))):
            if not z:
                z = raw.map(releases[k], lambda b: (k+1)*b)
            else:
                step = raw.apply(lambda a,b: k+1 if a else b)
                z = step(releases[k], z)
                step.clear()
        roots.append(z)
        raw.reset()
    out = DD(len(affected))
    merge = out.apply(pareto, sym=True, one=0)
    v, l, h = raw.v, raw.l, raw.h
    @cache
    def joint(nodes):
        if 0 in nodes:
            return 0
        level = min(v[x] for x in nodes)
        if level == raw.n:
            return out.term((tuple(l[x]-1 for x in nodes[1:]),))
        a = joint(tuple(l[x] if v[x] == level else x for x in nodes))
        b = joint(tuple(h[x] if v[x] == level else x for x in nodes))
        k = projected[level]
        return merge(a,b) if k is None else out.node(k,a,b)
    front = joint((guard, *roots))
    joint.cache_clear()
    merge.clear()
    cols = [[projected[x] for x in col] for col in cols]
    headings = [cols[0][j] for j in sorted(dispatch)]
    return out, front, cols, headings, affected


def paired_count(dd, root, free):
    """Ordered pairs whose differences are confined to free variables."""
    v, l, h, n = dd.v, dd.l, dd.h, dd.n
    log = [0]
    for i in range(n):
        log.append(log[-1]+1+(i in free))
    def follow(a, b, start):
        if not a or not b:
            return 0
        i = min(v[a], v[b])
        return (visit(a,b) if a <= b else visit(b,a)) << (log[i]-log[start])
    @cache
    def visit(a,b):
        i = min(v[a], v[b])
        if i == n:
            return 1
        a0, a1 = (l[a], h[a]) if v[a] == i else (a,a)
        b0, b1 = (l[b], h[b]) if v[b] == i else (b,b)
        count = follow(a0,b0,i+1)+follow(a1,b1,i+1)
        if i in free:
            count += follow(a0,b1,i+1)+follow(a1,b0,i+1)
        return count
    result = follow(root,root,0)
    visit.cache_clear()
    return result


def reserve(d, futures, req):
    from independent import independent
    result = independent(d, futures, req)
    if result is not None:
        return result
    W = len(futures)
    dd, front, cols, headings, affected = build(d, futures, req)
    hist = dd.hist(front)
    hist.pop(0, None)
    fronts = sorted(hist.items())
    law = dd.map(front, lambda x: int(bool(x)))
    tail = list(dict.fromkeys(x for col in cols for x in col if affected[x]))
    cap = dd.sum_out(law, set(tail))
    capacity = sorted((x, c >> len(tail)) for x,c in dd.hist(cap).items() if x)
    # Zeta transform over possible masks of differences, then invert.
    totals = {frozenset(): sum(hist.values()),
              frozenset(tail): sum(x*x*c for x,c in capacity)}
    changes = []
    for mask in range(1 << W):
        free = frozenset(i for i in tail if not (affected[i] & ~mask))
        if free not in totals:
            totals[free] = paired_count(dd, law, free)
        changes.append(totals[free])
    for w in range(W):
        for mask in range(1 << W):
            if mask & (1 << w):
                changes[mask] -= changes[mask ^ (1 << w)]
    changes[0] = 0
    changes = [v//2 for v in changes]

    def ticket(q):
        choices = dd.map(cap, lambda x: int(x > 0 and q['low'] <= x <= q['high']))
        picked = dd.pick(choices, headings, q['index'])
        if picked is None:
            return None
        bits = picked[0]
        fixed = dict(zip(headings, bits))
        count = dd.eval(cap, fixed)
        ranks = pair_ranks(count, q['alternate'])
        backup = None
        if ranks is not None:
            restricted = dd.fix(law, fixed)
            backup = []
            for k in ranks:
                vals = fixed.copy()
                vals.update(zip(tail, dd.pick(restricted, tail, k)[0]))
                book = [word(vals[x] for x in col) for col in cols]
                backup.append(dict(book=book, front=dd.eval(front, vals)))
        return dict(heading=word(bits), count=count, backup=backup)
    return dict(fronts=fronts, capacity=capacity, changes=changes, picks=[ticket(q) for q in req['tickets']])
