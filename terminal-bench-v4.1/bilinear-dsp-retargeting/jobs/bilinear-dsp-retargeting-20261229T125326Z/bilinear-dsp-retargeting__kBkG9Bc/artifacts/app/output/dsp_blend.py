"""Synthesis of unstructured modes using a partial exterior power."""
from itertools import combinations, product
from math import comb
import numpy as np
from dsp_math import (independent_minor, inverse, reduce_rows, unpermute,
                      index_points, key, solve_columns)
from dsp_blocks import single, pair_splits


def exterior(n):
    # W(x) is left exterior multiplication by x on degree floor(n/2).
    q = n // 2
    lo = list(combinations(range(n), q))
    hi = list(combinations(range(n), q+1))
    w = np.zeros((n, len(hi), len(lo)), dtype=np.int64)
    for j, s in enumerate(hi):
        for i, t in enumerate(s):
            w[t, j, lo.index(s[:i]+s[i+1:])] = (-1)**i
    return w


def balanced(x, p):
    return x - np.rint(x / p) * p


def eliminate(a, p):
    """Find a generalized inverse and both nullspaces over the prime field.

    The largest matrix has order 700. Use blocks of pivots and dense BLAS
    updates with exact integers. A dot product has at most 48 products of
    balanced residues below 2**23 in magnitude.
    """
    n = len(a)
    tab = np.hstack((a, np.eye(n, dtype=np.int64)))
    if n <= 72:
        tab, _, piv = reduce_rows(tab, p, n)
    else:
        tab = balanced(tab.astype(float), p)
        piv = []
        for j in range(0, n, 48):
            k = len(piv)
            block = tab[k:, j:j+min(48, n-j)].astype(np.int64)
            rows, cols = independent_minor(block, p)
            if not rows:
                continue
            inv = inverse(block[np.ix_(rows, cols)], p)
            piv.extend(j+c for c in cols)
            ids = k + np.array(rows)
            end = k + len(ids)
            # Move the chosen rows first, without reordering the other
            # rows more than necessary.
            saved = tab[ids].copy()
            after = ids[ids >= end]
            holes = np.setdiff1d(np.arange(k, end), ids)
            tab[after] = tab[holes]
            mult = tab[:, j + np.array(cols)]
            norm = balanced(balanced(inv.astype(float), p) @ saved[:, j:], p)
            tab[:, j:] = balanced(tab[:, j:] - mult @ norm, p)
            tab[k:end, j:] = norm
        tab = tab.astype(np.int64) % p
    rank = len(piv)
    gen = np.zeros((n, n), np.int64)
    gen[piv] = tab[:rank, n:]
    free = np.setdiff1d(np.arange(n), piv)
    right = np.zeros((len(free), n), dtype=np.int64)
    right[:, piv] = -tab[:rank, free].T
    right[np.arange(len(free)), free] = 1
    return gen, tab[rank:, n:], right


def null_matches(null, taps, a, w, p, rng):
    # Test membership in the flattened image using two projections of
    # its annihilator. Extraneous hits are checked against the inverse.
    h = w.shape[1]
    matches = None
    for _ in range(2):
        test = rng.integers(0, p, len(null)) @ null % p
        cov = taps @ test.reshape(h, -1).T % p
        image = a @ (w @ rng.integers(0, p, h) % p) % p
        if matches is None:
            matches = image @ cov.T % p == 0
        else:
            i, j = np.nonzero(matches)
            matches[i, j] = (image[i]*cov[j]).sum(axis=1) % p == 0
    return matches


