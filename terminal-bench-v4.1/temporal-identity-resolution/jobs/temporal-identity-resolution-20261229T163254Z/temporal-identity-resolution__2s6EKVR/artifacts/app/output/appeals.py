"""Provider suspensions. Use edge-valued diagrams for unrestricted costs."""
from collections import defaultdict
from functools import cache, lru_cache
from ledger import inf


class Costs:
    # A handle (c,u) denotes c plus the function at node u. Every nonconstant
    # node has minimum zero. Suspensions common to two alternatives can thus
    # change their baseline cost without splitting all later decisions.
    def __init__(self, n):
        self.var = [n]
        self.edges = [None]
        self.maximum = [0]
        self.unique = {}
        self.sums = {}
        self.mins = {}
        self.offsets = {}

    def node(self, i, a, b):
        if a == b:
            return a
        c = min(a[0], b[0])
        x, y = a[0]-c, b[0]-c
        key = (i, a[1], b[1], x, y)
        u = self.unique.get(key)
        if u is None:
            u = len(self.var)
            self.unique[key] = u
            self.var.append(i)
            self.edges.append(((x, a[1]), (y, b[1])))
            self.maximum.append(max(x+self.maximum[a[1]], y+self.maximum[b[1]]))
        return c, u

    def fork(self, u, i):
        return self.edges[u] if self.var[u] == i else ((0, u), (0, u))

    def add(self, a, b):
        x, u = a
        y, v = b
        c = x+y
        if c == inf:
            return inf, 0
        if u == 0 or v == 0:
            return c, u or v
        if u > v:
            u, v = v, u
        key = (u, v)
        r = self.sums.get(key)
        if r is None:
            i = min(self.var[u], self.var[v])
            a0, a1 = self.fork(u, i)
            b0, b1 = self.fork(v, i)
            r = self.node(i, self.add(a0, b0), self.add(a1, b1))
            self.sums[key] = r
        return c+r[0], r[1]

    def relative(self, a, base):
        # The baseline (minimum over all boundary states) is finite for
        # every subset of providers. Eliminate it before joining siblings.
        x, u = a
        y, v = base
        if x == inf:
            return inf, 0
        if u == v:
            return x-y, 0
        if not v:
            return x-y, u
        key = (u, v)
        z = self.offsets.get(key)
        if z is None:
            i = min(self.var[u], self.var[v])
            a0, a1 = self.fork(u, i)
            b0, b1 = self.fork(v, i)
            z = self.node(i, self.relative(a0, b0), self.relative(a1, b1))
            self.offsets[key] = z
        return x-y+z[0], z[1]

    def minimum(self, a, b):
        if a > b:
            a, b = b, a
        x, u = a
        y, v = b
        if u == v or y == inf or x+self.maximum[u] <= y:
            return a
        key = (u, v, y-x)
        r = self.mins.get(key)
        if r is None:
            i = min(self.var[u], self.var[v])
            a0, a1 = self.fork(u, i)
            (w0, b0), (w1, b1) = self.fork(v, i)
            r = self.node(i, self.minimum(a0, (w0+(y-x), b0)),
                          self.minimum(a1, (w1+(y-x), b1)))[1]
            self.mins[key] = r
        return x, r


