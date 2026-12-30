"""Recover Strassen formulas, allowing rectangular changes on two inputs."""

from itertools import combinations, islice, product
import numpy as np

from geometry import through, span_rows
from modlin import inverse, invs, key, kernel, rref, unit_rows


def flats(x, p):
    # The special tap and the six others form three lines through
    # the special tap. Each such star spans its four-dimensional block.
    found = {}
    for i, lines in through(x, x, p, 3):
        idx = [i] + [line[0] for line in lines]
        space, keep = span_rows(x[idx], p)
        if len(keep) < 4:
            continue
        if len(keep) == 4:
            groups = [(space, keep, lines)]
        else:
            groups = []
            covered = []
            for cols in combinations(range(len(lines)), 3):
                if any(all(seen[k] for k in cols) for seen in covered):
                    continue
                basis, jx = span_rows(x[[i] + [idx[k + 1] for k in cols]], p)
                if len(jx) != 4:
                    continue
                v = x[idx[1:]]
                inside = ~np.any((v[:, jx] @ basis - v) % p, axis=1)
                covered.append(inside)
                groups.append((basis, jx, [lines[k] for k in np.flatnonzero(inside)]))
        for basis, jx, ls in groups:
            stars = found.setdefault(basis.tobytes(), (basis, jx, []))[2]
            stars.append((i, ls))
    return sorted(found.values(), key=lambda g:-len(g[2]))


def tables(y, z, p):
    return [(a, {tuple(row):i for i, row in enumerate(unit_rows(a, p)) if row.any()})
            for a in (y, z)]


def parameters(probes, banks, p):
    """Find projective two-vectors hitting all four requested taps."""
    # A direction can be read from any of its rank-two images.
    rows = []
    fixed = []
    for m, (a, look) in zip(probes, [banks[0]]*2 + [banks[1]]*2):
        basis, ix = span_rows(m.T, p)
        if not ix:
            return []
        if len(ix) == 1:
            if tuple(basis[0]) not in look:
                return []
            fixed.append(look[tuple(basis[0])])
            continue
        good = ~np.any((a[:, ix] @ basis - a) % p, axis=1)
        if not good.any():
            return []
        sub = a[good][:, ix]
        rows.append((len(sub), sub, m[ix, :]))
    if not rows:
        return [(None, tuple(fixed))]
    _, sub, m = min(rows, key=lambda item:item[0])
    dirs = sub @ inverse(m.T, p) % p
    results = [unit_rows(dirs @ m.T % p, p) for m in probes]
    y, z = [look for a, look in banks]
    ret = []
    for g, r, s, t, u in zip(dirs, *results):
        i = y.get(tuple(r))
        if i is None:
            continue
        j = y.get(tuple(s))
        if j is None:
            continue
        k = z.get(tuple(t))
        if k is None:
            continue
        l = z.get(tuple(u))
        if l is not None:
            ret.append((g, (i, j, k, l)))
    return ret



def det(v, w):
    return v[0]*w[1] - v[1]*w[0]


def central_constraints(space, centers, p):
    # Columns of space describe G=(g0,g1). A direction constraint
    # on a linear image of G leaves a smaller linear subspace.
    if not centers:
        # Check that the determinant isn't identically zero there.
        r = space[:2].T
        s = space[2:].T
        dets = (np.outer(r[:, 0], s[:, 1]) - np.outer(r[:, 1], s[:, 0])) % p
        if ((dets + dets.T) % p).any():
            yield ()
        return
    mat, (bank, lookup) = centers[0]
    image = mat @ space % p
    span, idx = span_rows(image.T, p)
    if not idx:
        return
    if len(idx) == 1:
        j = lookup.get(tuple(span[0]))
        if j is not None:
            for tail in central_constraints(space, centers[1:], p):
                yield (j,) + tail
        return
    # Take the preimage of each possible central tap. The kernel
    # is common to them all.
    cand = np.flatnonzero(~np.any((bank[:, idx] @ span - bank) % p, axis=1))
    ko = space @ kernel(image, p).T % p
    _, cols = rref(image[idx], p)
    right = space[:, cols] @ inverse(image[idx][:, cols], p) % p
    for j in cand:
        sub = np.column_stack((ko, right @ bank[j, idx] % p))
        for tail in central_constraints(sub, centers[1:], p):
            yield (int(j),) + tail