def zero_tests(a, b, c, w, g, p):
    """Screen triples by one zero entry of W(a) (c^T G b) W(a).

    The entry uses disjoint exterior indices, hence is a quadratic in
    only q+1 of the small-axis coordinates. Form the coefficients once
    for each (b,c), evaluate all the quadratics by a narrow matrix product.
    """
    q = w.shape[0] // 2
    z = list(range(q+1))
    coeff = []
    monomials = []
    for i in z:
        for j in range(i, q+1):
            mat = np.zeros(g.shape[1::2], dtype=np.int64)
            for k, l in ([(i, j)] if i == j else [(i, j), (j, i)]):
                left, right = w[k, 0, :], w[l, :, -1]
                r, s = np.flatnonzero(left)[0], np.flatnonzero(right)[0]
                mat += left[r] * right[s] * g[r, :, s, :]
            coeff.append(mat)
            monomials.append(a[:, i]*a[:, j] % p)
    mon = np.ascontiguousarray(np.stack(monomials, axis=1), dtype=float)
    # All residues are below 2**24. The two factors entering the final
    # product have at most ten columns/rows on the contracted axis.
    right = np.stack(coeff) @ b.T % p
    step = max(1, 250000 // (len(a)*len(b)))
    for j in range(0, len(c), step):
        val = (c[j:j+step] @ right % p).reshape(len(coeff), -1).astype(float)
        raw = mon @ val
        tmp = raw * (1.0 / p)
        np.rint(tmp, out=tmp)
        tmp *= p
        ok = raw == tmp
        # A quotient used in the deficient case can erase one direction.
        ok[~a.any(axis=1)] = False
        x, y = np.nonzero(ok)
        for i, h in zip(x.tolist(), y.tolist()):
            yield i, h % len(b), j + h//len(b)


def hit_list(acc_b, acc_c):
    for i, (rb, rc) in enumerate(zip(acc_b, acc_c)):
        if rb.any() and rc.any():
            for j in np.flatnonzero(rb).tolist():
                for k in np.flatnonzero(rc).tolist():
                    yield i, j, k


def contraction(g, c, b, p):
    h = g.shape[0]
    tmp = (g.reshape(-1, len(b)) @ b % p).reshape(h, len(c), h)
    return c @ tmp % p


def compatible(x, y, a, b, c, w, g, p):
    """Off the diagonal test orthogonality, on it return the inferred gain."""
    v = contraction(g, c[x[2]], b[y[1]], p)
    m = a[x[0]] @ w.reshape(len(w), -1) % p
    n = a[y[0]] @ w.reshape(len(w), -1) % p
    h = w.shape[1]
    test = (m.reshape(h, h) @ v % p) @ n.reshape(h, h) % p
    if x == y:
        # The inverse on these s dimensions must recover one scalar
        # times the identity, with the scalar equal to the inverse gain.
        i = int(np.flatnonzero(m)[0])
        v = int(test.ravel()[i])
        if v and not ((test.ravel()*m[i] - m*v) % p).any():
            return int(m[i])*pow(v, -1, p) % p
        return 0
    return not test.any()


def cliques(points, size, is_edge):
    if size == 0:
        yield []
    else:
        for i in range(len(points)-size+1):
            t = points[i]
            nxt = [s for s in points[i+1:] if is_edge(t, s)]
            for group in cliques(nxt, size-1, is_edge):
                yield [t] + group


def spans(t, taps, p):
    """Restrict each bank to the column space of the corresponding unfolding."""
    inside, ranks, pivots = [], [], []
    for i in range(3):
        mat = np.moveaxis(t, i, 0).reshape(t.shape[i], -1)
        _, rows, cols = reduce_rows(mat, p)
        if not cols:
            return [], [], []
        test = mat[:, cols] @ inverse(mat[np.ix_(rows, cols)], p) % p
        ok = (taps[i][:, rows] @ test.T - taps[i]) % p
        inside.append(np.flatnonzero(~ok.any(axis=1)))
        ranks.append(len(rows))
        pivots.append(rows)
    return inside, ranks, pivots


def from_pairs(t, taps, axes, pairs, p):
    """Given two matched banks, recover the remaining factor by linearity."""
    i, j, k = axes
    a, b, c = (taps[l] for l in axes)
    ia, ib = zip(*pairs)
    joint = (a[list(ia), :, None]*b[list(ib), None, :] % p).reshape(len(pairs), -1)
    rhs = t.transpose(axes).reshape(-1, t.shape[k])
    z = solve_columns(joint.T, rhs, p)
    if z is not None:
        lookup = index_points(c, p)
        terms = []
        for pair, point in zip(pairs, z):
            if not point.any():
                continue
            idx = lookup.get(key(point, p))
            if idx is None:
                return
            terms.append((*pair, idx))
        yield unpermute(terms, axes)


def finish_small(t, taps, r, p):
    """Recover leftover terms in a deficient flattening.

    In particular, if two products share a direction, their sum may be
    missing from the inverse test. In the residual tensor the directions
    on another axis are often already an independent basis.
    """
    if not t.any():
        yield []
        return
    inside, ranks, pivots = spans(t, taps, p)
    if not inside or max(ranks) > r:
        return
    for i in range(3):
        if len(inside[i]) != ranks[i]:
            continue
        rows = pivots[i]
        inv = inverse(taps[i][inside[i]][:, rows].T, p)
        if inv is None:
            continue
        j, k = (i+1) % 3, (i+2) % 3
        b, c = taps[j], taps[k]
        bi, ci = index_points(b, p), index_points(c, p)
        sub = t.transpose(i, j, k)[rows]
        slices = (inv @ sub.reshape(len(rows), -1) % p).reshape(sub.shape)
        if len(inside[j]) == ranks[j]:
            # Coordinate bases on two axes expose a sparse table of
            # individual directions from the third bank.
            change = inverse(b[inside[j]][:, pivots[j]].T, p)
            if change is not None:
                grid = change @ slices[:, pivots[j], :] % p
                coords = np.argwhere(grid.any(axis=-1))
                if len(coords) <= r:
                    support = []
                    for u, v in coords:
                        idx = ci.get(key(grid[u, v], p))
                        if idx is None:
                            break
                        support.append((int(inside[i][u]), int(inside[j][v]), idx))
                    else:
                        yield unpermute(support, (i, j, k))
                        return
        choices = []
        for idx, mat in zip(inside[i].tolist(), slices):
            one = single(mat, bi, ci, p)
            if one:
                choices.append([[(idx, *one)]])
            elif len(reduce_rows(mat, p)[2]) == 2:
                opts = [[(idx, *x), (idx, *y)]
                        for x, y, _ in pair_splits(mat, b, c, bi, ci, p)]
                if not opts:
                    break
                choices.append(opts)
            else:
                break
        else:
            for groups in product(*choices):
                terms = [v for g in groups for v in g]
                if len(terms) <= r:
                    yield unpermute(terms, (i,j,k))
            return

    # For an axis of full term rank, each outer product on the other
    # axes belongs to its row span. Use a random annihilator to screen it.
    for k in range(3):
        i, j = (k+1) % 3, (k+2) % 3
        if ranks[k] != r:
            continue
        a, b = taps[i], taps[j]
        mat = t.transpose(k, i, j).reshape(t.shape[k], -1)
        red, _, cols = reduce_rows(mat, p)
        rng = np.random.default_rng(112)
        z = rng.integers(0, p, mat.shape[1])
        z[cols] = (z[cols] - red[:r] @ z) % p
        ok = ((a @ z.reshape(a.shape[1], -1) % p) @ b.T % p == 0)
        pairs = list(zip(*np.nonzero(ok)))
        if r <= len(pairs) and comb(len(pairs), r) <= 1000:
            for subset in combinations(pairs, r):
                yield from from_pairs(t, taps, (i,j,k), subset, p)

    # Otherwise use the small filtered product of two banks if available.
    for k in range(3):
        i, j = (k+1) % 3, (k+2) % 3
        n = len(inside[i])*len(inside[j])
        if n < r or comb(n, r) > 1500:
            continue
        for subset in combinations(product(inside[i], inside[j]), r):
            yield from from_pairs(t, taps, (i,j,k), subset, p)


def residual(t, taps, hits, p):
    out = t.copy()
    a, b, c = taps
    for (i, j, k), gain in hits.items():
        plane = np.outer(b[j], c[k]) % p
        out -= (a[i]*gain % p)[:, None, None] * plane
    return out % p


def solve_flat(t, taps, r, p, rng, project_axis=True):
    a, b, c = taps
    n, d = t.shape[:2]
    w = exterior(n)
    h = w.shape[1]
    s = comb(n-1, n//2)
    # Flatten each rank-one term as W(a) tensor (b c^T), of rank s.
    # If the ranks add, the row spaces and column spaces are separately
    # direct sums. Any generalized inverse then separates the terms.
    mat = np.einsum('ijk,ilm->jlkm', w, t).reshape(h*d, h*d) % p
    gen, left, right = eliminate(mat, p)
    g = gen.reshape(h, d, h, d)
    rank = h*d - len(left)
    if rank > s*r:
        return
    if len(left):
        ab = null_matches(left, b, a, w, p, rng)
        ac = null_matches(right, c, a, w.transpose(0, 2, 1), p, rng)
        if rank < s*r:
            # If just one side lost rank, its partner pairs can still
            # be recovered from the other nullspace.
            for pair_mask, axes in ((ab,(0,1,2)), (ac,(0,2,1))):
                if 0 < pair_mask.sum() <= r:
                    yield from from_pairs(t, taps, axes, list(zip(*np.nonzero(pair_mask))), p)
            if project_axis and n >= 5:
                for idx in np.flatnonzero(ab.all(1) & ac.all(1)):
                    # A frequently repeated small-axis factor vanishes in
                    # the quotient by that direction. Peel the independent
                    # terms there and finish the original tensor below.
                    if not a[idx].any():
                        continue
                    change = rng.integers(0, p, (n-2, n))
                    v = int(np.flatnonzero(a[idx])[0])
                    delta = change @ a[idx] % p * pow(int(a[idx,v]), -1, p) % p
                    change[:, v] = (change[:, v] - delta) % p
                    small = (change @ t.reshape(n, -1) % p).reshape(n-2, d, d)
                    alt = (a @ change.T % p, b, c)
                    for support in solve_flat(small, alt, r, p, rng, False):
                        if not support or len(support) >= r:
                            continue
                        ia, ib, ic = [list(col) for col in zip(*support)]
                        vv = alt[0][ia, :, None, None] * b[ib, None, :, None] % p
                        vv = (vv*c[ic, None, None, :] % p).reshape(len(ia), -1)
                        weights = solve_columns(vv.T, small.reshape(-1, 1), p)
                        if weights is not None:
                            rem = residual(t, taps, dict(zip(support, weights[:, 0])), p)
                            for tail in finish_small(rem, taps, r-len(support), p):
                                yield support + tail
        ab[~a.any(axis=1)] = False
        if ab.sum(axis=1) @ ac.sum(axis=1) > 10000:
            triples = (x for x in zero_tests(a, b, c, w, g, p)
                       if ab[x[0],x[1]] and ac[x[0],x[2]])
        else:
            triples = hit_list(ab, ac)
    else:
        triples = zero_tests(a, b, c, w, g, p)
    hits = {}
    for x in triples:
        gain = compatible(x, x, a, b, c, w, g, p)
        if gain:
            hits[x] = gain
    if len(hits) == r:
        yield list(hits)
    elif len(hits) > r:
        def edge(x, y):
            return (compatible(x, y, a, b, c, w, g, p) and
                    compatible(y, x, a, b, c, w, g, p))
        yield from cliques(list(hits), r, edge)
    elif rank < s*r:
        rem = residual(t, taps, hits, p)
        for tail in finish_small(rem, taps, r-len(hits), p):
            yield list(hits) + tail


def solve(mode, alternatives=False):
    p, r = mode.p, mode.limit
    i = int(np.argmin(mode.t.shape))
    axes = (i, (i+1) % 3, (i+2) % 3)
    a, b, c = [mode.v[j] for j in axes]
    t = mode.t.transpose(axes)
    n, d = t.shape[:2]
    rng = np.random.default_rng(p + n)
    # Avoid coordinate zeros in the single-entry test.
    while True:
        change = rng.integers(0, p, (n, n))
        if inverse(change, p) is not None and ((a @ change[0]) % p).all():
            break
    a = a @ change.T % p
    t = (change @ t.reshape(n, -1) % p).reshape(t.shape)
    sets = solve_flat(t, (a,b,c), r, p, rng)
    valid = {}
    for support in sets:
        prog = mode.program(unpermute(support, axes))
        if prog and len(prog) <= r:
            valid[mode.mask(prog)] = prog
            if not alternatives:
                break
    return [valid] if valid else []
