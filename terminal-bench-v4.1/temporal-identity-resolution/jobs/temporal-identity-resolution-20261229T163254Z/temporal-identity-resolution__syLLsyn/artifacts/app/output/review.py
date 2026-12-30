"""Appeals with simultaneously suspended providers."""
from collections import defaultdict
from diagrams import DD
from ledger import INF


class Costs:
    """An edge-valued diagram stores the common minimum outside each node.

    Each reference is (offset, node). Normalization lets a large sum of
    independent penalties share all its tails even when the sums are distinct.
    """
    def __init__(self, n):
        self.nodes = [(n, None, None)]
        self.unique = {}
        self.maxima = [0]
        self.sums = {}
        self.mins = {}
        self.diffs = {}

    def node(self, i, low, high):
        if low == high:
            return low
        a, l = low
        b, h = high
        base = min(a, b)
        key = (i, (a - base, l), (b - base, h))
        v = self.unique.get(key)
        if v is None:
            v = self.unique[key] = len(self.nodes)
            self.nodes.append(key)
            self.maxima.append(max(a + self.maxima[l], b + self.maxima[h]) - base)
        return base, v

    def add(self, x, y):
        a, u = x
        b, v = y
        if a == INF or b == INF:
            return INF, 0
        if not u or not v:
            return a + b, u or v
        if u > v:
            u, v = v, u
        key = (u, v)
        result = self.sums.get(key)
        if result is None:
            i, l, h = self.nodes[u]
            j, r, s = self.nodes[v]
            if i < j:
                r = s = (0, v)
            if j < i:
                l = h = (0, u)
            result = self.sums[key] = self.node(min(i, j), self.add(l, r), self.add(h, s))
        return a + b + result[0], result[1]

    def minimum(self, x, y):
        if x > y:
            x, y = y, x
        a, u = x
        b, v = y
        if u == v or a + self.maxima[u] <= b:
            return x
        diff = b - a
        key = (u, v, diff)
        w = self.mins.get(key)
        if w is None:
            i, l, h = self.nodes[u]
            j, r, s = self.nodes[v]
            if i < j:
                r = s = (0, v)
            if j < i:
                l = h = (0, u)
            low = self.minimum(l, (r[0] + diff, r[1]))
            high = self.minimum(h, (s[0] + diff, s[1]))
            w = self.mins[key] = self.node(min(i, j), low, high)[1]
        return a, w

    def relative(self, x, y):
        """Subtract a pointwise finite common offset."""
        a, u = x
        b, v = y
        if a == INF:
            return x
        if not v or u == v:
            return a - b, 0 if u == v else u
        key = u, v
        z = self.diffs.get(key)
        if z is None:
            i, l, h = self.nodes[u]
            j, r, s = self.nodes[v]
            if i < j:
                r = s = (0, v)
            if j < i:
                l = h = (0, u)
            z = self.diffs[key] = self.node(min(i, j), self.relative(l, r), self.relative(h, s))
        return a - b + z[0], z[1]

    def within(self, dd, claimed, base, slack):
        memo = {}

        def visit(u, v, delta):
            # delta = claimed offset - unrestricted offset - slack
            if delta == INF or delta > self.maxima[v]:
                return 0
            if u == v:
                return -1 if delta <= 0 else 0
            if delta + self.maxima[u] <= 0:
                return -1
            key = (u, v, delta)
            if key not in memo:
                i, l, h = self.nodes[u]
                j, r, s = self.nodes[v]
                if i < j:
                    r = s = (0, v)
                if j < i:
                    l = h = (0, u)
                memo[key] = dd.node(min(i, j),
                                    visit(l[1], r[1], delta + l[0] - r[0]),
                                    visit(h[1], s[1], delta + h[0] - s[0]))
            return memo[key]

        result = visit(claimed[1], base[1], claimed[0] - base[0] - slack)
        memo.clear()
        return result


