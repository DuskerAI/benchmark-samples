"""South Quay assessment, preference claims and treasury account."""
import json
import math
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from functools import lru_cache

import numpy as np

LABELS = "KR-"
# Total changes cannot exceed the sum of the old and new capacities (192).
BASE = 256
# With at most 60 lines of 100 units and the maximum FX and prices,
# the combined score is below 3.1e18. Adding it to INF fits in int64.
INF = 4_000_000_000_000_000_000


def rounded(num, den):
    """Round an exact ratio, resolving a tie toward the even integer."""
    whole, rem = divmod(num, den)
    return whole + int(2 * rem > den or (2 * rem == den and whole % 2))


def authority(notices, day):
    latest = {}
    for n in notices:
        if n['posted'] <= day and n['status'] in ('accepted', 'withdrawn'):
            k = n['key']
            if k not in latest or latest[k]['rev'] < n['rev']:
                latest[k] = n
    live = defaultdict(list)
    for n in latest.values():
        if n['status'] == 'accepted':
            live[n['type']].append(n)
    return live


def choose(notices, landed, **fields):
    candidates = (n for n in notices if n['from'] <= landed <= n['to']
                  and all(n[k] in values for k, values in fields.items()))
    return max(candidates, key=lambda n: (n['rank'], n['posted'], n['key']), default={})


def allocate(amount, weights, facts):
    total = sum(weights.values())
    if total == 0:
        weights = dict.fromkeys(weights, 1)
        total = len(weights)
    shares = {}
    ranks = []
    for k, w in weights.items():
        shares[k], rem = divmod(amount * w, total)
        ranks.append((-rem, facts[k][0], k))
    for _, _, k in sorted(ranks)[:amount - sum(shares.values())]:
        shares[k] += 1
    return shares


def charge(tax, units, rate, strip, cut, returned):
    first = rounded(tax * strip, units)
    duty = refund = 0
    for start, size, amount, bp in ((0, strip, first, max(0, rate - cut)),
                                    (strip, units - strip, tax - first, rate)):
        if size:
            part = rounded(amount * bp, 10000)
            duty += part
            for ordinal in returned:
                j = ordinal - start
                if 1 <= j <= size:
                    refund += rounded(part * j, size) - rounded(part * (j - 1), size)
    return duty, refund


def assess(book, day, prior, live, permits):
    lines, facts = book['lines'], book['facts']
    groups = Counter()
    rows = {}
    options = {}
    for sail, voyage in book['sailings'].items():
        merch, mass = {}, {}
        for k, line in lines.items():
            if k.split('/')[0] != sail:
                continue
            _, units, date, grade, _ = facts[k]
            if grade != 'X':
                groups[sail, line['family'], line['origin']] += units
            kind = line['kind']
            price = choose(live['price'], date, line=(k,)).get('value', line['price'])
            value = 0 if kind == 'warranty' else units * price
            if kind in ('warranty', 'exchange'):
                prev = 0
                for end, original in line['runs']:
                    value += (min(units, end) - prev) * original
                    if end >= units:
                        break
                    prev = end
            for n in live['rebate']:
                if n['line'] == k:
                    value -= max(0, min(units, n['hi']) - n['lo'] + 1) * n['each']
            merch[k] = max(0, value)
            mass[k] = units * line['mass']

        freight = allocate(voyage['freight'], mass, facts)
        insurance = allocate(voyage['insurance'], merch, facts)
        for k, value in merch.items():
            line = lines[k]
            _, units, date, grade, seal = facts[k]
            family, origin = line['family'], line['origin']
            fx = choose(live['fx'], date, currency=(voyage['currency'],))
            border = rounded((value + freight[k] + insurance[k]) * fx['num'], fx['den'])
            tax = {'C': border, 'W': rounded(3 * border, 5), 'X': 0}[grade]
            tariff = choose(live['tariff'], date, family=(family,))
            large = groups[sail, family, origin] >= tariff['threshold']
            code, rate = tariff['large' if large else 'small']
            proof = choose(live['proof'], date, family=(family, '*'), origin=(origin,))

            returned = set()
            if grade != 'X':
                for n in live['return']:
                    if (n['line'] == k and date <= n['out'] <= min(day, date + 14)
                            and (n['mode'] == 'recall' or (seal and n['mode'] == 'export'))):
                        returned.update(range(n['lo'], min(units, n['hi']) + 1))
            rows[k] = dict(merch=value, freight=freight[k], insurance=insurance[k],
                           border=border, taxable=tax, code=code, proof=proof.get('key'),
                           returns=len(returned))
            old = prior.get(k, {})
            previous = old.get('strip', 0)
            options[k] = {}
            for c, label in enumerate(LABELS):
                strip = cut = 0
                if c != 2:
                    if label not in permits or label not in proof.get('allows', ''):
                        continue
                    if grade == 'X' or (c == 0 and not seal) or (c == 1 and grade != 'C'):
                        continue
                    permit = permits[label]
                    strip = min(units, line['lot'], permit['limit'])
                    if strip > permit['cap']:
                        continue
                    cut = permit['cut']
                duty, refund = charge(tax, units, rate, strip, cut, returned)
                churn = (abs(strip - previous) if old.get('permit') == label
                         else max(strip, previous))
                score = BASE * (duty - refund) + churn
                options[k][c] = (score, strip, duty, refund)
    return rows, options


