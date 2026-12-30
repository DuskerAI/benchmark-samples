"""Close one South Quay filing book supplied on standard input.

Each filing starts from fresh notices. For claims the state consists of
remaining K and R budgets and the possible sets of occupied guarantee cards.
After optimizing net and churn, the remaining decision graph represents all
tied declarations. Customer advice counts are computed on that graph.
"""
from collections import defaultdict
from fractions import Fraction
from math import gcd
import json
import sys
from typing import NamedTuple

import numpy as np


def nearest(a, b):
    q, r = divmod(a, b)
    return q + int(2 * r > b or (2 * r == b and q % 2))


def instruments(book, day):
    latest = {}
    for n in book['notices']:
        if n['posted'] <= day and n['status'] in ('accepted', 'withdrawn'):
            k = n['key']
            if k not in latest or latest[k]['rev'] < n['rev']:
                latest[k] = n
    live = defaultdict(list)
    for n in latest.values():
        if n['status'] == 'accepted':
            live[n['type']].append(n)
    for kind in ('fx', 'tariff', 'proof', 'price'):
        live[kind].sort(key=lambda n: (n['rank'], n['posted'], n['key']), reverse=True)
    return live


def winner(notices, day, **fields):
    return next((n for n in notices if n['from'] <= day <= n['to']
                 and all(n[k] in valid for k, valid in fields.items())), None)


def split(amount, weights, facts):
    denom = sum(weights.values())
    if not denom:
        denom = len(weights)
        weights = dict.fromkeys(weights, 1)
    paid = {}
    order = []
    for key, w in weights.items():
        paid[key], remainder = divmod(w * amount, denom)
        order.append((-remainder, facts[key][0], key))
    for _, _, key in sorted(order)[:amount - sum(paid.values())]:
        paid[key] += 1
    return paid


def merchandise(key, line, units, day, live):
    override = winner(live['price'], day, line=(key,))
    price = override['value'] if override else line['price']
    m = 0 if line['kind'] == 'warranty' else price * units
    if line['kind'] in ('warranty', 'exchange'):
        done = 0
        for last, value in line['runs']:
            end = min(last, units)
            m += (end - done) * value
            done = end
            if done == units:
                break
    for n in live['rebate']:
        if n['line'] == key:
            count = max(0, min(n['hi'], units) - n['lo'] + 1)
            m -= n['each'] * count
    return max(0, m)


def returned(key, fact, filing, live):
    receipt, units, day, condition, seal = fact
    result = set()
    if condition != 'X':
        for n in live['return']:
            if (n['line'] == key and day <= n['out'] <= min(filing, day + 14)
                    and (n['mode'] == 'recall' or (seal and n['mode'] == 'export'))):
                result.update(range(n['lo'], min(units, n['hi']) + 1))
    return result


class Choice(NamedTuple):
    label: int
    k: int
    r: int
    duty: int
    refund: int
    cost: int


# Together the two permits can change at most 96 old and 96 new labels.
# Multiplication by 256 orders (net, churn) exactly. Even 60 full 100-unit
# exchanges at the highest prices and FX fit in signed int64 with this factor.
BASE = 256
INF = 4_000_000_000_000_000_000
LABELS = 'KR-'


def choice(label, length, cut, n, taxable, rate, returns, prior):
    part = nearest(taxable * length, n)
    duty = refund = 0
    for start, m, value, bp in ((0, length, part, max(0, rate - cut)),
                                (length, n - length, taxable - part, rate)):
        if not m:
            continue
        d = nearest(value * bp, 10000)
        duty += d
        for ordinal in returns:
            i = ordinal - start
            if 1 <= i <= m:
                refund += nearest(d * i, m) - nearest(d * (i - 1), m)
    old = prior.get('strip', 0)
    churn = (abs(length - old) if LABELS[label] == prior.get('permit', '-')
             else max(length, old))
    return Choice(label, length if label == 0 else 0, length if label == 1 else 0,
                  duty, refund, BASE * (duty - refund) + churn)


