"""Dispatch books with shared private choices and Pareto excess fronts."""
from functools import lru_cache
from collections import defaultdict
from diagram import Diagram, pair_indices
import gc


class Plan:
    def __init__(self, req, futures):
        d = futures[0].d
        self.w = w = len(futures)
        self.n = len(d.public)
        full = (1 << w)-1
        self.events = []
        self.masks = []         # futures in which each book variable occurs
        self.h = []             # book variables making up the heading
        self.pub = {}           # public index -> scenario projection level
        self.pins = {}          # row -> owner -> projection assignments
        self.words = [[None]*self.n for _ in futures]
        dispatch = {d.qindex[q] for q in req['dispatch']}
        pinned = set(req['pins'])
        self.possible = True
        binding = {}
        for i in d.order:
            start = len(self.events)
            for r in d.office_rows[i]:
                if r not in pinned:
                    continue
                domains = [set(s.domains[r]) for s in futures]
                if not set.intersection(*domains):
                    self.possible = False
                    return
                codes = sorted(set.union(*domains))
                bits = (len(codes)-1).bit_length()
                self.pins[r] = {
                    c: [(len(self.events)+j, (v >> j) & 1) for j in range(bits)]
                    for v, c in enumerate(codes)}
                for _ in range(bits):
                    self.events.append(('pin', -1, None, None))
            local = [q for q in d.questions[i] if q in dispatch]
            flags = {d.public[q]['id']: 1 << j for j, q in enumerate(local)}
            for q in local:
                self.pub[q] = len(self.events)
                pos = len(self.masks)
                binding[q] = pos
                self.h.append(pos)
                self.masks.append(full)
                for word in self.words:
                    word[q] = pos
                self.events.append(('disp', pos, flags[d.public[q]['id']], None))
            for q in d.questions[i]:
                if q in dispatch:
                    continue
                self.pub[q] = len(self.events)
                signals = req['channels'][d.public[q]['id']]
                # Identical readings for all signals can share a single bit
                # even before the local dispatch choices are known.
                groups = defaultdict(int)
                for j in range(w):
                    groups[tuple(readings[j] for g, b, readings in signals)] |= 1 << j
                span = tuple(groups.values())
                pos = len(self.masks)
                for j, m in enumerate(span):
                    self.masks.append(m)
                    for t in range(w):
                        if m & (1 << t):
                            self.words[t][q] = pos+j
                force = []
                for heading in range(1 << len(local)):
                    first = {}
                    src = []
                    for j, key in enumerate(groups):
                        obs = tuple(key[k] for k, (g, b, _) in enumerate(signals)
                                    if g is None or int(bool(heading & flags[g])) == b)
                        src.append(first.setdefault(obs, j))
                    force.append(tuple(src))
                self.events.append(('chan', pos, span, force))
            if len(self.events) > start:
                self.events.append(('end', -1, None, None))
        self.order = [self.h.index(binding[q]) for q in sorted(dispatch)]
        self.body = [j for j in range(len(self.masks)) if j not in self.h]
        self.relabel = {x: i for i, x in enumerate(self.body)}
        self.book_order = list(dict.fromkeys(self.relabel[j] for row in self.words for j in row
                                             if j in self.relabel))

    def build(self, futures):
        """Traverse the scenario projections synchronously. A pinned private
        branch is existentially eliminated by pointwise Pareto union.
        """
        d = Diagram(len(self.events))
        roots = tuple(s.release(d, self.pub, self.pins) for s in futures)
        dd = Diagram(len(self.masks))
        fronts = [()]
        ids = {}
        def intern(front):
            t = ids.get(front)
            if t is None:
                t = ids[front] = -len(fronts)
                fronts.append(front)
            return t

        @lru_cache(200000)
        def merge(x, y):
            if x == y or not y:
                return x
            if not x:
                return y
            if x < 0 and y < 0:
                out = []
                for v in sorted(set(fronts[-x]) | set(fronts[-y])):
                    if not any(all(a <= b for a, b in zip(u, v)) for u in out):
                        out.append(v)
                return intern(tuple(out))
            i = min(dd.var[x] if x > 0 else dd.n, dd.var[y] if y > 0 else dd.n)
            a, b = (dd.low[x], dd.high[x]) if x > 0 and dd.var[x] == i else (x, x)
            c, e = (dd.low[y], dd.high[y]) if y > 0 and dd.var[y] == i else (y, y)
            return dd.node(i, merge(a, c), merge(b, e))

        events, w = self.events, self.w
        var, low, high = d.var, d.low, d.high
        @lru_cache(450000)
        def rec(i, states, gates):
            if i == len(events):
                return intern((tuple(-z-1 for z in states),))
            kind, pos, info, force = events[i]
            if kind == 'end':
                return rec(i+1, states, 0)
            a = tuple(low[z] if z > 0 and var[z] == i else z for z in states)
            b = tuple(high[z] if z > 0 and var[z] == i else z for z in states)
            if kind != 'chan':
                x = 0 if 0 in a else rec(i+1, a, gates)
                y = 0 if 0 in b else rec(i+1, b, gates | (info or 0))
                return merge(x, y) if kind == 'pin' else dd.node(pos, x, y)
            src = force[gates]
            def expand(j, bits, chosen):
                if j == len(info):
                    child = tuple(b[t] if chosen & (1 << t) else a[t] for t in range(w))
                    return rec(i+1, child, gates)
                m = info[j]
                v = -1 if src[j] == j else (bits >> src[j]) & 1
                x = y = 0
                if v != 1 and not (m & impossible0):
                    x = expand(j+1, bits, chosen)
                if v != 0 and not (m & impossible1):
                    y = expand(j+1, bits | (1 << j), chosen | m)
                return dd.node(pos+j, x, y)
            impossible0 = sum(1 << t for t in range(w) if not a[t])
            impossible1 = sum(1 << t for t in range(w) if not b[t])
            return expand(0, 0, 0)
        root = rec(0, roots, 0)
        rec.cache_clear()
        merge.cache_clear()
        return dd, root, fronts


