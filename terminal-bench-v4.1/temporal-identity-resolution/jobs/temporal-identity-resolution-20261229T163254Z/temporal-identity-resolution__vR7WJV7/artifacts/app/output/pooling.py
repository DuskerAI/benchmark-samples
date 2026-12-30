"""Exact vertices of the optimal mixed settlement polytope."""
from collections import Counter
from fractions import Fraction
from itertools import combinations
from math import gcd, prod


def ratio(r):
    return r.numerator, r.denominator


def cofactors(rows, k):
    """Signed maximal minors of a (k-1) by k matrix for k <= 5."""
    if k == 1:
        return (1,)
    a = rows[0]
    if k == 2:
        return (a[1],-a[0])
    b = rows[1]
    ab01 = a[0]*b[1]-a[1]*b[0]
    ab02 = a[0]*b[2]-a[2]*b[0]
    ab12 = a[1]*b[2]-a[2]*b[1]
    if k == 3:
        return ab12,-ab02,ab01
    c = rows[2]
    ab03 = a[0]*b[3]-a[3]*b[0]
    ab13 = a[1]*b[3]-a[3]*b[1]
    ab23 = a[2]*b[3]-a[3]*b[2]
    c012 = ab01*c[2]-ab02*c[1]+ab12*c[0]
    c013 = ab01*c[3]-ab03*c[1]+ab13*c[0]
    c023 = ab02*c[3]-ab03*c[2]+ab23*c[0]
    c123 = ab12*c[3]-ab13*c[2]+ab23*c[1]
    if k == 4:
        return c123,-c023,c013,-c012
    d = rows[3]
    ab04 = a[0]*b[4]-a[4]*b[0]
    ab14 = a[1]*b[4]-a[4]*b[1]
    ab24 = a[2]*b[4]-a[4]*b[2]
    ab34 = a[3]*b[4]-a[4]*b[3]
    c014 = ab01*c[4]-ab04*c[1]+ab14*c[0]
    c024 = ab02*c[4]-ab04*c[2]+ab24*c[0]
    c034 = ab03*c[4]-ab04*c[3]+ab34*c[0]
    c124 = ab12*c[4]-ab14*c[2]+ab24*c[1]
    c134 = ab13*c[4]-ab14*c[3]+ab34*c[1]
    c234 = ab23*c[4]-ab24*c[3]+ab34*c[2]
    return (c123*d[4]-c124*d[3]+c134*d[2]-c234*d[1],
            -c023*d[4]+c024*d[3]-c034*d[2]+c234*d[0],
            c013*d[4]-c014*d[3]+c034*d[1]-c134*d[0],
            -c012*d[4]+c014*d[2]-c024*d[1]+c124*d[0],
            c012*d[3]-c013*d[2]+c023*d[1]-c123*d[0])


def distributions(h, ordered):
    W = h.W
    winners = []
    best = None
    for k in range(1, min(W,len(ordered))+1):
        tight_sets = list(combinations(range(W),k))
        for support in combinations(range(len(ordered)),k):
            installed = 0
            vectors = []
            for j in support:
                v,s = ordered[j]
                if vectors and vectors[-1] == v:
                    break
                installed |= s
                vectors.append(v)
            if len(vectors) < k or h.costs[installed] > h.budget:
                continue
            # At an optimal extreme point the unit-sum equation and the
            # differences between tight scenarios determine all k weights.
            # Otherwise we could perturb both ways on the support: either a
            # direction improves the optimum, or both stay in the optimal face.
            columns = list(zip(*vectors))
            seen = set()
            for tight in tight_sets:
                a = columns[tight[0]]
                rows = [tuple(x-y for x,y in zip(columns[w],a)) for w in tight[1:]]
                p = cofactors(rows,k)
                if max(p) < 0:
                    p = tuple(-x for x in p)
                elif min(p) <= 0:
                    continue
                den = sum(p)
                val = sum(x*y for x,y in zip(p,a))
                if best is not None and val * best[1] > den * best[0]:
                    continue
                exp = tuple(sum(x*y for x,y in zip(p,col)) for col in columns)
                if max(exp) > val:
                    continue
                price = h.costs[installed]
                if best is None or (val*best[1],price) < (den*best[0],best[2]):
                    winners.clear()
                    best = val,den,price
                if (val*best[1],price) == (den*best[0],best[2]):
                    common = gcd(*p)
                    key = tuple(x//common for x in p)
                    if key in seen:
                        continue
                    seen.add(key)
                    chances = tuple(Fraction(x,den) for x in p)
                    mask = sum(1<<j for j,c in enumerate(exp) if c == val)
                    winners.append((h.station_lists[installed],support,chances,mask))
    return best, winners


def pooled(h,tickets):
    counts = h.profiles(h.root)
    ordered = sorted(counts, key=lambda x:(x[0],h.station_lists[x[1]]))
    best, winners = distributions(h,ordered)
    value = None if best is None else (ratio(Fraction(best[0],best[1])),best[2])
    sizes = [counts[p] for p in ordered]
    spectrum = Counter()
    profile_mass = [Fraction(0)]*len(ordered)
    ways = 0
    def pick(stations,support,chances,idx):
        draw = []
        exp = [Fraction(0) for w in range(h.W)]
        for j,chance in reversed(list(zip(support,chances))):
            idx, rank = divmod(idx,sizes[j])
            p = ordered[j]
            tree,_,_ = h.choose_exact(h.root,{p:1},rank)
            item = h.draw(tree,p)
            item['chance'] = ratio(chance)
            draw.append(item)
            for w,x in enumerate(p[0]):
                exp[w] += chance*x
        return dict(stations=stations,exposure=list(map(ratio,exp)),draw=draw[::-1])
    picks = [None]*len(tickets)
    for stations,support,chances,mask in sorted(winners):
        count = prod(sizes[j] for j in support)
        spectrum[len(support),mask] += count
        for j,chance in zip(support,chances):
            profile_mass[j] += chance*(count//sizes[j])
        for k,ticket in enumerate(tickets):
            if ways <= ticket < ways+count:
                picks[k] = pick(stations,support,chances,ticket-ways)
        ways += count
    mass = dict.fromkeys(h.names,Fraction(0))
    for p,per_tree in zip(ordered,profile_mass):
        if per_tree:
            for k,c in h.roots_for(p).items():
                mass[h.names[k]] += per_tree*c
    return dict(value=value,ways=ways,spectrum=[[s,m,c] for (s,m),c in sorted(spectrum.items())],
                mass={key:ratio(r) for key,r in mass.items()},picks=picks)