def assess(book, day, prior, live):
    facts, lines = book['facts'], book['lines']
    permits = {p['name']: p for p in live['permit']}
    groups = defaultdict(int)
    loads = defaultdict(dict)
    rows = {}
    for key, line in lines.items():
        ship = key.split('/')[0]
        _, n, landing, condition, _ = facts[key]
        if condition != 'X':
            groups[ship, line['family'], line['origin']] += n
        loads[ship][key] = n * line['mass']
        rows[key] = {'merch': merchandise(key, line, n, landing, live)}
    options = {}
    for ship, masses in loads.items():
        voyage = book['sailings'][ship]
        freight = split(voyage['freight'], masses, facts)
        insurance = split(voyage['insurance'], {k: rows[k]['merch'] for k in masses}, facts)
        for key in masses:
            line = lines[key]
            family, origin = line['family'], line['origin']
            _, n, landing, condition, seal = facts[key]
            fx = winner(live['fx'], landing, currency=(voyage['currency'],))
            total = rows[key]['merch'] + freight[key] + insurance[key]
            border = nearest(total * fx['num'], fx['den'])
            taxable = {'X': 0, 'C': border, 'W': nearest(3 * border, 5)}[condition]
            tariff = winner(live['tariff'], landing, family=(family,))
            large = groups[ship, family, origin] >= tariff['threshold']
            code, bp = tariff['large' if large else 'small']
            proof = winner(live['proof'], landing, family=(family, '*'), origin=(origin,))
            returns = returned(key, facts[key], day, live)
            rows[key].update(freight=freight[key], insurance=insurance[key],
                             border=border, taxable=taxable, code=code,
                             proof=proof['key'] if proof else None, returns=len(returns))
            args = (n, taxable, bp, returns, prior.get(key, {}))
            opts = [choice(2, 0, 0, *args)]
            for label, name in enumerate('KR'):
                if not proof or name not in proof['allows'] or name not in permits:
                    continue
                if not ((seal and condition != 'X') if name == 'K' else condition == 'C'):
                    continue
                p = permits[name]
                length = min(n, line['lot'], p['limit'])
                if length <= p['cap']:
                    opts.append(choice(label, length, p['cut'], *args))
            options[key] = opts
    caps = tuple(permits.get(name, {}).get('cap', 0) for name in 'KR')
    return rows, options, caps


def card_constraints(lines, options, cards):
    """Use one bit per live card. A choice needs any one of its supported bits."""
    support = {key: [0, 0] for key in lines}
    for i, card in enumerate(cards):
        for key, names in card['covers'].items():
            for name in names:
                support[key][LABELS.index(name)] |= 1 << i
    for key, line in lines.items():
        if line.get('bonded'):
            options[key] = [o for o in options[key] if o.label == 2 or support[key][o.label]]

    # Independent components may be evaluated in any order. Retain register
    # order inside each one to preserve the bound on crossing cards.
    components = []
    for key in sorted(lines):
        bits = 0
        for o in options[key]:
            if o.label != 2:
                bits |= support[key][o.label]
        component = [key]
        for i in range(len(components) - 1, -1, -1):
            other, group = components[i]
            if bits & other:
                component.extend(group)
                bits |= other
                components.pop(i)
        components.append((bits, component))

    order = [k for _, group in components for k in sorted(group)]
    return order, support


def arrange(order, layers, lines):
    # A cut with a single possible card state separates independent blocks.
    chunks = []
    for key, layer in zip(order, layers):
        if len(layer) == 1:
            chunks.append([])
        chunks[-1].append((key, layer))

    def visibility(chunk):
        kinds = []
        for key, layer in chunk:
            rule = lines[key].get('print', LABELS)
            labels = [rule[o.label] for o, _ in layer[0]]
            kinds.append(tuple(labels.index(x) for x in labels))
        return (Fraction(sum(len(x) - len(set(x)) for x in kinds), len(kinds)), kinds)

    pairs = [pair for chunk in sorted(chunks, key=visibility) for pair in chunk]
    return tuple(zip(*pairs))


