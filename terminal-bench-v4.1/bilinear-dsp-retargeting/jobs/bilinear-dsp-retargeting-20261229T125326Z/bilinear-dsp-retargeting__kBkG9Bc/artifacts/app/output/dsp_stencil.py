"""Recover projective interpolation designs, including non-semisimple rings."""
from math import comb
import numpy as np

from dsp_math import (index_points, inverse, key, lines, project, reciprocals,
                      reduce_rows, runs, solve_columns, unpermute)


def batch_solve(m, rhs, p):
    """Solve a batch of small systems with common RHS, marking nonunits."""
    count, n = m.shape[:2]
    a = np.empty((count, n, n+1), dtype=np.int64)
    a[:, :, :n] = m
    a[:, :, n] = rhs
    ids = np.arange(count)
    good = np.ones(count, dtype=bool)
    for i in range(n):
        k = (a[:, i:, i] != 0).argmax(axis=1) + i
        row = a[ids, k, i:]
        a[ids, k, i:] = a[:, i, i:]
        good &= row[:, 0] != 0
        row = row * reciprocals(row[:, 0], p)[:, None] % p
        a[:, :, i:] = (a[:, :, i:] - a[:, :, i, None]*row[:, None, :]) % p
        a[:, i, i:] = row
    return a[:, :, n], good


class Algebra:
    def __init__(self, mode):
        p = self.p = mode.p
        t = mode.t
        n = self.n = len(t)
        # Choose one unit on each axis. The three pairings identify all
        # the input and covector spaces with a common quotient algebra,
        # with the first axis's chosen input as its multiplicative unit.
        rng = np.random.default_rng(p)
        for _ in range(6):
            x, y, z = rng.integers(1, p, (3, n))
            xy = (t @ z) % p
            xz = (y @ t) % p
            yz = (x @ t.reshape(n, -1) % p).reshape(n, n)
            e1, e2, iyz = [inverse(s.T, p) for s in (xy, xz, yz)]
            if e1 is not None and e2 is not None and iyz is not None:
                break
        else:
            raise ArithmeticError("singular pairings")
        self.one = x
        self.map = (e2 @ yz.T % p @ e1.T % p, e1, e2)
        self.pairing = xy @ (iyz @ xz.T % p) % p
        self.mult = ((iyz @ xz.T % p).T @ t % p) @ e2.T % p
        self.elem = []
        self.inv = []
        self.units = []
        self.roots = []
        self.lookup = []
        for bank, to_common in zip(mode.v, self.map):
            v = bank @ to_common.T % p
            self.elem.append(v)
            self.lookup.append(index_points(bank, p))
            mats = self.matrix(v)
            iv, good = batch_solve(mats.transpose(0, 2, 1), x, p)
            self.inv.append(iv)
            self.units.append(good)
            # An evaluation at a root is in the one-dimensional socle
            # of its local factor, also for roots of higher multiplicity.
            roots = {}
            for i in np.flatnonzero(~good).tolist():
                m = mats[i]
                u, w = divmod(int(np.flatnonzero(m)[0]), n)
                if not ((np.outer(m[:, w], m[u]) - m[u, w]*m) % p).any():
                    roots[key(v[i], p)] = i
            self.roots.append(roots)

    def matrix(self, v):
        n = self.n
        return (v @ self.mult.reshape(n, -1) % self.p).reshape(*v.shape[:-1], n, n)

    def mul(self, a, b):
        return (b @ self.matrix(a)) % self.p


def ratio_groups(ring, i, ids, j):
    """Group projectively equal values b[j] / a[i] for invertible a[i]."""
    n, p = ring.n, ring.p
    v = ring.elem[j]
    if len(ids) < n:
        return []
    mats = ring.matrix(ring.inv[i][ids])
    # Hash by a projection to a plane. Resolve coinciding projections
    # before forming the match dictionaries.
    rng = np.random.default_rng(7)
    proj = rng.integers(0, p, (n, 3))
    hit = (v @ (mats @ proj % p) % p).reshape(-1, 3)
    u = project(hit, p)
    code = u[:, 1] * p + u[:, 2]
    result = []
    for group in runs(code, n):
        a, b = np.divmod(group, len(v))
        ratios = (v[b, None, :] @ mats[a])[:, 0, :] % p
        by_value = {}
        for r, left, right in zip(project(ratios, p).tolist(), ids[a].tolist(), b.tolist()):
            by_value.setdefault(tuple(r), {})[left] = right
        for k, matches in by_value.items():
            if len(matches) >= n:
                result.append((np.array(k, np.int64), matches))
    return result


def program_for(mode, ring, axes, pairs):
    """An evaluation set determines the folded third factors uniquely."""
    i, j, k = axes
    ia, ib = zip(*pairs)
    a, b = mode.v[i][list(ia)], mode.v[j][list(ib)]
    ab = (a[:, :, None] * b[:, None, :] % mode.p).reshape(len(pairs), -1)
    y = mode.t.transpose(axes).reshape(-1, ring.n)
    z = solve_columns(ab.T, y, mode.p)
    if z is None:
        return None
    terms = []
    for (x, y), v in zip(pairs, z):
        if not v.any():
            continue
        h = ring.lookup[k].get(key(v, mode.p))
        if h is None:
            return None
        terms.append((x, y, h))
    return mode.program(unpermute(terms, axes))


