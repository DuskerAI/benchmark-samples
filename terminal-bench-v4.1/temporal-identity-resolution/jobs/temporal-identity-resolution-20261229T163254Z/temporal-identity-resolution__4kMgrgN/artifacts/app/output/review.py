"""Suspension pricing by min-plus elimination over provider decisions."""
from collections import defaultdict
from functools import lru_cache
from diagram import Diagram, minimal


ZERO = (0, 0)
INF = (-1, 0)


class Prices:
    """A weighted decision diagram. A function is a handle and its minimum,
    so two functions differing by a constant use the same internal nodes.
    """
    def __init__(self, n):
        self.var = [n]
        self.lo, self.hi = [ZERO], [ZERO]
        self.maximum = [0]
        self.unique = [{} for _ in range(n)]
        self.add = lru_cache(250000)(self._add)
        self.minimum = lru_cache(250000)(self._minimum)

    @staticmethod
    def shift(x, k):
        return (x[0], x[1]+k) if k and x != INF else x

    def node(self, i, a, b):
        if a == b:
            return a
        m = b[1] if a == INF else a[1] if b == INF else min(a[1], b[1])
        a, b = self.shift(a, -m), self.shift(b, -m)
        table = self.unique[i]
        t = table.get((a, b))
        if t is None:
            t = table[a, b] = len(self.var)
            self.var.append(i)
            self.lo.append(a)
            self.hi.append(b)
            if a == INF or b == INF or self.maximum[a[0]] is None or self.maximum[b[0]] is None:
                self.maximum.append(None)
            else:
                self.maximum.append(max(self.maximum[a[0]]+a[1], self.maximum[b[0]]+b[1]))
        return t, m

    def plus(self, a, b):
        x, u = a
        y, v = b
        if x == -1 or y == -1:
            return INF
        if not x or not y:
            return x+y, u+v
        if x > y:
            x, y = y, x
        return self.shift(self.add(x, y), u+v)

    def _add(self, x, y):
        i, j = self.var[x], self.var[y]
        if i == j:
            return self.node(i, self.plus(self.lo[x], self.lo[y]), self.plus(self.hi[x], self.hi[y]))
        if i > j:
            i, x, y = j, y, x
        return self.node(i, self.plus(self.lo[x], (y, 0)), self.plus(self.hi[x], (y, 0)))

    def best(self, a, b):
        if a == INF:
            return b
        if b == INF:
            return a
        if a[1] > b[1] or (a[1] == b[1] and a[0] > b[0]):
            a, b = b, a
        x, u = a
        y, v = b
        if x == y or (self.maximum[x] is not None and u+self.maximum[x] <= v):
            return a
        return self.shift(self.minimum(x, y, v-u), u)

    def _minimum(self, x, y, delta):
        i = min(self.var[x], self.var[y])
        a, b = (self.lo[x], self.hi[x]) if self.var[x] == i else ((x, 0), (x, 0))
        c, d = (self.lo[y], self.hi[y]) if self.var[y] == i else ((y, 0), (y, 0))
        return self.node(i, self.best(a, self.shift(c, delta)), self.best(b, self.shift(d, delta)))

    def threshold(self, d, claims, opt, slack, exact=False):
        @lru_cache(500000)
        def rec(x, y, k):
            # f_x - f_y <= k. The unrestricted optimum is always finite.
            if x < 0:
                return 0
            if x == y:
                if exact:
                    return k-slack-1 if k >= 0 else 0
                return -int(k >= 0)
            if not exact and self.maximum[x] is not None and self.maximum[x] <= k:
                return -1
            if self.maximum[y] is not None and self.maximum[y] < -k:
                return 0
            i = min(self.var[x], self.var[y])
            a, b = (self.lo[x], self.hi[x]) if self.var[x] == i else ((x, 0), (x, 0))
            c, e = (self.lo[y], self.hi[y]) if self.var[y] == i else ((y, 0), (y, 0))
            return d.node(i, rec(a[0], c[0], k+c[1]-a[1]), rec(b[0], e[0], k+e[1]-b[1]))
        root = rec(claims[0], opt[0], opt[1]+slack-claims[1])
        rec.cache_clear()
        return root


