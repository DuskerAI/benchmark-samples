"""Compile a vintage to conditional regret tables on the office tree."""
from functools import cache
from itertools import product


class Office:
    def __init__(self):
        self.parent = None
        self.children = []
        self.rows = []
        self.evidence = []
        self.public = {}
        self.views = []

    def postorder(self):
        for child in self.children:
            yield from child.postorder()
        yield self


def compile_tree(request):
    return compile_views(request, ((request['log'], request[k]) for k in ('left', 'right')))


def compile_views(request, vintages):
    offices = {o['id']: Office() for o in request['offices']}
    for o in request['offices']:
        node = offices[o['id']]
        if o['parent'] is None:
            root = node
        else:
            node.parent = offices[o['parent']]
            node.parent.children.append(node)
    home = {}
    for row in request['rows']:
        node = offices[row['office']]
        node.rows.append(row)
        home[row['id']] = node
    for i, q in enumerate(request['public']):
        home[q['x']].public[i] = q
    for e in request['evidence']:
        x, y = home[e['x']], home.get(e['y'])
        # Charge crossing evidence at the child, in either orientation.
        (y if y and y.parent is x else x).evidence.append(e)
    order = list(root.postorder())
    for side, (log, cutoff) in enumerate(vintages):
        ledger = Ledger(log, cutoff)
        for office in order:
            office.views.append(View(ledger, office))
        for office in order:
            view = office.views[side]
            parents = office.parent.views[side].states if office.parent else [{}]
            view.price(ledger, office, parents, side)
    return order


class Ledger:
    def __init__(self, log, cutoff):
        changes = {c['id']: c for c in log if c['at'] <= cutoff}
        self.log = sorted(changes.values(), key=lambda c: (c['at'], c['id']), reverse=True)

        @cache
        def snapshot(day):
            cancelled, slots = set(), {}
            for c in self.log:
                if c['id'] in cancelled or not c['lo'] <= day < c['hi']:
                    continue
                if c['kind'] == 'cancel':
                    cancelled.add(c['key'])
                else:
                    slots.setdefault((c['kind'], c['key']), (c['value'], c['id']))
            return slots
        self.snapshot = snapshot

    def owner(self, code, day):
        slots = self.snapshot(day)
        while redirect := slots.get(('merge', code), (None,))[0]:
            code = redirect
        return code

    def choices(self, row):
        day = row['day']
        slots = self.snapshot(day)
        return sorted({self.owner(code, day) for k in row['keys']
                       if (code := slots.get(('lease', k), (None,))[0]) is not None})

    def bit(self, q, state):
        day, y = q['day'], q['y']
        other = y[1:] if y.startswith('@') else state[y]
        return self.owner(state[q['x']], day) == self.owner(other, day)


class View:
    def __init__(self, ledger, office):
        ids = [r['id'] for r in office.rows]
        self.states = [dict(zip(ids, values)) for values in product(*map(ledger.choices, office.rows))]
        self.labels = [sum(1 << i for i, q in office.public.items() if ledger.bit(q, s))
                       for s in self.states]

    def price(self, ledger, office, parents, side):
        votes = []
        for e in office.evidence:
            value, change = ledger.snapshot(e['day']).get(('vote', e['id']), (None, None))
            if value is not None:
                votes.append((e, change, *value))
        self.edges, self.base = [], []
        for parent in parents:
            options = []
            for i, state in enumerate(self.states):
                costs = [c.views[side].base[i] for c in office.children]
                if None in costs:
                    continue
                cost, missed = sum(costs), {}
                both = state | parent
                for e, change, want, penalty in votes:
                    if ledger.bit(e, both) != want:
                        if penalty is None:
                            break
                        cost += penalty
                        missed[e['id']] = change
                else:
                    options.append((i, cost, missed))
            best = min((cost for _, cost, _ in options), default=None)
            self.base.append(best)
            # Subtract the best cost conditional on this parent. Regrets are
            # nonnegative and telescope to total cost minus the global optimum.
            self.edges.append([(i, cost - best, misses) for i, cost, misses in options])
        # Projections don't need the provenance. Many parent assignments
        # induce identical transfers when only one of several rows is linked.
        unique = {}
        self.classes = []
        for edges in self.edges:
            key = tuple((i, d) for i, d, _ in edges)
            self.classes.append(unique.setdefault(key, len(unique)))
        self.transfers = list(unique)

    def project(self, local_mask, requested, children, cap):
        """Least subtree regret for each parent, saturated just above slack."""
        local = [sum(v[i] for v in children) if not (label ^ requested) & local_mask else cap
                 for i, label in enumerate(self.labels)]
        values = [min(cap, min((d + local[i] for i, d in edges), default=cap))
                  for edges in self.transfers]
        return tuple(values[k] for k in self.classes)


def explain(order, side, word=None):
    tables = {}
    for node in order:
        view = node.views[side]
        mask = sum(1 << i for i in node.public)
        table = tables[node] = []
        for edges in view.edges:
            best, ways, winner = None, 0, None
            for i, regret, misses in edges:
                if word is not None and (word ^ view.labels[i]) & mask:
                    continue
                count, rows, lost = 1, view.states[i].copy(), misses.copy()
                for child in node.children:
                    sub, n, proof = tables[child][i]
                    if not n:
                        break
                    regret += sub
                    count *= n
                    rows.update(proof[1])
                    lost.update(proof[2])
                else:
                    if best is None or regret < best:
                        best, ways, winner = regret, 0, None
                    if regret == best:
                        ways += count
                        key = sorted(rows.items())
                        if winner is None or key < winner[0]:
                            winner = key, rows, lost
            table.append((best, ways, winner))
    delta, ways, (_, owners, misses) = table[0]
    return dict(cost=view.base[0] + delta, ways=ways, owners=owners, misses=misses)