def product_filter(ring, axes, choices, pairs, roots, h):
    """Get a projective constraint F * prod(d_i) in targets for unit nodes.

    Write the inverse evaluation line as u*(s-t), for a generator s. W
    represents extraction of the leading coefficient in the s basis in
    the common pairing. Polynomial inputs X,Y then have coordinates
    u W X(s), u W Y(s) / ratio. Thus each folded factor is proportional
    to D times the product of all d's except its own, where
    D = W^2 / (ratio * u^(2n-4)).
    """
    i, j, k = axes
    n, p = ring.n, ring.p
    u, v = ring.inv[i][choices[:2]]
    iu = ring.elem[i][choices[0]]
    s = ring.mul(iu, v)
    basis = [ring.one]
    for _ in range(n-1):
        basis.append(ring.mul(s, basis[-1]))
    inv = inverse(np.array(basis) @ ring.pairing % p, p)
    if inv is None:
        return
    w = inv[:, -1]
    inv_ratio = ring.mul(iu, ring.inv[j][pairs[choices[0]]])
    factor = ring.mul(inv_ratio, ring.mul(w, w))
    for _ in range(2*n-4):
        factor = ring.mul(factor, iu)
    if not roots:
        return factor, np.array([h])

    # Each root node determines a direction on the line by annihilation.
    # Use a root's own folded tap as the target, leaving out that one
    # zero divisor to keep as much information as possible.
    directions, candidates = [], []
    for x, _ in roots:
        g = ring.elem[i][x]
        gu = ring.mul(g, u)
        gv = ring.mul(g, v)
        z = int(np.flatnonzero(gu)[0])
        d = (u*gv[z] - v*gu[z]) % p
        cv = ring.elem[k]
        prod = ring.mul(d, cv)
        q = int(np.flatnonzero(h)[0])
        valid = ((prod*h[q] - prod[:, q, None]*h) % p == 0).all(axis=1)
        valid &= prod[:, q] != 0
        valid &= ring.mul(g, cv).any(axis=1)
        if not valid.any():
            return
        directions.append(d)
        candidates.append(cv[valid])
    best = min(range(len(roots)), key=lambda t: len(candidates[t]))
    for r, d in enumerate(directions):
        if r != best:
            factor = ring.mul(factor, d)
    return factor, candidates[best]


def product_codes(v, p):
    # This comparison is only a filter. All matches go through an
    # independent linear solve and then an exact check.
    weights = np.random.default_rng(42).integers(-(1 << 62), 1 << 62, v.shape[1])
    return project(v, p) @ weights


def batches(mats, k, initial, p, offset=0):
    """Products of k distinct factors, grouped by their greatest index.

    Store only the products. A combination can be reconstructed from its
    row number, and most combinations never have to be materialized.
    """
    n = len(mats)
    if comb(n, k) > 1400000:
        end = n
        while comb(end, k) > 1400000:
            end -= 1
        yield from batches(mats[:end], k, initial, p, offset)
        for j in range(end, n):
            yield from batches(mats[:j], k-1, initial @ mats[j] % p, p,
                               offset + comb(j, k))
        return
    prev = initial[None]
    for depth in range(1, k+1):
        length = n-k+depth
        out = np.empty((comb(length, depth), len(initial)), dtype=np.int64)
        pos = 0
        for j in range(depth-1, length):
            cnt = comb(j, depth-1)
            out[pos:pos+cnt] = prev[:cnt] @ mats[j] % p
            pos += cnt
        prev = out
    yield offset, prev


def indices(rank, n, k):
    """Unrank a k-subset in the same order as batches."""
    idx = [0]*k
    for i in range(k, 0, -1):
        n -= 1
        while comb(n, i) > rank:
            n -= 1
        idx[i-1] = n
        rank -= comb(n, i)
    return idx


def product_join(ring, factor, targets, a, b, left, right):
    p = ring.p
    for off, prefix in batches(a, left, factor, p):
        keys = product_codes(prefix, p)
        order = keys.argsort()
        keys = keys[order]
        for shift, tail in batches(b, right, ring.one, p):
            for t in targets:
                q = product_codes(ring.mul(t, tail), p)
                lo = np.searchsorted(keys, q)
                good = np.flatnonzero(keys[np.minimum(lo, len(keys)-1)] == q)
                for x in good:
                    for y in range(lo[x], np.searchsorted(keys, q[x], side='right')):
                        yield (indices(off+int(order[y]), len(a), left),
                               indices(shift+int(x), len(b), right))


