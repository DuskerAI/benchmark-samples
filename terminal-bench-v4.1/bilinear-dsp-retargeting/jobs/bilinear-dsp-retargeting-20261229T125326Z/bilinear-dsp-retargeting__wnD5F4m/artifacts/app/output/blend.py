"""Koszul flattening of a tensor with one small odd dimension.

A product (a,b,c) becomes F = W(a) tensor (b c^T), where W is the
exterior product matrix. Its rank is binomial(p-1,(p-1)/2). When ranks
add, kernel vectors of the flattened target annihilate every summand.
At the square, full-rank boundary there are no kernel vectors. Instead
each summand satisfies F inv(S) F = F/gain, for S the flattened target.
"""
import itertools
import math

import numpy as np

from field import mod_array, echelon, exact_program, norm, invert


def exterior(p):
    """Basis matrices for (u,v) -> volume(a wedge u wedge v)."""
    q = p // 2
    ix = list(itertools.combinations(range(p), q))
    t = len(ix)
    out = np.zeros((p, t, t), dtype=np.int64)
    for i, left in enumerate(ix):
        for j, right in enumerate(ix):
            tail = left + right
            missing = set(range(p)).difference(tail)
            if len(missing) != 1:
                continue
            a, = missing
            perm = (a,) + tail
            sign = (-1)**sum(x > y for r, x in enumerate(perm) for y in perm[r+1:])
            out[a, i, j] = sign
    return out


def mm(a, b, prime):
    # Each dot product is an exactly representable integer in float64.
    v = a @ b
    v -= np.rint(v / prime) * prime
    return v


def gauss(A, p, n, full):
    """Invert the leading n-by-n submatrix, or compute a left and a right annihilator."""
    if n == 0:
        return None
    mat = np.empty((n, 2 * n), dtype=np.float64)
    mat[:, :n] = A[:n, :n]
    mat[:, n:] = np.eye(n)
    # Row reduction by panels, applying the same block of operations to
    # all the remaining columns. Work with centered residues.
    step = 24
    for start in range(0, n, step):
        end = min(n, start + step)
        k = end - start
        panel = mat[start:, start:end].astype(np.int64)
        # Find k independent rows, usually the first k.
        top = np.concatenate((panel[:k], np.eye(k, dtype=np.int64)), axis=1)
        small, piv, _ = echelon(top, k, p)
        if len(piv) < k:
            _, _, ids = echelon(panel, k, p, reduced=False)
            if len(ids) < k:
                return None
            hops = [i + start for i in ids if i >= k]
            replace = [i + start for i in range(k) if i not in ids]
            mat[replace + hops] = mat[hops + replace]
            top[:, :k] = mat[start:end, start:end]
            small, piv, _ = echelon(top, k, p)
        rows = mm(small[:, k:].astype(float), mat[start:end, end:], p)
        col = mat[:, start:end].copy()
        col[start:end] = 0
        mat[:, end:] -= col @ rows
        mat[:, end:] -= np.rint(mat[:, end:] / p) * p
        mat[start:end, end:] = rows
    inv = mat[:, n:].copy()
    if full:
        return inv.astype(np.int64) % p
    # Restrict to one extra row and column for the null vectors.
    left = np.zeros(A.shape[0], dtype=np.int64)
    right = left.copy()
    left[:n] = -mm(A[n, :n].astype(float), inv, p)
    right[:n] = -mm(inv, A[:n, n].astype(float), p)
    left[n] = right[n] = 1
    return left % p, right % p


def match_null(null, basis, a, b, p, rng):
    t = basis.shape[1]
    cov = b @ null.reshape(t, -1).T % p
    probe = basis @ rng.integers(p, size=t) % p
    s = a @ (probe @ cov.T % p) % p
    i, j = np.nonzero(s == 0)
    # Avoid materializing a wedge matrix for every matching pair.
    mats = (a @ basis.reshape(len(basis), -1)).reshape(-1, t, t)
    ok = np.empty(len(i), dtype=bool)
    for start in range(0, len(i), 2048):
        sl = slice(start, start + 2048)
        ok[sl] = np.all((mats[i[sl]] @ cov[j[sl], :, None]) % p == 0, axis=(1, 2))
    hits = {}
    for u, v in zip(i[ok].tolist(), j[ok].tolist()):
        hits.setdefault(u, []).append(v)
    return hits


def det_pairs(N, b, c, prime):
    # When p=3 the symmetric part must vanish on a plane, hence is singular.
    S = (N + N.transpose(2, 1, 0, 3)) % prime
    z = []
    for i, j in [(0, 0), (1, 1), (2, 2), (0, 1), (1, 2), (0, 2)]:
        z.append((c @ S[i, :, j, :] % prime @ b.T) % prime)
    x, y, z, a, d, e = z
    det = ((x * y - a * a) % prime * z - (d * d % prime) * x - (e * e % prime) * y +
           (2 * a * d % prime) * e) % prime
    k, j = np.nonzero(det == 0)
    return j, k


