"""Joint future publications with common private pins and observable channels."""
from functools import cache
from math import gcd, prod
from itertools import product
from collections import defaultdict, Counter
from diagrams import Diagram, compile_cost, office_order, pair_ranks


def books(d, ss, req, dispatch):
    W = len(ss)
    pins = {r:sorted(set.intersection(*(set(s.domains[r]) for s in ss))) for r in req["pins"]}
    if any(not a for a in pins.values()):
        return None
    order = []
    positions = []
    office = []
    bookvars = []
    for i in office_order(d):
        qlist = sorted(d.questions[i], key=lambda j:j not in dispatch)
        for j in qlist:
            order.append(j)
            office.append(i)
            positions.append(len(bookvars))
            if j in dispatch:
                bookvars.append((j, -1))
            else:
                bookvars.extend((j, w) for w in range(W))
        for row in d.rows[i]:
            if row["id"] in pins:
                order.append(row["id"])
                positions.append(None)
                office.append(i)
    office.append(-1)
    ds, starts = zip(*(compile_cost(s, order, pins) for s in ss))
    g = Diagram()
    fronts = [()]
    ids = {}
    def intern(front):
        k = ids.get(front)
        if k is None:
            ids[front] = k = len(fronts)
            fronts.append(front)
        return k
    def envelope(a, b):
        f = sorted(set(fronts[a])|set(fronts[b]))
        out = []
        for x in f:
            if not any(all(v <= u for v, u in zip(y, x)) for y in out):
                out.append(x)
        return intern(tuple(out))
    join = g.operation(envelope, idem=True)

    @cache
    def partition(j, answers):
        channels = req["channels"][d.public[j]["id"]]
        open_signals = [r for gate, b, r in channels if gate is None or (answers>>d.qid[gate])&1 == b]
        seen = {}
        return [seen.setdefault(tuple(r[w] for r in open_signals), w) for w in range(W)]

    @cache
    def walk(i, roots, gates):
        if not all(roots):
            return 0
        if i == len(order):
            return -intern((tuple(-r-1 for r in roots),))
        j = order[i]
        more = office[i] == office[i+1]
        shared = isinstance(j, str)
        steps = [dd.step(i, r, len(pins[j]) if shared else 2) for dd, r in zip(ds, roots)]
        if shared:
            # Existentially forget each private owner only after synchronizing
            # it in all futures. Alternatives for the same book form a front.
            out = 0
            for t in zip(*steps):
                if all(t):
                    out = join(out, walk(i+1, t, 0))
            return out
        pos = positions[i]
        if j in dispatch:
            v = []
            for b, t in enumerate(zip(*steps)):
                sub = gates | (b<<j) if more else 0
                v.append(walk(i+1, t, sub) if all(t) else 0)
            return g.node(pos, tuple(v))
        group = partition(j, gates)
        def choose(w, prefix, mask):
            if w == W:
                return walk(i+1, prefix, gates if more else 0)
            branches = [0, 0]
            for b, u in enumerate(steps[w]):
                if u and (group[w] == w or ((mask>>group[w])&1) == b):
                    branches[b] = choose(w+1, prefix+(u,), mask|(b<<w))
            return g.node(pos+w, tuple(branches))
        return choose(0, (), 0)
    root = walk(0, starts, 0)
    walk.cache_clear()
    join.cache_clear()
    return g, root, fronts, bookvars


