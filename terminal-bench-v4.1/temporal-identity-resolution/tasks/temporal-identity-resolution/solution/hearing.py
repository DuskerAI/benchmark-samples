"""Optimize summaries first, then count and unrank trees under the winning caps."""
from functools import cache

from ledger import compile_views


def _scenario(request, future):
    """Memoize each office's regret transfer on just the claims below it."""
    order = compile_views(request, [(request['log'] + future['log'], future['through'])])
    cap = future['slack'] + 1

    def build(node):
        view = node.views[0]
        local = sum(1 << i for i in node.public)
        children = [build(c) for c in node.children]

        @cache
        def project(mask, bits):
            costs = [f(mask & m, bits & m) for m, f in children]
            return view.project(mask & local, bits, costs, cap)

        return local + sum(m for m, _ in children), project

    return build(order[-1])[1]


def decision_space(request):
    h = request['hearing']
    futures = request['futures']
    worlds = range(len(futures))
    initial = tuple(enumerate(h['errors']))
    questions = {q['id']: 1 << i for i, q in enumerate(request['public'])}
    stations = {s: 1 << i for i, s in enumerate(sorted(h['stations']))}

    @cache
    def price(mask):
        return sum(h['stations'][s] for s, bit in stations.items() if mask & bit)

    def encode(claims):
        return (sum(questions[q] for q in claims),
                sum(questions[q] for q, bit in claims.items() if bit))

    def combine(a, b):
        if not (a[0] & b[0] & (a[1] ^ b[1])):
            return a[0] | b[0], a[1] | b[1]

    @cache
    def scenario(w):
        return _scenario(request, futures[w])

    @cache
    def check(claims):
        costs = tuple(scenario(w)(*claims)[0] if claims[0] else 0 for w in worlds)
        return tuple(costs[w] <= futures[w]['slack'] for w in worlds), costs

    # Interchangeable probes share a search state. Use the first k bits of
    # their group for k probes spent; only unranking needs their actual names.
    groups = {}
    for p in h['probes']:
        key = (stations[p['station']], p['fee'], encode(p['claims']), tuple(map(tuple, p['reads'])))
        groups.setdefault(key, []).append(p['id'])
    probes = []
    offset = 0
    for key, names in groups.items():
        probes.append((((1 << len(names)) - 1) << offset, names, *key))
        offset += len(names)
    settlements = [(s['id'], encode(s['claims']), s['losses']) for s in h['settlements']]

    # The multiset of path probes fixes all promises, fees and installations.
    # Scenario reachability still depends on the reads, not just the probes.
    @cache
    def path(used):
        installed = fees = 0
        claims = (0, 0)
        for group, _, station, fee, promise, _ in probes:
            if taken := group & used:
                installed |= station
                fees += taken.bit_count() * fee
                claims = combine(claims, promise)
                if claims is None:
                    return None
        if price(installed) <= h['budget']:
            return installed, fees, claims, check(claims)[0]

    @cache
    def actions(used):
        installed, fees, claims, _ = path(used)
        stops, tests = [], []
        for name, promise, losses in settlements:
            merged = combine(claims, promise)
            if merged is not None:
                valid, excess = check(merged)
                values = tuple(fees + losses[w] + excess[w] for w in worlds)
                stops.append((name, valid, values))
        if used.bit_count() < h['depth']:
            for group, names, station, _, _, reads in probes:
                if remaining := group & ~used:
                    nxt = used | (remaining & -remaining)
                    info = path(nxt)
                    if info is not None:
                        tests.append((names, remaining.bit_count(), station, nxt, info[3], reads))
        # Each world must eventually reach some settlement. More promises
        # cannot make a settlement admissible or reduce its joint excess.
        floor = tuple(min((v[w] for _, ok, v in stops if ok[w]), default=None)
                      for w in worlds)
        return installed, stops, tests, floor

    def child(active, reads, bit):
        return tuple((w, e - reads[w][bit]) for w, e in active if e >= reads[w][bit])

    return initial, stations, price, actions, child


