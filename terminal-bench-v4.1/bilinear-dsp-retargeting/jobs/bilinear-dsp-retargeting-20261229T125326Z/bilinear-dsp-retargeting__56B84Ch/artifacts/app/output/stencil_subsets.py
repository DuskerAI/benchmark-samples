"""Meet-in-the-middle interpolation for oversized sets of matching taps."""
import math
from itertools import combinations
import numpy as np
from dsp_math import reduce_rows, normal, inverse, reciprocals


def sample_folds(pairs, v, t, p):
    """Interpolate on an arbitrary set of nodes to set the scale."""
    n = len(t)
    i, j = np.asarray(pairs).T
    m = (v[0][i, :, None]*v[1][j, None, :] % p).reshape(len(i), -1)
    _, cols = reduce_rows(m, p)
    if len(cols) == len(i):
        g = inverse(m[:, cols].T, p)
        return g @ t.reshape(-1, n)[cols] % p


def scalar_constraints(roots, a, c, h, dummy, ops, p):
    """When n-1 roots are used H has rank one. Each simple root tap E
    gives a useful independent test. The output folded at that root lies
    in span(E,H). Changing the unit nodes multiplies the E/H coordinate
    ratio by the product of the ratios of their two eigenvalues.
    """
    n = len(h)
    tests = []
    for j, (i, _) in enumerate(roots):
        plane = np.stack((a[i], h))
        _, cols = reduce_rows(plane, p)
        if len(cols) != 2: # repeated root
            continue
        v = np.concatenate([dummy[j:j+1], c])
        coef = v[:, cols] @ inverse(plane[:, cols], p) % p
        ok = np.all(coef @ plane % p == v, axis=1) & np.all(coef != 0, axis=1)
        if not ok[0]:
            continue
        vals = coef[ok]
        ratios = vals[:, 0] * reciprocals(vals[:, 1], p) % p
        def eigen(x):
            k = np.flatnonzero(x)[0]
            return ((ops[:, k, :] @ x % p)*pow(int(x[k]), -1, p)) % p
        w = eigen(a[i]) * reciprocals(eigen(h), p) % p
        factor = pow(int(ratios[0]), -1, p)
        for z in w[:n]:
            factor = (factor*int(z)) % p
        tests.append((w, ratios[1:]*factor % p))
    return sorted(tests, key=lambda item:len(item[1]))


def subset_indices(pool, k):
    return np.fromiter(combinations(pool, k), dtype=np.dtype((np.int32, k)), count=math.comb(len(pool), k))


def scalar_products(vals, indices, p):
    a = vals[indices[:, 0]]
    for ix in indices.T[1:]:
        a = a * vals[ix] % p
    return a


def actions(x, ops, indices, p):
    z = x[:, None]
    for row in indices.T:
        z = (ops[row] @ z) % p
    return z[:, :, 0]


def matches(values, goals, p, scalar):
    """Yield matching indices, retaining all duplicates on each side."""
    order = values.argsort()
    sorted_v = values[order]
    lo = None
    if len(values) > 80000 and scalar:
        lo = np.full(p, -1, dtype=np.int32)
        lo[sorted_v[::-1]] = np.arange(len(values)-1, -1, -1, dtype=np.int32)
    for goal in goals:
        if lo is None:
            ix = sorted_v.searchsorted(goal)
            i = (ix < len(values)) & (sorted_v[ix.clip(max=len(values)-1)] == goal)
        else:
            ix = lo[goal]
            i = ix >= 0
        r = np.flatnonzero(i)
        z = ix[r]
        while len(r):
            yield order[z], r
            z = z+1
            i = (z < len(values)) & (sorted_v[z.clip(max=len(values)-1)] == goal[r])
            r, z = r[i], z[i]


def partitions(m, k, width, rng):
    """Split a subset at the middle of its sorted indices. For very
    large lists, use balanced partitions of the input pool instead.
    """
    l = k//2
    r = k-l
    if max(math.comb(m-l, r), math.comb(m-r, l)) <= width:
        yield subset_indices(range(m-r), l), subset_indices(range(l, m), r), True
        return
    h = m*l//k
    if max(math.comb(h, l), math.comb(m-h, r)) > width:
        return
    for _ in range(16):
        perm = rng.permutation(m).tolist()
        yield subset_indices(perm[:h], l), subset_indices(perm[h:], r), False


def supports(problem, group, need, roots, h, t, v, a, ia, c, c_map, mul):
    """For any given node set, the folded vectors follow from the
    node polynomial. Replacing one unit node by another multiplies H
    and every root output by the ratio of their reciprocal evaluations.
    Match half-products for this condition before doing any linear solve.
    """
    p = problem.p
    n = len(t)
    m = len(group)
    taps = [q[0] for q in group]
    pairs = [q[:2] for q in group[:need]]+roots
    dummy = sample_folds(pairs, v, t, p)
    if dummy is None:
        return
    dummy = dummy @ c_map % p
    ops = (ia[taps] @ mul % p).reshape(-1, n, n)
    inv = (a[taps] @ mul % p).reshape(-1, n, n)
    tests = []
    if need == n:
        tests = scalar_constraints(roots, a, c, h, dummy[need:], ops, p)
        if not tests or not len(tests[0][1]):
            return
    else:
        base = ops[0] @ dummy[0] % p
        target = h.copy()
        for op in ops[:need]:
            target = op @ target % p
    seen = set()
    for left, right, ordered in partitions(m, need, 2500000 if tests else 350000, problem.rng):
        if tests:
            w, allowed = tests[0]
            vals = scalar_products(w, left, p)
            invs = scalar_products(reciprocals(w, p), right, p)
            goals = (invs*x % p for x in allowed)
        else:
            # Project to two dimensions for the initial match.
            proj = problem.random((n, 2))
            def tag(vec):
                v = normal(vec @ proj % p, p)
                return v[:, 0]*p+v[:, 1]
            vals = tag(actions(base, ops, left, p))
            goals = [tag(actions(target, inv, right, p))]
        for il, ir in matches(vals, goals, p, tests):
            if ordered:
                ok = left[il, -1] < right[ir, 0]
                il, ir = il[ok], ir[ok]
            z = np.column_stack((left[il], right[ir]))
            for w, allowed in tests[1:]:
                if not len(z):
                    break
                z = z[np.isin(scalar_products(w, z, p), allowed)]
            if not tests and len(z):
                x = normal(actions(base, ops, z, p), p)
                z = z[np.all(x == normal(target, p), axis=1)]
            for match in z.tolist():
                s = tuple(sorted(match))
                if s not in seen:
                    seen.add(s)
                    yield [group[i] for i in s]
