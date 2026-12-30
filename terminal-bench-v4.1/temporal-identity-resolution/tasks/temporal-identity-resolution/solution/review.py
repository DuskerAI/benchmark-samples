"""Decision diagrams over provider outages with conditional cost-vector leaves."""
from collections import defaultdict
from functools import cache
from math import inf
from operator import or_

from ledger import Ledger


class Diagram:
    def __init__(self, n):
        self.n = n
        self.nodes = []
        self.unique = {}

    def node(self, level, low, high):
        if low == high and level != self.n:
            return low
        key = level, low, high
        if key not in self.unique:
            self.unique[key] = len(self.nodes)
            self.nodes.append(key)
        return self.unique[key]

    def leaf(self, value):
        return self.node(self.n, value, None)

    def split(self, root, level):
        k, lo, hi = self.nodes[root]
        return (lo, hi) if k == level else (root, root)

    def apply(self, operation, *args):
        @cache
        def step(roots):
            level = min(self.nodes[u][0] for u in roots)
            if level == self.n:
                return self.leaf(operation(*(self.nodes[u][1] for u in roots)))
            lo, hi = zip(*(self.split(u, level) for u in roots))
            return self.node(level, step(lo), step(hi))
        result = step(args)
        step.cache_clear()
        return result

    def statistics(self, root, names):
        n = self.n
        false = self.leaf(False)
        # Packed generating functions: no coefficient can reach the radix.
        radix = 1 << (n+1)

        @cache
        def counts(u, k):
            level, lo, hi = self.nodes[u]
            mass = int(lo) if level == n else counts(lo, level+1) + radix * counts(hi, level+1)
            return mass * (1 + radix)**(level-k)

        def unpack(value, length):
            return [(value >> ((n+1)*k)) % radix for k in range(length)]

        @cache
        def minimal(u, k):
            # Return upward closure and minimal models. Setting this bit is
            # redundant if ANY subset of the suffix worked with the bit off.
            if u == false or k == n:
                return u, u
            lo, hi = self.split(u, k)
            below, a = minimal(lo, k+1)
            above, b = minimal(hi, k+1)
            union = self.apply(or_, below, above)
            novel = self.apply(lambda x, y: x and not y, b, below)
            return self.node(k, below, union), self.node(k, a, novel)

        @cache
        def paired(a, b, pos):
            if a == b:
                return 0, 0
            if pos == n:
                return (1, 0) if a == false else (0, 1)
            ax, ay = self.split(a, pos)
            bx, by = self.split(b, pos)
            p, q = paired(ax, bx, pos+1)
            r, s = paired(ay, by, pos+1)
            return p + radix*r, q + radix*s

        @cache
        def directions(u, level):
            # Use the same suffix on both branches of the selected provider.
            k, lo, hi = self.nodes[u]
            if k > level:
                return 0, 0
            if k == level:
                return paired(lo, hi, k+1)
            totals = [0, 0]
            for child, mark in ((lo, 1), (hi, radix)):
                gap = self.nodes[child][0] - k - 1
                for j, count in enumerate(directions(child, level)):
                    totals[j] += mark * count * (1+radix)**gap
            return totals

        swings = {}
        for level, name in enumerate(names):
            free = (1+radix)**self.nodes[root][0]
            swings[name] = [unpack(free * count, n) for count in directions(root, level)]
            directions.cache_clear()
        return dict(accepted=unpack(counts(root, 0), n+1),
                    minimal=unpack(counts(minimal(root, 0)[1], 0), n+1), swings=swings)


def review(request, order):
    r = request['review']
    ledger = Ledger(request['log'], request['right'])
    sources = defaultdict(list)
    for name, evidence in r['providers'].items():
        for eid in evidence:
            sources[eid].append(name)
    names = list(dict.fromkeys([p for node in order for q in node.evidence for p in sources[q['id']]]
                               + list(r['providers'])))
    dag = Diagram(len(names))
    flags = {p: dag.node(i, dag.leaf(False), dag.leaf(True)) for i, p in enumerate(names)}
    cap = request['slack'][1] + 1
    messages = {}
    for node in order:
        view = node.views[1]
        parents = node.parent.views[1].states if node.parent else [{}]
        votes, drops = [], []
        for e in node.evidence:
            value, _ = ledger.snapshot(e['day']).get(('vote', e['id']), (None, None))
            if value is None:
                continue
            disabled = dag.leaf(False)
            for p in sources[e['id']]:
                disabled = dag.apply(or_, disabled, flags[p])
            drops.append(disabled)
            votes.append((e, value[0], value[1] or inf))
        penalties = [[[(j, cost) for j, (q, want, cost) in enumerate(votes)
                       if ledger.bit(q, parent | state) != want] for state in view.states]
                     for parent in parents]
        compatible = [all((label >> i) & 1 == r['claims'][q['id']]
                          for i, q in node.public.items() if q['id'] in r['claims'])
                      for label in view.labels]

        def transfer(*args):
            children = args[len(votes):]
            result = []
            for row in penalties:
                best = constrained = inf
                for i, terms in enumerate(row):
                    cost = sum(price for j, price in terms if not args[j])
                    best = min(best, cost + sum(child[i][0] for child in children))
                    if compatible[i]:
                        constrained = min(constrained, cost + sum(child[i][1] for child in children))
                result.append((best, min(constrained, best + cap)))
            # Both minimizations must use the same offset for this coalition.
            base = min(a for a, _ in result)
            return tuple((a-base, b-base) for a, b in result)

        inputs = drops + [messages[c] for c in node.children]
        messages[node] = dag.apply(transfer, *inputs) if inputs else dag.leaf(transfer())
    root = dag.apply(lambda row: row[0][1] < cap, messages[order[-1]])
    return dag.statistics(root, names)
