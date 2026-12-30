"""Adaptive hearing trees, with shared installations and path-local errors."""
from collections import Counter, defaultdict
from functools import cache


def count(group):
    return 1 if group is None else group.ways


class Group:
    """A disjoint union of products of two sets of child trees."""
    __slots__ = ('ways', 'rules', 'key')

    def __init__(self, key=None):
        self.ways = 0
        self.rules = []
        self.key = key

    def add(self, name, a, b, losses, risk):
        self.rules.append((name, a, b, losses, risk))
        self.ways += count(a) * count(b)


class Game:
    def __init__(self, district, futures, spec):
        self.s = spec
        self.w = len(futures)
        self.zero = (0,) * self.w
        self.weights = spec['weights']
        self.probes = spec['probes']
        self.ends = spec['settlements']
        self.start = 0, tuple(spec['errors'])
        self.names = sorted(p['id'] for p in self.probes + self.ends)
        stations = sorted(spec['stations'])
        self.stations = stations
        self.bit = {p['id']: 1 << stations.index(p['station']) for p in self.probes}
        self.prices = [sum(spec['stations'][s] for j, s in enumerate(stations) if m >> j & 1)
                       for m in range(1 << len(stations))]
        self.budget = spec['budget']
        self.affordable = [m for m, p in enumerate(self.prices) if p <= self.budget]
        self.installs = sum(1 << m for m in self.affordable)
        self.allowed = [sum(1 << m for m in self.affordable if m >> j & 1)
                        for j in range(len(stations))]
        self.pclaims = [district.claims(p['claims']) for p in self.probes]
        self.eclaims = [district.claims(p['claims']) for p in self.ends]
        self.oracles = [s.evaluator() for s in futures]
        self.slacks = [s.slack for s in futures]
        self.ambiguous = []
        for p in self.probes:
            self.ambiguous.append(sum(1 << j for j, (a, b) in enumerate(p['reads'])
                                      if max(a, b) <= spec['errors'][j]))
        self.excess = cache(self._excess)
        self.path = cache(self._path)
        self.settlements = cache(self._settlements)
        self.children = cache(self._children)
        self.parts = cache(self._parts)
        self.minimax = cache(self._minimax)
        self.frontier = cache(self._frontier)
        self.optimal = cache(self._optimal)
        self.all_counts = cache(self._all_counts)
        self.profile_group = cache(self._profile_group)

    def _excess(self, mask, bits):
        costs = tuple(e(mask, bits) for e in self.oracles)
        ok = sum(1 << i for i, (v, bound) in enumerate(zip(costs, self.slacks)) if v <= bound)
        return ok, costs

    def _path(self, used):
        if not used:
            return 0, 0, 0, 0, self.installs, 0, (1 << self.w) - 1
        j = used.bit_length() - 1
        prev = self.path(used ^ (1 << j))
        if prev is None:
            return None
        mask, bits, fee, station, install, shared, _ = prev
        m, v = self.pclaims[j]
        if (bits ^ v) & mask & m:
            return None
        p = self.probes[j]
        flag = self.bit[p['id']]
        station |= flag
        if self.prices[station] > self.budget:
            return None
        mask |= m
        bits |= v
        allowed, costs = self.excess(mask, bits)
        return (mask, bits, fee + p['fee'], station,
                install & self.allowed[flag.bit_length() - 1], shared | self.ambiguous[j], allowed)

    def _parts(self, state):
        used, errors = state
        shared = self.path(used)[5]
        live = sum(1 << j for j, e in enumerate(errors) if e >= 0)
        return (live, tuple(j for j in range(self.w) if live & ~shared & (1 << j)),
                tuple(j for j in range(self.w) if live & shared & (1 << j)))

    def _settlements(self, used):
        mask, bits, fee, _, _, _, _ = self.path(used)
        out = []
        for action, (m, v) in zip(self.ends, self.eclaims):
            if (bits ^ v) & mask & m:
                continue
            ok, cost = self.excess(mask | m, bits | v)
            if ok:
                loss = tuple(fee + x + y for x, y in zip(action['losses'], cost))
                out.append((action['id'], ok, loss))
        return out

    def leaves(self, state):
        live = self.parts(state)[0]
        for name, ok, loss in self.settlements(state[0]):
            if not live & ~ok:
                yield name, loss

    def _children(self, state):
        used, errors = state
        if used.bit_count() >= self.s['depth']:
            return ()
        live = self.parts(state)[0]
        branches = []
        for j, p in enumerate(self.probes):
            if used >> j & 1:
                continue
            new = used | (1 << j)
            path = self.path(new)
            if path is None or live & ~path[-1]:
                continue
            kids = []
            same = False
            for bit in (0, 1):
                rest = tuple(max(-1, e - reads[bit]) for e, reads in zip(errors, p['reads']))
                same |= rest == errors
                kids.append((new, rest) if max(rest) >= 0 else None)
            branches.append((p['id'], kids[0], kids[1], same))
        return branches

    def station_list(self, mask):
        return [s for i, s in enumerate(self.stations) if mask >> i & 1]

    # --- Deterministic optimization ---
    # Bit m of an installation set means that installing station mask m
    # suffices. AND means both children must work under one installation.
    def _minimax(self, state):
        if state is None:
            return ((0, self.installs),)
        live, own, shared = self.parts(state)
        eligible = self.path(state[0])[4]
        vals = {}
        upper = None
        for _, loss in self.leaves(state):
            v = max(loss[i] for i in own + shared)
            if upper is None or v < upper:
                upper = v
        if upper is not None:
            vals[upper] = eligible
        # A probe with an unchanged possible child cannot improve any cap:
        # one may instead use that child's policy immediately. Bring such
        # probes back when reconstructing all ties.
        if upper != 0:
            for name, a, b, same in self.children(state):
                if same:
                    continue
                for va, ma in self.minimax(a):
                    if upper is not None and va >= upper:
                        break
                    for vb, mb in self.minimax(b):
                        if upper is not None and vb >= upper:
                            break
                        if ma & mb:
                            val = max(va, vb)
                            vals[val] = vals.get(val, 0) | (ma & mb)
        out = []
        for val, possible in sorted(vals.items()):
            new = possible & eligible
            if new:
                out.append((val, new))
                eligible ^= new
                if not eligible:
                    break
        return tuple(out)

    def _admissible(self, state):
        good = 0
        for v, inst in self.minimax(state):
            if v > self.cap:
                break
            good |= inst
        return good

    def _frontier(self, state):
        """Pareto minima at fixed worst loss.

        An exclusive scenario has only this transcript so far. For exclusive
        scenarios we need only their aggregate weighted loss. For the others
        keep separate coordinates, since another branch can hide a loss.
        """
        if state is None:
            return ((0, self.zero, self.installs),)
        feasible = self._admissible(state)
        if not feasible:
            return ()
        live, own, shared = self.parts(state)
        active = own + shared
        values = {}
        for name, loss in self.leaves(state):
            if any(loss[j] > self.cap for j in active):
                continue
            cost = sum(self.weights[j] * loss[j] for j in own)
            vec = tuple(loss[j] if j in shared else 0 for j in range(self.w))
            values[cost, vec] = feasible
        for name, a, b, same in self.children(state):
            if same or not (feasible & self._admissible(a) & self._admissible(b)):
                continue
            split = tuple(i for i in own if i in self.parts(a)[2])
            la, lb = self.frontier(a), self.frontier(b)
            for x, v, p in la:
                for y, u, q in lb:
                    inst = p & q
                    if not inst:
                        continue
                    score = x + y
                    for j in split:
                        score += self.weights[j] * max(v[j], u[j])
                    vec = (tuple(max(v[j], u[j]) if j in shared else 0 for j in range(self.w))
                           if shared else self.zero)
                    key = score, vec
                    values[key] = values.get(key, 0) | inst
        # Lexicographic sorting makes dominance a one-directional scan.
        out = []
        for (score, v), inst in sorted(values.items()):
            for prev, u, better in out:
                if inst & better and all(u[j] <= v[j] for j in shared):
                    inst &= ~better
                    if not inst:
                        break
            if inst:
                out.append((score, v, inst))
        return tuple(out)

    def _options(self, state, install, caps):
        if state is None:
            return [(0, self.zero)]
        shared = self.parts(state)[2]
        return [(x, v) for x, v, feasible in self.frontier(state)
                if feasible & install and all(v[i] <= caps[i] for i in shared)]

    def _optimal(self, state, install, caps):
        """All locally best trees under inherited upper bounds. Only newly
        shared scenarios need exact branch maxima in the reconstruction.
        """
        if state is None:
            return None
        group = Group()
        own = self.parts(state)[1]
        best = self._options(state, install, caps)[0][0]
        for name, loss in self.leaves(state):
            if any(loss[j] > caps[j] for j, e in enumerate(state[1]) if e >= 0):
                continue
            if sum(self.weights[j] * loss[j] for j in own) == best:
                vec = tuple(v if e >= 0 else 0 for v, e in zip(loss, state[1]))
                group.add(name, None, None, vec, tuple((j, loss[j]) for j in own))
        for name, a, b, same in self.children(state):
            if not (self._admissible(a) & self._admissible(b) & install):
                continue
            aa, bb = self._options(a, install, caps), self._options(b, install, caps)
            if not aa or not bb:
                continue
            shared_a = self.parts(a)[2] if a else ()
            split = tuple(i for i in own if i in shared_a)
            # Once coordinates already capped by an ancestor are omitted,
            # different Pareto points can give the very same child bounds.
            ties = set()
            if not split:
                if aa[0][0] + bb[0][0] == best:
                    ties.add(())
            else:
                for x, v in aa:
                    for y, u in bb:
                        if x + y > best:
                            break
                        added = tuple((i, max(v[i], u[i])) for i in split)
                        if x + y + sum(self.weights[j] * t for j, t in added) == best:
                            ties.add(added)
            for added in ties:
                new = list(caps)
                for j, t in added:
                    new[j] = t

                def child(c):
                    if c is None:
                        return None
                    bounds = tuple(x if e >= 0 else 0 for x, e in zip(new, c[1]))
                    return self.optimal(c, install, bounds)

                group.add(name, child(a), child(b), None, added)
        return group

    def deterministic(self):
        minimum = self.minimax(self.start)
        if not minimum:
            return None, []
        self.cap = minimum[0][0]
        best, _, installs = self.frontier(self.start)[0]
        price = min(self.prices[m] for m in self.affordable if installs >> m & 1)
        groups = [self.optimal(self.start, 1 << m, (self.cap,) * self.w)
                  for m in self.affordable if installs >> m & 1 and self.prices[m] == price]
        return (self.cap, best, price), groups

    # --- Full loss/station profiles for pooled procurement ---
    def _all_counts(self, state):
        if state is None:
            return {(self.zero, 0): 1}
        sizes = defaultdict(int)
        for _, profile, a, b, _ in self._products(state):
            n = 1
            if a:
                n *= self.all_counts(a[0])[a[1]]
            if b:
                n *= self.all_counts(b[0])[b[1]]
            sizes[profile] += n
        return dict(sizes)

    def _products(self, state):
        mask = self.path(state[0])[3]
        for name, loss in self.leaves(state):
            vec = tuple(v if e >= 0 else 0 for v, e in zip(loss, state[1]))
            yield name, (vec, mask), None, None, vec
        for name, a, b, _ in self.children(state):
            va, vb = self.all_counts(a), self.all_counts(b)
            for x in va:
                for y in vb:
                    stations = x[1] | y[1]
                    if self.prices[stations] <= self.budget:
                        profile = tuple(map(max, x[0], y[0])), stations
                        yield name, profile, (a, x) if a else None, (b, y) if b else None, None

    def _profile_group(self, key):
        if key is None:
            return None
        state, profile = key
        group = Group(key)
        group.ways = self.all_counts(state)[profile]
        return group

    def expand(self, group):
        if group.key is not None and not group.rules:
            state, target = group.key
            for name, profile, a, b, loss in self._products(state):
                if profile == target:
                    group.rules.append((name, self.profile_group(a), self.profile_group(b), loss, ()))
        return group.rules

    # --- Counting and selecting trees in recursive action-ID order ---
    def roots(self, groups):
        out = dict.fromkeys(self.names, 0)
        for g in groups:
            for name, a, b, _, _ in self.expand(g):
                out[name] += count(a) * count(b)
        return out

    def _unrank(self, groups, index):
        """Merge several ordered sets, allowing overlap. Each tree occurs
        once per matching group, with that group's outside multiplicity.
        """
        if None in groups:
            return None, self.zero, 0, {None}, index
        by_name = defaultdict(list)
        for g in groups:
            for name, a, b, loss, _ in self.expand(g):
                by_name[name].append((g, a, b, loss))
        for name, rules in sorted(by_name.items()):
            n = sum(groups[g] * count(a) * count(b) for g, a, b, _ in rules)
            if index >= n:
                index -= n
                continue
            if rules[0][-1] is not None:
                return [name], rules[0][-1], 0, {r[0] for r in rules}, index
            left = defaultdict(int)
            for g, a, b, _ in rules:
                left[a] += groups[g] * count(b)
            t, v, x, matched, index = self._unrank(left, index)
            right = defaultdict(int)
            for g, a, b, _ in rules:
                if a in matched:
                    right[b] += groups[g]
            r, u, y, other, index = self._unrank(right, index)
            ok = {g for g, a, b, _ in rules if a in matched and b in other}
            return [name, t, r], tuple(map(max, v, u)), x | y | self.bit[name], ok, index
        raise IndexError(index)

    def pick(self, groups, index):
        tree, losses, mask, _, _ = self._unrank(dict.fromkeys(groups, 1), index)
        return dict(tree=tree, losses=losses, stations=self.station_list(mask))

    def summary(self, score, groups):
        ways = sum(g.ways for g in groups)
        risk = [Counter() for _ in range(self.w)]
        if groups and groups[0].key is not None:
            for g in groups:
                for i, v in enumerate(g.key[1][0]):
                    risk[i][v] += g.ways
        else:
            # Count each scenario where its maximum was fixed. Multiplicities
            # outside that subtree include all sibling choices.
            current = dict.fromkeys(groups, 1)
            while current:
                following = defaultdict(int)
                for g, k in current.items():
                    for _, a, b, _, fixed in g.rules:
                        x, y = count(a), count(b)
                        for j, v in fixed:
                            risk[j][v] += k * x * y
                        if a:
                            following[a] += k * y
                        if b:
                            following[b] += k * x
                current = following
        return dict(score=score, ways=ways, roots=self.roots(groups),
                    risk=[sorted(row.items()) for row in risk],
                    picks=[self.pick(groups, k) if k < ways else None for k in self.s['tickets']])


def hearing(district, futures, spec, pool):
    game = Game(district, futures, spec)
    if pool is None:
        return {'hearing': game.summary(*game.deterministic())}
    from pool import procurement
    profiles = game.all_counts(game.start)
    winners, best = [], None
    for v, st in profiles:
        score = max(v), sum(x * w for x, w in zip(v, game.weights)), game.prices[st]
        if best is None or score < best:
            winners, best = [], score
        if score == best:
            winners.append(game.profile_group((game.start, (v, st))))
    return {'hearing': game.summary(best, winners),
            'pool': procurement(game, profiles, pool['tickets'])}
