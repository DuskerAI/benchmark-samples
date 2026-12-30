"""Recover and certify gains over the rationals for a chosen support."""

from fractions import Fraction
from math import gcd, lcm
import numpy as np

from modlin import rref, residues


def eliminate(aug):
    """Fraction-free elimination followed by rational back substitution."""
    n = len(aug)
    den = 1
    for i in range(n):
        if not aug[i][i]:
            k = next(j for j in range(i + 1, n) if aug[j][i])
            aug[i], aug[k] = aug[k], aug[i]
        row = aug[i]
        for v in aug[i + 1:]:
            f = v[i]
            v[i + 1:] = [(row[i]*a - f*b)//den for a, b in zip(v[i + 1:], row[i + 1:])]
        den = row[i]
    ans = [None]*n
    for j in range(n - 1, -1, -1):
        row = aug[j]
        num = row[-1] - sum(row[i]*ans[i] for i in range(j + 1, n))
        ans[j] = Fraction(num, row[j])
    return ans


def realize(mode, support, oversized=None):
    """Pick a nonsingular minor, solve there, and check all coordinates."""
    support = list(dict.fromkeys(support))
    if not support:
        return None
    t = np.asarray(mode['target'], dtype=object).ravel()
    if not t.any() and mode['limit'] >= 2:
        return [[*support[0], 1, 1], [*support[0], -1, 1]]
    # Remove scalar factors before pivoting. Restore them in the
    # gains after verifying the sum with primitive integer columns.
    scales = [1] * len(support)
    factors = []
    for bank, ids in zip(mode['banks'], zip(*support)):
        rows = []
        for j, i in enumerate(ids):
            vector = bank[i][1]
            div = gcd(*vector)
            rows.append([v // div for v in vector])
            scales[j] *= div
        factors.append(np.array(rows, dtype=object))
    a, b, c = factors
    cols = (a[:, :, None, None]*b[:, None, :, None]*c[:, None, None, :]).reshape(len(a), -1)
    # Try a second modulus if the chosen minor loses rank.
    best = None
    for p in (100000007, 100000037, 100000039):
        mod = residues(cols, p)
        _, rows = rref(mod, p)
        if best is None or len(rows) > len(best[0]):
            best = rows, mod, p
        if len(rows) == len(support):
            break
    rows, mod, p = best
    if not rows:
        return None
    if len(rows) != len(support):
        _, piv = rref(mod[:, rows].T, p)
        cols = cols[piv]
        support = [support[i] for i in piv]
        scales = [scales[i] for i in piv]
    aug = np.column_stack((cols[:, rows].T, t[rows])).tolist()
    gains = eliminate(aug)
    den = lcm(*(v.denominator for v in gains))
    ints = [v.numerator*(den//v.denominator) for v in gains]
    if not np.array_equal(np.asarray(ints, dtype=object) @ cols, t*den):
        return None
    gains = [v / scale for v, scale in zip(gains, scales)]
    too_big = [term for term, v in zip(support, gains)
               if max(abs(v.numerator), v.denominator) >= 1 << 127]
    if too_big:
        if oversized is not None:
            oversized.update(too_big)
        return None
    program = [[*term, v.numerator, v.denominator] for term, v in zip(support, gains) if v]
    return program if 0 < len(program) <= mode['limit'] else None
