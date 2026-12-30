"""South Quay. Reconstruct a book at every filing from its facts and notices."""

from collections import defaultdict
from heapq import nlargest
from math import gcd
import json
import sys


LABELS = "KR-"
TOTALS = ("border", "taxable", "duty", "refund", "net", "change")


def rounded(num, den):
    """Round a ratio to the nearest integer, with ties to even."""
    whole, rem = divmod(num, den)
    return whole + (2 * rem > den or (2 * rem == den and whole % 2))


def instruments(book, day):
    current = {}
    for n in book["notices"]:
        if n["posted"] > day or n["status"] in ("draft", "rejected"):
            continue
        key = n["key"]
        if key not in current or n["rev"] > current[key]["rev"]:
            current[key] = n
    live = defaultdict(list)
    for n in current.values():
        if n["status"] == "accepted":
            live[n["type"]].append(n)
    for kind in ("fx", "tariff", "proof", "price"):
        live[kind].sort(key=lambda n: (n["rank"], n["posted"], n["key"]), reverse=True)
    return live


def select(options, date, **filters):
    for n in options:
        if n["from"] <= date <= n["to"] and all(n[k] in v for k, v in filters.items()):
            return n
    return {}


def merchandise(key, line, n, landed, live):
    price = select(live["price"], landed, line=(key,)).get("value", line["price"])
    amount = 0 if line["kind"] == "warranty" else price * n
    if line["kind"] in ("exchange", "warranty"):
        start = 0
        for end, value in line["runs"]:
            amount += (min(n, end) - start) * value
            if end >= n:
                break
            start = end
    for rb in live["rebate"]:
        if rb["line"] == key:
            amount -= rb["each"] * max(0, min(n, rb["hi"]) - rb["lo"] + 1)
    return max(0, amount)


def allocate(rows, facts, name, total, weights):
    if not sum(weights.values()):
        weights = dict.fromkeys(weights, 1)
    divisor = sum(weights.values())
    order = []
    left = total
    for key, w in weights.items():
        share, rem = divmod(total * w, divisor)
        rows[key][name] = share
        left -= share
        order.append((-rem, facts[key][0], key))
    for _, _, key in sorted(order)[:left]:
        rows[key][name] += 1


def returns(key, fact, notices, day):
    _, n, landed, grade, seal = fact
    credit = set()
    if grade != "X":
        for ret in notices:
            if ret["line"] != key or not landed <= ret["out"] <= min(day, landed + 14):
                continue
            if ret["mode"] == "recall" or (ret["mode"] == "export" and seal):
                credit.update(range(ret["lo"], min(n, ret["hi"]) + 1))
    return credit


def charge(n, taxable, rate, credit, strip, cut):
    base = rounded(taxable * strip, n)
    head = rounded(base * max(0, rate - cut), 10000)
    tail = rounded((taxable - base) * rate, 10000)
    refund = 0
    for ordinal in credit:
        if ordinal <= strip:
            j, length, duty = ordinal, strip, head
        else:
            j, length, duty = ordinal - strip, n - strip, tail
        refund += rounded(duty * j, length) - rounded(duty * (j - 1), length)
    return head + tail, refund


