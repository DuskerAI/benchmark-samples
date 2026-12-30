"""Reduced ordered decision diagrams, with arbitrary values at the leaves."""
from collections import defaultdict
from functools import cache


class DD:
    # Terminals 0 and 1 are reserved for numeric 0 and 1 respectively.
    def __init__(self, n):
        self.n = n
        self.var = []
        self.lo = []
        self.hi = []
        self.unique = [{} for _ in range(n)]
        self.leaves = {}
        self.terminal(0)
        self.terminal(1)

    def terminal(self, value):
        t = self.leaves.get(value)
        if t is None:
            t = len(self.var)
            self.leaves[value] = t
            self.var.append(self.n)
            self.lo.append(value)
            self.hi.append(value)
        return t

    def node(self, v, a, b):
        if a == b:
            return a
        # Packed child pair. Even one billion nodes far exceeds the
        # process memory budget. The odd stride mixes both child IDs.
        table = self.unique[v]
        key = a*1000000007+b
        t = table.get(key)
        if t is None:
            t = len(self.var)
            table[key] = t
            self.var.append(v)
            self.lo.append(a)
            self.hi.append(b)
        return t

    def binary(self, op, *, zero=False, neutral=None, idem=False, sym=True):
        """Memoize a pointwise operation. zero means 0 is absorbing."""
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        node, term = self.node, self.terminal
        memo = {}
        keys = results = None
        mask = (1<<24)-1

        def clear():
            nonlocal keys,results
            memo.clear()
            keys = results = None

        def apply(a, b):
            nonlocal keys,results
            if zero and (not a or not b):
                return 0
            if a == neutral:
                return b
            if b == neutral or (idem and a == b):
                return a
            if sym and a > b:
                a, b = b, a
            key = a*1000000007+b
            if keys is None:
                t = memo.get(key)
                if t is not None:
                    return t
                if len(memo)>2500000:
                    # Keep large cross-products bounded. A collision merely
                    # evicts a previous result. Always verify the exact key.
                    from array import array
                    keys = array('Q',[0])*(mask+1)
                    results = array('I',[0])*(mask+1)
                    for k,r in memo.items():
                        idx = k & mask
                        keys[idx] = k+1
                        results[idx] = r
                    memo.clear()
            elif keys[key & mask]==key+1:
                return results[key & mask]
            x, y = var[a], var[b]
            if x < y:
                t = node(x, apply(lo[a], b), apply(hi[a], b))
            elif x > y:
                t = node(y, apply(a, lo[b]), apply(a, hi[b]))
            elif x == n:
                t = term(op(lo[a], lo[b]))
            else:
                t = node(x, apply(lo[a], lo[b]), apply(hi[a], hi[b]))
            if keys is None:
                memo[key] = t
            else:
                keys[key & mask] = key+1
                results[key & mask] = t
            return t

        apply.clear = clear
        return apply

    def both(self):
        return self.binary(min, zero=True, neutral=1, idem=True)

    def either(self):
        return self.binary(max, neutral=0, idem=True)

    def minus(self):
        # Boolean difference
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        node = self.node

        @cache
        def diff(a, b):
            if not a or a == b or b == 1:
                return 0
            if not b:
                return a
            x, y = var[a], var[b]
            if x < y:
                return node(x, diff(lo[a], b), diff(hi[a], b))
            if y < x:
                return node(y, diff(a, lo[b]), diff(a, hi[b]))
            return node(x, diff(lo[a], lo[b]), diff(hi[a], hi[b]))

        return diff

    def mapper(self, op):
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        node, term = self.node, self.terminal

        @cache
        def rec(t):
            v = var[t]
            if v == n:
                return term(op(lo[t]))
            return node(v, rec(lo[t]), rec(hi[t]))
        return rec

    def restrict(self, t, fixes):
        if not fixes:
            return t
        var, lo, hi, node = self.var, self.lo, self.hi, self.node
        last = max(fixes)

        @cache
        def rec(t):
            v = var[t]
            if v > last:
                return t
            b = fixes.get(v)
            if b is not None:
                return rec(hi[t] if b else lo[t])
            return node(v, rec(lo[t]), rec(hi[t]))

        result = rec(t)
        rec.cache_clear()
        return result

    def value(self, t, bits):
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        while var[t] < n:
            t = hi[t] if bits[var[t]] else lo[t]
        return lo[t]

    def histogram(self, t, active=None):
        """Count assignments, optionally over only a subsequence of the levels."""
        var, lo, hi = self.var, self.lo, self.hi
        levels = range(self.n + 1)
        if active is not None:
            levels = [0]
            for v in range(self.n):
                levels.append(levels[-1] + (v in active))
        mass = [defaultdict(int) for _ in levels]
        mass[var[t]][t] = 1 << levels[var[t]]
        for v in range(self.n):
            for a, m in mass[v].items():
                for b in (lo[a], hi[a]):
                    w = var[b]
                    mass[w][b] += m << (levels[w] - levels[v] - 1)
            mass[v].clear()
        return {lo[a]: m for a, m in mass[-1].items()}

    def counter(self):
        """Weighted count, with skipped variables included."""
        var, lo, hi, n = self.var, self.lo, self.hi, self.n

        @cache
        def suffix(t):
            v = var[t]
            if v == n:
                return lo[t]
            a, b = lo[t], hi[t]
            return ((suffix(a) << (var[a] - v - 1)) +
                    (suffix(b) << (var[b] - v - 1)))

        def total(t):
            return suffix(t) << var[t]
        total.suffix = suffix
        return total

    def marginals(self, t):
        """Sum of weights over inputs with each respective bit set."""
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        count = self.counter()
        total = count(t)
        diff = [0] * n
        mass = [defaultdict(int) for _ in range(n+1)]
        mass[var[t]][t] = 1 << var[t]
        for v in range(n):
            for a, m in mass[v].items():
                l, h = lo[a], hi[a]
                ml = m << (var[l] - v - 1)
                mh = m << (var[h] - v - 1)
                mass[var[l]][l] += ml
                mass[var[h]][h] += mh
                diff[v] += mh * count.suffix(h) - ml * count.suffix(l)
            mass[v].clear()
        return [(total + d) // 2 for d in diff]

    def unrank(self, t, rank, order):
        """Return assignment by level and leftover rank for a weighted function.

        The input diagram depends on a subset of 'order'. Variables outside
        'order' have already been fixed or summed away.
        """
        vals = [0]*self.n
        dd = self
        while True:
            result = dd._rank_chunk(t,rank,order,vals)
            if result is None:
                return None
            dd,t,rank,order = result
            if dd is None:
                return vals,rank

    def _rank_chunk(self,t,rank,order,vals):
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        # Keep restrictions in a temporary DAG. Original nodes are immutable,
        # and repeated tickets don't grow the shared unique table.
        count = self.counter()
        shift = n - len(order)
        total = count(t) >> shift
        if rank >= total:
            return None
        node = self.node
        start = len(var)
        threshold = start+max(650000,count.suffix.cache_info().currsize*4)
        for i,v in enumerate(order):
            shift += 1
            if var[t] >= v:
                a = lo[t] if var[t] == v else t
                b = hi[t] if var[t] == v else t
                num = count(a) >> shift
            else:
                memo = {}

                def split(x):
                    w = var[x]
                    if w > v:
                        return x, x
                    if w == v:
                        return lo[x], hi[x]
                    ab = memo.get(x)
                    if ab is None:
                        l0, l1 = split(lo[x])
                        h0, h1 = split(hi[x])
                        ab = (node(w, l0, h0), node(w, l1, h1))
                        memo[x] = ab
                    return ab

                a, b = split(t)
                memo.clear()
                split = None
                num = count(a) >> shift
            if rank < num:
                t = a
            else:
                t = b
                vals[v] = 1
                rank -= num
            if len(var)>threshold:
                count.suffix.cache_clear()
                small,(root,) = self.compact([t])
                self.truncate(start)
                return small,root,rank,order[i+1:]
        self.truncate(start)
        count.suffix.cache_clear()
        return None,t,rank,None

    def truncate(self, start):
        for i in range(start, len(self.var)):
            del self.unique[self.var[i]][self.lo[i]*1000000007+self.hi[i]]
        del self.var[start:]
        del self.lo[start:]
        del self.hi[start:]

    def compact(self, roots):
        """Copy just reachable nodes, preserving level numbers."""
        out = DD(self.n)
        var, lo, hi = self.var, self.lo, self.hi

        @cache
        def cp(t):
            v = var[t]
            if v == self.n:
                return out.terminal(lo[t])
            return out.node(v, cp(lo[t]), cp(hi[t]))
        result = [cp(r) for r in roots]
        cp.cache_clear()
        cp = None
        return out, result

    def abstract_sum(self, t, drop):
        """Sum a function over a subset of variables."""
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        prefix = [0]
        for v in range(n):
            prefix.append(prefix[-1] + (v in drop))
        plus = self.binary(lambda a,b: a+b, neutral=0)
        mul = self.binary(lambda a,b: a*b, zero=True, neutral=1)

        def child(v, a):
            d = prefix[var[a]] - prefix[v]
            b = rec(a)
            return mul(self.terminal(1 << d), b) if d else b

        @cache
        def rec(a):
            v = var[a]
            if v == n:
                return a
            l = child(v+1, lo[a])
            h = child(v+1, hi[a])
            return plus(l, h) if v in drop else self.node(v, l, h)
        result = child(0, t)
        rec.cache_clear()
        plus.clear()
        mul.clear()
        return result

    def minimum_sets(self, t, monotone=False):
        """ZDD of inclusion-minimal satisfying sets (skips mean absent).

        For the high child exclude the entire upward closure of the low
        child's solutions. A skipped variable of the ZDD is zero in the filter.
        """
        var, lo, hi, n = self.var, self.lo, self.hi, self.n
        either = self.either()

        @cache
        def up(t):
            if t < 2 or monotone:
                return t
            a = up(lo[t])
            return self.node(var[t], a, either(a, up(hi[t])))

        # ZDD nodes use a separate table, with the zero-suppression rule.
        # Many temporary products can share just a small number of distinct
        # resulting sets. Bound the product memo, retaining all canonical nodes.
        znode = [(n,0,0), (n,1,1)]
        uniq = [{} for i in range(n)]
        memo = {}

        def make(v, l, h):
            if not h:
                return l
            key = (l << 32) | h
            group = uniq[v]
            z = group.get(key)
            if z is None:
                z = len(znode)
                znode.append((v,l,h))
                group[key] = z
            return z

        keys = results = None
        mask = (1<<25)-1

        def exclude(z, t):
            nonlocal keys, results
            if not z or t==1:
                return 0
            if not t:
                return z
            v, l, h = znode[z]
            while var[t]<v:
                t = lo[t]
            if t==1:
                return 0
            if not t or z==1:
                return z
            key = (z<<32)|t
            if keys is None:
                r = memo.get(key)
                if r is not None:
                    return r
                if len(memo)>3500000:
                    from array import array
                    keys = array('Q',[0])*(mask+1)
                    results = array('I',[0])*(mask+1)
                    for k,x in memo.items():
                        idx = ((k>>32)*2654435769 + k) & mask
                        keys[idx] = k
                        results[idx] = x
                    memo.clear()
            else:
                idx = (z*2654435769 + t) & mask
                if keys[idx]==key:
                    return results[idx]
            if var[t]>v:
                r = make(v, exclude(l,t), exclude(h,t))
            else:
                r = make(v, exclude(l,lo[t]), exclude(h,hi[t]))
            if keys is None:
                memo[key] = r
            else:
                idx = (z*2654435769 + t) & mask
                keys[idx] = key
                results[idx] = r
            return r

        @cache
        def rec(t):
            if t < 2:
                return t
            a, b = lo[t], hi[t]
            return make(var[t], rec(a), exclude(rec(b), up(a)))

        root = rec(t)
        rec.cache_clear()
        up.cache_clear()
        memo.clear()
        keys = results = None
        uniq.clear()
        either.clear()
        # Retain only nodes reachable from the minimal family.
        if len(znode)>10000:
            final = znode[:2]
            rename = {0:0,1:1}
            def keep(z):
                if z in rename:
                    return rename[z]
                v,l,h = znode[z]
                final.append((v,keep(l),keep(h)))
                rename[z] = len(final)-1
                return len(final)-1
            root = keep(root)
            znode = final
            rename.clear()
        return znode, root


def zdd_hist(znode, root, n):
    # Pack the size generating function as a single exact integer.
    shift = n+1
    poly = [0, 1]
    for _, l, h in znode[2:]:
        poly.append(poly[l] + (poly[h] << shift))
    return unpack(poly[root], n+1, shift)


def unpack(value, size, shift):
    mask = (1 << shift)-1
    return [(value >> (shift*k)) & mask for k in range(size)]


def pair_ranks(count, ordinal):
    """Unrank an unordered pair in smaller-then-larger order."""
    if ordinal >= count*(count-1)//2:
        return None
    begin, end = 0, count-1
    while begin+1 < end:
        i = (begin+end)//2
        if ordinal < i*(2*count-i-1)//2:
            end = i
        else:
            begin = i
    return begin, begin+1+ordinal-begin*(2*count-begin-1)//2
