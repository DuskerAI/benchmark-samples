"""Linear algebra for synthesis, with a separate exact check of the hardware sum."""
from math import gcd
import numpy as np


# Dot products of length at most 24 can be accumulated in binary64 exactly
# when each operand is a residue below one of these primes.
PRIMES = (16777213, 15485863, 16000057, 15485917)


def reciprocals(x, p):
    """Componentwise inversion. Zero maps to zero."""
    a = np.asarray(x, dtype=np.int64) % p
    if a.size < 48:
        return np.array([pow(v, -1, p) if v else 0 for v in a.ravel().tolist()],
                        dtype=np.int64).reshape(a.shape)
    # Batch inversion via a product tree. Replace zeros temporarily so
    # they don't affect the inverses of neighboring entries.
    shape = a.shape
    a = a.reshape(-1)
    zero = a == 0
    a[zero] = 1
    if len(a) % 2:
        a = np.r_[a, 1]
    left, right = np.split(a, 2)
    both = reciprocals(left * right, p)
    out = np.concatenate((both * right, both * left))[:len(zero)] % p
    out[zero] = 0
    return out.reshape(shape)


def project(x, p):
    """Canonical representatives for the projective points in the rows."""
    x = np.asarray(x, dtype=np.int64) % p
    v = np.take_along_axis(x, (x != 0).argmax(-1)[..., None], axis=-1)
    return x * reciprocals(v, p) % p


def key(v, p):
    """Projective dictionary key for a single vector, or None at the origin."""
    for x in v:
        if x % p:
            return tuple((v * pow(int(x), -1, p) % p).tolist())
    return None


def index_points(a, p):
    return {tuple(v): i for i, v in enumerate(project(a, p).tolist())}


def reduce_rows(mat, p, ncols=None):
    """Reduced echelon form with pivot row and column indices in the input."""
    a = np.asarray(mat, dtype=np.int64) % p
    m, n = a.shape
    if ncols is None:
        ncols = n
    order = list(range(m))
    cols = []
    k = 0
    for j in range(ncols):
        if k == m:
            break
        if not a[k, j]:
            nz = np.flatnonzero(a[k:, j])
            if nz.size == 0:
                continue
            i = int(nz[0]) + k
            a[[k, i]] = a[[i, k]]
            order[k], order[i] = order[i], order[k]
        cols.append(j)
        row = a[k, j:] * pow(int(a[k, j]), -1, p) % p
        a[:, j:] = (a[:, j:] - a[:, j, None] * row) % p
        a[k, j:] = row
        k += 1
    return a, order[:k], cols


def inverse(a, p):
    n = a.shape[0]
    r, _, piv = reduce_rows(np.hstack((a, np.eye(n, dtype=np.int64))), p, n)
    if len(piv) == n:
        return r[:, n:]
    return None


def solve_columns(a, b, p):
    """Solve a x = b for a full-column-rank rectangular system."""
    n = a.shape[1]
    _, rows, cols = reduce_rows(a, p)
    if len(cols) != n:
        return None
    x = inverse(a[rows], p) @ b[rows] % p
    if ((a @ x - b) % p).any():
        return None
    return x


def independent_minor(a, p):
    """Row/column pivoting with early exit when the columns are independent."""
    m, n = a.shape
    if m > 2 * n:
        _, r, c = reduce_rows(a[:2 * n], p)
        if len(c) == n:
            return r, c
    # a.T normally has very few rows
    _, c, r = reduce_rows(a.T, p)
    return r, c


