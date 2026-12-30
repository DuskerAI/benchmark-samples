"""Reciprocal nominations and common-neighbor counts over full public words."""
from functools import lru_cache
from collections import defaultdict
import gc
from diagram import Diagram, pair_indices


def plan_order(default, req, left, right):
    # Each crossing bundle requires remembering whether it has already fired.
    d = left.d
    fixed = set(req['fixed'])
    bundles = [set(d.qindex[q] for q in qs if q not in fixed)
               for _, qs in req['charges']]
    groups = [(1, v) for v in bundles if len(v) > 1]
    if not groups:
        return default
    active = [any(len(set(bad)) > 1 for s in (left, right) for *_, bad in s.votes[i])
              for i in range(d.n)]
    # Include structural interactions when judging alternate variable orders.
    rep = []
    for i, qs in enumerate(d.questions):
        members = set(qs)
        for c in d.children[i]:
            if active[c]:
                members.update(rep[c])
        if len(members) > 1:
            groups.append((3, members))
        rep.append({min(members)} if members else set())
    def score(order):
        pos = {q: j for j, q in enumerate(order)}
        diff = [0]*len(order)
        for weight, g in groups:
            diff[min(pos[q] for q in g)] += weight
            diff[max(pos[q] for q in g)] -= weight
        peak = acc = total = 0
        for v in diff:
            acc += v
            peak = max(acc, peak)
            total += acc
        return peak, total
    if score(default)[0] < 9:
        return default
    linked = {q: [] for q in default}
    for i, (w, g) in enumerate(groups):
        for q in g:
            linked[q].append(i)
    def greedy(seq):
        rem = [len(g) for _, g in groups]
        def cost(q):
            value = 0
            for j in linked[q]:
                w, g = groups[j]
                if rem[j] == len(g):
                    value += 3*w
                elif rem[j] == 1:
                    value -= 8*w
                else:
                    value -= 4*w
            return value
        todo = list(seq)
        out = []
        while todo:
            q = min(todo, key=cost)
            todo.remove(q)
            out.append(q)
            for j in linked[q]:
                rem[j] -= 1
        return out
    candidate = min([default, list(range(len(default))), greedy(default),
                     greedy(reversed(default))], key=score)
    return candidate


