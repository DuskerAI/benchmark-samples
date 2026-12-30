"""Reciprocal nominations on symbolic pools of old and new publications."""
from collections import defaultdict
from diagrams import DD, combination_ranks


def eligible(g, old, new, d, spec, dest=None):
    """Build the affordable price relation. An open bundle only needs a bit
    until its last question. Closed bundles are represented by total cost.
    """
    n, limit = d.n, spec['limit']
    pair = DD(2 * n) if dest is None else dest
    var = {q: d.var[i] for q, i in d.qidx.items()}
    fixed = {var[q] for q in spec['fixed']}
    price = defaultdict(int)
    for fee, ids in spec['charges']:
        price[frozenset(var[q] for q in ids) - fixed] += fee
    bundles = [0] * n
    prices = []
    for members, fee in price.items():
        if fee > limit:
            fixed.update(members)
        elif members:
            for i in members:
                bundles[i] |= 1 << len(prices)
            prices.append(fee)
    for i, mask in enumerate(bundles):
        if mask and sum(w for j, w in enumerate(prices) if mask >> j & 1) > limit:
            fixed.add(i)
    for i in fixed:
        bundles[i] = 0
    future = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        future[i] = future[i + 1] | bundles[i]
    cost = {0: 0}

    def added(mask):
        if mask not in cost:
            flag = mask & -mask
            cost[mask] = prices[flag.bit_length() - 1] + added(mask - flag)
        return cost[mask]

    memo = [{} for _ in range(n)]

    def visit(i, a, b, used, paid):
        if not a or not b or paid > limit:
            return 0
        if i == n:
            return pair.leaf(paid + 1)
        key = a, b, used, paid
        table = memo[i]
        if key not in table:
            x, y = g.split(a, i)
            r, s = g.split(b, i)
            remaining = used & future[i + 1]
            ll = visit(i + 1, x, r, remaining, paid)
            hh = visit(i + 1, y, s, remaining, paid)
            lh = hl = 0
            if i not in fixed:
                delta = added(bundles[i] & ~used)
                triggered = (used | bundles[i]) & future[i + 1]
                lh = visit(i + 1, x, s, triggered, paid + delta)
                hl = visit(i + 1, y, r, triggered, paid + delta)
            j = 2 * i
            table[key] = pair.node(j, pair.node(j + 1, ll, lh), pair.node(j + 1, hl, hh))
        return table[key]

    root = visit(0, old, new, 0, 0)
    memo.clear()
    return pair, root


def projected(g, pairs, single, remove):
    any_match = g.operator(max, symmetric=True, identity=0, idempotent=True)
    projection = g.project(g.truth(pairs), remove, any_match)
    any_match.clear()
    return single.copy(g, projection, range_map(g.n))


