"""Policy search with joint claim checks and a budget on the whole station union."""
from collections import Counter
from functools import cache
from ledger import claims_bits


def union_loss(a, b):
    return tuple(x if x >= y else y for x,y in zip(a,b))


def put_min(costs):
    """Convert cost -> installation sets to a cumulative threshold function."""
    allowed = 0
    result = []
    for t in sorted(costs):
        if costs[t] & ~allowed:
            allowed |= costs[t]
            result.append((t,allowed))
    return result


def intersect_steps(a, b, out):
    i = j = x = y = prev = 0
    while i < len(a) or j < len(b):
        if j == len(b) or i < len(a) and a[i][0] <= b[j][0]:
            t,x = a[i]
            i += 1
        else:
            t,y = b[j]
            j += 1
        if (x & y) != prev:
            prev = x & y
            out[t] = out.get(t,0) | prev


def pareto(candidates):
    # For optimization only, discard a vector separately on each installation
    # permitting a better vector. Counting later uses all feasible branches.
    if len(candidates) < 2:
        return candidates
    kept = {}
    for v in sorted(candidates, key=sum):
        mask = candidates[v]
        for u, possible in kept.items():
            if mask & possible and all(x <= y for x,y in zip(u,v)):
                mask &= ~possible
                if not mask:
                    break
        if mask:
            kept[v] = mask
    return kept


