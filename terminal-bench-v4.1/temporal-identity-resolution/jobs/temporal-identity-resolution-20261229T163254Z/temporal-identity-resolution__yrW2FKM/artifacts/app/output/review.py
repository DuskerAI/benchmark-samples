"""Symbolic appeal over sets of suspended providers."""
from collections import defaultdict
from functools import cache
from math import inf

from diagram import DD, unpack, zdd_hist


# An arc is (additive constant, node). The least finite suffix value
# at any internal node is zero. This shares identical cost functions
# which differ only by a constant.
ZERO = (0, 0)
FORBID = (0, -1)


class Costs:
    def __init__(self, n):
        self.var = [n]
        self.lo, self.hi = [None], [None]
        self.unique = {}
        self.sums = {}
        self.mins = {}

    def node(self, v, a, b):
        if a == b:
            return a
        if a[1] < 0:
            base = b[0]
        elif b[1] < 0:
            base = a[0]
        else:
            base = min(a[0], b[0])
        if base:
            if a[1] >= 0:
                a = (a[0]-base, a[1])
            if b[1] >= 0:
                b = (b[0]-base, b[1])
        key = v, a, b
        u = self.unique.get(key)
        if u is None:
            u = len(self.var)
            self.unique[key] = u
            self.var.append(v)
            self.lo.append(a)
            self.hi.append(b)
        return base, u

    def add(self, x, y):
        a, b = x[1], y[1]
        if a == -1 or b == -1:
            return FORBID
        base = x[0]+y[0]
        if a == 0 or b == 0:
            return base, a+b
        if a > b:
            a, b = b, a
        key = a,b
        z = self.sums.get(key)
        if z is None:
            v = min(self.var[a], self.var[b])
            al, ah = (self.lo[a], self.hi[a]) if self.var[a] == v else ((0,a), (0,a))
            bl, bh = (self.lo[b], self.hi[b]) if self.var[b] == v else ((0,b), (0,b))
            z = self.node(v, self.add(al,bl), self.add(ah,bh))
            self.sums[key] = z
        return base+z[0], z[1]

    def cheapest(self, x, y):
        a, b = x[1], y[1]
        if a < 0:
            return y
        if b < 0:
            return x
        if x > y:
            x, y, a, b = y, x, b, a
        if not a or a == b:
            return x
        d = y[0]-x[0]
        key = a,b,d
        z = self.mins.get(key)
        if z is None:
            v = min(self.var[a], self.var[b])
            al, ah = (self.lo[a], self.hi[a]) if self.var[a] == v else ((0,a), (0,a))
            bl, bh = (self.lo[b], self.hi[b]) if self.var[b] == v else ((0,b), (0,b))
            z = self.node(v, self.cheapest(al,(bl[0]+d,bl[1])),
                          self.cheapest(ah,(bh[0]+d,bh[1])))
            self.mins[key] = z
        return x[0]+z[0], z[1]

    def excess(self, claim, base, dd, slack):
        @cache
        def sub(a,b,d):
            if a == -1:
                return 0
            if a == b:
                return dd.terminal(d+1 if d <= slack else 0)
            if not b and d > slack:
                return 0
            v = min(self.var[a], self.var[b])
            al, ah = (self.lo[a], self.hi[a]) if self.var[a] == v else ((0,a), (0,a))
            bl, bh = (self.lo[b], self.hi[b]) if self.var[b] == v else ((0,b), (0,b))
            return dd.node(v, sub(al[1],bl[1],d+al[0]-bl[0]),
                           sub(ah[1],bh[1],d+ah[0]-bh[0]))

        root = sub(claim[1],base[1],claim[0]-base[0])
        sub.cache_clear()
        return root


