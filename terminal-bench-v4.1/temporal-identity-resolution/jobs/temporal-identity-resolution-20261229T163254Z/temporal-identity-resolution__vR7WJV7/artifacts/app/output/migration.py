"""Simultaneous reissues. Pair variables alternate old, new within each question."""
from functools import cache
import gc

from diagrams import DD, word, pair_ranks
from reserve import paired_count
from block import Blocks, same_class


def price_table(d, base, old, new, req, dd):
    # Charge bundles on the first differing answer. Forget the trigger after
    # its last participating question, retaining the accumulated price.
    n = d.n
    fixed = {d.level[d.pos[name]] for name in req['fixed']}
    limit = req['limit']
    prices = []
    bills = [0]*n
    expire = [0]*n
    for price, names in req['charges']:
        levels = {d.level[d.pos[name]] for name in names} - fixed
        if not levels:
            continue
        b = 1 << len(prices)
        prices.append(price)
        for i in levels:
            bills[i] |= b
        expire[max(levels)] |= b
    @cache
    def cost(mask):
        val = 0
        while mask and val <= limit:
            bit = mask & -mask
            val += prices[bit.bit_length()-1]
            mask -= bit
        return val
    for i, mask in enumerate(bills):
        if cost(mask) > limit:
            fixed.add(i)
    v, l, h = base.v, base.l, base.h
    @cache
    def visit(i, x, y, price, paid):
        if not x or not y:
            return 0
        if i == n:
            return dd.term(price+1)
        x0, x1 = (l[x], h[x]) if v[x] == i else (x,x)
        y0, y1 = (l[y], h[y]) if v[y] == i else (y,y)
        keep = paid & ~expire[i]
        a = visit(i+1, x0,y0,price,keep)
        b = visit(i+1, x1,y1,price,keep)
        c = e = 0
        if i not in fixed:
            extra = cost(bills[i] & ~paid)
            if price+extra <= limit:
                more = (paid | bills[i]) & ~expire[i]
                c = visit(i+1, x0,y1,price+extra,more)
                e = visit(i+1, x1,y0,price+extra,more)
        return dd.node(2*i, dd.node(2*i+1, a,c), dd.node(2*i+1, e,b))
    result = visit(0,old,new,0,0)
    visit.cache_clear()
    return result


def nominate(dd, root, side):
    # Value is cheapest price + 1, negated when at least two nominations tie.
    def combine(x, y):
        if abs(x) == abs(y):
            return -abs(x)
        return x if abs(x) < abs(y) else y
    best = dd.apply(combine, sym=True, one=0)
    v, l, h = dd.v, dd.l, dd.h
    def child(x, start):
        r = visit(x)
        if start + ((start & 1) == side) < v[x]:
            return best(r, r)
        return r
    @cache
    def visit(x):
        i = v[x]
        if i == dd.n:
            return x
        a, b = child(l[x],i+1), child(h[x],i+1)
        return dd.node(i, a, b) if i % 2 == side else best(a,b)
    result = child(root,0)
    visit.cache_clear()
    best.clear()
    return result


def reciprocal(dd, prices, old, new):
    v, l, h = dd.v, dd.l, dd.h
    @cache
    def visit(x, y, z):
        if not x or not y or not z:
            return 0
        i = min(v[x], v[y], v[z])
        if i == dd.n:
            if l[x] == abs(l[y]) == abs(l[z]):
                return x if l[y] > 0 and l[z] > 0 else dd.term(-l[x])
            return 0
        a = visit(l[x] if v[x] == i else x, l[y] if v[y] == i else y, l[z] if v[z] == i else z)
        b = visit(h[x] if v[x] == i else x, h[y] if v[y] == i else y, h[z] if v[z] == i else z)
        return dd.node(i,a,b)
    ans = visit(prices,old,new)
    visit.cache_clear()
    return ans


