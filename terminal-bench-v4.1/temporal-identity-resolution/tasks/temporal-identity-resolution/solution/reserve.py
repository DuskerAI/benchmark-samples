"""Recognize joint public books, then count their fibres under early dispatch."""
from collections import Counter, defaultdict
from itertools import product
from math import prod

from ledger import compile_views


class Budgets:
    """Bit i denotes an attainable vector of excesses. No radix carries on addition."""
    def __init__(self, limits):
        step = 1
        self.strides = []
        for bound in limits:
            self.strides.append(step)
            step *= 2 * bound + 1
        self.points = [(self.index(v), v) for v in product(*(range(x+1) for x in limits))]
        self.valid = sum(1 << i for i, _ in self.points)

    def index(self, v):
        return sum(x * y for x, y in zip(v, self.strides))

    def plus(self, a, b):
        if a.bit_count() > b.bit_count():
            a, b = b, a
        result = 0
        while a:
            bit = a & -a
            result |= b << (bit.bit_length() - 1)
            a -= bit
        return result & self.valid

    def front(self, mask):
        # Product order is lexicographic: a later point cannot dominate an earlier one.
        points = []
        for i, v in self.points:
            if mask >> i & 1 and not any(all(a <= b for a, b in zip(p, v)) for p in points):
                points.append(v)
        return tuple(points)


def allowed(label, dispatch, rules):
    first = label[0]
    if any((row ^ first) & dispatch for row in label):
        return False
    for bit, signals in rules:
        # Each pair with different answers needs an open distinguishing signal.
        for i, x in enumerate(label):
            for j in range(i):
                if (x ^ label[j]) & bit and not any(
                        (not gate or bool(first & gate) == value) and reads[i] != reads[j]
                        for gate, value, reads in signals):
                    return False
    return True


def states(node, pins, dispatch, channels):
    local = [r['id'] for r in node.rows if r['id'] in pins]
    rules = [(1 << q, channels[q]) for q in node.public if q in channels]
    node.states = []
    for indices in product(*(range(len(v.states)) for v in node.views)):
        if any(len({v.states[i][row] for v, i in zip(node.views, indices)}) > 1 for row in local):
            continue
        label = tuple(v.labels[i] for v, i in zip(node.views, indices))
        if allowed(label, dispatch, rules):
            node.states.append((indices, label))


def books(node, limits, budgets):
    """Determinize hidden choices. One book determines one support table on its boundary."""
    parents = node.parent.states if node.parent else [((0,)*len(limits), ())]
    edges = []
    for v, cap in zip(node.views, limits):
        edges.append([{i: d for i, d, _ in row if d <= cap} for row in v.edges])
    by_label = defaultdict(list)
    for s, (indices, label) in enumerate(node.states):
        for p, (parent, _) in enumerate(parents):
            values = [table[j].get(i) for table, j, i in zip(edges, parent, indices)]
            if None not in values:
                by_label[label].append((s, p, budgets.index(values)))
    groups = defaultdict(list)
    for kids in product(*(range(len(c.books)) for c in node.children)):
        costs = [c.support[i] for c, i in zip(node.children, kids)]
        if not costs:
            sub = [1] * len(node.states)
        elif len(costs) == 1:
            sub = costs[0]
        else:
            sub = list(map(budgets.plus, *costs))
        for label, moves in by_label.items():
            table = [0] * len(parents)
            for s, p, delta in moves:
                table[p] |= sub[s] << delta
            signature = tuple(bits & budgets.valid for bits in table)
            if any(signature):
                groups[signature].append((label, kids))
    node.support = list(groups)
    node.books = list(groups.values())


def headings(node, dispatch):
    """After projecting the late answers, retain their *counts* in every possible state."""
    table = defaultdict(Counter)
    for state, terms in enumerate(node.books):
        for label, kids in terms:
            table[label[0] & dispatch][state, kids] += 1
    groups = defaultdict(list)
    for subset in product(*(range(len(c.headings)) for c in node.children)):
        counts = [c.weights[i] for c, i in zip(node.children, subset)]
        for label, terms in table.items():
            row = [0] * len(node.books)
            for (state, kids), frequency in terms.items():
                row[state] += frequency * prod(cnt[k] for cnt, k in zip(counts, kids))
            if any(row):
                groups[tuple(row)].append(((label,), subset))
    node.weights = list(groups)
    node.headings = list(groups.values())


