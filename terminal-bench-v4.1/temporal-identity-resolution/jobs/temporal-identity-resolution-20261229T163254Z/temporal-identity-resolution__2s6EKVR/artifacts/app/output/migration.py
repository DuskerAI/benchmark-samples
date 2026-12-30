"""Symbolic nomination graphs. Each graph arc reads one old and one new bit."""
from collections import defaultdict
from functools import cache
from diagrams import Diagram, compile_cost, office_order, pair_ranks


def bit_order(d, sides, bundles):
    # Width depends both on bundles straddling a cut and unresolved office
    # boundaries. Compare tree traversals and greedy orders on this hypergraph.
    base = [j for i in office_order(d) for j in d.questions[i]]
    if not any(len(b) > 1 for b in bundles):
        return base
    hyper = [(b, 1) for b in bundles if len(b) > 1]
    varying = []
    for i, qs in enumerate(d.questions):
        items = []
        for k, j in enumerate(qs):
            if any(len({(s.pattern[i][u]>>k)&1 for u in s.possible[i]}) > 1 for s in sides):
                items.append(j)
        varying.append(items)
        if len(items) > 1:
            hyper.append((items, 2))
    # Connect through offices with no questions when the underlying edge
    # costs can actually depend on both endpoints.
    parent = list(range(d.n))
    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for i, p in enumerate(d.parent[:-1]):
        def coupled(s):
            return len({tuple(s.reduced[i][v][u] for u in s.possible[i]) for v in s.possible[p]}) > 1
        if any(map(coupled, sides)):
            parent[find(i)] = find(p)
    prev = {}
    for i in office_order(d):
        if varying[i]:
            t = find(i)
            if t in prev:
                hyper.append(((prev[t], varying[i][0]), 2))
            prev[t] = varying[i][-1]
    inc = [[] for j in base]
    for k, (b, w) in enumerate(hyper):
        for j in b:
            inc[j].append((k, w))
    def make(order, mode):
        todo = dict.fromkeys(order)
        counts = [0]*len(hyper)
        cut = 0
        ranks = []
        res = []
        def objective(j):
            begin = end = live = 0
            for k, w in inc[j]:
                if counts[k] == 0:
                    begin += w
                else:
                    live += w
                    if counts[k]+1 == len(hyper[k][0]):
                        end += w
            if mode == 1:
                return (begin-end, -live)
            return (not live, begin-end, -live)
        for c in order:
            if mode:
                c = min(todo, key=objective)
            res.append(c)
            del todo[c]
            for k, w in inc[c]:
                if counts[k] == 0:
                    cut += w
                counts[k] += 1
                if counts[k] == len(hyper[k][0]):
                    cut -= w
            ranks.append(cut)
        return (max(ranks, default=0), sum(1<<v for v in ranks)), res
    candidates = [make(base, 0), make(list(range(d.m)), 0)]
    for mode in [1, 2]:
        for order in (base, base[::-1]):
            candidates.append(make(order, mode))
    return min(candidates, key=lambda z:z[0])[1]