def successes(snap, order, mask, bits, graph, votes):
    d = snap.d
    pos = {p: i for i, p in enumerate(order)}
    ev = Costs(len(order))
    zero, inf = (0, 0), (INF, 0)
    costs = [[ [zero] * n for _ in range(len(snap.edge[u]) + 1)]
             for u, n in enumerate(snap.sizes)]
    for eid, _, u, masks, penalty in votes:
        price = (penalty, 0)
        for i in sorted((pos[p] for p in snap.by_provider.get(eid, ())), reverse=True):
            price = ev.node(i, price, zero)
        for b, mismatch in enumerate(masks):
            row = costs[u][-1 if len(masks) == 1 else b]
            while mismatch:
                x = mismatch & -mismatch
                a = x.bit_length() - 1
                row[a] = ev.add(row[a], price)
                mismatch -= x
    out = [None] * d.m
    for u in d.bottom:
        scores = []
        for filtered in range(2):
            if filtered and not (mask & d.submask[u]):
                scores.append(scores[0])
                continue
            table = costs[u][-1].copy()
            if filtered:
                for a, label in enumerate(snap.labels[u]):
                    if (label ^ bits) & mask & snap.localmask[u]:
                        table[a] = inf
            for c in d.children[u]:
                table = [ev.add(x, y) for x, y in zip(table, out[c][filtered])]
            values = []
            for edge in costs[u][:-1]:
                v = inf
                for local, cross in zip(table, edge):
                    v = ev.minimum(v, ev.add(local, cross))
                values.append(v)
            scores.append(values)
        if u:
            # Only differences between choices cross the boundary. Remove
            # the entire provider-dependent common contribution here.
            base = inf
            for value in scores[0]:
                base = ev.minimum(base, value)
            free = [ev.relative(v, base) for v in scores[0]]
            if scores[0] is scores[1]:
                claimed = free
            else:
                # An excess already over slack for a fixed parent can never
                # improve the global answer for that suspension.
                claimed = [ev.minimum(ev.relative(v, base), (a + snap.slack + 1, k))
                           for v, (a, k) in zip(scores[1], free)]
            scores = [free, claimed]
        out[u] = scores
        if len(ev.sums) + len(ev.mins) + len(ev.diffs) > 500000:
            ev.sums.clear()
            ev.mins.clear()
            ev.diffs.clear()
    return ev.within(graph, out[0][1][0], out[0][0][0], snap.slack)


def swings(g, root, order):
    # Evaluate generating polynomials in base 2**(n+1). No coefficient can
    # carry. At each decision, intersect its two continuations on the SAME
    # remaining provider choices, then multiply by paths to that decision.
    n = g.n
    x = 1 << (n + 1)
    free = [(1 + x) ** i for i in range(n + 1)]
    memo = {}

    def common(a, b, start):
        if not a or not b:
            return 0
        if a > b:
            a, b = b, a
        i = min(g.top(a), g.top(b))
        if i == n:
            return free[n - start]
        key = a, b
        if key not in memo:
            l, h = g.split(a, i)
            r, s = g.split(b, i)
            memo[key] = common(l, r, i + 1) + x * common(h, s, i + 1)
        return memo[key] * free[i - start]

    prefixes = defaultdict(int)
    prefixes[root] = free[g.top(root)]
    result = {}

    def array(poly):
        return [(poly >> (k * (n + 1))) & (x - 1) for k in range(n)]

    for i, bucket in enumerate(g.levels(root)):
        opens = closes = 0
        for v in bucket:
            _, l, h = g.nodes[v]
            prefix = prefixes.pop(v)
            both = common(l, h, i + 1)
            opens += prefix * (common(-1, h, i + 1) - both)
            closes += prefix * (common(-1, l, i + 1) - both)
            prefixes[l] += prefix * free[g.top(l) - i - 1]
            prefixes[h] += prefix * x * free[g.top(h) - i - 1]
        result[order[i]] = [array(opens), array(closes)]
    memo.clear()
    return result


def review(snap, spec):
    d = snap.d
    mask, bits = d.claims(spec['claims'])
    # A component untouched by the claims contributes the same optimum to
    # both costs for each fixed suspension. This remains true for a provider
    # who also attests votes in another component.
    touched = set()
    for q in spec['claims']:
        question = d.public[d.qidx[q]]
        touched.add(question['x'])
        if not question['y'].startswith('@'):
            touched.add(question['y'])
    active = {v[0] for v in snap.votes}
    neighbors = defaultdict(set)
    locations = {}
    for e in d.req['evidence']:
        if e['id'] in active:
            x, y = e['x'], e['y']
            locations[e['id']] = x
            if not y.startswith('@'):
                neighbors[x].add(y)
                neighbors[y].add(x)
    todo = list(touched)
    while todo:
        for y in neighbors[todo.pop()]:
            if y not in touched:
                touched.add(y)
                todo.append(y)
    votes = [v for v in snap.votes if locations[v[0]] in touched]
    occurrences = defaultdict(list)
    for eid, _, u, _, _ in votes:
        for p in snap.by_provider.get(eid, ()):
            occurrences[p].append(u)
    order = sorted(spec['providers'], key=lambda p: (
        min(occurrences[p], default=INF), -max(occurrences[p], default=-1), p))
    g = DD(len(order))
    if any(all((x ^ bits) & mask & snap.localmask[u] for x in choices)
           for u, choices in enumerate(snap.labels)):
        root = 0
    elif not occurrences:
        root = -1 if snap.evaluator()(mask, bits) <= snap.slack else 0
    else:
        root = successes(snap, order, mask, bits, g, votes)
    return dict(accepted=g.by_size(root), minimal=g.by_size(g.minimal(root)),
                swings=swings(g, root, order))