def guarantees(lines, options, bonds):
    """Build deterministic transitions for claims in register order.

    At each cut keep all minimal used subsets of cards still useful later.
    If two matchings have the same (or a larger) used subset, the redundant
    matching can be forgotten. Each label therefore has just one successor.
    """
    supports = defaultdict(list)
    end = defaultdict(int)
    for j, card in enumerate(bonds):
        bit = 1 << j
        ids = set()
        for k, allowed in card['covers'].items():
            for c in options[k]:
                if c != 2 and LABELS[c] in allowed:
                    supports[k, c].append(bit)
                    ids.add(k)
        if ids:
            end[max(ids)] |= bit

    def visibility(k):
        return len({lines[k].get('print', LABELS)[c] for c in options[k]})

    def pattern(k):
        text = lines[k].get('print', LABELS)
        # Symbols on separate lines are independent. Compare only which
        # choices a line distinguishes, so interchangeable lines stay near.
        return tuple(text.find(text[c]) if c in options[k] else -1 for c in range(3))

    def signature(k):
        return (pattern(k), tuple(options[k][c][1] for c in sorted(options[k])),
                tuple(options[k][c][0] - options[k][2][0] for c in sorted(options[k])))

    # A connected set of beneficiaries can be processed as a block.
    # Distinct blocks never use the same card, so this reordering still
    # respects the bound on the number of cards crossing a cut.
    parent = {k: k for k in lines}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    first = {}
    for (k, c), bits in supports.items():
        for bit in bits:
            parent[root(k)] = root(first.setdefault(bit, k))
    parts = defaultdict(list)
    for k in sorted(lines):
        parts[root(k)].append(k)

    def block_key(block):
        vis = [visibility(k) for k in block]
        return (Fraction(sum(v == 1 for v in vis), len(vis)),
                Fraction(-sum(vis), len(vis)), tuple(map(signature, block)))
    order = [k for block in sorted(parts.values(), key=block_key) for k in block]
    states = [(0,)]
    layers = []
    for k in order:
        nxt, layer = {}, []
        for state in states:
            dests = [-1] * 3
            for c in options[k]:
                if c == 2 or not lines[k].get('bonded'):
                    used = {s & ~end[k] for s in state}
                else:
                    used = {(s | bit) & ~end[k] for s in state
                            for bit in supports[k, c] if not s & bit}
                if used:
                    dest = tuple(sorted(s for s in used if not any(
                        s != other and s & other == other for other in used)))
                    dests[c] = nxt.setdefault(dest, len(nxt))
            layer.append(dests)
        layers.append(layer)
        states = list(nxt)
    # Merge states with identical sets of legal continuations.
    ids = [0] * len(states)
    for i in reversed(range(len(layers))):
        merged, new_ids = {}, []
        for dests in layers[i]:
            key = tuple(ids[t] if t >= 0 else -1 for t in dests)
            new_ids.append(merged.setdefault(key, len(merged)))
        layers[i] = list(merged)
        ids = new_ids
    return order, layers


