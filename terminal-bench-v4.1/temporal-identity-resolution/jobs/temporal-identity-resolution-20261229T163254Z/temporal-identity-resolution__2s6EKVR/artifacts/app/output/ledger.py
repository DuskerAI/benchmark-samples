"""Reconstruct the dated ledger and factor its cost over the office tree."""
from collections import defaultdict
from functools import cache
from itertools import product
from decimal import Decimal

# No conversion of finite penalties to machine floating point, even for
# sums that also include a hard violation.
inf = Decimal("Infinity")


class District:
    def __init__(self, data):
        self.data = data
        self.public = data["public"]
        self.qid = {q["id"]: i for i, q in enumerate(self.public)}
        self.m = len(self.public)
        # Different connected components need never share a boundary
        # assignment. Split the office bags and link the resulting forest
        # with empty binary joins, keeping the original global budgets.
        link = {r["id"]:r["id"] for r in data["rows"]}
        def find(x):
            while x != link[x]:
                link[x] = link[link[x]]
                x = link[x]
            return x
        def connect(x, y):
            a, b = find(x), find(y)
            if a != b:
                link[max(a, b)] = min(a, b)
        for q in self.public+data["evidence"]:
            if not q["y"].startswith("@"):
                connect(q["x"], q["y"])
        if "reserve" in data:
            for name, channels in data["reserve"]["channels"].items():
                for gate, _, _ in channels:
                    if gate is not None:
                        connect(self.public[self.qid[name]]["x"], self.public[self.qid[gate]]["x"])
        up = {o["id"]:o["parent"] for o in data["offices"]}
        bags = {(r["office"], find(r["id"])) for r in data["rows"]}
        ch = defaultdict(list)
        for office, component in sorted(bags):
            parent = (up[office], component)
            ch[parent if parent in bags else None].append((office, component))
        self.children = []
        idx = {}
        def post(o):
            children = [post(c) for c in ch[o]]
            idx[o] = len(self.children)
            self.children.append(children)
            return idx[o]
        roots = [post(o) for o in ch[None]]
        while len(roots) > 1:
            nxt = []
            for j in range(0, len(roots)-1, 2):
                nxt.append(len(self.children))
                self.children.append(roots[j:j+2])
            roots = nxt+roots[2*len(nxt):]
        self.n = n = len(self.children)
        self.parent = [n] * n
        for i, children in enumerate(self.children):
            for c in children:
                self.parent[c] = i
        self.rows = [[] for i in range(n)]
        self.rowpos = {}
        self.rowids = []
        self.rankshift = {}
        for r in sorted(data["rows"], key=lambda r:r["id"]):
            i = idx[r["office"], find(r["id"])]
            k = r["id"]
            self.rowpos[k] = (i, len(self.rows[i]))
            self.rows[i].append(r)
            self.rowids.append(k)
        for i, k in enumerate(reversed(self.rowids)):
            self.rankshift[k] = i*5
        self.questions = [[] for i in range(n)]
        self.qpos = []
        for j, q in enumerate(self.public):
            i = self.rowpos[q["x"]][0]
            self.qpos.append((i, len(self.questions[i])))
            self.questions[i].append(j)

    def claim(self, claims):
        """Masks in the input question order."""
        mask = val = 0
        for name, b in claims.items():
            p = 1 << self.qid[name]
            mask |= p
            if b:
                val |= p
        return mask, val