def evaluate(request):
    h = request['hearing']
    weights = h['weights']
    worlds = range(len(weights))
    initial, stations, price, actions, child = decision_space(request)

    # For optimization ONLY, a smaller station set and componentwise smaller
    # losses suffice in any context. Path fees and stations are already included;
    # inactive coordinates are zero so joining siblings is componentwise max.
    best = None
    winners = set()

    @cache
    def frontier(used, active):
        installed, stops, tests, floor = actions(used)
        live = tuple(w for w, _ in active)
        if any(floor[w] is None or (best and floor[w] > best[0]) for w in live):
            return ()
        pool = []

        def offer(mask, values):
            nonlocal best
            worst = max(values)
            if best is not None and worst > best[0]:
                return
            if not used:
                score = (worst, sum(weights[w] * values[w] for w in worlds), price(mask))
                if best is None or score < best:
                    best = score
                    winners.clear()
                if score == best:
                    winners.add((mask, values))
                return
            for m, v in pool:
                if m & mask == m and all(v[w] <= values[w] for w in live):
                    return
            pool[:] = [(m, v) for m, v in pool
                       if mask & m != mask or any(values[w] > v[w] for w in live)]
            pool.append((mask, values))

        for _, valid, losses in stops:
            if all(valid[w] for w in live):
                offer(installed, tuple(losses[w] if w in live else 0 for w in worlds))
                if all(losses[w] == floor[w] for w in live):
                    return pool
        for _, _, _, nxt, valid, reads in tests:
            if not all(valid[w] for w in live):
                continue
            # A common free return leaves the same possibilities. Omitting the
            # probe and taking that child can only weaken promises and save fees.
            if any(all(reads[w][bit] == 0 for w in live) for bit in (0, 1)):
                continue
            left = frontier(nxt, child(active, reads, 0))
            if not left:
                continue
            right = frontier(nxt, child(active, reads, 1))
            for m, v in left:
                for n, u in right:
                    if price(m | n) <= h['budget']:
                        offer(m | n, tuple(map(max, v, u)))
        return pool

    frontier(0, initial)
    frontier.cache_clear()

    # Every policy below a winning cap (allowed stations, per-world losses)
    # attains it exactly at the root, by positivity of stakes and station costs.
    # These root classes are disjoint. Within a subtree they may overlap, and
    # even dominated or uninformative continuations must now be counted.
    def blocks(used, active, cap):
        allowed, limits = cap
        _, stops, tests, floor = actions(used)
        if any(floor[w] is None or floor[w] > limits[w] for w, _ in active):
            return
        for name, valid, losses in stops:
            if all(valid[w] and losses[w] <= limits[w] for w, _ in active):
                yield (name,), 1, None, 1, 1
        for names, multiplicity, station, nxt, valid, reads in tests:
            if not allowed & station or not all(valid[w] for w, _ in active):
                continue
            left = child(active, reads, 0)
            a = count(nxt, left, cap)
            if a:
                right = child(active, reads, 1)
                b = count(nxt, right, cap)
                if b:
                    yield names, multiplicity, (nxt, left, right), a, b

    @cache
    def count(used, active, cap):
        if not active:
            return 1  # the unique null child
        return sum(k * a * b for _, k, _, a, b in blocks(used, active, cap))

    def pick(used, active, seen, scales, rank):
        """Each tree occupies sum(scales[cap]) slots over caps it satisfies."""
        if not active:
            return None, scales.keys(), rank
        choices = {}
        for cap in scales:
            for names, _, split, a, b in blocks(used, active, cap):
                for name in names:
                    if name not in seen:
                        choices.setdefault(name, (split, {}))[1][cap] = a, b
        for name in sorted(choices):
            split, sizes = choices[name]
            span = sum(scales[c] * a * b for c, (a, b) in sizes.items())
            if rank >= span:
                rank -= span
                continue
            if split is None:
                return [name], sizes.keys(), rank
            nxt, left, right = split
            # For each 0-tree the entire ordered list of compatible 1-trees
            # follows; a cap need not occupy a contiguous range of ranks.
            seen = seen | {name}
            ahead = {c: scales[c] * b for c, (_, b) in sizes.items()}
            zero, matching, rank = pick(nxt, left, seen, ahead, rank)
            behind = {c: scales[c] for c in matching}
            one, matching, rank = pick(nxt, right, seen, behind, rank)
            return [name, zero, one], matching, rank

    roots = {a['id']: 0 for key in ('probes', 'settlements') for a in h[key]}
    risk = [{} for _ in worlds]
    ways = 0
    for cap in winners:
        total = 0
        for names, k, _, a, b in blocks(0, initial, cap):
            total += k * a * b
            for name in names:
                roots[name] += a * b
        ways += total
        for bins, loss in zip(risk, cap[1]):
            bins[loss] = bins.get(loss, 0) + total

    @cache
    def ticket(rank):
        if rank < ways:
            tree, matches, _ = pick(0, initial, set(), dict.fromkeys(winners, 1), rank)
            (mask, losses), = matches
            return dict(tree=tree, losses=list(losses),
                        stations=[s for s, bit in stations.items() if mask & bit])

    return dict(score=list(best) if best else None, ways=ways, roots=roots,
                risk=[[[x, bins[x]] for x in sorted(bins)] for bins in risk],
                picks=[ticket(rank) for rank in h['tickets']])