def optimal_graph(order, layers, options, caps, rows):
    """Compute minimum suffix costs, all forced costs and the tied paths."""
    size = len(order)
    height, width = caps[0] + 1, caps[1] + 1
    shape = height, width
    moves = []
    for k in order:
        step = {}
        for c, (score, strip, _, _) in options[k].items():
            a, b = strip if c == 0 else 0, strip if c == 1 else 0
            before = (slice(0, height - a), slice(0, width - b))
            after = (slice(a, None), slice(b, None))
            step[c] = score, before, after, a, b
        moves.append(step)
    suffix = [None] * size + [[np.zeros(shape, dtype=np.int64)]]
    for i in reversed(range(size)):
        suffix[i] = []
        for dests in layers[i]:
            cost = np.full(shape, INF, dtype=np.int64)
            for c, (price, before, after, _, _) in moves[i].items():
                t = dests[c]
                if t >= 0:
                    np.minimum(cost[before], price + suffix[i+1][t][after], out=cost[before])
            suffix[i].append(cost)
    optimum = int(suffix[0][0][0, 0])
    prefix = [np.full(shape, INF, dtype=np.int64)]
    prefix[0][0, 0] = 0
    for i, k in enumerate(order):
        following = [np.full(shape, INF, dtype=np.int64) for _ in suffix[i+1]]
        force = [INF] * 3
        for s, dests in enumerate(layers[i]):
            for c, (price, before, after, _, _) in moves[i].items():
                t = dests[c]
                if t >= 0:
                    thru = prefix[s][before] + price
                    np.minimum(following[t][after], thru, out=following[t][after])
                    force[c] = min(force[c], int((thru + suffix[i+1][t][after]).min()))
        rows[k]['exposure'] = [None if cost == INF else cost // BASE - optimum // BASE
                               for cost in force]
        prefix = following

    # Retain only optimal paths. Equivalent suffixes share a node, even
    # when their incoming paths consumed different capacities or cards.
    graph = [{} for _ in order]

    @lru_cache(None)
    def node(i, s, x, y):
        if i == size:
            return 0
        best = int(suffix[i][s][x, y])
        out = [-1, -1, -1]
        for c, (price, _, _, a, b) in moves[i].items():
            t = layers[i][s][c]
            if t >= 0 and x + a < height and y + b < width:
                if price + int(suffix[i+1][t][x+a, y+b]) == best:
                    out[c] = node(i + 1, t, x + a, y + b)
        return graph[i].setdefault(tuple(out), len(graph[i]))

    node(0, 0, 0, 0)
    node.cache_clear()
    return optimum, [list(g) for g in graph]


def bit_edges(order, lines, graph, layers, options, caps):
    """Make a vectorized reachability map using the rectangular permit grid."""
    h, w = caps[0] + 1, caps[1] + 1
    area = h * w
    transitions = []
    now = {0: 0}
    for i, (k, layer) in enumerate(zip(order, graph)):
        raw = defaultdict(int)
        following = {}
        symbols = lines[k].get('print', LABELS)
        dist = [options[k][c][1] * (w if c == 0 else 1) if c in options[k] else 0
                for c in range(3)]
        for p, s in now.items():
            a = p // area
            for c, dest in enumerate(layer[s]):
                if dest < 0:
                    continue
                delta = (layers[i][a][c] - a) * area + dist[c]
                following[p + delta] = dest
                raw[symbols[c], c, delta] |= 1 << p
        by_symbol = defaultdict(list)
        for (label, _, offset), mask in raw.items():
            by_symbol[label].append((mask, offset))
        transitions.append(list(by_symbol.values()))
        now = following
    return transitions, sum(1 << p for p in now)


