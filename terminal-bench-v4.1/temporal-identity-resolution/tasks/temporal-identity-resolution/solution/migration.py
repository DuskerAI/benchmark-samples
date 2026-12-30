"""Symbolic reissue matching. Variables alternate old/new in office postorder.

No comparison of two full strings in input order is built into the diagram.
Rectangle selection instead uses counts of suffixes of the old population.
"""
from functools import cache
from math import comb, isqrt


class Relations:
    def __init__(self, order, questions):
        self.n = len(questions)
        self.end = 2*self.n
        self.level = [0]*self.n
        for j, i in enumerate(i for node in order for i in node.public):
            self.level[i] = 2*j
        self.nodes = [(self.end, 0, 0), (self.end, 1, 1)]
        self.unique = {}
        # Memoize per request, including the contraction subproblems reused by
        # overlapping suffix queries. IDs 0 and 1 are false and true.
        self.neg = cache(self.neg)
        self.intersect = cache(self.intersect)
        self.mass = cache(self.mass)
        self.project = cache(self.project)
        self.twins = cache(self.twins)
        self.boxes = cache(self.boxes)
        self.bits = [[self.make(k+side, 0, 1) for k in self.level] for side in (0, 1)]
        self.changed = {}
        for i, q in enumerate(questions):
            y = self.bits[1][i]
            self.changed[q['id']] = self.make(self.level[i], y, self.neg(y))

    def make(self, k, low, high):
        if low == high:
            return low
        triple = k, low, high
        uid = self.unique.setdefault(triple, len(self.nodes))
        if uid == len(self.nodes):
            self.nodes.append(triple)
        return uid

    def split(self, u, k):
        level, a, b = self.nodes[u]
        return (a, b) if k == level else (u, u)

    def neg(self, u):
        if u < 2:
            return 1-u
        k, a, b = self.nodes[u]
        return self.make(k, self.neg(a), self.neg(b))

    def both(self, x, y):
        if not x or x == y or y == 1:
            return x
        if not y or x == 1:
            return y
        return self.intersect(min(x, y), max(x, y))

    def intersect(self, x, y):
        k = min(self.nodes[x][0], self.nodes[y][0])
        a, b = self.split(x, k)
        c, d = self.split(y, k)
        return self.make(k, self.both(a, c), self.both(b, d))

    def either(self, x, y):
        return self.neg(self.both(self.neg(x), self.neg(y)))

    def mass(self, u):
        if u < 2:
            return u
        k, a, b = self.nodes[u]
        return sum(self.mass(c) << (self.nodes[c][0]-k-1) for c in (a, b))

    def count(self, u):
        return self.mass(u) << self.nodes[u][0]

    def size(self, u):
        # For a unary population the other n bits are unconstrained.
        return self.count(u) >> self.n

    def project(self, u, side, k=0):
        """Population on side with at least one / exactly one extension."""
        if not u or k == self.end:
            return u, u
        low, high = self.split(u, k)
        a, one_a = self.project(low, side, k+1)
        b, one_b = self.project(high, side, k+1)
        if k % 2 == side:
            return self.make(k, a, b), self.make(k, one_a, one_b)
        unique = self.either(self.both(one_a, self.neg(b)), self.both(one_b, self.neg(a)))
        return self.either(a, b), unique

    def pools(self, order, caps):
        # A release-circuit term is a local label and independent child gates.
        result = []
        for side in (0, 1):
            compiled = {}
            for node in order:
                labels = {}
                for key, gate in node.groups.items():
                    if min(key[side]) >= caps[side]:
                        continue
                    options = 0
                    for label, children in gate.terms:
                        if label not in labels:
                            cube = 1
                            for i in node.public:
                                x = self.bits[side][i]
                                cube = self.both(cube, x if label & (1 << i) else self.neg(x))
                            labels[label] = cube
                        term = labels[label]
                        for child in children:
                            term = self.both(term, compiled[child])
                        options = self.either(options, term)
                    compiled[gate] = options
            pool = 0
            for key, gate in order[-1].groups.items():
                if key[1-side][0] == caps[1-side] and gate in compiled:
                    pool = self.either(pool, compiled[gate])
            result.append(pool)
        return result

    def pricing(self, plan):
        costs = [1] + [0]*plan['limit']
        for name in plan['fixed']:
            costs[0] = self.both(costs[0], self.neg(self.changed[name]))
        for price, ids in plan['charges']:
            pay = 0
            for name in ids:
                pay = self.either(pay, self.changed[name])
            for j in reversed(range(len(costs))):
                paid = self.both(costs[j-price], pay) if j >= price else 0
                costs[j] = self.either(paid, self.both(costs[j], self.neg(pay)))
        return costs

    def twins(self, side, k, x, y):
        """Two links with a shared endpoint, including identical links."""
        if not x or not y or k == self.end:
            return int(bool(x and y))
        a, b = self.split(x, k)
        c, d = self.split(y, k)
        count = self.twins(side, k+1, a, c) + self.twins(side, k+1, b, d)
        if k % 2 != side:
            count += self.twins(side, k+1, a, d) + self.twins(side, k+1, b, c)
        return count

    def boxes(self, k, ac, ad, bc, bd):
        """Count labelled 2x2 submatrices allowing equal rows or columns."""
        if not (ac and ad and bc and bd):
            return 0
        if k == self.end:
            return 1
        x, y, z, t = (self.split(u, k) for u in (ac, ad, bc, bd))
        if k % 2:
            return sum(self.boxes(k+1, x[i], y[j], z[i], t[j]) for i in (0, 1) for j in (0, 1))
        return sum(self.boxes(k+1, x[i], y[i], z[j], t[j]) for i in (0, 1) for j in (0, 1))

    def forks(self, u, side):
        return (self.twins(side, 0, u, u) - self.count(u)) // 2

    def rectangles(self, u):
        # Subtract equal rows and equal columns; single edges were removed twice.
        if not u or not self.forks(u, 0) or not self.forks(u, 1):
            return 0
        return (self.boxes(0, u, u, u, u) - self.twins(0, 0, u, u)
                - self.twins(1, 0, u, u) + self.count(u)) // 4

    def choose(self, unary, side, rank):
        text = []
        for bit in self.bits[side]:
            zero = self.both(unary, self.neg(bit))
            n = self.size(zero)
            if rank < n:
                text.append('0')
                unary = zero
            else:
                text.append('1')
                unary = self.both(unary, bit)
                rank -= n
        return ''.join(text), unary

    def choose_pair(self, edges, rank):
        if rank >= self.count(edges):
            return None
        old, mask = self.choose(self.project(edges, 0)[0], 0, rank)
        new = self.project(self.both(edges, mask), 1)[0]
        return [old, self.choose(new, 1, 0)[0]]

    def descending(self, population, weight, rank):
        # Find a minimum in reverse rank order. Testing min >= pivot means
        # restricting *both* rows to a unary suffix, never comparing two rows
        # in shuffled public order. At the end `above` means strictly larger.
        above, equal, skipped = 0, population, 0
        text = []
        for bit in self.bits[0]:
            high = self.both(equal, bit)
            suffix = self.either(above, high)
            n = weight(suffix)
            if rank < n:
                equal = high
                text.append('1')
            else:
                above, skipped = suffix, n
                equal = self.both(equal, self.neg(bit))
                text.append('0')
        return ''.join(text), equal, above, rank-skipped

    def choose_box(self, edges, total, index):
        if index >= total:
            return None
        def combination(pool, side, rank):
            # Descending order of pairs of indices: blocks have sizes
            # 1,2,...,n-1. Invert the triangular numbers exactly.
            n = self.size(pool)
            block = (isqrt(8*rank+1)+1)//2
            i, j = n-1-block, n-1-(rank-block*(block-1)//2)
            return [self.choose(pool, side, k)[0] for k in (i, j)]

        rank = total-1-index
        rows, cols = (self.project(edges, side)[0] for side in (0, 1))
        if self.count(edges) == self.size(rows) * self.size(cols):
            row_rank, col_rank = divmod(rank, comb(self.size(cols), 2))
            return combination(rows, 0, row_rank) + combination(cols, 1, col_rank)
        a, first, larger, rank = self.descending(edges, self.rectangles, rank)
        neighbors = self.project(first, 1)[0]
        partners = self.both(larger, neighbors)
        b, second, _, rank = self.descending(partners, lambda u: self.forks(u, 0), rank)
        return [a, b] + combination(self.project(second, 1)[0], 1, rank)

    def round(self, old, new, prices):
        pool = self.both(old, new)
        free_x, free_y = old, new
        mutual = approved = 0
        bands = []
        for price, relation in enumerate(prices):
            pairs = self.both(pool, relation)
            if not pairs:
                continue
            # Nominations still see endpoints already satisfied by cheaper
            # offers. Only reciprocity requires *both* minima at this price.
            x, single_x = self.project(pairs, 0)
            y, single_y = self.project(pairs, 1)
            nx, ny = self.size(self.both(free_x, x)), self.size(self.both(free_y, y))
            if nx or ny:
                links = self.both(pairs, self.both(free_x, free_y))
                matched = self.both(links, self.both(single_x, single_y))
                bands.append([price, nx, ny, self.count(links), self.count(matched)])
                mutual = self.either(mutual, links)
                approved = self.either(approved, matched)
                free_x = self.both(free_x, self.neg(x))
                free_y = self.both(free_y, self.neg(y))
        # An approved link is isolated. A rectangle needs at least two
        # reciprocal neighbors on both sides; strip irrelevant edges before
        # taking the fourth-order product, without changing fork counts.
        disputed = self.both(mutual, self.neg(approved))
        single = self.either(self.project(disputed, 0)[1], self.project(disputed, 1)[1])
        core = self.both(disputed, self.neg(single))
        report = dict(pool=[self.size(old), self.size(new)], bands=bands,
                      forks=[self.forks(disputed, i) for i in (0, 1)], rectangles=self.rectangles(core),
                      flips=[self.count(self.both(approved, bit)) for bit in self.changed.values()])
        return report, approved, core


def migrate(order, request, caps):
    import sys
    sys.setrecursionlimit(max(sys.getrecursionlimit(), 6000))
    plan = request['migration']
    graph = Relations(order, request['public'])
    old, new = graph.pools(order, caps)
    prices = graph.pricing(plan)
    rounds = []
    approved = None
    for i, j in plan['tickets']:
        if approved != 0:
            report, approved, core = graph.round(old, new, prices)
        rounds.append(dict(report, pair=graph.choose_pair(approved, i),
                           rectangle=graph.choose_box(core, report['rectangles'], j)))
        if approved:
            old = graph.both(old, graph.neg(graph.project(approved, 0)[0]))
            new = graph.both(new, graph.neg(graph.project(approved, 1)[0]))
    return rounds
