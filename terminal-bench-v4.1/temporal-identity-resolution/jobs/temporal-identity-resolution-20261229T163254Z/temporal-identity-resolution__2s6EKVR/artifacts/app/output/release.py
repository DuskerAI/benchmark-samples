"""Deterministic bottom-up tree automata for releases and rejection certificates."""
from collections import defaultdict
from functools import cache


class Node:
    """A leaf reads the questions of one office. A join reads two disjoint subtrees."""
    def __init__(self, keys, table, bits=None, left=None, right=None):
        self.keys = keys
        self.n = len(keys)
        self.table = table
        self.bits = bits
        self.left, self.right = left, right
        self.parent = None
        if bits is None:
            left.parent = right.parent = self
            self.compute()
        else:
            self.mask = 0
            self.value = 0
            self.compute()

    def compute(self):
        ns = [0]*self.n
        if self.bits is not None:
            for x, i in enumerate(self.table):
                if x & self.mask == self.value:
                    ns[i] += 1
        else:
            b = self.right.count
            for k, row in zip(self.left.count, self.table):
                if k:
                    for j, l in zip(row, b):
                        if l:
                            ns[j] += k*l
        self.count = ns

    def marginals(self, context, ones):
        if self.bits is not None:
            for x, i in enumerate(self.table):
                n = context[i]
                if n:
                    for k, q in enumerate(self.bits):
                        if (x>>k)&1:
                            ones[q] += n
            return
        a, b = self.left, self.right
        ca, cb = [0]*a.n, [0]*b.n
        for i, row in enumerate(self.table):
            n = a.count[i]
            for j, u in enumerate(row):
                r = context[u]
                if r:
                    ca[i] += r*b.count[j]
                    cb[j] += r*n
        a.marginals(ca, ones)
        b.marginals(cb, ones)


def automaton(sides, word=None):
    # A state is one vector per snapshot, indexed by the possible local
    # owner assignments at the boundary. Each entry is the minimum additional
    # excess compatible with the subtree, capped using the outside lower bound.
    d = sides[0].d
    nodes = []
    leaves = []
    for i, questions in enumerate(d.questions):
        patterns = []
        caps = []
        edges = []
        for s in sides:
            possible = s.possible[i]
            patterns.append([s.pattern[i][u] for u in possible])
            caps.append(bytes(s.slack+1-s.outside[i][u] for u in possible))
            edges.append([[(k, s.reduced[i][v][u]) for k, u in enumerate(possible)
                           if s.reduced[i][v][u] + s.outside[d.parent[i]][v] <= s.slack]
                          for v in s.possible[d.parent[i]]])
        # Memoize the scalar operations separately so a repeated left vector
        # paired with many different right vectors costs only one projection.
        @cache
        def project(h, vec):
            s = sides[h]
            out = []
            for v, row in zip(s.possible[d.parent[i]], edges[h]):
                best = s.slack+1-s.outside[d.parent[i]][v]
                for j, c in row:
                    r = vec[j]+c
                    if r < best:
                        best = r
                out.append(best)
            return bytes(out)
        @cache
        def combine(h, x, y, last):
            z = bytes(a+b if a+b < c else c for a, b, c in zip(x, y, caps[h]))
            return project(h, z) if last else z
        children = [nodes[c] for c in d.children[i]]
        ids = {}
        t = []
        if word is not None:
            goal = sum((word[j] == "1") << k for k, j in enumerate(questions))
        for sym in range(1<<len(questions)):
            key = []
            for h, pats in enumerate(patterns):
                if word is None:
                    vec = bytes(0 if x == sym else c for x, c in zip(pats, caps[h]))
                else:
                    vec = bytes(0 if (x^goal)&sym == 0 else c for x, c in zip(pats, caps[h]))
                key.append(vec if children else project(h, vec))
            t.append(ids.setdefault(tuple(key), len(ids)))
        leaf = Node(list(ids), t, bits=questions)
        leaves.append(leaf)
        parts = [leaf]+children
        while len(parts) > 1:
            # Joining a local pattern to a child often suppresses a large
            # number of inner states before the second child is needed.
            if len(parts) == 3:
                if parts[1].n > parts[2].n:
                    parts[1], parts[2] = parts[2], parts[1]
                if parts[0].n > parts[2].n:
                    parts.reverse()
            a, b = parts[:2]
            ids = {}
            table = []
            last = len(parts) == 2
            for u in a.keys:
                row = []
                for v in b.keys:
                    if len(sides) == 1:
                        key = (combine(0, u[0], v[0], last),)
                    else:
                        key = (combine(0, u[0], v[0], last), combine(1, u[1], v[1], last))
                    row.append(ids.setdefault(key, len(ids)))
                table.append(row)
            a.keys = b.keys = None
            parts[:2] = [Node(list(ids), table, left=a, right=b)]
        nodes.append(parts[0])
        combine.cache_clear()
        project.cache_clear()
    return nodes[-1], leaves


