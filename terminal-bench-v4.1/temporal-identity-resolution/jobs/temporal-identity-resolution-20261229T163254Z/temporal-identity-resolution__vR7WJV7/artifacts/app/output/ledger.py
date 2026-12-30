"""Dated ledger and exact dynamic programming on the office tree."""
from collections import defaultdict
from functools import cache
from itertools import product


class Ledger:
    def __init__(self, deliveries, cutoff):
        self.slots = defaultdict(list)
        self.cancels = defaultdict(list)
        records = {r['id']: r for r in deliveries if r['at'] <= cutoff}
        for r in sorted(records.values(), key=lambda r: (r['at'], r['id']), reverse=True):
            if r['kind'] == 'cancel':
                self.cancels[r['key']].append(r)
            else:
                self.slots[r['kind'], r['key']].append(r)
        self.ends = {}

    def live(self, r, d):
        if not (r['lo'] <= d < r['hi']):
            return False
        for c in self.cancels.get(r['id'], ()):
            if self.live(c, d):
                return False
        return True

    def lookup(self, kind, key, d):
        for r in self.slots.get((kind, key), ()):
            if self.live(r, d):
                return r['value'], r['id']
        return None, None

    def end(self, code, day):
        known = self.ends.setdefault(day, {})
        trail = []
        while code not in known:
            trail.append(code)
            nxt = self.lookup('merge', code, day)[0]
            if nxt is None:
                break
            code = nxt
        terminal = known.get(code, code)
        for c in trail:
            known[c] = terminal
        return terminal


def claims_bits(claims, positions):
    mask = value = 0
    for name, b in claims.items():
        pos = positions[name]
        mask |= 1 << pos
        value |= b << pos
    return mask, value


def independent_trees(req):
    """Separate independent row components that cross the same office edges.

    A connected component of the row comparison graph occupies a connected
    set of offices. Treating those components as separate subtrees avoids a
    Cartesian product of independent boundary states. Empty internal offices
    join the subtrees without introducing new owner choices.
    """
    rows = req['rows']
    offices = req['offices']
    if 'migration' in req or len(rows) == len(offices):
        return rows, offices
    parent = {r['id']: r['id'] for r in rows}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(x,y):
        a, b = find(x), find(y)
        parent[max(a,b)] = min(a,b)

    for q in req['evidence'] + req['public']:
        if not q['y'].startswith('@'):
            join(q['x'], q['y'])
    if 'reserve' in req:
        by_name = {q['id']:q['x'] for q in req['public']}
        for name,signals in req['reserve']['channels'].items():
            for gate,_,_ in signals:
                if gate is not None:
                    join(by_name[name],by_name[gate])
    links = {off['id']:off['parent'] for off in offices}
    nodes = {(r['office'],find(r['id'])) for r in rows}
    if len(nodes) == len(offices):
        return rows,offices
    roots = []
    new_offices = []
    for off,component in sorted(nodes):
        up = (links[off],component)
        if up in nodes:
            new_offices.append(dict(id=(off,component),parent=up))
        else:
            roots.append((off,component))
    if len(roots) > 1 and len(roots) == len(nodes):
        # No component crosses offices in this case.
        return rows,offices
    while len(roots)>1:
        merged = []
        for i in range(0,len(roots)-1,2):
            group = ('@',str(len(new_offices)))
            new_offices.append(dict(id=roots[i],parent=group))
            new_offices.append(dict(id=roots[i+1],parent=group))
            merged.append(group)
        if len(roots)%2:
            merged.append(roots[-1])
        roots = merged
    new_offices.append(dict(id=roots[0],parent=None))
    return [dict(r,office=(r['office'],find(r['id']))) for r in rows], new_offices