class Marginal:
    """A diagram of multiplicities. Divide out the common integer factor
    of both branches so scaled copies of the same suffix share a node."""
    def __init__(self):
        self.edges = [None]
        self.level = [None]
        self.ids = {}

    def node(self, i, x, y):
        (a, u), (b, v) = x, y
        f = gcd(a, b)
        if not f:
            return 0, 0
        key = (i, a//f, u, b//f, v)
        h = self.ids.get(key)
        if h is None:
            h = self.ids[key] = len(self.level)
            self.level.append(i)
            self.edges.append(key[1:])
        return f, h

    def forget(self, variables, w):
        # Determinize after forgetting one future. Each frontier vector
        # counts the suffix states still possible for one observed prefix.
        # Only one layer of these sparse vectors is needed at a time.
        factor, root = self.start
        active = {((root, 1),):0}
        stack = []
        while True:
            node = next(iter(active))[0][0]
            if not node:
                break
            i = self.level[node]
            forget = variables[i][1] == w
            following = {}
            transitions = []
            def label(m):
                if not m:
                    return 0, 0
                if len(m) == 1:
                    z, k = next(iter(m.items()))
                    vec = ((z, 1),)
                else:
                    k = gcd(*m.values())
                    vec = tuple(sorted(m.items())) if k == 1 else tuple(sorted((v, n//k) for v, n in m.items()))
                return k, following.setdefault(vec, len(following))
            for row in active:
                x = {}
                y = x if forget else {}
                for z, c in row:
                    a, l, b, h = self.edges[z]
                    if a:
                        x[l] = x.get(l, 0)+a*c
                    if b:
                        y[h] = y.get(h, 0)+b*c
                if forget:
                    transitions.append(label(x))
                else:
                    transitions.append((*label(x), *label(y)))
            stack.append((i, forget, transitions))
            active = following
        target = Marginal()
        child = [(1, 0)]
        while stack:
            i, drop, transitions = stack.pop()
            parent = []
            if drop:
                for a, x in transitions:
                    f, l = child[x]
                    parent.append((a*f, l))
            else:
                for a, x, b, y in transitions:
                    f, l = child[x]
                    t, h = child[y]
                    parent.append(target.node(i, (a*f, l if a else 0), (b*t, h if b else 0)))
            child = parent
        t, u = child[0]
        target.start = factor*t, u
        target.ids.clear()
        return target

    def square_sum(self):
        @cache
        def f(u):
            if not u:
                return 1
            a, x, b, y = self.edges[u]
            return a*a*f(x)+b*b*f(y)
        m, u = self.start
        ans = m*m*f(u)
        f.cache_clear()
        return ans

    def restrict(self, choices):
        out = Marginal()
        @cache
        def sub(u):
            if not u:
                return 1, 0
            i = self.level[u]
            a, l, b, h = self.edges[u]
            if i in choices:
                f, u = (b, h) if choices[i] else (a, l)
                if not f:
                    return 0, 0
                v, t = sub(u)
                return f*v, t
            m, x = sub(l)
            n, y = sub(h)
            return out.node(i, (a*m, x), (b*n, y))
        f, u = self.start
        g, t = sub(u)
        out.start = f*g, t
        out.ids.clear()
        sub.cache_clear()
        return out

    def pick(self, k, bookvars, answers):
        # All remaining variables are from one future. The leaf weight
        # counts completions by the later futures.
        factor, root = self.start
        layers = defaultdict(list)
        counts = [1]
        for u in range(1, len(self.level)):
            a, x, b, y = self.edges[u]
            counts.append(a*counts[x]+b*counts[y])
            layers[self.level[u]].append((u, a, x, b, y))
        positions = sorted(layers)
        for pos in sorted(positions, key=lambda j:bookvars[j][0]):
            before = []
            for i in reversed(positions):
                if i > pos:
                    continue
                branch = 0 if i == pos else answers.get(i, -1)
                for u, a, x, b, y in layers[i]:
                    before.append((u, counts[u]))
                    if branch == -1:
                        counts[u] = a*counts[x]+b*counts[y]
                    else:
                        counts[u] = b*counts[y] if branch else a*counts[x]
            left = factor*counts[root]
            if k < left:
                answers[pos] = 0
            else:
                answers[pos] = 1
                k -= left
                for u, c in before:
                    counts[u] = c-counts[u]
        return k

    def expand(self):
        h = Diagram()
        @cache
        def visit(m, u):
            if not m or not u:
                return -m
            i = self.level[u]
            a, l, b, r = self.edges[u]
            return h.node(i, (visit(m*a, l), visit(m*b, r)))
        r = visit(*self.start)
        visit.cache_clear()
        return h, r


def marginals(g, root, bookvars, W):
    full = Marginal()
    @cache
    def boolean(u):
        if u <= 0:
            return int(bool(u)), 0
        x, y = g.edges[u]
        return full.node(g.level[u], boolean(x), boolean(y))
    full.start = boolean(root)
    boolean.cache_clear()
    full.ids.clear()
    changes = [0]*(1<<W)
    prefixes = [None]*W
    def visit(m, mask, w):
        changes[mask] = m.square_sum()
        if mask == (1<<W)-(1<<w):
            if not w:
                return m.expand()
            prefixes[w-1] = m
        leaf = None
        for i in range(w-1, -1, -1):
            result = visit(m.forget(bookvars, i), mask|(1<<i), i)
            if result is not None:
                leaf = result
        return leaf
    h, hr = visit(full, 0, W)
    for w in range(W):
        for mask in range(1<<W):
            if mask>>w&1:
                changes[mask] -= changes[mask^(1<<w)]
    return h, hr, [0]+[n//2 for n in changes[1:]], prefixes


def separate(d, ss, req, dispatch):
    # Check if fixing the heading separates every pair of worlds. This
    # also handles a pin whose common owner is already forced.
    W = len(ss)
    pins = {r:sorted(set.intersection(*(set(s.domains[r]) for s in ss))) for r in req["pins"]}
    if any(len(a) != 1 for a in pins.values()):
        return None
    for j, q in enumerate(d.public):
        if j in dispatch:
            continue
        signals = req["channels"][q["id"]]
        for a in range(W):
            for b in range(a):
                split = {(gate, v) for gate, v, read in signals if read[a] != read[b]}
                if not any(x is None or (x, 1-v) in split for x, v in split):
                    return None
    order = []
    questions = []
    for i in office_order(d):
        order.extend(d.questions[i])
        questions.extend(d.questions[i])
        order.extend(r["id"] for r in d.rows[i] if r["id"] in pins)
    head = [j for j in questions if j in dispatch]
    heading_order = sorted(range(len(head)), key=head.__getitem__)
    headpos = {j:i for i, j in enumerate(head)}
    book_order = sorted(range(len(questions)), key=questions.__getitem__)
    histograms = {}
    def intern(v):
        return histograms.setdefault(v, len(histograms)+1)
    def single(s):
        dd, start = compile_cost(s, order, pins)
        words = Diagram()
        heads = Diagram()
        byid = {}
        def label(t):
            h = intern(t)
            byid[h] = t
            return h
        def plus(a, b):
            return label(tuple(x+y for x, y in zip(byid[a], byid[b])))
        add = heads.operation(plus)
        @cache
        def go(i, t, pos):
            if not t:
                return 0, 0
            if i == len(order):
                return t, -label(tuple(int(j == -t-1) for j in range(s.slack+1)))
            j = order[i]
            if isinstance(j, str):
                return go(i+1, dd.step(i, t, 1)[0], pos)
            (a, x), (b, y) = [go(i+1, u, pos+1) for u in dd.step(i, t)]
            z = heads.node(headpos[j], (x, y)) if j in dispatch else add(x, y)
            return words.node(pos, (a, b)), z
        word, h = go(0, start, 0)
        go.cache_clear()
        add.cache_clear()
        return words, word, heads, h
    items = [single(s) for s in ss]
    lookup = {k:t for t, k in histograms.items()}
    product_graph = Diagram()
    family = {}
    @cache
    def combine(states):
        if not all(states):
            return 0
        if states[0] < 0:
            return -family.setdefault(tuple(lookup[-z] for z in states), len(family)+1)
        k = items[0][2].level[states[0]]
        children = [s[2].edges[z] for s, z in zip(items, states)]
        return product_graph.node(k, tuple(combine(t) for t in zip(*children)))
    root = combine(tuple(s[3] for s in items))
    combine.cache_clear()
    counts = product_graph.histogram(root)
    multiplicity = {}
    front = Counter()
    changes = [0]*(1<<W)
    sizes = {}
    for axes, h in family.items():
        ns = [sum(x) for x in axes]
        sizes[h] = ns
        num = multiplicity[h] = prod(ns)
        for point in product(*[[(j, n) for j, n in enumerate(line) if n] for line in axes]):
            front[tuple(x[0] for x in point)] += counts[h]*prod(x[1] for x in point)
        for mask in range(1, 1<<W):
            changes[mask] += counts[h]*num*prod(n-1 for w, n in enumerate(ns) if (mask>>w)&1)//2
    capacity = Counter()
    for h, n in counts.items():
        capacity[multiplicity[h]] += n

    @cache
    def choose(low, high, index, alt):
        selector = product_graph.selector(root, lambda h: int(low <= multiplicity[h] <= high))
        hit = selector.pick(index, heading_order)
        if hit is None:
            return None
        vals, _, key = hit
        heading = ''.join(str(vals[j]) for j in heading_order)
        fixed = {i:vals[headpos[q]] for i, q in enumerate(questions) if q in dispatch}
        count = multiplicity[key]
        def one(k):
            t = count
            book = []
            vector = []
            for w, (g, x, _, _) in enumerate(items):
                t //= sizes[key][w]
                j, k = divmod(k, t)
                # Restrict to this heading before ranking the world's answer.
                layer = Diagram()
                @cache
                def restrict(u):
                    if u <= 0:
                        return u
                    i = g.level[u]
                    edge = g.edges[u]
                    if i in fixed:
                        return restrict(edge[fixed[i]])
                    return layer.node(i, tuple(restrict(v) for v in edge))
                y = restrict(x)
                restrict.cache_clear()
                active = [i for i in range(len(questions)) if i not in fixed]
                ranked = sorted(range(len(active)), key=lambda k:questions[active[k]])
                v, _, cost = layer.selector(y, lambda k:1).pick(j, ranked)
                word = fixed|dict(zip(active, v))
                book.append(''.join(str(word[i]) for i in book_order))
                vector.append(cost-1)
            return dict(book=book, front=[vector])
        p = pair_ranks(count, alt)
        return dict(heading=heading, count=count, backup=None if p is None else [one(i) for i in p])
    return dict(fronts=[[[v], n] for v, n in sorted(front.items())], capacity=sorted(capacity.items()),
                changes=changes, picks=[choose(t["low"], t["high"], t["index"], t["alternate"])
                                       for t in req["tickets"]])


def reserve(d, ss, req):
    W = len(ss)
    dispatch = {d.qid[k] for k in req["dispatch"]}
    split = separate(d, ss, req, dispatch)
    if split is not None:
        return split
    built = books(d, ss, req, dispatch)
    if not built or not built[1]:
        return dict(fronts=[], capacity=[], changes=[0]*(1<<W), picks=[None]*len(req["tickets"]))
    g, root, fronts, bookvars = built
    hist = g.histogram(root)
    by_front = sorted([fronts[k], n] for k, n in hist.items())
    g.ids.clear()
    h, hr, changes, prefixes = marginals(g, root, bookvars, W)
    capacity = sorted([k, n] for k, n in h.histogram(hr).items())
    head = [(i, q) for i, (q, w) in enumerate(bookvars) if w < 0]
    headorder = sorted(range(len(head)), key=lambda k:head[k][1])
    @cache
    def pick(low, high, index, alt):
        choose = h.selector(hr, lambda k:int(low <= k <= high))
        hit = choose.pick(index, headorder)
        if hit is None:
            return None
        values, _, count = hit
        heading = ''.join(str(values[i]) for i in headorder)
        fixed = {i:values[k] for k, (i, j) in enumerate(head)}
        def one(r):
            answers = fixed.copy()
            for layer in prefixes:
                r = layer.restrict(answers).pick(r, bookvars, answers)
            v = [answers[i] for i in range(len(bookvars))]
            u = root
            for bit in v:
                u = g.edges[u][bit]
            j = -u
            table = [['0']*d.m for _ in ss]
            for b, (x, w) in zip(v, bookvars):
                if w == -1:
                    for row in table:
                        row[x] = str(b)
                else:
                    table[w][x] = str(b)
            return dict(book=[''.join(t) for t in table], front=fronts[j])
        ranks = pair_ranks(count, alt)
        return dict(heading=heading, count=count, backup=None if ranks is None else [one(k) for k in ranks])
    picks = [pick(t["low"], t["high"], t["index"], t["alternate"]) for t in req["tickets"]]
    return dict(fronts=by_front, capacity=capacity, changes=changes, picks=picks)
