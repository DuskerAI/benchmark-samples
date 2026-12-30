"""Robust adaptive hearings. Optimization and enumeration are separate passes."""
from collections import Counter
from functools import cache
from math import inf


class Hearing:
    def __init__(self, d, ss, h):
        self.h = h
        self.probes = ps = h["probes"]
        self.settle = ts = h["settlements"]
        self.P = len(ps)
        self.W = W = len(ss)
        self.depth = h["depth"]
        self.names = [p["id"] for p in ps+ts]
        self.actions = sorted(range(len(self.names)), key=self.names.__getitem__)
        self.stations = sorted(h["stations"])
        self.station = [1<<self.stations.index(p["station"]) for p in ps]
        self.budget = h["budget"]
        self.price = [sum(h["stations"][s] for k, s in enumerate(self.stations) if (m>>k)&1)
                      for m in range(1<<len(self.stations))]
        self.root = 0, tuple(h["errors"])
        self.claims = [d.claim(p["claims"]) for p in ps+ts]
        self.solve = [s.claim_solver() for s in ss]
        self.slack = [s.slack for s in ss]
        # Pack small vectors in fixed-width fields with a comparison bit.
        top = sum(p["fee"] for p in ps)+max((max(t["losses"]) for t in ts), default=0)+6
        self.stride = top.bit_length()+1
        self.guard = sum(1<<((i+1)*self.stride-1) for i in range(W))
        self.unit = (1<<(self.stride-1))-1
        self.spaces = [sum(self.unit << (i*self.stride) for i in range(W) if m>>i&1)
                       for m in range(1<<W)]
        self.full = (1<<W)-1
        self.fees = fees = [0]*(1<<self.P)
        self.paid = paid = [0]*(1<<self.P)
        self.path = path = [(0, 0)]*(1<<self.P)
        self.enough = enough = [True]*(1<<self.P)
        for m in range(1, 1<<self.P):
            p = (m&-m).bit_length()-1
            x = m^(1<<p)
            fees[m] = fees[x]+ps[p]["fee"]
            paid[m] = paid[x]|self.station[p]
            a, b = path[x]
            u, v = self.claims[p]
            enough[m] = enough[x] and self.price[paid[m]] <= self.budget and not (a&u&(b^v))
            path[m] = a|u, b|v
        # Scenario tests and transitions are shared across the passes.
        self.live = cache(self.live)
        self.split = cache(self.split)
        self.cost = cache(self.cost)
        self.valid = cache(self.valid)
        self.actions_at = cache(self.actions_at)
        self.terms = cache(self.terms)
        self.lower = cache(self.lower)
        self.number = cache(self.number)

    def unpack(self, v):
        return tuple((v>>(i*self.stride)) & self.unit for i in range(self.W))

    def le(self, a, b):
        return ((b|self.guard)-a)&self.guard == self.guard

    def join(self, a, b):
        flags = ((a|self.guard)-b)&self.guard
        choose = flags - (flags>>(self.stride-1))
        return (a&choose)|(b&~choose)

    def installation(self, mask):
        return tuple(s for i, s in enumerate(self.stations) if mask>>i&1)

    def live(self, e):
        return sum(1<<i for i, x in enumerate(e) if x >= 0)

    def split(self, e, i):
        pair = []
        for b in (0, 1):
            child = tuple(max(-1, x-r[b]) for x, r in zip(e, self.probes[i]["reads"]))
            pair.append(child if self.live(child) else None)
        return tuple(pair)

    def cost(self, mask, value, w):
        return self.solve[w](mask, value)

    def valid(self, m):
        a, b = self.path[m]
        return sum(1<<w for w in range(self.W) if self.cost(a, b, w) <= self.slack[w])

    def actions_at(self, m, live):
        if m.bit_count() >= self.depth:
            return ()
        ans = []
        for i in range(self.P):
            h = m | (1<<i)
            if h != m and self.enough[h] and not live&~self.valid(h):
                ans.append((i, h))
        return tuple(ans)

    def terms(self, m, live):
        """Legal settlements and their full path losses, zero in absent worlds."""
        a, b = self.path[m]
        ans = {}
        for i, t in enumerate(self.settle, self.P):
            x, y = self.claims[i]
            if a&x&(b^y):
                continue
            v = 0
            bits = live
            while bits:
                k = bits & -bits
                w = k.bit_length()-1
                r = self.cost(a|x, b|y, w)
                if r > self.slack[w]:
                    break
                v |= (self.fees[m]+t["losses"][w]+r) << (w*self.stride)
                bits -= k
            else:
                ans[i] = v
        return ans

    def lower(self, m):
        # Even after perfect identification, a scenario has to settle.
        # Later probes can only add fees and restrict the possible histories.
        return tuple(min(self.terms(m, 1<<w).values(), default=inf) for w in range(self.W))

    def frontiers(self, all_profiles):
        """Return attainable (risk,station mask) profiles. Prune dominated
        profiles only while finding the deterministic optimum, never when
        counting policies or computing the pool."""
        paid, price, budget = self.paid, self.price, self.budget
        scalar = not all_profiles
        full_budget = scalar and price[-1] <= budget
        join = max if scalar else self.join
        @cache
        def value(v):
            return max(self.unpack(v))

        @cache
        def bound(m, live):
            z = 0
            for w, t in enumerate(self.lower(m)):
                if live>>w & 1:
                    if t == inf:
                        return None
                    z |= t
            return value(z) if scalar else z

        @cache
        def visit(m, e):
            live = self.live(e)
            here = 0 if full_budget else paid[m]
            low = bound(m, live)
            if low is None:
                return ()
            entries = set()
            def dominated(v, s):
                for z, h in entries:
                    if h&s == h and z <= v:
                        return True
                return False
            def put(v, s):
                if (v, s) in entries:
                    return
                if not all_profiles:
                    drop = []
                    for z, h in entries:
                        if (h&s) == h and z <= v:
                            return
                        if (h&s) == s and v <= z:
                            drop.append((z, h))
                    for x in drop:
                        entries.remove(x)
                entries.add((v, s))
            for v in self.terms(m, live).values():
                put(value(v) if scalar else v, here)
            if not all_profiles and (low, here) in entries:
                return ((low, here),)
            for i, h in self.actions_at(m, live):
                a, b = self.split(e, i)
                if not all_profiles:
                    # This branch would solve the original problem with an
                    # extra fee, fewer choices and stricter claims.
                    if a == e or b == e:
                        continue
                    lb = bound(h, live)
                    if lb is None or dominated(lb, 0 if full_budget else paid[h]):
                        continue
                if a is None or b is None:
                    for v, s in visit(h, a or b):
                        put(v, s)
                else:
                    if self.live(a).bit_count() < self.live(b).bit_count():
                        a, b = b, a
                    left = visit(h, a)
                    if not left:
                        continue
                    right = visit(h, b)
                    if not right:
                        continue
                    for v, s in left:
                        if not all_profiles and dominated(v, s):
                            continue
                        for z, t in right:
                            u = s|t
                            if price[u] <= budget:
                                put(join(v, z), u)
                if not all_profiles and (low, here) in entries:
                    return ((low, here),)
            return tuple(entries)
        result = list(visit(*self.root))
        visit.cache_clear()
        bound.cache_clear()
        return result

    def installable(self, cap):
        """A bitmap for simultaneous feasibility of each installation under
        a fixed vector of upper bounds. Siblings must share an installation."""
        @cache
        def containing(path):
            return sum(1<<s for s, p in enumerate(self.price) if p <= self.budget and path&s == path)
        @cache
        def possible(m, e):
            avail = containing(self.paid[m])
            live = self.live(e)
            if any(self.le(v, cap) for v in self.terms(m, live).values()):
                return avail
            result = 0
            for i, h in self.actions_at(m, live):
                a, b = self.split(e, i)
                if a == e or b == e:
                    continue
                if a is None or b is None:
                    result |= possible(h, a or b)
                else:
                    t = possible(h, a)
                    if t&~result:
                        result |= t & possible(h, b)
            return result
        return possible

    def efficient(self, values, unique):
        """Remove dominated vectors on each installation.

        A world with a unique transcript so far can contribute its weighted
        loss directly. In a tie keep the actual individual risks. For other
        worlds a sibling can still determine the maximum.
        """
        if len(values) <= 1:
            return values
        weights = self.h["weights"]
        um = self.spaces[unique]
        rest = self.spaces[self.full]^um
        if not rest:
            def objective(v):
                return sum(w*x for w, x in zip(weights, self.unpack(v)))
            opt = min(map(objective, values))
            return {v:bits for v, bits in values.items() if objective(v) == opt}
        special = unique.bit_count() > 1
        if special:
            @cache
            def loss(t):
                return sum(w*x for w, x in zip(weights, self.unpack(t)))
            costs = {v:loss(v&um) for v in values}
            order = sorted(values, key=lambda v:(costs[v], v))
        else:
            order = sorted(values)
        ans = {}
        if len(order) < 80:
            for v in order:
                bits = values[v]
                for z, h in ans.items():
                    if not bits&h:
                        continue
                    if self.le(z, v) or (special and costs[z] < costs[v] and self.le(z&rest, v&rest)):
                        bits &= ~h
                        if not bits:
                            break
                if bits:
                    ans[v] = bits
            return ans
        # Batch dominance tests. Each bit of a threshold table denotes one
        # candidate, so a few intersections test all previous alternatives.
        attrs = []
        for w in range(self.W):
            if special and unique>>w&1:
                continue
            sh = w*self.stride
            hist = {}
            for k, v in enumerate(order):
                x = (v>>sh)&self.unit
                hist[x] = hist.get(x, 0)|(1<<k)
            if len(hist) == 1:
                continue
            flags = 0
            for x in sorted(hist):
                flags |= hist[x]
                hist[x] = flags
            attrs.append((sh, hist))
        earlier = 0
        accepted = 0
        equal = {}
        for k, v in enumerate(order):
            bits = values[v]
            if special:
                if not k or costs[order[k-1]] != costs[v]:
                    earlier = accepted
                    equal.clear()
                candidates = earlier|equal.get(v&um, 0)
            else:
                candidates = accepted
            for sh, hist in attrs:
                candidates &= hist[(v>>sh)&self.unit]
                if not candidates:
                    break
            while candidates:
                p = candidates & -candidates
                bits &= ~ans[order[p.bit_length()-1]]
                if not bits:
                    break
                candidates -= p
            if bits:
                ans[v] = bits
                accepted |= 1<<k
                if special:
                    equal[v&um] = equal.get(v&um, 0)|(1<<k)
        return ans

    def deterministic(self, limit):
        cap = sum(limit<<(w*self.stride) for w in range(self.W))
        possible = self.installable(cap)
        allbits = possible(*self.root)
        # During the first two objectives we can restrict consideration to
        # maximal affordable installations. Minimize the actual union last.
        maximal = 0
        for j, p in enumerate(self.price):
            if allbits>>j&1 and all(self.price[j|1<<k] > self.budget for k in range(len(self.stations))
                                     if not (j>>k&1)):
                maximal |= 1<<j
        unique = [self.full]
        for m in range(1, 1<<self.P):
            i = (m&-m).bit_length()-1
            ambig = sum(1<<w for w, (a, b) in enumerate(self.probes[i]["reads"])
                        if max(a, b) <= self.h["errors"][w])
            unique.append(unique[m^(1<<i)]&~ambig)

        @cache
        def visit(m, e):
            allowed = possible(m, e)&maximal
            if not allowed:
                return ()
            live = self.live(e)
            values = {v:allowed for v in self.terms(m, live).values() if self.le(v, cap)}
            if live.bit_count() == 1:
                return ((min(values), allowed),) if values else ()
            independent = unique[m]&live
            if values:
                low = sum(t for w, t in enumerate(self.lower(m)) if live>>w&1)
                if low in values:
                    return ((low, allowed),)
            cutoff = 12000
            for i, h in self.actions_at(m, live):
                a, b = self.split(e, i)
                if a == e or b == e:
                    continue
                if a is None or b is None or a == b:
                    for v, t in visit(h, a or b):
                        values[v] = values.get(v, 0)|t
                    continue
                if not possible(h, a)&possible(h, b)&allowed:
                    continue
                left, right = visit(h, a), visit(h, b)
                if len(right) > len(left):
                    left, right = right, left
                for v, s in left:
                    for z, t in right:
                        both = s&t
                        if both:
                            u = self.join(v, z)
                            values[u] = values.get(u, 0)|both
                    if len(values) > cutoff:
                        values = self.efficient(values, independent)
                        cutoff = max(cutoff, len(values)*2)
            return tuple(self.efficient(values, independent).items())

        winners = visit(*self.root)
        visit.cache_clear()
        possible.cache_clear()
        profiles = []
        best = inf
        for v, _ in winners:
            test = self.installable(v)
            masks = test(*self.root)
            test.cache_clear()
            while masks:
                b = masks&-masks
                s = b.bit_length()-1
                masks ^= b
                if self.price[s] < best:
                    best = self.price[s]
                    profiles = []
                if self.price[s] == best:
                    profiles.append((v, s))
        return profiles

    def optimal(self, pool):
        self.profiles = []
        if pool:
            profiles = self.frontiers(all_profiles=True)
        else:
            scalar = self.frontiers(all_profiles=False)
            if not scalar:
                return None, []
            limit = min(v for v, _ in scalar)
            profiles = self.deterministic(limit)
        if not profiles:
            return None, []
        def score(p):
            v, stations = p
            vec = self.unpack(v)
            return max(vec), sum(w*r for w, r in zip(self.h["weights"], vec)), self.price[stations]
        best = min(map(score, profiles))
        if not pool:
            profiles = [p for p in profiles if score(p) == best]
        self.profiles = sorted(profiles, key=lambda p:(self.unpack(p[0]), p[1].bit_count(), self.installation(p[1])))
        active = [j for j, p in enumerate(self.profiles) if score(p) == best]
        return best, active

    # Every tree below a globally optimal profile has exactly that profile,
    # since stakes and station prices are positive. For the pool recover exact
    # profiles by inversion on the small poset of attainable root profiles.
    def coefficients(self):
        self.inverse = []
        for j, (v, s) in enumerate(self.profiles):
            q = Counter({j:1})
            for i, (z, t) in enumerate(self.profiles[:j]):
                if t&s == t and self.le(z, v):
                    q.subtract(self.inverse[i])
            self.inverse.append({k:c for k, c in q.items() if c})

    def number(self, m, e, j):
        live = self.live(e)
        v, allowed = self.profiles[j]
        n = sum(self.le(z, v) for z in self.terms(m, live).values())
        for i, h in self.actions_at(m, live):
            if self.paid[h]&~allowed:
                continue
            a, b = self.split(e, i)
            count = self.number(h, a, j) if a else 1
            if count and b:
                count *= self.number(h, b, j)
            n += count
        return n

    def blocks(self, m, e, weights):
        live = self.live(e)
        terminals = self.terms(m, live)
        probes = dict(self.actions_at(m, live))
        for i in self.actions:
            if i in terminals:
                v = terminals[i]
                n = sum(k for j, k in weights.items() if self.le(v, self.profiles[j][0]))
                if n:
                    yield i, n, None
            elif i in probes:
                h = probes[i]
                a, b = self.split(e, i)
                left = {}
                n = 0
                for j, k in weights.items():
                    if self.paid[h]&~self.profiles[j][1]:
                        continue
                    x = self.number(h, a, j) if a else 1
                    if not x:
                        continue
                    y = self.number(h, b, j) if b else 1
                    if y:
                        left[j] = k*y
                        n += k*x*y
                if n:
                    yield i, n, (h, a, b, left)

    def root_counts(self, weights):
        out = dict.fromkeys(self.names, 0)
        for i, n, _ in self.blocks(*self.root, weights):
            out[self.names[i]] = n
        return out

    def unrank(self, m, e, weights, k):
        if e is None:
            return None, 0, self.paid[m], k
        for i, count, block in self.blocks(m, e, weights):
            if k >= count:
                k -= count
                continue
            if block is None:
                return [self.names[i]], self.terms(m, self.live(e))[i], self.paid[m], k
            h, a, b, left = block
            ta, va, sa, k = self.unrank(h, a, left, k)
            right = {j:weights[j] for j in left
                     if not sa & ~self.profiles[j][1] and self.le(va, self.profiles[j][0])}
            tb, vb, sb, k = self.unrank(h, b, right, k)
            return [self.names[i], ta, tb], self.join(va, vb), sa|sb, k
        raise ValueError("hearing rank")

    def pick(self, weights, index):
        tree, v, s, _ = self.unrank(*self.root, weights, index)
        return dict(tree=tree, losses=self.unpack(v), stations=self.installation(s))


def hearings(d, ss, h, pool):
    r = Hearing(d, ss, h)
    score, top = r.optimal(pool is not None)
    goals = dict.fromkeys(top, 1)
    roots = r.root_counts(goals)
    ways = sum(roots.values())
    risk = [Counter() for _ in ss]
    for j in top:
        k = r.number(*r.root, j)
        for w, x in enumerate(r.unpack(r.profiles[j][0])):
            risk[w][x] += k
    picks = [r.pick(goals, k) if k < ways else None for k in h["tickets"]]
    ans = dict(hearing=dict(score=score, ways=ways, roots=roots,
                             risk=[sorted(a.items()) for a in risk], picks=picks))
    if pool is not None:
        from pooling import pooled
        r.coefficients()
        ans["pool"] = pooled(r, pool["tickets"])
    return ans
