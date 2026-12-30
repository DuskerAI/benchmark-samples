"""Search for calibrated copies of the seven-product 2 by 2 formula."""
import itertools
from collections import defaultdict
import numpy as np
from field import (P, inv, inverse, normalize, null, rref, unpack, restore,
                   lookup, lines, key)

# Rows represent linear forms on row-major entries of X,Y,Z for tr(XYZ).
SX = np.array([[1, 0, 0, 1], [0, 0, 1, 1], [1, 0, 0, 0], [0, 0, 0, 1], [1, 1, 0, 0],
               [-1, 0, 1, 0], [0, 1, 0, -1]], dtype=np.int64)
SY = np.array([[1, 0, 0, 1], [1, 0, 0, 0], [0, 1, 0, -1], [-1, 0, 1, 0], [0, 0, 0, 1],
               [1, 1, 0, 0], [0, 0, 1, 1]], dtype=np.int64)
SZ = np.array([[1, 0, 0, 1], [0, 1, 0, -1], [0, 0, 1, 1], [1, 1, 0, 0], [-1, 0, 1, 0],
               [0, 0, 0, 1], [1, 0, 0, 0]], dtype=np.int64)
K = SX[[0, 1, 2, 4]]
PAIRS = [(1, 5), (2, 3), (4, 6)]
FLIPS = np.array(list(itertools.product((0, 1), repeat=3)))
STEPS = []
for signs in FLIPS:
    M = np.eye(4, dtype=np.int64)
    M[0, 1:] = signs
    for i in range(3):
        M[i+1, i+1] = 1-2*signs[i]
    STEPS.append(K.T @ M)
STEPS = np.array(STEPS)


def star_cost(star):
    # Number of ways to choose two endpoints on each of three lines.
    a = b = c = 0
    for g in star[1]:
        w = len(g)*(len(g)-1)//2
        a, b, c = a+w, b+a*w, c+b*w
    return c


def stars(A, rng):
    # In the full axis of every block the seven taps consist of a
    # center and three pairs, each on a line through the center.
    through = defaultdict(list)
    for line in lines(A, rng):
        for i in line:
            through[i].append(tuple(j for j in line if j != i))
    spaces = {}
    for center, arms in through.items():
        if len(arms) < 3:
            continue
        def locate(dirs):
            head = [center]+[g[0] for g in dirs]
            space, p = rref(A[head])
            if len(p) == 4:
                code = space[:4].tobytes()
                if code not in spaces:
                    spaces[code] = (space[:4], p, [])
                spaces[code][2].append((center, dirs))
            return len(p)
        if locate(arms) > 4:
            for dirs in itertools.combinations(arms, 3):
                locate(dirs)
    return list(spaces.values())


def normalized_pairs(v, center, group):
    # Scale both endpoints so their sum is the center.
    a = v[center]
    k = np.flatnonzero(a)[0]
    u = v[group[0]]
    l = np.flatnonzero((a[k]*u-u[k]*a)%P)[0]
    for i, j in itertools.combinations(group, 2):
        u, w = v[i], v[j]
        det = (u[k]*w[l]-u[l]*w[k]) % P
        if det:
            alpha = (a[k]*w[l]-a[l]*w[k]) % P * inverse(det) % P
            yield i, j, u*alpha % P


def rank_two(u):
    """Filter matrices of rank <= 2 in a batch using two elimination steps."""
    v = u.copy()
    ids = np.arange(len(v))
    for _ in range(2):
        mask = v != 0
        r = mask.any(axis=2).argmax(axis=1)
        c = mask[ids, r].argmax(axis=1)
        v = (v*v[ids, r, c, None, None]-v[ids, :, c][:, :, None]*v[ids, r, None, :]) % P
    return np.flatnonzero(~v.any(axis=(1, 2)))


def directions(A, center, arms, T):
    if len(arms) <= 5:
        yield from itertools.combinations(arms, 3)
        return
    # Vanishing on the center and any two chosen lines leaves only
    # two products. Thus each pair gives a slice of rank at most two.
    H = null(A[center, None])
    pts = A[[g[0] for g in arms]] @ H.T % P
    i, j = np.triu_indices(len(arms), 1)
    adj = [set() for _ in arms]
    for a in range(0, len(i), 1024):
        x, y = i[a:a+1024], j[a:a+1024]
        s = np.cross(pts[x], pts[y]) % P @ H % P
        mat = s @ T.reshape(4, -1) % P
        ok = rank_two(mat.reshape(len(s), *T.shape[1:]))
        for h, k in zip(x[ok].tolist(), y[ok].tolist()):
            adj[h].add(k)
    for i, js in enumerate(adj):
        for j in js:
            for k in js & adj[j]:
                yield arms[i], arms[j], arms[k]


