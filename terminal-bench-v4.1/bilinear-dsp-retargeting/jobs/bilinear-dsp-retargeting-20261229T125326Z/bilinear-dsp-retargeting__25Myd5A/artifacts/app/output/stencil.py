"""Interpolate in a polynomial quotient recovered from the tensor."""

import numpy as np

from modlin import inverse, rref, solve, unit_rows, key
from geometry import through
from subsets import subsets


class Algebra:
    def __init__(self, t, taps, p, rng):
        n = len(t)
        self.n, self.p, self.t, self.taps = n, p, t, taps
        # Use generic units as reference inputs. Represent the algebra
        # on axis 0, identifying each chosen reference with its identity.
        x, y, z = rng.integers(1, p, (3, n))
        xy = t @ z % p
        xz = y @ t % p
        yz = (x @ t.reshape(n, -1) % p).reshape(n, n)
        xyinv = inverse(xy, p)
        xzinv = inverse(xz, p)
        yzinv = inverse(yz, p)
        self.chart = [xyinv.T @ yz % p @ xzinv % p, xyinv, xzinv]
        # mul[i] is multiplication by basis vector i in this chart.
        ax = (t @ xzinv % p).transpose(1, 2, 0)
        self.mul = ((xz @ yzinv % p @ ax.reshape(n, -1)) % p).reshape(n, n, n)
        self.h = [bank @ tr % p for bank, tr in zip(taps, self.chart)]
        self.maps = [self.operators(h) for h in self.h]
        self.inv = []
        self.roots = []
        for bank in self.maps:
            units = np.zeros((len(bank), n), np.int64)
            roots = []
            for j, m in enumerate(bank):
                r, piv = rref(np.column_stack((m, x)), p, n)
                if len(piv) == n:
                    units[j] = r[:, n]
                elif len(piv) == 1:
                    roots.append(j)
            self.inv.append(units)
            self.roots.append(roots)

    def operators(self, h):
        n = self.n
        return (h @ self.mul.reshape(n, -1) % self.p).reshape(*h.shape[:-1], n, n)

    def lines(self, axis):
        # For unit evaluation taps, the reciprocal elements are all
        # on a projective line: a fixed unit times (t - node).
        v = self.inv[axis]
        for i, ls in through(v, v, self.p):
            for group in ls:
                if len(group) + 1 >= self.n and i < min(group):
                    yield tuple(sorted((i,) + group))

    def matches(self, axis, line, other):
        p = self.p
        # For evaluation taps at the same nodes, B_i/A_i is constant
        # projectively. For a folded tap C_i, C_i/A_i is proportional
        # to the product of all node factors, also constant.
        a = self.inv[axis][list(line)]
        hashes = self.operators(a) @ self.h[other].T % p
        norm = unit_rows(hashes.transpose(0, 2, 1), p)
        code = norm @ np.array([19157731, 4128331, 57657823, 48383999,
                               20622223, 39444443, 80047819, 254093], np.int64)[:self.n]
        code = code.ravel()
        order = np.argsort(code)
        m = len(self.h[other])
        code = code[order]
        cuts = np.r_[0, np.flatnonzero(code[1:] != code[:-1]) + 1, len(order)]
        for k in np.flatnonzero(np.diff(cuts) >= self.n):
            pos = order[cuts[k]:cuts[k + 1]]
            rows, cols = np.divmod(pos, m)
            h = norm[rows[0], cols[0]]
            multi = self.operators(h)
            _, piv = rref(multi, p)
            eq = np.all(norm[rows, cols] == h, axis=1)
            pairs = {line[i]:int(j) for i, j in zip(rows[eq], cols[eq])}
            if piv and (len(piv) == self.n or len(pairs) >= self.n - 1 + len(piv)):
                yield h, multi, self.n - len(piv), pairs


def recover(t, x, y, zlook, ix, iy, p):
    # With both evaluation factors known the last factor, including
    # its gain, is just the solution of a full column rank system.
    n = len(t)
    a = (x[ix, :, None]*y[iy, None, :] % p).reshape(-1, n*n).T
    out = solve(a, t.reshape(n*n, n), p)
    if out is None:
        return None
    ids = []
    for row in out:
        if not row.any():
            ids.append(None)
        else:
            j = zlook.get(key(row, p))
            if j is None:
                return None
            ids.append(j)
    return ids


def triples(order, ix, iy, iz):
    perm = [order.index(j) for j in range(3)]
    return [tuple(k[j] for j in perm) for k in zip(ix, iy, iz) if k[2] is not None]


def stencil(t, taps, p, rng):
    alg = Algebra(t, taps, p, rng)
    n = len(t)
    look = [{tuple(v):i for i, v in enumerate(unit_rows(bank, p))} for bank in taps]
    hlook = [{tuple(v):i for i, v in enumerate(unit_rows(bank, p))} for bank in alg.h]
    answers = {}
    # If all n distinct roots occur, ordinary evaluation at those
    # roots suffices. The other interpolation coefficients vanish.
    if all(len(rs) == n for rs in alg.roots):
        ix = alg.roots[0]
        iy = [hlook[1].get(key(alg.h[0][i], p)) for i in ix]
        if None not in iy:
            iz = recover(t, taps[0], taps[1], look[2], ix, iy, p)
            if iz is not None:
                sol = triples([0, 1, 2], ix, iy, iz)
                answers[tuple(sorted(sol))] = sol
    for a in (0, 1):
        for line in alg.lines(a):
            b, c = (1, 2) if a == 0 else (2, 0)
            bm = list(alg.matches(a, line, b))
            if not bm:
                continue
            cm = list(alg.matches(a, line, c))
            for bq, cq in ((u, v) for u in bm for v in cm):
                if bq[2]:
                    if cq[2] or a > c:
                        continue
                    y, z, ey, ez = c, b, cq, bq
                else:
                    if a == 1 and not cq[2]:
                        continue
                    y, z, ey, ez = b, c, bq, cq
                _, my, _, pairs = ey
                _, mz, r, folded = ez
                need = 2*n - 1 - r
                common = sorted(pairs.keys() & folded.keys())
                if len(common) < need:
                    continue
                # At a root the evaluated element is a zero divisor
                # of rank one. Exactly the included roots annihilate
                # the common product of factors.
                roots = []
                for i in alg.roots[a]:
                    v = alg.h[a][i]
                    if (mz @ v % p).any():
                        continue
                    j = hlook[y].get(key(my @ v % p, p))
                    if j is not None:
                        roots.append((i, j))
                if len(roots) != r:
                    continue
                order = [a, y, z]
                for selected in subsets(alg, order, common, pairs, roots, ez[0], need):
                    ix = list(selected) + [i for i, j in roots]
                    iy = [pairs[i] for i in selected] + [j for i, j in roots]
                    iz = recover(t.transpose(order), taps[a], taps[y], look[z], ix, iy, p)
                    if iz is not None:
                        sol = triples(order, ix, iy, iz)
                        answers[tuple(sorted(sol))] = sol
    return [list(answers.values())]
