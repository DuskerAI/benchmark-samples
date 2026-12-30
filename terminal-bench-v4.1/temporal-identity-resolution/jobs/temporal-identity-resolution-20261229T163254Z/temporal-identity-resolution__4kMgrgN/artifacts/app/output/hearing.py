"""Adaptive settlement policies with cumulative read errors."""
from functools import cache
from collections import defaultdict, Counter


def pareto(profiles, w, stations):
    """Keep profiles not dominated in every loss AND station inclusion.

    For a large batch, use bit sets of profile indices satisfying each
    coordinate inequality. Exact duplicates have already been coalesced.
    """
    if len(profiles) < 2:
        return tuple(profiles)
    if len(profiles) < 50:
        out = []
        for mask, v in sorted(profiles, key=lambda x: (x[0], sum(x[1]))):
            for s, y in out:
                if not (s & ~mask) and all(a <= b for a, b in zip(y, v)):
                    break
            else:
                out.append((mask, v))
        return tuple(out)
    ordered = list(profiles)
    table = [defaultdict(int) for _ in range(w)]
    missing = [0]*stations
    for i, (mask, v) in enumerate(ordered):
        bit = 1 << i
        for j, x in enumerate(v):
            table[j][x] |= bit
        for j in range(stations):
            if not (mask >> j) & 1:
                missing[j] |= bit
    for col in table:
        prev = 0
        for x in sorted(col):
            prev |= col[x]
            col[x] = prev
    masks = {}
    out = []
    for i, (mask, v) in enumerate(ordered):
        if mask not in masks:
            candidate = (1 << len(ordered))-1
            for j, subset in enumerate(missing):
                if not (mask >> j) & 1:
                    candidate &= subset
            masks[mask] = candidate
        possible = masks[mask] ^ (1 << i)
        for j, x in enumerate(v):
            possible &= table[j][x]
            if not possible:
                out.append((mask, v))
                break
    return tuple(out)


