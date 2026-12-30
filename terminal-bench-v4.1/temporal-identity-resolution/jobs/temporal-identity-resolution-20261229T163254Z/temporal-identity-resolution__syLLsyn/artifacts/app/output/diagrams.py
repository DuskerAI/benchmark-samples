"""Reduced ordered decision diagrams with arbitrary, interned leaves.

Node numbers are local to a manager. A nonpositive number is a leaf.
Variables need not occur on every path. Skipped variables remain free.
"""
from collections import defaultdict
from functools import cache
from math import isqrt

TRUE = -1
FALSE = 0


def combination_ranks(n, index):
    """Indices of the two elements of a lexicographically ranked pair."""
    k = n * (n - 1) // 2 - index
    length = (3 + isqrt(8 * k - 7)) // 2
    first = n - length
    return first, first + 1 + length * (length - 1) // 2 - k


class DD:
    def __init__(self, n):
        self.n = n
        self.values = [0, 1]
        self.terminals = {0: 0, 1: -1}
        self.nodes = [(n, 0, 0)]
        self.unique = {}
        self.limit = None

    def leaf(self, value):
        v = self.terminals.get(value)
        if v is None:
            v = -len(self.values)
            self.terminals[value] = v
            self.values.append(value)
        return v

    def top(self, u):
        return self.nodes[u][0] if u > 0 else self.n

    def split(self, u, i):
        if u > 0:
            j, a, b = self.nodes[u]
            if j == i:
                return a, b
        return u, u

    def node(self, i, lo, hi):
        if lo == hi:
            return lo
        key = (i, lo, hi)
        x = self.unique.get(key)
        if x is None:
            x = len(self.nodes)
            if self.limit and x >= self.limit:
                raise OverflowError('decision diagram size')
            self.unique[key] = x
            self.nodes.append(key)
        return x

    def truth(self, root):
        return self.map(root, lambda t: int(bool(t)))

    def map(self, root, function):
        make = self.node
        values = self.values
        memo = {}

        def visit(x):
            if x in memo:
                return memo[x]
            if x <= 0:
                v = self.leaf(function(values[-x]))
            else:
                i, a, b = self.nodes[x]
                v = make(i, visit(a), visit(b))
            memo[x] = v
            return v

        result = visit(root)
        memo.clear()
        return result

    def copy(self, other, root, names=None):
        """Import under an order-preserving renaming of the variables."""
        memo = {}

        def visit(u):
            if u <= 0:
                return self.leaf(other.values[-u])
            if u not in memo:
                i, a, b = other.nodes[u]
                memo[u] = self.node(i if names is None else names[i], visit(a), visit(b))
            return memo[u]

        result = visit(root)
        memo.clear()
        return result

    def compact(self, *roots):
        target = DD(self.n)
        return target, [target.copy(self, r) for r in roots]

    def operator(self, function, *, symmetric=False, zero=False, identity=None,
                 idempotent=False):
        """Create a memoized binary pointwise operation."""
        memo, nodes, make, values = {}, self.nodes, self.node, self.values
        leaf = self.leaf

        def apply(a, b):
            if zero and (a == 0 or b == 0):
                return 0
            if identity is not None:
                if a == identity:
                    return b
                if b == identity:
                    return a
            if idempotent and a == b:
                return a
            if symmetric and a > b:
                a, b = b, a
            key = a, b
            found = memo.get(key)
            if found is not None:
                return found
            if a <= 0 and b <= 0:
                out = leaf(function(values[-a], values[-b]))
            else:
                if a > 0 and (b <= 0 or nodes[a][0] < nodes[b][0]):
                    i, l, h = nodes[a]
                    out = make(i, apply(l, b), apply(h, b))
                elif b > 0 and (a <= 0 or nodes[b][0] < nodes[a][0]):
                    i, l, h = nodes[b]
                    out = make(i, apply(a, l), apply(a, h))
                else:
                    i, l, h = nodes[a]
                    _, r, s = nodes[b]
                    out = make(i, apply(l, r), apply(h, s))
            memo[key] = out
            return out

        apply.clear = memo.clear
        return apply

    def combine(self, a, b, function, **kwargs):
        op = self.operator(function, **kwargs)
        out = op(a, b)
        op.clear()
        return out

    def both(self, a, b):
        return self.combine(a, b, min, zero=True, identity=-1, symmetric=True, idempotent=True)

    def minus(self, a, b):
        return self.combine(a, b, lambda x, y: x if not y else 0)

    def restrict(self, root, fixed):
        if not fixed or root <= 0:
            return root
        last = max(fixed)
        nodes = self.nodes
        memo = {}

        def visit(u):
            if u <= 0 or nodes[u][0] > last:
                return u
            if u not in memo:
                i, l, h = nodes[u]
                if i in fixed:
                    memo[u] = visit(h if fixed[i] else l)
                else:
                    memo[u] = self.node(i, visit(l), visit(h))
            return memo[u]

        out = visit(root)
        memo.clear()
        return out

    def read(self, root, word):
        while root > 0:
            i, l, h = self.nodes[root]
            root = h if word[i] else l
        return self.values[-root]

    def project(self, root, remove, operation=None, twice=None):
        """Eliminate variables by summation or another associative operation.

        twice(x, k) combines 2**k copies of x for a run of absent tests.
        """
        if not remove:
            return root
        pref = [0]
        for i in range(self.n):
            pref.append(pref[-1] + (i in remove))
        if operation is None:
            op = self.operator(lambda a, b: a + b, symmetric=True, identity=0)
            twice = lambda x, k: x << k
        else:
            op = operation
        memo, scale = {}, {}

        def expand(u, k):
            if not k or twice is None or not u:
                return u
            key = u, k
            if key not in scale:
                if u <= 0:
                    scale[key] = self.leaf(twice(self.values[-u], k))
                else:
                    i, l, h = self.nodes[u]
                    scale[key] = self.node(i, expand(l, k), expand(h, k))
            return scale[key]

        def visit(u, start):
            i = self.top(u)
            if u <= 0 or pref[start] == pref[-1]:
                v = u
            elif u in memo:
                v = memo[u]
            else:
                _, l, h = self.nodes[u]
                a = visit(l, i + 1)
                b = visit(h, i + 1)
                v = memo[u] = op(a, b) if i in remove else self.node(i, a, b)
            return expand(v, pref[i] - pref[start])

        result = visit(root, 0)
        memo.clear()
        scale.clear()
        if operation is None:
            op.clear()
        return result

    def levels(self, root):
        buckets = [[] for _ in range(self.n)]
        seen = set()
        stack = [root]
        while stack:
            v = stack.pop()
            if v <= 0 or v in seen:
                continue
            seen.add(v)
            j, lo, hi = self.nodes[v]
            buckets[j].append(v)
            stack.append(lo)
            stack.append(hi)
        return buckets

    def positions(self, variables):
        if variables is None:
            return range(self.n + 1)
        pos = [0] * (self.n + 1)
        for j, i in enumerate(sorted(variables)):
            pos[i] = j
        pos[self.n] = len(variables)
        return pos

    def histogram(self, root, variables=None):
        """Number of words reaching each leaf value."""
        pos = self.positions(variables)
        prefixes = defaultdict(int)
        prefixes[root] = 1 << pos[self.top(root)]
        for i, bucket in enumerate(self.levels(root)):
            for u in bucket:
                t = prefixes.pop(u)
                _, a, b = self.nodes[u]
                prefixes[a] += t << (pos[self.top(a)] - pos[i] - 1)
                prefixes[b] += t << (pos[self.top(b)] - pos[i] - 1)
        return {self.values[-u]: count for u, count in prefixes.items()}

    def weights(self, root, variables=None):
        """Count weighted suffixes, starting at each node's first test."""
        pos = self.positions(variables)
        levels = self.levels(root)
        mass = {}
        for i in reversed(range(self.n)):
            for u in levels[i]:
                _, a, b = self.nodes[u]
                x = mass[a] if a > 0 else self.values[-a]
                y = mass[b] if b > 0 else self.values[-b]
                mass[u] = ((x << (pos[self.top(a)] - pos[i] - 1))
                           + (y << (pos[self.top(b)] - pos[i] - 1)))
        return levels, mass

    def ones(self, root):
        """For each test integrate its bit against the leaf weights."""
        levels, mass = self.weights(root)
        prefixes = defaultdict(int)
        prefixes[root] = 1 << self.top(root)
        total = (mass[root] if root > 0 else self.values[-root]) << self.top(root)
        # A skipped bit has the same number of completions in both directions.
        # Only actual tests contribute to the difference between 1 and 0.
        out = []
        for i, bucket in enumerate(levels):
            difference = 0
            for u in bucket:
                _, a, b = self.nodes[u]
                k = prefixes.pop(u)
                x, y = k << (self.top(a) - i - 1), k << (self.top(b) - i - 1)
                prefixes[a] += x
                prefixes[b] += y
                difference += y * (mass[b] if b > 0 else self.values[-b])
                difference -= x * (mass[a] if a > 0 else self.values[-a])
            out.append((total + difference) // 2)
        return out

    def count(self, root, variables=None):
        if root <= 0:
            return self.values[-root] << (self.n if variables is None else len(variables))
        _, weights = self.weights(root, variables)
        return weights[root] << self.positions(variables)[self.top(root)]

    def rank(self, root, order, rank):
        """Select a word by external order. Its leaf value is its multiplicity.

        Work down a sequence of cofactors, removing the tested variable even
        when it is skipped. Temporary nodes are local to the unranking query.
        """
        k = len(order)
        # Each cofactor is used once. Copy only the reachable nodes and
        # rewrite incoming arcs in place to avoid retaining earlier prefixes.
        nodes = {}
        values = self.values
        mass = {0: 0}
        levels = self.levels(root)
        for group in reversed(levels):
            for v in group:
                i, a, b = nodes[v] = self.nodes[v]
                if a <= 0:
                    mass[a] = values[-a] << k
                if b <= 0:
                    mass[b] = values[-b] << k
                mass[v] = (mass[a] + mass[b]) >> 1
        if root <= 0:
            mass[root] = values[-root] << k
        if rank >= mass[root]:
            return None
        chosen = {}
        cur = root
        for step, i in enumerate(order):
            changed = {}
            touched = []

            def zero(v):
                if v <= 0 or nodes[v][0] > i:
                    return mass[v]
                if v not in changed:
                    j, a, b = nodes[v]
                    changed[v] = mass[a] if j == i else (zero(a) + zero(b)) >> 1
                    touched.append(v)
                return changed[v]

            count = zero(cur) >> (step + 1)
            bit = chosen[i] = int(rank >= count)
            if bit:
                rank -= count
            # Children precede parents in touched. Reuse the map for the
            # replacement node numbers after the rank decision.
            for v in touched:
                j, a, b = nodes[v]
                if j == i:
                    changed[v] = b if bit else a
                else:
                    l, h = changed.get(a, a), changed.get(b, b)
                    if l == h:
                        changed[v] = l
                    else:
                        changed[v] = v
                        nodes[v] = (j, l, h)
                        mass[v] = (mass[l] + mass[h]) >> 1
            cur = changed.get(cur, cur)
        nodes.clear()
        mass.clear()
        return chosen, rank

    def minimal(self, root, upward=False):
        """Keep true sets with no true proper subset."""
        or_op = self.operator(max, symmetric=True, identity=0, idempotent=True)
        diff = self.operator(lambda a, b: int(bool(a and not b)))

        @cache
        def close(v):
            if v <= 0 or upward:
                return v
            i, l, h = self.nodes[v]
            low = close(l)
            return self.node(i, low, or_op(low, close(h)))

        @cache
        def visit(u, start):
            if u == 0 or start == self.n:
                return u
            i = self.top(u)
            if i > start:
                return self.node(start, visit(u, start + 1), 0)
            _, l, h = self.nodes[u]
            lo = visit(l, i + 1)
            hi = diff(visit(h, i + 1), close(l))
            return self.node(i, lo, hi)

        result = visit(root, 0)
        close.cache_clear()
        visit.cache_clear()
        or_op.clear()
        diff.clear()
        return result

    def by_size(self, root, skip=None):
        """Generating polynomial of a Boolean family, optionally excluding a test."""
        n = self.n - (skip is not None)
        bits = n + 1
        x = 1 << bits
        pos = self.positions([i for i in range(self.n) if i != skip])
        free = [1]
        for _ in range(n):
            free.append(free[-1] * (1 + x))
        memo = {}

        def count(v, start):
            i = pos[self.top(v)]
            if v <= 0:
                val = int(v != 0)
            elif v in memo:
                val = memo[v]
            else:
                _, l, h = self.nodes[v]
                val = memo[v] = count(l, i + 1) + (count(h, i + 1) << bits)
            return val * free[i - start]

        total = count(root, 0)
        memo.clear()
        return [(total >> (i * bits)) & (x - 1) for i in range(n + 1)]
