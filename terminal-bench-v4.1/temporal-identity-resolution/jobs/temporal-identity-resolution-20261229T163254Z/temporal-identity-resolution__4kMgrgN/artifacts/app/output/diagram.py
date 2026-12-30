"""Reduced ordered decision diagrams. Zero is the empty set, negative
handles are terminals. Internal handles increase in topological order.
"""
from functools import lru_cache
from collections import defaultdict
from array import array


class Diagram:
    def __init__(self, n):
        self.n = n
        self.var = [n]
        self.low = [0]
        self.high = [0]
        self.unique = [{} for _ in range(n)]

    def node(self, v, a, b):
        if a == b:
            return a
        tbl = self.unique[v]
        key = (a, b)
        u = tbl.get(key)
        if u is None:
            u = tbl[key] = len(self.var)
            self.var.append(v)
            self.low.append(a)
            self.high.append(b)
        return u

    def cube(self, assignments, val=-1):
        for i, bit in sorted(assignments, reverse=True):
            val = self.node(i, 0, val) if bit else self.node(i, val, 0)
        return val

    def operation(self, kind, limit=None, cache_size=300000):
        """Build one memoized binary operator to reuse across a computation."""
        var, low, high, node = self.var, self.low, self.high, self.node
        # 'plus' adds two costs encoded as -(1 + cost), saturating to zero.
        # 'min' takes the minimum in the same encoding. 'sum' adds counts.
        absorbing = kind in ('plus', 'and', 'times')
        idem = kind in ('min', 'or', 'and')
        boolean = kind in ('or', 'and')

        @lru_cache(cache_size)
        def apply(x, y):
            if x == y and idem:
                return x
            if x == 0 or y == 0:
                return 0 if absorbing else x or y
            if boolean:
                if x < 0 or y < 0:
                    return -1 if kind == 'or' else max(x, y)
            elif kind == 'plus':
                if x == -1 or y == -1:
                    return y if x == -1 else x
            elif kind == 'min' and (x == -1 or y == -1):
                return -1
            if x < 0 and y < 0:
                if kind == 'plus':
                    z = x + y + 1
                    return z if z >= -1 - limit else 0
                if kind == 'min':
                    return max(x, y)
                if kind == 'sum':
                    return x + y
                if kind == 'times':
                    return -x * y
                raise ValueError(kind)
            i = var[x] if x > 0 else self.n
            j = var[y] if y > 0 else self.n
            if i == j:
                return node(i, apply(low[x], low[y]), apply(high[x], high[y]))
            if i > j:
                x, y, i = y, x, j
            return node(i, apply(low[x], y), apply(high[x], y))
        return apply

    def map(self, root, terminal, dest=None, rename=None):
        dest = dest or self
        memo = {}
        var, low, high, node = self.var, self.low, self.high, dest.node

        def rec(u):
            if u <= 0:
                return terminal(u)
            if u not in memo:
                i = var[u]
                memo[u] = node(i if rename is None else rename[i],
                               rec(low[u]), rec(high[u]))
            return memo[u]
        return rec(root)

    def boolean(self, root, dest=None):
        return self.map(root, lambda t: -int(t < 0), dest)

    def restrict(self, root, assignments, dest=None, rename=None):
        """Cofactor, optionally copying into a smaller variable space."""
        dest = dest or self
        memo = {}
        var, low, high, node = self.var, self.low, self.high, dest.node

        def rec(u):
            if u <= 0:
                return u
            if u not in memo:
                i = var[u]
                if i in assignments:
                    val = rec(high[u] if assignments[i] else low[u])
                else:
                    val = node(i if rename is None else rename[i],
                               rec(low[u]), rec(high[u]))
                memo[u] = val
            return memo[u]
        return rec(root)

    def eval(self, u, bits):
        while u > 0:
            u = self.high[u] if bits[self.var[u]] else self.low[u]
        return u

    def levels(self, root):
        levels = [[] for _ in range(self.n)]
        seen = set()
        todo = [root]
        while todo:
            u = todo.pop()
            if u > 0 and u not in seen:
                seen.add(u)
                levels[self.var[u]].append(u)
                todo.append(self.low[u])
                todo.append(self.high[u])
        return levels

    def hist(self, root):
        """Total assignment count for each nonzero terminal."""
        var, low, high, n = self.var, self.low, self.high, self.n
        if root <= 0:
            return {root: 1 << n} if root else {}
        hist = defaultdict(int)
        hist[root] = 1 << var[root]
        for i, level in enumerate(self.levels(root)):
            for u in level:
                t = hist.pop(u)
                for y in (low[u], high[u]):
                    if y:
                        hist[y] += t << ((var[y] if y > 0 else n) - i - 1)
        return dict(hist)

    def compare(self, l, r, select):
        """Classify pairs of terminals and build the selected set in one pass."""
        dst = Diagram(self.n)
        levels = [dict() for _ in range(self.n)]
        var, low, high = self.var, self.low, self.high
        labels = {}
        def rec(a, b):
            if a <= 0 and b <= 0:
                if not a and not b:
                    return 0
                return labels.setdefault((a, b), -1-len(labels))
            va, vb = var[a] if a > 0 else self.n, var[b] if b > 0 else self.n
            i = min(va, vb)
            cache = levels[i]
            key = (a, b)
            if key not in cache:
                cache[key] = dst.node(i, rec(low[a] if va == i else a, low[b] if vb == i else b),
                                      rec(high[a] if va == i else a, high[b] if vb == i else b))
            return cache[key]
        root = rec(l, r)
        levels.clear()
        counts = dst.hist(root)
        spectrum = sorted([[-a-1, -b-1, counts[t]] for (a, b), t in labels.items()])
        cls = {t: ('gain' if not a else 'loss' if not b else 'keep')
               for (a, b), t in labels.items()}
        filtered = Diagram(self.n)
        roots = {c: dst.map(root, lambda t: -int(cls.get(t) == c), filtered)
                 for c in select}
        return spectrum, filtered, roots

    def ones(self, root):
        """Number of models through each high edge, including skipped levels."""
        n, var, low, high = self.n, self.var, self.low, self.high
        levels = self.levels(root)
        totals = {}
        def below(u, i):
            return (totals[u] << (var[u]-i)) if u > 0 else (int(u != 0) << (n-i))
        for i in reversed(range(n)):
            for u in levels[i]:
                totals[u] = below(low[u], i+1) + below(high[u], i+1)
        count = below(root, 0)
        diff = [0]*n
        prefix = defaultdict(int)
        if root > 0:
            prefix[root] = 1 << var[root]
        for i, level in enumerate(levels):
            for u in level:
                t = prefix.pop(u)
                diff[i] += t * (below(high[u], i+1) - below(low[u], i+1))
                for y in (low[u], high[u]):
                    if y > 0:
                        prefix[y] += t << (var[y]-i-1)
        return count, [(count+x)//2 for x in diff]

    def unrank(self, root, index, order, weight=None, remainder=False):
        """Unrank in an arbitrary permutation of the diagram's variables.

        A fixed variable uses both copies of its selected branch. This keeps
        skipped-variable factors constant over all the subsequent queries.
        """
        if weight is None:
            weight = lambda t: int(bool(t))
        var, low, high, n = self.var, self.low, self.high, self.n
        levels = self.levels(root)
        val = {}
        # Values at nodes are scaled by 2**(number of preceding levels).
        def get(x):
            if x > 0:
                return val[x]
            return weight(x) << n
        for level in reversed(levels):
            for u in level:
                val[u] = (get(low[u]) + get(high[u])) >> 1
        if index >= get(root):
            return None
        bits = [-1]*n
        # Only ancestors of the current variable can change. Cache support
        # sets to skip earlier fixed branches and disconnected subgraphs.
        support = {0: 0}
        for i in reversed(range(n)):
            for u in levels[i]:
                support[u] = (1 << i) | support.get(low[u], 0) | support.get(high[u], 0)

        for v in order:
            mark = 1 << v
            old = {}
            def trial(u):
                if u <= 0 or u in old or not (support[u] & mark):
                    return get(u)
                i = var[u]
                old[u] = val[u]
                if i == v:
                    x = get(low[u])
                elif bits[i] == -1:
                    x = (trial(low[u]) + trial(high[u])) >> 1
                else:
                    x = trial(high[u] if bits[i] else low[u])
                val[u] = x
                return x
            index <<= 1
            z = trial(root)
            if index < z:
                bits[v] = 0
            else:
                bits[v] = 1
                index -= z
                for u, prev in old.items():
                    val[u] = 2 * prev - val[u]
        return (bits, index >> len(order)) if remainder else bits


def minimal(d, root, items=None, monotone=False):
    """Count inclusion-minimal satisfying sets as a zero-suppressed diagram.

    For an included variable, discard a suffix if it contains ANY solution
    omitting that variable. This also works for nonmonotone appeals.
    """
    n, var, low, high = d.n, d.var, d.low, d.high
    union = d.operation('or')
    @lru_cache(None)
    def upward(u):
        if u <= 0 or monotone:
            return u
        a = upward(low[u])
        return d.node(var[u], a, union(a, upward(high[u])))

    zv, zl, zh = array('i',[n]), array('i',[0]), array('i',[0])
    table = [{} for _ in range(n)]
    def node(i, a, b):
        if not b:
            return a
        key = (a << 32)+b
        layer = table[i]
        u = layer.get(key)
        if u is None:
            u = layer[key] = len(zv)
            zv.append(i)
            zl.append(a)
            zh.append(b)
        return u

    # Use compact fixed-size replacement tables for larger products.
    memo = {}
    tags = payload = None
    def subtract(u, f):
        nonlocal tags, payload
        if not u or f == -1:
            return 0
        if not f:
            return u
        i = zv[u] if u > 0 else n
        while f > 0 and var[f] < i:
            f = low[f]
        if f <= 0:
            return 0 if f else u
        key = (u << 32)+f
        if tags is None:
            v = memo.get(key)
            if v is not None:
                return v
        else:
            slot = ((u*143137)^f) & 0xffffff
            if tags[slot] == key:
                return payload[slot]
        a, b = (low[f], high[f]) if var[f] == i else (f, f)
        v = node(i, subtract(zl[u], a), subtract(zh[u], b))
        if tags is None and len(memo) >= 1500000:
            tags = array('Q',[0])*(1<<24)
            payload = array('i',[0])*(1<<24)
            for k,t in memo.items():
                slot = (((k >> 32)*143137)^k) & 0xffffff
                tags[slot],payload[slot] = k,t
            memo.clear()
        if tags is None:
            memo[key] = v
        else:
            slot = ((u*143137)^f) & 0xffffff
            tags[slot],payload[slot] = key,v
        return v

    solved = {}
    def solve(u):
        if u <= 0:
            return u
        if u not in solved:
            a, b = low[u], high[u]
            solved[u] = -1 if a == -1 else node(var[u], solve(a),
                         subtract(solve(b), a if monotone else upward(a)))
        return solved[u]
    compiled = monotone and root > 18000
    if compiled:
        from zsolve import build
        z, zv, zl, zh, uses = build(d, root)
    else:
        z = solve(root)
    memo.clear()
    tags = payload = None
    union.cache_clear()
    solved.clear()
    upward.cache_clear()
    table.clear()
    shift = n+1
    if items is not None:
        ids = sorted(q['id'] for q in items)
        marks = {s: 1 << (n-1-i) for i, s in enumerate(ids)}
    # Free size polynomials after their last use. Their integer widths
    # can be much larger than those of the decision diagram handles.
    if not compiled:
        uses = array('i',[0])*len(zv)
        if z > 0:
            uses[z] += 1
        for u in range(z,0,-1):
            if uses[u]:
                if zl[u] > 0:
                    uses[zl[u]] += 1
                if zh[u] > 0:
                    uses[zh[u]] += 1
    values = {0:(0,0,0,0),-1:(1,0,1,0)}
    def take(u):
        if u > 0:
            uses[u] -= 1
            if not uses[u]:
                return values.pop(u)
        return values[u]
    for u in range(1,z+1):
        if not uses[u]:
            continue
        p, f, w, m = take(zl[u])
        q, g, t, h = take(zh[u])
        p += q << shift
        if items is not None:
            item = items[zv[u]]
            h |= marks[item['id']]
            g += item['fee']
            if not w or g < f:
                f, w, m = g, t, h
            elif g == f:
                w += t
                m = max(m, h)
        values[u] = p, f, w, m
    p, f, w, m = values[z]
    counts = [(p >> (shift*i)) & ((1 << shift)-1) for i in range(n+1)]
    if items is None:
        return counts
    return dict(sizes=[[i, x] for i, x in enumerate(counts) if x],
                fee=f, ways=w, ids=[s for s in ids if m & marks[s]])


def certificates(dd, root, items, word):
    d = Diagram(dd.n)
    intersect = d.operation('and')
    @lru_cache(None)
    def rejected(u):
        if u <= 0:
            return 0 if u else -1
        i = dd.var[u]
        a, b = rejected(dd.low[u]), rejected(dd.high[u])
        return d.node(i, intersect(a, b), b if word[i] else a)
    z = rejected(root)
    rejected.cache_clear()
    intersect.cache_clear()
    return minimal(d, z, items, monotone=True)


def pair_indices(n, rank):
    """Unrank a two-element subset by its increasing pair of ranks."""
    start, end = 0, n-1
    while start+1 < end:
        mid = (start+end)//2
        if mid*(2*n-1-mid)//2 <= rank:
            start = mid
        else:
            end = mid
    return start, start + 1 + rank - start*(2*n-1-start)//2