class Game:
    def __init__(self, hearing, futures):
        self.h = h = hearing
        self.budget = h['budget']
        self.w = w = len(futures)
        self.root = (0, tuple(h['errors']))
        self.weights = h['weights']
        self.stations = names = sorted(h['stations'])
        self.names = [tuple(x for j,x in enumerate(names) if s >> j & 1)
                      for s in range(1 << len(names))]
        self.price = [sum(h['stations'][x] for x in ids) for ids in self.names]
        self.probes = probes = h['probes']
        self.settlements = settlements = h['settlements']
        self.p = p = len(probes)
        actions = probes+settlements
        self.ids = [x['id'] for x in actions]
        self.order = sorted(range(len(actions)), key=self.ids.__getitem__)
        self.reads = [x['reads'] for x in probes]
        self.queries = [f.claims_query() for f in futures]
        self.slack = [f.slack for f in futures]
        qi = futures[0].d.qindex
        self.promises = [(sum(1 << qi[q] for q in x['claims']),
                          sum(a << qi[q] for q, a in x['claims'].items())) for x in actions]
        self.used = used = [0]*(1 << p)
        self.fees = fees = [0]*(1 << p)
        promises = [None]*(1 << p)
        promises[0] = (0, 0)
        for m in range(1, 1 << p):
            i = (m & -m).bit_length()-1
            prev = m ^ (1 << i)
            used[m] = used[prev] | (1 << names.index(probes[i]['station']))
            fees[m] = fees[prev]+probes[i]['fee']
            if promises[prev] is not None and self.price[used[m]] <= self.budget:
                promises[m] = self.combine(promises[prev], self.promises[i])
        self.mandatory = promises
        self.empty = (0, (0,)*w)
        for name in ('claim', 'path', 'available', 'branches', 'active', 'bounds',
                     'worst', 'frontier', 'count', 'distribution'):
            setattr(self, name, cache(getattr(self, name)))

    @staticmethod
    def combine(x, y):
        m, b = x
        n, a = y
        if m & n & (a ^ b):
            return None
        return (m | n, a | b)

    def claim(self, claims):
        if claims is None:
            return 0, ()
        excess = tuple(q(*claims) for q in self.queries)
        lawful = sum(1 << i for i, x in enumerate(excess) if x <= self.slack[i])
        return lawful, excess

    def path(self, mask):
        """For a probe set, claims, fees and path stations are order-independent."""
        claims = self.mandatory[mask]
        ends = []
        for i, settlement in enumerate(self.settlements, self.p):
            legal, vec = self.claim(self.combine(claims, self.promises[i]))
            if legal:
                ends.append((i, legal, tuple(self.fees[mask]+v+x
                                           for v, x in zip(vec, settlement['losses']))))
        tests = []
        if mask.bit_count() < self.h['depth']:
            for i in range(self.p):
                bit = 1 << i
                if not mask & bit:
                    m = mask | bit
                    legal = self.claim(self.mandatory[m])[0]
                    if legal:
                        tests.append((i, m, legal))
        return ends, tests

    def available(self, mask, active):
        # A probe has to be lawful before its outcome is revealed.
        ends, tests = self.path(mask)
        actions = {}
        for i, legal, values in ends:
            if not active & ~legal:
                actions[i] = (self.used[mask], tuple(v if active >> j & 1 else 0
                                                     for j, v in enumerate(values)))
        for i, m, legal in tests:
            if not active & ~legal:
                actions[i] = m
        return tuple((i, actions[i]) for i in self.order if i in actions)

    def active(self, errors):
        return sum(1 << i for i, x in enumerate(errors) if x >= 0)

    def branches(self, i, errors):
        children = []
        for b in range(2):
            x = tuple(max(-1, e-pair[b]) for e, pair in zip(errors, self.reads[i]))
            children.append(x if max(x) >= 0 else None)
        return children

    def choices(self, state, optimize=False):
        mask, errors = state
        active = self.active(errors)
        for i, value in self.available(mask, active):
            if i >= self.p:
                yield i, value
                continue
            if optimize and active.bit_count() == 1:
                continue
            a, b = self.branches(i, errors)
            # In the optimization pass, the child with the unchanged scenario
            # and allowance set could always be used directly instead.
            if optimize and (a == errors or b == errors):
                continue
            yield i, ((value, a) if a is not None else None,
                      (value, b) if b is not None else None)

    def bounds(self, mask, active):
        # Each scenario can do no better than its own best immediate settlement.
        # Additional promises and probe fees only increase this lower bound.
        entries = self.path(mask)[0]
        lower = [0]*self.w
        for j in range(self.w):
            if active >> j & 1:
                z = min((v[j] for _, legal, v in entries if legal >> j & 1), default=None)
                if z is None:
                    return None
                lower[j] = z
        return tuple(lower)

    def worst(self, state):
        """Minimum worst losses indexed by inclusion-minimal station choices."""
        mask, errors = state
        used = self.used[mask]
        active = self.active(errors)
        lower = self.bounds(mask, active)
        if lower is None:
            return ()
        base = min((max(v) for i, (_, v) in self.ends(mask, active)), default=None)
        options = {}
        if base is not None:
            options[used] = base
            if base == max(lower):
                return ((used, base),)
        for i, action in self.choices(state, True):
            if i >= self.p:
                continue
            a, b = action
            first = self.worst(a)
            if not first:
                continue
            second = self.worst(b)
            for s, v in first:
                if base is not None and v >= base:
                    continue
                for t, u in second:
                    mask2 = s | t
                    z = max(v, u)
                    if self.price[mask2] > self.budget or (base is not None and z >= base):
                        continue
                    if mask2 not in options or options[mask2] > z:
                        options[mask2] = z
                    if mask2 == used:
                        base = z
                        if base == max(lower):
                            return ((used, base),)
        out = []
        for s, v in sorted(options.items()):
            if not any(not (t & ~s) and u <= v for t, u in out):
                out.append((s, v))
        return tuple(out)

    def ends(self, mask, active):
        return ((i, v) for i, v in self.available(mask, active) if i >= self.p)

    def frontier(self, state):
        if not any(v <= self.cap for _, v in self.worst(state)):
            return ()
        mask, errors = state
        active = self.active(errors)
        profiles = {p for _, p in self.ends(mask, active) if max(p[1]) <= self.cap}
        bound = self.bounds(mask, active)
        if (self.used[mask], bound) in profiles:
            return ((self.used[mask], bound),)
        for i, action in self.choices(state, True):
            if i >= self.p:
                continue
            a, b = action
            if not any(v <= self.cap for _, v in self.worst(a)) or not any(v <= self.cap for _, v in self.worst(b)):
                continue
            x, y = self.frontier(a), self.frontier(b)
            for s, u in x:
                for t, v in y:
                    if self.price[s | t] <= self.budget:
                        z = tuple(j if j > k else k for j, k in zip(u, v))
                        profiles.add((s | t, z))
                if len(profiles) > 6000:
                    profiles = set(pareto(profiles, self.w, len(self.stations)))
            if (self.used[mask], bound) in profiles:
                return ((self.used[mask], bound),)
            if len(profiles) > 500:
                profiles = set(pareto(profiles, self.w, len(self.stations)))
        return pareto(profiles, self.w, len(self.stations))

    def score(self, profile):
        mask, v = profile
        return max(v), sum(x*y for x, y in zip(self.weights, v)), self.price[mask]

    def winners(self):
        options = self.worst(self.root)
        if not options:
            return []
        self.cap = min(v for _, v in options)
        candidates = self.frontier(self.root)
        best = min(map(self.score, candidates))
        return [z for z in candidates if self.score(z) == best]

    # Counting within a winning profile. The root objectives strictly improve
    # on every proper station subset or componentwise decrease in losses.
    # Thus the weak upper bounds count precisely the requested root profile.
    def count(self, state, target):
        if state is None:
            return 1
        mask, errors = state
        installed, limits = target
        if self.used[mask] & ~installed:
            return 0
        lower = self.bounds(mask, self.active(errors))
        if lower is None or any(a > b for a, b in zip(lower, limits)):
            return 0
        return sum(self.block(i, action, target) for i, action in self.choices(state))

    def block(self, i, action, target):
        installed, limits = target
        if i >= self.p:
            s, v = action
            return int(not s & ~installed and all(a <= b for a, b in zip(v, limits)))
        a, b = action
        x = self.count(a, target)
        return x*self.count(b, target) if x else 0

    def unrank(self, state, weights, index):
        if state is None:
            return None, weights, index
        for i, action in self.choices(state):
            counts = {t: v for t in weights if (v := self.block(i, action, t))}
            size = sum(v*weights[t] for t, v in counts.items())
            if index >= size:
                index -= size
                continue
            if i >= self.p:
                return [self.ids[i]], counts, index
            a, b = action
            left = {t: weights[t]*self.count(b, t) for t in counts}
            c, keep, index = self.unrank(a, left, index)
            right = {t: weights[t] for t in keep}
            e, keep, index = self.unrank(b, right, index)
            return [self.ids[i], c, e], keep, index
        raise IndexError(index)

    def describe(self, tree, profile):
        station, losses = profile
        return dict(tree=tree, losses=losses, stations=self.names[station])

    def deterministic(self):
        winners = self.winners()
        self.frontier.cache_clear()
        self.worst.cache_clear()
        counts = {t: self.count(self.root, t) for t in winners}
        roots = {name: 0 for name in self.ids}
        for i, action in self.choices(self.root):
            roots[self.ids[i]] = sum(self.block(i, action, t) for t in winners)
        ways = sum(counts.values())
        risks = [Counter() for _ in range(self.w)]
        for (s, v), count in counts.items():
            for hist, x in zip(risks, v):
                hist[x] += count
        def pick(k):
            if k >= ways:
                return None
            tree, keep, rem = self.unrank(self.root, {t: 1 for t in winners}, k)
            return self.describe(tree, next(iter(keep)))
        return dict(score=self.score(winners[0]) if winners else None, ways=ways, roots=roots,
                    risk=[sorted(hist.items()) for hist in risks],
                    picks=[pick(k) for k in self.h['tickets']])

    # Pool requests require all profiles, including dominated ones.
    def join(self, a, b):
        s, x = a
        t, y = b
        if self.price[s | t] <= self.budget:
            return s | t, tuple(max(j,k) for j,k in zip(x,y))

    def contributions(self, i, action):
        if i >= self.p:
            yield action, 1, None, 1, None, 1
            return
        a, b = action
        for x, nx in self.distribution(a).items():
            for y, ny in self.distribution(b).items():
                z = self.join(x, y)
                if z is not None:
                    yield z, nx*ny, x, nx, y, ny

    def distribution(self, state):
        if state is None:
            return {self.empty: 1}
        dist = defaultdict(int)
        for i, action in self.choices(state):
            for z, count, *_ in self.contributions(i, action):
                dist[z] += count
        return dict(dist)

    def pooled_root_counts(self):
        roots = defaultdict(Counter)
        for i, action in self.choices(self.root):
            for z, count, *_ in self.contributions(i, action):
                roots[z][self.ids[i]] += count
        return roots

    def exact_rank(self, state, weights, index):
        if state is None:
            return None, self.empty, index
        for i, action in self.choices(state):
            left = defaultdict(int)
            size = 0
            for z, count, x, nx, y, ny in self.contributions(i, action):
                if z in weights:
                    size += count*weights[z]
                    left[x] += ny*weights[z]
            if index >= size:
                index -= size
                continue
            if i >= self.p:
                return [self.ids[i]], action, index
            a, b = action
            c, x, index = self.exact_rank(a, left, index)
            right = {}
            for y in self.distribution(b):
                z = self.join(x, y)
                if z in weights:
                    right[y] = weights[z]
            e, y, index = self.exact_rank(b, right, index)
            return [self.ids[i], c, e], self.join(x, y), index
        raise IndexError(index)


def hearings(data, futures):
    game = Game(data['hearing'], futures)
    result = {'hearing': game.deterministic()}
    if 'pool' in data:
        from pool import pool
        result['pool'] = pool(game, data['pool'])
    return result
