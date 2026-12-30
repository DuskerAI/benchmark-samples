"""Adaptive hearing policies. State records probes used and remaining errors."""
from collections import Counter, defaultdict
from functools import cache
from math import inf


def claim_solver(snapshot, actions):
    """Memoized min-sum queries on the subtrees touched by promises."""
    d = snapshot.d
    conflicts = [[0]*len(st) for st in snapshot.states]
    local = [0]*d.n
    for i,group in enumerate(d.q):
        for j,action in enumerate(actions):
            mask = bits = 0
            for q in group:
                value = action['claims'].get(d.questions[q])
                mask = (mask<<1) | (value is not None)
                bits = (bits<<1) | (value or 0)
            if not mask:
                continue
            for k,answers in enumerate(snapshot.bits[i]):
                if answers & mask != bits:
                    conflicts[i][k] |= 1<<j
                    local[i] |= 1<<j

    relevant = local[:]
    for i in reversed(range(1,d.n)):
        relevant[d.parent[i]] |= relevant[i]
    fail = snapshot.slack+1
    trans = snapshot.trans

    @cache
    def solve(i, promises):
        if not promises:
            return (0,)*len(trans[i])
        kids = [solve(j,promises & relevant[j]) for j in d.children[i]]
        values = [fail if bad & promises else sum(a[k] for a in kids)
                  for k,bad in enumerate(conflicts[i])]
        return tuple(min((values[k]+v for k,v in row), default=fail) for row in trans[i])

    def get(promises):
        value = solve(0,promises & relevant[0])[0]
        return value if value < fail else -1

    return get


def powers(costs):
    result = [0]
    for v in costs:
        result += [x+v for x in result]
    return result


def combine(x, y):
    return tuple(a if a>b else b for a,b in zip(x,y))


