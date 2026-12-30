"""Provider review using min-plus functions of the suspension bits."""
from collections import defaultdict
from functools import cache
import gc
from diagrams import DD
from ledger import claims_bits


# Each function has a minimum offset and a residual diagram whose minimum
# is zero. A forbidden branch has no finite offset.
ZERO = (0, 0)
INF = (0, -1)


class Costs:
    def __init__(self, n):
        self.v = [n, n]
        self.l = [ZERO, INF]
        self.h = [ZERO, INF]
        self.upper = [0, None]
        self.tables = [{} for i in range(n)]
        self.mins, self.sums, self.subs = {}, {}, {}

    def node(self, i, a, b):
        if a == b:
            return a
        u = a[0] if b == INF else b[0] if a == INF else min(a[0], b[0])
        if u:
            if a != INF:
                a = (a[0]-u, a[1])
            if b != INF:
                b = (b[0]-u, b[1])
        key = a, b
        z = self.tables[i].get(key)
        if z is None:
            z = self.tables[i][key] = len(self.v)
            self.v.append(i)
            self.l.append(a)
            self.h.append(b)
            x, y = self.upper[a[1]] if a != INF else None, self.upper[b[1]] if b != INF else None
            self.upper.append(None if x is None or y is None else max(a[0]+x, b[0]+y))
        return u, z

    def combine(self, a, b, sub=False):
        if b == ZERO or a == INF or b == INF:
            return INF if b == INF else a
        if a == ZERO and not sub:
            return b
        u, x = a
        w, y = b
        base = u-w if sub else u+w
        if not y or (sub and x == y and self.upper[x] is not None):
            return base, 0 if sub and x == y else x
        if not sub:
            if not x:
                return base, y
            if x > y:
                x, y = y, x
        tab = self.subs if sub else self.sums
        key = x << 32 | y
        r = tab.get(key)
        if r is None:
            i = min(self.v[x], self.v[y])
            xa, xb = (self.l[x], self.h[x]) if self.v[x] == i else ((0,x), (0,x))
            ya, yb = (self.l[y], self.h[y]) if self.v[y] == i else ((0,y), (0,y))
            r = tab[key] = self.node(i, self.combine(xa, ya, sub), self.combine(xb, yb, sub))
        return r if r == INF or not base else (r[0]+base, r[1])

    def minimum(self, a, b):
        if a == INF:
            return b
        if b == INF:
            return a
        if a > b:
            a, b = b, a
        u, x = a
        w, y = b
        if x == y or (self.upper[x] is not None and u + self.upper[x] <= w):
            return a
        w -= u
        key = x, y, w
        r = self.mins.get(key)
        if r is None:
            i = min(self.v[x], self.v[y])
            xa, xb = (self.l[x], self.h[x]) if self.v[x] == i else ((0,x), (0,x))
            ya, yb = (self.l[y], self.h[y]) if self.v[y] == i else ((0,y), (0,y))
            if w:
                if ya != INF:
                    ya = (w+ya[0], ya[1])
                if yb != INF:
                    yb = (w+yb[0], yb[1])
            r = self.mins[key] = self.node(i, self.minimum(xa, ya), self.minimum(xb, yb))
        return r if not u else (r[0]+u, r[1])

    def test(self, a, limit, dd):
        @cache
        def visit(x, budget):
            if x == -1 or budget < 0:
                return 0
            if self.upper[x] is not None and self.upper[x] <= budget:
                return 1
            u, left = self.l[x]
            w, right = self.h[x]
            return dd.node(self.v[x], visit(left, budget-u), visit(right, budget-w))
        return visit(a[1], limit-a[0])


