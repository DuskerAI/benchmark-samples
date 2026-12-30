"""Extreme minmax lotteries of adaptive hearings under a common installation."""
from collections import Counter, defaultdict
from fractions import Fraction
from functools import cache
from itertools import combinations
from math import prod

from hearing import decision_space


def catalog(request):
    """Disjoint tree grammar. Do not pare down to deterministic winners."""
    initial, stations, price, actions, child = decision_space(request)
    budget = request['hearing']['budget']
    worlds = range(len(initial))
    absent = (0, (0,)*len(initial))

    def combine(a, b):
        return a[0] | b[0], tuple(map(max, a[1], b[1]))

    def transitions(used, active):
        installed, stops, tests, _ = actions(used)
        live = {w for w, _ in active}
        for name, valid, values in stops:
            if all(valid[w] for w in live):
                target = installed, tuple(values[w] if w in live else 0 for w in worlds)
                yield (name,), 1, target, None, 1, None, None
        for names, n, _, more, valid, reads in tests:
            if not all(valid[w] for w in live):
                continue
            left = more, child(active, reads, 0)
            right = more, child(active, reads, 1)
            for a, size in counts(*left).items():
                for b, other in counts(*right).items():
                    if price(a[0] | b[0]) <= budget:
                        yield names, n, combine(a, b), (left, right), size*other, a, b

    @cache
    def counts(used, active):
        if not active:
            return {absent: 1}
        out = Counter()
        for _, n, target, _, size, _, _ in transitions(used, active):
            out[target] += n * size
        return out

    def select(state, seen, weights, rank):
        # List each subtree as many times as there are possible completions
        # to its right. The residual rank selects the remaining sibling(s).
        if not state[1]:
            return None, absent, rank
        spans = Counter()
        rules = defaultdict(list)
        for names, _, target, children, size, a, b in transitions(*state):
            if target not in weights:
                continue
            for name in names:
                if name not in seen:
                    spans[name] += size * weights[target]
                    rules[name].append((target, children, a, b))
        for name in sorted(spans):
            if rank < spans[name]:
                break
            rank -= spans[name]
        target, children = rules[name][0][:2]
        if children is None:
            return [name], target, rank
        left, right = children
        earlier = Counter()
        for target, _, a, b in rules[name]:
            earlier[a] += counts(*right)[b] * weights[target]
        seen = seen | {name}
        zero, actual, rank = select(left, seen, earlier, rank)
        later = {b:weights[t] for t, _, a, b in rules[name] if a == actual}
        one, other, rank = select(right, seen, later, rank)
        return [name, zero, one], combine(actual, other), rank

    def ids(mask):
        return tuple(s for s, bit in stations.items() if mask & bit)

    sources, roots = {}, defaultdict(Counter)
    for names, _, target, _, size, _, _ in transitions(0, initial):
        profile = target[1], ids(target[0])
        sources[profile] = target
        for name in names:
            roots[profile][name] += size

    def pick(profile, rank):
        return select((0, initial), set(), {sources[profile]:1}, rank)[0]

    return roots, pick


def determinant(rows):
    # The cofactor systems have order at most four.
    if not rows:
        return 1
    return sum((-1)**i * x * determinant([r[:i]+r[i+1:] for r in rows[1:]])
               for i, x in enumerate(rows[0]) if x)


def winning(sites, profiles, budget, worlds):
    # With k positive trees, the sum constraint and k independent tight
    # world constraints fix their probabilities and the exposure ceiling.
    # Otherwise the point lies on a segment, not a vertex of the optimal face.
    best = None
    vertices = {}
    for k in range(1, min(worlds, len(profiles))+1):
        for support in combinations(sorted(profiles), k):
            if len({p[0] for p in support}) != k:
                continue
            install = tuple(sorted(set().union(*(p[1] for p in support))))
            price = sum(sites[s] for s in install)
            if price > budget:
                continue
            matrix = list(zip(*(v for v, _ in support)))
            for first, *more in combinations(range(worlds), k):
                rows = [[a-b for a,b in zip(matrix[w], matrix[first])] for w in more]
                # Alternating maximal minors span the kernel of the equalities.
                nums = [(-1)**j * determinant([r[:j]+r[j+1:] for r in rows]) for j in range(k)]
                if nums[0] < 0:
                    nums = [-n for n in nums]
                if min(nums) <= 0:
                    continue
                den = sum(nums)
                losses = [sum(c*n for c,n in zip(row,nums)) for row in matrix]
                if losses[first] != max(losses):
                    continue
                score = Fraction(losses[first], den), price
                if best is None or score < best:
                    best = score
                    vertices.clear()
                if score == best:
                    # Different bases of tight scenarios can name the same point.
                    chances = tuple(Fraction(n,den) for n in nums)
                    vertices[install, support, chances] = [Fraction(x,den) for x in losses]
    return best, vertices


def ratio(x):
    return [x.numerator, x.denominator]


def evaluate(request):
    h = request['hearing']
    roots, pick = catalog(request)
    counts = {p:n.total() for p,n in roots.items()}
    best, vertices = winning(h['stations'], counts, h['budget'], len(request['futures']))
    mass = {x['id']:Fraction(0) for k in ('probes','settlements') for x in h[k]}
    spectrum = Counter()
    blocks = []
    ways = 0
    for key, exposure in sorted(vertices.items()):
        _, support, probs = key
        size = prod(counts[p] for p in support)
        tight = sum(1 << i for i,x in enumerate(exposure) if x == best[0])
        spectrum[len(support),tight] += size
        ways += size
        for p, probability in zip(support, probs):
            scale = probability * (size // counts[p])
            for name, n in roots[p].items():
                mass[name] += scale*n
        blocks.append((key, size, exposure))

    def select(ticket):
        for (install, support, probs), size, exposure in blocks:
            if ticket >= size:
                ticket -= size
                continue
            draw = []
            for p, probability in zip(support, probs):
                size //= counts[p]
                rank, ticket = divmod(ticket, size)
                draw.append(dict(tree=pick(p,rank),losses=list(p[0]),stations=list(p[1]),chance=ratio(probability)))
            return dict(stations=list(install),exposure=list(map(ratio,exposure)),draw=draw)

    return dict(value=[ratio(best[0]), best[1]] if best else None,ways=ways,
                spectrum=[[k,m,c] for (k,m),c in sorted(spectrum.items())],
                mass={x:ratio(y) for x,y in mass.items()},picks=list(map(select,request['pool']['tickets'])))
