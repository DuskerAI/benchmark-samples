"""Find separable terms with exterior-power matrix flattenings.

For p = 2k+1, W(a) is the map given by exterior multiplication by a
from k-forms to (k+1)-forms, using complementary subsets to index the
second space. It has rank h = binomial(2k,k) for every nonzero a.

The flattening F of the whole target is a sum of g W(a) tensor (b c^T).
When rank(F) = h * limit, the summands use independent row and column
spaces. Each one then satisfies M G M = M for any G with F G F = F.
This gives a tap test even when F has no nullspace.
"""
import itertools
import math
import numpy as np
from field import (P, inv, inverse, unpack, restore, matrix_terms, mod_solution,
                   rref, null, lookup, key, lines)


def exterior(p):
    k = p//2
    subsets = list(itertools.combinations(range(p), k))
    W = np.zeros((p, len(subsets), len(subsets)), dtype=np.int64)
    for i, s in enumerate(subsets):
        for j, t in enumerate(subsets):
            if set(s).isdisjoint(t):
                r, = set(range(p)).difference(s, t)
                perm = s+(r,)+t
                parity = sum(a > b for a, b in itertools.combinations(perm, 2))%2
                W[r, i, j] = -1 if parity else 1
    return W


def flatten(T, W):
    p, d, _ = T.shape
    t = W.shape[1]
    a = W.reshape(p, -1).T @ T.reshape(p, -1) % P
    return a.reshape(t, t, d, d).transpose(0, 2, 1, 3).reshape(t*d, t*d)


def panel(a):
    # Choose a nonsingular submatrix within this panel.
    a = a.copy()
    rows, cols = [], []
    for j in range(a.shape[1]):
        nz = np.flatnonzero(a[:, j])
        if not nz.size:
            continue
        i = nz[0]
        rows.append(i)
        cols.append(j)
        r = a[i, j:] * inverse(a[i, j]) % P
        a[:, j:] -= a[:, j, None]*r
        a[:, j:] %= P
    return rows, cols


def reduce_flat(a):
    """Gauss-Jordan in blocks, using only exactly representable integer products."""
    n = len(a)
    mat = np.column_stack((a, np.eye(n, dtype=np.int64)))
    piv = []
    rank = 0
    for start in range(0, n, 40):
        rows, cols = panel(mat[rank:, start:min(n, start+40)])
        if not rows:
            continue
        cols = np.array(cols)+start
        rows = np.array(rows)+rank
        end = rank+len(rows)
        top = np.arange(rank, end)
        sub = mat[rows]
        swap = np.setdiff1d(rows, top)
        mat[swap] = mat[np.setdiff1d(top, rows)]
        square = inv(sub[:, cols])
        elim = (square.astype(float) @ sub.astype(float)).astype(np.int64) % P
        delta = mat[:, cols].astype(float) @ elim.astype(float)
        mat -= delta.astype(np.int64)
        mat %= P
        mat[top] = elim
        piv.extend(cols.tolist())
        rank = end
    G = np.zeros((n, n), dtype=np.int64)
    G[piv] = mat[:rank, n:]
    left = mat[rank:, n:]
    free = np.setdiff1d(np.arange(n), piv)
    right = np.zeros((n-rank, n), dtype=np.int64)
    right[:, piv] = -mat[:rank, free].T % P
    right[np.arange(len(free)), free] = 1
    return G, left, right


def pairs(wa, b, ker, rng):
    """im(W(a)) tensor b must be annihilated by this kernel."""
    t = wa.shape[1]
    y = (rng.integers(P, size=len(ker)) @ ker % P).reshape(t, -1)
    z = y @ b.T % P
    # Two test vectors almost always identify just the true pairs.
    w = rng.integers(P, size=(2, t)) @ wa % P
    eq = w.reshape(-1, t) @ z % P
    i, j = np.nonzero((eq.reshape(len(wa), 2, len(b)) == 0).all(axis=1))
    return list(zip(i.tolist(), j.tolist()))


