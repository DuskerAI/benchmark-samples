"""Exact extreme distributions for the settlement game."""
from fractions import Fraction
from collections import defaultdict
from itertools import combinations
from functools import cache
from math import gcd, prod


def pair(x):
    return [x.numerator, x.denominator]


def extreme(game, profiles):
    """Enumerate vertices of the probability simplex with an exposure bound t.

    At the minimum t, the whole optimal set for that installation is a face
    of the epigraph. A vertex with k positive coordinates thus needs k
    independent tight scenarios, besides normalization. Conversely an
    independent system with positive probabilities gives a vertex.
    """
    vectors = [v for _, v in profiles]
    masks = [m for m, _ in profiles]
    n, w = len(profiles), game.w
    best = None
    winners = {}
    for k in range(1, min(n, w)+1):
        for tight in combinations(range(w), k):
            base = tight[0]
            # Cache shared cofactors for supports differing by one profile.
            rows = [[v[j]-v[base] for v in vectors] for j in tight[1:]]
            @cache
            def minor(indices):
                if not indices:
                    return 1
                row = rows[len(indices)-1]
                ans = 0
                for a, col in enumerate(indices):
                    if row[col]:
                        term = row[col] * minor(indices[:a]+indices[a+1:])
                        ans += -term if a & 1 else term
                return ans

            for support in combinations(range(n), k):
                mask = 0
                prev = None
                for i in support:
                    if vectors[i] == prev:
                        break
                    prev = vectors[i]
                    mask |= masks[i]
                else:
                    price = game.price[mask]
                    if price > game.budget:
                        continue
                    # Alternating minors span the nullspace of the scenario
                    # differences when its dimension is exactly one.
                    coeff = []
                    for j in range(k):
                        z = minor(support[:j]+support[j+1:])
                        if j & 1:
                            z = -z
                        if not z or (j and (z > 0) != (coeff[0] > 0)):
                            break
                        coeff.append(z)
                    if len(coeff) != k:
                        continue
                    numer = tuple(abs(x) for x in coeff)
                    den = sum(numer)
                    t = sum(vectors[i][base]*x for i, x in zip(support, numer))
                    if best is not None:
                        delta = t*best[1] - best[0]*den
                        if delta > 0 or (delta == 0 and price > best[2]):
                            continue
                    values = tuple(sum(vectors[i][j]*x for i, x in zip(support, numer))
                                   for j in range(w))
                    if max(values) > t:
                        continue
                    if best is None or delta < 0 or price < best[2]:
                        best = t, den, price
                        winners.clear()
                    g = gcd(*numer)
                    # Several bases can describe exactly the same point.
                    key = game.names[mask], support, tuple(x//g for x in numer)
                    winners[key] = (values, den)
            minor.cache_clear()
    return best, winners


def pool(game, request):
    counts_by_profile = game.distribution(game.root)
    profiles = sorted(counts_by_profile, key=lambda p: (p[1], game.names[p[0]]))
    counts = [counts_by_profile[p] for p in profiles]
    best, winners = extreme(game, profiles)
    mass = {name: Fraction(0) for name in game.ids}
    ways = 0
    spectrum = defaultdict(int)
    contribution = [Fraction(0) for _ in profiles]
    # For each ordered support the probability tuple is the next sort key.
    def keyfun(item):
        station_names, support, numer = item
        den = sum(numer)
        return station_names, support, tuple(Fraction(x, den) for x in numer)

    tickets = sorted((k, j) for j, k in enumerate(request['tickets']))
    picks = [None]*len(tickets)
    pos = 0
    for key in sorted(winners, key=keyfun):
        names, support, numer = key
        exposure, den = winners[key]
        limit = max(exposure)
        tight = sum(1 << w for w, v in enumerate(exposure) if v == limit)
        size = prod(counts[i] for i in support)
        spectrum[len(support), tight] += size
        denom = sum(numer)
        for i, p in zip(support, numer):
            contribution[i] += Fraction((size//counts[i])*p, denom)
        while pos < len(tickets) and tickets[pos][0] < ways+size:
            k, j = tickets[pos]
            pos += 1
            rank, block = k-ways, size
            draw = []
            for i, p in zip(support, numer):
                block //= counts[i]
                index, rank = divmod(rank, block)
                profile = profiles[i]
                tree, _, _ = game.exact_rank(game.root, {profile: 1}, index)
                entry = game.describe(tree, profile)
                entry['chance'] = pair(Fraction(p, denom))
                draw.append(entry)
            picks[j] = dict(stations=names, exposure=[pair(Fraction(x, den)) for x in exposure],
                            draw=draw)
        ways += size
    roots = game.pooled_root_counts()
    for p, weight in zip(profiles, contribution):
        for name, freq in roots[p].items():
            mass[name] += weight*freq
    value = [pair(Fraction(best[0], best[1])), best[2]] if best else None
    return dict(value=value, ways=ways, spectrum=[[*k, v] for k, v in sorted(spectrum.items())],
                mass={a: pair(x) for a, x in mass.items()}, picks=picks)
