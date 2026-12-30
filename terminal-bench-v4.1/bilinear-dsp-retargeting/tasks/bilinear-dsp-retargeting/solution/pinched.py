"""Stencils where almost every root of a split modulus is a live tap."""

from collections import defaultdict
from itertools import product

import numpy as np

from linear import P, inverse, key, normal, pivots


def root_frames(t, bank):
    # Converting a root evaluation through a nonsingular pairing exposes
    # its rank-one slice. Its two rays identify the same root in both banks.
    n = len(t)
    for seed in range(2, 2 * n + 4):
        pair = inverse(t @ np.array([pow(seed, j, P) for j in range(n)]) % P)
        if pair is not None:
            break
    if pair is None:
        return {}
    coords = bank @ pair.T % P
    matrices = (coords @ t.transpose(1, 0, 2).reshape(n, -1) % P).reshape(-1, n, n)
    roots = {}
    for i, m in enumerate(matrices):
        if len(pivots(m)[0]) == 1:
            roots[key(m[m.any(axis=1).argmax()])] = i
    return roots


def paired_inputs(a, b):
    # The two nonsingular input calibrations have been expressed in their
    # root frames. Corresponding evaluations now differ by diagonal scaling.
    ia, ib = [np.flatnonzero(np.all(x != 0, axis=1)) for x in (a, b)]
    reciprocal = np.array([[pow(int(z), -1, P) for z in v] for v in a[ia]])
    buckets = defaultdict(list)
    for i, inv in zip(ia, reciprocal):
        for j, ray in zip(ib, normal(b[ib] * inv)):
            buckets[ray.tobytes()].append((i, j))
    if not buckets:
        return []
    return max(buckets.values(), key=len)


def grids(x, y, ratios):
    # In root coordinates the remaining matrix is diagonal D. For n ordinary
    # nodes its two n-element evaluation bases must be dual for inv(D).
    # Normalize by the ray of the first root (now infinity). The other
    # coordinates are proportional to 1/(u-u_i), with u=x0/x1. Therefore
    # (u-v) x(u)^T inv(D) y(v) is a difference F(u)-F(v). Hash F against
    # one fixed evaluation rather than enumerating subsets of the table.
    n = len(ratios) + 1
    x, y = normal(x), normal(y)
    u = np.array([pow(int(row[1]), -1, P) for row in x])
    features = (x * ((u - u[0])[:, None]) % P) * y[0] % P
    choices = [[(-pow(int(r), -1, P), j) for j, r in options] for options in ratios]
    for group in product(*choices[:-1]):
        rows = [group + (q,) for q in choices[-1]]
        weights = np.array([[*(w for w, _ in row), 1] for row in rows])
        labels = weights @ features.T % P
        values = np.sort(labels, axis=1)
        for i, j in zip(*np.where(values[:, n - 1 :] == values[:, : 1 - n])):
            match = np.flatnonzero(labels[i] == values[i, j])
            if len(match) == n:
                yield [index for _, index in rows[i]], match


def collapsed(target, banks):
    n = len(target)
    for z in range(3):
        order = [(z + 1) % 3, (z + 2) % 3, z]
        t = target.transpose(order) % P
        a, b, c = [banks[i] % P for i in order]
        ea = root_frames(t, a)
        if len(ea) != n - 1:
            continue
        eb = root_frames(t.swapaxes(0, 1), b)
        if ea.keys() != eb.keys():
            continue
        # The missing root in the input tables occurs as the common fold on
        # the output side. Obtain the last two rays by contracting this tap.
        extra_a = root_frames(t.transpose(2, 1, 0), c)
        extra_b = root_frames(t.transpose(2, 0, 1), c)
        if len(extra_a) != 1 or len(extra_b) != 1:
            continue
        va, last = next(iter(extra_a.items()))
        vb, other = next(iter(extra_b.items()))
        if last != other:
            continue
        left = [ea[r] for r in ea]
        right = [eb[r] for r in ea]
        ai = inverse(np.vstack((a[left], np.frombuffer(va, dtype=np.int64))))
        bi = inverse(np.vstack((b[right], np.frombuffer(vb, dtype=np.int64))))
        if ai is None or bi is None:
            continue
        reduced = (ai.T @ t.reshape(n, -1) % P).reshape(t.shape)
        diagonal = np.einsum("ijk,ji->ik", reduced, bi) % P
        ci = inverse(diagonal)
        if ci is None:
            continue
        folds = normal(c @ ci)
        ratios = [[] for _ in range(n - 1)]
        for j, v in enumerate(folds):
            nz = np.flatnonzero(v)
            if len(nz) == 2 and nz[-1] == n - 1:
                ratios[nz[0]].append((j, v[-1]))
        if not all(ratios):
            continue
        a, b = a @ ai % P, b @ bi % P
        pairs = paired_inputs(a, b)
        if len(pairs) < n:
            continue
        ix, iy = zip(*pairs)
        for ids, nodes in grids(a[list(ix)], b[list(iy)], ratios):
            slots = list(zip(left, right, ids)) + [(*pairs[i], last) for i in nodes]
            perm = np.argsort(order)
            yield [tuple(row[h] for h in perm) for row in slots]