def advance(used, need, future):
    """All minimal sets of still-relevant cards consumed by this choice prefix."""
    outcomes = set()
    for mask in used:
        if not need:
            outcomes.add(mask & future)
        else:
            free = need & ~mask
            # An expiring card is always as good as a surviving card.
            if free & ~future:
                outcomes.add(mask & future)
            else:
                while free:
                    bit = free & -free
                    outcomes.add((mask & future) | bit)
                    free ^= bit
    if 0 in outcomes:
        return (0,)
    return tuple(m for m in sorted(outcomes)
                 if not any(n != m and (n & m) == n for n in outcomes))


def guarantees(order, support, options):
    """A deterministic state after each choice, independent of card witnesses."""
    future = [0] * (len(order) + 1)
    for i in reversed(range(len(order))):
        k = order[i]
        future[i] = future[i + 1] | support[k][0] | support[k][1]
    states = {(0,): 0}
    layers = []
    for i, k in enumerate(order):
        following = {}
        layer = []
        for used in states:
            moves = []
            for opt in options[k]:
                need = 0 if opt.label == 2 else support[k][opt.label]
                result = advance(used, need, future[i + 1])
                if result:
                    moves.append((opt, following.setdefault(result, len(following))))
            layer.append(moves)
        layers.append(layer)
        states = following

    # Merge states with identical feasible continuations.
    remap = [0] * len(states)
    for i in reversed(range(len(layers))):
        unique = {}
        remap = [unique.setdefault(tuple((o, remap[s]) for o, s in moves), len(unique))
                 for moves in layers[i]]
        layers[i] = list(unique)
    return layers


