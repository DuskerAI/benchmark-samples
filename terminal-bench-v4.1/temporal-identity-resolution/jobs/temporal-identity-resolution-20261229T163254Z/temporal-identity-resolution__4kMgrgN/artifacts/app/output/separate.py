"""Conditional products of books when the channels distinguish all futures."""
from collections import Counter
from functools import cache
from itertools import product
from math import prod
from diagram import Diagram, pair_indices
from reserve import project


def independent(req, futures, plan, required):
    w = len(futures)
    n = plan.n
    order = sorted(plan.pub, key=plan.pub.get)
    position = {q:i for i,q in enumerate(order)}
    dispatch = {futures[0].d.qindex[q] for q in req['dispatch']}
    h = [i for i,q in enumerate(order) if q in dispatch]
    body = {q:j for j,q in enumerate(q for q in order if q not in dispatch)}
    body_order = [body[q] for q in sorted(body)]
    relabel = {position[q]:v for q,v in body.items()}
    shift = n+1
    mask = (1 << shift)-1
    # Encode a histogram of excess costs in one terminal. A coefficient
    # never exceeds the number of public words in a single scenario.
    releases, headings, roots = [], [], []
    for s in futures:
        d = Diagram(n)
        root = s.release(d, position, required=required)
        releases.append((d, root))
        z = d.map(root, lambda t: -(1 << ((-t-1)*shift)) if t else 0)
        hd, u = project(d, z, h, weighted=True)
        headings.append(hd)
        roots.append(u)

    joint = Diagram(len(h))
    terminal = {}
    stats = [None]
    @cache
    def combine(states):
        if not all(states):
            return 0
        level = min((d.var[u] for d,u in zip(headings,states) if u > 0), default=len(h))
        if level == len(h):
            if states not in terminal:
                hist = [[(k, ((-u) >> (k*shift)) & mask) for k in range(s.slack+1)
                         if ((-u) >> (k*shift)) & mask] for s,u in zip(futures,states)]
                counts = [sum(x for k,x in a) for a in hist]
                terminal[states] = -len(stats)
                stats.append((hist, counts, prod(counts)))
            return terminal[states]
        a,b = [],[]
        for d,u in zip(headings,states):
            if u>0 and d.var[u] == level:
                a.append(d.low[u])
                b.append(d.high[u])
            else:
                a.append(u)
                b.append(u)
        return joint.node(level, combine(tuple(a)), combine(tuple(b)))

    root = combine(tuple(roots))
    combine.cache_clear()
    capacity, fronts = Counter(), Counter()
    changes = [0]*(1 << w)
    for t, mult in joint.hist(root).items():
        hist, counts, size = stats[-t]
        capacity[size] += mult
        for choices in product(*hist):
            v = tuple(q[0] for q in choices)
            fronts[v] += mult * prod(q[1] for q in choices)
        for change in range(1, 1 << w):
            changes[change] += mult*size*prod(x-1 for j,x in enumerate(counts) if change >> j & 1)//2

    def pick(ticket):
        lo, hi = ticket['low'], ticket['high']
        bits = joint.unrank(root, ticket['index'], plan.order,
                            lambda t: int(bool(t) and lo <= stats[-t][2] <= hi))
        if bits is None:
            return None
        heading = ''.join(str(bits[i]) for i in plan.order)
        hist, counts, size = stats[-joint.eval(root,bits)]
        alt = ticket['alternate']
        backup = None
        if alt < size*(size-1)//2:
            backup = [dict(book=[],front=[[]]) for _ in range(2)]
            ranks = list(pair_indices(size,alt))
            block = size
            assignments = dict(zip(h, bits))
            for j,(d,x) in enumerate(releases):
                block //= counts[j]
                dst = Diagram(len(body))
                y = d.restrict(x, assignments, dst, relabel)
                for u,entry in enumerate(backup):
                    k,ranks[u] = divmod(ranks[u], block)
                    word = dst.unrank(y, k, body_order)
                    entry['front'][0].append(-dst.eval(y,word)-1)
                    full = assignments | {i: word[r] for i,r in relabel.items()}
                    entry['book'].append(''.join(str(full[position[q]]) for q in range(n)))
        return dict(heading=heading,count=size,backup=backup)
    return dict(capacity=sorted(capacity.items()),fronts=[[[v],c] for v,c in sorted(fronts.items())],
                changes=changes,picks=[pick(t) for t in req['tickets']])