def fixed_centers(u, v, w, centers, p):
    # A collapsed probe leaves one direction free. Resolve that
    # direction using the remaining constraints on the central taps.
    for (e, ue), (f, vf), (h, wh) in product(u, v, w):
        equations = []
        if e is not None:
            equations.append([e[1], -e[0], 0, 0])
        if f is not None:
            equations.append([0, 0, f[1], -f[0]])
        if h is not None:
            equations.append([h[1], -h[0], h[1], -h[0]])
        space = kernel(np.array(equations, np.int64).reshape(-1, 4) % p, p).T
        for i, j in central_constraints(space, centers, p):
            yield ue, vf, wh, i, j


def link_choices(u, v, w, left, right, banks, p):
    centers = [(left, banks[0]), (right, banks[1])]
    if any(opts[0][0] is None for opts in (u, v, w)):
        yield from fixed_centers(u, v, w, centers, p)
        return
    ylook, zlook = [look for _, look in banks]
    if len(u)*len(v)*len(w) > 1000:
        # A full central tap determines both columns of G at once.
        for matrix, (bank, _) in centers:
            basis, cols = span_rows(matrix.T, p)
            if len(cols) != 4:
                continue
            feasible = ~np.any((bank[:, cols] @ basis - bank) % p, axis=1)
            params = bank[feasible][:, cols] @ inverse(matrix[cols].T, p) % p
            a, b, c = [{key(e, p): ids for e, ids in q} for q in (u, v, w)]
            for g in params:
                e, f = g[:2], g[2:]
                if det(e, f) % p == 0:
                    continue
                ue = a.get(key(e, p))
                vf = b.get(key(f, p))
                wh = c.get(key((e + f) % p, p))
                if ue and vf and wh:
                    i = ylook.get(key(left @ g % p, p))
                    j = zlook.get(key(right @ g % p, p))
                    if i is not None and j is not None:
                        yield ue, vf, wh, i, j
            return
    for (e, ue), (f, vf), (h, wh) in product(u, v, w):
        if det(e, f) % p == 0:
            continue
        alpha = det(h, f) % p
        beta = det(e, h) % p
        if not alpha or not beta:
            continue
        g = np.concatenate((e*alpha, f*beta)) % p
        i = ylook.get(key(left @ g % p, p))
        if i is None:
            continue
        j = zlook.get(key(right @ g % p, p))
        if j is not None:
            yield ue, vf, wh, i, j


def complete(stack, xids, banks, p):
    # After fixing X, the coefficients of tr(XYZ), rearranged as
    # (row of Y, input y) x (column of Z, input z), factor through
    # the shared dimension 2. The remaining freedom is a 2x2 matrix G.
    right, piv = rref(stack, p)
    if len(piv) != 2:
        return
    l0, l1 = np.split(stack[:, piv], 2)
    r0, r1 = np.split(right[:2].T, 2)
    jmat = np.array([[0, -1], [1, 0]], np.int64)
    r0 = (r0 @ jmat) % p
    r1 = (r1 @ jmat) % p
    lr = (l0 - l1) % p
    rs = (r0 + r1) % p
    # The six nonspecial taps on each of Y and Z depend on just
    # three directions: the columns of G and their sum. For Z use
    # the adjugate of G and absorb the determinant into the gains.
    u = parameters([l0, lr, r1, rs], banks, p)
    if not u:
        return
    v = parameters([lr, l1, rs, r0], banks, p)
    if not v:
        return
    w = parameters([l0, l1, r1, r0], banks, p)
    if not w:
        return
    left = np.column_stack((l0, l1))
    right = np.column_stack((r1, -r0)) % p
    for ue, vf, wh, i, j in link_choices(u, v, w, left, right, banks, p):
        yids = [i, ue[0], wh[0], vf[0], ue[1], vf[1], wh[1]]
        zids = [j, wh[2], ue[2], ue[3], vf[2], wh[3], vf[3]]
        yield list(zip(xids, yids, zids))


