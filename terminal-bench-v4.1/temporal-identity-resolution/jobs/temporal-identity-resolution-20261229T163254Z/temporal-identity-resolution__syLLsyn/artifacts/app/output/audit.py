"""Distinct publications, their witnesses and minimal reasons for exclusion."""
from diagrams import DD


def publication(diagram, snap, local):
    """Compile minimum excess by word, plus one so zero denotes rejection.

    local[u] is (variables, bit patterns by hidden state). Variables are
    ordered from the most significant bit. A None pattern disallows a state.
    """
    cap = snap.slack + 1
    add = diagram.operator(lambda a, b: a + b - 1 if a + b <= cap + 1 else 0,
                           symmetric=True, zero=True, identity=-1)
    best = diagram.operator(min, symmetric=True, identity=0, idempotent=True)
    D = snap.d
    messages = [None] * D.m
    for u in D.bottom:
        names, patterns = local[u]
        suffix = [-1] * snap.sizes[u]
        for c in D.children[u]:
            suffix = [add(x, y) for x, y in zip(suffix, messages[c])]
        out = messages[u] = []
        for arcs in snap.arcs[u]:
            cells = [0] * (1 << len(names))
            for a, excess in arcs:
                key = patterns[a]
                if key is not None and suffix[a]:
                    cand = add(diagram.leaf(excess + 1), suffix[a])
                    cells[key] = best(cells[key], cand)
            for i in reversed(names):
                cells = [diagram.node(i, cells[j], cells[j + 1]) for j in range(0, len(cells), 2)]
            out.append(cells[0])
    add.clear()
    best.clear()
    return messages[0][0]


def release(diagram, snap):
    d = snap.d
    local = []
    for u, bits in enumerate(d.bits):
        patterns = [sum(((label >> j) & 1) << k for k, j in enumerate(reversed(bits)))
                    for label in snap.labels[u]]
        local.append(([d.var[j] for j in bits], patterns))
    return publication(diagram, snap, local)


def certificate(diagram, root, word, d):
    # For each question choose whether to require this answer. An omitted
    # question permits either branch. Negate the resulting feasibility test.
    both = diagram.operator(min, symmetric=True, zero=True, identity=-1, idempotent=True)
    memo = {}

    def bad(v):
        if v <= 0:
            return -1 if not v else 0
        if v not in memo:
            i, l, h = diagram.nodes[v]
            a, b = bad(l), bad(h)
            memo[v] = diagram.node(i, both(a, b), b if word[d.order[i]] == '1' else a)
        return memo[v]

    rejected = bad(root)
    memo.clear()
    both.clear()
    minimal = diagram.minimal(rejected, upward=True)
    sizes = [[j, n] for j, n in enumerate(diagram.by_size(minimal)) if n]
    # Positive fees rule out prefix ties between two minimum-fee lists.
    # At the earliest differing ID the list containing that ID comes first.
    ids = sorted(d.qidx)
    flags = {q: 1 << (len(ids) - 1 - i) for i, q in enumerate(ids)}
    table = {-1: (0, 1, 0), 0: (float('inf'), 0, 0)}

    def cheapest(v):
        if v not in table:
            i, l, h = diagram.nodes[v]
            q = d.public[d.order[i]]
            a, na, ma = cheapest(l)
            b, nb, mb = cheapest(h)
            b += q['fee']
            mb |= flags[q['id']]
            if a == b:
                result = a, na + nb, max(ma, mb)
            elif a < b:
                result = a, na, ma
            else:
                result = b, nb, mb
            table[v] = result
        return table[v]

    fee, ways, selected = cheapest(minimal)
    return dict(sizes=sizes, fee=fee, ways=ways, ids=[q for q in ids if flags[q] & selected])


def diagram_audit(d, sides):
    req = d.req
    g = DD(d.n)
    if "migration" not in req:
        g.limit = 400000
    left, right = (release(g, side) for side in sides)
    joint = g.combine(left, right, lambda a, b: (a - 1, b - 1))
    bins = g.histogram(joint)
    spectrum = [[a, b, n] for (a, b), n in sorted(bins.items()) if a >= 0 or b >= 0]
    select = req['select']
    want = {'gain': (False, True), 'loss': (True, False), 'keep': (True, True)}[select]
    selected = g.map(joint, lambda ab: int((ab[0] >= 0, ab[1] >= 0) == want))
    internal = g.ones(selected)
    order = [d.var[j] for j in range(d.n)]
    ones = [internal[i] for i in order]
    pos = g.rank(selected, order, req['index'])
    word = reason = None
    proofs = [None, None]
    if pos is not None:
        word = ''.join(str(pos[0][i]) for i in order)
        for j, side in enumerate(sides):
            if want[j]:
                proofs[j] = side.proof(word)
        if select != 'keep':
            reason = certificate(g, left if select == 'gain' else right, word, d)
    out = dict(optima=[[s.optimum, s.ways] for s in sides], spectrum=spectrum,
               ones=ones, word=word, proofs=proofs, audit=reason)
    if 'migration' in req:
        from migration import migration
        old = g.map(joint, lambda ab: int(ab[0] >= 0 and ab[1] < 0))
        new = g.map(joint, lambda ab: int(ab[0] < 0 and ab[1] >= 0))
        g, (old, new) = g.compact(old, new)
        out['migration'] = migration(d, g, old, new, req['migration'])
    return out


def audit(d, sides):
    try:
        return diagram_audit(d, sides)
    except OverflowError:
        if 'migration' in d.req:
            raise
    import gc
    from treecounts import tree_audit
    gc.collect()
    return tree_audit(d, sides)