def costs_and_exposures(layers, caps, order, rows):
    """Backward remaining-budget costs and forward exact-prefix costs."""
    shape = (caps[0] + 1, caps[1] + 1)
    slices = {}
    for layer in layers:
        for moves in layer:
            for o, _ in moves:
                slices[o] = ((slice(o.k, None), slice(o.r, None)),
                             (slice(0, shape[0] - o.k), slice(0, shape[1] - o.r)))
    suffix = [None] * len(layers) + [[np.zeros(shape, dtype=np.int64)]]
    for i in reversed(range(len(layers))):
        tables = []
        for moves in layers[i]:
            here = np.full(shape, INF, dtype=np.int64)
            for o, s in moves:
                src, dst = slices[o]
                np.minimum(here[src], suffix[i + 1][s][dst] + o.cost, out=here[src])
            tables.append(here)
        suffix[i] = tables
    optimum = int(suffix[0][0][caps])
    prefix = [np.full(shape, INF, dtype=np.int64)]
    prefix[0][caps] = 0
    for i, layer in enumerate(layers):
        after = [np.full(shape, INF, dtype=np.int64) for table in suffix[i + 1]]
        forced = [INF] * 3
        for prev, moves in zip(prefix, layer):
            for o, s in moves:
                src, dst = slices[o]
                cost = prev[src] + o.cost
                np.minimum(after[s][dst], cost, out=after[s][dst])
                best = int((cost + suffix[i + 1][s][dst]).min())
                forced[o.label] = min(forced[o.label], best)
        rows[order[i]]['exposure'] = [
            None if v == INF else v // BASE - optimum // BASE for v in forced]
        prefix = after
    return optimum, suffix


def optimal_graph(layers, suffix, caps):
    """Keep exactly the choices tied through churn, sharing equal suffix trees."""
    n = len(layers)
    memo = [{} for _ in layers]
    unique = [{} for _ in layers]

    def visit(i, state, k, r):
        if i == n:
            return 0
        code = (state * 49 + k) * 49 + r
        if code in memo[i]:
            return memo[i][code]
        here = int(suffix[i][state][k, r])
        children = []
        for o, s in layers[i][state]:
            a, b = k - o.k, r - o.r
            if a >= 0 and b >= 0 and here == o.cost + int(suffix[i + 1][s][a, b]):
                children.append((o.label, visit(i + 1, s, a, b)))
        node = unique[i].setdefault(tuple(children), len(unique[i]))
        memo[i][code] = node
        return node

    visit(0, 0, *caps)
    del visit
    return [list(layer) for layer in unique]


def messages_from(graph, order, lines, shifts):
    """Count messages without enumerating vectors or distinct message strings.

    For one printed prefix the vector of path counts at the current graph
    nodes determines all future multiplicities. Prefixes with proportional
    vectors share one state. Factor out their common scale and keep its first
    two moments, maximum, and counts. Only prefixes attaining the maximum
    scale can win. For those retain the first declaration per graph node,
    encoded with two bits per line in the separate claim-priority order.
    """
    # State maps (node, normalized weight) tuples to the number of messages,
    # number of unit scales, sum, sum of squares, maximum, count at maximum,
    # and the least declaration for each node at that maximum.
    states = {((0, 1),): [1, 1, 1, 1, 1, 1, (0,)]}
    for key, layer in zip(order, graph):
        letters = lines[key].get('print', LABELS)
        shift = shifts[key]
        steps = [[(letters[c], nxt, c << shift) for c, nxt in row] for row in layer]
        following = {}
        for signature, (count, ones, total, squares, peak, winners, first) in states.items():
            # Equal symbols on this line are the same printed extension.
            groups = {}
            for (node, weight), value in zip(signature, first):
                for symbol, dest, digit in steps[node]:
                    branch = groups.setdefault(symbol, {})
                    candidate = value | digit
                    if dest in branch:
                        w, old = branch[dest]
                        branch[dest] = (w + weight, min(candidate, old))
                    else:
                        branch[dest] = (weight, candidate)
            for branch in groups.values():
                if len(branch) == 1:
                    dest, (scale, value) = next(iter(branch.items()))
                    sig = ((dest, 1),)
                    best = (value,)
                else:
                    keys = sorted(branch)
                    scale = gcd(*(v[0] for v in branch.values()))
                    sig = tuple((k, branch[k][0] // scale) for k in keys)
                    best = tuple(branch[k][1] for k in keys)
                top = peak * scale
                singleton = ones if scale == 1 else 0
                aggregate = following.get(sig)
                if aggregate is None:
                    following[sig] = [count, singleton, total * scale, squares * scale * scale,
                                      top, winners, best]
                else:
                    aggregate[0] += count
                    aggregate[1] += singleton
                    aggregate[2] += total * scale
                    aggregate[3] += squares * scale * scale
                    if top > aggregate[4]:
                        aggregate[4:] = top, winners, best
                    elif top == aggregate[4]:
                        aggregate[5] += winners
                        aggregate[6] = tuple(map(min, aggregate[6], best))
        states = following
        yield states


def reversed_graph(graph):
    """An edge may be traversed from either side when counting messages."""
    size = 1
    result = []
    for layer in reversed(graph):
        previous = [[] for _ in range(size)]
        for i, edges in enumerate(layer):
            for c, dest in edges:
                previous[dest].append((c, i))
        result.append(previous)
        size = len(layer)
    return result


def join_small(left, right):
    """The number of declarations per message is a dot product at the cut."""
    index = defaultdict(list)
    for j, (sig, a) in enumerate(right):
        for (node, weight), v in zip(sig, a[6]):
            index[node].append((j, weight, v))
    messages = singles = ways = squares = largest = winners = first = 0
    for sig, a in left:
        products = {}
        for (node, w), u in zip(sig, a[6]):
            for j, weight, v in index[node]:
                if j in products:
                    old, val = products[j]
                    products[j] = (old + w * weight, min(val, u | v))
                else:
                    products[j] = (w * weight, u | v)
        for j, (paths, val) in products.items():
            b = right[j][1]
            messages += a[0] * b[0]
            if paths == 1:
                singles += a[1] * b[1]
            ways += a[2] * b[2] * paths
            squares += a[3] * b[3] * paths * paths
            top = a[4] * b[4] * paths
            if top > largest:
                largest, winners, first = top, a[5] * b[5], val
            elif top == largest:
                winners += a[5] * b[5]
                first = min(first, val)
    return ways, [messages, singles, largest, winners, (squares - ways) // 2], first


def moments(graph, order, lines):
    """Count paths and ordered pairs following the same printed symbols."""
    ways = [1]
    paired = np.ones((1, 1), dtype=np.int64)
    for layer, key in zip(reversed(graph), reversed(order)):
        symbols = lines[key].get('print', LABELS)
        groups = defaultdict(lambda: defaultdict(list))
        for i, edges in enumerate(layer):
            for label, child in edges:
                groups[symbols[label]][label].append((i, child))
        ways = [sum(ways[child] for _, child in edges) for edges in layer]
        if paired.dtype != object and int(paired.max()) > (2**63 - 1) // 9:
            paired = paired.astype(object)
        result = np.zeros((len(layer), len(layer)), dtype=paired.dtype)
        for group in groups.values():
            transitions = [tuple(map(np.array, zip(*edges))) for edges in group.values()]
            for src, dst in transitions:
                for other, target in transitions:
                    result[np.ix_(src, other)] += paired[np.ix_(dst, target)]
        paired = result
    return ways[0], (int(paired[0, 0]) - ways[0]) // 2


def packed(layers, caps, suffix, order, lines):
    """Encode the optimal edges as bit masks and shifts, grouped by symbol.

    Each bit represents a pair of remaining capacities at a card state.
    A particular choice and card transition shifts all those bits equally.
    """
    a, b = caps
    width = (a + 1) * (b + 1)
    reachable = [np.zeros((a + 1, b + 1), dtype=bool)]
    reachable[0][caps] = True
    transitions = []
    for i, (key, layer) in enumerate(zip(order, layers)):
        new = [np.zeros_like(reachable[0]) for _ in suffix[i + 1]]
        groups = defaultdict(lambda: defaultdict(int))
        for j, choices in enumerate(layer):
            for o, dest in choices:
                src = (slice(o.k, None), slice(o.r, None))
                dst = (slice(0, a + 1 - o.k), slice(0, b + 1 - o.r))
                cost = o.cost + suffix[i + 1][dest][dst]
                valid = reachable[j][src] & (suffix[i][j][src] == cost)
                if not valid.any():
                    continue
                new[dest][dst] |= valid
                full = np.zeros_like(reachable[0])
                full[src] = valid
                bits = int.from_bytes(np.packbits(full, bitorder='little'), 'little')
                offset = (dest - j) * width - o.k * (b + 1) - o.r
                symbol = lines[key].get('print', LABELS)[o.label]
                groups[symbol][offset] |= bits << (j * width)
        transitions.append([list(z.items()) for z in groups.values()])
        reachable = new
    ends = int.from_bytes(np.packbits(reachable[0], bitorder='little'), 'little')
    return transitions, 1 << (width - 1), ends


def transform(states, step, back):
    """For counting singletons it suffices to distinguish 0, 1 and 2+ paths."""
    result = {}
    for group in step:
        if back:
            group = [(-d, (m << d if d >= 0 else m >> -d)) for d, m in group]
        for (some, many), count in states.items():
            reached = multiple = 0
            for offset, mask in group:
                if offset < 0:
                    new = (some & mask) >> -offset
                    multiple |= (many & mask) >> -offset
                else:
                    new = (some & mask) << offset
                    multiple |= (many & mask) << offset
                multiple |= reached & new
                reached |= new
            if reached:
                key = reached, multiple
                result[key] = result.get(key, 0) + count
    return result


def sparse(x):
    while x:
        bit = x & -x
        yield bit.bit_length() - 1
        x ^= bit


def transpose(values):
    """Column bit sets of a sparse Boolean relation, in slabs of 64 columns."""
    n = max(v.bit_length() for v in values)
    num_bytes = (n + 7) // 8
    data = np.frombuffer(b''.join(v.to_bytes(num_bytes, 'little') for v in values),
                         dtype=np.uint8).reshape(len(values), num_bytes)
    result = {}
    for start in range(0, num_bytes, 8):
        chunk = np.unpackbits(data[:, start:start+8], axis=1, bitorder='little')
        rows = np.packbits(chunk.T.copy(), axis=1, bitorder='little')
        for i, row in enumerate(rows):
            value = int.from_bytes(row, 'little')
            if value:
                result[start * 8 + i] = value
    return result


def count_join(left, right):
    # Bits here index groups of right messages. A singleton intersects at
    # exactly one node and must have multiplicity one on both sides there.
    if len(left) > len(right):
        left, right = right, left
    any_path = transpose([a for a, b in right])
    repeated = transpose([b for a, b in right])
    weights = transpose(list(right.values()))
    messages = singles = 0
    for (some, many), n in left.items():
        duplicate = 0
        for j in sparse(many):
            duplicate |= any_path.get(j, 0)
        mask = duplicate
        for j in sparse(some ^ many):
            s = any_path.get(j, 0)
            duplicate |= (mask & s) | repeated.get(j, 0)
            mask |= s
        once = mask ^ duplicate
        messages += n * sum((mask & x).bit_count() << j for j, x in weights.items())
        singles += n * sum((once & x).bit_count() << j for j, x in weights.items())
    return messages, singles


def count_classes(layers, caps, suffix, order, lines):
    steps, a, b = packed(layers, caps, suffix, order, lines)
    states = [{(v, 0): 1} for v in (a, b)]
    lo, hi = 0, len(order)
    # Prefer to finish a small block of linked guarantees before switching
    # direction. That removes the card states before joining the halves.
    while lo < hi:
        side = int(len(states[0]) > len(states[1]))
        for _ in range(6):
            if side:
                hi -= 1
                layer = hi
            else:
                layer = lo
                lo += 1
            states[side] = transform(states[side], steps[layer], side)
            if lo == hi or len(layers[hi if side else lo]) == 1:
                break
    return count_join(*states)


def extensions(dist, edges):
    groups = {}
    for j, w in dist.items():
        for symbol, d in edges[j]:
            branch = groups.setdefault(symbol, {})
            branch[d] = branch.get(d, 0) + w
    return groups.values()


def upper_bounds(edges, k):
    """A printed suffix can do no better than optimizing its first k letters
    jointly and then picking the remaining letters independently per node.
    """
    n = len(edges)
    bounds = [None] * n + [[1]]
    for i in reversed(range(n)):
        end = min(n, i + k)
        tail = bounds[end]
        row = []
        for j in range(len(edges[i])):
            options = [{j: 1}]
            for layer in edges[i:end]:
                options = [branch for opt in options for branch in extensions(opt, layer)]
            row.append(max(sum(w * tail[d] for d, w in opt.items()) for opt in options))
        bounds[i] = row
    return bounds


def attainable(edges, bounds):
    dist = {0: 1}
    for layer, tail in zip(edges, bounds[1:]):
        dist = max(extensions(dist, layer),
                   key=lambda opt: sum(tail[d] * w for d, w in opt.items()))
    return dist[0]


def best_half(edges, bounds, floor):
    # Keep distinct count vectors. A continuation of a discarded message
    # cannot reach the size of the class already witnessed.
    states = {((0, 1),): (1, (0,))}
    for layer, bound in zip(edges, bounds[1:]):
        following = {}
        for sig, (ct, first) in states.items():
            groups = {}
            for (j, w), v in zip(sig, first):
                for symbol, d, digit in layer[j]:
                    branch = groups.setdefault(symbol, {})
                    old = branch.get(d)
                    if old is None:
                        branch[d] = (w, v | digit)
                    else:
                        branch[d] = (old[0] + w, min(old[1], v | digit))
            for branch in groups.values():
                if sum(bound[d] * item[0] for d, item in branch.items()) < floor:
                    continue
                nodes = sorted(branch)
                new = tuple((d, branch[d][0]) for d in nodes)
                best = tuple(branch[d][1] for d in nodes)
                if new in following:
                    count, values = following[new]
                    following[new] = (count + ct, tuple(map(min, values, best)))
                else:
                    following[new] = (ct, best)
        states = following
        yield states


def peak_join(left, right, width):
    """Take the maximum dot product and the least compatible declaration."""
    if len(left) < len(right):
        left, right = right, left

    def bound(side):
        return max(sum(w for _, w in sig) for sig, _ in side)
    # All terms are nonnegative integers. Under this bound each product
    # and each partial sum is an exactly representable binary64 integer.
    dtype = np.float64 if bound(left) * bound(right) <= 2**53 else object

    def block(side):
        weights = np.zeros((len(side), width), dtype=dtype)
        for i, (sig, _) in enumerate(side):
            for node, w in sig:
                weights[i, node] = w
        return weights
    largest = winners = first = 0
    for j in range(0, len(right), 4096):
        col = right[j:j+4096]
        b = block(col)
        for i in range(0, len(left), 512):
            row = left[i:i+512]
            dots = block(row) @ b.T
            high = int(dots.max())
            if not high or high < largest:
                continue
            if high > largest:
                largest, winners, first = high, 0, 1 << 120
            for ii in np.flatnonzero(dots.max(axis=1) == high):
                sig, (cnt, prefix) = row[ii]
                values = {k: u for (k, _), u in zip(sig, prefix)}
                for jj in np.flatnonzero(dots[ii] == high):
                    tail, (other, suffix) = col[jj]
                    winners += cnt * other
                    for (k, _), v in zip(tail, suffix):
                        if k in values:
                            first = min(first, values[k] | v)
    return largest, winners, first


def peak_classes(graph, order, lines, shifts, layers):
    backward = reversed_graph(graph)
    keys = order, order[::-1]
    symbols = []
    annotated = []
    for g, ks in zip((graph, backward), keys):
        symbols.append([[[(lines[k].get('print', LABELS)[c], d) for c, d in row]
                         for row in layer] for k, layer in zip(ks, g)])
        annotated.append([[[(lines[k].get('print', LABELS)[c], d, c << shifts[k])
                            for c, d in row] for row in layer] for k, layer in zip(ks, g)])
    bounds = [upper_bounds(e, 1) for e in symbols]
    floor = max(attainable(e, b) for e, b in zip(symbols, bounds))
    if max(b[0][0] for b in bounds) > floor * 3:
        bounds = [upper_bounds(e, 5) for e in symbols]
        floor = max(floor, *(attainable(e, b) for e, b in zip(symbols, bounds)))
    n = len(order)
    fronts = [best_half(g, b, floor) for g, b in zip(annotated, bounds)]
    states = [{((0, 1),): (1, (0,))}] * 2
    sizes = [1, 1]
    lo, hi = 0, n
    while lo < hi:
        side = int(sizes[0] > sizes[1])
        for _ in range(6):
            states[side] = next(fronts[side])
            lo += 1 - side
            hi -= side
            if lo == hi or len(layers[hi if side else lo]) == 1:
                break
        sizes[side] = sum(map(len, states[side]))
    width = len(graph[lo]) if lo < n else 1
    return peak_join(list(states[0].items()), list(states[1].items()), width)


def many_classes(graph, order, lines, shifts, layers, caps, suffix):
    """For large partitions use three smaller problems. Pairs need only two
    simultaneous paths. Class counts need path counts capped at two. Exact
    multiplicities are needed only for messages that could be largest.
    """
    ways, pairs = moments(graph, order, lines)
    messages, singles = count_classes(layers, caps, suffix, order, lines)
    largest, winners, first = peak_classes(graph, order, lines, shifts, layers)
    return ways, [messages, singles, largest, winners, pairs], first


def customer_advice(graph, order, lines, shifts, layers, caps, suffix):
    # Direct counting is sufficient when all choices are distinguishable or
    # when all choices on every line are hidden.
    revealed = hidden = True
    for layer, key in zip(graph, order):
        rule = lines[key].get('print', LABELS)
        choices = {c for edges in layer for c, _ in edges}
        distinct = len({rule[c] for c in choices})
        revealed &= distinct == len(choices)
        hidden &= distinct == 1
    if revealed or hidden:
        counts, first = [1], [0]
        for key, layer in zip(reversed(order), reversed(graph)):
            counts = [sum(counts[child] for c, child in edges) for edges in layer]
            first = [min(first[child] | (c << shifts[key]) for c, child in edges)
                     for edges in layer]
        n = counts[0]
        advice = [n, n, 1, n, 0] if revealed else [1, int(n == 1), n, 1, n * (n - 1) // 2]
        return n, advice, first[0]

    # Grow both halves, expanding the smaller set of weighted states.
    initial = {((0, 1),): [1, 1, 1, 1, 1, 1, (0,)]}
    fronts = [initial, initial]
    scans = (messages_from(graph, order, lines, shifts),
             messages_from(reversed_graph(graph), order[::-1], lines, shifts))
    sizes = [1, 1]
    # Switching methods only changes resource use. Both count exactly.
    for _ in order:
        side = int(sizes[0] > sizes[1])
        fronts[side] = next(scans[side])
        sizes[side] = sum(map(len, fronts[side]))
        if sizes[side] > 35000:
            del scans, fronts
            return many_classes(graph, order, lines, shifts, layers, caps, suffix)
    left, right = [list(side.items()) for side in fronts]
    if len(left) * len(right) > 500_000 and min(sizes) > 100:
        return many_classes(graph, order, lines, shifts, layers, caps, suffix)
    return join_small(left, right)


def settle(book, day, priority, prior):
    live = instruments(book, day)
    rows, options, caps = assess(book, day, prior, live)
    lines = book['lines']
    order, support = card_constraints(lines, options, live['bond'])
    layers = guarantees(order, support, options)
    order, layers = arrange(order, layers, lines)
    optimum, suffix = costs_and_exposures(layers, caps, order, rows)
    graph = optimal_graph(layers, suffix, caps)
    shifts = {k: 2 * i for i, k in enumerate(reversed(priority))}
    ways, advice, vector = customer_advice(graph, order, lines, shifts, layers, caps, suffix)
    used = [0, 0]
    for key, row in rows.items():
        c = (vector >> shifts[key]) & 3
        o = next(opt for opt in options[key] if opt.label == c)
        net = o.duty - o.refund
        row.update(permit=LABELS[c], strip=o.k + o.r, duty=o.duty, refund=o.refund,
                   net=net, change=net - prior.get(key, {}).get('net', 0))
        used[0] += o.k
        used[1] += o.r
    totals = [sum(row[f] for row in rows.values())
              for f in ('border', 'taxable', 'duty', 'refund', 'net', 'change')]
    return dict(day=day, rows=rows, ways=ways, advice=advice, used=used,
                churn=optimum % BASE, totals=totals)


def close(book):
    facts = book['facts']
    priority = sorted(facts, key=lambda k: (facts[k][2], k.split('/')[0], facts[k][0], k))
    receipts = defaultdict(int)
    for day, amount in book['cash']:
        receipts[day] += amount
    deposit = late = 0
    filings, lots = [], []
    prior = {}
    for day in range(1, book['filings'][-1] + 1):
        deposit += receipts[day]
        if day in book['filings']:
            filing = settle(book, day, priority, prior)
            prior = filing['rows']
            for key in priority:
                credit = -prior[key]['change']
                if credit <= 0:
                    continue
                for lot in reversed(lots):
                    if lot[0] == key:
                        paid = min(lot[2], credit)
                        credit -= paid
                        lot[2] -= paid
                        if not credit:
                            break
                deposit += credit
            for key in priority:
                debit = prior[key]['change']
                if debit > 0:
                    lots.append([key, day, debit])
        for lot in lots:
            if not deposit:
                break
            paid = min(lot[2], deposit)
            deposit -= paid
            lot[2] -= paid
        lots = [lot for lot in lots if lot[2]]
        overdue = sum(value for _, raised, value in lots if day - raised >= 3)
        late += nearest(overdue * 7, 10000)
        if day in book['filings']:
            filing.update(open=[lot.copy() for lot in lots], deposit=deposit, late=late)
            filings.append(filing)
    return {'filings': filings}


if __name__ == '__main__':
    json.dump(close(json.load(sys.stdin)), sys.stdout, separators=(',', ':'))
