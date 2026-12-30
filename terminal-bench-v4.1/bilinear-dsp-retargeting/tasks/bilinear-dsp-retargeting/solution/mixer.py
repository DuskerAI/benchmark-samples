"""Exterior lift of the short axis of an overcomplete mixer."""

from itertools import combinations
from math import comb

import numpy as np
from scipy.optimize import linear_sum_assignment

from linear import P, normal, pivots, residues


def exterior(p):
    q = p // 2
    sets = list(combinations(range(p), q))
    mats = np.zeros((p, len(sets), len(sets)))
    for i, u in enumerate(sets):
        for j, v in enumerate(sets):
            if set(u).isdisjoint(v):
                (k,) = set(range(p)).difference(u, v)
                inv = k + sum(x > y for x in u for y in v)
                mats[k, i, j] = (-1) ** inv
    return mats


def matches(null, bank, wedge):
    # Each null vector kills the whole wedge image of each true pair.
    h = len(wedge[0])
    space = null.reshape(len(null), bank.shape[1], h)
    block = np.einsum("ndh,id->inh", space, bank)
    # Screen with a few null vectors, then check the survivors against
    # the remainder. On sparse targets the first few may miss whole axes.
    error = np.einsum("inh,khj->iknj", block[:, :4], wedge, optimize=True)
    i, k = np.nonzero(np.linalg.norm(error, axis=(2, 3)) < 1e-8)
    return [(x, y) for x, y in zip(i, k)
            if len(null) <= 4 or np.linalg.norm(block[x, 4:] @ wedge[y]) < 1e-8]


def saturated(lift, a, b, k, h, rank):
    # No null vector! The k rank-r summands now tile a square invertible
    # operator. Pull back a candidate pair through its inverse. Between
    # distinct real slots the resulting h x h matrix must map an r-plane
    # into an (h-r)-plane. Since 2r > h this forces singularity.
    inv = np.linalg.inv(lift).reshape(b.shape[1], h, a.shape[1], h)
    partial = np.einsum("iujv,aj->aiuv", inv, a, optimize=True)
    quality = np.empty((len(a), len(b)))
    for start in range(0, len(a), 10):
        blocks = np.einsum("aiuv,bi->abuv", partial[start : start + 10], b, optimize=True)
        sv = np.linalg.svd(blocks, compute_uv=False)
        quality[start : start + 10] = sv[:, :, 2 * (h - rank)] / sv[:, :, 0]
    # Each active ray has k-1 independent witnesses to that rank bound.
    # Select by the gap across the catalogue, not an absolute SVD cutoff.
    ia = np.argsort(np.partition(quality, k - 2, axis=1)[:, k - 2])[:k]
    ib = np.argsort(np.partition(quality, k - 2, axis=0)[k - 2])[:k]
    i, j = linear_sum_assignment(quality[np.ix_(ia, ib)], maximize=True)
    return list(zip(ia[i], ib[j]))


def unit_rows(bank):
    # Bound the ratios before converting even a single entry to float.
    rows = np.asarray(bank / np.max(abs(bank), axis=1, keepdims=True), dtype=float)
    return rows / np.linalg.norm(rows, axis=1, keepdims=True)


def mixer(target, banks, k):
    small = int(np.argmin(target.shape))
    perm = [(small + 1) % 3, (small + 2) % 3, small]
    t = target.transpose(perm)
    a, b, c = [unit_rows(banks[i]) for i in perm]
    d, _, p = t.shape
    w = exterior(p)
    h = w.shape[1]
    scaled = np.asarray(t / np.max(abs(t)), dtype=float)
    lift = np.einsum("ijk,kuv->iujv", scaled, w).reshape(d * h, d * h)
    rank = comb(p - 1, p // 2)
    slack = d * h - k * rank
    if slack:
        u, _, vh = np.linalg.svd(lift)
        wedge = np.einsum("ik,kuv->iuv", c, w)
        left = matches(u[:, -slack:].T, a, wedge)
        right = matches(vh[-slack:], b, wedge)
        # The short direction can have several drivers. Keep whole pairs
        # from one side, and solve for the opposite side rather than guessing
        # how two groups with the same direction should be matched.
        common = {j for i, j in left} & {j for i, j in right}
        left = [(i, j) for i, j in left if j in common]
        right = [(i, j) for i, j in right if j in common]
        if len(left) == len(right) == len(common) == k:
            # With unique matches recover the short rays from the two
            # long factors, even when catalogue directions almost coincide.
            partners = {j: i for i, j in right}
            pairs = [(i, partners[j]) for i, j in left]
        elif len(left) == k:
            pairs = left
            perm = [perm[0], perm[2], perm[1]]
        else:
            pairs = right
            perm = [perm[1], perm[2], perm[0]]
    else:
        pairs = saturated(lift, a, b, k, h, rank)
    if len(pairs) != k:
        raise ValueError("mixer support not identified")
    raw = [residues(banks[i]) for i in perm]
    products = np.array([np.outer(raw[0][i], raw[1][j]).ravel() % P for i, j in pairs])
    cols, _, op = pivots(products)
    if len(cols) != k:
        raise ValueError("dependent mixer support")
    matrix = target.transpose(perm).reshape(-1, raw[2].shape[1])
    third = normal(op.T @ residues(matrix[cols]))
    lookup = {v.tobytes(): j for j, v in enumerate(normal(raw[2]))}
    order = np.argsort(perm)
    return [tuple((i, j, lookup[v.tobytes()])[u] for u in order) for (i, j), v in zip(pairs, third)]