def product_matches(ring, factor, targets, vals, ivals, count):
    """Meet in the middle for a pool with surplus compatible nodes."""
    size, p = len(vals), ring.p
    complement = count > size-count
    if complement:
        for v in vals:
            factor = ring.mul(factor, v)
        count = size - count
        vals, ivals = ivals, vals
    mats, imats = ring.matrix(vals), ring.matrix(ivals)

    def subset(t):
        if complement:
            return sorted(set(range(size)).difference(t))
        return t

    left, right = (count+1)//2, count//2
    # First strategy: split at the middle selected index. No left index
    # can be among the last 'right' entries, and vice versa.
    half = (size+1)//2
    ordered = comb(size-right, left) + len(targets)*comb(size-left, right)
    sliding = size*(comb(half-1, left-1) + len(targets)*comb(half-1, right))
    if ordered <= sliding:
        for front, back in product_join(ring, factor, targets, mats[:size-right],
                                        imats[left:], left, right):
            if not back or front[-1] < back[0]+left:
                yield subset(front + [x+left for x in back])
        return

    # For a larger pool, slide a half-length window around the indices
    # (pad an odd pool with one unused position). On average the window
    # has count/2 selected elements. As it moves, the number changes by
    # at most one. Some window must therefore rise to 'left', unless
    # every window contains exactly 'left', covered by the first split.
    cycle = 2*half
    for pos in range(cycle):
        entering = (pos + half - 1) % cycle
        leaving = (pos - 1) % cycle
        if pos and entering >= size:
            continue
        if pos == 0 and count % 2:
            # For odd count the number cannot be constant, so require
            # entry of the pivot element at this position too.
            fixed = True
        else:
            fixed = bool(pos)
        window = [(pos+j) % cycle for j in range(cycle)]
        a = [j for j in window[:half] if j < size and not (fixed and j == entering)]
        b = [j for j in window[half:] if j < size and not (fixed and j == leaving)]
        f = factor @ mats[entering] % p if fixed else factor
        for x, y in product_join(ring, f, targets, mats[a], imats[b],
                                 left-int(fixed), right):
            front = [a[i] for i in x]
            if fixed:
                front.append(entering)
            yield subset(sorted(front + [b[i] for i in y]))


def designs(ring, axes, rich, ab, ac, pools):
    i, j, k = axes
    n, p = ring.n, ring.p
    common = [(x, ring.roots[j][t]) for t, x in ring.roots[i].items() if t in ring.roots[j]]
    # For a nonroot evaluation at t, the corresponding element is a
    # fixed unit divided by (X-t), up to scale. Two evaluation banks have
    # constant ratio. A folded bank, from H(X)/(X-t) for the nodal
    # polynomial H, also has constant ratio, possibly a zero divisor.
    fold = []
    for h, pairs in ac:
        roots = []
        if not ring.units[k][next(iter(pairs.values()))]:
            mat = ring.matrix(h)
            roots = [(x, y) for x, y in common if not (ring.elem[i][x] @ mat % p).any()]
            if len(roots) != n - len(reduce_rows(mat, p)[2]):
                continue
        want = 2*n-1-len(roots)
        if len(pairs) >= want:
            fold.append((h, pairs, roots, want))
    for ratio, pairs in ab:
        if not ring.units[j][next(iter(pairs.values()))]:
            continue
        for line in rich:
            evals = line.intersection(pairs)
            if len(evals) < n:
                continue
            for h, other, roots, want in fold:
                if len(evals) < want:
                    continue
                choices = sorted(evals.intersection(other))
                if len(choices) < want:
                    continue
                if not roots:
                    pool = frozenset(unpermute([(x, pairs[x], other[x]) for x in choices], axes))
                    if pool in pools:
                        continue
                    pools.add(pool)
                if len(choices) == want:
                    yield roots + [(x, pairs[x]) for x in choices]
                else:
                    check = product_filter(ring, axes, choices, pairs, roots, h)
                    if check is None:
                        continue
                    for subset in product_matches(ring, *check, ring.inv[i][choices],
                                                  ring.elem[i][choices], want):
                        yield roots + [(choices[l], pairs[choices[l]]) for l in subset]


def solve(mode):
    ring = Algebra(mode)
    valid = {}
    n = ring.n
    # If the nodes include all n simple roots, all other terms vanish.
    if all(len(r) == n for r in ring.roots):
        shared = set.intersection(*[set(r) for r in ring.roots])
        if len(shared) == n:
            support = [tuple(r[s] for r in ring.roots) for s in shared]
            prog = mode.program(support)
            if prog:
                valid[mode.mask(prog)] = prog
    pools = set()
    for i in (0, 1):
        ids = np.flatnonzero(ring.units[i])
        rich = [set(ids[list(t)].tolist())
                for t in lines(ring.inv[i][ids], ring.p, n)]
        if not rich:
            continue
        ids = np.array(sorted(set.union(*rich)))
        groups = {}
        for j in range(3):
            if i != j:
                groups[j] = ratio_groups(ring, i, ids, j)
        for j in range(i+1, 3):
            k = 3-i-j
            axes = (i, j, k)
            seen = set()
            for pairs in designs(ring, axes, rich, groups[j], groups[k], pools):
                label = frozenset(pairs)
                if label not in seen:
                    seen.add(label)
                    prog = program_for(mode, ring, axes, pairs)
                    if prog:
                        valid[mode.mask(prog)] = prog
    return [valid] if valid else []
