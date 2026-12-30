"""Ordered decision diagrams. Zero is absence, negative handles are leaves."""
from collections import defaultdict
from functools import cache
from math import isqrt


def pair_ranks(n, k):
    """Invert the row lengths n-1, n-2,... of the upper triangle."""
    if k >= n*(n-1)//2:
        return None
    left = n*(n-1)//2 - k
    r = (1+isqrt(8*left-1))//2 + 1
    i = n-r
    return i, i+1 + r*(r-1)//2-left


class Diagram:
    def __init__(self, reduced=False):
        self.edges = [None]
        self.level = [None]
        self.ids = defaultdict(dict)
        self.reduced = reduced

    def node(self, i, t):
        if not any(t):
            return 0
        if self.reduced and t.count(t[0]) == len(t):
            return t[0]
        tab = self.ids[i]
        r = tab.get(t)
        if r is None:
            r = tab[t] = len(self.edges)
            self.edges.append(t)
            self.level.append(i)
        return r

    def step(self, i, u, size=2):
        if u > 0 and self.level[u] == i:
            return self.edges[u]
        return (u,)*size

    def operation(self, op, zero='identity', idem=False, symmetric=True):
        """Pointwise operation on two aligned, fully layered functions."""
        edges, level, node = self.edges, self.level, self.node
        @cache
        def merge(a, b):
            if (idem and a == b) or (not b and zero == 'identity'):
                return a
            if zero == 'identity' and not a:
                return b
            if zero == 'annihilator' and (not a or not b):
                return 0
            if a <= 0 and b <= 0:
                return -op(-a, -b)
            if symmetric and a > b:
                return merge(b, a)
            return node(level[a], tuple(merge(x, y) for x, y in zip(edges[a], edges[b])))
        return merge

    def transform(self, root, leaf, other=None):
        target = self if other is None else other
        @cache
        def f(u):
            if u <= 0:
                return -leaf(-u) if u else 0
            return target.node(self.level[u], tuple(f(v) for v in self.edges[u]))
        h = f(root)
        f.cache_clear()
        return h

    def histogram(self, root, forward=False):
        cur = {root:1} if root else {}
        layers = []
        while cur and next(iter(cur)) > 0:
            if forward:
                layers.append(cur)
            nxt = defaultdict(int)
            for u, c in cur.items():
                for v in self.edges[u]:
                    if v:
                        nxt[v] += c
            cur = nxt
        hist = {-u:c for u, c in cur.items()}
        return (hist, layers) if forward else hist

    def sums(self):
        @cache
        def f(u):
            if u <= 0:
                return -u
            return sum(f(v) for v in self.edges[u])
        return f

    def selector(self, root, leaf=None):
        return Selector(self, root, leaf)


class Selector:
    """Weighted unranking in any external bit order. Only recompute a
    prefix of the diagram when a new restriction has been made."""
    def __init__(self, g, root, leaf=None):
        self.root = root
        self.edges = g.edges
        self.leaf = leaf
        self.layers = []
        cur = {root} if root else set()
        while cur and next(iter(cur)) > 0:
            self.layers.append([(u, g.edges[u][0], g.edges[u][1]) for u in cur])
            cur = {v for u in cur for v in g.edges[u] if v}
        self.base = {u:(-u if leaf is None else leaf(-u)) for u in cur}
        self.base[0] = 0
        for layer in reversed(self.layers):
            for u, x, y in layer:
                self.base[u] = self.base[x]+self.base[y]
        self.total = self.base[root]

    def pick(self, index, order, fixed=None):
        ns = self.base.copy()
        layers = self.layers
        chosen = [-1]*len(layers)
        if fixed:
            for j, b in fixed.items():
                chosen[j] = b
            for i in range(max(fixed), -1, -1):
                b = chosen[i]
                if b < 0:
                    for u, x, y in layers[i]:
                        ns[u] = ns[x]+ns[y]
                else:
                    for u, x, y in layers[i]:
                        ns[u] = ns[y if b else x]
        if index >= ns[self.root]:
            return None
        for i in order:
            # Evaluate bit zero and keep the complementary counts for bit one.
            before = []
            for u, x, y in layers[i]:
                before.append(ns[u])
                ns[u] = ns[x]
            for j in range(i-1, -1, -1):
                b = chosen[j]
                if b < 0:
                    for u, x, y in layers[j]:
                        before.append(ns[u])
                        ns[u] = ns[x]+ns[y]
                else:
                    for u, x, y in layers[j]:
                        before.append(ns[u])
                        ns[u] = ns[y if b else x]
            if index < ns[self.root]:
                chosen[i] = 0
            else:
                index -= ns[self.root]
                chosen[i] = 1
                it = iter(before)
                for j in range(i, -1, -1):
                    for u, x, y in layers[j]:
                        ns[u] = next(it)-ns[u]
        u = self.root
        for b in chosen:
            u = self.edges[u][b]
        return chosen, index, -u


def office_order(d):
    sizes = []
    for i in range(d.n):
        sizes.append(len(d.questions[i])+sum(sizes[c] for c in d.children[i]))
    def walk(i):
        yield i
        for c in sorted(d.children[i], key=lambda c:sizes[c]):
            yield from walk(c)
    return list(walk(d.n-1))


def compile_cost(s, order, pins=None):
    """Minimum released excess, conditioned on a word and optional pins.
    Question variables are integers, private pin variables are row names.
    A terminal -(r+1) denotes excess r."""
    d = s.d
    g = Diagram(reduced=True)
    level = g.level
    sizes = [2 if isinstance(j, int) else len(pins[j]) for j in order]
    pos = {j:i for i, j in enumerate(order)}
    @cache
    def both(a, b):
        if not a or not b:
            return 0
        if a == -1:
            return b
        if b == -1:
            return a
        if a > b:
            return both(b, a)
        if b < 0:
            r = a+b+1
            return r if r >= -s.slack-1 else 0
        i = level[b] if a < 0 else min(level[a], level[b])
        return g.node(i, tuple(both(x, y) for x, y in zip(g.step(i, a, sizes[i]), g.step(i, b, sizes[i]))))
    @cache
    def either(a, b):
        if a == b or b == 0 or a == -1:
            return a
        if a == 0 or b == -1:
            return b
        if a > b:
            return either(b, a)
        if b < 0:
            return b
        i = level[b] if a < 0 else min(level[a], level[b])
        return g.node(i, tuple(either(x, y) for x, y in zip(g.step(i, a, sizes[i]), g.step(i, b, sizes[i]))))
    tables = []
    for i in range(d.n):
        def fixed(u):
            vals = [(pos[j], (s.pattern[i][u]>>k)&1) for k, j in enumerate(d.questions[i])]
            if pins:
                for k, row in enumerate(d.rows[i]):
                    r = row["id"]
                    if r in pins:
                        code = s.states[i][u][k]
                        if code not in pins[r]:
                            return 0
                        vals.append((pos[r], pins[r].index(code)))
            h = -1
            for j, x in sorted(vals, reverse=True):
                h = g.node(j, (0,)*x+(h,)+(0,)*(sizes[j]-1-x))
            return h
        local = []
        for u in s.possible[i]:
            a = fixed(u)
            for c in d.children[i]:
                a = both(a, tables[c][u])
            if a:
                local.append((u, a))
        t = {}
        for v in s.possible[d.parent[i]]:
            h = 0
            costs = s.reduced[i][v]
            for u, a in local:
                if costs[u] <= s.slack:
                    h = either(h, both(a, -costs[u]-1))
            t[v] = h
        tables.append(t)
    both.cache_clear()
    either.cache_clear()
    g.ids.clear()
    return g, tables[-1][0]
