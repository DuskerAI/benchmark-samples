"""Meet in the middle for ambiguous sets of stencil evaluation nodes."""
import itertools
import math

import numpy as np

import field
from field import echelon, norm, invert


def subproducts(mats, start, k):
    # Produce vector products indexed by increasing k-tuples. By grouping
    # by the last index, each step is just a matrix times many vectors.
    n = len(mats)
    vec = start.reshape(1, -1)
    coeff = np.empty((1, 0), dtype=np.int32)
    for j in range(1, k + 1):
        count = n - k + j
        size = math.comb(count, j)
        out = np.empty((size, len(start)), dtype=np.int64)
        indices = np.empty((size, j), dtype=np.int32)
        for i in range(j - 1, count):
            a, b = math.comb(i, j), math.comb(i + 1, j)
            indices[a:b, :-1] = coeff[:b-a]
            indices[a:b, -1] = i
            out[a:b] = vec[:b-a] @ mats[i].T % field.P
        vec, coeff = out, indices
    return vec, coeff


def fingerprint(v, projection):
    flat = norm((v @ projection) % field.P)
    return flat[:, 1] * field.P + flat[:, 2]


def product_batches(mats, start, k, cap=1200000):
    """Stream lexicographic blocks so unusually large pools fit in memory."""
    end = len(mats)
    while math.comb(end, k) > cap:
        end -= 1
    yield subproducts(mats[:end], start, k)
    for last in range(end, len(mats)):
        rest = mats[last] @ start % field.P
        for vec, index in product_batches(mats[:last], rest, k - 1, cap):
            yield vec, np.column_stack((index, np.full(len(index), last, dtype=np.int32)))


def selections(a, ids, start, goals, k, rng):
    """Find k factors whose product times start is one of the given rays."""
    n = len(ids)
    left = (k + 1) // 2
    right = k - left
    # Only the first n-right positions can occur in the left tuple.
    A = a.inv[ids[:n-right]]
    B = a.mult[ids[left:]]
    proj = rng.integers(field.P, size=(len(start), 3))
    for vec, ind in product_batches(A, start, left):
        key = fingerprint(vec, proj)
        order = key.argsort()
        seq = key[order]
        for target in goals:
            for vals, oth in product_batches(B, target, right):
                val = fingerprint(vals, proj)
                loc = np.searchsorted(seq, val)
                loc[loc == len(seq)] = len(seq) - 1
                which = np.flatnonzero(seq[loc] == val)
                hi = np.searchsorted(seq, val[which], side='right')
                for i, end in zip(which.tolist(), hi.tolist()):
                    for j in order[loc[i]:end]:
                        if ind[j, -1] < oth[i, 0]+left:
                            yield (*ind[j].tolist(), *(oth[i] + left).tolist())


def constrained_picks(alg, a, c, ic, base_values, transform, ids, k, root_count, rng):
    # Replacing a non-root node multiplies every root's folded
    # polynomial by the ratio of two linear polynomials. These factors
    # are the inverse evaluation elements, up to a common unit.
    n = alg.n
    ref = base_values @ transform.T % field.P
    constraints = []
    if root_count < n-1:
        start = a.inv[ids[0]] @ ref[root_count] % field.P
        goals = (a.inv[ids[0]] @ c.v[ic] % field.P)[None, :]
        constraints.append((start, goals))
    # The non-root directions may all coincide. Each root then has a
    # two-dimensional ideal. Its tap belongs to this same ideal for all
    # candidate subsets of the non-root nodes.
    for row in ref[:root_count]:
        mat = (row @ alg.maps.reshape(n, -1) % field.P).reshape(n, n)
        _, pivots, rows = echelon(mat)
        basis = mat[:, pivots]
        rays = c.v[c.rank == len(rows)]
        coeff = rays[:, rows] @ invert(basis[rows]).T % field.P
        valid = rays[(coeff @ basis.T % field.P == rays).all(axis=1)]
        if not len(valid):
            return
        constraints.append((row, valid))

    def selectivity(pair):
        x, goals = pair
        ex, _ = subproducts(a.inv[ids[:25]], x, min(3, k))
        key = fingerprint(ex, rng.integers(field.P, size=(n, 3)))
        return len(goals) * len(key) / len(np.unique(key))

    constraints.sort(key=selectivity)
    for i in ids[:k]:
        constraints = [(a.mult[i] @ x % field.P, goals) for x, goals in constraints]
    stream = selections(a, ids, *constraints[0], k, rng)
    checks = []
    for x, goals in constraints[1:]:
        proj = rng.integers(field.P, size=(n, 3))
        checks.append((x, proj, fingerprint(goals, proj)))
    while chunk := list(itertools.islice(stream, 4096)):
        batch = np.asarray(chunk)
        for x, proj, keys in checks:
            y = np.broadcast_to(x, (len(batch), n))
            for j in batch.T:
                y = (a.inv[ids[j]] @ y[:, :, None])[:, :, 0] % field.P
            batch = batch[np.isin(fingerprint(y, proj), keys)]
            if not len(batch):
                break
        yield from batch.tolist()