def solve_integer(a, b):
    """Fraction-free elimination. Return X, d with a X = d b."""
    n = len(a)
    mat = [list(x) + list(y) for x, y in zip(a.tolist(), b.tolist())]
    d = 1
    for k in range(n):
        if not mat[k][k]:
            j = next((j for j in range(k+1, n) if mat[j][k]), None)
            if j is None:
                return None, None
            mat[k], mat[j] = mat[j], mat[k]
        row = mat[k]
        e = row[k]
        for i in range(k+1, n):
            ri = mat[i]
            v = ri[k]
            ri[k+1:] = [(x*e - v*y) // d for x, y in zip(ri[k+1:], row[k+1:])]
        d = e
    x = [None] * n
    for i in range(n-1, -1, -1):
        row = mat[i]
        tmp = [v*d for v in row[n:]]
        for j in range(i+1, n):
            c = row[j]
            if c:
                tmp = [v-c*w for v, w in zip(tmp, x[j])]
        x[i] = [v // row[i] for v in tmp]
    return np.asarray(x, dtype=object), d


def exact_program(banks, target, scale, support, p):
    """Recover gains for target/scale and check every coordinate using Python ints."""
    if not support:
        return None
    a, b, c = [bank[list(idx)] for bank, idx in zip(banks, zip(*support))]
    t = (a[:, :, None, None] * b[:, None, :, None] * c[:, None, None, :])
    t = t.reshape(len(support), -1).T
    y = target.reshape(-1, 1)
    rows, cols = independent_minor(np.asarray(t % p, np.int64), p)
    if not cols:
        return None
    sol, det = solve_integer(t[np.ix_(rows, cols)], y[rows])
    if sol is None:
        return None
    # The modular search may find spurious supports. Never emit one without
    # this full check independent of the modulus, including unused rows.
    if not np.array_equal(t[:, cols] @ sol, y * det):
        return None
    prog = []
    den = scale * det
    for j, z in zip(cols, sol[:, 0]):
        if z:
            g = gcd(z, den) * (1 if den > 0 else -1)
            u, v = z // g, den // g
            if abs(u) >= 1 << 127 or v >= 1 << 127:
                return None
            prog.append([*map(int, support[j]), int(u), int(v)])
    return prog or None


class Mode:
    def __init__(self, desc, p):
        self.family = desc['family']
        self.limit = desc['limit']
        self.target = np.asarray(desc['target'], dtype=object)
        self.banks = [np.asarray([v for page, v in b], dtype=object)
                      for b in desc['banks']]
        self.pages = [[1 << page for page, v in b] for b in desc['banks']]
        self.p = p
        self.t = np.asarray(self.target % p, np.int64)
        self.v = [np.asarray(v % p, np.int64) for v in self.banks]
        for bank in self.v:
            pts = index_points(bank, p)
            if len(pts) != len(bank) or not bank.any(axis=1).all():
                raise ArithmeticError("tap collision")

    def mask(self, terms):
        a, b, c = self.pages
        bits = 0
        for i, j, k, *_ in terms:
            bits |= a[i] | b[j] | c[k]
        return bits

    def program(self, support, target=None, scale=1):
        if target is None:
            target = self.target
        return exact_program(self.banks, target, scale, support, self.p)


def unpermute(terms, axes):
    if tuple(axes) == (0, 1, 2):
        return list(terms)
    i, j, k = [axes.index(u) for u in range(3)]
    return [(t[i], t[j], t[k]) for t in terms]


def runs(keys, count):
    """Index arrays for equal keys of at least the given multiplicity."""
    idx = keys.argsort()
    h = keys[idx]
    bounds = np.r_[0, np.flatnonzero(h[:-1] != h[1:]) + 1, h.size]
    for j in np.flatnonzero(np.diff(bounds) >= count):
        yield idx[bounds[j]:bounds[j+1]]


def lines(x, p, minimum=3):
    """Find maximal projective lines rich in points from x."""
    n, dim = x.shape
    if n < minimum:
        return
    # Use an affine chart with distinct abscissae, hash by slope and
    # intercept of a plane projection, and resolve ties in the full space.
    rng = np.random.default_rng(101)
    for _ in range(10):
        z = x @ rng.integers(0, p, (dim, 3)) % p
        if not z[:, 0].all():
            continue
        w = reciprocals(z[:, 0], p)
        u, v = (z[:, 1:] * w[:, None] % p).T
        if len(np.unique(u)) == n:
            break
    else:
        raise ArithmeticError("bad projection")
    pts = x * w[:, None] % p
    i, j = np.triu_indices(n, 1)
    inv = reciprocals(u[i]-u[j], p)
    slope = (v[i]-v[j])*inv % p
    h = slope*p + (v[i]-slope*u[i]) % p
    npairs = minimum*(minimum-1)//2
    for sel in runs(h, npairs):
        a, b = i[sel], j[sel]
        diff = (pts[a]-pts[b])*inv[sel, None] % p
        base = (pts[a] - u[a, None]*diff) % p
        if (diff == diff[0]).all() and (base == base[0]).all():
            yield tuple(np.union1d(a, b).tolist())
        else:
            groups = {}
            for label, s, t in zip(np.hstack((diff, base)).tolist(), a.tolist(), b.tolist()):
                groups.setdefault(tuple(label), set()).update((s, t))
            for group in groups.values():
                if len(group) >= minimum:
                    yield tuple(sorted(group))
