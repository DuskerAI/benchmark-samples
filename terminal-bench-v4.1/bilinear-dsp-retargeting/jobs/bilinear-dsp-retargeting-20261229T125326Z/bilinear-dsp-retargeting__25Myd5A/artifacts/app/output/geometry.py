"""Small projective point and subspace operations for the block families."""

import numpy as np

from modlin import key, unit_rows, rref


def through(points, centers, p, minimum=1):
    """For each center, find lines through it with >=2 other points.

    Project from the center. A line through it becomes a single
    projective direction, so equal directions can be found by sorting.
    """
    n, dim = points.shape
    if n < 2:
        return
    for ci, c in enumerate(centers):
        if not c.any():
            continue
        i = c.argmax()
        diff = (c[i]*points - points[:, i:i + 1]*c) % p
        idx = np.flatnonzero(np.any(diff, axis=1))
        if len(idx) < 2:
            continue
        u = unit_rows(diff[idx], p)
        # Hash a normalized vector, using an integer dot product.
        code = u @ _hash[:dim]
        order = np.argsort(code)
        code = code[order]
        equal = np.flatnonzero(code[:-1] == code[1:])
        if len(equal) < minimum:
            continue
        groups = {}
        for pos in np.union1d(equal, equal + 1):
            k = order[pos]
            groups.setdefault(tuple(u[k]), []).append(int(idx[k]))
        lines = [tuple(g) for g in groups.values() if len(g) >= 2]
        if len(lines) >= minimum:
            yield ci, lines


_hash = np.random.default_rng(79555165).integers(1, 2**30, 20)


def span_rows(rows, p):
    b, piv = rref(rows, p)
    return b[:len(piv)], piv


def intersection(u, v, x, y, p):
    s = np.cross(u, v) % p
    t = np.cross(x, y) % p
    return key(np.cross(s, t) % p, p)
