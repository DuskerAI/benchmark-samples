"""Small real projective polynomial systems used by the recovery routines."""
from functools import lru_cache
from itertools import combinations_with_replacement
import numpy as np
import scipy.linalg as la


@lru_cache(None)
def monomials(n, deg):
    return list(combinations_with_replacement(range(n), deg))


@lru_cache(None)
def multiply(n, left, right):
    """Indices of the products of monomials of two fixed degrees."""
    dest = {m: j for j, m in enumerate(monomials(n, left + right))}
    return np.array([[dest[tuple(sorted(a+b))] for b in monomials(n, right)]
                     for a in monomials(n, left)])


def normalize(a, axis=-1):
    return a / np.maximum(np.linalg.norm(a, axis=axis, keepdims=True), 1.e-200)


def kernel(a, dim=None, tol=1.e-10):
    """Column basis of the right kernel by rank-revealing QR."""
    m, n = a.shape
    r, perm = la.qr(a, mode='r', pivoting=True, check_finite=False)
    if dim is None:
        dd = abs(r.diagonal())
        k = np.sum(dd > tol * dd[0]) if len(dd) else 0
    else:
        k = n - dim
    v = np.empty((n, n-k))
    v[perm[k:]] = np.eye(n-k)
    v[perm[:k]] = la.solve_triangular(r[:k,:k], -r[:k,k:], check_finite=False)
    return la.qr(v, mode='economic', check_finite=False)[0]


def shift_points(basis, rng, tries=3):
    """Given a space spanned by (x tensor y), recover the x directions.

    basis has shape (dim x, dim y, number of points). The corresponding
    y's are independent. Two contractions form a rectangular matrix pencil.
    """
    n, m, r = basis.shape
    if r == 0 or r > m:
        return np.empty((0,n))
    # Compress the y dimension without discarding poorly scaled directions.
    if m > r:
        y = la.qr(basis.transpose(1,0,2).reshape(m,-1), mode='economic',
                  pivoting=True, check_finite=False)[0][:,:r]
        basis = y.T @ basis
    best = -1
    for _ in range(tries):
        a, b = (rng.normal(size=(2,n)) @ basis.reshape(n,-1)).reshape(2,r,r)
        try:
            _, vec = la.eig(a, b, check_finite=False)
        except la.LinAlgError:
            continue
        values = (basis.reshape(-1, r) @ vec).T.reshape(r,n,r)
        # Each transformed slice is rank one. Use its strongest column.
        idx = np.argmax(np.linalg.norm(values,axis=1),axis=1)
        raw = normalize(values[np.arange(r),:,idx])
        raw = raw * np.exp(-1j*np.angle(raw[np.arange(r),np.argmax(abs(raw),axis=1)]))[:,None]
        proj = np.einsum('ij,ijk->ik',raw.conj(),values)
        err = np.linalg.norm(values-raw[:,:,None]*proj[:,None,:],axis=(1,2))
        score = -np.max(err)
        if score > best or best == -1:
            best = score
            points = raw[abs(raw.imag).max(axis=1) < 1e-4].real
        if score > -1e-9:
            break
    return points


def projective_zeros(n, eqs, degree, count, rng):
    """Macaulay equations at degree T, then read points by multiplication."""
    nmon = len(monomials(n, degree))
    mats = []
    for d, eq in eqs:
        if not len(eq):
            continue
        eq = normalize(eq)
        indices = multiply(n, degree-d, d)
        a = np.zeros((len(indices), len(eq), nmon))
        a[np.arange(len(indices))[:,None,None], np.arange(len(eq))[None,:,None],
          indices[:,None,:]] = eq
        mats.append(a.reshape(-1,nmon))
    mat = np.concatenate(mats) if len(mats)>1 else mats[0]
    del mats, a
    z = kernel(mat, count)
    return shift_points(z[multiply(n, 1, degree-1)], rng)


def orthogonal_sets(v, form, size):
    """Bases drawn from candidate rows which diagonalize the inverse form."""
    g = v @ form @ v.T
    scale = np.sqrt(abs(g.diagonal()))
    deviation = abs(g)/np.maximum(1.e-30, scale[:,None]*scale[None,:])
    np.fill_diagonal(deviation, np.inf)
    for threshold in (2.e-6, 3.e-4, .01):
        # Prune by minimum degree before searching for cliques.
        adj = deviation < threshold
        pool = np.arange(len(v))
        while len(pool) >= size:
            live = adj[np.ix_(pool,pool)].sum(axis=1) >= size-1
            if live.all():
                break
            pool = pool[live]
        if len(pool) < size:
            continue
        def expand(p, chosen):
            if len(chosen) == size:
                return chosen
            while len(p) >= size - len(chosen):
                i, p = p[0], p[1:]
                res = expand(p[adj[i,p]],chosen+[i])
                if res is not None:
                    return res
        res = expand(pool, [])
        if res is not None:
            return np.array(res)
    return np.argsort(np.sort(deviation,axis=1)[:,max(0,size-2)])[:size]
