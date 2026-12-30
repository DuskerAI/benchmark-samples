"""Interpolation in an unknown finite-dimensional polynomial algebra."""
from itertools import combinations, islice
from collections import defaultdict
import math
import numpy as np
from field import (P, inverse, normalize, inv, batch_inv, null, rref, lines,
                   key, lookup, unpack, restore)


class Algebra:
    def __init__(self, t, banks, rng):
        # Generic reference polynomials on the three axes are units. Identify
        # them with 1. The form now takes the symmetric shape L(x y z).
        n = len(t)
        self.n = n
        for _ in range(10):
            e, f, g = rng.integers(P, size=(3, n))
            B = np.einsum('ijk,i->jk', t, e) % P
            C = np.einsum('ijk,j->ik', t, f) % P
            D = t @ g % P
            Bi = inv(B)
            if Bi is None:
                continue
            Y = Bi.T @ C.T % P
            Z = Bi @ D.T % P
            G = D @ Y % P
            Gi = inv(G)
            if Gi is not None:
                break
        else:
            raise ArithmeticError('no unit slice')
        self.one = e
        self.Gi = Gi
        self.taps = [normalize(v @ Gi % P) for v in
                     (banks[0], banks[1] @ Y % P, banks[2] @ Z % P)]
        self.m = (np.einsum('ijk,jd->idk', t, Y) % P @ Z % P @ Gi % P).reshape(n, -1)
        # A tap u represents the functional x -> L(ux). Evaluation taps
        # away from roots are units, with inverses on a projective line.
        self.unit_lines = []
        self.roots = []
        for taps in self.taps:
            mats = self.matrix(taps)
            imats, unit = batch_inv(mats)
            good = np.flatnonzero(unit)
            v = e @ imats[good] % P
            self.unit_lines.append([(good[list(idx)], v[list(idx)]) for idx in
                                    lines(v, rng, n-1)])
            # Root evaluations have 1-dimensional principal ideals.
            roots = {taps[i].tobytes():int(i) for i in np.flatnonzero(~unit)
                     if len(rref(mats[i])[1]) == 1}
            self.roots.append(roots)

    def matrix(self, u):
        return (u @ self.m % P).reshape(u.shape[:-1]+(self.n, self.n))

    def mul(self, x, y):
        return x @ self.matrix(y) % P

    def power_basis(self, x):
        t = self.matrix(x)
        v = [self.one]
        for _ in range(self.n-1):
            v.append(v[-1] @ t % P)
        return inv(np.array(v))


def constant_groups(x):
    """Groups of proportional nonzero rows indexed by their two sources."""
    m, n, d = x.shape
    a = normalize(x.reshape(-1, d))
    # Sort compact keys and compare the entire direction in a second pass.
    h = a @ np.arange(393731, 393731+d*10313, 10313, dtype=np.int64)**2
    ix = np.argsort(h)
    v = h[ix]
    edges = np.flatnonzero(np.r_[True, v[1:] != v[:-1], True])
    for i in np.flatnonzero(np.diff(edges) >= d):
        s = ix[edges[i]:edges[i+1]]
        if (a[s] == a[s[0]]).all():
            if v[edges[i]]:
                yield a[s[0]], s//n, s%n
        else:
            by = defaultdict(list)
            for j in s:
                by[a[j].tobytes()].append(j)
            for js in by.values():
                if len(js) >= d and a[js[0]].any():
                    jj = np.array(js)
                    yield a[js[0]], jj//n, jj%n