class District:
    def __init__(self, req):
        self.req = req
        self.public = req['public']
        self.n = len(self.public)
        self.pos = {q['id']: i for i, q in enumerate(self.public)}
        rows, offices = independent_trees(req)
        sons = defaultdict(list)
        for off in offices:
            sons[off['parent']].append(off['id'])
        @cache
        def size(x):
            return 1 + sum(size(y) for y in sons[x])
        self.index = {}
        self.children = []
        self.parent = []
        def number(name, parent):
            i = self.index[name] = len(self.index)
            self.parent.append(parent)
            self.children.append([])
            # Keep the largest child last so ancestors need not stay open on a chain.
            for y in sorted(sons[name], key=lambda c: (size(c), c)):
                self.children[i].append(number(y, i))
            return i
        number(sons[None][0], -1)
        self.m = len(self.index)
        self.rows = [[] for _ in self.children]
        self.row_info = {}
        self.row_rank = {}
        for k, r in enumerate(sorted(rows, key=lambda r: r['id'])):
            i = self.index[r['office']]
            self.row_info[r['id']] = i, len(self.rows[i])
            self.rows[i].append(r)
            self.row_rank[r['id']] = len(req['rows'])-1-k
        self.questions = [[] for _ in self.children]
        for j, q in enumerate(self.public):
            self.questions[self.row_info[q['x']][0]].append(j)
        self.order = [j for group in self.questions for j in group]
        self.level = [0]*self.n
        for i, j in enumerate(self.order):
            self.level[j] = i
        self.local_masks = [sum(1 << j for j in qs) for qs in self.questions]
        self.sub_masks = self.local_masks.copy()
        for i in reversed(range(1, self.m)):
            self.sub_masks[self.parent[i]] |= self.sub_masks[i]

    def snapshot(self, through, slack, extra=(), keep_factors=False):
        return Snapshot(self, Ledger(self.req['log'] + list(extra), through), slack, keep_factors)


