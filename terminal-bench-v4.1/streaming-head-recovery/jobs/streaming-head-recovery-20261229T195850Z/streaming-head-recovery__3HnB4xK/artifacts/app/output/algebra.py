"""Small projective intersection and array decomposition routines."""
import numpy as np
import scipy.linalg as la
from itertools import combinations


def norm(x, axis=None):
    return np.linalg.norm(x, axis=axis)


def unit(x, axis=0):
    return x / np.maximum(norm(x, axis), 1.e-100) if axis == 0 else x / np.maximum(
        np.linalg.norm(x, axis=axis, keepdims=True), 1.e-100)


def kernel(a, size=None, tol=2e-10, minimum=0):
    m, n = a.shape
    try:
        _, s, v = la.svd(a, full_matrices=m < n, check_finite=False)
    except la.LinAlgError:
        _, s, v = la.svd(a, full_matrices=m < n, check_finite=False, lapack_driver="gesvd")
    if size is None:
        size = max(minimum,n - np.count_nonzero(s > tol * s[0]))
    return v[n-size:].T.conj().copy()


def solve(a, b):
    return np.linalg.lstsq(a, b, rcond=1.e-12)[0]


def prolong(b, size=None, tol=2.e-10, minimum=0):
    """Prolong a space of symmetric tensors in compressed coordinates.

    b[i] restricts a tensor by fixing one index to i. An element of the
    next space is a list of d such tensors with compatible restrictions.
    """
    d, m, n = b.shape
    mat = np.zeros((d*(d-1)//2, m, d, n))
    for k, (i, j) in enumerate(combinations(range(d), 2)):
        mat[k, :, i] = b[j]
        mat[k, :, j] = -b[i]
    return kernel(mat.reshape(-1, d*n), size, tol, minimum).reshape(d, n, -1)


def points(b, seed=7821, real_tol=1.e-5):
    """Read the projective points from the last two equal Hilbert numbers."""
    d, m, n = b.shape
    rng = np.random.default_rng(seed)
    # Choose a denominator avoiding the points as much as possible.
    axes = rng.normal(size=(10, d))
    denoms = (unit(axes, 1) @ b.reshape(d, -1)).reshape(-1, m, n)
    denom = denoms[np.argmax(np.linalg.slogdet(denoms)[1])]
    num = np.einsum('i,ijk->jk', rng.normal(size=d), b)
    _, vec = la.eig(num, denom, check_finite=False)
    bv = b @ vec
    piv = bv[np.argmax(norm(bv, axis=1), axis=0), :, np.arange(n)].T.conj()
    xy = np.einsum('ijk,jk->ik', bv, piv)
    ok = norm(xy.imag, axis=0) <= real_tol * norm(xy.real, axis=0)
    return unit(xy[:, ok].real), vec[:, ok].real


def rank_one(space):
    """All real rank-one directions in a matrix subspace, as flat columns.

    space has shape (d,e,r) with one basis matrix per final index. Prolong
    just the first factor, leaving the second factor linear throughout.
    """
    d, e, r = space.shape
    if r == 1:
        return unit(space.reshape(d*e, 1))
    flat = np.linalg.qr(space.reshape(d*e, r))[0]
    b = flat.reshape(d, e, r)
    # At degree one, several points can be linearly dependent. At higher
    # degrees independent Veronese lifts separate all of the simple points.
    for degree in range(2, e+4):
        b = prolong(b,minimum=r)
        if b.shape[2] == b.shape[1]:
            x, _ = points(b)
            if x.shape[1] >= r:
                break
    comp = kernel(flat.T, d*e-r).T.reshape(-1, d, e)
    cols = []
    for xi in x.T:
        yi = kernel(np.einsum('ijk,j->ik', comp, xi), 1)[:,0]
        for _ in range(4):
            jac = np.hstack((comp @ yi, np.einsum('ijk,j->ik', comp, xi)))
            err = jac[:,:d] @ xi
            if norm(err) < 2.e-15:
                break
            delta = solve(jac, err)
            xi = unit(xi-delta[:d])
            yi = unit(yi-delta[d:])
        cols.append(np.outer(xi, yi).ravel())
    return np.array(cols).T


def orthogonal_basis(metric, candidates, count):
    """Find a basis diagonalizing a nonsingular form on its span.

    For F = U diag(a) U.T, U.T F^+ U is diagonal. This also works for
    indefinite F and allows spurious rank-one directions to be discarded.
    """
    if candidates.shape[1] == count:
        return candidates
    g = candidates.T @ metric @ candidates
    diag = np.abs(g.diagonal())
    ratios = np.abs(g) / np.sqrt(np.maximum(diag[:,None]*diag[None,:], 1.e-60))
    np.fill_diagonal(ratios, np.inf)

    def clique(avail, need):
        if need == 0:
            return []
        while len(avail) >= need:
            i = avail[0]
            avail = avail[1:]
            sub = clique(avail[adj[i, avail]], need-1)
            if sub is not None:
                return [i] + sub
        return None

    for tol in (5.e-8, 1.e-6, 5.e-5, 1.e-3):
        adj = ratios < tol
        indices = np.where(adj.sum(axis=0) >= count-1)[0]
        ii = clique(indices, count)
        if ii is not None:
            return candidates[:, ii]
    # If an intersection is particularly poorly conditioned, take the
    # candidates with the most nearly vanishing cross terms.
    return candidates[:, np.argsort(np.partition(ratios, count-2, axis=1)[:,count-2])[:count]]