def low_rank_batch(a, p):
    """Indices of matrices of rank at most two."""
    n, dy, dz = a.shape
    for _ in range(2):
        k = a.reshape(n, -1).argmax(axis=1)
        i, j = k//dz, k%dz
        idx = np.arange(n)
        col = a[idx, :, j]
        row = a[idx, i, :]*invs(a[idx, i, j], p)[:, None] % p
        a = (a - col[:, :, None]*row[:, None, :]) % p
    return np.flatnonzero(~np.any(a, axis=(1, 2)))


def line_data(h, line, x, p):
    # Write each point on the line as w + t*h, up to scale.
    q = x[line[0]]
    i = h.argmax()
    j = ((q*h[i] - h*q[i]) % p).argmax()
    coords = x[list(line)][:, [i, j]] @ inverse(np.array([h, q])[:, [i, j]], p) % p
    slopes = coords[:, 0]*invs(coords[:, 1], p) % p
    return [(t, v, l, r) for l, t in zip(line, slopes) for r, v in zip(line, slopes)
            if t != v]


def pair_graph(t, x, center, lines, banks, p):
    """Test each pair of lines before considering all their triples."""
    count = len(lines)
    ker = kernel(x[[center]], p)
    w = x[[line[0] for line in lines]] @ ker.T % p
    i, j = np.triu_indices(count, 1)
    # Killing two lines also kills the center, leaving only two
    # terms of the Strassen sum. This slice has rank at most two.
    normals = np.cross(w[i], w[j]) % p
    slices = (normals @ (ker @ t.reshape(4, -1) % p) % p).reshape(-1, *t.shape[1:])
    hits = low_rank_batch(slices, p)
    if len(hits) > 200:
        # Even on rectangular inputs the slice must be the sum of
        # two allowed outer products. In a rank-two 2x2 projection
        # a left tap determines the opposite term's right tap.
        a = banks[0][0][:, [1, 0]].copy()
        a[:, 1] *= -1
        b = banks[1][0][:, :2]
        good = np.zeros(len(slices), bool)
        m = slices[hits, :2, :2]
        nonsingular = (m[:, 0, 0]*m[:, 1, 1] - m[:, 0, 1]*m[:, 1, 0]) % p != 0
        good[hits[~nonsingular]] = True
        todo = hits[nonsingular]
        # Encode a projective direction as a ratio, with p for infinity.
        ratios = np.where(b[:, 0] == 0, p, b[:, 1]*invs(b[:, 0], p) % p)
        codes = np.unique(ratios)
        codes = np.r_[codes, p + 1]
        for start in range(0, len(todo), 500):
            ix = todo[start:start + 500]
            c = slices[ix, :2, 0] @ a.T % p
            d = slices[ix, :2, 1] @ a.T % p
            z = np.where(c == 0, p, d*invs(c, p) % p)
            matched = codes[np.searchsorted(codes, z)] == z
            good[ix] = matched.sum(axis=1) >= 2
        hits = np.flatnonzero(good)
    out = [set() for _ in lines]
    for l, r in zip(i[hits], j[hits]):
        out[l].add(int(r))
    for l, row in enumerate(out):
        for r in row:
            for k in row & out[r]:
                yield l, r, k


def calibrated_stars(x, stars, basis, p):
    """Once the 2x2 determinant quadric is known, use its rulings."""
    a = (x @ inverse(basis, p) % p).reshape(-1, 2, 2)
    singular = (a[:, 0, 0]*a[:, 1, 1] - a[:, 1, 0]*a[:, 0, 1]) % p == 0
    v = a[:, :, 0].copy()
    empty = ~np.any(v, axis=1)
    v[empty] = a[empty, :, 1]
    dirs = list(map(tuple, unit_rows(v, p)))
    for i, lines in stars:
        if singular[i]:
            continue
        # Each line joins complementary rank-one projectors. The
        # three pairs are the three edges on three column directions.
        adjacent = {}
        for line in lines:
            endpoints = [j for j in line if singular[j]]
            if len(endpoints) != 2:
                continue
            u, w = sorted(dirs[j] for j in endpoints)
            adjacent.setdefault(u, {})[w] = endpoints
        for u, row in adjacent.items():
            for w, uw in row.items():
                others = adjacent.get(w, {})
                for v in row.keys() & others.keys():
                    yield i, [uw, row[v], others[v]]