class Ledger:
    def __init__(self, entries, cutoff):
        edits = {e["id"]:e for e in entries if e["at"] <= cutoff}
        self.slots = slots = defaultdict(list)
        self.cancels = cancels = defaultdict(list)
        for e in sorted(edits.values(), key=lambda t:(t["at"], t["id"]), reverse=True):
            rec = (e["lo"], e["hi"], e["id"], e["value"])
            if e["kind"] == "cancel":
                cancels[e["key"]].append(rec)
            else:
                slots[e["kind"], e["key"]].append(rec)
        self.terminals = {}

    def canceled(self, key, day):
        for lo, hi, name, _ in self.cancels.get(key, ()):
            if lo <= day < hi and not self.canceled(name, day):
                return True
        return False

    def lookup(self, kind, key, day):
        for lo, hi, name, val in self.slots.get((kind, key), ()):
            if lo <= day < hi and not self.canceled(name, day):
                return name, val
        return None, None

    def end(self, code, day):
        t = self.terminals
        path = []
        while (code, day) not in t:
            path.append((code, day))
            nxt = self.lookup("merge", code, day)[1]
            if nxt is None:
                break
            code = nxt
        final = t.get((code, day), code)
        for k in path:
            t[k] = final
        return final

    def domain(self, row):
        d = row["day"]
        return sorted({self.end(c, d) for k in row["keys"]
                       if (c := self.lookup("lease", k, d)[1]) is not None})