def acceptance(s, request, names):
    pos = {name:i for i, name in enumerate(names)}
    n = len(names)
    dd = Costs(n)
    @cache
    def pay(prov, penalty):
        p = penalty, 0
        for i in sorted((pos[x] for x in prov), reverse=True):
            p = dd.node(i, p, (0, 0))
        return p
    @cache
    def extra(optional):
        h = (0, 0)
        for prov, w in optional:
            h = dd.add(h, pay(prov, w))
        return h

    d = s.d
    mask, bits = d.claim(request["claims"])
    opt, need = [], []
    for i in range(d.n):
        sel = sum(((mask>>j)&1)<<k for k, j in enumerate(d.questions[i]))
        val = sum(((bits>>j)&1)<<k for k, j in enumerate(d.questions[i]))
        free, forced = [], []
        for u, pat in enumerate(s.pattern[i]):
            a = b = (0, 0)
            for c in d.children[i]:
                a = dd.add(a, opt[c][u])
                b = dd.add(b, need[c][u])
            free.append(a)
            forced.append(b if pat&sel == val else (inf, 0))
        row1, row2 = [], []
        for v, base in enumerate(s.fixed[i]):
            a = b = (inf, 0)
            for u, x in enumerate(base):
                if x == inf:
                    continue
                term = dd.add((x, 0), extra(tuple(s.optional[i].get((v, u), ()))))
                a = dd.minimum(a, dd.add(term, free[u]))
                b = dd.minimum(b, dd.add(term, forced[u]))
            row1.append(a)
            row2.append(b)
        # A forced cost above the same boundary's free cost plus slack
        # cannot take part in a successful appeal. Erase absolute costs
        # that no longer influence the difference at the district root.
        base = min(row1)
        for other in set(row1):
            base = dd.minimum(base, other)
        normalized = []
        claimed = []
        for a, b in zip(row1, row2):
            y = dd.relative(a, base)
            normalized.append(y)
            if a == b:
                claimed.append(y)
            else:
                limit = (y[0]+s.slack+1, y[1])
                claimed.append(dd.minimum(dd.relative(b, base), limit))
        opt.append(normalized)
        need.append(claimed)
    variables = [n, n]
    branches = [None, None]
    unique = {}
    def mk(i, a, b):
        if a == b:
            return a
        k = (i, a, b)
        r = unique.get(k)
        if r is None:
            unique[k] = r = len(variables)
            variables.append(i)
            branches.append((a, b))
        return r
    @cache
    def within(a, b, limit):
        # claimed cost a <= unrestricted cost b + limit
        if a == b:
            return int(limit >= 0)
        if limit >= dd.maximum[a]:
            return 1
        if -limit > dd.maximum[b]:
            return 0
        i = min(dd.var[a], dd.var[b])
        (x, u), (y, v) = dd.fork(a, i)
        (z, h), (w, k) = dd.fork(b, i)
        return mk(i, within(u, h, limit+z-x), within(v, k, limit+w-y))
    x, a = need[-1][0]
    y, b = opt[-1][0]
    root = within(a, b, s.slack+y-x) if x != inf else 0
    within.cache_clear()
    extra.cache_clear()
    pay.cache_clear()
    return variables, branches, root


class Messages:
    """Multi-terminal diagrams carrying both conditional cost vectors."""
    def __init__(self, n):
        self.var = [n]
        self.branch = [None]
        self.unique = {}
        self.values = [None]
        self.table = {}

    def leaf(self, x):
        k = self.table.get(x)
        if k is None:
            k = -len(self.values)
            self.values.append(x)
            self.table[x] = k
        return k

    def node(self, i, lo, hi):
        if lo == hi:
            return lo
        key = i, lo, hi
        u = self.unique.get(key)
        if u is None:
            u = self.unique[key] = len(self.var)
            self.var.append(i)
            self.branch.append((lo, hi))
        return u

    def close(self, root):
        self.root = root
        self.unique.clear()
        self.table.clear()
        return self


