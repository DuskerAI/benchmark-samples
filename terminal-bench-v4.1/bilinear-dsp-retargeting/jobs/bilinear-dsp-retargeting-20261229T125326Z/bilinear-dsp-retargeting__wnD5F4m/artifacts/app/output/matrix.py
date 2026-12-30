"""Synthesis of 2 by 2 blocks via the two-dimensional internal index.

On the full axis the seven forms of a Strassen algorithm consist of a
central trace and three pairs lying on lines through it. An orientation
of these pairs gives the four matrix entries. Once the right orientation
has been found, a rank two factorization and a final change of basis
suffice to generate and check the other two banks.
"""
import itertools
import numpy as np

import field
from field import invert, norm, echelon, batch_inverse, lookup, reciprocals


def coords(rows, basis):
    """Coordinates of those rows that lie in the span of the given columns."""
    _, _, ids = echelon(basis, reduced=False)
    if len(ids) < basis.shape[1]:
        return None
    x = rows[:, ids] @ invert(basis[ids]).T % field.P
    return x[(x @ basis.T % field.P == rows).all(axis=1)]


def adj(H):
    return H[:, [3, 2, 1, 0]] * np.array([1, -1, -1, 1])


def from_directions(B, C, Y1, Y2, Z1, Z2):
    # If both outer banks are projections, a center tap might not
    # determine H. Each of the three directions g,h,g+h occurs twice on
    # the left and, turned by 90 degrees, twice on the right.
    def perpendicular(Z):
        return np.column_stack((-Z[:, 1], Z[:, 0])) % field.P
    maps = [(B, Y1), (B, Y2), (B, (Y1 - Y2) % field.P), (C, perpendicular(Z1)), (C, perpendicular(Z2)),
            (C, perpendicular(Z1 + Z2))]
    dirs = []
    for bank, mat in maps:
        g = coords(bank, mat)
        dirs.append(set(map(tuple, norm(g).tolist())) if g is not None else None)
    choices = []
    for ix in ((0, 2, 4, 5), (1, 2, 3, 5), (0, 1, 3, 4)):
        valid = [dirs[i] for i in ix if dirs[i] is not None]
        if not valid:
            return
        choices.append(sorted(set.intersection(*valid)))
    if any(not seq for seq in choices):
        return
    it = itertools.product(*choices)
    while batch := list(itertools.islice(it, 50000)):
        u, v, w = np.array(batch, dtype=np.int64).transpose(1, 0, 2)
        # Scale the first two directions so the third is their sum.
        x = (v[:, 1] * w[:, 0] - v[:, 0] * w[:, 1]) % field.P
        y = (u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]) % field.P
        ok = (x != 0) & (y != 0) & ((u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) % field.P != 0)
        if ok.any():
            yield np.hstack((u * x[:, None], v * y[:, None]))[ok] % field.P


def complete(K, B, C, idxB, idxC, terms):
    # In the inferred matrix coordinates K[(j,u),(i,v)] is the
    # coefficient of X_ij * y_u * z_v. It must factor as Y times Z^T.
    red, cols, _ = echelon(K)
    if len(cols) != 2:
        return
    Y1, Y2 = np.split(K[:, cols], 2)
    Z1, Z2 = np.split(red[:2].T, 2)
    # All factorizations of this rank two matrix differ by an invertible
    # matrix H in Y and the inverse transpose in Z.
    cand = coords(B, np.column_stack((Y1, Y2)))
    if cand is not None:
        batches = [cand]
    else:
        other = coords(C, np.column_stack((Z1, Z2)))
        if other is not None:
            batches = [adj(other) % field.P]
        else:
            batches = from_directions(B, C, Y1, Y2, Z1, Z2)
    for H in batches:
        H = H[(H[:, 0] * H[:, 3] - H[:, 1] * H[:, 2]) % field.P != 0]
        if not len(H):
            continue
        g, h = H[:, :2], H[:, 2:]
        # H is stored column-major, its inverse G row-major,
        # up to the common determinant factor.
        G = adj(H)
        r, s = G[:, :2], G[:, 2:]
        e, f, d, l = g @ Y1.T % field.P, h @ Y1.T % field.P, g @ Y2.T % field.P, h @ Y2.T % field.P
        a, b, c, m = r @ Z1.T % field.P, r @ Z2.T % field.P, s @ Z1.T % field.P, s @ Z2.T % field.P
        left = norm(np.stack((e + l, e, f - l, d - e, l, e + f, d + l), axis=1))
        right = norm(np.stack((a + m, b - m, c + m, a + b, c - a, m, a), axis=1))
        for x, y in zip(left, right):
            bidx = [idxB.get(v.tobytes()) for v in x]
            if None in bidx:
                continue
            cidx = [idxC.get(v.tobytes()) for v in y]
            if None in cidx:
                continue
            yield tuple(sorted(zip(terms, bidx, cidx)))


