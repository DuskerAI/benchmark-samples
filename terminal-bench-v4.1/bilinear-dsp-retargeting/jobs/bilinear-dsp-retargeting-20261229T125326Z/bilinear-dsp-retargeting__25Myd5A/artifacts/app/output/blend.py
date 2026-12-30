"""Recovery of the short sum in the unstructured family."""

from itertools import combinations
import numpy as np

from modlin import center, generalized_inverse, kernel, key, rref, solve, unit_rows


def exterior_basis(m):
    """Matrices of exterior multiplication by the coordinate vectors."""
    k = m//2
    src = list(combinations(range(m), k))
    dst = list(combinations(range(m), k + 1))
    mats = np.zeros((m, len(dst), len(src)), np.int64)
    ix = {s:i for i, s in enumerate(src)}
    for j, tup in enumerate(dst):
        for pos, a in enumerate(tup):
            mats[a, j, ix[tup[:pos] + tup[pos + 1:]]] = (-1)**pos
    return mats


def filter_pairs(ker, mats, a, b, p, rng):
    # The whole column space of K(a_i) tensor b_j must be contained
    # in the column space of the flattening. First try a random column.
    q = mats.shape[1]
    test = a @ (mats @ rng.integers(p, size=q) % p) % p
    v = test @ ker[0] % p
    i, j = np.nonzero((v @ b.T) % p == 0)
    hits = [[] for _ in a]
    for l, r in zip(i.tolist(), j.tolist()):
        mat = np.tensordot(a[l], mats, axes=(0, 0)) % p
        if not np.any(((ker @ b[r]) % p @ mat) % p):
            hits[l].append(r)
    return hits


def sieve(w, mats, a, b, c, p):
    """Check a necessary scalar equation for all triples using GEMM."""
    q = mats.shape[1]
    d = b.shape[1]
    # For the inverse W, put H = (I x c^t) W (I x b). A zero
    # entry of K(a) must also be zero in K(a) H K(a).
    i, j = next(zip(*np.nonzero(~np.any(mats, axis=0))))
    col = (a @ mats[:, :, j]).astype(float)
    row = (a @ mats[:, i, :]).astype(float)
    ww = center(w.reshape(q, d, q, d).transpose(0, 2, 1, 3).reshape(q*q, d*d).astype(float), p)
    coeff = center((row[:, :, None]*col[:, None, :]).reshape(len(a), -1), p)
    h = center(coeff @ ww, p).reshape(len(a), d, d)
    bb = center(b.T.astype(float), p)
    cc = center(c.astype(float), p)
    test = center(h @ bb, p).transpose(0, 2, 1).copy().reshape(-1, d)
    # Use small batches so that the temporary matrix stays in cache.
    for start in range(0, len(test), 1024):
        part = test[start:start + 1024] @ cc.T
        quotient = part*(1.0/p)
        np.rint(quotient, out=quotient)
        quotient *= p
        ab, k = np.nonzero(part == quotient)
        for r, s in zip(ab.tolist(), k.tolist()):
            i, j = divmod(start + r, len(b))
            yield i, j, s


def in_span(rows, points, p):
    basis, cols = rref(rows, p)
    return np.flatnonzero(~np.any((points[:, cols] @ basis[:len(cols)] - points) % p, axis=1))


def resolve_matrix(mat, a, c, p):
    # Multiple instructions may have used the same middle tap.
    # Either row or column space can isolate the other factors.
    for axis, x, y in ((0, a, c), (1, c, a)):
        m = mat if not axis else mat.T
        ids = in_span(m.T, x, p)
        if not 0 < len(ids) <= len(m):
            continue
        other = solve(x[ids].T, m, p)
        if other is None:
            continue
        lookup = {tuple(v):i for i, v in enumerate(unit_rows(y, p))}
        matches = []
        for i, v in zip(ids, other):
            if not v.any():
                continue
            j = lookup.get(key(v, p))
            if j is None:
                break
            matches.append((j, int(i)) if axis else (int(i), j))
        else:
            return matches
    return None


