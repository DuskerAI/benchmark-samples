"""Finite-field linear algebra for finding supports, exact arithmetic for the gains."""
import math
from fractions import Fraction

import numpy as np

# 700 products of residues fit in a signed 64-bit accumulator.
P = 100000007


def mod_array(a, p=None):
    if p is None:
        p = P
    try:
        return np.asarray(a, dtype=np.int64) % p
    except OverflowError:
        return np.asarray(np.array(a, dtype=object) % p, dtype=np.int64)


def reciprocals(a, p=None):
    """Batch inversion via a product tree. Zero maps to zero."""
    if p is None:
        p = P
    shape = a.shape
    b = a.ravel() % p
    if b.size == 0:
        return b.reshape(shape)
    zeros = b == 0
    b[zeros] = 1
    layers = []
    while len(b) > 1:
        layers.append(b)
        if len(b) & 1:
            b = np.append(b, 1)
        b = b[::2] * b[1::2] % p
    inv = np.array([pow(int(b[0]), -1, p)], dtype=np.int64)
    for b in reversed(layers):
        new = np.empty_like(b)
        n = len(b) // 2
        new[1::2] = inv[:n] * b[:2*n:2] % p
        new[:2*n:2] = inv[:n] * b[1::2] % p
        if len(b) & 1:
            new[-1] = inv[-1]
        inv = new
    inv[zeros] = 0
    return inv.reshape(shape)


def norm(a, p=None):
    """Normalize projective points stored along the last axis."""
    if p is None:
        p = P
    a = a % p
    piv = (a != 0).argmax(axis=-1, keepdims=True)
    return a * reciprocals(np.take_along_axis(a, piv, axis=-1), p) % p


def keys(a):
    a = np.ascontiguousarray(a)
    return a.view(np.dtype((np.void, a.itemsize * a.shape[-1])))[..., 0]


def lookup(a):
    return {row.tobytes(): i for i, row in enumerate(norm(a))}


def echelon(a, ncols=None, p=None, reduced=True):
    """Row reduction with row and column rank profiles."""
    if p is None:
        p = P
    a = a % p
    m, n = a.shape
    idx = np.arange(m)
    pivots = []
    r = 0
    for j in range(ncols if ncols is not None else n):
        if r == m:
            break
        nz = np.flatnonzero(a[r:, j])
        if nz.size == 0:
            continue
        i = r + nz[0]
        if i != r:
            a[[i, r]] = a[[r, i]]
            idx[i], idx[r] = idx[r], idx[i]
        a[r, j:] = a[r, j:] * pow(int(a[r, j]), -1, p) % p
        if reduced:
            prod = a[:, j:j+1] * a[r, j:]
            prod[r] = 0
            a[:, j:] = (a[:, j:] - prod) % p
        else:
            a[r+1:, j:] = (a[r+1:, j:] - a[r+1:, j:j+1] * a[r, j:]) % p
        pivots.append(j)
        r += 1
    return a, pivots, idx[:r]


def invert(a, p=None):
    if p is None:
        p = P
    n = len(a)
    b, piv, _ = echelon(np.column_stack((a, np.eye(n, dtype=np.int64))), n, p)
    if len(piv) == n:
        return b[:, n:]
    return None


def batch_inverse(a, p=None):
    """Return inverses (zero for singular matrices) and ranks."""
    if p is None:
        p = P
    m, n, _ = a.shape
    a = np.concatenate((a % p, np.broadcast_to(np.eye(n, dtype=np.int64), (m, n, n))), axis=2)
    r = np.zeros(m, dtype=np.int64)
    for j in range(n):
        ok = (a[:, :, j] != 0) & (np.arange(n) >= r[:, None])
        ix = np.flatnonzero(ok.any(axis=1))
        ix1 = ok[ix].argmax(axis=1)
        ix2 = r[ix]
        row = a[ix, ix1] * reciprocals(a[ix, ix1, j], p)[:, None] % p
        a[ix, ix1] = a[ix, ix2]
        a[ix] = (a[ix] - a[ix, :, j:j+1] * row[:, None]) % p
        a[ix, ix2] = row
        r[ix] += 1
    a[r != n] = 0
    return a[:, :, n:], r


