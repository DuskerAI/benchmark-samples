"""Find mixer terms with an exterior (Koszul) flattening.

Replace the small factor a in every term by the matrix K(a). If the
resulting matrix has rank equal to the sum of the individual ranks,
the row spaces of those terms form a direct sum, as do the column
spaces. In bases adapted to these sums, each term occupies one block.
Consequently D Z D = D / gain for the unscaled term D and any generalized
inverse Z. This gives a tap test even when the matrix is invertible.
"""
from itertools import combinations, product
import math
import numpy as np
from dsp_math import inverse, reduce_rows, products, solve, proj_dict, key, nullspace, normal


def exterior(n):
    """K(x)[I,J] = coefficient of the volume form in I ^ x ^ J,
    with |I| = |J| = q. K(x) has rank binomial(2q,q) for x != 0.
    """
    q = n//2
    subsets = list(combinations(range(n), q))
    k = np.zeros((n, len(subsets), len(subsets)), dtype=np.int64)
    for i, u in enumerate(subsets):
        for j, v in enumerate(subsets):
            if set(u).isdisjoint(v):
                a, = set(range(n)).difference(u, v)
                perm = u + (a,) + v
                inv = sum(x > y for x, y in combinations(perm, 2))
                k[a, i, j] = (-1)**inv
    return k


def reduce_square(m, p):
    """Reduce [m | I] a panel at a time. All floating point work
    here is on integers. The modulus and panel width keep every
    partial dot product well below 2**53.
    """
    n = len(m)
    a = np.concatenate((m % p, np.eye(n)), axis=1)
    piv = []
    step = 40
    assert (step+1)*p*p < 2**53
    for j in range(0, n, step):
        k = len(piv)
        panel = a[k:, j:min(n, j+step)].astype(np.int64)
        _, rows = reduce_rows(panel.T, p)
        r = len(rows)
        if not r:
            continue
        top = np.arange(r)
        if r == panel.shape[1]:
            cols = top
        else:
            _, positions = reduce_rows(panel[rows], p)
            cols = np.asarray(positions)
        inv = inverse(panel[rows][:, cols], p).astype(np.float64)
        rows = np.asarray(rows)
        # Place independent rows first.
        sl = a[:, j:]
        u = inv @ sl[k+rows]
        src = rows[rows >= r]
        if len(src):
            dst = np.setdiff1d(top, rows, assume_unique=True)
            a[k+src, j:] = a[k+dst, j:]
        u -= np.rint(u / p)*p
        sl -= sl[:, cols] @ u
        sl -= np.rint(sl / p)*p
        sl[k:k+r] = u
        piv.extend((j+cols).tolist())
    return a.astype(np.int64) % p, piv


def lifted(t):
    n, d, _ = t.shape
    k = exterior(n)
    w = k.shape[1]
    m = k.reshape(n, -1).T @ t.reshape(n, -1)
    m = m.reshape(w, w, d, d).transpose(0, 2, 1, 3).reshape(w*d, w*d)
    return k, m


def null_matches(kernel, k, a, b, problem):
    """K(a) tensor b has to belong to the lifted column space."""
    p = problem.p
    w = k.shape[1]
    match = np.ones((len(a), len(b)), dtype=bool)
    for i in range(2):
        v = (problem.random(len(kernel)) @ kernel % p).reshape(w, -1)
        f = (problem.random(w) @ k % p) @ v % p
        match &= ((a @ f % p) @ b.T % p == 0)
    return match


def contracted_inverse(z, b, c, p):
    """Z indexed by a pair of large taps, with the exterior indices free."""
    return ((c @ z.reshape(len(z), -1) % p).reshape(z.shape[1:]) @ b) % p


