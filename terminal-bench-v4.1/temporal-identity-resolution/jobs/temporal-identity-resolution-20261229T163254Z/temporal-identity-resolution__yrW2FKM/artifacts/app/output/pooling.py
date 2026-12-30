"""Enumerate extreme minimum-risk distributions using integer minors."""
from collections import defaultdict, Counter
from fractions import Fraction
from functools import cache
from itertools import combinations
from math import prod


def rational(x):
    return x.numerator,x.denominator


def extremes(h, profiles):
    # Treat the common upper bound as an extra LP variable. At an optimal
    # vertex with k positive coordinates, normalization and k independent
    # binding scenario constraints determine the probabilities and bound.
    # Positive splits across identical loss vectors cannot be vertices.
    W = h.W
    losses = [p[0] for p in profiles]
    indexes = range(len(profiles))
    winners = {}
    best = None
    for k in range(1,min(len(profiles),W)+1):
        bases = list(combinations(range(W),k))

        @cache
        def minor(columns,rows):
            # Rows correspond to differences relative to the first world.
            if not columns:
                return 1
            if len(columns)==1:
                v = losses[columns[0]]
                return v[rows[1]]-v[rows[0]]
            x = 0
            for i,c in enumerate(columns):
                v = losses[c]
                term = (v[rows[-1]]-v[rows[0]]) * minor(columns[:i]+columns[i+1:],rows[:-1])
                x += -term if i%2 else term
            return x

        for support in combinations(indexes,k):
            mask = 0
            previous = None
            for i in support:
                if losses[i]==previous:
                    break
                previous = losses[i]
                mask |= profiles[i][1]
            else:
                price = h.prices[mask]
                if price>h.budget:
                    continue
                sub = [support[:i]+support[i+1:] for i in range(k)]
                vals = [losses[i] for i in support]
                for basis in bases:
                    nums = []
                    for i,cols in enumerate(sub):
                        coef = minor(cols,basis)
                        if i%2:
                            coef = -coef
                        if not coef or (nums and (coef>0)!=(nums[0]>0)):
                            break
                        nums.append(coef)
                    else:
                        if nums[0]<0:
                            nums = [-x for x in nums]
                        denom = sum(nums)
                        num = sum(x*v[basis[0]] for x,v in zip(nums,vals))
                        if best:
                            diff = num*best[1]-best[0]*denom
                            if diff>0 or (diff==0 and price>best[2]):
                                continue
                        exposures = tuple(sum(x*v[w] for x,v in zip(nums,vals)) for w in range(W))
                        if max(exposures)>num:
                            continue
                        if not best or diff<0 or price<best[2]:
                            winners.clear()
                            best = num,denom,price
                        # A degenerate vertex may have more than k equalities.
                        # Use its actual probabilities as part of the key.
                        probs = tuple(Fraction(x,denom) for x in nums)
                        key = tuple(h.station_list(mask)),support,probs
                        tight = sum(1<<w for w,y in enumerate(exposures) if y==num)
                        winners[key] = tight,tuple(Fraction(y,denom) for y in exposures)
        minor.cache_clear()
    if not best:
        return None,winners
    return (rational(Fraction(best[0],best[1])),best[2]),winners


def pooled(h,request,totals,blocks,pick):
    profiles = sorted(totals,key=lambda p:(p[0],h.station_list(p[1])))
    value,points = extremes(h,profiles)
    mass = {name:Fraction() for name in h.ids}
    ways = 0
    spectrum = Counter()
    tickets = request['tickets']
    picks = [None]*len(tickets)
    root_weights = defaultdict(Fraction)
    for key,(tight,exposure) in sorted(points.items()):
        installed,support,probs = key
        counts = [totals[profiles[i]] for i in support]
        size = prod(counts)
        spectrum[len(support),tight] += size
        for i,prob,n in zip(support,probs,counts):
            root_weights[i] += prob*(size//n)
        for j,rank in enumerate(tickets):
            if not ways<=rank<ways+size:
                continue
            rank -= ways
            draw = []
            stride = size
            for i,prob,n in zip(support,probs,counts):
                stride //= n
                ordinal,rank = divmod(rank,stride)
                tree = pick({profiles[i]:1},ordinal)
                draw.append(dict(**tree,chance=rational(prob)))
            picks[j] = dict(stations=installed,exposure=list(map(rational,exposure)),draw=draw)
        ways += size
    for i,f in root_weights.items():
        for j,opts in blocks.items():
            mass[h.ids[j]] += f*opts.get(profiles[i],0)
    return dict(value=value,ways=ways,spectrum=[[k,m,c] for (k,m),c in sorted(spectrum.items())],
                mass={a:rational(x) for a,x in mass.items()},picks=picks)