def acceptance(s, request, dd, names, providers):
    d = s.d
    positions = {p: i for i,p in enumerate(names)}
    claims = request['claims']
    w = Costs(dd.n)
    plus = dd.binary(lambda x,y: x+y-1 if x+y <= s.slack+2 else 0, neutral=1, zero=True)
    msg = [None] * d.n
    global_cost = 1
    for i in reversed(range(d.n)):
        group = [claims.get(d.questions[q]) for q in d.q[i]]
        mask = required = 0
        for bit in group:
            mask = (mask << 1) | (bit is not None)
            required = (required << 1) | (bit or 0)
        terms = []
        linked = False
        for eid, _, penalty, masks in s.terms[i]:
            f = FORBID if penalty == inf else (penalty, 0)
            for p in sorted({positions[p] for p in providers[eid]}, reverse=True):
                f = w.node(p, f, ZERO)
            terms.append((f, masks))
            linked |= any(m != masks[0] for m in masks)
        local = []
        for k, bits in enumerate(s.bits[i]):
            a = ZERO
            b = ZERO if bits & mask == required else FORBID
            for j in d.children[i]:
                if msg[j] is not None:
                    u, v = msg[j][k]
                    a = w.add(a,u)
                    b = w.add(b,v)
            local.append((a,b))
        result = []
        for par in range(len(s.factors[i]) if linked else 1):
            best = matched = FORBID
            for k, (a,b) in enumerate(local):
                cost = ZERO
                for f, masks in terms:
                    if (masks[par] >> k) & 1:
                        cost = w.add(cost, f)
                        if cost == FORBID:
                            break
                best = w.cheapest(best, w.add(a, cost))
                matched = w.cheapest(matched, w.add(b, cost))
            result.append((best, matched))
        if linked:
            msg[i] = result
        else:
            # Independent tree components have additive excess, even when
            # some of their providers are shared.
            diff = w.excess(matched, best, dd, s.slack)
            global_cost = plus(diff, global_cost)
            if not global_cost:
                return 0
    return dd.mapper(lambda a: int(bool(a)))(global_cost)



def gap_acceptance(s, request, dd, names, providers):
    """Eliminate assignments with baseline and excess stored separately.

    At a boundary, subtract one common offset from the unrestricted minima.
    For each possible parent state, track the additional cost of the claims,
    capping it at slack. A conditional excess > slack can never contribute
    to a successful appeal, whatever the other offices choose.
    """
    d = s.d
    cap = s.slack+1
    positions = {p:i for i,p in enumerate(names)}
    claims = request['claims']
    add = dd.binary(lambda x,y:x+y-1,zero=True,neutral=1)
    bounded = dd.binary(lambda x,y:x+y-1 if x+y-1<=cap else 0,zero=True,neutral=1)
    cheapest = dd.binary(min,neutral=0,idem=True)
    reduced = dd.binary(lambda x,y:x-y+1,zero=True,sym=False)
    excess = dd.binary(lambda x,y:x-y+1 if x-y+1<=cap else 0,zero=True,sym=False)
    msg = [None]*d.n
    final = 1
    threshold = 320000
    for i in reversed(range(d.n)):
        mask = desired = 0
        for q in d.q[i]:
            b = claims.get(d.questions[q])
            mask = (mask<<1)|(b is not None)
            desired = (desired<<1)|(b or 0)
        terms = []
        linked = False
        for eid,_,penalty,masks in s.terms[i]:
            f = 0 if penalty==inf else dd.terminal(1+penalty)
            for p in sorted({positions[p] for p in providers[eid]},reverse=True):
                f = dd.node(p,f,1)
            terms.append((f,masks))
            linked |= any(m != masks[0] for m in masks)
        local = []
        for k,bits in enumerate(s.bits[i]):
            base = 1
            gap = int(bits & mask == desired)
            for j in reversed(d.children[i]):
                if msg[j] is not None:
                    x,y = msg[j][k]
                    base = add(base,x)
                    gap = bounded(gap,y)
            local.append((base,gap))
        if not any(gap for base,gap in local):
            return 0
        rows = []
        opt = 0
        for par in range(len(s.factors[i]) if linked else 1):
            best = 0
            opts = []
            for k,(base,gap) in enumerate(local):
                val = base
                for f,masks in terms:
                    if masks[par]>>k & 1:
                        val = add(val,f)
                best = cheapest(best,val)
                if gap and val:
                    opts.append((val,gap))
            match = 0
            for val,gap in opts:
                change = excess(val,best)
                match = cheapest(match,bounded(change,gap))
            rows.append((best,match))
            opt = cheapest(opt,best)
        if linked:
            msg[i] = [(reduced(a,opt),b) for a,b in rows]
        else:
            final = bounded(final,match)
        for op in (add,cheapest,reduced,excess,bounded):
            op.clear()
        for j in d.children[i]:
            msg[j] = None
        if len(dd.var)>threshold:
            # Only the current boundary functions are needed above here.
            roots = [final]
            for table in msg:
                if table is not None:
                    for row in table:
                        roots.extend(row)
            live,remap = dd.compact(roots)
            it = iter(remap)
            final = next(it)
            for j,table in enumerate(msg):
                if table is not None:
                    msg[j] = [(next(it),next(it)) for _ in table]
            # The cleared operators still reference these three lists.
            dd.var[:],dd.lo[:],dd.hi[:] = live.var,live.lo,live.hi
            dd.unique,dd.leaves = live.unique,live.leaves
            threshold = max(320000,len(dd.var)*2)
            del live
    return dd.mapper(lambda v:int(bool(v)))(final)