def one_sided(t, a, b, c, mats, null, p, rng):
    """Recover terms when only the left image test is available."""
    q, d = mats.shape[1], b.shape[1]
    if not len(null):
        return []
    test = (rng.integers(p, size=(4, len(null))) @ null % p).reshape(4, q, d)
    pairs = filter_pairs(test, mats, a, b, p, rng)
    by_b = {}
    for i, js in enumerate(pairs):
        for j in js:
            by_b.setdefault(j, []).append(i)
    if not by_b or len(by_b) > len(t)*d:
        return []
    # Allow a whole subspace of small-axis taps for a given b.
    selection = {}
    cols = []
    for j, ids in by_b.items():
        _, piv = rref(a[ids].T, p)
        basis = a[[ids[i] for i in piv]]
        cols.extend((basis[:, :, None]*b[j] % p).reshape(len(piv), -1))
        selection[j] = basis
    if len(cols) > len(t)*d:
        return []
    weights = solve(np.asarray(cols).T, t.reshape(-1, d), p)
    if weights is None:
        return []
    ans = []
    k = 0
    for j, x in selection.items():
        mat = x.T @ weights[k:k + len(x)] % p
        k += len(x)
        if not mat.any():
            continue
        terms = resolve_matrix(mat, a, c, p)
        if not terms:
            return []
        ans.extend((i, j, l) for i, l in terms)
    return ans


def deficient(t, banks, mats, big, rank, p, rng):
    # With dependent columns or rows (e.g. a reused tap) the rank
    # bound can be strict. One side may still have exactly the span
    # of its individual summands.
    a, b, c = banks
    result = one_sided(t, a, b, c, mats, kernel(big.T, p), p, rng)
    if 0 < len(result) <= rank:
        return result
    result = one_sided(t.transpose(0, 2, 1), a, c, b, mats.transpose(0, 2, 1),
                       kernel(big, p), p, rng)
    return [(i, k, j) for i, j, k in result] if len(result) <= rank else []


def blend(t, banks, rank, p, rng):
    """Find tap triples. The small axis of t comes first."""
    a, b, c = banks
    m, d, _ = t.shape
    mats = exterior_basis(m)
    q = mats.shape[1]
    s = np.count_nonzero(mats[0])
    # A sum of rank terms, each with matrix rank s. When the sum
    # attains the bound, their column and row spaces are direct sums.
    big = np.tensordot(mats, t, axes=(0, 0)).transpose(0, 2, 1, 3).reshape(q*d, q*d) % p
    h = s*rank
    try:
        w = generalized_inverse(big, h, p, rng)
    except ValueError:
        return deficient(t, banks, mats, big, rank, p, rng)
    if h < q*d:
        x, y = rng.integers(p, size=(2, 4, q*d))
        left = (x - ((x @ big) % p) @ w) % p
        right = (y - ((y @ big.T) % p) @ w.T) % p
        l = filter_pairs(left.reshape(-1, q, d), mats, a, b, p, rng)
        r = filter_pairs(right.reshape(-1, q, d), mats.transpose(0, 2, 1), a, c, p, rng)
        triples = ((i, j, k) for i in range(len(a)) for j in l[i] for k in r[i])
    else:
        triples = sieve(w, mats, a, b, c, p)
    winners = []
    for i, j, k in triples:
        ka = np.tensordot(a[i], mats, axes=(0, 0)) % p
        # Each scaled summand U obeys U W U = U. Here remove the
        # unknown gain and test proportionality with nonzero factor.
        partial = (w.reshape(q*d*q, d) @ b[j] % p).reshape(q, d, q)
        mid = (c[k] @ partial) % p
        z = ((ka @ mid) % p @ ka) % p
        il, ir = np.unravel_index(np.argmax(ka), ka.shape)
        if z[il, ir] and not np.any((ka*z[il, ir] - z*ka[il, ir]) % p):
            winners.append((i, j, k))
    return winners