class Snapshot:
    def __init__(self, district, cutoff, slack, extra=(), review=None):
        self.d = d = district
        self.slack = slack
        log = Ledger(d.data["log"] + list(extra), cutoff)
        self.domains = domains = {r["id"]:log.domain(r) for r in d.data["rows"]}
        self.states = states = [list(product(*(domains[r["id"]] for r in rows))) for rows in d.rows]
        states.append([()])  # a single fictitious parent state above the root
        self.pattern = pat = [[0]*len(s) for s in states]
        # The edge into an office includes its own unary costs.
        self.cost = cost = [[[0]*len(states[i]) for _ in states[p]] for i, p in enumerate(d.parent)]
        self.fixed = [[[0]*len(row) for row in e] for e in cost] if review else None
        self.evid = []
        self.providers = providers = defaultdict(list)
        self.optional = optional = [defaultdict(list) for _ in range(d.n)]
        if review:
            for provider, ids in review["providers"].items():
                for e in ids:
                    providers[e].append(provider)
        def values(x, day):
            if x.startswith("@"):
                return None, [log.end(x[1:], day)]
            i, k = d.rowpos[x]
            return i, [log.end(s[k], day) for s in states[i]]
        for j, q in enumerate(d.public):
            i, local = d.qpos[j]
            a = values(q["x"], q["day"])[1]
            h, b = values(q["y"], q["day"])
            for u, x in enumerate(a):
                if x == b[0 if h is None else u]:
                    pat[i][u] |= 1 << local
        for q in d.data["evidence"]:
            key = q["id"]
            rec, vote = log.lookup("vote", key, q["day"])
            if vote is None:
                continue
            bit, w = vote
            w = inf if w is None else w
            i, a = values(q["x"], q["day"])
            h, b = values(q["y"], q["day"])
            if h is not None and h < i:
                i, h, a, b = h, i, b, a
            if h is None or h == i:
                bad = [u for u, x in enumerate(a) if (x == b[0 if h is None else u]) != bit]
                bads = [bad]*len(cost[i])
            else:
                bads = [[u for u, x in enumerate(a) if (x == y) != bit] for y in b]
            self.evid.append((key, rec, i, bads))
            prov = tuple(sorted(set(providers.get(key, ()))))
            for v, bad in enumerate(bads):
                row = cost[i][v]
                for u in bad:
                    row[u] += w
                    if prov:
                        optional[i][v, u].append((prov, w))
                    elif review:
                        self.fixed[i][v][u] += w
        self.optimum, self.ways, self.base, _ = self.solve()
        # Reduced edge costs telescope to excess. All are nonnegative.
        # Also compute the minimum outside excess of each state.
        self.reduced = reduced = [None]*d.n
        self.outside = outer = [None]*d.n + [[0]]
        self.possible = [None]*d.n
        for i in reversed(range(d.n)):
            p = d.parent[i]
            below = [sum(self.base[c][u] for c in d.children[i]) for u in range(len(states[i]))]
            z = [inf]*len(states[i])
            mat = []
            for v, row in enumerate(cost[i]):
                base = self.base[i][v]
                line = [slack+1]*len(row)
                if base != inf and outer[p][v] <= slack:
                    for u, x in enumerate(row):
                        delta = x + below[u] - base
                        r = delta + outer[p][v]
                        if r <= slack:
                            line[u] = delta
                            if r < z[u]:
                                z[u] = r
                mat.append(line)
            outer[i] = z
            reduced[i] = mat
            self.possible[i] = [u for u, x in enumerate(z) if x <= slack]
        self.possible.append([0])

    def solve(self, word=None):
        d = self.d
        costs, ways, witnesses = [], [], []
        for i in range(d.n):
            children = d.children[i]
            n = len(self.states[i])
            subcost = [0]*n
            ways_here = [1]*n
            first = [0]*n
            if word is not None:
                goal = sum((word[j] == "1") << k for k, j in enumerate(d.questions[i]))
                for u, state in enumerate(self.states[i]):
                    if self.pattern[i][u] != goal:
                        subcost[u] = inf
                    else:
                        first[u] = sum(self.domains[r["id"]].index(x) << d.rankshift[r["id"]]
                                       for r, x in zip(d.rows[i], state))
            for c in children:
                for u in range(n):
                    subcost[u] += costs[c][u]
                    ways_here[u] *= ways[c][u]
                    first[u] |= witnesses[c][u]
            cs, ns, fs = [], [], []
            for row in self.cost[i]:
                best, k, f = inf, 0, 0
                for u, edge in enumerate(row):
                    val = subcost[u]+edge
                    if val < best:
                        best, k, f = val, ways_here[u], first[u]
                    elif val == best and best != inf:
                        k += ways_here[u]
                        if first[u] < f:
                            f = first[u]
                cs.append(best)
                ns.append(k)
                fs.append(f)
            costs.append(cs)
            ways.append(ns)
            witnesses.append(fs)
        return costs[-1][0], ways[-1][0], costs, witnesses[-1][0]

    def proof(self, word):
        cost, ways, _, witness = self.solve(word)
        if cost > self.optimum+self.slack:
            return None
        d = self.d
        owners = {k:self.domains[k][(witness >> d.rankshift[k]) & 31] for k in d.rowids}
        selected = [self.states[i].index(tuple(owners[r["id"]] for r in rows))
                    for i, rows in enumerate(d.rows)] + [0]
        misses = {key:rec for key, rec, i, bad in self.evid if selected[i] in bad[selected[d.parent[i]]]}
        return dict(cost=cost, ways=ways, owners=owners, misses=misses)

    def claim_solver(self):
        """Compile a memoized conditional minimization over arbitrary public masks."""
        d = self.d
        cap = self.slack+1
        funcs = []
        for i in range(d.n):
            def build(i):
                q = d.questions[i]
                loc = sum(1 << j for j in q)
                ch = [funcs[c] for c in d.children[i]]
                allbits = loc | sum(a for a, f in ch)
                pats = [sum(1 << j for k, j in enumerate(q) if x >> k & 1) for x in self.pattern[i]]
                zero = (0,)*len(self.reduced[i])
                dead = (cap,)*len(zero)
                @cache
                def solve(mask, val):
                    if not mask:
                        return zero
                    m = mask & loc
                    v = val & loc
                    allowed = [u for u in self.possible[i] if pats[u] & m == v]
                    if not allowed:
                        return dead
                    extra = [f(mask & bits, val & bits) for bits, f in ch if mask & bits]
                    add = [(u, sum(t[u] for t in extra)) for u in allowed]
                    ans = []
                    for row in self.reduced[i]:
                        best = cap
                        for u, z in add:
                            x = row[u]+z
                            if x < best:
                                best = x
                        ans.append(best)
                    return tuple(ans)
                return allbits, solve
            funcs.append(build(i))
        root = funcs[-1][1]
        return lambda mask, val: root(mask, val)[0]