def join_counts(left, right):
    """Match the two sets of partial messages at a cut. For each node
    build a bitset of compatible messages from the smaller side. Combine
    these sets over nodes reached from the other side, tracking duplicates.
    """
    if len(left) > len(right):
        left, right = right, left

    def transpose(values):
        width = (max(values).bit_length() + 7) // 8
        raw = b''.join(v.to_bytes(width, 'little') for v in values)
        b = np.frombuffer(raw, dtype='uint8').reshape(len(values), width)
        bits = np.unpackbits(b, axis=1, bitorder='little')
        packed = np.packbits(bits.T, axis=1, bitorder='little')
        return [int.from_bytes(row, 'little') for row in packed]

    one = transpose([v for v, _ in left])
    two = transpose([v for _, v in left])
    weights = transpose(list(left.values()))
    node_bits = max(len(one), max(a.bit_length() for a, _ in right))
    one.extend([0] * (node_bits - len(one)))
    two.extend([0] * (node_bits - len(two)))

    @lru_cache(200000)
    def union(base, span, a, b):
        if not a:
            return 0, 0
        if a & (a - 1) == 0:
            pos = base + a.bit_length() - 1
            return one[pos], one[pos] if b else two[pos]
        half = span // 2
        low = (1 << half) - 1
        l, ld = union(base, half, a & low, b & low)
        r, rd = union(base + half, half, a >> half, b >> half)
        return l | r, ld | rd | (l & r)

    @lru_cache(20000)
    def weight(mask):
        return sum((mask & bits).bit_count() << i for i, bits in enumerate(weights))

    span = 1 << (node_bits - 1).bit_length()
    count = singles = 0
    for (a, b), n in right.items():
        hit, many = union(0, span, a, b)
        count += n * weight(hit)
        singles += n * weight(hit ^ many)
    union.cache_clear()
    weight.cache_clear()
    return count, singles


def extend_messages(messages, step):
    # Bitsets for each message record which states it can reach and which
    # of these it reaches more than once. Only these predicates affect a
    # message's existence and whether it has a unique declaration.
    out = defaultdict(int)
    for (one, two), count in messages.items():
        for terms in step:
            reach = many = 0
            for mask, delta in terms:
                part = one & mask
                if not part:
                    continue
                if delta >= 0:
                    part <<= delta
                    many |= (two & mask) << delta
                else:
                    part >>= -delta
                    many |= (two & mask) >> -delta
                many |= reach & part
                reach |= part
            if reach:
                out[reach, many] += count
    return out


def count_messages(transitions, last):
    start, stop = 0, len(transitions)
    left = {(1, 0): 1}
    right = {(last, 0): 1}
    # Start at the end (usually fewer distinct suffix messages). If the
    # number of suffix types grows, also process lines from the start.
    # This only changes the point at which the two exact counts meet.
    while start < stop:
        if len(right) < 5000 or len(left) >= 3000:
            stop -= 1
            back = [[(mask << d if d >= 0 else mask >> -d, -d)
                     for mask, d in terms] for terms in transitions[stop]]
            right = extend_messages(right, back)
        else:
            left = extend_messages(left, transitions[start])
            start += 1
    if not start:
        return sum(right.values()), right.get((1, 0), 0)
    return join_counts(left, right)