class Snapshot:
    def __init__(self, d, ledger, slack, keep_factors):
        self.d, self.slack = d, slack
        self.states, self.encoded, self.domains = [], [], {}
        self.qbits = []
        self.local, self.edge = [], []
        self.factors, self.votes = [], []
        for i, rows in enumerate(d.rows):
            domains = []
            for r in rows:
                day = r['day']
                owners = set()
                for key in r['keys']:
                    code = ledger.lookup('lease', key, day)[0]
                    if code is not None:
                        owners.add(ledger.end(code, day))
                dom = self.domains[r['id']] = sorted(owners)
                domains.append(dom)
            ss = list(product(*domains))
            self.states.append(ss)
            self.encoded.append([
                sum(dom.index(c) << (5*d.row_rank[r['id']])
                    for dom, c, r in zip(domains, state, rows))
                for state in ss])
            self.qbits.append([0]*len(ss))
            self.local.append([0]*len(ss))
            nparent = len(self.states[d.parent[i]]) if i else 1
            self.edge.append([[0]*len(ss) for _ in range(nparent)])
        def labels(q):
            i, x = d.row_info[q['x']]
            day = q['day']
            a = [ledger.end(s[x], day) for s in self.states[i]]
            if q['y'].startswith('@'):
                b = [ledger.end(q['y'][1:], day)]*len(a)
                return i, i, a, b
            j, y = d.row_info[q['y']]
            b = [ledger.end(s[y], day) for s in self.states[j]]
            if j < i:
                return j, i, b, a
            return i, j, a, b
        for k, q in enumerate(d.public):
            i, j, a, b = labels(q)
            for s, (x, y) in enumerate(zip(a, b)):
                if x == y:
                    self.qbits[i][s] |= 1 << k
        votes = []
        for q in d.req['evidence']:
            val, cid = ledger.lookup('vote', q['id'], q['day'])
            if val is not None:
                votes.append((q, cid, val[0], val[1]))
        self.inf = inf = sum(v[3] or 0 for v in votes) + slack + 1
        for q, cid, want, cost in votes:
            i, j, a, b = labels(q)
            eid = q['id']
            self.votes.append((eid, cid, want, i, j, a, b))
            penalty = inf if cost is None else cost
            if i == j:
                bad = [s for s, (x,y) in enumerate(zip(a,b)) if (x == y) != want]
                for s in bad:
                    self.local[i][s] += penalty
            else:
                bad = [(p,s) for p,x in enumerate(a) for s,y in enumerate(b) if (x == y) != want]
                for p, s in bad:
                    self.edge[j][p][s] += penalty
            if keep_factors and bad:
                self.factors.append((eid, j, i==j, bad, cost))
        self.optimum, self.ways, _ = self.solve()
        self.normalize()
        self.claim_cache = [dict() for _ in d.children]

    def solve(self, bits=None):
        """Min-cost, count ties, and minimize an encoding of the entire owner sequence."""
        d = self.d
        dp = [None]*d.m
        for i in reversed(range(d.m)):
            body = []
            for s, val in enumerate(self.local[i]):
                if bits is not None and self.qbits[i][s] != (bits & d.local_masks[i]):
                    continue
                ways = 1
                first = self.encoded[i][s]
                for c in d.children[i]:
                    delta, k, history = dp[c][s]
                    val += delta
                    ways *= k
                    first |= history
                if val < self.inf:
                    body.append((s, val, ways, first))
            dp[i] = []
            for link in self.edge[i]:
                best, count, first = self.inf, 0, 0
                for s, val, k, history in body:
                    cost = val + link[s]
                    if cost < best:
                        best, count, first = cost, k, history
                    elif cost == best:
                        count += k
                        first = min(first, history)
                dp[i].append((best, count, first))
        if bits is None:
            self.base = [[z[0] for z in table] for table in dp]
        return dp[0][0]

    def proof(self, bits):
        cost, ways, encoded = self.solve(bits)
        owners = {r: self.domains[r][(encoded >> (5*k)) & 31] for r,k in self.d.row_rank.items()}
        indices = [self.states[i].index(tuple(owners[r['id']] for r in rows))
                   for i, rows in enumerate(self.d.rows)]
        misses = {eid: cid for eid,cid,want,i,j,a,b in self.votes
                  if (a[indices[i]] == b[indices[j]]) != want}
        return dict(cost=cost, ways=ways, owners=owners, misses=misses)

    def normalize(self):
        # Subtract each unrestricted subtree minimum from its contribution.
        # The resulting local nonnegative costs telescope to the full excess.
        d = self.d
        self.options = []
        self.reach = []
        for i in range(d.m):
            inside = [x + sum(self.base[c][s] for c in d.children[i])
                      for s, x in enumerate(self.local[i])]
            before = self.reach[d.parent[i]] if i else [0]
            reach = [self.slack+1]*len(inside)
            table = []
            for p, costs in enumerate(self.edge[i]):
                choices = []
                if before[p] <= self.slack:
                    for s, x in enumerate(inside):
                        delta = x+costs[s]-self.base[i][p]
                        if before[p]+delta <= self.slack:
                            reach[s] = min(reach[s], before[p]+delta)
                            choices.append((s, delta))
                table.append(tuple(choices))
            self.options.append(table)
            self.reach.append(reach)

    def excess(self, mask, value):
        """Partial publication query. Cache restrictions local to each subtree."""
        d = self.d
        cap = self.slack+1
        def visit(i, m, v):
            key = m, v
            tab = self.claim_cache[i]
            if key in tab:
                return tab[key]
            kids = []
            for c in d.children[i]:
                cm = m & d.sub_masks[c]
                if cm:
                    kids.append(visit(c, cm, v & cm))
            local = m & d.local_masks[i]
            want = v & local
            body = [cap if b & local != want else sum(k[s] for k in kids)
                    for s, b in enumerate(self.qbits[i])]
            result = tuple(min((body[s]+cost for s,cost in opts), default=cap)
                           for opts in self.options[i])
            tab[key] = result
            return result
        return visit(0, mask, value)[0] if mask else 0

    def public_items(self, levels):
        return [[[(levels[j], b >> j & 1) for j in self.d.questions[i]] for b in bits]
                for i, bits in enumerate(self.qbits)]

    def release(self, dd, items=None):
        """For each budget build the union of attainable public words as a BDD.

        Items for a state may additionally expose pin codes for a reserve request.
        """
        d = self.d
        if items is None:
            items = self.public_items(d.level)
        patterns = [[dd.cube(a) if a is not None else 0 for a in group] for group in items]
        either, both = dd.either, dd.both
        @cache
        def body(i, s, budget):
            z = patterns[i][s]
            children = d.children[i]
            if not z or not children:
                return z
            if len(children) == 1:
                return both(z, subtree(children[0], s, budget))
            a, b = children
            branches = 0
            for k in range(budget+1):
                x = subtree(a, s, k)
                if x and (k == budget or subtree(b, s, budget-k) != subtree(b, s, budget-k-1)):
                    branches = either(branches, both(x, subtree(b, s, budget-k)))
            return both(z, branches)
        @cache
        def subtree(i, p, budget):
            result = 0
            for s, cost in self.options[i][p]:
                if cost <= budget:
                    result = either(result, body(i, s, budget-cost))
            return result
        roots = [subtree(0, 0, k) for k in range(self.slack+1)]
        body.cache_clear()
        subtree.cache_clear()
        return roots
