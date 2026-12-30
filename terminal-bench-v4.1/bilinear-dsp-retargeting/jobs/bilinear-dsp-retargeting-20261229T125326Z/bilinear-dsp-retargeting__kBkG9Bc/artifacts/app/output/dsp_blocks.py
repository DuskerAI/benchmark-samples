"""Block-local synthesis for matrix products and alternating forms."""
from collections import defaultdict
from itertools import combinations, product
import numpy as np

from dsp_math import (lines, reduce_rows, inverse, key, project, index_points,
                      unpermute, solve_integer)


def patterns(bank, k, p):
    """Find stars of k-1 lines, each with a center and two other points.

    In Strassen's formula one matrix form is the sum (up to scaling)
    of each of three disjoint pairs of the other six. The dimension-three
    determinant has the corresponding arrangement of two pairs. Linear
    changes of basis preserve these incidences on a full axis.
    """
    full_dim = bank.shape[1]
    incident = defaultdict(list)
    for line in lines(bank, p):
        for i in line:
            incident[i].append(tuple(x for x in line if x != i))
    spaces = defaultdict(list)
    for i, ls in incident.items():
        for star in combinations(ls, k-1):
            basis = [i] + [v[0] for v in star]
            if full_dim == k:
                sig = b''
            else:
                r, _, cols = reduce_rows(bank[basis], p)
                if len(cols) < k:
                    continue
                sig = r.tobytes()
            spaces[sig].append((basis, star))
    return sorted(spaces.values(), key=len, reverse=True)


def vector_splits(v, bank, p):
    """Two directions which span v, and the first summand of v."""
    j = int(np.flatnonzero(v)[0])
    diff = (v[j]*bank - bank[:, j, None]*v) % p
    groups = defaultdict(list)
    for i, row in enumerate(project(diff, p).tolist()):
        if any(row):
            groups[tuple(row)].append(i)
    for group in groups.values():
        for i, h in combinations(group, 2):
            l = int(np.flatnonzero(diff[i])[0])
            a, b = bank[i], bank[h]
            det = (a[j]*b[l] - a[l]*b[j]) % p
            z = (v[j]*b[l] - v[l]*b[j]) % p * pow(int(det), -1, p) % p
            yield i, h, z*a % p


def pair_splits(m, b, c, bi, ci, p):
    """Decompose m into two allowed rank-one summands (up to order)."""
    _, rows, cols = reduce_rows(m, p)
    if len(rows) > 2:
        return
    if len(rows) == 2:
        # An admissible b must be in the column space. A covector
        # annihilating that b then gives the OTHER c direction uniquely.
        sub = m[np.ix_(rows, cols)]
        u = b[:, rows]
        coef = u @ inverse(sub, p).T % p
        which = np.flatnonzero(((coef @ m[:, cols].T - b) % p == 0).all(axis=1))
        if len(which) < 2:
            return
        i0, i1 = rows
        dual = (u[which, 1, None] * m[i0] - u[which, 0, None] * m[i1]) % p
        good = []
        for i, d, point in zip(which.tolist(), dual, project(dual, p).tolist()):
            j = ci.get(tuple(point))
            if j is not None:
                good.append((i, j, d))
        for (i, j, _), (h, l, d) in combinations(good, 2):
            det = int((u[i, 0]*u[h, 1] - u[i, 1]*u[h, 0]) % p)
            first = np.outer(b[i], d * pow(det, -1, p) % p) % p
            yield (i, l), (h, j), first
    elif len(rows) == 1:
        # In a rectangular calibration a pair can collapse to rank one.
        # Then its two terms share a factor on at least one side.
        i, j = rows[0], cols[0]
        x = m[:, j]
        y = m[i] * pow(int(m[i, j]), -1, p) % p
        l, r = bi.get(key(x, p)), ci.get(key(y, p))
        if l is not None and r is not None:
            yield (l, r), None, m
        if l is not None:
            for v, w, first in vector_splits(y, c, p):
                yield (l, v), (l, w), np.outer(x, first) % p
        if r is not None:
            for v, w, first in vector_splits(x, b, p):
                yield (v, r), (w, r), np.outer(first, y) % p
    else:
        yield None, None, m


def pair_options(m, line, coords, rest, p):
    """Keep the contribution of the two terms to the center slice."""
    pts = []
    for idx, v in zip(line, coords):
        pts.append((idx, int(v[0]) * pow(int(v[1]), -1, p) % p))
    choices = []
    for l, r, first in pair_splits(m, *rest, p):
        if l is None:
            choices.append(((), m))
        elif r is None:
            for i, t in pts:
                choices.append((((i, *l),), t*m % p))
        else:
            for (i, t), (j, u) in combinations(pts, 2):
                choices.append((((i, *l), (j, *r)), (u*m+(t-u)*first) % p))
                choices.append((((i, *r), (j, *l)), (t*m+(u-t)*first) % p))
    return choices