def square_count(order, lines, graph):
    """Count ordered pairs of paths with equal messages on the product graph.

    Each entry is stored in base 2**60. An addition has at most nine
    summands, so a uint64 limb can accumulate the layer before carrying.
    """
    limbs = [np.array([[1, 0], [0, 0]], dtype=np.uint64)]
    low = np.uint64((1 << 60) - 1)
    for k, layer in reversed(list(zip(order, graph))):
        symbols = lines[k].get('print', LABELS)
        n = len(layer)
        indices = np.array(layer, dtype=np.intp).T.copy()
        active = [c for c in range(3) if indices[c].max() >= 0]
        pairs = [(indices[c][:, None], indices[d][None, :])
                 for c in active for d in active if symbols[c] == symbols[d]]
        following = []
        carry = None
        for old in limbs:
            accum = np.zeros((n+1, n+1), dtype=np.uint64)
            sub = accum[:n, :n]
            if carry is not None:
                sub[:] = carry[:n, :n]
            for x, y in pairs:
                sub += old[x, y]
            carry = accum >> 60
            accum &= low
            following.append(accum)
        if carry.any():
            following.append(carry)
        limbs = following
    return sum(int(a[0, 0]) << (60 * i) for i, a in enumerate(limbs))


def upper_bounds(edges):
    bounds = [[1]]
    ways = [1]
    for i in reversed(range(len(edges))):
        ways = [sum(ways[t] for _, t, _ in row) for row in edges[i]]
        values = []
        for choices in edges[i]:
            totals = defaultdict(int)
            for char, t, _ in choices:
                totals[char] += bounds[-1][t]
            values.append(max(totals.values()))
        bounds.append(values)
    return bounds[::-1], ways[0]


def lower_bound(edges, upper):
    # A small set of complete messages gives a feasible lower bound.
    # This only affects pruning. The search for the winner is exact.
    beam = [(0, {0: 1})]
    for layer, ub in zip(edges, upper[1:]):
        pool = {}
        for _, vector in beam:
            splits = defaultdict(lambda: defaultdict(int))
            for s, n in vector.items():
                for char, t, _ in layer[s]:
                    splits[char][t] += n
            for v in splits.values():
                bound = sum(ub[t] * n for t, n in v.items())
                if bound not in pool:
                    pool[bound] = v
        beam = [(b, pool[b]) for b in sorted(pool, reverse=True)[:16]]
    return beam[0][0]


