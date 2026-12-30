"""Reduced ordered decision diagrams. Nodes are shared, including across roots."""
from functools import cache


class DD:
    def __init__(self, n):
        self.n = n
        self.v = [n, n]
        self.l = [0, 1]
        self.h = [0, 1]
        self.values = {0: 0, 1: 1}
        self.unique = [{} for i in range(n)]
        self.reset()

    def reset(self):
        self._and = {}
        self._or = {}
        self._diff = {}
        self._not = {0: 1, 1: 0}
        self._count = {0: 0, 1: 1}

    def term(self, x):
        t = self.values.get(x)
        if t is None:
            t = self.values[x] = len(self.v)
            self.v.append(self.n)
            self.l.append(x)
            self.h.append(x)
        return t

    def node(self, k, l, h):
        if l == h:
            return l
        tab = self.unique[k]
        key = l << 32 | h
        z = tab.get(key)
        if z is None:
            z = tab[key] = len(self.v)
            self.v.append(k)
            self.l.append(l)
            self.h.append(h)
        return z

    def bit(self, k, b=1):
        return self.node(k, 1-b, b)

    def cube(self, items):
        z = 1
        for i, b in sorted(items, reverse=True):
            z = self.node(i, 0, z) if b else self.node(i, z, 0)
        return z

    def neg(self, x):
        z = self._not.get(x)
        if z is None:
            z = self.node(self.v[x], self.neg(self.l[x]), self.neg(self.h[x]))
            self._not[x] = z
            self._not[z] = x
        return z

    def both(self, x, y):
        if x == y or y == 1 or x == 0:
            return x
        if x == 1 or y == 0:
            return y
        if x > y:
            x, y = y, x
        key = x << 32 | y
        z = self._and.get(key)
        if z is None:
            i, j = self.v[x], self.v[y]
            op = self.both
            if i == j:
                z = self.node(i, op(self.l[x], self.l[y]), op(self.h[x], self.h[y]))
            elif i < j:
                z = self.node(i, op(self.l[x], y), op(self.h[x], y))
            else:
                z = self.node(j, op(x, self.l[y]), op(x, self.h[y]))
            self._and[key] = z
        return z

    def either(self, x, y):
        if x == y or y == 0 or x == 1:
            return x
        if x == 0 or y == 1:
            return y
        if x > y:
            x, y = y, x
        key = x << 32 | y
        z = self._or.get(key)
        if z is None:
            i, j = self.v[x], self.v[y]
            op = self.either
            if i == j:
                z = self.node(i, op(self.l[x], self.l[y]), op(self.h[x], self.h[y]))
            elif i < j:
                z = self.node(i, op(self.l[x], y), op(self.h[x], y))
            else:
                z = self.node(j, op(x, self.l[y]), op(x, self.h[y]))
            self._or[key] = z
        return z

    def diff(self, x, y):
        if x == 0 or y == 1 or x == y:
            return 0
        if y == 0:
            return x
        if x == 1:
            return self.neg(y)
        key = x << 32 | y
        z = self._diff.get(key)
        if z is None:
            i, j = self.v[x], self.v[y]
            op = self.diff
            if i == j:
                z = self.node(i, op(self.l[x], self.l[y]), op(self.h[x], self.h[y]))
            elif i < j:
                z = self.node(i, op(self.l[x], y), op(self.h[x], y))
            else:
                z = self.node(j, op(x, self.l[y]), op(x, self.h[y]))
            self._diff[key] = z
        return z

    def map(self, x, func, into=None, levels=None):
        dest = into or self
        v, l, h, n = self.v, self.l, self.h, self.n
        @cache
        def visit(x):
            i = v[x]
            if i == n:
                return dest.term(func(l[x]))
            return dest.node(i if levels is None else levels[i], visit(l[x]), visit(h[x]))
        y = visit(x)
        visit.cache_clear()
        del visit
        return y

    def apply(self, func, sym=False, zero=None, one=None):
        """Create a memoized binary operation with optional zero and identity node."""
        v, l, h, n, node, term = self.v, self.l, self.h, self.n, self.node, self.term
        memo = {}
        def op(x, y):
            if x == zero or y == zero:
                return zero
            if x == one:
                return y
            if y == one:
                return x
            if sym and x > y:
                x, y = y, x
            key = x << 32 | y
            z = memo.get(key)
            if z is None:
                i, j = v[x], v[y]
                if i == j:
                    if i == n:
                        z = term(func(l[x], l[y]))
                    else:
                        z = node(i, op(l[x], l[y]), op(h[x], h[y]))
                elif i < j:
                    z = node(i, op(l[x], y), op(h[x], y))
                else:
                    z = node(j, op(x, l[y]), op(x, h[y]))
                memo[key] = z
            return z
        op.clear = memo.clear
        return op

    def fix(self, root, fixed):
        if not fixed:
            return root
        last = max(fixed)
        v, l, h, node = self.v, self.l, self.h, self.node
        @cache
        def visit(x):
            i = v[x]
            if i > last:
                return x
            if i in fixed:
                return visit(h[x] if fixed[i] else l[x])
            return node(i, visit(l[x]), visit(h[x]))
        y = visit(root)
        visit.cache_clear()
        del visit
        return y

    def eval(self, x, bits):
        v, l, h, n = self.v, self.l, self.h, self.n
        while v[x] != n:
            x = h[x] if bits[v[x]] else l[x]
        return l[x]

    def total(self, x, start=0):
        """Sum of all terminal values, including variables skipped by reduction."""
        a = self._count.get(x)
        i = self.v[x]
        if a is None:
            if i == self.n:
                a = self.l[x]
            else:
                a = self.total(self.l[x], i+1) + self.total(self.h[x], i+1)
            self._count[x] = a
        return a << (i-start)

    def paths(self, root):
        """Top down counts of prefixes leading to each decision or leaf."""
        v, l, h = self.v, self.l, self.h
        buckets = [{} for i in range(self.n+1)]
        buckets[v[root]][root] = 1 << v[root]
        for i, bucket in enumerate(buckets):
            for x, count in bucket.items():
                yield i, x, count
                if i < self.n:
                    for child in (l[x], h[x]):
                        j = v[child]
                        b = buckets[j]
                        b[child] = b.get(child, 0) + (count << (j-i-1))
            bucket.clear()

    def hist(self, root):
        return {self.l[x]: c for i, x, c in self.paths(root) if i == self.n}

    def ones(self, root):
        # On paths skipping a variable both bits occur equally often.
        imbalance = [self.total(root)] * self.n
        for i, x, pre in self.paths(root):
            if i < self.n:
                imbalance[i] += pre * (self.total(self.h[x], i+1) - self.total(self.l[x], i+1))
        return [c >> 1 for c in imbalance]

    def pick(self, root, order, index, skip=None):
        """Rank in an external variable order. Return bits and residual leaf rank."""
        if skip is None:
            skip = self.n - len(order)
        if index >= self.total(root) >> skip:
            return None
        # Restricting bits out of diagram order can create many temporary
        # nodes. Keep large ticket calculations separate from persistent roots
        # and compact them as the prefix narrows the set of choices.
        work = self
        next_copy = 4096 if len(order) >= 40 else 1 << 60
        bits = []
        for i in order:
            if len(work.v) > next_copy:
                compact = DD(self.n)
                root = work.map(root, lambda x:x, into=compact)
                work = compact
                next_copy = len(work.v) + max(150000, len(work.v))
            skip += 1
            low = work.fix(root, {i: 0})
            count = work.total(low) >> skip
            if index < count:
                bits.append(0)
                root = low
            else:
                bits.append(1)
                index -= count
                root = work.fix(root, {i: 1})
        return bits, index

    def exists(self, root, remove):
        v, l, h = self.v, self.l, self.h
        @cache
        def visit(x):
            if x < 2:
                return x
            i = v[x]
            a, b = visit(l[x]), visit(h[x])
            return self.either(a, b) if i in remove else self.node(i, a, b)
        ans = visit(root)
        visit.cache_clear()
        del visit
        return ans

    def sum_out(self, root, remove, cap=None):
        # Binary sum abstraction. Each missing eliminated level doubles the weight.
        v, l, h, n = self.v, self.l, self.h, self.n
        if cap is None:
            add = self.apply(lambda x, y: x+y, sym=True, one=0)
        else:
            add = self.apply(lambda x, y: min(x+y, cap), sym=True, zero=self.term(cap), one=0)
        num = [0]
        for i in range(n):
            num.append(num[-1] + (i in remove))
        def child(y, start):
            z = visit(y)
            k = num[v[y]] - num[start]
            if cap == 2 and k:
                return add(z, z)
            for _ in range(k):
                z = add(z, z)
            return z
        @cache
        def visit(x):
            i = v[x]
            if i == n:
                return x
            a, b = child(l[x], i+1), child(h[x], i+1)
            return add(a, b) if i in remove else self.node(i, a, b)
        ans = child(root, 0)
        visit.cache_clear()
        del visit
        add.clear()
        return ans

    def minimal(self, root, monotone=False):
        """Keep sets having no proper successful subset, including across skipped levels."""
        v, l, h, n = self.v, self.l, self.h, self.n
        @cache
        def upward(x):
            if monotone or x < 2:
                return x
            a = upward(l[x])
            return self.node(v[x], a, self.either(a, upward(h[x])))
        @cache
        def visit(x, i):
            if x == 0 or i == n:
                return x
            if v[x] > i:
                return self.node(i, visit(x, i+1), 0)
            a = visit(l[x], i+1)
            b = self.diff(visit(h[x], i+1), upward(l[x]))
            return self.node(i, a, b)
        ans = visit(root, 0)
        visit.cache_clear()
        del visit
        upward.cache_clear()
        return ans

    def sizes(self, root, ignored=0):
        """Generating polynomial evaluated in a base too large for carries."""
        n, v, l, h = self.n, self.v, self.l, self.h
        shift = n+1
        variable = 1 << shift
        powers = [1]
        def scale(a, k):
            if not k or not a:
                return a
            while k >= len(powers):
                powers.append(powers[-1] * (1+variable))
            return a * powers[k]
        @cache
        def visit(x):
            if x < 2:
                return x
            i = v[x]+1
            return scale(visit(l[x]), v[l[x]]-i) + (scale(visit(h[x]), v[h[x]]-i) << shift)
        val = scale(visit(root), v[root])
        visit.cache_clear()
        del visit
        if ignored:
            val //= (variable + 1)**ignored
        return [(val >> (shift*k)) & (variable-1) for k in range(n+1-ignored)]


def pair_ranks(n, rank):
    """Unrank a pair of distinct members of a single ordered set."""
    if rank >= n*(n-1)//2:
        return None
    def before(i):
        return i*(2*n-i-1)//2
    lo, hi = 0, n-1
    while hi-lo > 1:
        mid = (lo+hi)//2
        if before(mid) <= rank:
            lo = mid
        else:
            hi = mid
    return lo, lo+1+rank-before(lo)


def word(bits):
    return ''.join('1' if b else '0' for b in bits)