def project(d, root, keep, weighted=False):
    """Sum the book indicator over all variables outside keep."""
    dest = Diagram(len(keep))
    pos = {v: j for j, v in enumerate(keep)}
    add = dest.operation('sum')
    skips = [0]
    for i in range(d.n):
        skips.append(skips[-1] + int(i not in pos))
    @lru_cache(200000)
    def scale(u, k):
        if not k:
            return u
        if u <= 0:
            return u << k
        return dest.node(dest.var[u], scale(dest.low[u], k), scale(dest.high[u], k))
    table = {}
    def rec(u, i):
        if u <= 0:
            return (u if weighted else -int(bool(u))) << (skips[-1]-skips[i])
        j = d.var[u]
        if u not in table:
            a, b = rec(d.low[u], j+1), rec(d.high[u], j+1)
            table[u] = dest.node(pos[j], a, b) if j in pos else add(a, b)
        return scale(table[u], skips[j]-skips[i])
    out = rec(root, 0)
    scale.cache_clear()
    add.cache_clear()
    table.clear()
    return dest, out


def differences(d, root, plan, capacity, total):
    """Count pairs which agree on a specified set of futures, then invert
    the subset sums to require exactly those equalities.
    """
    W = 1 << plan.w
    ordered = [0]*W
    heading = tuple(plan.h)
    cache = {heading: sum(x*x*c for x, c in capacity)}
    cache[tuple(range(d.n))] = total
    for agreement in range(W):
        keep = tuple(i for i, mask in enumerate(plan.masks) if agreement & mask) if agreement else heading
        if keep not in cache:
            from moments import squares
            cache[keep] = squares(d, root, keep)
        ordered[agreement] = cache[keep]
    for w in range(plan.w):
        for i in range(W):
            if not i & (1 << w):
                ordered[i] -= ordered[i | (1 << w)]
    return [0] + [ordered[W-1-i]//2 for i in range(1, W)]


def reserve(req, futures):
    plan = Plan(req, futures)
    if plan.possible and all(all(len(set(src)) == plan.w for src in force)
                             for kind, _, _, force in plan.events if kind == 'chan'):
        common = {r: set.intersection(*(set(f.domains[r]) for f in futures)) for r in req['pins']}
        if all(len(x) == 1 for x in common.values()):
            from separate import independent
            return independent(req, futures, plan, {r: next(iter(x)) for r,x in common.items()})
    if plan.possible:
        d, root, fronts = plan.build(futures)
        gc.collect()
    if not plan.possible or not root:
        return dict(fronts=[], capacity=[], changes=[0]*(1 << len(futures)),
                    picks=[None]*len(req['tickets']))
    histogram = sorted([[fronts[-t], count] for t, count in d.hist(root).items()])
    hd, h = project(d, root, plan.h)
    capacity = sorted([[-t, count] for t, count in hd.hist(h).items()])
    total = sum(x*y for x, y in capacity)
    if all(x == 1 for x, _ in capacity):
        changes = [0]*(1 << plan.w)
    else:
        boolean = Diagram(d.n)
        support = d.boolean(root, boolean)
        changes = differences(boolean, support, plan, capacity, total)
        del boolean
        gc.collect()

    def pick(ticket):
        lo, hi = ticket['low'], ticket['high']
        hbits = hd.unrank(h, ticket['index'], plan.order, lambda t: int(t < 0 and lo <= -t <= hi))
        if hbits is None:
            return None
        count = -hd.eval(h, hbits)
        heading = ''.join(str(hbits[i]) for i in plan.order)
        backup = None
        k = ticket['alternate']
        if k < count*(count-1)//2:
            assigned = dict(zip(plan.h, hbits))
            books = Diagram(len(plan.body))
            z = d.restrict(root, assigned, books, plan.relabel)
            backup = []
            for index in pair_indices(count, k):
                body = books.unrank(z, index, plan.book_order)
                front = fronts[-books.eval(z, body)]
                full = assigned | dict(zip(plan.body, body))
                book = [''.join(str(full[j]) for j in row) for row in plan.words]
                backup.append(dict(book=book, front=front))
        return dict(heading=heading, count=count, backup=backup)
    return dict(fronts=histogram, capacity=capacity, changes=changes,
                picks=[pick(t) for t in req['tickets']])