class Market:
    def __init__(self, d, sides, req):
        self.n = d.m
        self.limit = limit = req["limit"]
        fixed = {d.qid[p] for p in req["fixed"]}
        raw = [(w, {d.qid[p] for p in ps}) for w, ps in req["charges"]]
        for j in range(d.m):
            if sum(w for w, b in raw if j in b) > limit:
                fixed.add(j)
        charges = defaultdict(int)
        for w, b in raw:
            if b-fixed:
                charges[frozenset(b-fixed)] += w
        self.order = order = bit_order(d, sides, charges)
        self.inv = sorted(range(d.m), key=order.__getitem__)
        self.fixed = [j in fixed for j in order]
        self.use = masks = [0]*d.m
        self.alive = alive = [0]*d.m
        self.weights = list(charges.values())
        for k, b in enumerate(charges):
            last = -1
            for j in b:
                t = self.inv[j]
                masks[t] |= 1<<k
                last = max(last, t)
            for i in range(last):
                alive[i] |= 1<<k
        self.g = g = Diagram()
        (x, r), (y, s) = (compile_cost(a, order) for a in sides)
        @cache
        def pool(i, a, b):
            if not a and not b:
                return 0, 0
            if i == d.m:
                return (-1 if a and not b else 0), (-1 if b and not a else 0)
            lo, hi = [pool(i+1, u, v) for u, v in zip(x.step(i, a), y.step(i, b))]
            return g.node(i, (lo[0], hi[0])), g.node(i, (lo[1], hi[1]))
        self.initial = pool(0, r, s)
        pool.cache_clear()
        self.count = g.sums()

    def word(self, values):
        return ''.join(str(values[i]) for i in self.inv)

    def eligible(self, old, new, graph):
        g = self.g
        @cache
        def price(mask):
            value = 0
            while mask:
                b = mask & -mask
                mask ^= b
                value += self.weights[b.bit_length()-1]
            return value
        @cache
        def make(a, b, spent, active):
            if not a or not b:
                return 0
            if a < 0:
                return -spent-1
            i = g.level[a]
            x, y = g.edges[a]
            v, w = g.edges[b]
            keep = active & self.alive[i]
            p = q = 0
            if not self.fixed[i]:
                bundle = self.use[i]
                more = spent + price(bundle & ~active)
                if more <= self.limit:
                    nxt = (active|bundle) & self.alive[i]
                    p = make(x, w, more, nxt)
                    q = make(y, v, more, nxt)
            return graph.node(i, (make(x, v, spent, keep), p, q, make(y, w, spent, keep)))
        root = make(old, new, 0, 0)
        make.cache_clear()
        return root

    def nominate(self, graph, root, swap):
        # Encode a minimum with one witness as 2*price+1, with two or
        # more witnesses as 2*price+2. Zero denotes no nomination.
        def best(a, b):
            return (a+1)//2*2 if (a+1)//2 == (b+1)//2 else min(a, b)
        g = self.g
        merge = g.operation(best)
        @cache
        def f(u):
            if u <= 0:
                return 2*u+1 if u else 0
            a, b, c, d = map(f, graph.edges[u])
            if swap:
                b, c = c, b
            return g.node(graph.level[u], (merge(a, b), merge(c, d)))
        ans = f(root)
        f.cache_clear()
        merge.cache_clear()
        return ans

    def reciprocal(self, graph, root, nom1, nom2):
        g = self.g
        @cache
        def go(u, a, b):
            if not u or not a or not b:
                return 0
            if u < 0:
                if (1-a)//2 != -u or (1-b)//2 != -u:
                    return 0
                # Odd encodes approved, even encodes tied.
                return 2*u+int(a%2 and b%2)
            x, y = g.edges[a]
            p, q = g.edges[b]
            l, m, n, r = graph.edges[u]
            return graph.node(graph.level[u], (go(l, x, p), go(m, x, q), go(n, y, p), go(r, y, q)))
        t = go(root, nom1, nom2)
        go.cache_clear()
        return t

    def project(self, graph, root, swap=False):
        # A projection of a matching has disjoint alternatives.
        g = self.g
        merge = g.operation(max, idem=True)
        @cache
        def f(u):
            if u <= 0:
                return u
            a, b, c, d = map(f, graph.edges[u])
            if swap:
                b, c = c, b
            return g.node(graph.level[u], (merge(a, b), merge(c, d)))
        ans = f(root)
        merge.cache_clear()
        f.cache_clear()
        return ans

    def remove(self, old, taken):
        g = self.g
        @cache
        def sub(u, v):
            if not v:
                return u
            if u == v or not u:
                return 0
            return g.node(g.level[u], tuple(sub(x, y) for x, y in zip(g.edges[u], g.edges[v])))
        ans = sub(old, taken)
        sub.cache_clear()
        return ans

    def neighbors(self, graph, root, old):
        g = self.g
        @cache
        def f(u):
            if u <= 0:
                return u
            i = graph.level[u]
            k = 2*old[i]
            return g.node(i, tuple(f(v) for v in graph.edges[u][k:k+2]))
        ans = f(root)
        f.cache_clear()
        return ans

    def forks(self, graph, root, total):
        @cache
        def two(a, b):
            if not a or not b:
                return 0, 0
            if a < 0:
                return 1, 1
            if a > b:
                return two(b, a)
            # Two links sharing the old or sharing the new endpoint.
            x = y = 0
            for i, u in enumerate(graph.edges[a]):
                if not u:
                    continue
                for j, v in enumerate(graph.edges[b]):
                    if v and (i^j) != 3:
                        p, q = two(u, v)
                        if not (i^j)&2:
                            x += p
                        if not (i^j)&1:
                            y += q
            return x, y
        m, n = two(root, root)
        two.cache_clear()
        return [(m-total)//2, (n-total)//2]

    def rectangles(self, graph, root):
        # Compute the number of common new neighbors for every pair of old
        # publications. Conditional on the old pair any two neighbors work.
        g = self.g
        common = Diagram()
        add = common.operation(int.__add__)
        @cache
        def counts(a, b):
            if not a or not b:
                return 0
            if a < 0:
                return -1
            p, q, r, s = graph.edges[a]
            l, m, n, t = graph.edges[b]
            return common.node(graph.level[a], (
                add(counts(p, l), counts(q, m)), add(counts(p, n), counts(q, t)),
                add(counts(r, l), counts(s, m)), add(counts(r, n), counts(s, t))))
        joint = counts(root, root)
        counts.cache_clear()
        add.cache_clear()
        choose2 = common.transform(joint, lambda k:k*(k-1)//2)
        # Exclude the diagonal, then quotient out the two old orientations.
        @cache
        def diagonal(u):
            if u <= 0:
                return -u
            x, _, _, y = common.edges[u]
            return diagonal(x)+diagonal(y)
        total = (common.sums()(choose2)-diagonal(choose2))//2
        diagonal.cache_clear()
        if not total:
            return 0, lambda index:None
        # Keep both old strings throughout orientation. A projection onto a
        # single string can have exponentially many different partner counts.
        @cache
        def make_selector():
            ordered = Diagram()
            remaining = [self.n+1]*(self.n+1)
            for i in range(self.n-1, -1, -1):
                remaining[i] = min(remaining[i+1], self.order[i]+1)
            @cache
            def orient(u, cmp):
                if not u:
                    return 0
                if u < 0:
                    return u if 0 < cmp <= self.n else 0
                i = common.level[u]
                rank = self.order[i]+1
                if abs(cmp) < remaining[i]:
                    if cmp < 0:
                        return 0
                    if cmp != 1:
                        return orient(u, 1)
                less, more = (rank, -rank) if rank < abs(cmp) else (cmp, cmp)
                l, m, n, t = common.edges[u]
                x = ordered.node(2*i+1, (orient(l, cmp), orient(m, less)))
                y = ordered.node(2*i+1, (orient(n, more), orient(t, cmp)))
                return ordered.node(2*i, (x, y))
            sr = orient(choose2, self.n+1)
            orient.cache_clear()
            return ordered.selector(sr)
        order = [2*i for i in self.inv]+[2*i+1 for i in self.inv]
        @cache
        def rank(index):
            if index >= total:
                return None
            values, r, _ = make_selector().pick(index, order)
            a, b = values[::2], values[1::2]
            # Intersect the two rows of the reciprocal relation.
            @cache
            def both(u, v):
                if not u or not v:
                    return 0
                if u < 0:
                    return -1
                i = graph.level[u]
                x, y = graph.edges[u][2*a[i]:2*a[i]+2]
                l, h = graph.edges[v][2*b[i]:2*b[i]+2]
                return g.node(i, (both(x, l), both(y, h)))
            choices = g.selector(both(root, root))
            both.cache_clear()
            x, y = pair_ranks(choices.total, r)
            return [self.word(a), self.word(b), self.word(choices.pick(x, self.inv)[0]),
                    self.word(choices.pick(y, self.inv)[0])]
        return total, rank

    def complete(self, old, new):
        a, b = self.g.selector(old), self.g.selector(new)
        columns = b.total*(b.total-1)//2
        total = a.total*(a.total-1)//2*columns
        def rank(index):
            if index >= total:
                return None
            i, j = divmod(index, columns)
            l, r = pair_ranks(a.total, i)
            x, y = pair_ranks(b.total, j)
            return [self.word(selector.pick(k, self.inv)[0])
                    for selector, k in ((a, l), (a, r), (b, x), (b, y))]
        return total, rank

    def run_round(self, old, new):
        graph = Diagram()
        eligible = self.eligible(old, new, graph)
        a = self.nominate(graph, eligible, False)
        b = self.nominate(graph, eligible, True)
        both = self.reciprocal(graph, eligible, a, b)
        bands = defaultdict(lambda:[0]*4)
        for k, u in enumerate((a, b)):
            for tag, count in self.g.histogram(u).items():
                bands[(tag-1)//2][k] += count
        for tag, count in graph.histogram(both).items():
            group = bands[(tag-1)//2]
            group[2] += count
            group[3] += count*(tag&1)
        links = graph.transform(both, lambda v:1)
        approved = graph.transform(both, lambda v:v&1)
        forks = self.forks(graph, links, sum(row[2] for row in bands.values()))
        flips = [0]*self.n
        if approved:
            _, prefixes = graph.histogram(approved, True)
            suffixes = graph.sums()
            for i, layer in enumerate(prefixes):
                for u, num in layer.items():
                    _, p, q, _ = graph.edges[u]
                    flips[self.order[i]] += num*(suffixes(p)+suffixes(q))
            suffixes.cache_clear()
        lost = self.project(graph, approved)
        gained = self.project(graph, approved, True)
        nxt = self.remove(old, lost), self.remove(new, gained)
        selector = self.g.selector(lost)
        @cache
        def pair(index):
            hit = selector.pick(index, self.inv)
            if not hit:
                return None
            values = hit[0]
            u = self.neighbors(graph, approved, values)
            v = self.g.selector(u).pick(0, self.inv)[0]
            return [self.word(values), self.word(v)]
        if min(forks) > 0:
            if sum(row[2] for row in bands.values()) == self.count(old)*self.count(new):
                count, rect = self.complete(old, new)
            else:
                count, rect = self.rectangles(graph, links)
        else:
            count, rect = 0, lambda k:None
        info = dict(pool=[self.count(old), self.count(new)], bands=[[i, *bands[i]] for i in sorted(bands)],
                    flips=flips, forks=forks, rectangles=count)
        return nxt, info, pair, rect


def migrate(d, sides, req):
    if not req["tickets"]:
        return []
    market = Market(d, sides, req)
    pools = market.initial
    previous = None
    result = []
    for p, r in req["tickets"]:
        if previous != pools:
            previous = pools
            pools, info, pair, rect = market.run_round(*pools)
        result.append(dict(info, pair=pair(p), rectangle=rect(r)))
    return result