def agreements(order, worlds, dispatch):
    # Count ordered pairs coinciding outside each mask. A self-join on local
    # productions avoids constructing a second exponentially large language.
    totals = []
    for mask in range(1 << worlds):
        fixed = [w for w in range(worlds) if not (mask >> w & 1)]
        joint = {}
        for node in order:
            grouped = defaultdict(Counter)
            for s, terms in enumerate(node.books):
                for label, kids in terms:
                    key = (label[0] & dispatch, *(label[w] for w in fixed))
                    grouped[key][s, kids] += 1
            left = [joint.pop(c) for c in node.children]
            counts = Counter()
            for terms in grouped.values():
                for (s, kids), first in terms.items():
                    for (t, other), second in terms.items():
                        n = first * second
                        for pairs, i, j in zip(left, kids, other):
                            n *= pairs[i, j]
                            if not n:
                                break
                        if n:
                            counts[s, t] += n
            joint[node] = counts
        totals.append(sum(counts.values()))
    for w in range(worlds):
        for mask in range(1 << worlds):
            if mask >> w & 1:
                totals[mask] -= totals[mask ^ (1 << w)]
    return [0] + [v // 2 for v in totals[1:]]


class Index:
    """Condition a disjoint grammar on any ordering of its observable bits."""
    def __init__(self, order, attribute, dispatch=0, heading=0):
        self.root = order[-1]
        self.at = {i: node for node in order for i in node.public}
        self.terms = {}
        self.counts = {}
        for node in order:
            groups = getattr(node, attribute)
            if dispatch:
                mask = dispatch & sum(1 << i for i in node.public)
                groups = [[t for t in terms if not (t[0][0] ^ heading) & mask] for terms in groups]
            self.terms[node] = groups
            self.refresh(node)

    def refresh(self, node):
        children = [self.counts[c] for c in node.children]
        if children:
            self.counts[node] = [sum(prod(row[i] for row, i in zip(children, kids))
                                     for _, kids in terms) for terms in self.terms[node]]
        else:
            self.counts[node] = list(map(len, self.terms[node]))

    def pick(self, fields, acceptable, index, initial):
        def mass():
            counts = self.counts[self.root]
            return sum(counts[s] for s in acceptable)

        if mass() <= index:
            return None
        chosen = list(initial)
        for w, pos in fields:
            node = self.at[pos]
            groups = self.terms[node]
            bit = 1 << pos
            for value in (0, bit):
                self.terms[node] = [[t for t in terms if t[0][w] & bit == value] for terms in groups]
                current = node
                while current:
                    self.refresh(current)
                    current = current.parent
                size = mass()
                if index < size:
                    chosen[w] |= value
                    break
                index -= size
        state, = (s for s in acceptable if self.counts[self.root][s])
        return chosen, state


def pair_ranks(size, rank):
    def before(i):
        return i * (2*size - i - 1) // 2

    lo, hi = 0, size - 1
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        if before(mid) <= rank:
            lo = mid
        else:
            hi = mid
    return lo, lo + 1 + rank - before(lo)


def evaluate(request):
    spec, futures = request['reserve'], request['futures']
    worlds = len(futures)
    order = compile_views(request, ((request['log'] + f['log'], f['through']) for f in futures))
    root = order[-1]
    positions = {q['id']: i for i, q in enumerate(request['public'])}
    dispatch = sum(1 << positions[k] for k in spec['dispatch'])
    channels = {positions[k]: [(1 << positions[g] if g is not None else 0, v, codes)
                               for g, v, codes in signals] for k, signals in spec['channels'].items()}
    limits = [f['slack'] for f in futures]
    budgets = Budgets(limits)
    pins = set(spec['pins'])
    for node in order:
        states(node, pins, dispatch, channels)
    for node in order:
        books(node, limits, budgets)
        headings(node, dispatch)
    supported = [budgets.front(mask) for mask, in root.support]
    fronts, capacity = Counter(), Counter()
    sizes = list(map(sum, root.weights))
    index = Index(order, 'headings')
    for cnt, vector, size in zip(index.counts[root], root.weights, sizes):
        capacity[size] += cnt
        for key, n in zip(supported, vector):
            if n:
                fronts[key] += cnt * n

    def stringify(bits, fields):
        return ''.join(str((bits >> i) & 1) for i in fields)

    early = [i for i in positions.values() if dispatch >> i & 1]
    later = [(w, i) for w in range(worlds) for i in positions.values() if not dispatch >> i & 1]

    def pick(low, high, index, alternate):
        choices = [i for i, n in enumerate(sizes) if low <= n <= high]
        choice = Index(order, 'headings').pick(((0, i) for i in early), choices, index, [0])
        if choice is None:
            return None
        (heading,), state = choice
        size = sizes[state]
        result = dict(heading=stringify(heading, early), count=size, backup=None)
        if alternate < size*(size-1)//2:
            backup = []
            for rank in pair_ranks(size, alternate):
                selector = Index(order, 'books', dispatch, heading)
                book, s = selector.pick(later, range(len(supported)), rank, [heading] * worlds)
                backup.append(dict(book=[stringify(bits, positions.values()) for bits in book],
                                   front=[list(v) for v in supported[s]]))
            result['backup'] = backup
        return result

    return dict(fronts=[[[list(v) for v in front], n] for front, n in sorted(fronts.items())],
                capacity=[[m, n] for m, n in sorted(capacity.items())],
                changes=agreements(order, worlds, dispatch),
                picks=[pick(**ticket) for ticket in spec['tickets']])