def advice(order, priority, lines, graph, layers, options, caps):
    """Group messages by proportional counts of paths at each current node.

    Within such a group each continuation multiplies every message size by
    the same factor. Keep the first two moments and the maximum of the
    factors, plus the least prefix per node among the largest messages.
    Two bits per line encode priority order independently of traversal.
    """
    shifts = {k: 2 * i for i, k in enumerate(reversed(priority))}
    edges = []
    for k, layer in zip(order, graph):
        symbols = lines[k].get('print', LABELS)
        edges.append([[(symbols[c], t, c << shifts[k]) for c, t in enumerate(row) if t >= 0]
                      for row in layer])
    result = aggregate(edges, None, 0, max(map(len, graph)) <= 4200)
    if result is None:
        # Numerous different mixtures of tied choices can make a direct
        # partition expensive. Count support, pairs and the maximum separately.
        upper, ways = upper_bounds(edges)
        lower = lower_bound(edges, upper)
        _, _, high, freq, _, _, prefixes = aggregate(edges, upper, lower, False)
        count, ones = count_messages(*bit_edges(order, lines, graph, layers, options, caps))
        squares = square_count(order, lines, graph)
    else:
        count, ones, high, freq, ways, squares, prefixes = result
    chosen = {k: (prefixes[0] >> bit) & 3 for k, bit in shifts.items()}
    return ways, [count, ones, high, freq, (squares - ways) // 2], chosen


def aggregate(layers, upper, lower, try_split):
    # count, singletons, max, multiplicity of max, sum, sum of squares, prefixes
    groups = {((0, 1),): [1, 1, 1, 1, 1, 1, [0]]}
    work = 0
    for i, edges in enumerate(layers):
        if try_split:
            work += sum(map(len, groups))
            if work > 175000:
                return None
        following = {}
        for state, (count, ones, high, freq, total, second, prefixes) in groups.items():
            by_symbol = {}
            for (s, mass), prev in zip(state, prefixes):
                for symbol, t, bits in edges[s]:
                    dest = by_symbol.setdefault(symbol, {})
                    value = prev | bits
                    if t in dest:
                        n, least = dest[t]
                        dest[t] = n + mass, min(least, value)
                    else:
                        dest[t] = mass, value
            for dest in by_symbol.values():
                if upper is not None:
                    # Even the best continuation of each destination
                    # independently must be able to match a feasible class.
                    if high * sum(upper[i + 1][t] * v[0] for t, v in dest.items()) < lower:
                        continue
                factor = math.gcd(*(n for n, _ in dest.values()))
                ids = sorted(dest)
                key = tuple((t, dest[t][0] // factor) for t in ids)
                best = high * factor
                g = following.get(key)
                if g is None:
                    g = following[key] = [0, 0, 0, 0, 0, 0, None]
                g[0] += count
                g[1] += ones if factor == 1 else 0
                g[4] += total * factor
                g[5] += second * factor * factor
                if best > g[2]:
                    g[2] = best
                    g[3] = freq
                    g[6] = [dest[t][1] for t in ids]
                elif best == g[2]:
                    g[3] += freq
                    g[6] = [min(a, dest[t][1]) for a, t in zip(g[6], ids)]
        groups = following
    return groups[((0, 1),)]


def filing(book, day, prior, priority):
    lines = book['lines']
    live = authority(book['notices'], day)
    permits = {n['name']: n for n in live['permit']}
    caps = [permits.get(p, {}).get('cap', 0) for p in 'KR']
    rows, options = assess(book, day, prior, live, permits)
    order, layers = guarantees(lines, options, live['bond'])
    optimum, graph = optimal_graph(order, layers, options, caps, rows)
    ways, stats, chosen = advice(order, priority, lines, graph, layers, options, caps)
    used = [0, 0]
    for k, c in chosen.items():
        _, strip, duty, refund = options[k][c]
        if c != 2:
            used[c] += strip
        net = duty - refund
        rows[k].update(permit=LABELS[c], strip=strip, duty=duty, refund=refund,
                       net=net, change=net - prior.get(k, {}).get('net', 0))
    totals = [sum(row[field] for row in rows.values())
              for field in ('border', 'taxable', 'duty', 'refund', 'net', 'change')]
    return dict(day=day, rows=rows, churn=optimum % BASE, ways=ways, advice=stats,
                used=used, totals=totals)


def close(book):
    facts = book['facts']
    priority = sorted(book['lines'], key=lambda k: (
        facts[k][2], k.split('/')[0], facts[k][0], k))
    receipts = Counter()
    for d, amount in book['cash']:
        receipts[d] += amount
    records, lots, prior = [], [], {}
    deposit = late = 0
    for day in range(1, book['filings'][-1] + 1):
        deposit += receipts[day]
        if day in book['filings']:
            record = filing(book, day, prior, priority)
            prior = record['rows']
            for k in priority:
                credit = -prior[k]['change']
                if credit > 0:
                    for lot in reversed(lots):
                        if lot[0] == k:
                            take = min(credit, lot[2])
                            lot[2] -= take
                            credit -= take
                            if not credit:
                                break
                    deposit += credit
            for k in priority:
                if prior[k]['change'] > 0:
                    lots.append([k, day, prior[k]['change']])
        for lot in lots:
            if not deposit:
                break
            take = min(deposit, lot[2])
            lot[2] -= take
            deposit -= take
        lots = [lot for lot in lots if lot[2]]
        late += rounded(7 * sum(n for _, d, n in lots if day - d >= 3), 10000)
        if day in book['filings']:
            record.update(open=[lot[:] for lot in lots], deposit=deposit, late=late)
            records.append(record)
    return {'filings': records}


if __name__ == '__main__':
    json.dump(close(json.load(sys.stdin)), sys.stdout, separators=(',', ':'))