def decision(d, snap, claims, providers):
    # Group variables by where they occur in an office traversal. A provider
    # occurring more than once remains a single decision in all factors.
    places = {eid: i for eid,i,_,_,_ in snap.factors}
    occurrences = {p: sorted((places[e],e) for e in rows if e in places)
                   for p,rows in providers.items()}
    order = sorted(providers, key=lambda p: (occurrences[p], p))
    deps = defaultdict(set)
    for i, name in enumerate(order):
        for eid in providers[name]:
            deps[eid].add(i)
    dd = DD(len(order))
    mask, bits = claims_bits(claims, d.pos)
    if not mask:
        return dd, 1, order
    costs = Costs(len(order))
    add, meet = costs.combine, costs.minimum
    local = [[ZERO]*len(st) for st in snap.states]
    edge = [[[ZERO]*len(row) for row in table] for table in snap.edge]
    for eid, i, unary, bad, penalty in snap.factors:
        value = INF if penalty is None else (penalty, 0)
        for k in sorted(deps[eid], reverse=True):
            value = costs.node(k, value, ZERO)
        if unary:
            for s in bad:
                local[i][s] = add(local[i][s], value)
        else:
            for p, s in bad:
                edge[i][p][s] = add(edge[i][p][s], value)
    tables = [None]*d.m
    for i in reversed(range(d.m)):
        active = (mask & d.local_masks[i])
        free, restricted = [], []
        for s, x in enumerate(local[i]):
            y = x if not ((snap.qbits[i][s] ^ bits) & active) else INF
            for c in d.children[i]:
                x = add(x, tables[c][0][s])
                y = add(y, tables[c][1][s])
            free.append(x)
            restricted.append(y)
        def eliminate(row, values):
            best = INF
            for c, x in zip(row, values):
                if x != INF and c != INF:
                    best = meet(best, add(x, c))
            return best
        u = [eliminate(row, free) for row in edge[i]]
        v = [eliminate(row, restricted) for row in edge[i]] if free != restricted else u
        # A single common baseline cancels in the final difference. Removing it
        # here keeps unrelated providers out of the messages to the parent.
        base = INF
        for x in u:
            base = meet(base, x)
        tables[i] = ([add(x, base, True) for x in u], [add(x, base, True) for x in v])
    return dd, costs.test(tables[0][1][0], snap.slack, dd), order


def review(d, snap, req):
    dd, root, order = decision(d, snap, req['claims'], req['providers'])
    gc.collect()
    accepted = dd.sizes(root)
    minimal = dd.sizes(dd.minimal(root))
    dd.reset()
    # Each swing crosses precisely one node testing its provider. Multiply
    # the size distribution of prefixes reaching the node by the distribution
    # of suffixes on which its two outgoing functions disagree in that direction.
    n = dd.n
    stride = n+1
    z = 1 << stride
    powers = [(z+1)**i for i in range(n+1)]
    v, l, h = dd.v, dd.l, dd.h
    @cache
    def count(x):
        if x < 2:
            return x
        return suffix(l[x],v[x]+1) + z*suffix(h[x],v[x]+1)
    def suffix(x,start):
        return count(x)*powers[v[x]-start]
    # The two directions share their intersection. Count it directly instead
    # of materializing a difference diagram at every decision.
    common = {}
    def intersection(x,y,start):
        if x == 0 or y == 0:
            return 0
        if x == y or y == 1:
            return suffix(x,start)
        if x == 1:
            return suffix(y,start)
        if x > y:
            x,y = y,x
        key = x << 32 | y
        i = min(v[x],v[y])
        result = common.get(key)
        if result is None:
            x0,x1 = (l[x],h[x]) if v[x] == i else (x,x)
            y0,y1 = (l[y],h[y]) if v[y] == i else (y,y)
            result = intersection(x0,y0,i+1) + (intersection(x1,y1,i+1)<<stride)
            if len(common) > 1300000:
                common.clear()
            common[key] = result
        return result if start == i else result*powers[i-start]
    paths = [{} for _ in order]
    if root > 1:
        paths[v[root]][root] = powers[v[root]]
    swings = {}
    for i,name in enumerate(order):
        inc = dec = 0
        for x,prefix in paths[i].items():
            overlap = intersection(l[x],h[x],i+1)
            inc += prefix * (suffix(h[x],i+1)-overlap)
            dec += prefix * (suffix(l[x],i+1)-overlap)
            for child,poly in [(l[x],prefix),(h[x],z*prefix)]:
                if child > 1:
                    j = v[child]
                    paths[j][child] = paths[j].get(child,0) + poly*powers[j-i-1]
        paths[i].clear()
        swings[name] = [[(a >> (k*stride)) & (z-1) for k in range(n)] for a in (inc,dec)]
    return dict(accepted=accepted, minimal=minimal, swings=swings)