class Hearing:
    def __init__(self,d,futures,req):
        self.d, self.req, self.futures = d,req,futures
        self.W = len(futures)
        self.zero = (0,)*self.W
        self.weights = req['weights']
        self.budget = req['budget']
        self.stations = sorted(req['stations'])
        self.station_lists = [tuple(s for j,s in enumerate(self.stations) if mask>>j & 1)
                              for mask in range(1<<len(self.stations))]
        self.costs = [sum(req['stations'][name] for name in names) for names in self.station_lists]
        self.probes = req['probes']
        self.p = p = len(self.probes)
        self.acts = self.probes + req['settlements']
        self.names = [a['id'] for a in self.acts]
        self.order = sorted(range(len(self.names)),key=self.names.__getitem__)
        self.promises = [claims_bits(a['claims'],d.pos) for a in self.acts]
        self.root = (0,tuple(req['errors']))
        self.reads = [list(zip(*a['reads'])) for a in self.probes]
        self.st = [1 << self.stations.index(a['station']) for a in self.probes]
        self.fees, self.inst, self.claims = [0], [0], [(0,0)]
        self.allowed = [sum(1 << s for s,c in enumerate(self.costs) if c <= self.budget)]
        self.allow_station = [sum(1 << s for s,c in enumerate(self.costs) if c <= self.budget and s & b)
                              for b in self.st]
        for mask in range(1,1<<p):
            k = (mask & -mask).bit_length()-1
            rest = mask ^ (1<<k)
            self.fees.append(self.fees[rest]+self.probes[k]['fee'])
            self.inst.append(self.inst[rest] | self.st[k])
            self.allowed.append(self.allowed[rest] & self.allow_station[k])
            self.claims.append(self.join(rest,k))
        # Instance-local caches can be reclaimed together after the request.
        for name in ('excesses', 'leaf_data', 'moves', 'minimax', 'frontier',
                     'count', 'profiles', 'roots_for'):
            setattr(self,name,cache(getattr(self,name)))

    def join(self, mask, k):
        prev = self.claims[mask]
        if prev is None:
            return None
        m,v = prev
        a,b = self.promises[k]
        if m & a & (v^b):
            return None
        return m | a, v | b

    def excesses(self, claims):
        if claims is None:
            return (None,)*self.W
        result = []
        for f in self.futures:
            e = f.excess(*claims)
            result.append(e if e <= f.slack else None)
        return tuple(result)

    def leaf_data(self, mask, k):
        ex = self.excesses(self.join(mask,k))
        return tuple(None if x is None else x+y+self.fees[mask]
                     for x,y in zip(ex,self.acts[k]['losses']))

    def moves(self, state):
        mask, rem = state
        available = [i for i,x in enumerate(rem) if x >= 0]
        choices = []
        for k in self.order:
            if k >= self.p:
                values = self.leaf_data(mask,k)
                if any(values[w] is None for w in available):
                    continue
                vector = tuple(x if r>=0 else 0 for x,r in zip(values, rem))
                choices.append((k, vector, None))
            elif mask.bit_count() < self.req['depth'] and not (mask >> k & 1):
                after = mask | (1<<k)
                if not self.allowed[after] or self.claims[after] is None:
                    continue
                ex = self.excesses(self.claims[after])
                if any(ex[w] is None for w in available):
                    continue
                children = []
                for cost in self.reads[k]:
                    errors = tuple(max(-1,x-y) for x,y in zip(rem,cost))
                    children.append((after,errors) if max(errors) >= 0 else None)
                choices.append((k,*children))
        return choices

    def informative(self, state, a, b):
        # When an outcome keeps every possibility unchanged, its subtree
        # could be used immediately for no greater cost.
        return a and b and a[1] != state[1] and b[1] != state[1]

    def minimax(self, state):
        mask, rem = state
        all_allowed = self.allowed[mask]
        actions = self.moves(state)
        leaf = min((max(a) for k,a,b in actions if k >= self.p), default=None)
        steps = {} if leaf is None else {leaf:all_allowed}
        if leaf != 0 and sum(x>=0 for x in rem) > 1:
            for k,a,b in actions:
                if k < self.p and self.informative(state,a,b):
                    if leaf is not None and self.fees[a[0]] >= leaf:
                        continue
                    x = self.minimax(a)
                    if x:
                        intersect_steps(x,self.minimax(b),steps)
        return put_min(steps)

    def frontier(self, state):
        limit = self.limit
        table = {}
        mask, rem = state
        for k,a,b in self.moves(state):
            if k >= self.p:
                if max(a) <= limit:
                    table[a] = self.allowed[mask] & self.installs
            elif self.informative(state,a,b) and self.fees[a[0]] <= limit and self.installs & self.allowed[a[0]]:
                fa = self.frontier(a)
                if not fa:
                    continue
                fb = self.frontier(b)
                for x,s in fa.items():
                    for y,t in fb.items():
                        if s & t:
                            v = union_loss(x,y)
                            table[v] = table.get(v,0) | (s & t)
        return pareto(table)

    def score(self, profile):
        v, stations = profile
        return (max(v), sum(x*w for x,w in zip(v,self.weights)), self.costs[stations])

    def winners(self):
        steps = self.minimax(self.root)
        if not steps:
            return {}
        self.limit, self.installs = steps[0]
        choices = self.frontier(self.root)
        best = None
        winners = {}
        for v, allowed in choices.items():
            while allowed:
                bit = allowed & -allowed
                allowed -= bit
                profile = v, bit.bit_length()-1
                score = self.score(profile)
                if best is None or score < best:
                    winners = {}
                    best = score
                if score == best:
                    winners[profile] = 1
        return winners

    def action_count(self, k, a, b, prof):
        v, stations = prof
        if k >= self.p:
            return int(all(x <= y for x,y in zip(a,v)))
        if not (stations & self.st[k]):
            return 0
        x = self.count(a, prof)
        return x*self.count(b,prof) if x else 0

    def count(self,state,prof):
        if state is None:
            return 1
        return sum(self.action_count(k,a,b,prof) for k,a,b in self.moves(state))

    def choose_bound(self, state, weights, idx):
        """Unrank a multiset of policies satisfying upper bounds.

        After fixing the first child we retain every compatible bound and its
        weight, so the second child's order is independent of bound ordering.
        """
        if state is None:
            return None, weights, idx
        for k,a,b in self.moves(state):
            counts = {p:self.action_count(k,a,b,p) for p in weights}
            total = sum(weights[p]*n for p,n in counts.items())
            if idx >= total:
                idx -= total
                continue
            eligible = {p:weights[p] for p,n in counts.items() if n}
            if k >= self.p:
                return [self.names[k]], eligible, idx
            left_weights = {p:w*self.count(b,p) for p,w in eligible.items()}
            left, fits, idx = self.choose_bound(a, left_weights, idx)
            right, fits, idx = self.choose_bound(b, {p:eligible[p] for p in fits}, idx)
            return [self.names[k],left,right], fits, idx
        raise IndexError(idx)

    # For pooled hearings all profiles matter, even dominated ones. A subtree
    # profile includes the station and fee commitment on the path to its root.
    def combine(self, x, y):
        sta = x[1] | y[1]
        if self.costs[sta] <= self.budget:
            return union_loss(x[0],y[0]),sta

    def contributions(self,state,k,a,b):
        if k >= self.p:
            yield (a,self.inst[state[0]]),1,None,None
        else:
            left = self.profiles(a)
            if not left:
                return
            right = self.profiles(b)
            for x,u in left.items():
                for y,v in right.items():
                    p = self.combine(x,y)
                    if p is not None:
                        yield p,u*v,x,y

    def profiles(self,state):
        if state is None:
            return {(self.zero,0):1}
        result = Counter()
        for k,a,b in self.moves(state):
            for p,n,_,_ in self.contributions(state,k,a,b):
                result[p] += n
        return result

    def roots_for(self,profile):
        counts = Counter()
        for k,a,b in self.moves(self.root):
            for p,n,_,_ in self.contributions(self.root,k,a,b):
                if p == profile:
                    counts[k] += n
        return counts

    def choose_exact(self,state,weights,idx):
        if state is None:
            return None,(self.zero,0),idx
        for k,a,b in self.moves(state):
            options = [(p,n,x,y) for p,n,x,y in self.contributions(state,k,a,b) if p in weights]
            total = sum(weights[p]*n for p,n,x,y in options)
            if idx >= total:
                idx -= total
                continue
            if k >= self.p:
                return [self.names[k]], options[0][0], idx
            lw = Counter()
            right_counts = self.profiles(b)
            for p,n,x,y in options:
                lw[x] += weights[p]*right_counts[y]
            left,x,idx = self.choose_exact(a,lw,idx)
            rw = {y:weights[p] for p,n,u,y in options if u == x}
            right,y,idx = self.choose_exact(b,rw,idx)
            return [self.names[k],left,right], self.combine(x,y), idx
        raise IndexError(idx)

    def draw(self,tree,profile):
        return dict(tree=tree,losses=profile[0],stations=self.station_lists[profile[1]])

    def result(self, pooled):
        roots = dict.fromkeys(self.names,0)
        risk = [Counter() for _ in range(self.W)]
        if pooled:
            all_profiles = self.profiles(self.root)
            best = min(map(self.score, all_profiles), default=None)
            winners = {p:1 for p in all_profiles if self.score(p) == best}
        else:
            winners = self.winners()
            best = min(map(self.score, winners), default=None)
        ways = 0
        for prof in winners:
            if pooled:
                n = all_profiles[prof]
                for k, count in self.roots_for(prof).items():
                    roots[self.names[k]] += count
            else:
                # Any strict decrease in a component, or omission of a station,
                # would improve the global score. Thus upper bounds are exact
                # at the winning root, though not necessarily within a child.
                n = self.count(self.root, prof)
                for k,a,b in self.moves(self.root):
                    roots[self.names[k]] += self.action_count(k,a,b,prof)
            ways += n
            for r,x in zip(risk,prof[0]):
                r[x] += n
        def pick(i):
            if i >= ways:
                return None
            if pooled:
                tree,p,_ = self.choose_exact(self.root,winners,i)
            else:
                tree,fits,_ = self.choose_bound(self.root,winners,i)
                p = next(iter(fits))
            return self.draw(tree,p)
        return dict(score=best, ways=ways, roots=roots, risk=[sorted(r.items()) for r in risk],
                    picks=[pick(i) for i in self.req['tickets']])


def hearings(d,futures,req,pool):
    planner = Hearing(d,futures,req)
    result = {'hearing':planner.result(pool is not None)}
    if pool is not None:
        from pooling import pooled
        result['pool'] = pooled(planner, pool['tickets'])
    return result