def vector_acceptance(s, request, names):
    # Combine both children and all active local votes at once. Normalize
    # immediately, before interning any decision node. Terminal zero means
    # every possible boundary assignment already violates the slack limit.
    pos = {x:i for i, x in enumerate(names)}
    n = len(names)
    d = s.d
    claims = request["claims"]
    mask, bits = d.claim(claims)
    cap = s.slack+1
    def merge(i, L, R):
        k = len(s.states[i])
        g = Messages(n)
        sel = sum(((mask>>j)&1)<<p for p, j in enumerate(d.questions[i]))
        val = sum(((bits>>j)&1)<<p for p, j in enumerate(d.questions[i]))
        allowed = [u for u in range(k) if s.pattern[i][u]&sel == val]
        if not allowed or not L.root or not R.root:
            return g.close(0)
        sets = {}
        bygroup = defaultdict(list)
        for (v, u), lst in s.optional[i].items():
            for ps, p in lst:
                j = sets.setdefault(ps, len(sets))
                bygroup[j].append((v, u, p))
        drops = defaultdict(int)
        for group, j in sets.items():
            for provider in group:
                drops[pos[provider]] |= 1<<j
        attesters = sorted(drops.items())
        aux = Messages(n)
        @cache
        def local(j, active):
            if j == len(attesters):
                return -1-active
            v, remove = attesters[j]
            return aux.node(v, local(j+1, active), local(j+1, active&~remove))
        start = local(0, (1<<len(sets))-1)
        local.cache_clear()
        @cache
        def matrix(active):
            m = [x[:] for x in s.fixed[i]]
            while active:
                j = (active&-active).bit_length()-1
                for v, u, w in bygroup[j]:
                    m[v][u] += w
                active &= active-1
            return m

        def calculate(a, b, c):
            m = matrix(-1-c)
            left, right = L.values[-a], R.values[-b]
            free = [x+y for x, y in zip(left[0], right[0])]
            need = [x+y for x, y in zip(left[1], right[1])]
            un, con = [], []
            ok = False
            for row in m:
                f = min(x+y for x, y in zip(row, free))
                if f == inf:
                    un.append(f)
                    con.append(f)
                else:
                    h = min(row[u]+need[u] for u in allowed)
                    ok |= h < f+cap
                    un.append(f)
                    con.append(min(h, f+cap))
            if not ok:
                return 0
            if i == d.n-1:
                return -1
            offset = min(un)
            return g.leaf((tuple(x-offset for x in un), tuple(x-offset for x in con)))

        lv, rv, av = L.var, R.var, aux.var
        lb, rb, ab = L.branch, R.branch, aux.branch
        @cache
        def combine(a, b, c):
            if not a or not b:
                return 0
            x = lv[a] if a > 0 else n
            y = rv[b] if b > 0 else n
            z = av[c] if c > 0 else n
            j = min(x, y, z)
            if j == n:
                return calculate(a, b, c)
            l, h = lb[a] if x == j else (a, a)
            v, w = rb[b] if y == j else (b, b)
            p, q = ab[c] if z == j else (c, c)
            return g.node(j, combine(l, v, p), combine(h, w, q))

        out = combine(L.root, R.root, start)
        combine.cache_clear()
        matrix.cache_clear()
        return g.close(out)
    stack = {}
    for i in range(d.n):
        inputs = [stack.pop(c) for c in d.children[i]]
        if len(inputs) < 2:
            leaf = Messages(n)
            zero = (0,)*len(s.states[i])
            leaf.close(leaf.leaf((zero, zero)))
            inputs += [leaf]*(2-len(inputs))
        stack[i] = merge(i, *inputs)
    last = stack[d.n-1]
    var = [n, n]+last.var[1:]
    branches = [None, None]+[tuple(0 if not t else 1 if t < 0 else t+1 for t in pair)
                          for pair in last.branch[1:]]
    root = last.root
    return var, branches, (0 if not root else 1 if root < 0 else root+1)


