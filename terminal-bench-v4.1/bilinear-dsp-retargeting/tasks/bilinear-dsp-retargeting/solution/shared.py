"""Recover repeated prefilters and multi-driver buses without assuming rank additivity."""

from itertools import combinations

import numpy as np

from linear import P, inverse, pivots


def dual_basis(matrix, a, b):
    # Restrict the two banks to the row and column spaces. For a minimal
    # decomposition, the two selected bases pair diagonally under the inverse.
    cols, _, _ = pivots(matrix)
    rank = len(cols)
    if not rank:
        return []
    rows, _, _ = pivots(matrix[:, cols].T)
    inv = inverse(matrix[rows][:, cols])
    left = a[:, rows] @ inv.T % P
    right = b[:, cols] @ inv % P
    ia = np.flatnonzero((left @ matrix[:, cols].T % P == a).all(axis=1))
    ib = np.flatnonzero((right @ matrix[rows] % P == b).all(axis=1))
    valid = left[ia] @ b[ib][:, cols].T % P != 0

    def choose(x, y, need):
        if not need:
            return []
        if len(x) < need or len(y) < need:
            return None
        for off, i in enumerate(x[: len(x) - need + 1]):
            others = y[~valid[i, y]]
            if len(others) < need - 1:
                continue
            for j in y[valid[i, y]]:
                rest = x[off + 1 :]
                tail = choose(rest[~valid[rest, j]], others, need - 1)
                if tail is not None:
                    return [(ia[i], ib[j])] + tail
        return None

    return choose(np.arange(len(ia)), np.arange(len(ib)), rank)


def singles(t, b, c):
    # Rank-one slices in the row span reveal duals of single-use taps.
    d = len(t)
    rows = t.reshape(d, -1)
    cols, reduced, op = pivots(rows)
    if len(cols) != d:
        return []
    rng = np.random.default_rng(97)
    v = rng.integers(1, P, size=(rows.shape[1], 2))
    v[cols] = (v[cols] - reduced @ v) % P
    ok = np.ones((len(b), len(c)), dtype=bool)
    for direction in v.T:
        ok &= (b @ direction.reshape(t.shape[1:]) % P @ c.T % P) == 0
    result = []
    for i, j in zip(*np.nonzero(ok)):
        ray = np.outer(b[i], c[j]).ravel() % P
        coeff = ray[cols] @ op % P
        if np.array_equal(coeff @ rows % P, ray):
            result.append(coeff)
    return result


def repeated(t, a, b, c, k):
    dual = singles(t, b, c)
    if len(dual) < 2:
        return None
    # A repeated tap vanishes against all single-use duals, while a single
    # tap has exactly one nonzero coordinate in this partial dual frame.
    support = np.flatnonzero(np.count_nonzero(a @ np.array(dual).T % P, axis=1) <= 1)
    if len(support) != len(t):
        return None
    transform = inverse(a[support].T)
    if transform is None:
        return None
    matrices = (transform @ t.reshape(len(t), -1) % P).reshape(t.shape)
    terms = []
    for i, matrix in zip(support, matrices):
        pairs = dual_basis(matrix, b, c)
        if not pairs:
            return None
        terms.extend((i, j, h) for j, h in pairs)
    if len(terms) <= k:
        return terms


def drivers(t, a, b, c, k):
    # Three bus directions. Cancelling a heavily populated bus leaves a
    # rank-deficient matrix even if the other two buses are both present.
    d = len(a[0])
    directions = np.cross(c, [31, 79, 23]) % P
    matrices = (directions @ t.reshape(3, -1) % P).reshape(-1, d, d)
    hits = [i for i, m in enumerate(matrices) if len(pivots(m)[0]) < d]
    for h, j in combinations(hits, 2):
        for third in range(len(c)):
            ids = [h, j, third]
            inv = inverse(c[ids].T)
            if inv is None:
                continue
            layers = (inv @ t.reshape(3, -1) % P).reshape(3, d, d)
            if sum(len(pivots(m)[0]) for m in layers) > k:
                continue
            terms = []
            for i, m in zip(ids, layers):
                pairs = dual_basis(m, a, b)
                if not pairs:
                    break
                terms.extend((i, x, y) for x, y in pairs)
            else:
                return terms


def shared(target, banks, k):
    small = int(np.argmin(target.shape))
    for lead in range(3):
        perm = [lead, (lead + 1) % 3, (lead + 2) % 3]
        t = target.transpose(perm) % P
        a, b, c = [banks[i] % P for i in perm]
        if lead == small:
            terms = drivers(t, b, c, a, k) if len(t) == 3 else None
        else:
            terms = repeated(t, a, b, c, k)
        if terms:
            order = np.argsort(perm)
            return [tuple(row[j] for j in order) for row in terms]