def assessment(book, day, live, previous):
    lines, facts, ships = book["lines"], book["facts"], book["sailings"]
    ship = {k: k.split("/")[0] for k in lines}
    rows, options = {}, {}
    totals = defaultdict(int)
    weights = defaultdict(dict)
    for k, line in lines.items():
        _, n, landed, grade, _ = facts[k]
        amount = merchandise(k, line, n, landed, live)
        rows[k] = {"merch": amount}
        weights[ship[k]][k] = n * line["mass"]
        if grade != "X":
            totals[ship[k], line["family"], line["origin"]] += n
    for s, masses in weights.items():
        allocate(rows, facts, "freight", ships[s]["freight"], masses)
        values = {k: rows[k]["merch"] for k in masses}
        allocate(rows, facts, "insurance", ships[s]["insurance"], values)

    permits = {n["name"]: n for n in live["permit"]}
    caps = [permits.get(a, {}).get("cap", 0) for a in "KR"]
    for k, line in lines.items():
        row = rows[k]
        _, n, landed, grade, seal = facts[k]
        s = ship[k]
        family, origin = line["family"], line["origin"]
        fx = select(live["fx"], landed, currency=(ships[s]["currency"],))
        total = row["merch"] + row["freight"] + row["insurance"]
        border = rounded(total * fx["num"], fx["den"])
        taxable = {"C": border, "W": rounded(3 * border, 5), "X": 0}[grade]
        tariff = select(live["tariff"], landed, family=(family,))
        large = totals[s, family, origin] >= tariff["threshold"]
        code, rate = tariff["large" if large else "small"]
        proof = select(live["proof"], landed, origin=(origin,), family=(family, "*"))
        credit = returns(k, facts[k], live["return"], day)
        row.update(border=border, taxable=taxable, code=code, proof=proof.get("key"),
                   returns=len(credit))
        old = previous.get(k, {})
        old_length = old.get("strip", 0)
        choices = {}
        for a, label in enumerate(LABELS):
            strip = cut = 0
            if a < 2:
                if label not in permits or label not in proof.get("allows", ""):
                    continue
                if grade == "X" or (a == 0 and not seal) or (a == 1 and grade != "C"):
                    continue
                permit = permits[label]
                strip = min(n, line["lot"], permit["limit"])
                if strip > caps[a]:
                    continue
                cut = permit["cut"]
            duty, refund = charge(n, taxable, rate, credit, strip, cut)
            if label == old.get("permit", "-"):
                churn = abs(strip - old_length)
            else:
                churn = max(strip, old_length)
            choices[a] = (strip, duty, refund, churn)
        options[k] = choices
    return rows, options, caps


# Each guarantee state represents all possible assignments for a fixed prefix
# of permit labels. Keep only minimal sets of already used, still relevant cards.
def advance(state, need, future):
    masks = set()
    for used in state:
        available = need & ~used
        if not need or available & ~future:
            masks.add(used & future)
        else:
            while available:
                card = available & -available
                masks.add((used & future) | card)
                available -= card
    if not masks:
        return None
    if 0 in masks:
        return (0,)
    result = []
    for mask in sorted(masks):
        if not any(mask & other == other for other in result):
            result.append(mask)
    return tuple(result)