def layouts(A, T, entries):
    # With X calibrated, the four matrix slices join into one matrix
    # R[(j,m),(i,n)] = sum_k Y[j,k,m] Z[k,i,n] of rank at most two.
    m, n = T.shape[1:]
    t = T.reshape(4, -1)
    probes = np.array([[3, 83, 7, 79], [11, 5, 43, 53]], dtype=np.int64)
    unique = len(rank_two((probes @ t % P).reshape(-1, m, n))) < 2
    singular = None
    for center, arms in sorted(entries, key=star_cost):
        if singular is not None:
            if singular[center]:
                continue
            arms = [tuple(i for i in arm if singular[i]) for arm in arms]
            arms = [g for g in arms if len(g) >= 2]
        for dirs in directions(A, center, arms, T):
            endpoints = [list(normalized_pairs(A, center, line)) for line in dirs]
            for choice in itertools.product(*endpoints):
                Q = np.array([A[center]]+[z for i, j, z in choice])
                Qi = inv(Q.T)
                if Qi is None:
                    continue
                slices = Qi @ t % P
                # The three unordered pairs are interchangeable by conjugation
                # permuting the three projective directions of the formula.
                x = (STEPS @ slices % P).reshape(8, 2, 2, m, n)
                R = x.transpose(0, 2, 3, 1, 4).reshape(8, 2*m, 2*n)
                tried_projection = False
                for z in rank_two(R):
                    v, piv = rref(R[z])
                    if len(piv) == 1 and not tried_projection:
                        pairs = [x[:2] for x in choice]
                        yield [center]+pairs, slices.reshape(4, m, n), None
                        tried_projection = True
                    if len(piv) != 2:
                        continue
                    if unique and singular is None:
                        # Any nonzero 3x3 minor of a slice is a cubic
                        # divisible by det(X). Its irreducible quadratic
                        # factor is unique, so the dual rank-one quadric
                        # is the same for every subsequent calibration.
                        f = A @ Qi.T % P @ STEPS[z].T % P
                        singular = (f[:, 0]*f[:, 3]-f[:, 1]*f[:, 2]) % P == 0
                    ids = [center]+[None]*6
                    for i, (p, q) in enumerate(PAIRS):
                        s = FLIPS[z, i]
                        ids[p], ids[q] = choice[i][s], choice[i][1-s]
                    yield ids, R[z][:, piv].reshape(2, m, 2), v[:2].reshape(2, 2, n)


def tap_maps(Y, Z):
    # Every factorization of R has the form YJ, J^-1 Z. Projectively
    # the inverse of a 2x2 matrix is linear in its four entries.
    B = np.einsum('sjl,jmk->sklm', SY.reshape(7, 2, 2), Y).reshape(7, 4, -1)
    C = np.einsum('ski,liw->sklw', SZ.reshape(7, 2, 2), Z).reshape(7, 4, -1)
    C = C[:, [3, 1, 2, 0]]
    C[:, 1:3] *= -1
    return B % P, C % P


def matches(js, maps, lookups):
    ids = np.flatnonzero((js[:, 0]*js[:, 3]-js[:, 1]*js[:, 2])%P)
    chosen = np.zeros((len(js), 2, 7), dtype=np.int64)
    for k in (0, 1, 4, 2, 3, 5, 6):
        for s in range(2):
            if not len(ids):
                return
            v = normalize(js[ids] @ maps[s][k] % P)
            d = lookups[s]
            taps = [d.get(x.tobytes(), -1) for x in v]
            chosen[ids, s, k] = taps
            ids = ids[chosen[ids, s, k] >= 0]
    for idx in ids:
        yield chosen[idx].tolist()


def constraints(M, H, bank):
    # Impose projective membership of J M in a bank while J belongs
    # to a subspace with row basis H.
    F = H @ M % P
    R, piv = rref(F)
    if not piv:
        return None
    match = np.flatnonzero((bank[:, piv] @ R[:len(piv)] % P == bank).all(axis=1))
    if not len(match):
        return None
    if len(piv) == 1:
        return 1, None, None
    # Invert the independent columns on a complement of the kernel.
    _, rows = rref(F[:, piv].T)
    part = bank[match][:, piv] @ inv(F[rows][:, piv]) % P @ H[rows] % P
    return len(piv), part, null(F.T) @ H % P


