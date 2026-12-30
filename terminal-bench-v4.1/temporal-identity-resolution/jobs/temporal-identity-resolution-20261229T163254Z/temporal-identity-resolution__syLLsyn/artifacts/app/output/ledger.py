"""Ledger replay and tree elimination on the private owner assignments."""
from itertools import product

INF = float('inf')


class Ledger:
    def __init__(self, changes, cutoff):
        slots, cancels = {}, {}
        by_id = {r['id']: r for r in changes if r['at'] <= cutoff}
        for r in sorted(by_id.values(), key=lambda r: (r['at'], r['id']), reverse=True):
            if r['kind'] == 'cancel':
                cancels.setdefault(r['key'], []).append(r)
            else:
                slots.setdefault((r['kind'], r['key']), []).append(r)
        self.slots, self.cancels = slots, cancels
        self.finals = {}

    def live(self, r, d):
        if not r['lo'] <= d < r['hi']:
            return False
        if r['id'] not in self.cancels:
            return True
        # The target relation is acyclic and each cancellation has a
        # single target. Evaluate only this day's reachable descendants.
        todo = [r['id']]
        order = []
        while todo:
            key = todo.pop()
            for c in self.cancels.get(key, ()):
                if c['lo'] <= d < c['hi']:
                    order.append(c)
                    todo.append(c['id'])
        disabled = set()
        for c in reversed(order):
            if c['id'] not in disabled:
                disabled.add(c['key'])
        return r['id'] not in disabled

    def lookup(self, kind, key, day):
        for r in self.slots.get((kind, key), ()):
            if self.live(r, day):
                return r['value'], r['id']
        return None, None

    def terminal(self, code, day):
        known = self.finals.setdefault(day, {})
        path = []
        while code not in known:
            path.append(code)
            dest = self.lookup('merge', code, day)[0]
            if dest is None:
                break
            code = dest
        result = known.get(code, code)
        for source in path:
            known[source] = result
        return result

    def domain(self, row):
        d = row['day']
        return sorted({self.terminal(c, d) for key in row['keys']
                       if (c := self.lookup('lease', key, d)[0]) is not None})


class District:
    """Number the offices in preorder, visiting smaller branches first."""
    def __init__(self, req):
        self.req = req
        self.public = req['public']
        self.n = len(self.public)
        self.qidx = {q['id']: i for i, q in enumerate(self.public)}
        self.rowdata = rows = {r['id']: r for r in req['rows']}
        self.rowids = sorted(rows)
        children = {o['id']: [] for o in req['offices']}
        for o in req['offices']:
            if o['parent'] is None:
                root = o['id']
            else:
                children[o['parent']].append(o['id'])

        def arrange(i):
            sizes = {c: arrange(c) for c in children[i]}
            children[i].sort(key=lambda c: (sizes[c], c))
            return 1 + sum(sizes.values())

        self.m = m = arrange(root)
        self.children = [[] for i in range(m)]
        self.parent = []
        ids = {}

        def visit(i, p):
            u = ids[i] = len(ids)
            self.parent.append(p)
            for c in children[i]:
                self.children[u].append(visit(c, u))
            return u

        visit(root, -1)
        self.bottom = range(m - 1, -1, -1)
        self.office = {r: ids[rows[r]['office']] for r in rows}
        self.rows = [[] for u in range(m)]
        self.pos = {}
        for r in self.rowids:
            group = self.rows[self.office[r]]
            self.pos[r] = len(group)
            group.append(r)
        self.bits = [[] for u in range(m)]
        for j, q in enumerate(self.public):
            self.bits[self.office[q['x']]].append(j)
        self.order = sum(self.bits, [])
        self.var = {j: i for i, j in enumerate(self.order)}
        self.submask = [sum(1 << j for j in g) for g in self.bits]
        for i in self.bottom:
            if i:
                self.submask[self.parent[i]] |= self.submask[i]

    def claims(self, claims):
        m = v = 0
        for q, b in claims.items():
            i = self.qidx[q]
            m |= 1 << i
            v |= b << i
        return m, v


