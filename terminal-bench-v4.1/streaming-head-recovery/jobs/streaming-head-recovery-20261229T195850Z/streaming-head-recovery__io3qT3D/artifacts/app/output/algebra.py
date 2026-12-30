"""Small numerical linear algebra routines for homogeneous systems."""
from functools import lru_cache
from itertools import combinations_with_replacement as cr
import numpy as np
import scipy.linalg as la

rng = np.random.default_rng(235701)


def basis(A, rank=None, tol=1e-10):
    u, s, vt = la.svd(A, full_matrices=False)
    return u[:, :rank if rank is not None else np.sum(s > s[0]*tol)]


def kernel(A, dim=None, tol=1e-10):
    if not len(A):
        return np.eye(A.shape[1])
    u, s, vt = la.svd(A, full_matrices=A.shape[0] < A.shape[1])
    n = np.sum(s > s[0]*tol) if dim is None else A.shape[1]-dim
    return vt[n:].conj().T


def normalize(A, axis=-1):
    return A / np.maximum(np.linalg.norm(A, axis=axis, keepdims=True), 1e-100)


@lru_cache(None)
def monomials(d, t):
    return list(cr(range(d), t))


@lru_cache(None)
def first_index(d, t):
    prev = {m:i for i, m in enumerate(monomials(d, t-1))}
    return tuple(np.array(a) for a in zip(*[(m[0], prev[m[1:]]) for m in monomials(d, t)]))


def prolong(T):
    # T[i] drops a factor x_i from a dual polynomial in the preceding
    # degree. Build all compatible lists of such contractions.
    d, old, n = T.shape
    i, j = np.triu_indices(d, 1)
    A = np.zeros((len(i), old, d, n))
    a = np.arange(len(i))
    A[a, :, i] = T[j]
    A[a, :, j] = -T[i]
    return kernel(A.reshape(-1, d*n)).reshape(d, n, -1)


def points(T):
    """Read projective coordinates from contractions on a finite set."""
    d, n, r = T.shape
    # A generic pencil has the evaluations as common eigenvectors.
    P = rng.standard_normal((4, d)) @ T.reshape(d, -1)
    P = P.reshape(-1, n, r)
    if n > r:
        P = basis(P[0], r).T @ P
    vals, ev = la.eig(P[1], P[0])
    real = np.isfinite(vals) & (abs(vals.imag) < 1e-6*(1+abs(vals)))
    ev = ev[:, real].real
    if not ev.shape[1]:
        return np.zeros((0, d))
    u, s, vt = np.linalg.svd((T @ ev).transpose(2, 0, 1), full_matrices=False)
    return u[:, :, 0]


def homogeneous(d, rules, count=None, k=1, maxdeg=16):
    """Prolong linear equations on x^degree tensor b, with b of size k.

    Each rule is a matrix on lexicographically packed monomials, b
    varying fastest. Successive nullspaces are kept in a compressed
    basis. Equality of mixed contractions implements symmetrization.
    """
    T = np.eye(d*k).reshape(d, k, -1)
    E = np.eye(k)[None, :, :]
    for t in range(1, maxdeg+1):
        if t > 1:
            T = prolong(T)
        if t <= max(rules):
            i, j = first_index(d, t)
            E = E[j] @ T[i]
            if t in rules:
                R = rules[t] @ E.reshape(-1, T.shape[-1])
                U = kernel(R, tol=2e-10)
                T = T @ U
                E = E @ U
        if t >= max(rules) and T.shape[1] >= T.shape[2]:
            if count is None:
                if T.shape[1] == T.shape[2]:
                    return points(T)
            elif T.shape[2] == count:
                return points(T)
    raise ValueError('Unresolved homogeneous equations')


def refine_points(X, fun, eps=1e-13):
    """Newton corrections on the unit sphere. fun returns value and Jacobian."""
    out = []
    for x in X:
        for _ in range(12):
            f, J = fun(x)
            v = np.linalg.lstsq(np.vstack((J,x)),np.r_[f,0.], rcond=1e-12)[0]
            x = normalize(x-v)
            if np.linalg.norm(v) < eps:
                break
        if np.linalg.norm(fun(x)[0]) < 1e-8 and all(abs(x@y) < 1-1e-10 for y in out):
            out.append(x)
    return np.array(out)


def rank_one_matrices(U, d, k, min_count):
    """Rank-one directions in a linear subspace of d-by-k matrices."""
    r = U.shape[1]
    if r == 1:
        return normalize(U.T)
    V = kernel(U.T, d*k-r).T
    if len(V) > d+k-2:
        # Cut down the Segre variety with a square system, and filter
        # with all the equations below.
        V0 = la.qr(rng.normal(size=(len(V),d+k-2)), mode='economic')[0].T @ V
    else:
        V0 = V
    from math import comb
    xs = homogeneous(d, {1:V0}, count=comb(d+k-2,d-1), k=k, maxdeg=k+1)
    Ib = np.eye(k)
    Ia = np.eye(d)
    out = []
    for x in xs:
        y = kernel(np.einsum('aij,i->aj',V0.reshape(-1,d,k),x),1)[:,0]
        for _ in range(7):
            v = np.outer(x,y).ravel()
            J = V0 @ np.column_stack((np.kron(Ia,y[:,None]),np.kron(x[:,None],Ib)))
            z = np.linalg.lstsq(np.vstack((J,np.r_[x,np.zeros(k)],np.r_[np.zeros(d),y])),
                                np.r_[V0@v,0.,0.],rcond=1e-13)[0]
            x,y = normalize(x-z[:d]),normalize(y-z[d:])
            if np.linalg.norm(z)<1e-13:
                break
        v = np.outer(x,y).ravel()
        if np.linalg.norm(V@v) < 2e-7 and all(abs(w@v)<1-1e-11 for w in out):
            out.append(v)
    return np.array(out)


def orthogonal_subset(rows, form, r, tol=1e-5):
    # Given a nonsingular weighted sum F of squares on an r-space,
    # any basis producing F is orthogonal in the inverse bilinear form.
    if len(rows) == r:
        return np.arange(r)
    G = rows @ form @ rows.T
    sc = np.sqrt(abs(np.diag(G)))
    err = abs(G) / np.maximum(sc[:,None]*sc,1e-20)
    np.fill_diagonal(err, np.inf)
    for eps in (tol, 10*tol, 100*tol):
        ok = err < eps
        valid = np.where(ok.sum(axis=1)>=r-1)[0]
        if len(valid) == r:
            return valid
        def clique(valid, need):
            if need == 0:
                return []
            while len(valid) >= need:
                i = valid[0]
                valid = valid[1:]
                result = clique(valid[ok[i,valid]], need-1)
                if result is not None:
                    return [i]+result
        sub = clique(valid, r)
        if sub is not None:
            return np.array(sub)
    score = np.partition(err,r-2,axis=1)[:,r-2]
    return score.argsort()[:r]