def candidates_full(z, k, a, b, c, p):
    """If D is a single lifted term, D M^{-1} D is a multiple of D.
    In particular, K(a) Z_{cb} K(a) has vanishing diagonal.

    Evaluate one of these quadrics for all triples, tiled over (c,b).
    There are only (q+1)(q+2)/2 monomials per evaluation.
    """
    slots = np.flatnonzero(k[:, 0, :].any(axis=0))
    vals = a @ k[:, 0, slots] % p
    quads, coeffs = [], []
    for ii, i in enumerate(slots):
        for jj in range(ii+1):
            j = slots[jj]
            quads.append(vals[:, ii]*vals[:, jj] % p)
            h = z[:, i, j, :]
            if i != j:
                h = (h + z[:, j, i, :]) % p
            coeffs.append(((c @ h % p) @ b.T % p).ravel())
    quads = np.asarray(quads, dtype=np.float64)
    coeffs = np.ascontiguousarray(np.array(coeffs, dtype=np.float64).T)
    step = max(64, 262144//len(a))
    for start in range(0, len(coeffs), step):
        f = coeffs[start:start+step] @ quads
        r = f*(1.0/p)
        np.rint(r, out=r)
        r *= p
        pair, ia = np.nonzero(f == r)
        for ix, u in zip(pair.tolist(), ia.tolist()):
            ic, ib = divmod(start + ix, len(b))
            yield u, ib, ic


def pair_solve(t, v, axes, pairs, p):
    """Given candidate pairs on two axes, solve for the entire remaining
    vector of each pair and look it up in its table.
    """
    i, j, k = axes
    if not pairs or len(pairs) > t.shape[i]*t.shape[j]:
        return None
    x, y = np.array(pairs).T
    a = (v[i][x, :, None]*v[j][y, None, :] % p).reshape(len(x), -1).T
    b = t.transpose(axes).reshape(-1, t.shape[k])
    mat, piv = reduce_rows(np.column_stack((a, b)), p, len(pairs))
    if mat[len(piv):, len(pairs):].any():
        return None
    lookup = proj_dict(v[k], p)
    result = []
    for ix, w in zip(piv, mat[:, len(pairs):]):
        if not w.any():
            continue
        z = lookup.get(key(w, p))
        if z is None:
            return None
        triple = [0, 0, 0]
        triple[i], triple[j] = pairs[ix]
        triple[k] = z
        result.append(tuple(triple))
    return result


def expand_axis(m, x, p):
    """Coefficients of the columns of m in an independent set of rows x."""
    _, cols = reduce_rows(x, p)
    if len(cols) < len(x):
        return None
    z = inverse(x[:, cols].T, p) @ m[cols] % p
    if np.array_equal(x.T @ z % p, m):
        return z


def extra_vector(m, a, b, rank, p):
    """One more term than matrix rank, with independent second factors.
    Those factors lie in a one-dimensional extension of the row space.
    In such an extension, a dual vector for one term annihilates all the
    other selected b's and maps through m to an a tap.
    """
    ker = nullspace(m, p)
    if not len(ker):
        return
    quotient = b @ ker.T % p
    inside = np.flatnonzero(~quotient.any(axis=1)).tolist()
    groups = {}
    for j, vec in enumerate(normal(quotient, p)):
        if vec.any():
            groups.setdefault(vec.tobytes(), []).append(j)
    lookup = proj_dict(a, p)
    aker = nullspace(m.T, p)
    eligible = np.flatnonzero(~(a @ aker.T % p).any(axis=1))
    for extension in groups.values():
        pool = inside+extension
        if len(pool) < rank+1:
            continue
        if len(pool) > rank+1:
            # In the extension the inverse image of a projective tap is
            # a line. On it the other b's must have a common zero.
            _, ix = reduce_rows(np.vstack((m, b[extension[0]])), p)
            mat = m[:, ix]
            sub = b[pool][:, ix]
            keep = set()
            for y in a[eligible]:
                line = nullspace(np.column_stack((mat, y)), p)[:, :-1]
                if len(line) != 2:
                    continue
                slopes = normal(sub @ line.T % p, p)
                ids = slopes[:, 0]*p+slopes[:, 1]
                u, counts = np.unique(ids, return_counts=True)
                threshold = rank-int((ids == 0).sum())
                if threshold <= 1:
                    keep.update(pool)
                    break
                good = np.isin(ids, u[counts >= threshold])
                if good.any():
                    keep.update(pool[i] for i in np.flatnonzero(good | (ids == 0)))
            pool = list(keep)
        if math.comb(len(pool), rank+1) > 20000:
            continue
        for taps in combinations(pool, rank+1):
            z = expand_axis(m.T, b[list(taps)], p)
            if z is not None:
                js = [lookup.get(key(row, p)) for row in z]
                if None not in js:
                    yield list(zip(js, taps))
                    return


def split_matrix(m, a, b, limit, p):
    rank = len(reduce_rows(m, p)[1])
    if rank > limit:
        return None
    for mat, v, w, rev in ((m, a, b, False), (m.T, b, a, True)):
        ker = nullspace(mat.T, p)
        ids = np.flatnonzero(~(v @ ker.T % p).any(axis=1)).tolist()
        if math.comb(len(ids), rank) > 1000:
            continue
        lookup = proj_dict(w, p)
        for taps in combinations(ids, rank):
            z = expand_axis(mat, v[list(taps)], p)
            if z is not None:
                js = [lookup.get(key(row, p)) for row in z]
                if None not in js:
                    return list(zip(js, taps) if rev else zip(taps, js))
    if rank < limit:
        for result in extra_vector(m, a, b, rank, p):
            return result
        for result in extra_vector(m.T, b, a, rank, p):
            return [(j, i) for i, j in result]


def small_residual(t, v, p, limit):
    """A repeated factor can lower the lifted rank. After subtracting
    isolated terms, test each bank against the residual mode span.
    """
    if not t.any():
        return []
    choices = []
    ranks = []
    for i in range(3):
        flat = np.moveaxis(t, i, 0).reshape(t.shape[i], -1)
        ker = nullspace(flat.T, p)
        ids = np.flatnonzero(~(v[i] @ ker.T % p).any(axis=1))
        ranks.append(len(flat)-len(ker))
        if ranks[-1] > limit:
            return None
        choices.append(ids.tolist())
    for i, j, k in ((1, 2, 0), (0, 1, 2), (0, 2, 1)):
        if (len(choices[i]) >= ranks[i] and len(choices[j]) >= ranks[j]
                and len(choices[i])*len(choices[j]) <= t.shape[i]*t.shape[j]):
            ans = pair_solve(t, v, (i, j, k), list(product(choices[i], choices[j])), p)
            if ans and len(ans) <= limit:
                return ans
    for i in sorted(range(3), key=lambda i:ranks[i]):
        if len(choices[i]) != ranks[i]:
            continue
        j, k = [h for h in range(3) if h != i]
        flat = t.transpose(i, j, k).reshape(t.shape[i], -1)
        coeffs = expand_axis(flat, v[i][choices[i]], p)
        if coeffs is None:
            continue
        out = []
        for tap, mat in zip(choices[i], coeffs):
            pairs = split_matrix(mat.reshape(t.shape[j], -1), v[j], v[k], limit-len(out), p)
            if not pairs:
                break
            for x, y in pairs:
                q = [0, 0, 0]
                q[i], q[j], q[k] = tap, x, y
                out.append(tuple(q))
        else:
            return out


def contraction_gain(ka, h, p):
    s = ((ka @ h % p) @ ka) % p
    i = np.flatnonzero(ka)
    if not len(i):
        return None
    q = i[0]
    if s.flat[q] and not ((s*ka.flat[q] - ka*s.flat[q]) % p).any():
        return int(ka.flat[q])*pow(int(s.flat[q]), -1, p) % p


def blend(problem):
    p = problem.p
    axes = sorted(range(3), key=lambda i: problem.t.shape[i])
    t = problem.t.transpose(axes)
    n, d, _ = t.shape
    a, b, c = [problem.v[i] for i in axes]
    # Choose a generic chart so a fixed exterior row works on every tap.
    r = problem.random((n, n))
    t = (r @ t.reshape(n, -1) % p).reshape(t.shape)
    a = a @ r.T % p
    k, m = lifted(t)
    red, piv = reduce_square(m, p)
    N, w = len(m), k.shape[1]
    rank = len(piv)
    regular = rank == math.comb(n-1, n//2)*problem.limit
    undo = np.argsort(axes)

    def to_program(terms):
        if terms and len(terms) <= problem.limit:
            return [[tuple(tuple(q[i] for i in undo) for q in terms)]]
        return []

    # A generalized inverse M Z M = M works as well when rank < N.
    inv = np.zeros_like(m)
    inv[piv] = red[:rank, N:]
    z = inv.reshape(w, d, w, d).transpose(1, 0, 2, 3).copy()
    if rank < N:
        kl = red[rank:, N:]
        free = np.setdiff1d(np.arange(N), piv)
        kr = np.eye(N, dtype=np.int64)[free]
        kr[:, piv] = (-red[:rank, free].T) % p
        ab = null_matches(kl, k, a, b, problem)
        ac = null_matches(kr, k, a, c, problem)
        if not regular:
            for valid, order in [(ab, (0, 1, 2)), (ac, (0, 2, 1))]:
                if valid.sum() <= n*d:
                    pairs = np.argwhere(valid).tolist()
                    ans = pair_solve(t, (a, b, c), order, pairs, p)
                    if ans and len(ans) <= problem.limit:
                        return to_program(ans)
        proposals = ((i, j, l) for i in range(len(a)) if ab[i].any() and ac[i].any()
                     for j, l in product(np.flatnonzero(ab[i]).tolist(),
                                        np.flatnonzero(ac[i]).tolist()))
    else:
        proposals = candidates_full(z, k, a, b, c, p)
    ka = (a @ k.reshape(n, -1) % p).reshape(-1, w, w)
    terms, gains = [], []
    for q in proposals:
        g = contraction_gain(ka[q[0]], contracted_inverse(z, b[q[1]], c[q[2]], p), p)
        if g:
            terms.append(q)
            gains.append(g)
    if not regular and len(terms) < problem.limit:
        residual = t
        if terms:
            known = products((a, b, c), terms, p) @ np.array(gains) % p
            residual = (t - known.reshape(t.shape)) % p
        extra = small_residual(residual, (a, b, c), p, problem.limit-len(terms))
        if extra is not None:
            return to_program(terms+extra)
        return to_program(small_residual(t, (a, b, c), p, problem.limit))
    if len(terms) > problem.limit:
        mat = products((a, b, c), terms, p)
        x, _ = solve(mat, t.ravel(), p)
        if x is not None:
            terms = [q for q, g in zip(terms, x) if g]
    return to_program(terms)