class Snapshot:
    def __init__(self, district, cutoff, slack, extra=(), review=False):
        D = self.d = district
        self.slack = slack
        L = Ledger(D.req['log'] + list(extra), cutoff)
        self.domains = domains = {r: L.domain(D.rowdata[r]) for r in D.rowids}
        # Local indices are in lexicographic order of the local assignments.
        self.choices = [list(product(*(domains[r] for r in rows))) for rows in D.rows]
        self.sizes = sizes = list(map(len, self.choices))
        self.labels = labels = [[0] * k for k in sizes]
        self.unary = [[0] * k for k in sizes]
        self.edge = [[[0] * k for _ in range(sizes[D.parent[u]] if u else 1)]
                     for u, k in enumerate(sizes)]
        self.votes = []
        self.by_provider = {}
        if review:
            for p, eids in D.req['review']['providers'].items():
                for eid in eids:
                    self.by_provider.setdefault(eid, set()).add(p)

        def values(x, day, u):
            pos = D.pos[x]
            return [L.terminal(c[pos], day) for c in self.choices[u]]

        # Votes are also retained as mismatch masks for proofs and appeals.
        def comparison(q):
            x, y, day = q['x'], q['y'], q['day']
            a = D.office[x]
            vx = values(x, day, a)
            if y.startswith('@'):
                b = a
                vy = [L.terminal(y[1:], day)] * sizes[a]
            else:
                b = D.office[y]
                vy = values(y, day, b)
            return a, b, vx, vy

        for j, q in enumerate(D.public):
            u, _, x, y = comparison(q)
            for a in range(sizes[u]):
                labels[u][a] |= (x[a] == y[a]) << j
        for q in D.req['evidence']:
            eid = q['id']
            vote, change = L.lookup('vote', eid, q['day'])
            if vote is None:
                continue
            want, cost = vote
            if cost is None:
                cost = INF
            u, v, x, y = comparison(q)
            if u == v:
                masks = [sum(1 << a for a, (s, t) in enumerate(zip(x, y)) if (s == t) != want)]
                table = [self.unary[u]]
            else:
                if u < v:
                    u, v, x, y = v, u, y, x
                masks = [sum(1 << a for a, s in enumerate(x) if (s == t) != want) for t in y]
                table = self.edge[u]
            if any(masks):
                self.votes.append((eid, change, u, masks, cost))
                for row, bits in zip(table, masks):
                    while bits:
                        b = bits & -bits
                        row[b.bit_length() - 1] += cost
                        bits -= b
        self._normalize()

    def _normalize(self):
        """Replace costs by nonnegative increments summing to global excess.

        The minimum below each edge, conditional on the parent choice, is
        subtracted once and added to the parent's local cost. The root's
        minimum is the unrestricted optimum.
        """
        D = self.d
        unary = [a.copy() for a in self.unary]
        ways = [[1] * k for k in self.sizes]
        self.arcs = arcs = [None] * D.m
        for u in D.bottom:
            arcs[u] = []
            p = D.parent[u]
            for b, edge in enumerate(self.edge[u]):
                score = [v + w for v, w in zip(unary[u], edge)]
                best = min(score)
                n = sum(t for t, v in zip(ways[u], score) if v == best) if best != INF else 0
                arcs[u].append([(a, v - best) for a, v in enumerate(score)
                                if v != INF and v <= best + self.slack])
                if u:
                    unary[p][b] += best
                    ways[p][b] *= n
                else:
                    self.optimum, self.ways = best, n
        # No assignment outside these bounds can occur in a release.
        self.bounds = bounds = []
        for u in range(D.m):
            before = bounds[D.parent[u]] if u else [0]
            reach = [self.slack + 1] * self.sizes[u]
            for b, choices in enumerate(arcs[u]):
                choices[:] = [(a, t) for a, t in choices if t + before[b] <= self.slack]
                for a, t in choices:
                    reach[a] = min(reach[a], t + before[b])
            bounds.append(reach)
        self.localmask = [sum(1 << i for i in g) for g in D.bits]

    def proof(self, word):
        D = self.d
        # Five bits suffice for the rank in any single row's domain. Disjoint
        # sets of row digits can be joined by OR, then compared as integers.
        shift = {r: 5 * i for i, r in enumerate(reversed(D.rowids))}
        wordbits = sum((c == '1') << i for i, c in enumerate(word))
        messages = [None] * D.m
        for u in D.bottom:
            table = {}
            for a, label in enumerate(self.labels[u]):
                if (label ^ wordbits) & self.localmask[u] or self.bounds[u][a] > self.slack:
                    continue
                digits = sum(self.domains[r].index(code) << shift[r]
                             for r, code in zip(D.rows[u], self.choices[u][a]))
                val, num = 0, 1
                for c in D.children[u]:
                    delta, n, seq = messages[c][a]
                    val += delta
                    num *= n
                    digits |= seq
                if val <= self.slack:
                    table[a] = val, num, digits
            out = messages[u] = []
            for choices in self.arcs[u]:
                best, ways, witness = self.slack + 1, 0, 0
                for a, t in choices:
                    if a not in table:
                        continue
                    v, count, digits = table[a]
                    v += t
                    if v < best:
                        best, ways, witness = v, count, digits
                    elif v == best:
                        ways += count
                        witness = min(witness, digits)
                out.append((best, ways, witness))
        cost, ways, digits = messages[0][0]
        if cost > self.slack:
            return None
        owners = {r: self.domains[r][(digits >> shift[r]) & 31] for r in D.rowids}
        actions = [opts.index(tuple(owners[r] for r in rows))
                   for rows, opts in zip(D.rows, self.choices)]
        misses = {}
        for eid, change, u, masks, _ in self.votes:
            b = 0 if len(masks) == 1 else actions[D.parent[u]]
            if masks[b] >> actions[u] & 1:
                misses[eid] = change
        return dict(cost=self.optimum + cost, ways=ways, owners=owners, misses=misses)

    def evaluator(self):
        """Return a cached minimum-excess oracle for arbitrary partial claims."""
        D = self.d
        fail = self.slack + 1
        tables = [{} for _ in D.children]
        # An unclaimed branch contributes zero for each reachable parent.
        empty = [(0,) * len(row) for row in self.arcs]

        def visit(u, mask, bits):
            if not mask:
                return empty[u]
            key = (mask, bits)
            table = tables[u]
            if key in table:
                return table[key]
            m = mask & self.localmask[u]
            costs = [fail if (label ^ bits) & m else 0 for label in self.labels[u]]
            for c in D.children[u]:
                if mask & D.submask[c]:
                    ch = visit(c, mask & D.submask[c], bits & D.submask[c])
                    costs = [x + y for x, y in zip(costs, ch)]
            out = []
            for row in self.arcs[u]:
                v = fail
                for a, t in row:
                    cand = costs[a] + t
                    if cand < v:
                        v = cand
                        if not v:
                            break
                out.append(v)
            result = table[key] = tuple(out)
            return result

        return lambda mask, bits: visit(0, mask, bits)[0]
