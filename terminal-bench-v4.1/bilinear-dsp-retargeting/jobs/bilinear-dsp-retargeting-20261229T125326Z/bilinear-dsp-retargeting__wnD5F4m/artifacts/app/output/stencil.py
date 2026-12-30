"""Recover interpolation nodes from the multiplication algebra of a stencil."""
import itertools
import math

import numpy as np

import field
from field import invert, batch_inverse, norm, mod_array, line_groups, keys, lookup, echelon
from products import constrained_picks


class Algebra:
    def __init__(self, T, rng):
        n = T.shape[0]
        self.n = n
        for _ in range(10):
            x, y, z = rng.integers(field.P, size=(3, n))
            a = np.einsum('ijk,i->jk', T, x) % field.P
            b = np.einsum('ijk,j->ik', T, y) % field.P
            c = T @ z % field.P
            ai, bi, ci = map(invert, (a, b, c))
            if ai is not None and bi is not None and ci is not None:
                break
        else:
            raise ValueError('singular stencil algebra')
        # Work in the third input's coordinates and make z the identity.
        # The three tap maps send the duals to elements of the same
        # algebra, up to multiplication by a fixed unit on each axis.
        self.unit = z
        self.transforms = (bi, ai, bi @ c % field.P @ ai.T % field.P)
        coeff = (ci @ b) % field.P
        maps = coeff.T @ T.transpose(1, 0, 2).reshape(n, -1) % field.P
        self.maps = bi @ maps.reshape(n, n, n) % field.P

    def taps(self, bank, axis, rng):
        t = Points()
        t.v = norm(bank @ self.transforms[axis].T % field.P)
        n = self.n
        t.mult = (t.v @ self.maps.reshape(n, -1) % field.P).reshape(-1, n, n)
        t.inv, t.rank = batch_inverse(t.mult)
        t.units = np.flatnonzero(t.rank == n)
        t.roots = {t.v[i].tobytes(): int(i) for i in np.flatnonzero(t.rank == 1)}
        invpts = norm(t.inv[t.units] @ self.unit % field.P)
        lines = line_groups(invpts, rng, n - 1)
        t.lines = [t.units[list(line)] for line in lines]
        t.interp = np.array(sorted(set(int(x) for line in t.lines for x in line)), dtype=np.int64)
        return t


class Points:
    """Tap coordinates, multiplication operators, and their projective loci."""
    v: np.ndarray
    mult: np.ndarray
    inv: np.ndarray
    rank: np.ndarray
    units: np.ndarray
    roots: dict
    lines: list
    interp: np.ndarray


def groups(a, ia, b, ib, k):
    """Find all unit ratios occurring k times or more between two tap lists."""
    if len(ia) < k or len(ib) == 0:
        return
    q = (a.inv[ia] @ b.v[ib].T) % field.P
    ix = keys(norm(q.transpose(0, 2, 1))).ravel()
    order = ix.argsort()
    seq = ix[order]
    equal = np.flatnonzero(seq[k-1:] == seq[:len(seq) - k + 1])
    last = -1
    for i in equal.tolist():
        if i < last:
            continue
        last = i + k
        while last < len(seq) and seq[last] == seq[i]:
            last += 1
        r, s = np.divmod(order[i:last], len(ib))
        yield ia[r], ib[s]


def folded_values(T, a, b, pairs):
    """Solve for all folded tap directions, including nodes at roots."""
    i, j = np.array(pairs).T
    uv = ((a[i, :, None] * b[j, None, :]) % field.P).reshape(len(i), -1)
    _, piv, _ = echelon(uv, reduced=False)
    if len(piv) != len(i):
        return
    Y = T.reshape(-1, len(T))
    vals = invert(uv[:, piv].T) @ Y[piv] % field.P
    if not np.array_equal((uv.T @ vals) % field.P, Y):
        return
    return vals


def fold(T, a, b, pairs, table_c):
    vals = folded_values(T, a, b, pairs)
    if vals is None:
        return
    terms = []
    for (x, y), row in zip(pairs, norm(vals)):
        if row.any():
            z = table_c.get(row.tobytes())
            if z is None:
                return
            terms.append((x, y, z))
    return terms


def stencil(mode, rng):
    T = mod_array(mode['target'])
    banks = [mod_array([t[1] for t in b]) for b in mode['banks']]
    alg = Algebra(T, rng)
    n = alg.n
    pts = [alg.taps(b, i, rng) for i, b in enumerate(banks)]
    supports = set()
    seen = set()
    for i, j in itertools.combinations(range(3), 2):
        perm = (i, j, 3 - i - j)
        back = [perm.index(x) for x in range(3)]
        a, b, c = [pts[x] for x in perm]
        ta, tb, tc = [banks[x] for x in perm]
        table_c = lookup(tc)
        U = T.transpose(perm)
        roots = [(a.roots[k], b.roots[k]) for k in a.roots.keys() & b.roots.keys()]

        def check(pairs):
            pairs = tuple(sorted(pairs))
            if (i, j, pairs) in seen:
                return
            seen.add((i, j, pairs))
            triples = fold(U, ta, tb, pairs, table_c)
            if triples:
                supports.add(tuple(sorted(tuple(t[x] for x in back) for t in triples)))

        if len(roots) == n:
            check(roots)
        kmin = 2 * n - 1 - len(roots)
        is_c = np.flatnonzero(c.rank >= max(1, n - len(roots)))
        if len(b.interp) < kmin:
            continue
        for line in a.lines:
            # For a non-root t the evaluation functional is, under
            # the Frobenius pairing, a unit proportional to 1/(X-t).
            # Thus its inverse lies on a line. The ratios between the
            # two evaluation banks, and between either one and the
            # folded bank, are constant on the non-root nodes.
            for ia, ib in groups(a, line, b, b.interp, kmin):
                link = dict(zip(ia.tolist(), ib.tolist()))
                for ja, jc in groups(a, ia, c, is_c, kmin):
                    mult = c.mult[jc[0]]
                    special = [(x, y) for x, y in roots if not (mult @ a.v[x] % field.P).any()]
                    if len(special) != n - c.rank[jc[0]]:
                        continue
                    k = 2 * n - 1 - len(special)
                    if len(ja) < k:
                        continue
                    nonroot = [(r, link[r]) for r in ja.tolist()]
                    if math.comb(len(ja), k) <= 100:
                        for pick in itertools.combinations(nonroot, k):
                            check(special + list(pick))
                    else:
                        vals = folded_values(U, ta, tb, special + nonroot[:k])
                        if vals is None:
                            continue
                        for ix in constrained_picks(alg, a, c, jc[0], vals, alg.transforms[perm[2]],
                                                    ja, k, len(special), rng):
                            check(special + [nonroot[x] for x in ix])
    return [list(supports)] if supports else []