def filter_full(N, basis, a, b, c, prime):
    """Find triples satisfying W(a) N[c,b] W(a) proportional to W(a)."""
    d = N.shape[1]
    if len(basis) == 3:
        j, k = det_pairs(N, b, c, prime)
        for start in range(0, len(j), 256):
            v, w = j[start:start+256], k[start:start+256]
            yield np.repeat(np.arange(len(a)), len(v)), np.tile(v, len(a)), np.tile(w, len(a))
        return
    # The diagonal of W(a) is zero. A generic change of basis keeps a
    # decomposable test form, giving one sparse quadratic condition in a.
    left = basis[:, 0, :]
    right = basis[:, :, 0]
    nz = np.flatnonzero(np.any(left, axis=0))
    M = N[nz][:, :, nz, :].transpose(0, 2, 1, 3).reshape(len(nz)**2, d * d)
    u = a @ left[:, nz]
    v = a @ right[:, nz]
    coef = ((u[:, :, None] * v[:, None, :]) % prime).reshape(len(a), -1)
    matrices = (coef @ M % prime).reshape(-1, d, d)
    # Rows of each test matrix in the two tap banks. Only the first
    # congruence is screened by floating-point distance to an integer.
    # All integer dot products here are < 2^53.
    b_float = b.T.astype(float)
    c_float = c.astype(float)
    batch = max(1, 1250000 // (len(b) * len(c)))
    for pos in range(0, len(a), batch):
        block = matrices[pos:pos+batch].astype(float)
        test = mm(block, b_float, prime)
        prod = (test.transpose(0, 2, 1).reshape(-1, d) @ c_float.T)
        prod *= 1.0 / prime
        prod -= np.rint(prod)
        x, k = np.nonzero(np.abs(prod) < 1e-7)
        if len(x):
            i, j = np.divmod(x, len(b))
            yield i + pos, j, k


def match_inverse(inv, basis, a, b, c, prime):
    d = b.shape[1]
    t = basis.shape[1]
    N = inv.reshape(t, d, t, d)
    hits = set()
    contracted = N.transpose(1, 0, 2, 3).reshape(d, -1)
    # A random dense coordinate change for the small factor avoids
    # uninformative test rows on sparse vector sets.
    for i, j, k in filter_full(N, basis, a, b, c, prime):
        for start in range(0, len(i), 512):
            u, v, w = [arr[start:start+512] for arr in (i, j, k)]
            W = (a[u] @ basis.reshape(len(basis), -1)).reshape(-1, t, t) % prime
            part = (c[w] @ contracted) % prime
            H = (part.reshape(-1, t * t, d) @ b[v, :, None] % prime).reshape(-1, t, t)
            ans = (W @ H % prime) @ W % prime
            r = np.arange(len(W))
            i0, j0 = np.divmod(W.reshape(len(W), -1).argmax(axis=1), t)
            x = W[r, i0, j0]
            y = ans[r, i0, j0]
            err = (x[:, None, None] * ans - y[:, None, None] * W) % prime
            ok = (y != 0) & ~err.any(axis=(1, 2))
            hits.update(zip(u[ok].tolist(), v[ok].tolist(), w[ok].tolist()))
    return sorted(hits)


def decompose(mode, rng, prime):
    T = mod_array(mode['target'], prime)
    perm = sorted(range(3), key=T.shape.__getitem__)
    T = T.transpose(perm)
    a, b, c = [mod_array([v for _, v in mode['banks'][i]], prime) for i in perm]
    p, d, _ = T.shape
    r = mode['limit']
    basis = exterior(p)
    t = basis.shape[1]
    # The same linear transformation acts on T and the small tap bank.
    rot = rng.integers(prime, size=(p, p))
    a = a @ rot % prime
    T = (rot.T @ T.reshape(p, -1) % prime).reshape(p, d, d)
    S = np.einsum('ijk,ilm->jlkm', basis, T).reshape(t * d, t * d) % prime
    n = math.comb(p - 1, p // 2) * r
    if n < t * d:
        # Compression to a one-dimensional null space on each side.
        u = rng.integers(prime, size=(n + 1, t * d))
        v = rng.integers(prime, size=(n + 1, t * d))
        sub = mm(mm(u.astype(float), S.astype(float), prime), v.T.astype(float), prime)
        res = gauss(sub, prime, n, False)
        if res is None:
            return []
        l, rgt = res
        left = match_null(l @ u % prime, basis, a, b, prime, rng)
        right = match_null(rgt @ v % prime, basis, a, c, prime, rng)
        matched = left.keys() & right.keys()
        if sum(len(left[i]) * len(right[i]) for i in matched) > 5 * r:
            return []
        terms = [(i, j, k) for i in matched for j in left[i] for k in right[i]]
    else:
        inv = gauss(S, prime, n, True)
        if inv is None:
            return []
        terms = match_inverse(inv, basis, a, b, c, prime)
    back = [perm.index(i) for i in range(3)]
    return [tuple(term[t] for t in back) for term in terms]


def blend(mode, rng):
    for prime in (1000003, 1048573, 999983):
        triples = decompose(mode, rng, prime)
        if len(triples) >= mode['limit'] and len(triples) <= 5 * mode['limit']:
            exact = exact_program(mode, triples)
            if exact is not None:
                return [[tuple(t[:3] for t in exact)]]
    return deficient(mode, rng)


def null_sample(S, prime, rng):
    """Sample a kernel vector even when the expected rank was not attained."""
    red, piv, _ = echelon(S, p=prime, reduced=False)
    if len(piv) == S.shape[1]:
        return
    v = rng.integers(prime, size=S.shape[1])
    for i in reversed(range(len(piv))):
        j = piv[i]
        v[j] = -(red[i, j+1:] @ v[j+1:]) % prime
    return v


def solve_pairs(T, a, b, c, pairs, p):
    # Pairs on just one side can suffice, for example if two products
    # share a tap and only one of the two factor matrices has full rank.
    if not pairs or len(pairs) > len(a[0]) * len(b[0]):
        return
    i, j = map(list, zip(*pairs))
    M = (a[i, :, None] * b[j, None, :] % p).reshape(len(i), -1)
    red, piv, _ = echelon(np.column_stack((M.T, T.reshape(-1, T.shape[2]))), len(i), p)
    if len(piv) != len(i) or red[len(i):, len(i):].any():
        return
    idx = {v.tobytes(): k for k, v in enumerate(norm(c, p))}
    result = []
    for v, (u, w) in zip(norm(red[:len(i), len(i):], p), pairs):
        if v.any():
            k = idx.get(v.tobytes())
            if k is None:
                return
            result.append((u, w, k))
    return result


def shared_slices(T, a, b, c, hits, p):
    """Collapse repeated pairs to subspaces before solving for the last factor."""
    by_tap = {}
    for i, js in hits.items():
        for j in js:
            by_tap.setdefault(j, []).append(i)
    if len(by_tap) > a.shape[1] * b.shape[1]:
        return
    pairs = []
    for j, ids in by_tap.items():
        _, _, ix = echelon(a[ids], p=p, reduced=False)
        pairs.extend((ids[x], j) for x in ix)
    if not pairs or len(pairs) > a.shape[1] * b.shape[1]:
        return
    i, j = map(list, zip(*pairs))
    M = (a[i, :, None] * b[j, None, :] % p).reshape(len(i), -1)
    red, piv, _ = echelon(np.column_stack((M.T, T.reshape(-1, T.shape[2]))), len(i), p)
    if len(piv) != len(i) or red[len(i):, len(i):].any():
        return
    # At a shared tap, the remaining two banks must factor a small matrix.
    idx = {v.tobytes(): k for k, v in enumerate(norm(c, p))}
    result = []
    for v, ids in by_tap.items():
        ix = [k for k, h in enumerate(j) if h == v]
        mat = a[np.array(i)[ix]].T @ red[ix, len(i):] % p
        _, cols, rows = echelon(mat, p=p, reduced=False)
        if not cols:
            continue
        U = mat[:, cols]
        coords = a[ids][:, rows] @ invert(U[rows], p).T % p
        candidates = [t for t, ok in zip(ids, (coords @ U.T % p == a[ids]).all(axis=1)) if ok]
        if math.comb(len(candidates), len(cols)) > 20000:
            return
        for sel in itertools.combinations(candidates, len(cols)):
            inv = invert(a[list(sel)][:, rows].T, p)
            if inv is None:
                continue
            rays = norm(inv @ mat[rows] % p, p)
            cols_c = [idx.get(row.tobytes()) for row in rays]
            if None not in cols_c:
                result.extend((x, v, z) for x, z in zip(sel, cols_c))
                break
        else:
            return
    return result


def deficient(mode, rng):
    p = 1000003
    target = mod_array(mode['target'], p)
    ix = sorted(range(3), key=target.shape.__getitem__)
    for order in (ix, [ix[0], ix[2], ix[1]]):
        T = target.transpose(order)
        a, b, c = [mod_array([v for _, v in mode['banks'][i]], p) for i in order]
        n, d, _ = T.shape
        basis = exterior(n)
        N = d * basis.shape[1]
        S = np.einsum('ijk,ilm->jlkm', basis, T).reshape(N, N) % p
        vec = null_sample(S.T, p, rng)
        if vec is None:
            continue
        hits = match_null(vec, basis, a, b, p, rng)
        pairs = [(i, j) for i in hits for j in hits[i]]
        out = solve_pairs(T, a, b, c, pairs, p)
        if not out:
            out = shared_slices(T, a, b, c, hits, p)
        if out:
            triples = [tuple(t[order.index(i)] for i in range(3)) for t in out]
            program = exact_program(mode, triples)
            if program is not None:
                return [[tuple(t[:3] for t in program)]]
    return []
