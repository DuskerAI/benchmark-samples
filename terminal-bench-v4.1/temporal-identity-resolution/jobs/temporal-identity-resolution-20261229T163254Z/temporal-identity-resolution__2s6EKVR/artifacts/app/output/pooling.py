"""Enumerate extreme optimal probability distributions with exact arithmetic."""
from collections import Counter, defaultdict
from fractions import Fraction
from functools import cache
from itertools import combinations
from math import gcd, prod


def rational(x):
    return x.numerator, x.denominator


def optima(r, profiles):
    # At an extreme optimum with k positive coordinates, the simplex row
    # and k tight scenario equations are independent in (p, value). Otherwise
    # a small displacement in both directions is possible, either decreasing
    # the value or disproving extremality. Hence k <= number of scenarios.
    W = r.W
    n = len(profiles)
    masks = [p[1] for p in profiles]
    losses = [p[0] for p in profiles]
    best = None
    places = {}
    for k in range(1, min(n, W)+1):
        for tight in combinations(range(W), k):
            base = tight[0]
            other = [w for w in range(W) if w not in tight]
            diffs = [tuple(v[w]-v[base] for w in tight[1:]) for v in losses]
            # Signed maximal minors give the null vector for the equalities
            # of tight exposures. Subdeterminants recur in many supports.
            @cache
            def det(js):
                if not js:
                    return 1
                if len(js) == 1:
                    return diffs[js[0]][0]
                if len(js) == 2:
                    x, y = (diffs[j] for j in js)
                    return x[0]*y[1]-x[1]*y[0]
                h = len(js)-1
                return sum((-1 if (i+h)&1 else 1)*diffs[j][h]*det(js[:i]+js[i+1:])
                           for i, j in enumerate(js))
            for support in combinations(range(n), k):
                union = 0
                for j in support:
                    union |= masks[j]
                price = r.price[union]
                if price > r.budget:
                    continue
                if k > 1 and any(losses[x] == losses[y] for x, y in zip(support, support[1:])):
                    continue
                nums = []
                for i in range(k):
                    v = det(support[:i]+support[i+1:])
                    if i&1:
                        v = -v
                    if not v or (nums and (v > 0) != (nums[0] > 0)):
                        break
                    nums.append(v)
                if len(nums) != k:
                    continue
                if nums[0] < 0:
                    nums = [-x for x in nums]
                den = sum(nums)
                high = sum(v*losses[j][base] for v, j in zip(nums, support))
                if best is not None:
                    diff = high*best[1]-best[0]*den
                    if diff > 0 or (diff == 0 and price > best[2]):
                        continue
                if any(sum(v*losses[j][w] for v, j in zip(nums, support)) > high for w in other):
                    continue
                if best is None or diff < 0 or price < best[2]:
                    best = high, den, price
                    places.clear()
                scale = gcd(*nums)
                key = support, tuple(v//scale for v in nums)
                places[key] = union
            det.cache_clear()
    return best, places


def pooled(r, tickets):
    # The sorted array index is also the lexicographic rank of a profile.
    order = sorted(range(len(r.profiles)), key=lambda j:(
        r.unpack(r.profiles[j][0]), r.installation(r.profiles[j][1])))
    profiles = [(r.unpack(r.profiles[j][0]), r.profiles[j][1]) for j in order]
    best, places = optima(r, profiles)
    if best is None:
        return dict(value=None, ways=0, spectrum=[], mass={x:[0, 1] for x in r.names},
                    picks=[None]*len(tickets))
    high, den, price = best
    value = Fraction(high, den)
    @cache
    def roots(j):
        return r.root_counts(r.inverse[order[j]])
    @cache
    def count(j):
        return sum(roots(j).values())
    spectrum = Counter()
    coeff = defaultdict(Fraction)
    ways = 0
    outcomes = []
    for (support, nums), union in places.items():
        n = prod(count(j) for j in support)
        d = sum(nums)
        exposure = tuple(sum(v*profiles[j][0][w] for v, j in zip(nums, support)) for w in range(r.W))
        mask = sum(1<<w for w, x in enumerate(exposure) if x*den == high*d)
        for v, j in zip(nums, support):
            coeff[j] += Fraction(v*(n//count(j)), d)
        ways += n
        spectrum[len(support), mask] += n
        if tickets:
            outcomes.append((r.installation(union), support, tuple(Fraction(v, d) for v in nums), n, exposure, d))
    mass = dict.fromkeys(r.names, Fraction())
    for j, k in coeff.items():
        for act, t in roots(j).items():
            mass[act] += k*t
    outcomes.sort()
    @cache
    def pick(index):
        if index >= ways:
            return None
        for stations, support, prob, n, exposure, d in outcomes:
            if index >= n:
                index -= n
                continue
            draw = []
            for j, p in zip(support, prob):
                n //= count(j)
                rank, index = divmod(index, n)
                item = r.pick(r.inverse[order[j]], rank)
                item["chance"] = rational(p)
                draw.append(item)
            return dict(stations=stations, exposure=[rational(Fraction(x, d)) for x in exposure], draw=draw)
    return dict(value=[rational(value), price], ways=ways,
                spectrum=[[s, m, n] for (s, m), n in sorted(spectrum.items())],
                mass={k:rational(x) for k, x in mass.items()}, picks=[pick(k) for k in tickets])