def partial_products(mats, bases, k):
    """Batches of products, with one or more initial rows."""
    size = min(8192, 120000//len(bases))
    it = combinations(range(len(mats)), k)
    while batch := list(islice(it, size)):
        v = bases
        for row in np.array(batch, dtype=np.int64).T:
            v = (v @ mats[row]) % P
        yield batch, v


def subsets(mats, count, tag, goals):
    """Products U of count factors with tag*U equal to one of the goals.

    All equalities here are projective. Only one selected root is needed
    for this search, even if the other roots have many possible third taps.
    """
    m = len(mats)
    if count > m:
        return
    exclude = m-count < count
    if exclude:
        count = m-count
    if math.comb(m, count) <= 512:
        for s in combinations(range(m), count):
            yield tuple(sorted(set(range(m))-set(s))) if exclude else s
        return
    invs = batch_inv(mats)[0]
    if exclude:
        for mat in mats:
            tag = tag @ mat % P
        mats, invs = invs, mats
    # Split the sorted indices into the first a and last b. Compute the
    # tagged product of the first a and match it to each goal times the
    # inverse product of the last b. No pair of interleaved sets is needed.
    def work(a):
        b = count-a
        left = math.comb(m-b, a)
        right = math.comb(m-a, b)*len(goals)
        return (left > 2_000_000, left+right+10*max(0, left-900000))
    a = min(range(1, count), key=work) if count > 1 else 1
    b = count-a
    D = {}
    for batch, pv in partial_products(mats[:m-b], tag[None, :], a):
        for indices, row in zip(batch, normalize(pv[:, 0, :])):
            D.setdefault(row.tobytes(), []).append(indices)
    if not b:
        for v in normalize(goals):
            for s in D.get(v.tobytes(), ()):
                yield tuple(sorted(set(range(m))-set(s))) if exclude else s
        return
    for batch, pv in partial_products(invs[a:], goals, b):
        for indices, block in zip(batch, normalize(pv)):
            first = a+indices[0]
            for row in block:
                for prefix in D.get(row.tobytes(), ()):
                    if prefix[-1] < first:
                        s = prefix+tuple(a+x for x in indices)
                        yield tuple(sorted(set(range(m))-set(s))) if exclude else s


def complete(alg, terms, mats, i, j, C, cmap, h, forced, need):
    # Let R be the product of the root factors, and R_l omit root l.
    # H = R U, and the tap for root l must be R_l U. Test the most
    # restrictive of these conditions in the join, then certify them all.
    n = alg.n
    R = alg.one
    extra = []
    for a, b, d in forced:
        M = alg.matrix(d)
        extra = [x @ M % P for x in extra] + [R]
        R = R @ M % P
    tag, goals = R, h[None, :]
    for (a, b, d), x in zip(forced, extra):
        match = (normalize(C @ alg.matrix(d) % P) == h).all(axis=1)
        # Omitting one root increases the rank of the multiplication
        # matrix by one, since the remaining factors are units there.
        candidates = [v for v in C[match] if len(rref(alg.matrix(v))[1]) == n-len(forced)+1]
        if not candidates:
            return
        if tag is R or len(candidates) < len(goals):
            tag, goals = x, np.array(candidates)
    mat = mats[i]
    for s in subsets(mat, need, tag, goals):
        U = alg.one
        for y in s:
            U = U @ mat[y] % P
        if key(alg.mul(U, R)) != h.tobytes():
            continue
        pr = []
        for (a, b, d), x in zip(forced, extra):
            z = cmap.get(key(alg.mul(U, x)))
            if z is None:
                break
            pr.append((a, b, z))
        else:
            yield pr + [(*terms[i[y]], int(j[y])) for y in s]


def interpolate(alg, order, terms, factors, roots, constant):
    n = alg.n
    # factors are v_i = t - point_i up to scale, including 1 at infinity.
    # In this basis C_i is proportional to the product of all v_j (j != i).
    # So all matched pairs (i,C_i) have the very same v_i * C_i.
    C = alg.taps[order[2]] @ inv(alg.matrix(constant)) % P
    mats = alg.matrix(factors)
    cmap = lookup(C)
    prods = C @ mats % P
    for h, i, j in constant_groups(prods):
        H = alg.matrix(h)
        s = n-len(rref(H)[1])
        need = 2*n-1-s
        if len(i) < need or s > len(roots):
            continue
        forced = [r for r in roots if not (alg.taps[order[0]][r[0]] @ H % P).any()]
        if len(forced) != s:
            continue
        for pr in complete(alg, terms, mats, i, j, C, cmap, h, forced, need):
            yield restore(pr, order)


def schemes(alg, order):
    a, b, c = order
    n = alg.n
    if not alg.unit_lines[a] or not alg.unit_lines[b]:
        return
    common = alg.roots[a].keys() & alg.roots[b].keys()
    for ia, va in alg.unit_lines[a]:
        v0 = va[0]
        V = inv(alg.matrix(v0))
        factors = va @ V % P
        t = factors[1]
        coords = alg.power_basis(t)
        if coords is None:
            continue
        T = alg.matrix(t)
        # q satisfies L(qx) = coefficient of t^(n-1) in x.
        q = alg.Gi @ coords[:, -1] % P
        roots = []
        for k in sorted(common):
            u = alg.taps[a][alg.roots[a][k]]
            j = np.flatnonzero(u)[0]
            v = u @ T % P
            r = v[j] * inverse(u[j]) % P
            if np.array_equal(v, u*r%P):
                roots.append((alg.roots[a][k], alg.roots[b][k], (t-r*alg.one)%P))
        for ib, vb in alg.unit_lines[b]:
            # For aligned evaluation lines, the other one is w0 span(1,t).
            # Recover w0 as the unique direction in the line carried into
            # the same line by multiplication by t.
            span = vb[:2]
            kernel = null(np.vstack((span @ T % P, span)).T)
            if len(kernel) != 1:
                continue
            w0 = kernel[0, :2] @ span % P
            if inv(alg.matrix(w0)) is None:
                continue
            bmap = lookup(vb)
            hits = [(i, bmap[z.tobytes()]) for i, z in
                    enumerate(normalize(alg.mul(factors, w0))) if z.tobytes() in bmap]
            if len(hits) < max(n, 2*n-1-len(roots)):
                continue
            terms = [(int(ia[i]), int(ib[j])) for i, j in hits]
            fac = factors[[i for i, j in hits]]
            # The coordinates evaluated by a,b are x/(q v0), y/(q w0).
            # Multiplying them leaves a common conversion on the third axis.
            const = alg.mul(alg.mul(v0, w0), alg.mul(q, q))
            yield from interpolate(alg, order, terms, fac, roots, const)


def solve(mode, rng):
    t, banks = unpack(mode)
    alg = Algebra(t, banks, rng)
    result = set()
    common = set.intersection(*(set(m) for m in alg.roots))
    if len(common) == alg.n:
        # All the reduction roots are present. Direct evaluation suffices.
        result.add(tuple(sorted(tuple(m[k] for m in alg.roots) for k in common)))
    for i in range(3):
        order = (i, (i+1)%3, (i+2)%3)
        for pr in schemes(alg, order):
            result.add(tuple(sorted(pr)))
    return [sorted(result)] if result else []