def range_map(n):
    return [i // 2 for i in range(n)]


def candidates(single, old, new, d, spec):
    """When many bundles overlap, search price bands in ascending order.

    A pair of endpoints that already made cheaper nominations cannot affect
    this round. Keep an edge if at least one endpoint still needs its price,
    including all nominations to partners that will not reciprocate.
    """
    g = DD(2 * d.n)
    even = set(range(0, g.n, 2))
    odd = set(range(1, g.n, 2))
    fixed = {d.var[d.qidx[q]] for q in spec['fixed']}
    total = [0] * d.n
    limit = spec['limit']
    possible = 1
    for price, ids in spec['charges']:
        if price <= limit:
            possible |= possible << price
        for q in set(ids):
            j = d.var[d.qidx[q]]
            total[j] += price
            if total[j] > limit:
                fixed.add(j)
    if fixed:
        remove = set(range(d.n)) - fixed
        exist = single.operator(max, identity=0, symmetric=True, idempotent=True)
        a = single.project(old, remove, exist)
        b = single.project(new, remove, exist)
        exist.clear()
        old = single.both(old, b)
        new = single.both(new, a)
    if not old or not new:
        return g, 0
    relation = 0
    old_need, new_need = old, new
    union = g.operator(max, symmetric=True, identity=0, idempotent=True)
    for p in range(limit + 1):
        if not possible >> p & 1:
            continue
        data = dict(spec, limit=p)
        if old_need:
            _, left = eligible(single, old_need, new, d, data, g)
        else:
            left = 0
        if old_need == old or not new_need:
            edges = left
        else:
            _, right = eligible(single, old, new_need, d, data, g)
            edges = union(left, right)
        if not edges:
            continue
        relation = union(relation, edges)
        if p == limit:
            break
        if old_need:
            old_need = single.minus(old_need, projected(g, edges, single, odd))
        if new_need:
            new_need = single.minus(new_need, projected(g, edges, single, even))
        if not (old_need or new_need):
            break
    union.clear()
    return g, relation


def incremental(d, spec):
    if spec['limit'] <= 1:
        return False
    # Estimate how many bills the direct traversal would need to remember.
    active = [0] * (d.n + 1)
    for price, ids in spec['charges']:
        if not ids or price > spec['limit']:
            continue
        v = [d.var[d.qidx[q]] for q in ids]
        active[min(v)] += 1
        active[max(v)] -= 1
    live = 0
    for z in active:
        live += z
        if live > 6:
            return True
    return False


def cheaper(x, y):
    # The sign records a tie, the magnitude is price plus one.
    if abs(x) == abs(y):
        return -abs(x)
    return x if abs(x) < abs(y) else y


def nominate(g, root, remove):
    op = g.operator(cheaper, identity=0, symmetric=True)
    out = g.project(root, remove, op, lambda x, k: -abs(x))
    op.clear()
    return out


def match(x, y):
    if abs(x) != abs(y):
        return 0
    return x if y > 0 else -abs(x)


def flip_counts(g, root):
    """Accumulate change counts one adjacent old/new bit pair at a time."""
    n = g.n // 2
    _, mass = g.weights(root)
    prefix = {root: 1}
    flips = []
    for i in range(n):
        next_prefix = defaultdict(int)
        diff = 0
        for u, paths in prefix.items():
            for x, v in enumerate(g.split(u, 2 * i)):
                for y, t in enumerate(g.split(v, 2 * i + 1)):
                    if not t:
                        continue
                    next_prefix[t] += paths
                    if x != y:
                        diff += paths * ((mass[t] if t > 0 else 1) << (g.top(t) - 2 * i - 2))
        prefix = next_prefix
        flips.append(diff)
    return flips


def common_neighbors(g, links):
    """Symbolic row inner products. The output variables represent two old
    statements, and each leaf counts new statements linked to both.
    """
    h = DD(g.n)
    plus = h.operator(lambda a, b: a + b, symmetric=True, identity=0)
    memo = {}

    def visit(a, b, i):
        if not a or not b:
            return 0
        if i == g.n:
            return -1
        key = a, b, i
        if key in memo:
            return memo[key]
        children = []
        for x in g.split(a, i):
            l, r = g.split(x, i + 1)
            cases = []
            for y in g.split(b, i):
                u, v = g.split(y, i + 1)
                cases.append(plus(visit(l, u, i + 2), visit(r, v, i + 2)))
            children.append(h.node(i + 1, *cases))
        z = memo[key] = h.node(i, *children)
        return z

    root = visit(links, links, 0)
    memo.clear()
    plus.clear()
    return h, h.map(root, lambda c: c * (c - 1) // 2)


def ordered(h, root, order):
    """Retain only a < b, with priority determined by external bit order."""
    n = len(order)
    last = [n] * (n + 1)
    for i in reversed(range(n)):
        last[i] = min(last[i + 1], order[i])
    memo = {}

    def visit(u, i, first, smaller):
        if not u:
            return 0
        if first <= last[i]:
            return u if smaller else 0
        key = (u, i, first, smaller)
        if key in memo:
            return memo[key]
        row = []
        for x, v in enumerate(h.split(u, 2 * i)):
            cases = []
            for y, t in enumerate(h.split(v, 2 * i + 1)):
                if x != y and order[i] < first:
                    cases.append(visit(t, i + 1, order[i], x < y))
                else:
                    cases.append(visit(t, i + 1, first, smaller))
            row.append(h.node(2 * i + 1, *cases))
        z = memo[key] = h.node(2 * i, *row)
        return z

    result = visit(root, 0, n, False)
    memo.clear()
    return result


def migration(d, single, old, new, spec):
    if not spec['tickets']:
        return []
    by_price = incremental(d, spec)
    if not by_price:
        g, relation = eligible(single, old, new, d, spec)
    pools = [single.count(old), single.count(new)]
    even = [2 * d.var[j] for j in range(d.n)]
    odd = [i + 1 for i in even]
    oldbits, newbits = set(even), set(odd)
    outer = even + odd
    rounds = []
    stable = False
    ranking = None
    size = 0
    rectangle_cache = {}
    for pair_index, rectangle_index in spec['tickets']:
        if not stable:
            if by_price:
                g, relation = candidates(single, old, new, d, spec)
            elif rounds:
                g, (relation,) = g.compact(relation)
            bands = defaultdict(lambda: [0, 0, 0, 0])
            result = relation
            for side, (keep, remove) in enumerate(((even, newbits), (odd, oldbits))):
                choices = nominate(g, relation, remove)
                for v, k in g.histogram(choices, keep).items():
                    if v:
                        bands[abs(v) - 1][side] += k
                result = g.combine(result, choices, match, zero=True)
            size = 0
            for v, k in g.histogram(result).items():
                if v:
                    bands[abs(v) - 1][2] += k
                    if v > 0:
                        size += k
                        bands[v - 1][3] += k
            links = g.truth(result)
            approved = g.map(result, lambda x: int(x > 0))
            diff = flip_counts(g, approved) if size else [0] * d.n
            forks = []
            for keep, remove in ((even, newbits), (odd, oldbits)):
                degree = g.project(links, remove)
                forks.append(sum(n * (n - 1) // 2 * k
                                 for n, k in g.histogram(degree, keep).items()))
            rectangles = 0
            h = ranking = None
            rectangle_cache.clear()
            if all(forks):
                h, weights = common_neighbors(g, links)
                # The diagonal counts all old forks, and the off-diagonal
                # counts each rectangle twice.
                rectangles = (h.count(weights) - forks[0]) // 2
            report = dict(pool=pools, bands=[[p] + bands[p] for p in sorted(bands)],
                          forks=forks, rectangles=rectangles,
                          flips=[diff[d.var[j]] for j in range(d.n)])
        pair = rect = None
        if pair_index < size:
            pos, _ = g.rank(approved, outer, pair_index)
            pair = [''.join(str(pos[i]) for i in group) for group in (even, odd)]
        if rectangle_index < rectangles:
            if rectangle_index in rectangle_cache:
                rect = rectangle_cache[rectangle_index]
            else:
                if ranking is None:
                    ranking = ordered(h, weights, d.order)
                pos, rest = h.rank(ranking, outer, rectangle_index)
                rect = [''.join(str(pos[i]) for i in group) for group in (even, odd)]
                ca = g.restrict(links, {i: pos[i] for i in even})
                cb = g.restrict(links, {i: pos[i + 1] for i in even})
                common = g.both(ca, cb)
                for k in combination_ranks(g.count(common, odd), rest):
                    member, _ = g.rank(common, odd, k)
                    rect.append(''.join(str(member[i]) for i in odd))
                rectangle_cache[rectangle_index] = rect
        rounds.append(dict(report, pair=pair, rectangle=rect))
        stable = not size
        if size and len(rounds) < len(spec['tickets']):
            if by_price:
                old = single.minus(old, projected(g, approved, single, newbits))
                new = single.minus(new, projected(g, approved, single, oldbits))
                single, (old, new) = single.compact(old, new)
            for remove in (() if by_price else (oldbits, newbits)):
                exists = g.operator(max, symmetric=True, identity=0, idempotent=True)
                gone = g.project(approved, remove, exists)
                exists.clear()
                relation = g.minus(relation, gone)
            pools = [x - size for x in pools]
    return rounds
