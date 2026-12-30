"""Exact optimization of strips, guarantees and printed advice."""
from collections import defaultdict
from math import gcd
import numpy as np


# At most 96 units claimed in either filing, so churn is at most 192.
# With the book limits, the combined score stays below 2**62.
SCALE = 256
INF = 1 << 62


def guarantees(lines, choices, cards):
    """Make card masks and put independent components in a convenient order."""
    cover = {k: [0, 0, 0] for k in lines}
    neighbors = {k: set() for k in lines}
    for i, card in enumerate(cards):
        beneficiaries = []
        for k, labels in card['covers'].items():
            valid = False
            for label in labels:
                j = 'KR'.index(label)
                if j in choices[k]:
                    cover[k][j] |= 1 << i
                    valid = True
            if valid:
                beneficiaries.append(k)
        for k in beneficiaries[1:]:
            neighbors[k].add(beneficiaries[0])
            neighbors[beneficiaries[0]].add(k)

    # Restrict full ID order to each connected component. Moving a whole
    # component cannot increase the number of cards crossing a cut.
    components = []
    visited = set()
    for k in sorted(lines):
        if k in visited:
            continue
        group = []
        stack = [k]
        while stack:
            v = stack.pop()
            if v not in visited:
                visited.add(v)
                group.append(v)
                stack.extend(neighbors[v])
        group.sort()
        components.append(group)

    def group_key(group):
        distinct = 0
        hidden = 0
        for k in group:
            symbols = lines[k].get('print', 'KR-')
            n = len({symbols[j] for j in choices[k]})
            distinct += n - 1
            hidden += len(choices[k]) - n
        # Handle fully revealing lines early, before splitting a message
        # across multiple possible capacities. Opaque lines can go last.
        pattern = tuple(tuple(symbols.index(c) for c in symbols)
                        for symbols in (lines[k].get('print', 'KR-') for k in group))
        return (hidden != 0, not distinct, -distinct, len(group), pattern)

    components.sort(key=group_key)
    order = [k for group in components for k in group]
    future = {}
    mask = 0
    for k in reversed(order):
        future[k] = mask
        mask |= cover[k][0] | cover[k][1]
    return order, cover, future


def advance(state, support, future):
    """All minimal used-card sets for one prefix of label choices.

    A matching using a superset of another matching's live cards never
    enables an extra continuation. Expiring cards can be forgotten.
    """
    masks = set()
    for used in state:
        if support is None:
            masks.add(used & future)
            continue
        free = support & ~used
        if free & ~future:
            masks.add(used & future)
        else:
            base = used & future
            while free:
                bit = free & -free
                masks.add(base | bit)
                free -= bit
    if 0 in masks:
        return (0,)
    if len(masks) < 2:
        return tuple(masks)
    kept = []
    for m in sorted(masks, key=lambda v: (v.bit_count(), v)):
        if not any(m & k == k for k in kept):
            kept.append(m)
    return tuple(kept)


def step_cost(choice, prior):
    old, new = prior.get('strip', 0), choice['strip']
    change = (abs(new - old) if prior.get('permit', '-') == choice['permit']
              else max(old, new))
    return choice['net'] * SCALE + change


def optimal_graph(order, lines, rows, choices, previous, caps, cover, future):
    """Find the optimum and forced costs, then retain just the tied paths.

    Each state has one table indexed by exact K and R usage. All card
    assignments for a choice prefix lead to a single state.
    """
    shape = tuple(cap + 1 for cap in caps)
    zero = np.full(shape, INF, dtype=np.int64)
    zero[0, 0] = 0
    prefixes = [[zero]]
    states = [(0,)]
    stages = []
    for k in order:
        moves = []
        for j, c in choices[k].items():
            support = cover[k][j] if j < 2 and lines[k].get('bonded') else None
            if support == 0:
                continue
            dk = c['strip'] if j == 0 else 0
            dr = c['strip'] if j == 1 else 0
            a = (slice(0, shape[0] - dk), slice(0, shape[1] - dr))
            b = (slice(dk, None), slice(dr, None))
            moves.append((j, support, step_cost(c, previous.get(k, {})), a, b))

        after, ids, stage = [], {}, []
        for state, before in zip(states, prefixes[-1]):
            edges = []
            for j, support, cost, a, b in moves:
                dest = advance(state, support, future[k])
                if not dest:
                    continue
                if dest not in ids:
                    ids[dest] = len(after)
                    after.append(np.full(shape, INF, dtype=np.int64))
                target = ids[dest]
                view = after[target][b]
                np.minimum(view, before[a] + cost, out=view)
                edges.append((j, target, cost, a, b))
            stage.append(edges)
        stages.append(stage)
        prefixes.append(after)
        states = list(ids)

    final = prefixes.pop()
    optimum = int(min(m.min() for m in final))
    suffix = [np.zeros(shape, np.int64) for m in final]
    nodes = [np.zeros(shape, np.int32) for m in final]
    graph = []
    for k in reversed(order):
        prefix = prefixes.pop()
        stage = stages.pop()
        forced = [INF] * 3
        costs, codes = [], []
        # Intern identical triples of children. A node represents the
        # set of suffix choice vectors completing an optimal declaration.
        table = {}
        for before, edges in zip(prefix, stage):
            best = np.full(shape, INF, np.int64)
            children = {}
            for j, target, cost, a, b in edges:
                tail = suffix[target][b] + cost
                np.minimum(best[a], tail, out=best[a])
                full = before[a] + tail
                low = int(full.min())
                forced[j] = min(forced[j], low)
                if low == optimum:
                    ii, jj = np.nonzero(full == optimum)
                    nxt = nodes[target][b][ii, jj]
                    for x, y, child in zip(ii.tolist(), jj.tolist(), nxt.tolist()):
                        children.setdefault((x, y), [-1, -1, -1])[j] = child
            costs.append(best)
            node = np.full(shape, -1, np.int32)
            for cell, outgoing in children.items():
                node[cell] = table.setdefault(tuple(outgoing), len(table))
            codes.append(node)
        suffix, nodes = costs, codes
        rows[k]['exposure'] = [None if v == INF else v // SCALE - optimum // SCALE
                               for v in forced]
        graph.append(list(table))
    graph.reverse()
    return optimum, graph