def statistics(dd, root, names):
    n = dd.n
    var, lo, hi = dd.var, dd.lo, dd.hi
    # Polynomial counts packed in base 2**(n+1), which prevents all carries.
    shift = n+1
    free = [(1+(1 << shift)) ** k for k in range(n+1)]

    @cache
    def hist(t):
        if t < 2:
            return t
        a,b = lo[t], hi[t]
        return (hist(a) * free[var[a]-var[t]-1]
                + ((hist(b) * free[var[b]-var[t]-1]) << shift))

    pairs = {}

    def both(a,b):
        if a>b:
            a,b = b,a
        if not a:
            return 0
        if a == 1 or a == b:
            return hist(b)
        key = a*1000000007+b
        result = pairs.get(key)
        if result is None:
            v = min(var[a],var[b])
            al, ah = (lo[a],hi[a]) if var[a] == v else (a,a)
            bl, bh = (lo[b],hi[b]) if var[b] == v else (b,b)
            result = (both(al,bl) * free[min(var[al],var[bl])-v-1]
                      + ((both(ah,bh) * free[min(var[ah],var[bh])-v-1]) << shift))
            if len(pairs)>3000000:
                pairs.clear()
            pairs[key] = result
        return result

    accepted = unpack(hist(root) * free[var[root]], n+1, shift)
    swings = {}
    mass = [defaultdict(int) for _ in range(n+1)]
    mass[var[root]][root] = free[var[root]]
    for v,p in enumerate(names):
        opens = closes = 0
        for t, weight in mass[v].items():
            a,b = lo[t],hi[t]
            wa = weight * free[var[a]-v-1]
            wb = weight * free[var[b]-v-1]
            mass[var[a]][a] += wa
            mass[var[b]][b] += wb << shift
            same = weight * both(a,b) * free[min(var[a],var[b])-v-1]
            opens += wb * hist(b) - same
            closes += wa * hist(a) - same
        mass[v].clear()
        swings[p] = [unpack(opens,n,shift),unpack(closes,n,shift)]
    hist.cache_clear()
    pairs.clear()
    z, top = dd.minimum_sets(root)
    minimal = zdd_hist(z, top, n)
    return dict(accepted=accepted, minimal=minimal, swings=swings)


def review(snapshot, request):
    pos = {eid:i for i,terms in enumerate(snapshot.terms) for eid,*_ in terms}
    providers = defaultdict(list)
    key = {}
    for p,evid in request['providers'].items():
        occ = []
        for eid in evid:
            providers[eid].append(p)
            if eid in pos:
                occ.append(pos[eid])
        key[p] = (min(occ,default=inf), -len(occ), p)
    names = sorted(key, key=key.get)
    if len(names)>10:
        from ordering import arrange
        around = [set() for _ in snapshot.terms]
        bundles = []
        for i,terms in enumerate(snapshot.terms):
            for eid,_,_,masks in terms:
                ps = providers[eid]
                around[i].update(ps)
                if any(a!=masks[0] for a in masks):
                    around[snapshot.d.parent[i]].update(ps)
                if len(ps)>1:
                    bundles.append(set(ps))
        names = arrange(names,around+bundles)
    dd = DD(len(names))
    if not request['claims']:
        root = 1
    elif any(len({p for e,_,_,_ in group for p in providers[e]})>14 for group in snapshot.terms):
        root = acceptance(snapshot,request,dd,names,providers)
    else:
        root = gap_acceptance(snapshot,request,dd,names,providers)
    dd,(root,) = dd.compact([root])
    return statistics(dd,root,names)
