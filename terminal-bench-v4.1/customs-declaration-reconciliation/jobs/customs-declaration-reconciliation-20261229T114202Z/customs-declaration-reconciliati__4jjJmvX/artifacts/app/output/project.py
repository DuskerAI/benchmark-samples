"""Additional passes for very large sets of tied customer messages.

Measure support, collisions and the maximum separately so irrelevant
differences between path counts can be collapsed early in each pass.
"""
from collections import defaultdict
import numpy as np


def flip(edges):
    dst = [[] for _ in range(1 + max(t for row in edges for _, t, _ in row))]
    for i, row in enumerate(edges):
        for s, t, d in row:
            dst[t].append((s, i, d))
    return dst


def stepcounts(groups, stage):
    """Keep bitsets for nodes with at least one and at least two paths.

    These suffice to tell whether a message occurs once or more. Build a
    lookup for blocks of eight source nodes at a time.
    """
    outputs = defaultdict(lambda: defaultdict(lambda: [(0, 0)] * 256))
    for node, row in enumerate(stage):
        q, h = divmod(node, 8)
        for symbol, t, _ in row:
            table = outputs[symbol][q]
            a, b = table[1 << h]
            table[1 << h] = a | (1 << t), b | (a & (1 << t))
    following = defaultdict(int)
    for blocks in outputs.values():
        for table in blocks.values():
            for h in range(8):
                v, w = table[1 << h]
                if v:
                    for j in range(1, 1 << h):
                        a, b = table[j]
                        table[(1 << h) + j] = a | v, b | w | (a & v)
                else:
                    table[1 << h:2 << h] = table[:1 << h]
        items = [(k * 8, table) for k, table in blocks.items()]
        for (one, two), count in groups.items():
            x = y = 0
            for sh, table in items:
                v, w = table[(one >> sh) & 255]
                if v:
                    y |= w | table[(two >> sh) & 255][0] | (x & v)
                    x |= v
            if x:
                following[x, y] += count
    return following


def meetcounts(layers):
    left, right = 0, len(layers)
    front = back = {(1, 0): 1}
    while left < right:
        if len(front) <= max(len(back), 200):
            front = stepcounts(front, layers[left])
            left += 1
        else:
            right -= 1
            back = stepcounts(back, flip(layers[right]))
    return joincounts(front, back)


def indices(bits):
    while bits:
        bit = bits & -bits
        yield bit.bit_length() - 1
        bits ^= bit


def joincounts(front, back):
    if len(back) < len(front):
        front, back = back, front
    # One integer represents a subset of suffix groups. Index them by
    # shared vertex, multiplicity and bits of their message counts.
    seen, multi, weights = defaultdict(int), defaultdict(int), defaultdict(int)
    for j, ((a, t), n) in enumerate(back.items()):
        bit = 1 << j
        for k in indices(a):
            seen[k] |= bit
        for k in indices(t):
            multi[k] |= bit
        for k in indices(n):
            weights[k] |= bit
    full = (1 << len(back)) - 1
    totals = {0: 0, full: sum(back.values())}

    def mass(a):
        if a in totals:
            return totals[a]
        return sum((a & mask).bit_count() << k for k, mask in weights.items())

    total = ones = 0
    for (a, t), n in front.items():
        more = 0
        for k in indices(t):
            more |= seen[k]
            if more == full:
                break
        match = more
        if more != full:
            for k in indices(a ^ t):
                more |= multi[k] | (match & seen[k])
                match |= seen[k]
                if more == full:
                    break
        total += n * mass(match)
        ones += n * mass(match ^ more)
    return total, ones


def summaries(layers):
    """Count ordered pairs with the same message on the product graph.

    Each action digit occurs at most once per vertex. This lets us add
    the counts for an action pair with one indexed matrix operation.
    """
    pairs = np.array([[1]], np.int64)
    ways = [1]
    for stage in reversed(layers):
        ways = [sum(ways[j] for s, j, d in row) for row in stage]
        if pairs.dtype != object and max(ways) >= 1 << 31:
            pairs = pairs.astype(object)
        matrix = np.zeros((len(stage), len(stage)), pairs.dtype)
        columns = defaultdict(lambda: defaultdict(list))
        for i, row in enumerate(stage):
            for symbol, j, digit in row:
                columns[symbol][digit].append((i, j))
        for choices in columns.values():
            moves = [tuple(map(np.asarray, zip(*c))) for c in choices.values()]
            for x, u in moves:
                for y, v in moves:
                    matrix[x[:, None], y] += pairs[u[:, None], v]
        pairs = matrix
    return ways[0], (int(pairs[0, 0]) - ways[0]) // 2


def tighten(layers):
    """Upper bound on the largest possible suffix class at each vertex.

    Keep an explicit common message over a sliding window. Beyond the
    window each branch may maximize independently. Forgetting a symbol
    takes a maximum, so dropping it can only raise the bound.
    """
    bounds = [[1]]
    a = np.ones((1, 1), np.int64)
    tail = []
    for edges in reversed(layers):
        symbols = {s for row in edges for s, _, _ in row}
        while tail and a.shape[1] * len(symbols) > min(768, 600000 // len(edges)):
            a = a.reshape(len(a), -1, tail.pop()).max(2)
        if a.dtype != object and int(a.max()) >= 2**60:
            a = a.astype(object)
        nxt = np.zeros((len(edges), len(symbols), a.shape[1]), a.dtype)
        lookup = {s: i for i, s in enumerate(sorted(symbols))}
        for i, row in enumerate(edges):
            for symbol, t, _ in row:
                nxt[i, lookup[symbol]] += a[t]
        tail.insert(0, len(symbols))
        a = nxt.reshape(len(edges), -1)
        bounds.append(a.max(1).tolist())
    return bounds[::-1]


def largest(layers, step):
    bounds = tighten(layers)
    initial = {((0, 1),): (1, 1, 1, 1, 1, 1, {0: 0})}
    # First find a feasible class size for pruning. The second pass
    # includes every prefix that can still reach at least this size.
    cutoff = None
    for trial in (True, False):
        groups = initial
        for stage, bound in zip(layers, bounds[1:]):
            def upper(item):
                distribution, stats = item
                return stats[4] * sum(bound[node] * count for node, count in distribution)
            groups = step(groups, stage)
            if trial:
                if len(groups) > 32:
                    groups = dict(sorted(groups.items(), key=upper, reverse=True)[:32])
            else:
                groups = {d: g for d, g in groups.items() if upper((d, g)) >= cutoff}
        cutoff, number, words = groups[((0, 1),)][4:]
    return cutoff, number, words[0]


def measure(graph, lines, order, shifts, step):
    layers = []
    for k, level in zip(order, graph):
        symbols = lines[k].get('print', 'KR-')
        layers.append([[(symbols[j], dest, j << shifts[k])
                        for j, dest in enumerate(row) if dest >= 0]
                       for row in level])
    count, singles = meetcounts(layers)
    high, winners, code = largest(layers, step)
    ways, pairs = summaries(layers)
    return ways, [count, singles, high, winners, pairs], code