def full_triples(wa, b, c, G):
    """At saturation, test a zero entry of W(a) G[c,b] W(a).

    Restrict to a small part of the inverse by using a diagonal entry.
    Change the basis of W in advance to avoid any zero test rows.
    """
    t, d = wa.shape[1], b.shape[1]
    w = wa[:, 0, :]
    sub = np.flatnonzero(np.any(w != 0, axis=0))
    G0 = G.reshape(t, d, t, d)[sub][:, :, sub, :].transpose(0, 2, 1, 3)
    w = w[:, sub]
    coef = w[:, :, None] * w[:, None, :] % P
    # W is symmetric or skew, with zero diagonal, so the overall sign
    # on one test vector is immaterial.
    ms = (coef.reshape(len(w), -1) @ G0.reshape(-1, d*d) % P).reshape(-1, d, d)
    bT = b.T.astype(float)
    batch = max(1, 192000//(len(b)*len(c)))
    for base in range(0, len(w), batch):
        z = c @ ms[base:base+batch] % P
        h = z.reshape(-1, d).astype(float) @ bT
        tmp = h*(1.0/P)
        np.rint(tmp, out=tmp)
        tmp *= P
        ic, j = np.nonzero(h == tmp)
        for q, l in zip(ic.tolist(), j.tolist()):
            yield base+q//len(c), l, q%len(c)


def restricted(G, b, c):
    t = len(G)//len(b)
    g = G.reshape(t, len(c), t, len(b)) @ b % P
    return (c @ g) % P


def check_triples(wa, b, c, G, triples):
    good = []
    # If a term occurs with gain g, restriction to its row and column
    # spaces gives g W G[c,b] W = W.
    for i, j, k in triples:
        w = wa[i]
        H = restricted(G, b[j], c[k])
        v = (w @ H % P) @ w % P
        s = np.flatnonzero(w)[0]
        if v.flat[s] and np.array_equal(w*v.flat[s]%P, v*w.flat[s]%P):
            good.append((i, j, k))
    return good


def coefficients(wa, B, C, G, good):
    # The inverse restriction also gives a gain, useful for removing
    # individually isolated terms of a deficient flattening.
    out = []
    for i, j, k in good:
        w = wa[i]
        V = w @ restricted(G, B[j], C[k]) % P @ w % P
        a = np.flatnonzero(w)[0]
        out.append(int(w.flat[a])*inverse(V.flat[a])%P)
    return np.array(out, dtype=np.int64)


def solve_pairs(T, banks, ab, order, limit):
    # When just one of the two spaces is deficient, all the pairs
    # for that side can still be visible in a kernel.
    if not ab or len(ab) > T.size//T.shape[order[-1]]:
        return None
    A, B, C = [banks[i] for i in order]
    vals = np.array(ab)
    U = (A[vals[:, 0], :, None]*B[vals[:, 1], None, :] % P).reshape(len(ab), -1)
    M = T.transpose(order).reshape(-1, C.shape[1])
    _, piv = rref(U)
    if len(piv) != len(ab):
        return None
    V = inv(U[:, piv].T) @ M[piv] % P
    if not np.array_equal(U.T @ V % P, M):
        return None
    prog = []
    cmap = lookup(C)
    for (i, j), v in zip(ab, V):
        if not v.any():
            continue
        k = cmap.get(key(v))
        if k is None:
            return None
        prog.append((i, j, k))
    if len(prog) <= limit:
        return restore(prog, order)


def row_pairs(T, A, B, rng):
    # Pairs are in this row space whenever the corresponding third tap
    # is independent of all the other third taps.
    kernel = null(T.reshape(-1, T.shape[2]).T)
    if not len(kernel):
        return []
    test = (rng.integers(P, size=(2, len(kernel))) @ kernel % P)
    test = test.reshape(2, *T.shape[:2])
    mat = A @ test % P @ B.T % P
    x, y = np.where((mat == 0).all(axis=0))
    return list(zip(x.tolist(), y.tolist()))


def shared_taps(T, banks, limit, rng):
    # Repeated taps on both large axes can leave a sum of stars.
    # Project out each set of centers in turn to expose the other set.
    A, B, C = banks
    ab = row_pairs(T, A, B, rng)
    ac = row_pairs(T.transpose(0, 2, 1), A, C, rng)
    done = set()
    for own, other, s in ((ab, ac, 2), (ac, ab, 1)):
        if not own:
            continue
        repeated = np.flatnonzero(np.bincount([k for i, k in other]) > 1)
        D = banks[s]
        H = null(D[repeated])
        if not len(H):
            continue
        order = [0, 3-s, s]
        U = T.transpose(order) @ H.T % P
        ps = solve_pairs(U, (A, banks[3-s], D @ H.T % P), own, [0, 1, 2], limit)
        if ps:
            done.update(restore(ps, order))
    if done and len(done) <= limit:
        prog = sorted(done)
        if mod_solution(matrix_terms(banks, prog), T) is not None:
            return prog


def residual(T, banks, limit, rng):
    if not T.any():
        return ()
    if limit < 1:
        return None
    # Reused taps often leave only a few terms. Look for two axes where
    # all taps in the residual column space form a basis of that space.
    coords = {}
    for i, D in enumerate(banks):
        M = np.moveaxis(T, i, 0).reshape(T.shape[i], -1)
        R, piv = rref(M.T)
        q = len(piv)
        if q > limit:
            return None
        in_span = ((D[:, piv] @ R[:q] % P) == D).all(axis=1)
        ids = np.flatnonzero(in_span)
        if len(ids) == q:
            k = inv(D[ids][:, piv])
            if k is not None:
                coords[i] = (ids, piv, k)
        if q == limit:
            a, b = (i+1)%3, (i+2)%3
            ps = row_pairs(T.transpose(a, b, i), banks[a], banks[b], rng)
            scheme = solve_pairs(T, banks, ps, [a, b, i], limit)
            if scheme:
                return scheme
    for a, b in itertools.combinations(coords, 2):
        c = 3-a-b
        u, p, Ui = coords[a]
        v, q, Vi = coords[b]
        t = T.transpose(a, b, c)[p][:, q]
        t = Ui.T @ t.reshape(len(p), -1) % P
        t = Vi.T @ t.reshape(len(p), len(q), -1) % P
        C = banks[c]
        cm = lookup(C)
        prog = []
        ok = True
        for i, j in zip(*np.nonzero(t.any(axis=2))):
            z = t[i, j]
            k = cm.get(key(z))
            if k is not None:
                prog.append((u[i], v[j], k))
            else:
                # The same two taps may occur twice with different
                # choices in the third bank.
                opts = lines(np.vstack((z, C)), rng)
                line = next((g for g in opts if g[0] == 0), None)
                if line is None:
                    ok = False
                    break
                prog.extend((u[i], v[j], k-1) for k in line[1:3])
        if ok and len(prog) <= limit:
            return restore(prog, [a, b, c])
    return shared_taps(T, banks, limit, rng)


def decompose(T, A, B, C, r, rng):
    p, d, _ = T.shape
    h = math.comb(p-1, p//2)
    W = exterior(p)
    t = W.shape[1]
    # A generic basis makes the test in full_triples useful for every tap.
    X = rng.integers(P, size=(p, p))
    T = (X @ T.reshape(p, -1) % P).reshape(T.shape)
    A = A @ X.T % P
    wa = (A @ W.reshape(p, -1) % P).reshape(-1, t, t)
    F = flatten(T, W)
    G, L, R = reduce_flat(F)
    rank = len(F)-len(L)
    banks = (A, B, C)
    if rank > r*h:
        return None
    if len(L):
        ab = pairs(wa, B, L, rng)
        ac = pairs(wa, C, R, rng)
        if rank < r*h:
            for ps, idx in ((ab, [0, 1, 2]), (ac, [0, 2, 1])):
                scheme = solve_pairs(T, banks, ps, idx, r)
                if scheme:
                    return scheme
        col = [[] for _ in wa]
        for i, k in ac:
            col[i].append(k)
        triples = ((i, j, k) for i, j in ab for k in col[i])
    else:
        triples = full_triples(wa, B, C, G)
    good = check_triples(wa, B, C, G, triples)
    if len(good) >= r or rank < r*h:
        if good:
            mat = matrix_terms(banks, good)
            if len(good) >= r:
                g = mod_solution(mat, T)
                if g is not None and np.count_nonzero(g) <= r:
                    return [x for x, y in zip(good, g) if y]
            elif rank < r*h:
                g = coefficients(wa, B, C, G, good)
                rest = (T-(g @ mat).reshape(T.shape)) % P
                tail = residual(rest, banks, r-len(good), rng)
                if tail is not None:
                    return good+list(tail)
        if rank < r*h:
            return residual(T, banks, r, rng)
    return None


def solve(mode, rng):
    a = int(np.argmin(np.shape(mode['target'])))
    order = [a, (a+1)%3, (a+2)%3]
    T, banks = unpack(mode, order)
    good = decompose(T, *banks, mode['limit'], rng)
    if good:
        return [[restore(good, order)]]
    return []