def possible_j(maps, banks, H):
    # This also works for projections on which neither center has rank 4.
    best = None
    for k in (0, 1, 4, 2, 3, 5, 6):
        for s in range(2):
            task = constraints(maps[s][k], H, banks[s])
            if task is None:
                return
            r, part, ker = task
            if r == 1:
                continue
            if r == len(H):
                yield part
                return
            score = len(part)**(1/(r-1))
            if best is None or score < best[0]:
                best = (score, part, ker)
    if best is None:
        yield H
        return
    for row in best[1]:
        yield from possible_j(maps, banks, np.vstack((row, best[2])))


# The six noncentral B taps use YJ evaluated on one of e0,e1,e0+e1.
# The six C taps involve the same directions by the adjugate identity.
# Each projective image Jv is thus constrained by four bank lookups.
LINKS = (([0, 2], (1, 3), (2, 5)), ([1, 3], (2, 4), (3, 6)), ([0, 2], (5, 6), (1, 4)))


def projective_images(maps, banks, lookups):
    images = []
    for rows, b, c in LINKS:
        v = None
        constraints2 = [(s, maps[s][k, rows]) for s, ids in enumerate((b, c)) for k in ids]
        for axis, M in constraints2:
            _, cols = rref(M)
            if len(cols) == 2:
                v = normalize(banks[axis][:, cols] @ inv(M[:, cols]) % P)
                break
        if v is None:
            return None
        for axis, M in constraints2:
            d = lookups[axis]
            points = normalize(v @ M % P)
            v = v[[i for i, p in enumerate(points) if p.tobytes() in d]]
            if not len(v):
                return []
        images.append(v)
    return images


