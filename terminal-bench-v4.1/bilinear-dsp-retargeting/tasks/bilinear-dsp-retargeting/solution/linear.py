"""Small integer projective systems. A prime is used only to shortlist supports."""

from fractions import Fraction
from math import gcd, lcm, prod

import numpy as np

P = 1_000_003
MAX_GAIN = (1 << 127) - 1


def instruction(taps, gain):
    if 0 < abs(gain.numerator) <= MAX_GAIN and gain.denominator <= MAX_GAIN:
        return [*map(int, taps), int(gain.numerator), int(gain.denominator)]


def primitive(target, banks):
    """Remove common factors before either modular or numerical analysis."""
    for axis, bank in enumerate(banks):
        view = np.moveaxis(target, axis, 0)
        for j, column in enumerate(bank.T):
            common = gcd(*column)
            if common > 1:
                common = gcd(common, *view[j].flat)
                if common > 1:
                    column //= common
                    view[j] //= common
    unit = gcd(*target.flat) or 1
    target //= unit
    scales = []
    for bank in banks:
        factors = [gcd(*row) for row in bank]
        bank //= np.array(factors, dtype=object)[:, None]
        scales.append(factors)
    return unit, scales


def residues(values):
    # Reduce Python integers *before* crossing the fixed-width boundary.
    return np.asarray(values % P, dtype=np.int64)


def normal(rows):
    """Canonical row directions, preserving zero rows."""
    a = residues(rows)
    flat = a.reshape(-1, a.shape[-1])
    piv = flat[np.arange(len(flat)), (flat != 0).argmax(axis=1)]
    powers = np.ones_like(piv)
    k = P - 2
    while k:
        if k & 1:
            powers = powers * piv % P
        piv = piv * piv % P
        k >>= 1
    return (flat * powers[:, None] % P).reshape(a.shape)


def key(row):
    return normal(row).tobytes()


def pivots(rows):
    """Gauss-Jordan reduction with the row operations carried alongside."""
    n, m = rows.shape
    a = np.column_stack((rows % P, np.eye(n, dtype=np.int64)))
    cols = []
    for j in range(m):
        i = len(cols)
        if i == n:
            break
        nz = np.flatnonzero(a[i:, j])
        if not len(nz):
            continue
        r = i + nz[0]
        v = a[r] * pow(int(a[r, j]), -1, P) % P
        a[r] = a[i]
        a = (a - a[:, j, None] * v) % P
        a[i] = v
        cols.append(j)
    return cols, a[:, :m], a[:, m:]


def inverse(a):
    cols, _, op = pivots(a)
    if len(cols) == len(a):
        return op
    return None


def fit(target, banks, taps, unit, scales):
    """Solve independent equations by fraction-free elimination; check all coordinates."""
    k = len(taps)
    vs = [bank[ids] for bank, ids in zip(banks, np.array(taps).T)]
    rows = (vs[0][:, :, None, None] * vs[1][:, None, :, None] * vs[2][:, None, None, :]).reshape(k, -1)
    images = residues(rows)
    cols, _, op = pivots(images)
    if len(cols) != k:
        return None
    goal = residues(target.ravel())
    coefs = goal[cols] @ op % P
    if not np.array_equal(coefs @ images % P, goal):
        return None
    a = np.column_stack((rows[:, cols].T, target.ravel()[cols]))
    last = 1
    for j in range(k - 1):
        if not a[j, j]:
            i = j + 1 + np.flatnonzero(a[j + 1 :, j])[0]
            a[[j, i]] = a[[i, j]]
        sub = a[j + 1 :, j + 1 :]
        sub[:] = (sub * a[j, j] - a[j + 1 :, j, None] * a[j, j + 1 :]) // last
        last = a[j, j]
    weights = [None] * k
    for i in reversed(range(k)):
        rhs = a[i, k] - sum(a[i, j] * weights[j] for j in range(i + 1, k))
        weights[i] = Fraction(rhs, a[i, i])
    common = lcm(*(w.denominator for w in weights))
    scaled = np.array([int(w * common) for w in weights], dtype=object)
    if not np.array_equal(scaled @ rows, target.ravel() * common):
        return None
    program = []
    for t, w in zip(taps, weights):
        if w:
            scale = prod(s[i] for s, i in zip(scales, t))
            slot = instruction(t, w * unit / scale)
            if slot is None:
                return None
            program.append(slot)
    return program