def provider_order(s, request):
    # Put each provider near the office where its evidence has the most
    # interactions with other offices. Also consider a path following
    # co-attestations, which can run across an otherwise independent tree.
    d = s.d
    q = {e["id"]:e for e in d.data["evidence"]}
    degree = defaultdict(int)
    groups = defaultdict(set)
    cross = set()
    active = []
    for key, rec, i, bad in s.evid:
        ps = tuple(sorted(set(s.providers.get(key, ()))))
        if any(b != bad[0] for b in bad[1:]) and any(0 < len(b) < len(s.states[i]) for b in bad):
            cross.add(i)
            degree[q[key]["x"]] += 1
            degree[q[key]["y"]] += 1
        if ps and any(bad):
            groups[i].add(ps)
            active.append((i, ps, q[key]))
    freq = defaultdict(lambda:defaultdict(int))
    for i, ps, e in active:
        for p in ps:
            freq[p][i] += 1+degree[e["x"]]+degree[e["y"]]
    at = [[] for _ in range(d.n)]
    for p, f in freq.items():
        at[max(f, key=lambda h:(f[h], h))].append(p)
    for row in at:
        row.sort()
    def walk(i):
        yield i
        for c in d.children[i]:
            yield from walk(c)
    pre = list(walk(d.n-1))
    tree = [p for i in pre for p in at[i]]
    unused = sorted(set(request["providers"])-set(tree))
    if len(tree) < 4:
        return tree+unused
    neighbors = defaultdict(lambda:defaultdict(int))
    factors = []
    def couple(local, w):
        if len(local) < 2:
            return
        factors.append((local, w))
        if len(local) <= 24:
            for a in local:
                for b in local:
                    if a != b:
                        neighbors[a][b] += w
    for i in groups:
        local = set()
        for ps in groups[i]:
            local.update(ps)
            couple(ps, 3)
        couple(local, 1)
    # Include the nearest provider-bearing offices across coupled edges.
    connected = [[] for i in range(d.n)]
    for i in range(d.n):
        prefix = [at[i]] if at[i] else []
        for c in d.children[i]:
            if c in cross:
                if prefix:
                    for x in connected[c]:
                        couple(tuple(prefix[0]+x), 3)
                if not at[i]:
                    prefix.extend(connected[c])
        connected[i] = prefix
    rem = dict.fromkeys(tree)
    path = []
    while rem:
        def priority(a):
            past = sum(k for b, k in neighbors[a].items() if b not in rem)
            future = sum(k for b, k in neighbors[a].items() if b in rem)
            return (not past, future-past, -past)
        p = min(rem, key=priority)
        path.append(p)
        del rem[p]
    def cost(order):
        pos = {p:j for j, p in enumerate(order)}
        cut = [0]*len(order)
        for group, w in factors:
            lo, hi = min(pos[p] for p in group), max(pos[p] for p in group)
            for j in range(lo, hi):
                cut[j] += w
        return sum(1<<(t//2) for t in cut)
    chosen = tree if cross and cost(tree) < 8*cost(path) else path
    # A single provider affecting many far apart votes is better fixed
    # before branching on the different local providers.
    chosen = sorted(chosen, key=lambda p:-len(freq[p]) if len(freq[p]) >= 5 else 0)
    return chosen+unused


def minimum_polynomial(var, branches, root, n, X):
    # The minimal subsets form an antichain. Represent it with a
    # zero-suppressed diagram, so that unused providers are simply absent.
    level = [n, n]
    edges = [None, None]
    ids = {}
    def node(i, a, b):
        if not b:
            return a
        key = i, a, b
        u = ids.get(key)
        if u is None:
            u = ids[key] = len(level)
            level.append(i)
            edges.append((a, b))
        return u

    @lru_cache(500000)
    def avoid(a, b):
        # Retain members of a that contain no member of b.
        if b == 1 or not a or a == b:
            return 0
        if not b or a == 1:
            return a
        if level[b] < level[a]:
            return avoid(a, edges[b][0])
        l, h = edges[a]
        if level[b] > level[a]:
            return node(level[a], avoid(l, b), avoid(h, b))
        x, y = edges[b]
        return node(level[a], avoid(l, x), avoid(avoid(h, x), y))

    family = [0, 1]
    for u in range(2, len(var)):
        a, b = branches[u]
        x = family[a]
        family.append(node(var[u], x, avoid(family[b], x)))
    avoid.cache_clear()
    ids.clear()
    @cache
    def gen(u):
        if u < 2:
            return u
        x, y = edges[u]
        return gen(x)+X*gen(y)
    return gen(family[root])


def shrink(var, branches, root, names):
    # At a cut in a layered diagram, its width is the number of distinct
    # suffix functions. Exchanging consecutive variables changes one width
    # only. Keep the better cuts, then reduce the optimized diagram again.
    n = len(names)
    layers = []
    prefix = [root]
    for k in range(n):
        seen = {}
        layer = []
        for u in prefix:
            a, b = branches[u] if var[u] == k else (u, u)
            layer.append((seen.setdefault(a, len(seen)), seen.setdefault(b, len(seen))))
        prefix = list(seen)
        layers.append(layer)
    def exchange(i):
        old = layers[i+1]
        new = []
        ids = {}
        for x, y in layers[i]:
            a, b = old[x]
            c, d = old[y]
            new.append((ids.setdefault((a, c), len(ids)), ids.setdefault((b, d), len(ids))))
            if len(ids) > len(old):
                return False
        if len(ids) < len(old):
            layers[i+1] = list(ids)
            layers[i] = new
            names[i], names[i+1] = names[i+1], names[i]
            return True
        return False
    for j in range(14):
        delta = 0
        for i in (range(n-1) if j%2 == 0 else range(n-2, -1, -1)):
            delta += exchange(i)
        if not delta:
            break
    var = [n, n]
    branches = [None, None]
    remap = prefix
    for i in range(n-1, -1, -1):
        line = []
        for a, b in layers[i]:
            if a == b:
                line.append(remap[a])
            else:
                line.append(len(var))
                var.append(i)
                branches.append((remap[a], remap[b]))
        remap = line
        layers[i] = None
    return var, branches, remap[0]


def review(s, request):
    if not request["claims"]:
        from math import comb
        n = len(request["providers"])
        return dict(accepted=[comb(n, i) for i in range(n+1)],
                    minimal=[1]+[0]*n, swings={p:[[0]*n, [0]*n] for p in request["providers"]})
    names = provider_order(s, request)
    n = len(names)
    largest = max(len({ps for votes in t.values() for ps, w in votes}) for t in s.optional)
    # Many votes involving unrelated providers in a single office would
    # require a large local truth table. In this case apply them individually.
    builder = acceptance if largest > 10 else vector_acceptance
    var, branches, root = builder(s, request, names)
    if len(var) > 5000:
        var, branches, root = shrink(var, branches, root, names)
    width = n+1
    X = 1<<width
    anyset = [(1+X)**j for j in range(n+1)]
    def coeff(poly, n):
        return [(poly>>(i*width)) & (X-1) for i in range(n+1)]
    if len(var) > 35000:
        from swings import counts
        acc, stats = counts(var, branches, root, names)
        return dict(accepted=acc, minimal=coeff(minimum_polynomial(var, branches, root, n, X), n), swings=stats)
    def split(u, i):
        return branches[u] if var[u] == i else (u, u)
    # Each polynomial covers variables from the node to the last provider.
    polys = [0, 1]
    def total(a, i):
        return anyset[var[a]-i]*polys[a]
    for a in range(2, len(var)):
        l, h = branches[a]
        polys.append(total(l, var[a]+1)+X*total(h, var[a]+1))
    @lru_cache(650000)
    def both(a, b):
        if a == 0 or b == 0:
            return 0
        if a == b or b == 1:
            return polys[a]
        if a == 1:
            return polys[b]
        i = min(var[a], var[b])
        x, y = split(a, i)
        v, w = split(b, i)
        return (anyset[min(var[x], var[v])-i-1]*both(x, v)
                + X*anyset[min(var[y], var[w])-i-1]*both(y, w))
    prefixes = [0]*len(var)
    prefixes[root] = anyset[var[root]]
    opens, closes = [0]*n, [0]*n
    for u in range(len(var)-1, 1, -1):
        p = prefixes[u]
        prefixes[u] = 0
        if not p:
            continue
        i = var[u]
        l, h = branches[u]
        shared = anyset[min(var[l], var[h])-i-1]*both(l, h)
        opens[i] += p*(total(h, i+1)-shared)
        closes[i] += p*(total(l, i+1)-shared)
        prefixes[l] += p*anyset[var[l]-i-1]
        prefixes[h] += p*X*anyset[var[h]-i-1]
    both.cache_clear()
    acc = coeff(total(root, 0), n)
    prefixes.clear()
    polys.clear()
    return dict(accepted=acc, minimal=coeff(minimum_polynomial(var, branches, root, n, X), n),
                swings={p:[coeff(opens[i], n-1), coeff(closes[i], n-1)] for i, p in enumerate(names)})