def appeals(snapshot, claims, providers, d, links, active):
    s, directory = snapshot, snapshot.d
    n = len(providers)
    attesters = defaultdict(list)
    for j, p in enumerate(providers):
        for e in set(providers[p]):
            attesters[e].append(j)
    mask = sum(1 << directory.qindex[q] for q in claims)
    bits = sum(b << directory.qindex[q] for q, b in claims.items())
    prices = Prices(n)
    tables = []
    plus = d.operation('plus',s.slack)
    parts = []
    multi = sum(on and not connected for on,connected in zip(active,links)) > 1
    for i, children in enumerate(directory.children):
        if not active[i]:
            tables.append(None)
            continue
        children = [c for c in children if links[c]]
        factors = []
        for e, change, penalty, bad in s.votes[i]:
            if all(x == (1 << len(s.states[i]))-1 for x in bad):
                continue   # a constant charge cancels in the excess
            x = INF if penalty is None else (0, penalty)
            for j in reversed(attesters[e]):
                x = prices.node(j, x, ZERO)
            factors.append((bad, x))
        costs = []
        memo = {}
        for p in range(len(s.cost[i])):
            row = []
            for a in range(len(s.states[i])):
                key = tuple(f for bad, f in factors if bad[p] & (1 << a))
                if key not in memo:
                    val = ZERO
                    for f in key:
                        val = prices.plus(val, f)
                        if val == INF:
                            break
                    memo[key] = val
                row.append(memo[key])
            costs.append(row)
        qm = mask & sum(1 << q for q in directory.questions[i])
        messages = []
        for enforce in range(2):
            if enforce and not mask & directory.submask[i]:
                messages.append(messages[0])
                continue
            down = []
            for a, label in enumerate(s.labels[i]):
                val = INF if enforce and (label ^ bits) & qm else ZERO
                for c in reversed(children):
                    val = prices.plus(val, tables[c][enforce][a])
                down.append(val)
            msgs = []
            for line in costs:
                x = INF
                for y, z in zip(down, line):
                    x = prices.best(x, prices.plus(y, z))
                    if x == ZERO:
                        break
                msgs.append(x)
            messages.append(msgs)
        tables.append(messages)
        for c in children:
            tables[c] = None
        if not links[i]:
            opt, cl = messages
            excess = prices.threshold(d, cl[0], opt[0], s.slack, multi)
            if not excess:
                return 0
            parts.append(excess)
    prices.add.cache_clear()
    prices.minimum.cache_clear()
    # Different components have separate optima for every provider subset.
    # Add only their nonnegative excesses, with all provider bits shared.
    parts.sort(key=lambda x:d.var[x] if x>0 else n,reverse=True)
    ans = -1
    for z in parts:
        ans = plus(ans, z)
        if not ans:
            break
    plus.cache_clear()
    return d.boolean(ans) if multi else ans


