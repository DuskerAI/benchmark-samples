"""Simultaneous support of books across future snapshots."""
from itertools import product
from diagrams import DD, combination_ranks
from audit import publication


def pareto(x, y):
    # Operands are already antichains. Lex order puts any dominator first.
    result = []
    for candidate in sorted(set(x).union(y)):
        for earlier in result:
            if all(a <= b for a, b in zip(earlier, candidate)):
                break
        else:
            result.append(candidate)
    return tuple(result)


def encode(d, scenarios, spec):
    """Allocate one Boolean variable for a shared answer, and one for each
    distinguishable class of observations. Gates may impose extra equalities.
    Pinned codes have separate hidden variables, shared by all scenarios.
    """
    w = len(scenarios)
    dispatch = {d.qidx[q] for q in spec['dispatch']}
    pinned = set(spec['pins'])
    variables = [[None] * d.n for _ in scenarios]
    local = [[] for _ in scenarios]
    incidence, pins, gates = [], set(), []
    for u, bits in enumerate(d.bits):
        positions = [i for i, r in enumerate(d.rows[u]) if r in pinned]
        pinseq = [[tuple(choice[i] for i in positions) for choice in s.choices[u]]
                  for s in scenarios]
        common = sorted(set.intersection(*(set(codes) for codes in pinseq)))
        if not common:
            return None
        mapping = {x: k for k, x in enumerate(common)}
        width = (len(common) - 1).bit_length()
        hidden = list(range(len(incidence), len(incidence) + width))
        pins.update(hidden)
        incidence.extend([0] * width)
        ordered = sorted(bits, key=lambda j: j not in dispatch)
        for j in ordered:
            if j in dispatch:
                for names in variables:
                    names[j] = len(incidence)
                incidence.append(0)
                continue
            channel = spec['channels'][d.public[j]['id']]
            groups = {}
            for s, names in enumerate(variables):
                sig = tuple(signal[2][s] for signal in channel)
                if sig not in groups:
                    groups[sig] = len(incidence)
                    incidence.append(0)
                v = groups[sig]
                names[j] = v
                incidence[v] |= 1 << s
            if len(groups) > 1 and any(g is not None for g, _, _ in channel):
                signals = [(variables[0][d.qidx[g]] if g is not None else None, b)
                           for g, b, _ in channel]
                gates.append((signals, groups))
        for s, snap in enumerate(scenarios):
            names = hidden + [variables[s][j] for j in ordered]
            labels = []
            for pin, label in zip(pinseq[s], snap.labels[u]):
                pattern = mapping.get(pin)
                if pattern is not None:
                    for j in ordered:
                        pattern = (pattern << 1) | ((label >> j) & 1)
                labels.append(pattern)
            local[s].append((names, labels))

    g = DD(len(incidence))
    valid = -1
    intersect = g.operator(min, symmetric=True, zero=True, identity=-1, idempotent=True)
    for signals, groups in reversed(gates):
        gatevars = sorted({i for i, b in signals if i is not None})
        choices = []
        for setting in product(range(2), repeat=len(gatevars)):
            opened = [k for k, (i, b) in enumerate(signals)
                      if i is None or setting[gatevars.index(i)] == b]
            first, cond = {}, -1
            for signature, v in groups.items():
                key = tuple(signature[k] for k in opened)
                if key in first:
                    eq = g.node(first[key], g.node(v, -1, 0), g.node(v, 0, -1))
                    cond = intersect(cond, eq)
                else:
                    first[key] = v
            choices.append(cond)
        for i in reversed(gatevars):
            choices = [g.node(i, x, y) for x, y in zip(choices[::2], choices[1::2])]
        valid = intersect(choices[0], valid)
    intersect.clear()

    # Before hidden-variable elimination each leaf holds a single vector:
    # with the pin assignment fixed the private choices are independent.
    root = g.map(valid, lambda t: () if t else 0)
    for s, snap in enumerate(scenarios):
        one = publication(g, snap, local[s])
        root = g.combine(root, one, lambda vec, x: vec + (x - 1,), zero=True)
        if not root:
            return None
        if len(g.nodes) > 200000:
            g, (root,) = g.compact(root)
    root = g.map(root, lambda t: (t,) if t != 0 else 0)
    if pins:
        merge = g.operator(pareto, identity=0, symmetric=True, idempotent=True)
        root = g.project(root, pins, merge)
        merge.clear()
    # Renumber answer variables consecutively.
    index = {i: j for j, i in enumerate(i for i in range(g.n) if i not in pins)}
    graph = DD(len(index))
    front = graph.copy(g, root, index)
    variables = [[index[i] for i in names] for names in variables]
    heading = [variables[0][j] for j in sorted(dispatch)]
    incidence = [incidence[i] for i in index]
    return graph, front, variables, heading, incidence