def solve_block(t, x, stars, banks, p, calibrated=False):
    ans = []
    _, dy, dz = t.shape
    for center, lines in stars:
        h = x[center]
        pts = [line_data(h, line, x, p) for line in lines]
        if len(lines) > 6:
            triples = pair_graph(t, x, center, lines, banks, p)
        else:
            triples = combinations(range(len(lines)), 3)
        for ijk in triples:
            ids = [center] + [lines[k][0] for k in ijk]
            try:
                a = inverse(x[ids].T, p)
            except ValueError:
                continue
            coeff = (a @ t.reshape(4, -1) % p).reshape(4, dy, dz)
            # Fix an order of the three lines. Conjugation in the
            # 2x2 product can realize any permutation of them. Try
            # both orders of the two nonspecial points on each.
            choices = product(*(pts[k] for k in ijk))
            while batch := list(islice(choices, 1024)):
                opts = np.array(batch, np.int64)
                u, v = opts[:, :, 0], opts[:, :, 1]
                # H=a+d, U=c+d, V=a, W=a+b for X=[[a,b],[c,d]].
                # On a line, U=(w+t*H)/(t-v) and H-U is its partner.
                t0 = (coeff[0].ravel() - u @ coeff[1:].reshape(3, -1)).reshape(-1, dy, dz) % p
                s = (u - v)[:, :, None, None]*coeff[None, 1:] % p
                stack = np.empty((len(batch), 2*dy, 2*dz), np.int64)
                stack[:, :dy, :dz] = (t0 + s[:, 1] + s[:, 2]) % p
                stack[:, :dy, dz:] = s[:, 0]
                stack[:, dy:, :dz] = s[:, 2]
                stack[:, dy:, dz:] = (t0 + s[:, 0]) % p
                for j in low_rank_batch(stack, p):
                    xids = [center] + opts[j, :, 2:].ravel().tolist()
                    if not calibrated and min(dy, dz) >= 3:
                        # A nonzero 3x3 minor of a slice is a cubic
                        # divisible by det(X). Its irreducible quadratic
                        # factor is unique, so one such calibration gives
                        # the rank-one directions for all solutions.
                        sample = (np.array([391, 1213, 723, 97]) @ t.reshape(4, -1)
                                  % p).reshape(dy, dz)
                        if len(rref(sample, p)[1]) >= 3:
                            base = x[ids[1:]]
                            mult = invs((u[j] - v[j]) % p, p)
                            f = (base + u[j, :, None]*h) % p * mult[:, None] % p
                            aa = f[1]
                            basis = np.stack([aa, f[2] - aa, f[0] - h + aa, h - aa]) % p
                            tight = calibrated_stars(x, stars, basis, p)
                            return solve_block(t, x, tight, banks, p, True)
                    ans.extend(complete(stack[j], xids, banks, p))
    return ans


def cascade(t, banks, p):
    """The first bank is a full input of length 4*blocks."""
    x, y, z = banks
    d, dy, dz = t.shape
    blocks = d//4
    spans = flats(x, p)
    yz = tables(y, z, p)
    for selection in combinations(spans, blocks):
        mix = np.vstack([s[0] for s in selection])
        try:
            inv = inverse(mix.T, p)
        except ValueError:
            continue
        parts = (inv @ t.reshape(d, -1) % p).reshape(blocks, 4, dy, dz)
        result = []
        for (_, ix, stars), part in zip(selection, parts):
            stars.sort(key=lambda item:(max(map(len, item[1])), len(item[1])))
            programs = solve_block(part, x[:, ix], stars, yz, p)
            if not programs:
                break
            result.append(programs)
        else:
            return result
    return []