def arms_at(A, o, lines):
    """Write the central direction O as the sum of each pair of arms."""
    result = []
    for line in lines:
        i, j = np.triu_indices(len(line), 1)
        a, b = np.array(line)[i], np.array(line)[j]
        U = A[[o, line[0]]]
        _, cols, _ = echelon(U, reduced=False)
        if len(cols) < 2:
            continue
        vals = A[list(line)][:, cols] @ invert(U[:, cols]) % field.P
        if not np.array_equal(vals @ U % field.P, A[list(line)]):
            continue
        scales = vals[:, 0] * reciprocals(vals[:, 1]) % field.P
        alpha = vals[i, 1] * (scales[i] - scales[j]) % field.P
        p = A[a] * reciprocals(alpha[:, None]) % field.P
        q = (A[o] - p) % field.P
        result.append([(int(aa), int(bb), x, y) for aa, bb, x, y in zip(a, b, p, q)])
    return result


def raw_stars(arms):
    for group in itertools.combinations(arms, 3):
        for edges in itertools.product(*group):
            variants = [[(a, b, p), (b, a, q)] for a, b, p, q in edges]
            yield from itertools.product(*variants)


def on_quadric(A, o, arms, Q):
    # In full coordinates the six noncentral forms are rank-one
    # matrices. They are on the determinant quadric and adjacent
    # endpoints on the same ruling have zero polar product.
    val = int(A[o] @ Q % field.P @ A[o] % field.P)
    if val == 0:
        return
    pts = []
    for arm in arms:
        for a, b, p, q in arm:
            if not (p @ Q % field.P @ p % field.P or q @ Q % field.P @ q % field.P):
                pts.extend([(a, b, p), (b, a, q)])
                break
    if len(pts) < 6:
        return
    W = np.array([x[2] for x in pts])
    pol = ((W @ Q % field.P) @ W.T * 2) % field.P
    for i, j in zip(*np.nonzero(np.triu(pol == val, 1))):
        if i // 2 == j // 2:
            continue
        for k in np.flatnonzero((pol[i] == 0) & (pol[j] == 0)):
            if k // 2 > j // 2:
                yield (pts[i], pts[j], pts[k])


def calibrations(A, o, candidates, T):
    """Test orientations of the three lines by a rank-two flattening."""
    t = T.reshape(4, -1)
    b, c = T.shape[1:]
    while batch := list(itertools.islice(candidates, 2048)):
        u, v, w = np.array([[p[2] for p in x] for x in batch]).transpose(1, 0, 2)
        # Canonical oriented arms are a, c+d and a+b, with O=a+d.
        d = A[o] - u
        X = np.stack((u, w - u, v - d, d), axis=1) % field.P
        inv, ranks = batch_inverse(X)
        R = (inv.transpose(0, 2, 1) @ t % field.P).reshape(-1, 2, 2, b, c)
        matrices = R.transpose(0, 2, 3, 1, 4).reshape(-1, 2 * b, 2 * c)
        # First discard candidates with a nonsingular 3 by 3 minor.
        good = ranks == 4
        for start in (0, 1):
            rows = [start, b - 1 + start, b + start]
            cols = [start, c - 1 + start, c + start]
            minor = matrices[:, rows][:, :, cols]
            x, y, z = minor.transpose(1, 2, 0)
            det = ((x[0] * y[1] - x[1] * y[0]) % field.P * z[2] +
                   (x[1] * y[2] - x[2] * y[1]) % field.P * z[0] +
                 (x[2] * y[0] - x[0] * y[2]) % field.P * z[1]) % field.P
            good &= det == 0
        for r in np.flatnonzero(good).tolist():
            K = matrices[r]
            if len(echelon(K, reduced=False)[1]) != 2:
                continue
            (aa, dd, _), (cd, ac, _), (ab, db, _) = batch[r]
            yield K, inv[r], (o, cd, aa, dd, ab, ac, db)


def solve_matrix(T, A, B, C, through):
    idxB, idxC = lookup(B), lookup(C)
    result = set()
    det = np.array([[0, 0, 0, 1], [0, 0, -1, 0], [0, -1, 0, 0], [1, 0, 0, 0]], dtype=np.int64)
    Q = None

    def cost(o):
        x, y, z = 0, 0, 0
        for l in through[o]:
            k = len(l) * (len(l) - 1)
            x, y, z = x + k, y + x * k, z + y * k
        return z

    order = sorted(through, key=cost)
    for o in order:
        if Q is not None and not (A[o] @ Q % field.P @ A[o] % field.P):
            continue
        arms = arms_at(A, o, through[o])
        possible = raw_stars(arms) if Q is None else on_quadric(A, o, arms, Q)
        for K, inv, terms in calibrations(A, o, possible, T):
            if Q is None:
                Q = (inv @ det % field.P) @ inv.T % field.P
            result.update(complete(K, B, C, idxB, idxC, terms))
    return list(result)