def single(m, bi, ci, p):
    nz = np.flatnonzero(m)
    if nz.size == 0:
        return ()
    i, j = divmod(int(nz[0]), m.shape[1])
    bidx = bi.get(key(m[:, j], p))
    if bidx is None:
        return None
    cidx = ci.get(key(m[i], p))
    if cidx is None:
        return None
    if ((np.outer(m[:, j], m[i]) - m[i, j]*m) % p).any():
        return None
    return bidx, cidx


def close_pair(center, m, line, coords, residual, rest, p):
    """Resolve a collapsed pair together with the center.

    In M = X + Y and R = sX + tY + Z, eliminate X instead of Z.
    Even if M has rank one, R - sM will usually have rank two and
    immediately reveal the directions of Y and Z.
    """
    pts = [(i, int(v[0])*pow(int(v[1]), -1, p) % p)
           for i, v in zip(line, coords)]
    for (i, s), (j, t) in combinations(pts, 2):
        lhs = (residual - s*m) % p
        other = (residual - t*m) % p
        if len(reduce_rows(lhs, p)[2]) < 2 and len(reduce_rows(other, p)[2]) == 2:
            lhs = other
            i, j, s, t = j, i, t, s
        inv = pow((t-s) % p, -1, p)
        for v, w, first in pair_splits(lhs, *rest, p):
            for y, z, prod in ((v, w, first), (w, v, lhs-first)):
                x = single((m - inv*prod) % p, *rest[2:], p)
                if x is not None:
                    yield [(idx, *pt) for idx, pt in ((i,x), (j,y), (center,z)) if pt]


def supports(pats, t, bank, rest, p):
    k = len(t)
    for basis, star in pats:
        w = inverse(bank[basis].T, p)
        if w is None:
            continue
        # Away from the center, each slice involves just one of the
        # pairs. The remaining equation is a single outer product.
        slices = (w @ t.reshape(k, -1) % p).reshape(t.shape)
        options = []
        delayed = None
        for j, line in enumerate(star, 1):
            coords = bank[list(line)] @ w[[0, j]].T % p
            if delayed is None and len(reduce_rows(slices[j], p)[2]) < 2:
                delayed = (basis[0], slices[j], line, coords)
                continue
            opts = pair_options(slices[j], line, coords, rest, p)
            if not opts:
                break
            options.append(opts)
        else:
            for choice in product(*options):
                residual = slices[0].copy()
                for _, x in choice:
                    residual -= x
                if delayed is not None:
                    terms = [term for group, _ in choice for term in group]
                    for tail in close_pair(*delayed, residual % p, rest, p):
                        yield terms + tail
                    continue
                point = single(residual % p, rest[2], rest[3], p)
                if point is not None:
                    terms = [term for group, _ in choice for term in group]
                    if point:
                        terms.append((basis[0], *point))
                    yield terms


def solve_layout(mode, axes, layout, k):
    p = mode.p
    bank, b, c = [mode.v[j] for j in axes]
    rest = b, c, index_points(b, p), index_points(c, p)
    tensor = mode.t.transpose(axes)
    num = len(layout)
    if num > 1:
        # The different blocks are in a direct sum on this axis. Split
        # the target by inverting a joint basis of the proposed spaces.
        idx = [i for pats in layout for i in pats[0][0]]
        full = mode.banks[axes[0]][idx].T
        w = inverse(bank[idx].T, p)
        if w is None:
            return
        adj, den = solve_integer(full, np.eye(num*k, dtype=object))
        if adj is None:
            return
        transformed = adj @ mode.target.transpose(axes).reshape(k*num, -1)
    result = []
    for i, pats in enumerate(layout):
        if num == 1:
            a, t, target, scale = bank, tensor, None, 1
        else:
            s = slice(k*i, k*i+k)
            a = bank @ w[s].T % p
            t = (w[s] @ tensor.reshape(k*num, -1) % p).reshape(k, *tensor.shape[1:])
            sub = (full[:, s] @ transformed[s]).reshape(tensor.shape)
            target = sub.transpose(np.argsort(axes))
            scale = den
        valid = {}
        for support in supports(pats, t, a, rest, p):
            ordered = unpermute(support, axes)
            if mode.mask(ordered) not in valid:
                prog = mode.program(ordered, target, scale)
                if prog:
                    valid[mode.mask(prog)] = prog
        if not valid:
            return
        result.append(valid)
    return result


def solve(mode):
    k = 3 if mode.family == 'wedge' else 4
    n = max(mode.t.shape) // k
    for i in range(3):
        if mode.t.shape[i] != k*n:
            continue
        axes = (i, (i+1) % 3, (i+2) % 3)
        spaces = patterns(mode.v[i], k, mode.p)
        for layout in combinations(spaces, n):
            groups = solve_layout(mode, axes, layout, k)
            if groups:
                return groups
    return []