def guarantee_graph(lines, options, cards):
    # Independent components can be processed in any order. Keep the register
    # order within each component to respect the bound on overlapping cards.
    support = {k: [0, 0, 0] for k in lines}
    for j, card in enumerate(cards):
        for k, labels in card["covers"].items():
            for a in (0, 1):
                if a in options[k] and LABELS[a] in labels:
                    support[k][a] |= 1 << j
    for k, line in lines.items():
        if line.get("bonded"):
            for a in (0, 1):
                if not support[k][a]:
                    options[k].pop(a, None)
    parent = {k: k for k in lines}

    def find(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    owner = {}
    for k, (ka, ra, _) in support.items():
        mask = ka | ra
        while mask:
            bit = mask & -mask
            parent[find(k)] = find(owner.setdefault(bit, k))
            mask -= bit
    groups = defaultdict(list)
    for k in sorted(lines):
        groups[find(k)].append(k)

    def group_order(group):
        # Resolve fully informative print positions before hidden positions.
        kinds = []
        for k in group:
            symbols = lines[k].get("print", LABELS)
            kind = tuple(symbols.index(symbols[a]) for a in options[k])
            kinds.append((len(kind) - len(set(kind)), kind,
                          tuple(opt[0] for opt in options[k].values())))
        return min(kinds), len(group)

    order = [k for group in sorted(groups.values(), key=group_order) for k in group]
    future = [0] * (len(order) + 1)
    for i in reversed(range(len(order))):
        ka, ra, _ = support[order[i]]
        future[i] = future[i + 1] | ka | ra

    layers = []
    states = {(0,): 0}
    for i, k in enumerate(order):
        next_states, layer = {}, []
        for state in states:
            edges = [-1] * 3
            for a in options[k]:
                dest = advance(state, support[k][a], future[i + 1])
                if dest is not None:
                    edges[a] = next_states.setdefault(dest, len(next_states))
            layer.append(edges)
        layers.append(layer)
        states = next_states

    # Merge states admitting identical suffixes. In particular, multiple
    # guarantees for the same claim never generate separate claim paths.
    renumber = [0] * len(states)
    for i in reversed(range(len(order))):
        index = {}
        renumber = [index.setdefault(tuple(-1 if j < 0 else renumber[j] for j in row),
                                     len(index)) for row in layers[i]]
        layers[i] = list(index)
    return order, layers


# Churn is bounded by 60 lines of at most 100 units. Packing the two
# criteria in one integer preserves their lexicographic comparison.
SCALE = 8192
INF = 10**40


def optimal_graph(order, guarantees, options, caps, rows):
    """Return the reduced graph of all paths tied on cost and churn.

    A node records the guarantee state and the capacity used for each
    permit. A cheapest prefix and cheapest suffix through any given arc
    provide the cost of forcing its label at that position.
    """
    transitions = []
    for key, layer in zip(order, guarantees):
        edges = []
        for children in layer:
            choices = []
            for label, target in enumerate(children):
                if target < 0:
                    continue
                length, duty, refund, churn = options[key][label]
                dk = length if label == 0 else 0
                dr = length if label == 1 else 0
                cost = (duty - refund) * SCALE + churn
                choices.append((label, target, dk, dr, cost))
            edges.append(choices)
        transitions.append(edges)

    kmax, rmax = caps
    prefixes = [{(0, 0, 0): 0}]
    for layer in transitions:
        new = {}
        for (state, k, r), before in prefixes[-1].items():
            for _, child, dk, dr, value in layer[state]:
                if k + dk > kmax or r + dr > rmax:
                    continue
                dest = child, k + dk, r + dr
                cost = before + value
                if cost < new.get(dest, INF):
                    new[dest] = cost
        prefixes.append(new)

    opt = min(prefixes[-1].values())
    suffix = dict.fromkeys(prefixes.pop(), 0)
    next_nodes = suffix
    graph = [None] * len(order)
    for i in reversed(range(len(order))):
        layer = transitions[i]
        forced = [INF] * 3
        costs, nodes, index = {}, {}, {}
        for source, before in prefixes.pop().items():
            state, k, r = source
            best = INF
            children = None
            for label, child, dk, dr, value in layer[state]:
                if k + dk > kmax or r + dr > rmax:
                    continue
                dest = child, k + dk, r + dr
                after = value + suffix[dest]
                if after < best:
                    best = after
                total = before + after
                if total < forced[label]:
                    forced[label] = total
                if total == opt:
                    if children is None:
                        children = [-1] * 3
                    children[label] = next_nodes[dest]
            costs[source] = best
            if children is not None:
                nodes[source] = index.setdefault(tuple(children), len(index))
        rows[order[i]]["exposure"] = [
            None if x == INF else x // SCALE - opt // SCALE for x in forced
        ]
        graph[i] = list(index)
        suffix, next_nodes = costs, nodes
    return graph, opt % SCALE


def regroup(order, graph, lines):
    """Group the outgoing arcs of the optimal graph by printed symbol."""
    for k, layer in zip(order, graph):
        text = lines[k].get("print", "KR-")
        groups = [[a for a in range(3) if text[a] == s] for s in dict.fromkeys(text)]
        yield [tuple(tuple(row[a] for a in group if row[a] >= 0) for group in groups)
               for row in layer]


def support(layers):
    """Count supported messages and those supported just once.

    Project the suffix choices to print symbols using a decision diagram
    with terminals 0, 1 and 2 (two or more). When several choices print
    alike, add their diagrams pointwise, saturating at the last terminal.
    """
    def add(x, y):
        return min(2, x + y)

    roots = [1]
    diagrams = []
    for layer in reversed(layers):
        diagram = [(0,) * len(layer[0])]
        index = {diagram[0]: 0}
        diagrams.append(diagram)

        def intern(children, table=index, nodes=diagram):
            if children not in table:
                table[children] = len(nodes)
                nodes.append(children)
            return table[children]

        current = []
        for row in layer:
            children = []
            for group in row:
                child = 0
                for j in group:
                    if not child:
                        child = roots[j]
                    else:
                        child = add(child, roots[j])
                children.append(child)
            current.append(intern(tuple(children)))
        roots = current
        previous = add

        def add(x, y, nodes=diagram, cache={}, merge=previous, put=intern):
            if x > y:
                x, y = y, x
            if not x:
                return y
            if (x, y) not in cache:
                cache[x, y] = put(tuple(merge(a, b) for a, b in zip(nodes[x], nodes[y])))
            return cache[x, y]

    # No more diagram additions are needed.
    del add, previous
    counts = [(0, 0), (1, 1), (1, 0)]
    for diagram in diagrams:
        counts = [(sum(counts[t][0] for t in children),
                   sum(counts[t][1] for t in children)) for children in diagram]
    return counts[roots[0]]


def dense_pairs(layers, ways):
    """Count ordered pairs in a dense matrix of path multiplicities.

    Each group of arcs M with the same symbol contributes M.T @ X @ M.
    Pack columns into big integers so a row addition handles all columns.
    Every prefix extends to a complete path, hence entries and all partial
    sums are bounded by ways squared. Transposition only moves bytes.
    """
    import numpy as np

    width = ((ways * ways).bit_length() + 7) // 8

    def apply(edges, vector, result):
        for destinations, value in zip(edges, vector):
            if value:
                for dest in destinations:
                    result[dest] += value

    rows = [1]
    for i, layer in enumerate(layers):
        n = len(layer)
        m = len(layers[i + 1]) if i + 1 < len(layers) else 1
        new = [0] * m
        for edges in zip(*layer):
            half = [0] * m
            apply(edges, rows, half)
            packed = b"".join(x.to_bytes(n * width, "little") for x in half)
            array = np.frombuffer(packed, dtype=f"V{width}").reshape(m, n)
            transposed = (int.from_bytes(row, "little") for row in array.T.copy())
            apply(edges, transposed, new)
        rows = new
    return rows[0]


def moments(layers):
    """Count paths and ordered pairs of paths that print alike."""
    counts = [1]
    for layer in reversed(layers):
        counts = [sum(counts[x] for group in row for x in group) for row in layer]

    # A single partially hidden print pattern usually keeps the matrix
    # sparse. Otherwise dense arithmetic can save many individual additions.
    cells = sum(len(layer) ** 2 for layer in layers)
    if (500000 < cells <= 160000000 and max(map(len, layers)) <= 2600
            and (cells < 3000000 or any(len(layer[0]) == 1 for layer in layers))):
        squares = dense_pairs(layers, counts[0])
        return counts[0], (squares - counts[0]) // 2

    pairs = {(0, 0): 1}
    for layer in layers:
        new = defaultdict(int)
        for (x, y), number in pairs.items():
            for left, right in zip(layer[x], layer[y]):
                for a in left:
                    for b in right:
                        # The continuation count is symmetric in the two nodes.
                        if a <= b:
                            new[a, b] += number
                        else:
                            new[b, a] += number
        pairs = new
    return counts[0], (pairs[0, 0] - counts[0]) // 2


def successors(vector, layer):
    branches = [defaultdict(int) for _ in layer[0]]
    for node, count in vector:
        for targets, branch in zip(layer[node], branches):
            for target in targets:
                branch[target] += count
    for branch in branches:
        if branch:
            yield tuple(sorted(branch.items()))


def bounds(layers):
    """Upper bound by allowing each node its own best continuation.

    A limited forward search supplies a feasible lower bound. Only the
    subsequent exhaustive search determines the answer.
    """
    upper = [[1]]
    for layer in reversed(layers):
        nxt = upper[-1]
        upper.append([max(sum(nxt[t] for t in dests) for dests in row)
                      for row in layer])
    upper.reverse()
    candidates = {((0, 1),)}
    for i, layer in enumerate(layers):
        nxt = upper[i + 1]
        children = {w for v in candidates for w in successors(v, layer)}
        candidates = nlargest(48, children, key=lambda w: sum(nxt[t] * m for t, m in w))
    return candidates[0][0][1], upper


def quota_bounds(order, graph, lines, lower):
    """Tighter bound if optimal paths use fixed numbers of K and R labels.

    Each position can have at most one symbol hiding multiple choices.
    Forgetting card and order constraints, the coefficients of the product
    of those groups bound the number of paths for each hidden K,R count.
    A remaining singleton just translates these coefficients.
    """
    totals = [(0, 0)]
    for layer in reversed(graph):
        new = []
        for row in layer:
            possible = {(totals[t][0] + (a == 0), totals[t][1] + (a == 1))
                        for a, t in enumerate(row) if t >= 0}
            if len(possible) != 1:
                return None
            new.append(possible.pop())
        totals = new
    kt, rt = totals[0]

    hidden, optional = [], set()
    for key, layer in zip(order, graph):
        text = lines[key].get("print", "KR-")
        groups = defaultdict(list)
        for a in range(3):
            if any(row[a] >= 0 for row in layer):
                groups[text[a]].append(a)
        group = tuple(max(groups.values(), key=len))
        hidden.append(group if len(group) > 1 else ())
        if len(group) > 1 and len(groups) > 1:
            optional.add(group)

    def polynomial(omit=None):
        poly = {(0, 0): 1}
        for group in hidden:
            if not group:
                continue
            if group == omit:
                omit = None
                continue
            nxt = defaultdict(int)
            for (k, r), count in poly.items():
                for a in group:
                    nxt[k + (a == 0), r + (a == 1)] += count
            poly = nxt
        return poly

    # Removing further groups cannot increase the largest coefficient.
    # Only specialize if a winning message has to use every hidden group.
    if any(max(polynomial(g).values()) >= lower for g in optional):
        return None
    visible = [(kt - k, rt - r) for (k, r), m in polynomial().items()
               if m >= lower and k <= kt and r <= rt]
    km = max(k for k, r in visible)
    rm = max(r for k, r in visible)
    if len(visible) > 16 or (km + 1) * (rm + 1) * sum(map(len, graph)) > 4500000:
        return None

    # Bound each suffix subject to its remaining visible counts. Hidden
    # choices all use the same symbol. On visible rows we may take a max.
    limits = [{(0, 0): [1]}]
    for group, layer in zip(reversed(hidden), reversed(graph)):
        table = {}
        for (k, r), bound in limits[-1].items():
            if group:
                table[k, r] = [sum(bound[row[a]] for a in group if row[a] >= 0)
                               for row in layer]
            else:
                for a in range(3):
                    x, y = k + (a == 0), r + (a == 1)
                    if x > km or y > rm:
                        continue
                    column = table.setdefault((x, y), [0] * len(layer))
                    for i, row in enumerate(layer):
                        dest = row[a]
                        if dest >= 0 and bound[dest] > column[i]:
                            column[i] = bound[dest]
        limits.append(table)
    return hidden, visible, limits[::-1]


def largest(layers, order, graph, lines, shifts):
    lower, upper = bounds(layers)
    quota = quota_bounds(order, graph, lines, lower)
    if quota:
        hidden, visible, limits = quota

    # Retain all prefixes that could reach the feasible lower bound.
    frontier = {(((0, 1),), 0, 0): (1, (0,))}
    for i, k in enumerate(order):
        text = lines[k].get("print", "KR-")
        group = quota and hidden[i]
        arcs = [[(text[a], child, a << shifts[k])
                 for a, child in enumerate(row)
                 if child >= 0 and (not group or a in group)] for row in graph[i]]
        if quota and not group:
            # Each feasible symbol here identifies a unique permit label.
            label = {text[a]: a for row in graph[i] for a in range(3) if row[a] >= 0}
        after = upper[i + 1]
        new = {}
        for (vector, x, y), (number, ranks) in frontier.items():
            branches = {}
            for (node, count), rank in zip(vector, ranks):
                for s, target, bits in arcs[node]:
                    path = rank | bits
                    branch = branches.setdefault(s, {})
                    if target in branch:
                        old, least = branch[target]
                        branch[target] = old + count, min(least, path)
                    else:
                        branch[target] = count, path
            for s, branch in branches.items():
                vx, vy = x, y
                if quota:
                    if not group:
                        a = label[s]
                        vx += (a == 0)
                        vy += (a == 1)
                    table = limits[i + 1]
                    options = (table.get((u - vx, v - vy)) for u, v in visible)
                    if not any(col and sum(m * col[j] for j, (m, _) in branch.items()) >= lower
                               for col in options):
                        continue
                elif sum(m * after[j] for j, (m, _) in branch.items()) < lower:
                    continue
                ids = sorted(branch)
                result = tuple((j, branch[j][0]) for j in ids), vx, vy
                choices = tuple(branch[j][1] for j in ids)
                if result in new:
                    n, best = new[result]
                    new[result] = (number + n, tuple(map(min, choices, best)))
                else:
                    new[result] = number, choices
        frontier = new
    peak = max(v[0][1] for v, x, y in frontier)
    number = 0
    rank = INF
    for (v, x, y), (n, (r,)) in frontier.items():
        if v[0][1] == peak:
            number += n
            rank = min(rank, r)
    return peak, number, rank


def summarize(order, graph, lines, shifts):
    layers = list(regroup(order, graph, lines))
    count, single = support(layers)
    ways, pairs = moments(layers)
    size, number, rank = largest(layers, order, graph, lines, shifts)
    return ways, [count, single, size, number, pairs], rank


def extend(classes, arcs):
    """Append a printed position to an advice prefix or prepend it to a suffix.

    A vector gives the multiplicity of each graph node for one message,
    up to a common factor. Proportional vectors have proportional counts
    after any continuation, so their factors can be summarized together.
    """
    new = {}
    for vector, (count, total, squares, ones, peak, ties, ranks) in classes.items():
        branches = {}
        for (node, ways), rank in zip(vector, ranks):
            for symbol, child, contribution in arcs[node]:
                branch = branches.setdefault(symbol, {})
                candidate = rank | contribution
                if child in branch:
                    number, least = branch[child]
                    branch[child] = number + ways, min(least, candidate)
                else:
                    branch[child] = ways, candidate
        for branch in branches.values():
            if len(branch) == 1:
                child, (factor, least) = next(iter(branch.items()))
                dest = ((child, 1),)
                vals = (least,)
            else:
                children = sorted(branch)
                factor = gcd(*(branch[j][0] for j in children))
                dest = tuple((j, branch[j][0] // factor) for j in children)
                vals = tuple(branch[j][1] for j in children)
            size = peak * factor
            equal = ties
            num = count
            first = total * factor
            second = squares * factor * factor
            single = ones if factor == 1 else 0
            if dest in new:
                n, first0, second0, single0, top, ntop, old = new[dest]
                num += n
                first += first0
                second += second0
                single += single0
                if size < top:
                    size, equal, vals = top, ntop, old
                elif size == top:
                    equal += ntop
                    vals = tuple(map(min, vals, old))
            new[dest] = num, first, second, single, size, equal, vals
    return new


def combine(left, right):
    """Join prefix and suffix messages across their common graph layer.

    A full message has as many declarations as the dot product of its
    two multiplicity vectors, times both scaling factors.
    """
    if len(left) < len(right):
        left, right = right, left
    by_node = defaultdict(list)
    summaries = []
    for index, (vector, summary) in enumerate(right.items()):
        summaries.append(summary)
        for (node, mult), rank in zip(vector, summary[-1]):
            by_node[node].append((index, mult, rank))

    count = ways = squares = single = peak = ties = 0
    best = INF
    for vector, (n, total, sq, unique, top, num, ranks) in left.items():
        products = {}
        for node, m in vector:
            for j, q, _ in by_node[node]:
                products[j] = products.get(j, 0) + m * q
        winners = set()
        for j, mult in products.items():
            n1, total1, sq1, unique1, top1, num1, _ = summaries[j]
            count += n * n1
            ways += total * total1 * mult
            squares += sq * sq1 * mult * mult
            if mult == 1:
                single += unique * unique1
            size = top * top1 * mult
            if size > peak:
                peak = size
                ties = 0
                best = INF
                winners.clear()
            if size == peak:
                ties += num * num1
                winners.add(j)
        if winners:
            for (node, _), rank in zip(vector, ranks):
                for j, _, other in by_node[node]:
                    if j in winners:
                        best = min(best, rank | other)
    return ways, [count, single, peak, ties, (squares - ways) // 2], best


def partition(order, graph, lines, shifts):
    """Partition optimal paths by their messages.

    Each summary stores the number of messages, sum and sum of squares of
    factors, count of ones, maximum factor, its frequency, and least choice
    vector at each node among messages of maximum factor. Two bits per
    line encode the choice vector in the priority order, independently of
    the order used to satisfy guarantees.
    """
    left = right = {((0, 1),): (1, 1, 1, 1, 1, 1, (0,))}
    lo, hi = 0, len(graph)
    left_size = right_size = 1
    while lo < hi:
        # Extend from the cheaper end to avoid constructing a large
        # intermediate partition when one end hides many choices.
        forward = left_size <= right_size
        i = lo if forward else hi - 1
        k = order[i]
        symbols = lines[k].get("print", LABELS)
        layer = graph[i]
        width = len(layer) if forward else (len(graph[hi]) if hi < len(graph) else 1)
        arcs = [[] for _ in range(width)]
        for src, children in enumerate(layer):
            for a, dest in enumerate(children):
                if dest >= 0:
                    u, v = (src, dest) if forward else (dest, src)
                    arcs[u].append((symbols[a], v, a << shifts[k]))
        if left_size + right_size > 380000:
            return None
        if forward:
            left = extend(left, arcs)
            left_size = sum(map(len, left)) + len(left)
            lo += 1
        else:
            right = extend(right, arcs)
            right_size = sum(map(len, right)) + len(right)
            hi -= 1

    if left_size + right_size > 40000:
        # Estimate the work in a sparse join before building its products.
        sizes = defaultdict(int)
        for vector in left:
            for node, _ in vector:
                sizes[node] += 1
        if sum(sizes[node] for vector in right for node, _ in vector) > 18000000:
            return None
    return combine(left, right)


# Reorder adjacent positions of a given reduced graph if this does not
# increase total width. Put equally informative lines together.
def group_prints(order, graph, lines):
    order, graph = list(order), list(graph)
    categories = []
    for k in order:
        text = lines[k].get("print", "KR-")
        categories.append((-len(set(text)), tuple(text.index(s) for s in text)))
    for end in range(len(order) - 1, 0, -1):
        changed = False
        for i in range(end):
            if categories[i] <= categories[i + 1]:
                continue
            lower, upper = {}, []
            children = graph[i + 1]
            for row in graph[i]:
                arcs = []
                for a in range(3):
                    tail = tuple(children[j][a] if j >= 0 else -1 for j in row)
                    arcs.append(-1 if max(tail) < 0 else lower.setdefault(tail, len(lower)))
                if len(lower) > len(children):
                    break
                upper.append(tuple(arcs))
            else:
                graph[i] = upper
                graph[i + 1] = list(lower)
                order[i], order[i + 1] = order[i + 1], order[i]
                categories[i], categories[i + 1] = categories[i + 1], categories[i]
                changed = True
        if not changed:
            break
    return order, graph


def block_stats(order, graph, lines, shifts):
    result = partition(order, graph, lines, shifts)
    if result is not None:
        return result
    # Difficult projections may become smaller after grouping positions
    # with the same print pattern. Swaps do not change the optimal language.
    if sum(map(len, graph)) < 110000:
        new_order, new_graph = group_prints(order, graph, lines)
        if new_order != order:
            result = partition(new_order, new_graph, lines, shifts)
            if result is not None:
                return result
    return summarize(order, graph, lines, shifts)


def advice(order, graph, lines, priority):
    shifts = {k: 2 * i for i, k in enumerate(reversed(priority))}
    # At a layer of width one, the prefix and suffix choices are
    # independent, so their messages and class sizes form a product.
    cuts = [i for i, layer in enumerate(graph) if len(layer) == 1] + [len(graph)]
    ways = count = singles = peak = ties = squares = 1
    rank = 0
    for start, end in zip(cuts, cuts[1:]):
        n, (c, u, m, t, pairs), r = block_stats(
            order[start:end], graph[start:end], lines, shifts)
        ways *= n
        count *= c
        singles *= u
        peak *= m
        ties *= t
        squares *= 2 * pairs + n
        rank |= r
    metrics = [count, singles, peak, ties, (squares - ways) // 2]
    chosen = {k: (rank >> shifts[k]) & 3 for k in order}
    return chosen, ways, metrics


def filing(book, day, previous, priority):
    live = instruments(book, day)
    rows, options, caps = assessment(book, day, live, previous)
    order, guarantees = guarantee_graph(book["lines"], options, live["bond"])
    graph, churn = optimal_graph(order, guarantees, options, caps, rows)
    chosen, ways, metrics = advice(order, graph, book["lines"], priority)
    used = [0, 0]
    for key, a in chosen.items():
        strip, duty, refund, _ = options[key][a]
        if a < 2:
            used[a] += strip
        net = duty - refund
        rows[key].update(permit=LABELS[a], strip=strip, duty=duty, refund=refund,
                         net=net, change=net - previous.get(key, {}).get("net", 0))
    totals = [sum(r[name] for r in rows.values()) for name in TOTALS]
    return dict(day=day, rows=rows, used=used, totals=totals,
                churn=churn, ways=ways, advice=metrics)


def close(book):
    facts = book["facts"]
    priority = sorted(book["lines"], key=lambda k: (facts[k][2], k.split("/")[0],
                                                     facts[k][0], k))
    cash = defaultdict(int)
    for day, amount in book["cash"]:
        cash[day] += amount
    lots, filings = [], []
    deposit = late = 0
    previous = {}
    for day in range(1, book["filings"][-1] + 1):
        deposit += cash[day]
        if day in book["filings"]:
            current = filing(book, day, previous, priority)
            previous = current["rows"]
            for key, row in previous.items():
                credit = -row["change"]
                if credit <= 0:
                    continue
                for lot in reversed(lots):
                    if lot[0] == key:
                        paid = min(credit, lot[2])
                        lot[2] -= paid
                        credit -= paid
                        if not credit:
                            break
                deposit += credit
            for key in priority:
                change = previous[key]["change"]
                if change > 0:
                    lots.append([key, day, change])

        overdue = 0
        unpaid = []
        for lot in lots:
            paid = min(deposit, lot[2])
            deposit -= paid
            lot[2] -= paid
            if lot[2]:
                unpaid.append(lot)
                if day >= lot[1] + 3:
                    overdue += lot[2]
        lots = unpaid
        late += rounded(7 * overdue, 10000)
        if day in book["filings"]:
            current.update(open=[lot.copy() for lot in lots], deposit=deposit, late=late)
            filings.append(current)
    return {"filings": filings}


if __name__ == "__main__":
    json.dump(close(json.load(sys.stdin)), sys.stdout, separators=(",", ":"))