def four_cycles(dd, relation):
    """Weight each ordered pair of distinct old strings by C(common degree, 2).

    Synchronize the new variables of two copies of the relation, summing over
    their values. The remaining levels alternate the two old strings.
    """
    v, l, h = dd.v, dd.l, dd.h
    add = dd.apply(lambda a,b: a+b, sym=True, one=0)
    def split(x,i):
        return (l[x], h[x]) if v[x] == i else (x,x)
    @cache
    def visit(i,x,y,different):
        if not x or not y:
            return 0
        if i == dd.n:
            return int(different)
        a,b = split(x,i)
        c,e = split(y,i)
        def common(s,t,distinct):
            if not s or not t:
                return 0
            u,w = split(s,i+1)
            j,k = split(t,i+1)
            return add(visit(i+2,u,j,distinct), visit(i+2,w,k,distinct))
        return dd.node(i, dd.node(i+1,common(a,c,different),common(a,e,True)),
                          dd.node(i+1,common(b,c,True),common(b,e,different)))
    overlap = visit(0,relation,relation,False)
    visit.cache_clear()
    add.clear()
    return dd.map(overlap, lambda k: k*(k-1)//2)


def rectangle_pick(dd, weights, relation, even, odd, index, blocks=None):
    # Until a is fully known, split the possible b prefixes into those already
    # larger (cross, summed over b) and those equal (same, still symmetric).
    # This avoids sorting by the DD order or making a four-string comparator.
    n = len(even)
    add = dd.apply(lambda x,y: x+y, sym=True, one=0)
    cursor = blocks.cursor() if blocks and blocks.rectangles else None
    same, cross = weights, 0
    bits = []
    for k, (i,j) in enumerate(zip(even, odd), 1):
        prev0 = dd.fix(cross, {i:0})
        s00 = dd.fix(same, {i:0, j:0})
        s01 = dd.fix(same, {i:0, j:1})
        count0 = (dd.total(prev0) >> (n+k)) + ((dd.total(s00)//2 + dd.total(s01)) >> (2*k))
        if cursor:
            count0 += cursor.zero_count(i//2)
            cursor.take(i//2, int(index >= count0))
        if index < count0:
            bits.append(0)
            same = s00
            part = dd.sum_out(s01, set(odd[k:])) if s01 else 0
            cross = add(prev0, part)
        else:
            bits.append(1)
            index -= count0
            same = dd.fix(same, {i:1, j:1})
            cross = dd.fix(cross, {i:1})
    add.clear()
    if cursor:
        first = blocks.finish(bits,index)
        if first:
            return first
    fixed = dict(zip(even, bits))
    # Count the weight of b < a and skip it. The diagonal has weight zero.
    row = x = dd.fix(weights, fixed)
    for k, (i,b) in enumerate(zip(odd,bits), 1):
        if b:
            index += dd.total(dd.fix(x, {i:0})) >> (n+k)
        x = dd.fix(x, {i:b})
    other, rem = dd.pick(row, odd, index)
    common = dd.both(dd.fix(relation, fixed), dd.fix(relation, dict(zip(even, other))))
    ranks = pair_ranks(dd.total(common) >> n, rem)
    return [word(bits), word(other)] + [word(dd.pick(common, odd, r)[0]) for r in ranks]


def flip_counts(dd, approved, d):
    # On an approved edge neither endpoint has a second possible partner.
    # Thus no bit can be skipped on a satisfying path.
    counts = [0]*d.n
    for i, x, count in dd.paths(approved):
        if i < dd.n and not i % 2:
            low, high = dd.l[x], dd.h[x]
            counts[d.order[i//2]] += count*(dd.total(dd.h[low],i+2) + dd.total(dd.l[high],i+2))
    return counts


def migrate(d, base, old, new, req=None):
    req = d.req['migration'] if req is None else req
    if not req['tickets']:
        return []
    n = d.n
    pool = [base.total(old), base.total(new)]
    mandatory, key = same_class(base,old,new,req,d)
    dd = DD(2*n)
    table = price_table(d, base, old, new, req, dd)
    even, odd = [2*i for i in d.level], [2*i+1 for i in d.level]
    output = []
    changed = True
    for pi, ri in req['tickets']:
        if changed:
            oldnom = nominate(dd, table, 0)
            newnom = nominate(dd, table, 1)
            links = reciprocal(dd, table, oldnom, newnom)
            a,b,c = dd.hist(oldnom), dd.hist(newnom), dd.hist(links)
            bands = []
            for p in range(1,req['limit']+2):
                no = (a.get(p,0) + a.get(-p,0)) >> n
                nn = (b.get(p,0) + b.get(-p,0)) >> n
                if no or nn:
                    bands.append([p-1, no, nn, c.get(p,0)+c.get(-p,0), c.get(p,0)])
            approved = dd.map(links, lambda x: int(x>0))
            removes = dd.total(approved)
            changed = bool(removes)
            # Approved links are isolated edges and can be omitted from forks and cycles.
            blocks = None
            if c.get(-1-mandatory):
                blocks = Blocks(d,base,old,new,key)
            tied = dd.map(links, lambda x: int(x<0 and x!=-1-mandatory))
            nt = dd.total(tied)
            forks = [(paired_count(dd, tied, free) - nt)//2 for free in (set(odd),set(even))]
            weights = four_cycles(dd, tied) if min(forks) >= 2 else 0
            rectangles = dd.total(weights)//2
            if blocks:
                rectangles += blocks.rectangles
                forks = [x+y for x,y in zip(forks,blocks.forks)]
            flips = flip_counts(dd, approved, d)
        pair = rectangle = None
        if pi < removes:
            bits = dd.pick(approved, even+odd, pi)[0]
            pair = [word(bits[:n]), word(bits[n:])]
        if ri < rectangles:
            rectangle = rectangle_pick(dd, weights, tied, even, odd, ri, blocks)
        output.append(dict(pool=pool,bands=bands,forks=forks,rectangles=rectangles,
                           flips=flips,pair=pair,rectangle=rectangle))
        if changed and len(output) < len(req['tickets']):
            pool = [count-removes for count in pool]
            dels = [dd.exists(approved, side) for side in (set(odd),set(even))]
            reduced = [dd.map(z,lambda x:x,into=base,levels=[i//2 for i in range(2*n)]) for z in dels]
            old,new = base.diff(old,reduced[0]),base.diff(new,reduced[1])
            deleted = dd.either(*dels)
            keep = dd.apply(lambda x,y: 0 if y else x)
            table = keep(table, deleted)
            keep.clear()
            # Drop intermediates before processing the next round.
            fresh = DD(2*n)
            table = dd.map(table, lambda x:x, into=fresh)
            bulky = len(dd.v) > 150000
            dd = fresh
            del keep
            if bulky:
                gc.collect()
    return output
