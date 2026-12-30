"""Linear algebra used in synthesis. Modular tests only propose supports.
The final solve and identity check use ordinary integers and rationals.
"""
import math
from fractions import Fraction
import numpy as np


def mod_array(x, p):
    try:
        return np.asarray(x, dtype=np.int64) % p
    except OverflowError:
        return np.asarray(np.asarray(x, dtype=object) % p, dtype=np.int64)


def taps_mod(x, p):
    # A tap can be scaled arbitrarily. Remove factors of the current
    # prime if they make the whole vector disappear on reduction.
    a = mod_array(x, p)
    for i in np.flatnonzero(~a.any(axis=1)):
        d = math.gcd(*x[i])
        a[i] = [(v//d) % p for v in x[i]]
    return a


class Problem:
    def __init__(self, mode, p=33554393, seed=0):
        self.mode = mode
        self.p = p
        self.rng = np.random.default_rng(seed)
        self.t = mod_array(mode['target'], p)
        if not self.t.any():
            flat = [z for x in mode['target'] for y in x for z in y]
            divisor = math.gcd(*flat)
            if divisor:
                self.t = np.array([(z//divisor) % p for z in flat]).reshape(self.t.shape)
        self.v = [taps_mod([x for _, x in bank], p) for bank in mode['banks']]
        self.limit = mode['limit']

    def random(self, shape):
        return self.rng.integers(0, self.p, shape, dtype=np.int64)


def reciprocals(x, p):
    """Batch inversion with a product tree. Leave zero entries at zero."""
    sh = x.shape
    a = x.ravel() % p
    if len(a) < 16:
        return np.array([pow(int(i), -1, p) if i else 0 for i in a],
                        dtype=np.int64).reshape(sh)
    z = a == 0
    a[z] = 1
    levels = []
    while len(a) > 1:
        n = len(a)
        if n % 2:
            a = np.append(a, 1)
        levels.append((a, n))
        a = a[::2] * a[1::2] % p
    b = np.array([pow(int(a[0]), -1, p)], dtype=np.int64)
    for a, n in reversed(levels):
        lo = b * a[::2] % p
        hi = b * a[1::2] % p
        b = np.empty_like(a)
        b[::2], b[1::2] = hi, lo
        b = b[:n]
    b[z] = 0
    return b.reshape(sh)


def normal(a, p):
    """Projective normalization of rows, including the zero vector."""
    x = a.reshape(-1, a.shape[-1]) % p
    piv = (x != 0).argmax(axis=1)
    x *= reciprocals(x[np.arange(len(x)), piv], p)[:, None]
    return (x % p).reshape(a.shape)


def key(a, p):
    a = a.ravel() % p
    j = a.nonzero()[0]
    if not j.size:
        return None
    return (a * pow(int(a[j[0]]), -1, p) % p).tobytes()


def proj_dict(rows, p):
    return {r.tobytes(): i for i, r in enumerate(normal(rows, p)) if r.any()}


def reduce_rows(a, p, columns=None):
    """Gauss-Jordan elimination, optionally with an augmented right side."""
    a = np.asarray(a, dtype=np.int64) % p
    if columns is None:
        columns = a.shape[1]
    piv = []
    i = 0
    for j in range(columns):
        if i == len(a):
            break
        z = np.flatnonzero(a[i:, j])
        if not len(z):
            continue
        h = i + z[0]
        if h != i:
            a[[h, i]] = a[[i, h]]
        a[i, j:] = a[i, j:] * pow(int(a[i, j]), -1, p) % p
        # Zeros are common in constraint matrices.
        z = np.flatnonzero(a[:, j])
        z = z[z != i]
        if len(z):
            a[z, j:] = (a[z, j:] - a[z, j, None] * a[i, j:]) % p
        piv.append(j)
        i += 1
    return a, piv


def inverse(a, p):
    n = len(a)
    b, piv = reduce_rows(np.column_stack((a, np.eye(n, dtype=np.int64))), p, n)
    if len(piv) != n:
        return None
    return b[:, n:]


def nullspace(a, p):
    """Basis of the right kernel, as rows."""
    b, piv = reduce_rows(a, p)
    free = np.ones(a.shape[1], dtype=bool)
    free[piv] = False
    z = np.eye(a.shape[1], dtype=np.int64)[free]
    z[:, piv] = -b[:len(piv), free].T % p
    return z


def solve(a, y, p):
    """A particular solution, and the pivots of the coefficient matrix."""
    b, piv = reduce_rows(np.column_stack((a, y)), p, a.shape[1])
    if b[len(piv):, -1].any():
        return None, piv
    x = np.zeros(a.shape[1], dtype=np.int64)
    x[piv] = b[:len(piv), -1]
    return x, piv


def align(t, p, skew=False):
    """All maps on input 1 making the first two inputs (anti)symmetric."""
    n = len(t)
    # t[i,b,k] M[b,j] +- t[j,b,k] M[b,i] = 0
    a = t[:, None, :, :, None] * np.eye(n, dtype=np.int64)[None, :, None, None, :]
    a = a.transpose(0, 1, 3, 2, 4)
    a = a + a.swapaxes(0, 1) if skew else a - a.swapaxes(0, 1)
    i, j = np.triu_indices(n, 0 if skew else 1)
    return nullspace(a[i, j].reshape(-1, n*n), p).reshape(-1, n, n)


def rich_lines(v, p, rng, minimum=3):
    """List the projective lines with at least 'minimum' points.

    Project into a generic affine chart and sort the directions out of
    each point. Use two slopes so the projected keys are small int64s.
    """
    n, d = v.shape
    if n < minimum:
        return []
    # The input points should be distinct. Discard duplicates from bad
    # reductions in this pass, retaining the indices in the original set.
    unique = proj_dict(v, p)
    ix = np.array(sorted(unique.values()), dtype=np.int64)
    v = v[ix]
    n = len(v)
    if n < minimum:
        return []
    while True:
        q = v @ rng.integers(0, p, (d, 4)) % p
        if np.all(q[:, 0]):
            q = q[:, 1:] * reciprocals(q[:, 0], p)[:, None] % p
            if len(np.unique(q[:, 0])) == n:
                break
    def diff(j):
        return q[:, j, None] - q[:, j]
    r = reciprocals(diff(0), p)
    slope = (diff(1) * r % p) * p + diff(2) * r % p
    np.fill_diagonal(slope, -1)
    out = []
    for i in range(n - minimum + 1):
        # Only report a line at its least index.
        s = slope[i]
        order = s.argsort()
        ss = s[order]
        same = ss[minimum-2:] == ss[:n-minimum+2]
        if not same.any():
            continue
        starts = np.flatnonzero(same & np.r_[True, ss[1:len(same)] != ss[:len(same)-1]])
        for a in starts:
            h = order[a:ss.searchsorted(ss[a], 'right')]
            if h.min() <= i:
                continue
            # Check collinearity also in the original space.
            if d > 3:
                sub = v[np.r_[i, h]]
                j = np.flatnonzero(sub[0])[0]
                w = (sub[1:] * sub[0, j] - sub[1:, j, None] * sub[0]) % p
                k = np.flatnonzero(w[0])[0]
                if np.any((w * w[0, k] - w[:, k, None] * w[0]) % p):
                    for u in np.unique(normal(w, p), axis=0):
                        valid = np.all((w - w[:, np.flatnonzero(u)[0], None] * u) % p == 0, axis=1)
                        if valid.sum() >= minimum-1:
                            out.append(tuple(sorted(ix[np.r_[i, h[valid]]].tolist())))
                    continue
            out.append(tuple(sorted(ix[np.r_[i, h]].tolist())))
    return out


def products(v, terms, p):
    i, j, k = np.asarray(terms, dtype=np.int64).T
    m = v[0][i, :, None] * v[1][j, None, :] % p
    return (m.reshape(len(i), -1, 1) * v[2][k, None, :] % p).reshape(len(i), -1).T


def exact_program(mode, terms):
    """Solve a small independent system by fraction-free elimination.
    Then certify the identity in *all* coordinates with a common scale.
    """
    terms = list(dict.fromkeys(terms))
    if not terms or len(terms) > mode['limit']:
        return None
    vec = [[x for pg, x in bank] for bank in mode['banks']]
    n = len(terms)
    # Pick independent coordinate equations cheaply.
    for p in (33554393, 33554383, 33554371):
        cols = products([taps_mod(v, p) for v in vec], terms, p)
        _, rows = reduce_rows(cols.T, p)
        if len(rows) == n:
            break
    else:
        _, piv = reduce_rows(cols, p)
        if piv:
            return exact_program(mode, [terms[i] for i in piv])
        return None
    target = mode['target']
    factors = [(vec[0][i], vec[1][j], vec[2][k]) for i, j, k in terms]
    shape = tuple(len(v[0]) for v in vec)
    mat = []
    for r in rows:
        uv, w = divmod(r, shape[2])
        u, v = divmod(uv, shape[1])
        mat.append([a[u]*b[v]*c[w] for a, b, c in factors] + [target[u][v][w]])
    prev = 1
    for j in range(n):
        h = next(i for i in range(j, n) if mat[i][j])
        row = mat[h]
        mat[j], mat[h] = row, mat[j]
        d = row[j]
        for i in range(j+1, n):
            old = mat[i]
            u = old[j]
            for k in range(j+1, n+1):
                old[k] = (old[k]*d - u*row[k]) // prev
        prev = d
    x = [Fraction(0)]*n
    for i in range(n-1, -1, -1):
        row = mat[i]
        x[i] = (Fraction(row[-1]) - sum(row[j]*x[j] for j in range(i+1, n))) / row[i]
    if any(abs(q.numerator) >= 1 << 127 or q.denominator >= 1 << 127 for q in x):
        return None
    scale = math.lcm(*(q.denominator for q in x))
    check = np.zeros(shape, dtype=object)
    for (a, b, c), q in zip(factors, x):
        gain = q.numerator * (scale // q.denominator)
        ab = (np.asarray(a, dtype=object)[:, None] * gain) * np.asarray(b, dtype=object)
        check += ab[:, :, None] * np.asarray(c, dtype=object)
    if not np.array_equal(check, np.asarray(target, dtype=object)*scale):
        return None
    program = [[int(i), int(j), int(k), q.numerator, q.denominator]
               for (i, j, k), q in zip(terms, x) if q]
    return program or None
