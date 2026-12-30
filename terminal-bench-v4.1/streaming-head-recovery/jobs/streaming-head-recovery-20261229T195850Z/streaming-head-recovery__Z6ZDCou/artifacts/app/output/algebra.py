"""Small dense projective systems used for recovering spatial factors."""
import itertools as it
from functools import lru_cache
import numpy as np
import scipy.linalg as la


def unit(x, axis=-1):
    return x / np.maximum(np.linalg.norm(x, axis=axis, keepdims=True), 1e-300)


def null(a, dim=None, tol=1.e-10):
    m, n = a.shape
    if m == 0:
        return np.eye(n)
    try:
        _, s, v = la.svd(a, full_matrices=m < n, check_finite=False)
    except la.LinAlgError:
        _, s, v = la.svd(a, full_matrices=m < n, check_finite=False, lapack_driver='gesvd')
    r = n - dim if dim is not None else np.count_nonzero(s > s[0] * tol)
    return v[r:].T.conj()


def random_frame(rng, n, m):
    return la.qr(rng.normal(size=(n, m)), mode='economic')[0]


@lru_cache(None)
def mono(d, t):
    return list(it.combinations_with_replacement(range(d), t))


@lru_cache(None)
def split(d, t):
    # Normalized coordinates of the symmetric tensor x^t.  In mode i
    # these coordinates become x_i times the coordinates of x^(t-1).
    index = {w:j for j, w in enumerate(mono(d, t))}
    sub = mono(d, t - 1)
    ix = np.array([[index[tuple(sorted((i,) + w))] for w in sub] for i in range(d)])
    wt = np.sqrt(np.array([[w.count(i) + 1 for w in sub] for i in range(d)]) / t)
    return ix, wt


def slices(v, d, t):
    ix, wt = split(d, t)
    return wt[:, :, None] * v[ix]


def from_slices(b, v, t):
    d, _, r = b.shape
    ix, wt = split(d, t)
    out = np.zeros((len(mono(d, t)), r))
    for i in range(d):
        out[ix[i]] += wt[i, :, None]*(v @ b[i])
    return out


def powers(x, t):
    d = x.shape[-1]
    tup = mono(d, t)
    return np.prod(x[..., np.array(tup)], axis=-1) * weights(d, t)


@lru_cache(None)
def weights(d, t):
    if t == 1:
        return np.ones(d)
    index = {w:i for i, w in enumerate(mono(d, t - 1))}
    res = weights(d, t - 1)
    return np.array([res[index[w[1:]]] * np.sqrt(t/w.count(w[0])) for w in mono(d, t)])


def pencil_points(b, rng):
    """Extract projective points from consecutive equal-dimensional degrees.

    On each point's evaluation vector z the d vectors b[i]@z are collinear.
    Use a generic pencil to separate them, then use all coordinates.
    """
    d, m, n = b.shape
    v = random_frame(rng, d, 2)
    a, c = np.einsum('ki,kjl->ijl', v, b, optimize=True)
    if m > n:
        q = la.qr(c, mode='economic')[0].T
        a, c = q @ a, q @ c
    e, z = la.eig(a, c, check_finite=False)
    z = z[:, np.abs(e.imag) < 1.e-6*(1 + np.abs(e.real))].real
    if z.size == 0:
        return np.empty((0, d))
    y = (b @ z).transpose(2, 0, 1)
    return np.linalg.eigh(y @ y.transpose(0, 2, 1))[1][:, :, -1]


def complete_intersection(d, quadrics, sextics, rng):
    """Degree-by-degree dual Macaulay construction for a complete intersection.

    b[i] contracts the first index of a symmetric tensor in the current
    nullspace.  To prolong it, the first two contractions must commute.
    This enforces all multiples of the old equations without constructing
    the large matrix of monomial multiples.
    """
    k = len(sextics)
    degs = [2]*len(quadrics) + [6]*k
    assert len(degs) == d - 1
    h = np.array([1])
    for degree in degs:
        h = np.convolve(h, np.ones(degree, dtype=int))
    h = np.r_[h.cumsum(), h.sum()]
    u = null(quadrics, h[2])
    b = slices(u, d, 2)
    for t in range(3, len(h)):
        p, q = b.shape[1:]
        ii, jj = np.triu_indices(d, 1)
        mat = np.zeros((len(ii), p, d, q))
        mat[np.arange(len(ii)), :, jj] = b[ii]
        mat[np.arange(len(ii)), :, ii] = -b[jj]
        add = k if t == 6 else 0
        kernel = null(mat.reshape(-1, d*q), h[t] + add)
        b = kernel.reshape(d, q, -1)
        if k and t <= 6:
            u = from_slices(b, u, t)
        if add:
            equations = sextics @ u
            b = b @ null(unit(equations), h[t])
    return pencil_points(b, rng)