def line_groups(points, rng, min_size=3):
    """Projective lines with at least min_size points, using a generic plane projection."""
    n, d = points.shape
    if n < min_size:
        return []
    if d == 2:
        return [tuple(range(n))]
    # Pick affine coordinates with different abscissas, so slopes are finite.
    for _ in range(12):
        proj = points @ rng.integers(P, size=(d, 3)) % P
        if proj[:, 0].min() == 0:
            continue
        x, y = (proj[:, 1:] * reciprocals(proj[:, :1]) % P).T
        if len(np.unique(x)) == n:
            break
    else:
        raise ValueError("coincident points")
    dx = x[:, None] - x
    dy = y[:, None] - y
    slopes = dy * reciprocals(dx) % P
    np.fill_diagonal(slopes, -1)
    order = slopes.argsort(axis=1)
    s = np.take_along_axis(slopes, order, axis=1)
    rows, cols = np.nonzero(s[:, min_size-2:] == s[:, :n-min_size + 2])
    lines = []
    for i, j in zip(rows.tolist(), cols.tolist()):
        if j and s[i, j] == s[i, j - 1]:
            continue
        end = j + min_size - 1
        while end < n and s[i, end] == s[i, j]:
            end += 1
        rest = order[i, j:end]
        if i < rest.min():
            lines.append((i, *sorted(rest.tolist())))
    if d <= 3 or not lines:
        return lines
    # A plane projection can introduce accidental collinearities.
    # Verify candidate lines in the original ambient dimension.
    z = points * reciprocals(proj[:, :1]) % P
    valid = []
    for line in lines:
        i, j = line[:2]
        rest = list(line[2:])
        err = ((z[rest] - z[i]) * (x[j] - x[i]) -
               (x[rest] - x[i])[:, None] * (z[j] - z[i])) % P
        if not err.any():
            valid.append(line)
        elif len(line) > min_size:
            # There may be several genuine lines in a merged group.
            for sub in line_groups(points[list(line)], rng, min_size):
                valid.append(tuple(line[u] for u in sub))
    return valid


def columns(taps, triples, p):
    i, j, k = zip(*triples)
    x, y, z = (a[list(idx)] for a, idx in zip(taps, (i, j, k)))
    return ((x[:, :, None] * y[:, None, :] % p)[:, :, :, None] *
            z[:, None, None, :] % p).reshape(len(i), -1).T


def solve_square(a, b):
    """Fraction-free elimination. a and b contain ordinary Python integers."""
    rows = [list(line) + [v] for line, v in zip(a, b)]
    n = len(rows)
    prev = 1
    for i in range(n):
        if not rows[i][i]:
            for j in range(i + 1, n):
                if rows[j][i]:
                    rows[i], rows[j] = rows[j], rows[i]
                    break
            else:
                return None
        row = rows[i]
        x = row[i]
        for j in range(i + 1, n):
            r = rows[j]
            y = r[i]
            r[i+1:] = [(x * u - y * v) // prev for u, v in zip(r[i+1:], row[i+1:])]
        prev = x
    sol = [None] * n
    for i in reversed(range(n)):
        row = rows[i]
        v = row[-1] - sum((row[j] * sol[j] for j in range(i + 1, n)), 0)
        sol[i] = Fraction(v, row[i])
    return sol


def exact_program(mode, support, enforce_bounds=True):
    """Recover rational coefficients on a support and certify every coordinate."""
    triples = list(dict.fromkeys(tuple(map(int, r)) for r in support))
    if len(triples) == 0:
        return None
    taps = [[t[1] for t in bank] for bank in mode['banks']]
    target = np.asarray(mode['target'], dtype=object)
    # Pick a small nonsingular subsystem using the field arithmetic.
    best = -1
    for p in dict.fromkeys([P, 100000037, 67108859]):
        basis = columns([mod_array(b, p) for b in taps], triples, p)
        _, piv, ids = echelon(basis.T, p=p, reduced=False)
        if len(ids) > best:
            pivots, idx, best = piv, ids, len(ids)
        if best == len(triples):
            break
    if len(idx) == 0:
        return None
    rows = idx.tolist()
    triples = [triples[t] for t in rows]
    coords = list(zip(*[a.tolist() for a in np.unravel_index(pivots, target.shape)]))
    x, y, z = taps
    mat = [[x[i][u] * y[j][v] * z[k][w] for i, j, k in triples] for u, v, w in coords]
    sol = solve_square(mat, [target[pos] for pos in coords])
    if sol is None:
        return None
    factors = [(*t, f.numerator, f.denominator) for t, f in zip(triples, sol) if f]
    if not 1 <= len(factors) <= mode['limit']:
        return None
    if enforce_bounds and any(max(abs(a), b) >= 2**127 for _, _, _, a, b in factors):
        return None
    den = math.lcm(*(f[-1] for f in factors))
    rem = target * den
    for i, j, k, a, b in factors:
        xy = np.multiply.outer(np.asarray(x[i], dtype=object), np.asarray(y[j], dtype=object))
        rem -= np.multiply.outer(xy * (a * (den // b)), np.asarray(z[k], dtype=object))
    if rem.any():
        return None
    return factors