def unrank(d, root, leaves, take, index):
    if index >= sum(root.count[i] for i in take):
        return None
    out = []
    for i, k in d.qpos:
        a = leaves[i]
        a.mask |= 1 << k
        old = []
        while a is not None:
            old.append((a, a.count))
            a.compute()
            a = a.parent
        nzero = sum(root.count[i] for i in take)
        if index < nzero:
            out.append("0")
        else:
            index -= nzero
            leaves[i].value |= 1 << k
            # Propagation is linear from the changed leaf to the root.
            for node, prev in old:
                node.count = [x-y for x, y in zip(prev, node.count)]
            out.append("1")
    return ''.join(out)


def certificates(s, word):
    d = s.d
    root, _ = automaton([s], word)
    bad = sum(1<<i for i, (vec,) in enumerate(root.keys) if vec[0] > s.slack)
    names = sorted(d.qid)
    rank = {name:1 << (d.m-1-j) for j, name in enumerate(names)}
    fees = [q["fee"] for q in d.public]
    ranks = [rank[q["id"]] for q in d.public]
    # Histograms as polynomials evaluated at a base greater than every
    # possible coefficient (so ordinary big-int multiplication convolves).
    shift = d.m+1
    def accumulate(ans, k, h, fee, n, r):
        if k in ans:
            prev, best, count, ids = ans[k]
            h += prev
            if best < fee:
                fee, n, r = best, count, ids
            elif best == fee:
                n += count
                r = max(r, ids)
        ans[k] = h, fee, n, r
    @cache
    def visit(a, accept):
        # accept is the set of states making the root infeasible with the
        # remainder fixed. A deletion in either child changes only that state.
        ans = {}
        if not accept:
            return ans
        if a.bits is not None:
            for x, k in enumerate(a.table):
                if (accept >> k)&1:
                    h = x
                    fee = r = 0
                    while h:
                        b = h & -h
                        if (accept >> a.table[x^b])&1:
                            break
                        q = a.bits[b.bit_length()-1]
                        fee += fees[q]
                        r |= ranks[q]
                        h -= b
                    else:
                        accumulate(ans, k, 1 << (x.bit_count()*shift), fee, 1, r)
            return ans
        L, R = a.left, a.right
        ok = [(accept >> j)&1 for j in range(a.n)]
        left = [0]*R.n
        right = [0]*L.n
        for i, row in enumerate(a.table):
            bit = 1<<i
            m = 0
            for j, k in enumerate(row):
                if ok[k]:
                    left[j] |= bit
                    m |= 1<<j
            right[i] = m
        for i, b in enumerate(right):
            if not b:
                continue
            for j, rv in visit(R, b).items():
                lv = visit(L, left[j]).get(i)
                if lv:
                    accumulate(ans, a.table[i][j], lv[0]*rv[0], lv[1]+rv[1], lv[2]*rv[2], lv[3]|rv[3])
        return ans
    results = {}
    for val in visit(root, bad).values():
        accumulate(results, 0, *val)
    visit.cache_clear()
    hist, fee, ways, mask = results[0]
    sizes = []
    k = 0
    while hist:
        h = hist & ((1<<shift)-1)
        if h:
            sizes.append([k, h])
        hist >>= shift
        k += 1
    return dict(sizes=sizes, fee=fee, ways=ways, ids=[x for x in names if rank[x]&mask])


def publications(d, sides):
    root, leaves = automaton(sides)
    hist = defaultdict(int)
    take = []
    for i, key in enumerate(root.keys):
        x, y = (z[0] if z[0] <= s.slack else -1 for s, z in zip(sides, key))
        if x < 0 and y < 0:
            continue
        hist[x, y] += root.count[i]
        group = "gain" if x < 0 else "loss" if y < 0 else "keep"
        if group == d.data["select"]:
            take.append(i)
    ones = [0]*d.m
    if take:
        root.marginals([int(i in take) for i in range(root.n)], ones)
    word = unrank(d, root, leaves, take, d.data["index"])
    proofs = [None, None] if word is None else [s.proof(word) for s in sides]
    audit = None
    if word is not None and None in proofs:
        audit = certificates(sides[proofs.index(None)], word)
    return dict(optima=[[s.optimum, s.ways] for s in sides],
                spectrum=[[x, y, c] for (x, y), c in sorted(hist.items())],
                ones=ones, word=word, proofs=proofs, audit=audit)