def minor_polynomials(mat, size, symmetric=False):
    """All maximal (or symmetric principal and mixed) minors of a linear matrix.
    mat[i,j] is the vector of coefficients of entry i,j. Expand determinants
    by the last row and combine like terms in symmetric tensor coordinates.
    """
    nr, nc, d = mat.shape
    if not symmetric:
        mat = mat.swapaxes(0, 1)
        nr, nc = nc, nr
    old = np.ones((1, 1, 1))
    prev_r, prev_c = {():0}, {():0}
    for t in range(1, size + 1):
        cols = list(it.combinations(range(nc), t))
        rows = cols if symmetric else [tuple(range(t))]
        sub_r = np.array([prev_r[x[:-1]] for x in rows])
        last = np.array([x[-1] for x in rows])
        ix, wt = split(d, t)
        # Entry (row-set, column-set) times each of the d variables.
        vals = np.zeros((len(rows), len(cols), d, old.shape[-1]))
        for j in range(t):
            sub_c = [prev_c[x[:j] + x[j + 1:]] for x in cols]
            col = [x[j] for x in cols]
            cof = old[sub_r[:, None], sub_c]
            if (t - 1 - j)%2:
                cof *= -1
            vals += mat[last[:, None], col, :, None] * cof[:, :, None, :]
        out = np.zeros((len(mono(d, t)), len(rows)*len(cols)))
        for i in range(d):
            out[ix[i]] += wt[i, :, None] * vals[:, :, i, :].reshape(len(rows)*len(cols), -1).T
        old = out.T.reshape(len(rows), len(cols), -1)
        del vals
        prev_r = {w:i for i, w in enumerate(rows)}
        prev_c = {w:i for i, w in enumerate(cols)}
    return old[np.triu_indices(len(rows))] if symmetric else old[0]


def rank_one_space(space, q, k, rng, attempts=1):
    """Find the real rank-one directions in a subspace of q by k matrices."""
    n = q*k
    r = space.shape[1]
    if r == 1:
        return unit(space.T)
    eq = null(space.T, n - r)
    found = []
    for attempt in range(attempts):
        # Restrict to a complete linear section of the Segre variety.
        reduced = eq @ random_frame(rng, n - r, q + k - 2)
        mat = reduced.T.reshape(-1, q, k).transpose(0, 2, 1)
        minors = minor_polynomials(mat, k)
        kernel = null(minors, len(mono(q, k - 1)))
        a = pencil_points(slices(kernel, q, k), rng)
        if not len(a):
            continue
        # Infer the other factor, then polish using the original equations.
        e = eq.T.reshape(-1, q, k)
        prod = np.einsum('ri,mij->rmj', a, e)
        b = np.linalg.svd(prod, full_matrices=False)[2][:, -1]
        mask = np.linalg.norm((prod @ b[:, :, None])[:, :, 0], axis=1) < 1.e-3
        for x, y in zip(a[mask], b[mask]):
            for j in range(5):
                p = e @ y
                res = p @ x
                if np.linalg.norm(res) < 3.e-15:
                    break
                jac = np.column_stack((p, x @ e))
                # The two scale degrees of freedom are fixed by normalization.
                jac = np.vstack((jac, np.r_[x, np.zeros(k)], np.r_[np.zeros(q), y]))
                step = np.linalg.lstsq(jac, np.r_[res, 0, 0], rcond=None)[0]
                x = unit(x - step[:q])
                y = unit(y - step[q:])
            direction = np.outer(x, y).ravel()
            if (np.linalg.norm(direction @ eq) < 1.e-8 and
                (not found or np.max(np.abs(found @ direction)) < 1 - 1e-12)):
                found.append(direction)
        if len(found) >= r:
            break
    return np.array(found).reshape(-1, n)


def orthogonal_basis(x, form, size):
    """A square decomposition with size=rank needs pairwise orthogonality
    under the inverse form. Select a clique, allowing for numerical error.
    """
    if len(x) == size:
        return np.arange(size)
    p = x @ form
    gram = np.abs(p @ x.T)
    scale = np.linalg.norm(p, axis=1) * np.linalg.norm(x, axis=1)
    gram /= np.sqrt(np.maximum(np.outer(scale, scale), 1e-80))
    np.fill_diagonal(gram, np.inf)
    for tol in (1e-8, 1e-6, 1e-4, 1e-3):
        graph = gram < tol
        active = np.ones(len(x), dtype=bool)
        while True:
            mask = graph[:, active].sum(1) >= size - 1
            if (mask == active).all():
                break
            active = mask
        ids = np.flatnonzero(active)
        if len(ids) == size:
            return ids
        if len(ids) < size:
            continue

        def clique(need, choices):
            if need == 0:
                return []
            while len(choices) >= need:
                i = choices[0]
                choices = choices[1:]
                path = clique(need - 1, choices[graph[i, choices]])
                if path is not None:
                    return [i] + path
        selected = clique(size, ids)
        if selected is not None:
            return np.array(selected)
    raise ValueError('No square basis')