def changes(g, root, incidence, w, capacity):
    """For each subset of scenarios allowed to differ, count ordered pairs
    with equality everywhere else. Invert the subset sums to get exact masks.
    """
    count = [0] * (1 << w)
    varying = frozenset(i for i, v in enumerate(incidence) if v)
    totals = {frozenset(): sum(k * n for k, n in capacity),
              varying: sum(k * k * n for k, n in capacity)}

    def projected(remove):
        # Aggregate first by the common answers. Two arbitrary completions
        # of the same partial book form a pair, including the diagonal.
        temp, (r,) = g.compact(root)
        temp.limit = max(450000, 3 * len(temp.nodes))
        z = temp.project(r, remove)
        histogram = temp.histogram(z, set(range(temp.n)) - remove)
        return sum(x*x*n for x, n in histogram.items())

    for mask in range(1 << w):
        remove = frozenset(i for i in varying if not incidence[i] & ~mask)
        if remove in totals:
            count[mask] = totals[remove]
            continue
        try:
            count[mask] = totals[remove] = projected(remove)
            continue
        except OverflowError:
            # A projection can have many different multiplicities. In this
            # case directly synchronize the two copies on the retained bits.
            import gc
        gc.collect()
        independent = [bool(v) and not v & ~mask for v in incidence]
        prefix = [0]
        for v in independent:
            prefix.append(prefix[-1] + 1 + int(v))
        memo = {}

        def pair(a, b, start):
            if not a or not b:
                return 0
            if a > b:
                a, b = b, a
            i = min(g.top(a), g.top(b))
            if i == g.n:
                return 1 << (prefix[i] - prefix[start])
            key = a, b
            val = memo.get(key)
            if val is None:
                l, h = g.split(a, i)
                r, s = g.split(b, i)
                val = pair(l, r, i + 1) + pair(h, s, i + 1)
                if independent[i]:
                    val += pair(l, s, i + 1) + pair(h, r, i + 1)
                memo[key] = val
            return val << (prefix[i] - prefix[start])

        count[mask] = totals[remove] = pair(root, root, 0)
        memo.clear()
    for bit in range(w):
        for mask in range(1 << w):
            if mask >> bit & 1:
                count[mask] -= count[mask ^ (1 << bit)]
    count[0] = 0
    return [n // 2 for n in count]


def reserve(d, futures, spec):
    compiled = encode(d, futures, spec)
    if compiled is None:
        return dict(fronts=[], capacity=[], changes=[0] * (1 << len(futures)),
                    picks=[None] * len(spec['tickets']))
    g, front, variables, heading, incidence = compiled
    fronts = [[f, k] for f, k in g.histogram(front).items() if f]
    valid = g.truth(front)
    rest = set(range(g.n)).difference(heading)
    bookorder = list(dict.fromkeys(v for row in variables for v in row if v in rest))
    number = g.project(valid, rest)
    capacity = [[k, n] for k, n in g.histogram(number, heading).items() if k]

    changing = changes(g, valid, incidence, len(futures), capacity)

    def pick(low, high, index, alternate):
        allowed = g.map(number, lambda k: int(k > 0 and low <= k <= high))
        rank = g.rank(allowed, heading, index)
        if rank is None:
            return None
        fixed = rank[0]
        name = ''.join(str(fixed[i]) for i in heading)
        n = g.read(number, fixed)
        backup = None
        if alternate < n * (n - 1) // 2:
            books = g.restrict(valid, fixed)
            backup = []
            for j in combination_ranks(n, alternate):
                assignment = fixed | g.rank(books, bookorder, j)[0]
                strings = [''.join(str(assignment[v]) for v in row) for row in variables]
                backup.append(dict(book=strings, front=g.read(front, assignment)))
        return dict(heading=name, count=n, backup=backup)

    return dict(fronts=sorted(fronts), capacity=sorted(capacity), changes=changing,
                picks=[pick(**ticket) for ticket in spec['tickets']])