class Matrix:
    """Four arcs for the two bits at a position, with 00 first and 11 last.

    Terminal -k is weight k, zero is absent. Skips represent free bit pairs.
    """
    def __init__(self, n):
        self.n = n
        self.var = [n]
        self.arc = [None]
        self.unique = [{} for _ in range(n)]

    def level(self, x):
        return self.var[x] if x > 0 else self.n

    def split(self, x, i):
        return self.arc[x] if x > 0 and self.var[x] == i else (x,)*4

    def node(self, i, a, b, c, d):
        if a == b == c == d:
            return a
        row = (a, b, c, d)
        table = self.unique[i]
        x = table.get(row)
        if x is None:
            x = table[row] = len(self.var)
            self.arc.append(row)
            self.var.append(i)
        return x

    def transform(self, u, f, dest=None):
        dest = dest or self
        table = {}
        def rec(x):
            if x <= 0:
                return f(x)
            if x not in table:
                a, b, c, e = self.arc[x]
                table[x] = dest.node(self.var[x], rec(a), rec(b), rec(c), rec(e))
            return table[x]
        return rec(u)

    def row(self, x, fixed, d):
        memo = {}
        def rec(u):
            if u <= 0:
                return u
            if u not in memo:
                i = self.var[u]
                j = fixed[i]*2
                row = self.arc[u]
                memo[u] = d.node(i, rec(row[j]), rec(row[j+1]))
            return memo[u]
        return rec(x)

    def adder(self):
        @lru_cache(400000)
        def add(x, y):
            if not x or not y:
                return x or y
            if x < 0 and y < 0:
                return x+y
            i = min(self.level(x), self.level(y))
            a, b, c, d = self.split(x, i)
            e, f, g, h = self.split(y, i)
            return self.node(i, add(a, e), add(b, f), add(c, g), add(d, h))
        return add

    def totals(self, root):
        """Sum of all entries, sum of diagonal entries."""
        n = self.n
        memo = {}
        def rec(x, i):
            if x <= 0:
                return -x << (2*(n-i)), -x << (n-i)
            j = self.var[x]
            if x not in memo:
                a, b, c, d = self.arc[x]
                t, u = rec(a, j+1)
                v, w = rec(d, j+1)
                memo[x] = (t+v+rec(b, j+1)[0]+rec(c, j+1)[0], u+w)
            t, u = memo[x]
            return t << (2*(j-i)), u << (j-i)
        return rec(root, 0)

    def hist(self, root):
        levels = [[] for _ in range(self.n)]
        seen = set()
        todo = [root]
        while todo:
            x = todo.pop()
            if x > 0 and x not in seen:
                seen.add(x)
                levels[self.var[x]].append(x)
                todo.extend(self.arc[x])
        count = defaultdict(int)
        if root:
            count[root] = 1 << (2*self.level(root))
        for i, level in enumerate(levels):
            for x in level:
                m = count.pop(x)
                for y in self.arc[x]:
                    if y:
                        count[y] += m << (2*(self.level(y)-i-1))
        return count

    def flips(self, root):
        # Every approved link is one-to-one. A nonempty suffix therefore
        # cannot skip a level, since a skip would imply several nominations.
        n = self.n
        @lru_cache(None)
        def size(x):
            if x <= 0:
                return int(x != 0)
            return sum(size(y) for y in self.arc[x])
        diff = [0]*n
        counts = {root: 1} if root else {}
        for i in range(n):
            after = defaultdict(int)
            for x, m in counts.items():
                a, b, c, e = self.arc[x]
                diff[i] += m*(size(b)+size(c))
                for y in (a, b, c, e):
                    if y > 0:
                        after[y] += m
            counts = after
        size.cache_clear()
        return diff

    def project(self, root, dest, side, existence=False):
        """For each endpoint, find its cheapest price and cap ties at two.

        Labels encode 2*(price + 1) for a unique nomination, one more for a tie.
        """
        @lru_cache(300000)
        def better(x, y):
            if not x or not y:
                return x or y
            if x < 0 and y < 0:
                if existence:
                    return -1
                if -x//2 == -y//2:
                    return -((-x//2)*2+1)
                return max(x,y)
            i = min(dest.var[x] if x > 0 else dest.n, dest.var[y] if y > 0 else dest.n)
            a, b = (dest.low[x], dest.high[x]) if x > 0 and dest.var[x] == i else (x, x)
            c, d = (dest.low[y], dest.high[y]) if y > 0 and dest.var[y] == i else (y, y)
            return dest.node(i, better(a, c), better(b, d))
        cache = {}
        def rec(x, i):
            if not x:
                return 0
            j = self.level(x)
            if x < 0:
                z = -1 if existence else 2*x
            else:
                if x not in cache:
                    a, b, c, d = self.arc[x]
                    if side:
                        b, c = c, b
                    u = better(rec(a, j+1), rec(b, j+1))
                    v = better(rec(c, j+1), rec(d, j+1))
                    cache[x] = dest.node(j, u, v)
                z = cache[x]
            if i < j and not existence:
                z = better(z, z)
            return z
        ans = rec(root, 0)
        better.cache_clear()
        return ans


def prices(req, positions, old, new, sets):
    n = len(positions)
    costs = Diagram(n)
    limit = req['limit']
    fixed = {positions[q] for q in req['fixed']}
    lc, lo = sets.ones(old)
    rc, ro = sets.ones(new)
    same, differ = set(), set()
    for i in range(n):
        if lo[i] in (0, lc) and ro[i] in (0, rc):
            (differ if bool(lo[i]) != bool(ro[i]) else same).add(i)
    offset = 0
    terms = defaultdict(int)
    for price, ids in req['charges']:
        bundle = {positions[q] for q in ids}
        if bundle & differ:
            offset += price
        else:
            key = tuple(sorted(bundle - same - fixed))
            if key:
                terms[key] += price
    if fixed & differ or offset > limit:
        return costs, 0
    mandatory = defaultdict(int)
    for qs, w in terms.items():
        for q in qs:
            mandatory[q] += w
    fixed.update(q for q, w in mandatory.items() if w+offset > limit)
    f = costs.cube([(q, 0) for q in fixed-same], -1-offset)
    plus = costs.operation('plus', limit)
    for qs, w in sorted(terms.items(), reverse=True):
        leaf = -1
        for i in reversed(qs):
            if i not in fixed:
                leaf = costs.node(i, leaf, -1-w)
        f = plus(f, leaf)
    plus.cache_clear()
    return costs, f


def eligible(sets, old, new, costs, cost):
    m = Matrix(sets.n)
    n = sets.n
    cache = {}
    def rec(a, b, c):
        if not a or not b or not c:
            return 0
        if a < 0 and b < 0 and c < 0:
            return c
        key = (a, b, c)
        val = cache.get(key)
        if val is not None:
            return val
        i = min(sets.var[a] if a > 0 else n, sets.var[b] if b > 0 else n,
                costs.var[c] if c > 0 else n)
        x, y = (sets.low[a], sets.high[a]) if a > 0 and sets.var[a] == i else (a, a)
        u, v = (sets.low[b], sets.high[b]) if b > 0 and sets.var[b] == i else (b, b)
        p, q = (costs.low[c], costs.high[c]) if c > 0 and costs.var[c] == i else (c, c)
        val = cache[key] = m.node(i, rec(x,u,p), rec(x,v,q), rec(y,u,q), rec(y,v,p))
        return val
    root = rec(old, new, cost)
    cache.clear()
    return m, root


def reciprocal(m, root, d, left, right):
    n = m.n
    out = Matrix(n)
    cache = {}
    def rec(x, a, b):
        if not x or not a or not b:
            return 0, 0
        if a < 0 and b < 0:
            t = -a//2
            if t != -b//2:
                return 0, 0
            if x < 0:
                if -x != t:
                    return 0, 0
                return x, x if (a | b) % 2 == 0 else 0
        key = (x, a, b)
        val = cache.get(key)
        if val is not None:
            return val
        i = min(m.level(x), d.var[a] if a > 0 else n, d.var[b] if b > 0 else n)
        y, z = (d.low[a], d.high[a]) if a > 0 and d.var[a] == i else (a, a)
        u, v = (d.low[b], d.high[b]) if b > 0 and d.var[b] == i else (b, b)
        p, q, r, s = m.split(x, i)
        al, aa = rec(p, y, u)
        bl, ba = rec(q, y, v)
        cl, ca = rec(r, z, u)
        el, ea = rec(s, z, v)
        val = cache[key] = (out.node(i, al, bl, cl, el), out.node(i, aa, ba, ca, ea))
        return val
    both, approved = rec(root, left, right)
    cache.clear()
    return out, both, approved


def neighbors(rel, link):
    """Compute K(a,b) = sum_c link(a,c)*link(b,c) by matrix multiplication."""
    out = Matrix(rel.n)
    add = out.adder()

    @lru_cache(400000)
    def multiply(x, y, k):
        if not x or not y:
            return 0
        if x < 0 and y < 0:
            return -(1 << (rel.n-k))
        i = min(rel.level(x), rel.level(y))
        if i > k:
            z = multiply(x, y, k+1)
            return add(z, z)
        a, b, c, d = rel.split(x, i)
        e, f, g, h = rel.split(y, i)
        j = i+1
        return out.node(i,
            add(multiply(a,e,j), multiply(b,f,j)),
            add(multiply(a,g,j), multiply(b,h,j)),
            add(multiply(c,e,j), multiply(d,f,j)),
            add(multiply(c,g,j), multiply(d,h,j)))
    z = multiply(link, link, 0)
    multiply.cache_clear()
    add.cache_clear()
    return out, z


def first_pair(matrix, root, order, rank):
    """Rank the weighted upper triangle in public order.

    equal contains pairs whose prefixes still agree. greater has already
    established the order, summing over discarded bits of the second endpoint.
    An equal prefix contributes half its off-diagonal weight.
    """
    n = matrix.n
    equal, greater = root, 0
    a = [0]*n
    m = matrix
    for j, i in enumerate(order):
        dst = Matrix(n)
        add = dst.adder()
        tails = {}
        def copy(u):
            if u <= 0:
                return u
            if u not in tails:
                x, y, z, w = m.arc[u]
                tails[u] = dst.node(m.var[u], copy(x), copy(y), copy(z), copy(w))
            return tails[u]
        memo = {}
        def restrict(x, k):
            if x <= 0:
                return x
            t = m.var[x]
            if t >= i:
                return copy(m.arc[x][k] if t == i else x)
            key = (x, k)
            if key not in memo:
                p, q, r, s = m.arc[x]
                memo[key] = dst.node(t, restrict(p,k), restrict(q,k), restrict(r,k), restrict(s,k))
            return memo[key]
        def step(bit):
            v = restrict(equal, bit*3)
            u = add(restrict(greater, bit*2), restrict(greater, bit*2+1))
            if not bit:
                u = add(u, restrict(equal, 1))
            return v, u
        v, u = step(0)
        t, diag = dst.totals(v)
        x = dst.totals(u)[0]
        # Variables restricted above appear free in the new diagrams.
        k = j+1
        zero = (((t >> (2*k)) - (diag >> k)) >> 1) + (x >> (2*k))
        if rank >= zero:
            rank -= zero
            a[i] = 1
            v, u = step(1)
        equal, greater = v, u
        add.cache_clear()
        memo.clear()
        tails.clear()
        m = dst
    d = Diagram(n)
    row = matrix.row(root, a, d)
    # 'greater' is now the total weight on this row strictly after a.
    skip = sum(-t*c for t, c in d.hist(row).items()) + greater
    b, k = d.unrank(row, skip+rank, order, lambda t: -t, remainder=True)
    return a, b, k


def word(bits, order):
    return ''.join(str(bits[i]) for i in order)


def rectangle(rel, link, weights, root, order, rank):
    a, b, k = first_pair(weights, root, order, rank)
    d = Diagram(rel.n)
    both = d.operation('and')(rel.row(link, a, d), rel.row(link, b, d))
    count = sum(d.hist(both).values())
    first, second = pair_indices(count, k)
    c = d.unrank(both, first, order)
    e = d.unrank(both, second, order)
    return [word(z, order) for z in (a, b, c, e)]


def one_round(sets, old, new, costs, cost, order, tickets, start):
    n = sets.n
    pools = [sum(sets.hist(x).values()) for x in (old, new)]
    eligible_rel, elig = eligible(sets, old, new, costs, cost)
    nominations = Diagram(n)
    l = eligible_rel.project(elig, nominations, 0)
    r = eligible_rel.project(elig, nominations, 1)
    bands = defaultdict(lambda: [0, 0, 0, 0])
    for side, node in enumerate((l, r)):
        for x, count in nominations.hist(node).items():
            bands[-x//2-1][side] += count
    rel, links, approved = reciprocal(eligible_rel, elig, nominations, l, r)
    del eligible_rel, nominations
    for x, count in rel.hist(links).items():
        bands[-x-1][2] += count
    for x, count in rel.hist(approved).items():
        bands[-x-1][3] += count
    table = [[k, *bands[k]] for k in sorted(bands)]
    nlinks, napproved = (sum(row[i] for row in table) for i in (3, 4))
    flips = rel.flips(approved)
    forks, rectangles = [0, 0], 0
    if nlinks != napproved:
        # A relation consisting only of approved edges cannot contain forks
        # or rectangles. Otherwise use the counts of common neighbors.
        boolrel = Matrix(n)
        link = rel.transform(links, lambda t: -int(bool(t)), boolrel)
        k, kr = neighbors(boolrel, link)
        total, diagonal = k.totals(kr)
        wt = Matrix(n)
        w = k.transform(kr, lambda t: -(t*(t+1)//2), wt)
        del k
        all_pairs, diag_pairs = wt.totals(w)
        forks = [diag_pairs, (total-diagonal)//2]
        rectangles = (all_pairs-diag_pairs)//2
    if napproved:
        old_used = rel.project(approved, sets, 0, True)
        new_used = rel.project(approved, sets, 1, True)
        cut = sets.operation('and')
        old = cut(old, sets.map(old_used, lambda t: 0 if t else -1))
        new = cut(new, sets.map(new_used, lambda t: 0 if t else -1))
        cut.cache_clear()
    answers = []
    for p, q in tickets[start:start+1] if napproved else tickets[start:]:
        pair = rect = None
        if p < napproved:
            a = sets.unrank(old_used, p, order)
            d = Diagram(n)
            b = d.unrank(rel.row(approved, a, d), 0, order)
            pair = [word(a, order), word(b, order)]
        if q < rectangles:
            rect = rectangle(boolrel, link, wt, w, order, q)
        answers.append(dict(pool=pools, bands=table, flips=[flips[i] for i in order],
                            forks=forks, rectangles=rectangles, pair=pair, rectangle=rect))
    return answers, old, new


def migrate(req, directory, sets, roots, order):
    old, new = roots['loss'], roots['gain']
    positions = {q: order[i] for q, i in directory.qindex.items()}
    if old and new:
        costs, cost = prices(req, positions, old, new, sets)
    else:
        costs, cost = Diagram(sets.n), 0
    tickets = req['tickets']
    out = []
    while len(out) < len(tickets):
        part, old, new = one_round(sets, old, new, costs, cost, order, tickets, len(out))
        out.extend(part)
        gc.collect()
    return out