def statistics(d, root, providers):
    n, var, low, high = d.n, d.var, d.low, d.high
    # Integer convolution with sufficiently wide, carry-free coefficients.
    shift = n+1
    x = 1 << shift
    free = [(1+x)**i for i in range(n+1)]
    def unpack(poly, k):
        return [(poly >> (j*shift)) & (x-1) for j in range(k)]
    levels = d.levels(root)
    totals = {}
    def ways(u, i):
        if u <= 0:
            return free[n-i] if u else 0
        return totals[u] * free[var[u]-i]
    for i in reversed(range(n)):
        for u in levels[i]:
            totals[u] = ways(low[u], i+1) + (ways(high[u], i+1) << shift)
    accepted = unpack(ways(root, 0), n+1)

    def common(a, b, i):
        if not a or not b:
            return 0
        if a == b or b == -1:
            return ways(a, i)
        if a == -1:
            return ways(b, i)
        j = min(var[a], var[b])
        return free[j-i] * (joint(a, b) if a < b else joint(b, a))

    @lru_cache(350000)
    def joint(a, b):
        i = min(var[a], var[b])
        al, ah = (low[a], high[a]) if var[a] == i else (a, a)
        bl, bh = (low[b], high[b]) if var[b] == i else (b, b)
        return common(al, bl, i+1) + (common(ah, bh, i+1) << shift)

    reach = defaultdict(int)
    if root > 0:
        reach[root] = free[var[root]]
    swings = {}
    for i, level in enumerate(levels):
        opens = closes = 0
        for u in level:
            prefix = reach.pop(u)
            a, b = low[u], high[u]
            both = common(a, b, i+1)
            opens += prefix * (ways(b, i+1)-both)
            closes += prefix * (ways(a, i+1)-both)
            if a > 0:
                reach[a] += prefix * free[var[a]-i-1]
            if b > 0:
                reach[b] += (prefix << shift) * free[var[b]-i-1]
        swings[providers[i]] = [unpack(opens, n), unpack(closes, n)]
    joint.cache_clear()
    return dict(accepted=accepted, minimal=minimal(d, root), swings=swings)


def order_providers(req, snapshot, links, active):
    d = snapshot.d
    src = req['providers']
    rank = {e:j for j,i in enumerate(d.order) if active[i] for e, *_ in snapshot.votes[i]}
    default = sorted(src, key=lambda p: (sorted(rank[e] for e in src[p] if e in rank), p))
    by_vote = defaultdict(set)
    for p, ids in src.items():
        for e in ids:
            if e in rank:
                by_vote[e].add(p)
    edges = []
    local = [set() for i in d.children]
    for i in d.order:
        if not active[i]:
            continue
        for e,*_ in snapshot.votes[i]:
            local[i].update(by_vote[e])
            if len(by_vote[e])>1:
                edges.append(by_vote[e])
        if len(local[i])>1:
            edges.append(local[i])
        if links[i] and local[d.parent[i]] and local[i]:
            edges.append(local[d.parent[i]]|local[i])
    if not edges:
        return default

    inc = {p:[] for p in src}
    for j,e in enumerate(edges):
        for p in e:
            inc[p].append(j)
    def greedy(order):
        todo = list(order)
        rem = list(map(len,edges))
        out = []
        while todo:
            def cost(p):
                return sum(1 if rem[j]==len(edges[j]) else -2 if rem[j]==1 else -1
                           for j in inc[p])
            v = min(todo,key=cost)
            todo.remove(v)
            out.append(v)
            for j in inc[v]:
                rem[j] -= 1
        return out
    def quality(order):
        pos = {p:i for i,p in enumerate(order)}
        change = [0]*len(order)
        for e in edges:
            change[min(pos[p] for p in e)] += 1
            change[max(pos[p] for p in e)] -= 1
        active = total = peak = 0
        for x in change:
            active += x
            total += active
            peak = max(peak, active)
        return peak,total
    return min([default, greedy(default), greedy(reversed(default))],key=quality)


def review(req, snapshot):
    d = snapshot.d
    # Split at tree edges whose votes are independent of the parent state.
    links = [any(len(set(bad))>1 for *_,bad in votes) for votes in snapshot.votes]
    component = [None]*d.n
    for i in d.order:
        component[i] = component[d.parent[i]] if links[i] else i
    relevant = set()
    dd = Diagram(len(req['providers']))
    for q,v in req['claims'].items():
        bit = 1 << d.qindex[q]
        office = d.office[d.public[d.qindex[q]]['x']]
        possible = {int(bool(x & bit)) for x in snapshot.labels[office]}
        if v not in possible:
            return statistics(dd, 0, list(req['providers']))
        if len(possible) > 1:
            relevant.add(component[office])
    if not relevant:
        return statistics(dd, -1, list(req['providers']))
    active = [x in relevant for x in component]
    providers = order_providers(req, snapshot, links, active)
    w = {p: req['providers'][p] for p in providers}
    root = appeals(snapshot, req['claims'], w, dd, links, active)
    return statistics(dd, root, providers)
