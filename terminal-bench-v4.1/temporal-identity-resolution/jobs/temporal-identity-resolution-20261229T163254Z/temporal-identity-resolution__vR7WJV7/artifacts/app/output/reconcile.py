"""Reconcile one clearinghouse request."""
import sys
import json
import gc
import time
from functools import cache

from diagrams import DD, word
from ledger import District


def certificate(d, dd, root, answers):
    # The decision at each position is now "include this public ID".
    # Omitting an ID allows either answer. Complement the resulting downward
    # closure and extract its minimal members.
    @cache
    def compatible(x):
        if x < 2:
            return x
        i = dd.v[x]
        a, b = compatible(dd.l[x]), compatible(dd.h[x])
        return dd.node(i, dd.either(a, b), b if answers[d.order[i]] else a)
    bad = dd.neg(compatible(root))
    compatible.cache_clear()
    family = dd.minimal(bad, True)
    sizes = [[k, n] for k,n in enumerate(dd.sizes(family)) if n]
    ids = sorted(d.pos)
    val = {name: 1 << k for k,name in enumerate(reversed(ids))}
    @cache
    def cheapest(x):
        if x == 1:
            return 0, 1, 0
        a, b = dd.l[x], dd.h[x]
        if not b:
            return cheapest(a)
        q = d.public[d.order[dd.v[x]]]
        fee, count, selected = cheapest(b)
        fee += q['fee']
        selected |= val[q['id']]
        if a:
            f, c, s = cheapest(a)
            if f < fee:
                return f, c, s
            if f == fee:
                count += c
                selected = max(selected, s)
        return fee, count, selected
    fee, ways, code = cheapest(family)
    return dict(sizes=sizes, fee=fee, ways=ways, ids=[i for i in ids if code & val[i]])


def diagram_releases(d, left, right):
    req = d.req
    dd = DD(d.n)
    a = left.release(dd)
    b = right.release(dd)
    # Cumulative intersections give the two-dimensional histogram by differencing.
    counts = [[dd.total(dd.both(x, y)) for y in b] + [dd.total(x)] for x in a]
    counts.append([dd.total(y) for y in b] + [0])
    spectrum = []
    for i in range(-1, len(a)):
        for j in range(-1, len(b)):
            if i == j == -1:
                continue
            count = counts[i][j]
            if i:
                count -= counts[i-1][j]
            if j:
                count -= counts[i][j-1]
            if i and j:
                count += counts[i-1][j-1]
            if count:
                spectrum.append([i, j, count])
    cls = req['select']
    if cls == 'gain':
        chosen = dd.diff(b[-1], a[-1])
    elif cls == 'loss':
        chosen = dd.diff(a[-1], b[-1])
    else:
        chosen = dd.both(a[-1], b[-1])
    ones = dd.ones(chosen)
    pick = dd.pick(chosen, d.level, req['index'])
    answers = None if pick is None else pick[0]
    return spectrum, [ones[i] for i in d.level], answers, (dd, a[-1], b[-1])


def releases(d, left, right):
    from treeaudit import population, certificates, LargeTable

    # Migration uses the public question diagrams directly. For a regular
    # audit the tree circuit usually has a much smaller working set.
    diagrams = None
    use_diagrams = 'migration' in d.req
    if not use_diagrams:
        try:
            spectrum, ones, pick = population(d, left, right)
        except LargeTable:
            use_diagrams = True
    if use_diagrams:
        gc.collect()
        spectrum, ones, pick, diagrams = diagram_releases(d, left, right)

    cls = d.req['select']
    result = dict(optima=[[s.optimum, s.ways] for s in (left, right)],
                  spectrum=spectrum, ones=ones, word=None,
                  proofs=[None, None], audit=None)
    if pick is not None:
        result['word'] = word(pick)
        bits = sum(x << j for j, x in enumerate(pick))
        if cls != 'gain':
            result['proofs'][0] = left.proof(bits)
        if cls != 'loss':
            result['proofs'][1] = right.proof(bits)
        if cls != 'keep':
            reject = left if cls == 'gain' else right
            if diagrams is None:
                try:
                    result['audit'] = certificates(d, reject, bits)
                except LargeTable:
                    pass
            if result['audit'] is None:
                if diagrams is None:
                    gc.collect()
                    dd = DD(d.n)
                    root = reject.release(dd)[-1]
                else:
                    dd, a, b = diagrams
                    root = a if cls == 'gain' else b
                result['audit'] = certificate(d, dd, root, pick)

    if 'migration' in d.req:
        from migration import migrate
        dd, a, b = diagrams
        old, new = dd.diff(a,b), dd.diff(b,a)
        if len(dd.v) > 25000:
            # Keep only the two disjoint pools across rounds.
            base = DD(d.n)
            old = dd.map(old, lambda x:x, into=base)
            new = dd.map(new, lambda x:x, into=base)
            diagrams = None
            dd = base
            gc.collect()
        result['migration'] = migrate(d, dd, old, new)
    return result


def audit(req):
    d = District(req)
    left = d.snapshot(req['left'], req['slack'][0])
    right = d.snapshot(req['right'], req['slack'][1], keep_factors='review' in req)
    result = releases(d, left, right)
    del left
    gc.collect()
    if 'review' in req:
        from review import review
        result['review'] = review(d, right, req['review'])
    del right
    if 'futures' in req:
        gc.collect()
        futures = [d.snapshot(f['through'], f['slack'], f['log']) for f in req['futures']]
        if 'reserve' in req:
            from reserve import reserve
            result['reserve'] = reserve(d, futures, req['reserve'])
            gc.collect()
        if 'hearing' in req:
            from hearings import hearings
            result.update(hearings(d, futures, req['hearing'], req.get('pool')))
    return result


if __name__ == '__main__':
    start = time.monotonic()
    sys.setrecursionlimit(60000)
    sys.set_int_max_str_digits(0)
    req = json.load(sys.stdin)
    if 'desk' in req:
        from field import field
        result = field(req, start)
    else:
        result = audit(req)
    json.dump(result, sys.stdout, separators=(',', ':'))
    print()
