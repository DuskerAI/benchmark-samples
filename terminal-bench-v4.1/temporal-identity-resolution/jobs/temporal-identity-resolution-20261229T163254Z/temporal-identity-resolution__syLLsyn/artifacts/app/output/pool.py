"""Exact extreme distributions for the settlement procurement problem."""
from collections import Counter, defaultdict
from fractions import Fraction
from functools import cache
from itertools import combinations
from math import prod


def rational(v):
    return [v.numerator, v.denominator]


def vertices(losses, stations, game):
    """Enumerate positive bases of the epigraph LP.

    For a support of size k a vertex must have k independent tight exposure
    constraints, besides the probability sum. Conversely such a positive
    feasible solution is extreme. A winning face at fixed installation is
    a face of the epigraph, so this also finds its degenerate vertices.
    """
    w = game.w
    indices = range(len(losses))
    best = None
    winners = defaultdict(dict)

    @cache
    def determinant(rows, cols):
        # Rows compare a scenario to the first tight scenario. Share minors
        # across supports and expansions. Only determinants up to 4 by 4 occur.
        first, last = rows[0], rows[-1]
        if len(cols) == 1:
            v = losses[cols[0]]
            return v[last] - v[first]
        return sum((-1 if (j & 1) else 1) * (losses[c][last] - losses[c][first])
                   * determinant(rows[:-1], cols[:j] + cols[j+1:])
                   for j, c in enumerate(cols))

    for k in range(1, min(w, len(losses)) + 1):
        choices = tuple(combinations(range(w), k))
        for support in combinations(indices, k):
            installed = 0
            for i in support:
                installed |= stations[i]
            price = game.prices[installed]
            if price > game.budget:
                continue
            vectors = [losses[i] for i in support]
            if len(set(vectors)) != k:
                continue
            if best and any(min(col) * best[1] > best[0] for col in zip(*vectors)):
                continue
            minors = [support[:j] + support[j+1:] for j in range(k)]
            for rows in choices:
                if k == 1:
                    numerators = [1]
                else:
                    # Alternating signed minors span the nullspace. All
                    # coordinates must have the same strict sign.
                    first = determinant(rows, minors[0])
                    if not first:
                        continue
                    numerators = [abs(first)]
                    sign = -1 if first > 0 else 1
                    for cols in minors[1:]:
                        t = sign * determinant(rows, cols)
                        if t <= 0:
                            break
                        numerators.append(t)
                        sign = -sign
                    if len(numerators) != k:
                        continue
                denominator = sum(numerators)
                num = sum(p * v[rows[0]] for p, v in zip(numerators, vectors))
                if best is not None:
                    delta = num * best[1] - best[0] * denominator
                    if delta > 0 or (delta == 0 and price > best[2]):
                        continue
                scaled = tuple(sum(p * v[j] for p, v in zip(numerators, vectors))
                               for j in range(w))
                if max(scaled) != num:
                    continue
                if best is None or delta < 0 or price < best[2]:
                    best = (num, denominator, price)
                    winners.clear()
                probs = tuple(Fraction(p, denominator) for p in numerators)
                tight = sum(1 << j for j, v in enumerate(scaled) if v == num)
                exposure = tuple(Fraction(t, denominator) for t in scaled)
                winners[installed, support][probs] = (tight, exposure)
                if k == 1:
                    break
    determinant.cache_clear()
    return best, winners


def procurement(game, profiles, tickets):
    ordered = sorted(profiles, key=lambda p: (p[0], game.station_list(p[1])))
    losses = [p[0] for p in ordered]
    stations = [p[1] for p in ordered]
    counts = [profiles[p] for p in ordered]
    groups = [game.profile_group((game.start, p)) for p in ordered]
    best, winners = vertices(losses, stations, game)
    spectrum = Counter()
    ways = 0
    mass = dict.fromkeys(game.names, Fraction())
    picks = [None] * len(tickets)
    total_chance = defaultdict(Fraction)
    for installed, support in sorted(winners, key=lambda k: (game.station_list(k[0]), k[1])):
        block = prod(counts[i] for i in support)
        for probs, (tight, exposure) in sorted(winners[installed, support].items()):
            spectrum[len(support), tight] += block
            for i, p in zip(support, probs):
                total_chance[i] += p * (block // counts[i])
            for j, rank in enumerate(tickets):
                if ways <= rank < ways + block:
                    rem, stride = rank - ways, block
                    draw = []
                    for i, p in zip(support, probs):
                        stride //= counts[i]
                        k, rem = divmod(rem, stride)
                        entry = game.pick([groups[i]], k)
                        entry['chance'] = rational(p)
                        draw.append(entry)
                    picks[j] = dict(stations=game.station_list(installed),
                                    exposure=list(map(rational, exposure)), draw=draw)
            ways += block
    for i, weight in total_chance.items():
        for name, n in game.roots([groups[i]]).items():
            mass[name] += n * weight
    value = [rational(Fraction(best[0], best[1])), best[2]] if best else None
    return dict(value=value, ways=ways, picks=picks,
                spectrum=[[k, m, n] for (k, m), n in sorted(spectrum.items())],
                mass={name: rational(p) for name, p in mass.items()})