class Hearing:
    def __init__(self, futures, req):
        self.req = req
        self.W = len(futures)
        self.zero = (0,)*self.W
        self.probes = req['probes']
        self.settles = req['settlements']
        self.P = len(self.probes)
        self.actions = self.probes+self.settles
        self.ids = [a['id'] for a in self.actions]
        self.order = sorted(range(len(self.ids)),key=self.ids.__getitem__)
        self.depth = min(req['depth'],self.P)
        self.budget = req['budget']
        self.stations = sorted(req['stations'])
        self.prices = powers([req['stations'][sid] for sid in self.stations])
        self.fees = powers([p['fee'] for p in self.probes])
        self.masks = [0]
        for p in self.probes:
            station = 1<<self.stations.index(p['station'])
            self.masks += [m | station for m in self.masks]
        self.valid = [self.prices[m]<=self.budget for m in self.masks]
        self.root = (0,tuple(req['errors']))
        self.slack = [s.slack for s in futures]
        self.solvers = [claim_solver(s,self.actions) for s in futures]

        @cache
        def excess(promises):
            return tuple(s(promises) for s in self.solvers)
        self.excess = excess

        @cache
        def reachable(errors):
            return tuple(w for w,r in enumerate(errors) if r>=0)
        self.reachable = reachable

        @cache
        def settlements(used, active):
            # Include the path fees once, at each leaf. The resulting vectors
            # can be joined at ancestors by componentwise maximum.
            add = self.fees[used]
            out = {}
            for j,s in enumerate(self.settles,self.P):
                ex = excess(used | (1<<j))
                if all(ex[w]>=0 for w in active):
                    vals = [0]*self.W
                    for w in active:
                        vals[w] = s['losses'][w]+ex[w]+add
                    out[j] = tuple(vals)
            return out
        self.settlements = settlements

        @cache
        def probes(state):
            used, errors = state
            if used.bit_count() >= self.depth:
                return {}
            active = reachable(errors)
            out = {}
            for j,p in enumerate(self.probes):
                m = used | (1<<j)
                if m == used or not self.valid[m]:
                    continue
                ex = excess(m)
                if any(ex[w]<0 for w in active):
                    continue
                branches = []
                for b in (0,1):
                    left = tuple(max(-1,e-r[b]) for e,r in zip(errors,p['reads']))
                    branches.append((m,left) if max(left)>=0 else None)
                out[j] = tuple(branches)
            return out
        self.branches = probes

    def station_list(self, mask):
        return [s for i,s in enumerate(self.stations) if mask>>i & 1]

    def render(self, tree, profile):
        v,mask = profile
        return dict(tree=tree,losses=v,stations=self.station_list(mask))

    def score(self, profile):
        v,mask = profile
        return max(v),sum(a*b for a,b in zip(v,self.req['weights'])),self.prices[mask]

    def leaves(self,state):
        return self.settlements(state[0],self.reachable(state[1]))

    def report(self, winners, root_counts, pick):
        roots = {self.ids[i]:root_counts.get(i,0) for i in self.order}
        ways = sum(winners.values())
        risk = [Counter() for w in range(self.W)]
        for (v,m),count in winners.items():
            for w,loss in enumerate(v):
                risk[w][loss] += count
        return dict(score=self.score(next(iter(winners))) if ways else None,
                    ways=ways,roots=roots,risk=[sorted(c.items()) for c in risk],
                    picks=[pick(k) if k<ways else None for k in self.req['tickets']])

    def all_profiles(self):
        """Pool requests need every achievable root profile, with multiplicities."""
        prices,limit = self.prices,self.budget

        def pairs(left,right):
            for (u,a),count in left.items():
                for (v,b),mult in right.items():
                    m = a|b
                    if prices[m]<=limit:
                        yield (u,a),(v,b),(combine(u,v),m),count,mult

        def options(state):
            for j,v in self.leaves(state).items():
                yield j,{(v,self.masks[state[0]]):1}
            for j,(a,b) in self.branches(state).items():
                la = profiles(a)
                if not la:
                    continue
                lb = profiles(b)
                if not lb:
                    continue
                if a is None or b is None:
                    yield j, lb if a is None else la
                else:
                    block = defaultdict(int)
                    for _,_,p,x,y in pairs(la,lb):
                        block[p] += x*y
                    yield j, block

        @cache
        def profiles(state):
            if state is None:
                return {(self.zero,0):1}
            res = defaultdict(int)
            for _,block in options(state):
                for p,c in block.items():
                    res[p] += c
            return dict(res)

        at_root = dict(options(self.root))
        totals = Counter()
        for block in at_root.values():
            totals.update(block)

        def take(state,weights,rank):
            if state is None:
                return None,(self.zero,0),rank
            opts = at_root if state==self.root else dict(options(state))
            for j in self.order:
                if j not in opts:
                    continue
                mass = sum(c*weights.get(p,0) for p,c in opts[j].items())
                if rank>=mass:
                    rank -= mass
                    continue
                if j>=self.P:
                    return [self.ids[j]],next(iter(opts[j])),rank
                a,b = self.branches(state)[j]
                la,lb = profiles(a),profiles(b)
                wa = defaultdict(int)
                for p,_,u,_,y in pairs(la,lb):
                    wa[p] += y*weights.get(u,0)
                t,p,rank = take(a,wa,rank)
                wb = {}
                for _,q,u,_,_ in pairs({p:1},lb):
                    wb[q] = weights.get(u,0)
                r,q,rank = take(b,wb,rank)
                return [self.ids[j],t,r],(combine(p[0],q[0]),p[1]|q[1]),rank
            raise AssertionError('unreachable tree rank')

        def pick(weights,k):
            t,p,_ = take(self.root,weights,k)
            return self.render(t,p)

        return totals,at_root,pick

    def optimized(self):
        """Optimize with a bit for each possible installation.

        First bound the largest loss. Only the optimization pass uses
        dominance pruning. Counting at the winning bounds includes even
        locally dominated actions and redundant probes.
        """
        if not self.settles:
            return self.report({}, {}, None)
        valid = [m for m,price in enumerate(self.prices) if price<=self.budget]
        supersets = [0]*len(self.prices)
        for m in valid:
            p = m
            while True:
                supersets[p] |= 1<<m
                if not p:
                    break
                p = (p-1)&m
        allowed = [supersets[m] for m in self.masks]
        W = self.W

        @cache
        def useful(state):
            # If one return leaves all errors and possibilities unchanged,
            # directly choosing that branch weakly improves all objectives.
            return tuple((a,b) for a,b in self.branches(state).values()
                         if a and b and state[1]!=a[1] and state[1]!=b[1])

        @cache
        def lower(used,active):
            best = [inf]*W
            for v in self.settlements(used,active).values():
                for w in active:
                    best[w] = min(best[w],v[w])
            # Joint legality can rule out a settlement until some scenarios
            # have left. Take independent minima as a lower bound.
            for w in active:
                best[w] = min((v[w] for v in self.settlements(used,(w,)).values()),default=inf)
            return tuple(0 if v==inf and w not in active else v for w,v in enumerate(best))

        def bound(state):
            return lower(state[0],self.reachable(state[1]))

        def achievable(cap):
            @cache
            def possible(state):
                avail = allowed[state[0]]
                if max(bound(state))>cap:
                    return 0
                if any(max(v)<=cap for v in self.leaves(state).values()):
                    return avail
                mask = 0
                for a,b in useful(state):
                    left = possible(a)
                    if left & ~mask:
                        mask |= left & possible(b)
                        if mask==avail:
                            break
                return mask

            out = possible(self.root)
            possible.cache_clear()
            return out

        low = max(bound(self.root))
        if low == inf:
            return self.report({}, {}, None)
        # The optimum must occur at a leaf. Search only attainable loss values.
        fees = {v for u,v in enumerate(self.fees) if u.bit_count()<=self.depth and self.valid[u]}
        losses = {s['losses'][w]+e for s in self.settles for w in range(W)
                  for e in range(self.slack[w]+1)}
        high = min((max(v) for v in self.leaves(self.root).values()),default=max(fees)+max(losses))
        vals = sorted({v+f for f in fees for v in losses if low<=v+f<=high})
        start, stop = 0,len(vals)
        installations = 0
        while start<stop:
            mid = (start+stop)//2
            possible = achievable(vals[mid])
            if possible:
                installations = possible
                stop = mid
            else:
                start = mid+1
        if not installations:
            return self.report({}, {}, None)
        cap = vals[start]
        weights = self.req['weights']

        def pareto(entries):
            # As sums increase, a dominator can only be among prior vectors.
            # Index those vectors by coordinate thresholds using bit sets.
            if len(entries)<2:
                return entries
            by_value = [defaultdict(int) for _ in range(W)]
            for i,v in enumerate(entries):
                bit = 1<<i
                for w,c in enumerate(v):
                    by_value[w][c] |= bit
            for lut in by_value:
                mask = 0
                for c in sorted(lut):
                    mask |= lut[c]
                    lut[c] = mask
            out = {}
            kept = 0
            values = list(entries)
            for i in sorted(range(len(values)),key=lambda i:sum(values[i])):
                v = values[i]
                m = entries[v]
                subset = kept
                for lut,c in zip(by_value,v):
                    subset &= lut[c]
                while subset and m:
                    bit = subset & -subset
                    m &= ~out[values[bit.bit_length()-1]]
                    subset -= bit
                if m:
                    kept |= 1<<i
                    out[v] = m
            return out

        @cache
        def frontier(state):
            avail = allowed[state[0]] & installations
            lb = bound(state)
            if max(lb)>cap or not avail:
                return {}
            entries = {}
            for v in self.leaves(state).values():
                if v==lb:
                    return {v:avail}
                if max(v)<=cap:
                    entries[v] = avail
            if state[0].bit_count()<self.depth:
                for a,b in useful(state):
                    left = frontier(a)
                    if not left:
                        continue
                    right = frontier(b)
                    if not right:
                        continue
                    for va,ma in left.items():
                        for vb,mb in right.items():
                            m = ma & mb
                            if m:
                                v = combine(va,vb)
                                entries[v] = entries.get(v,0)|m
                    if entries.get(lb)==avail:
                        return {lb:avail}
                    if len(entries)>2048:
                        entries = pareto(entries)
            return pareto(entries)

        top = frontier(self.root)
        best = min(sum(x*y for x,y in zip(v,weights)) for v in top)
        price = inf
        targets = []
        for v,bits in top.items():
            if sum(x*y for x,y in zip(v,weights)) != best:
                continue
            while bits:
                b = bits & -bits
                m = b.bit_length()-1
                if self.prices[m]<price:
                    targets = []
                    price = self.prices[m]
                if self.prices[m]==price:
                    targets.append((v,m))
                bits -= b
        frontier.cache_clear()
        useful.cache_clear()
        lower.cache_clear()
        return self.count_targets(targets)

    def count_targets(self, targets):
        # A full policy inside a winning box has to have exactly that
        # profile, by positivity of all stakes and all installation costs.
        def fits(v, bound):
            return all(x<=y for x,y in zip(v,bound))

        @cache
        def actions(state, target):
            limit, stations = target
            block = {}
            for j,v in self.leaves(state).items():
                if fits(v,limit):
                    block[j] = 1
            for j,(a,b) in self.branches(state).items():
                if self.masks[(a or b)[0]] & ~stations:
                    continue
                count = ways(a,target)*ways(b,target)
                if count:
                    block[j] = count
            return block

        @cache
        def ways(state, target):
            if state is None:
                return 1
            return sum(actions(state,target).values())

        def take(state, weights, rank):
            if state is None:
                return None,(self.zero,0),rank
            blocks = [(target,w,actions(state,target)) for target,w in weights.items() if w]
            for j in self.order:
                count = sum(w*opts.get(j,0) for _,w,opts in blocks)
                if rank>=count:
                    rank -= count
                    continue
                if j>=self.P:
                    return [self.ids[j]],(self.leaves(state)[j],self.masks[state[0]]),rank
                a,b = self.branches(state)[j]
                wa = {g:w*ways(b,g) for g,w,opts in blocks if j in opts}
                t,(u,m),rank = take(a,wa,rank)
                wb = {g:w for g,w,opts in blocks if j in opts and not (m & ~g[1])
                      and fits(u,g[0])}
                r,(v,n),rank = take(b,wb,rank)
                return [self.ids[j],t,r],(combine(u,v),m|n),rank
            raise AssertionError('unreachable winning rank')

        winners = {g:ways(self.root,g) for g in targets}
        roots = Counter()
        for g in targets:
            roots.update(actions(self.root,g))

        def pick(k):
            t,p,_ = take(self.root,dict.fromkeys(targets,1),k)
            return self.render(t,p)

        return self.report(winners,roots,pick)


def hearing(futures, req, pool):
    h = Hearing(futures,req)
    if pool is None:
        return {'hearing':h.optimized()}
    totals,blocks,pick = h.all_profiles()
    best = min(map(h.score,totals),default=None)
    winners = {p:c for p,c in totals.items() if h.score(p)==best}
    roots = {j:sum(c for p,c in block.items() if p in winners) for j,block in blocks.items()}
    det = h.report(winners,roots,lambda k:pick(dict.fromkeys(winners,1),k))
    from pooling import pooled
    return {'hearing':det,'pool':pooled(h,pool,totals,blocks,pick)}