def matrices(maps, banks, lookups):
    # If either center determines J directly, try each tap as the center.
    for M, bank in zip(maps, banks):
        _, cols = rref(M[0])
        if len(cols) == 4:
            yield bank[:, cols] @ inv(M[0][:, cols]) % P
            return
    images = projective_images(maps, banks, lookups)
    if images is None:
        # A singular projection can erase an entire projective parameter.
        yield from possible_j(maps, banks, np.eye(4, dtype=np.int64))
        return
    if not images:
        return
    a, b, c = images
    for start in range(0, len(a)*len(b)*len(c), 4096):
        idx = np.arange(start, min(start+4096, len(a)*len(b)*len(c)))
        u, v, w = a[idx//(len(b)*len(c))], b[idx//len(c)%len(b)], c[idx%len(c)]
        x = (w[:, 0]*v[:, 1]-w[:, 1]*v[:, 0]) % P
        y = (u[:, 0]*w[:, 1]-u[:, 1]*w[:, 0]) % P
        yield np.stack((x[:, None]*u, y[:, None]*v), axis=2).reshape(-1, 4) % P


def splits(w, bank, d):
    """Write w as u-v along available directions. Return indices and v."""
    a = d.get(key(w))
    if a is not None:
        yield a, None, np.zeros_like(w)
        yield None, a, -w % P
        return
    # Directions on the same projective line through w can be paired.
    H = null(w[None, :])
    proj = normalize(bank @ H.T % P)
    seen = defaultdict(list)
    k = np.flatnonzero(w)[0]
    for j, h in enumerate(proj):
        same = seen[h.tobytes()]
        v = bank[j]
        if same:
            l = np.flatnonzero((w[k]*v - v[k]*w) % P)[0]
            for i in same:
                u = bank[i]
                det = (v[k]*u[l] - v[l]*u[k])%P
                beta = (w[l]*u[k] - w[k]*u[l])%P * inverse(det)%P
                y = beta*v % P
                yield i, j, y
                yield j, i, (-w-y)%P
        same.append(j)


def split_choices(D, dirs, options, C):
    # The remaining center term has direction c in C. Contracting with
    # a vector perpendicular to c removes it. Two of the resulting scalar
    # coefficients follow from the third by a two by two linear system.
    _, pair = rref(dirs.T)
    if len(pair) < 2 or np.prod([len(g) for g in options]) < 4096:
        yield from itertools.product(*options)
        return
    a, b = pair[:2]
    k = 3-a-b
    _, rows = rref(dirs[[a, b]])
    F = inv(dirs[[a, b]][:, rows].T)
    M = F @ D[rows] % P
    h = F @ dirs[k, rows] % P
    vals = [np.stack([v for _, v in g]) for g in options]
    for c in C:
        t = null(c[None, :])[0]
        left = vals[a] @ t % P
        right = vals[b] @ t % P
        goals = (M @ t % P - (vals[k] @ t % P)[:, None]*h) % P
        candidates = np.flatnonzero(np.isin(goals[:, 0], left) & np.isin(goals[:, 1], right))
        for j in candidates:
            for u in np.flatnonzero(left == goals[j, 0]):
                for v in np.flatnonzero(right == goals[j, 1]):
                    x = [None]*3
                    x[a], x[b], x[k] = options[a][u], options[b][v], options[k][j]
                    yield x


def projected_schemes(a, S, banks, lookups, order):
    # If one of the internal matrix maps drops a dimension, the joined
    # matrix can have rank one. In this case each isolated pair shares a
    # direction in one bank. Split the other factor along a secant line.
    for side in range(2):
        D, *Ms = S if not side else S.transpose(0, 2, 1)
        B, C = banks[side], banks[1-side]
        bm, cm = lookups[side], lookups[1-side]
        axes = order if not side else [order[0], order[2], order[1]]
        options = []
        dirs = []
        for pair, M in zip(a[1:], Ms):
            if not M.any():
                break
            x, y = np.unravel_index(M.argmax(), M.shape)
            b = bm.get(key(M[:, y]))
            if b is None:
                break
            w = M[x]*inverse(B[b, x])%P
            group = []
            for u, v, corr in splits(w, C, cm):
                t = []
                if u is not None:
                    t.append((pair[0], b, u))
                if v is not None:
                    t.append((pair[1], b, v))
                group.append((t, corr))
            if not group:
                break
            options.append(group)
            dirs.append(B[b])
        if len(options) != 3:
            continue
        dirs = np.array(dirs)
        for (p, U), (q, V), (r, W) in split_choices(D, dirs, options, C):
            R = (D - dirs.T @ np.array([U, V, W])) % P
            if not R.any():
                yield restore(p+q+r, axes)
                continue
            x, y = np.unravel_index(R.argmax(), R.shape)
            if not np.array_equal(R*R[x, y]%P, R[:, y, None]*R[x]%P):
                continue
            b = bm.get(key(R[:, y]))
            c = cm.get(key(R[x]))
            if b is not None and c is not None:
                yield restore(p+q+r+[(a[0], b, c)], axes)


def solve_block(A, T, entries, banks, lookups, order):
    schemes = set()
    for a, Y, Z in layouts(A, T, entries):
        if Z is None:
            schemes.update(tuple(sorted(x)) for x in projected_schemes(a, Y, banks, lookups, order))
            continue
        maps = tap_maps(Y, Z)
        for js in matrices(maps, banks, lookups):
            for b, c in matches(js, maps, lookups):
                schemes.add(tuple(sorted(restore(zip(a, b, c), order))))
    return sorted(schemes)


def solve(mode, rng):
    shape = np.shape(mode['target'])
    nblocks = max(shape)//4
    choices = []
    for a in range(3):
        if shape[a] != 4*nblocks:
            continue
        order = [a, (a+1)%3, (a+2)%3]
        t, (A, B, C) = unpack(mode, order)
        v = stars(A, rng)
        if len(v) >= nblocks:
            score = sum(star_cost(star) for _, _, z in v for star in z)
            choices.append((len(v), score, order, t, A, B, C, v))
    for _, _, order, t, A, B, C, spaces in sorted(choices, key=lambda x:x[:2]):
        lookups = [lookup(B), lookup(C)]
        spaces.sort(key=lambda x:-len(x[2]))
        for blocks in itertools.combinations(spaces, nblocks):
            S = np.vstack([b[0] for b in blocks])
            M = inv(S.T)
            if M is None:
                continue
            tensors = (M @ t.reshape(len(A[0]), -1) % P).reshape(nblocks, 4, *t.shape[1:])
            groups = []
            for T, (_, p, entries) in zip(tensors, blocks):
                schemes = solve_block(A[:, p], T, entries, (B, C), lookups, order)
                if not schemes:
                    break
                groups.append(schemes)
            if len(groups) == nblocks:
                return groups
    return []
