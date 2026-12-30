"""Retrieve simultaneous rational interpolation supports without finding the bases."""

from collections import defaultdict
from itertools import combinations

import numpy as np

from linear import P, inverse, key, normal, pivots


def bundles(t, taps, outputs, pairing):
    # In R[z]/m the inverse pairing sends evaluation at u to a unit times
    # d_u=(m(z)-m(u))/(z-u). The interpolation output h_u is proportional
    # to G*d_u whenever m(u)!=0, with G the *same* node polynomial for all u.
    coords = taps @ pairing.T % P
    slices = (coords @ t.transpose(1, 0, 2).reshape(len(t), -1) % P).reshape(-1, len(t), len(t))
    buckets = defaultdict(dict)
    exceptions = {}
    for i, mat in enumerate(slices):
        solve = inverse(mat.T)
        if solve is None:
            # A node on the modulus is a zero divisor and gives a rank-one slice.
            if len(pivots(mat)[0]) == 1:
                exceptions[key(mat[mat.any(axis=1).argmax()])] = i
            continue
        for k, ray in enumerate(normal(outputs @ solve.T)):
            buckets[ray.tobytes()][k] = i
    groups = defaultdict(list)
    for mapping in buckets.values():
        if len(mapping) >= len(t) + 1:
            groups[tuple(sorted(mapping))].append(mapping)
    return groups, exceptions


def supports(aa, bb, rare, k):
    # A common direction identifies a pool, not necessarily one interpolation
    # grid. On a quotient of small residual rank several grids can overlap.
    for group, lefts in aa.items():
        for right in bb.get(group, ()):
            for left in lefts:
                regular = [(left[j], right[j]) for j in group]
                for count in range(max(0, k - len(group)), len(rare) + 1):
                    for roots in combinations(rare, count):
                        for nodes in combinations(regular, k - count):
                            yield nodes + roots


def stencil(target, banks):
    n = len(target)
    k = 2 * n - 1
    # Try each bank as the synthesis side. A generic pairing identifies the
    # other two spaces with their duals; it need not be the algebra's identity.
    for z in range(3):
        perm = [(z + 1) % 3, (z + 2) % 3, z]
        a, b, c = [banks[i] % P for i in perm]
        t = target.transpose(perm) % P
        for seed in range(2, 2 * n + 4):
            pairing = inverse(t @ np.array([pow(seed, i, P) for i in range(n)]) % P)
            if pairing is not None:
                break
        if pairing is None:
            continue
        aa, ea = bundles(t, a, c, pairing)
        bb, eb = bundles(t.swapaxes(0, 1), b, c, pairing.T)
        rare = [(ea[r], eb[r]) for r in ea if r in eb]
        lookup = {row.tobytes(): i for i, row in enumerate(normal(c))}
        for pairs in supports(aa, bb, rare, k):
            products = np.array([np.outer(a[i], b[j]).ravel() % P for i, j in pairs])
            cols, _, op = pivots(products)
            if len(cols) < k:
                continue
            solved = op.T @ t.reshape(-1, n)[cols] % P
            if not np.array_equal(products.T @ solved % P, t.reshape(-1, n)):
                continue
            indices = [lookup.get(row.tobytes()) for row in normal(solved)]
            if None not in indices:
                order = np.argsort(perm)
                yield [tuple((i, j, h)[u] for u in order) for (i, j), h in zip(pairs, indices)]
