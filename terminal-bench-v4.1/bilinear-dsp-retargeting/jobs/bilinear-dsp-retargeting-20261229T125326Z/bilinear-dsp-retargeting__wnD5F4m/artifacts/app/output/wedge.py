"""Programs for the alternating trilinear form in three dimensions."""
import itertools
from collections import defaultdict

import numpy as np

import field
from field import norm, echelon, invert, reciprocals


def align(T):
    # Recover H such that T(x,Hx,z) = 0 for all x,z.
    eqs = np.einsum('ijk,hl->ihkjl', T, np.eye(3, dtype=np.int64))
    eqs = (eqs + eqs.swapaxes(0, 1)).reshape(-1, 9)
    a, c, _ = echelon(eqs)
    if len(c) != 8:
        return None
    h = np.ones(9, dtype=np.int64)
    free = next(j for j in range(9) if j not in c)
    h[c] = -a[:8, free] % field.P
    return h.reshape(3, 3)


def reduce_bank(T, V, axis):
    M = T.swapaxes(0, axis).reshape(V.shape[1], -1)
    _, piv, rows = echelon(M)
    if len(piv) != 3:
        return
    G = M[:, piv]
    v = V[:, rows]
    valid = (v @ (G @ invert(G[rows]) % field.P).T % field.P == V).all(axis=1)
    return rows, np.flatnonzero(valid), v[valid]


def quads(A, core, lines):
    through = defaultdict(list)
    for arm in lines:
        ids = [t for t in arm if t in core]
        if len(ids) < 2:
            continue
        for o in arm:
            others = [x for x in ids if x != o]
            if len(others) >= 2:
                through[o].append(others)
    for o, arms in through.items():
        if len(arms) < 2:
            continue
        pairs = []
        edge = []
        for i, line in enumerate(arms):
            for x, y in itertools.combinations(line, 2):
                pairs.append((x, y))
                edge.append(i)
        x, y = np.array(pairs).T
        part = np.array(edge)
        t = (A[o, 1] - A[y, 1]) * reciprocals(A[x, 1] - A[y, 1]) % field.P
        points = A[x] * t[:, None] % field.P
        # The two selected pairs have opposite sides meeting at O.
        # Rescale them so x+y=z+w=O. The other two diagonal points
        # are then x-z and x-w.
        ends = np.searchsorted(part, part, side='right')
        counts = len(part) - ends
        stops = counts.cumsum()
        for start in range(0, int(stops[-1]), 100000):
            k = np.arange(start, min(start + 100000, int(stops[-1])))
            a = stops.searchsorted(k, side='right')
            b = k - stops[a] + len(part)
            yield o, x, y, points, a, b


def solve_wedge(T, A, B, C, lines, rng):
    # Identify all three spaces projectively by the kernels of the
    # slices of the alternating form.
    left = reduce_bank(T, B, 1)
    right = reduce_bank(T, C, 2)
    if left is None or right is None:
        return []
    rb, ib, Bsmall = left
    rc, ic, Csmall = right
    T = T[:, rb][:, :, rc]
    hb, hc = align(T), align(T.transpose(0, 2, 1))
    if hb is None or hc is None:
        return []
    ids = sorted(set(x for line in lines for x in line))
    Bsmall = Bsmall @ hb % field.P
    Csmall = Csmall @ hc % field.P
    banks = [A[ids], Bsmall, Csmall]
    for _ in range(12):
        rot = rng.integers(field.P, size=(3, 3))
        coords = [norm(v @ rot % field.P) for v in banks]
        if all(w[:, 0].all() for w in coords) and len(np.unique(coords[0][:, 1])) == len(ids):
            break
    else:
        return []
    AA = np.zeros_like(A)
    AA[ids] = coords[0]
    idxB, idxC = [{v.tobytes(): int(i) for v, i in zip(u, ix)}
               for u, ix in zip(coords[1:], (ib, ic))]
    # In a five-product determinant formula, each bank uses the same
    # four points of a projective frame and one of its diagonal points.
    core = {i: (idxB[v.tobytes()], idxC[v.tobytes()]) for i, v in zip(ids, coords[0])
          if v.tobytes() in idxB and v.tobytes() in idxC}
    filt = np.zeros(1 << 18, dtype=bool)
    mask = len(filt) - 1
    for w in coords[1:]:
        filt[w[:, 1] & mask] = True
    out = []
    for o, x, y, points, a, b in quads(AA, core, lines):
        if len(a) > 120:
            # Screen the first diagonal by an affine coordinate.
            u = points[a, 0] - points[b, 0]
            v = points[a, 1] - points[b, 1]
            good = filt[(v * reciprocals(u) % field.P) & mask]
            a, b = a[good], b[good]
        if not len(a):
            continue
        one = norm(points[a] - points[b])
        two = norm(points[a] + points[b] - AA[o])
        for l, r, s, t in zip(a.tolist(), b.tolist(), one, two):
            for db, dc, rev in ((s, t, False), (t, s, True)):
                j = idxB.get(db.tobytes())
                if j is None:
                    continue
                k = idxC.get(dc.tobytes())
                if k is None:
                    continue
                p, q = int(x[l]), int(y[l])
                u, v = int(x[r]), int(y[r])
                if rev:
                    u, v = v, u
                out.append(((o, j, k), (p, core[v][0], core[u][1]),
                            (q, core[u][0], core[v][1]), (u, core[q][0], core[p][1]),
                            (v, core[p][0], core[q][1])))
    return out
