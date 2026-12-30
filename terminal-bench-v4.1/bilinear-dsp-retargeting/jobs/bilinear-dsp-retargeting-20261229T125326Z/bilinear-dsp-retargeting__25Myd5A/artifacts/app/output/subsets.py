"""Product filtering when a stencil has extra compatible nodes."""

from itertools import combinations, islice
from math import comb
import numpy as np

from modlin import solve, unit_rows, key


def partial_products(ops, base, k, p):
    # Compute projective products in batches and hash their coordinates.
    if k == 0:
        it = iter([()])
    else:
        it = combinations(range(len(ops)), k)
    weight = np.array([5683763, 83264081, 64835983, 376583, 5250281, 73229, 454877,
                       92925223], np.int64)[:len(base)]
    while group := list(islice(it, 8192)):
        x = np.broadcast_to(base, (len(group), len(base)))
        for ii in np.asarray(group, dtype=np.int64).T:
            x = (ops[ii] @ x[:, :, None])[:, :, 0] % p
        yield group, unit_rows(x, p) @ weight


def meet(values, inverses, need, factor, target, p):
    # For S = I union J check
    # factor * product(values[I]) ~ target * product(inverses[J]).
    # Hash collisions just generate extra candidates to be checked.
    m = len(values)
    mid = m//2
    for k in range(max(0, need + mid - m), min(need, mid) + 1):
        r = need - k
        left = (values[:mid], factor, k)
        right = (inverses[mid:], target, r)
        swap = comb(mid, k) > comb(m - mid, r)
        if swap:
            left, right = right, left
        codes = []
        options = []
        for group, code in partial_products(*left, p):
            codes.append(code)
            options.extend(group)
        codes = np.concatenate(codes)
        order = np.argsort(codes)
        codes = codes[order]
        for group, code in partial_products(*right, p):
            start = np.searchsorted(codes, code)
            end = np.searchsorted(codes, code, side='right')
            for i in np.flatnonzero(start < end):
                for j in order[start[i]:end[i]]:
                    u, v = options[j], group[i]
                    if swap:
                        u, v = v, u
                    yield u + tuple(mid + v0 for v0 in v)


def subsets(alg, order, common, pairs, roots, target, need):
    """Select compatible interpolation nodes, including all given roots."""
    if comb(len(common), need) <= 20:
        yield from combinations(common, need)
        return
    n, p = alg.n, alg.p
    a, b, c = order
    # First make a reference interpolation (its folded vectors need
    # not be available as taps). Switching one non-root node from s
    # to t multiplies the common product by (X-t)/(X-s).
    ix = common[:need] + [i for i, j in roots]
    iy = [pairs[i] for i in common[:need]] + [j for i, j in roots]
    mat = (alg.taps[a][ix, :, None]*alg.taps[b][iy, None, :] % p).reshape(-1, n*n).T
    result = solve(mat, alg.t.transpose(order).reshape(n*n, n), p)
    if result is None:
        return
    folded = result @ alg.chart[c] % p
    ops = alg.operators(alg.inv[a][common])
    inverses = alg.maps[a][common]
    factor = ops[0] @ folded[0] % p
    targets = [target]
    # At a selected root the corresponding folded tap omits precisely
    # that root from the product. It adds information when the common
    # product by itself has multiplication rank one.
    best = None
    for pos, (r, _) in enumerate(roots):
        u, v = alg.inv[a][common[:2]]
        w = alg.maps[a][r]
        wu, wv = w @ u % p, w @ v % p
        j = wu.argmax()
        linear = (wu[j]*v - wv[j]*u) % p
        images = alg.h[c] @ alg.operators(linear).T % p
        choices = np.flatnonzero(np.all(unit_rows(images, p) == target, axis=1))
        if not len(choices):
            return
        if best is None or len(choices) < len(best[0]):
            best = (choices, pos)
    if best is not None and (len(roots) == n - 1 or len(best[0]) == 1):
        choices, pos = best
        targets = alg.h[c][choices]
        factor = folded[need + pos]
    for op in inverses[:need]:
        factor = op @ factor % p
    for goal in targets:
        for sel in meet(ops, inverses, need, factor, goal, p):
            yield [common[i] for i in sel]