def extend(groups, counts, best, stats):
    """Combine different messages with proportional path counts.

    The common factor multiplies all future class sizes. Store its first
    two moments, the number of factors equal to one and its maximum. Only
    prefixes at that maximum can win a later tie for this distribution.
    """
    factor = gcd(*counts.values())
    key = tuple(sorted((v, n // factor) for v, n in counts.items()))
    number, singles, total, squares, high, winners, _ = stats
    singles = singles if factor == 1 else 0
    total *= factor
    squares *= factor * factor
    high *= factor
    current = groups.get(key)
    if current is not None:
        count, ones, mass, moment, peak, ties, saved = current
        number += count
        singles += ones
        total += mass
        squares += moment
        if peak > high:
            high, winners, best = peak, ties, saved
        elif peak == high:
            winners += ties
            for v in best:
                if saved[v] < best[v]:
                    best[v] = saved[v]
    groups[key] = number, singles, total, squares, high, winners, best


def by_node(items):
    index = defaultdict(list)
    for i, (distribution, _) in enumerate(items):
        for node, count in distribution:
            index[node].append((i, count))
    grouped = {}
    for node, pairs in index.items():
        ix, values = zip(*pairs)
        grouped[node] = np.array(ix, np.intp), values, max(values)
    return grouped


def overlaps(left, right, f, b):
    """Compute the dot products of two batches of sparse distributions."""
    shared = f.keys() & b.keys()
    bound = sum(f[i][2] * b[i][2] for i in shared)
    dtype = np.int64 if bound < INF else object
    matrix = np.zeros((len(left), len(right)), dtype=dtype)
    for node in shared:
        x, vx, _ = f[node]
        y, vy, _ = b[node]
        matrix[x[:, None], y] += np.multiply.outer(np.asarray(vx, dtype), np.asarray(vy, dtype))
    return matrix


def weighted(matrix, lhs, rhs, power=1):
    """Exact weighted sum of matrix entries or their squares.

    Keep the short dot products in machine integers whenever safe. Split
    large weights into limbs, then accumulate the results in Python.
    """
    bits = int(matrix.max()).bit_length()
    if not bits or not max(rhs) or not max(lhs):
        return 0
    if power == 2 and bits * 2 + len(rhs).bit_length() > 53 and matrix.dtype != object:
        # Expand the square with smaller coefficients when a direct
        # row sum could overflow a machine integer.
        shift = (bits + 1) // 2
        low = matrix & ((1 << shift) - 1)
        high = matrix >> shift
        return (weighted(low, lhs, rhs, 2)
                + (weighted(low * high, lhs, rhs) << (shift + 1))
                + (weighted(high, lhs, rhs, 2) << (shift * 2)))
    if power == 2:
        matrix = matrix * matrix
        bits *= 2
    limit = 62 - bits - len(rhs).bit_length()
    if limit < 8 or matrix.dtype == object:
        product = matrix @ np.asarray(rhs, object)
        return sum(x * y for x, y in zip(product, lhs))
    result = 0
    mask = (1 << limit) - 1
    for shift in range(0, max(rhs).bit_length(), limit):
        part = np.asarray([(v >> shift) & mask for v in rhs], np.int64)
        product = matrix @ part
        result += sum(x * y for x, y in zip(product.tolist(), lhs)) << shift
    return result


def join(front, back):
    """Concatenate messages at a cut through the graph.

    The number of completions at each compatible node is the product of
    prefix and suffix counts. A pair of messages is a unique full message.
    """
    if len(front) < len(back):
        front, back = back, front
    first, second = list(front.items()), list(back.items())
    number = singles = ways = squares = high = winners = 0
    word = None
    width = min(len(second), 4000)
    height = max(1, 2000000 // width)
    columns = []
    for pos in range(0, len(second), width):
        right = second[pos:pos + width]
        columns.append((right, by_node(right), list(zip(*(stats for _, stats in right)))))
    for start in range(0, len(first), height):
        left = first[start:start + height]
        l = list(zip(*(stats for _, stats in left)))
        f = by_node(left)
        for right, b_index, r in columns:
            d = overlaps(left, right, f, b_index)
            if not d.any():
                continue
            number += weighted(d > 0, l[0], r[0])
            singles += weighted(d == 1, l[1], r[1])
            ways += weighted(d, l[2], r[2])
            squares += weighted(d, l[3], r[3], 2)
            bound = int(d.max()) * max(l[4]) * max(r[4])
            if bound < high:
                continue
            dtype = np.int64 if bound < INF else object
            peaks = np.multiply.outer(np.asarray(l[4], dtype), np.asarray(r[4], dtype)) * d
            largest = int(peaks.max())
            if largest < high:
                continue
            if largest > high:
                high = largest
                winners = 0
                word = None
            top = peaks == largest
            winners += weighted(top, l[5], r[5])
            for i, j in zip(*top.nonzero()):
                a, b = l[6][i], r[6][j]
                best = min(a[t] | b[t] for t in a.keys() & b.keys())
                if word is None or best < word:
                    word = best
    return ways, [number, singles, high, winners, (squares - ways) // 2], word


def step(groups, edges):
    following = {}
    for distribution, stats in groups.items():
        printed = {}
        prefix = stats[-1]
        for node, multiplicity in distribution:
            prior = prefix[node]
            for symbol, child, digit in edges[node]:
                if symbol not in printed:
                    printed[symbol] = ({}, {})
                counts, best = printed[symbol]
                word = prior | digit
                if child not in counts:
                    counts[child] = multiplicity
                    best[child] = word
                else:
                    counts[child] += multiplicity
                    if word < best[child]:
                        best[child] = word
        for counts, best in printed.values():
            extend(following, counts, best, stats)
    return following


def partition(graph, lines, order, shifts):
    """Count advice classes by reading printed symbols on the tied graph.

    Each normalized distribution gives the relative numbers of paths at
    the nodes for one fixed message prefix (or suffix). The two-bit digits
    in a lexical code are in filing priority order, independent of the
    order in which the graph levels are visited.
    """
    front = back = {((0, 1),): (1, 1, 1, 1, 1, 1, {0: 0})}
    left, right = 0, len(graph)
    nf = nb = 1
    limit = 100000 if max(map(len, graph)) <= 200 else 350000
    while left < right:
        # For a large set of prefixes, work from the other end as well.
        reverse = nf > max(8000, nb) and nf > len(front)
        i = right - 1 if reverse else left
        k = order[i]
        symbols = lines[k].get('print', 'KR-')
        digits = [j << shifts[k] for j in range(3)]
        edges = defaultdict(list)
        for v, outgoing in enumerate(graph[i]):
            for j, child in enumerate(outgoing):
                if child >= 0:
                    src, dst = (child, v) if reverse else (v, child)
                    edges[src].append((symbols[j], dst, digits[j]))
        if reverse:
            back = step(back, edges)
            right -= 1
            nb = sum(map(len, back))
        else:
            front = step(front, edges)
            left += 1
            nf = sum(map(len, front))
        if nf + nb > limit or len(front) * len(back) > 40000000:
            # Separate the statistics if retaining all of the exact
            # message distributions together would be expensive.
            from project import measure
            del front, back
            return measure(graph, lines, order, shifts, step)
    if right < len(graph):
        return join(front, back)
    number, singles, ways, squares, high, winners, best = front[((0, 1),)]
    advice = [number, singles, high, winners, (squares - ways) // 2]
    return ways, advice, best[0]


def settle(lines, rows, choices, previous, priority, caps, cards):
    order, cover, future = guarantees(lines, choices, cards)
    score, graph = optimal_graph(order, lines, rows, choices, previous, caps, cover, future)
    shifts = {k: 2 * i for i, k in enumerate(reversed(priority))}
    ways, advice, word = partition(graph, lines, order, shifts)
    for k in order:
        j = (word >> shifts[k]) & 3
        rows[k].update(choices[k][j])
    return dict(churn=score % SCALE, ways=ways, advice=advice)
