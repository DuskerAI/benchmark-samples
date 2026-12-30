"""Recognize five-product alternating forms in common projective coordinates."""
from collections import defaultdict
from itertools import combinations
import numpy as np
from field import P, unpack, null, inv, rref, lines, lookup, normalize


def skew_maps(t, axis):
    # y = L x makes T(x,y,z) identically zero. There is one free scale
    # per determinant, since the condition applies to all fixed z.
    n = len(t)
    u = t.transpose(0, axis, 3-axis)
    a = np.einsum('ijk,lb->ilkjb', u, np.eye(n, dtype=np.int64))
    a = (a + a.swapaxes(0, 1)) % P
    i, j = np.triu_indices(n)
    return null(a[i, j].reshape(-1, n*n)).reshape(-1, n, n)


def random_map(space, rng):
    n = space.shape[-1]
    for _ in range(10):
        L = np.einsum('i,ijk->jk', rng.integers(P, size=len(space)), space) % P
        if inv(L) is not None:
            return L
    raise ArithmeticError("singular identification")


def split(t, banks, rng):
    # Identify all three spaces, up to independent scales within each block.
    ab, ac = skew_maps(t, 1), skew_maps(t, 2)
    L = random_map(ab, rng)
    v = [banks[0], banks[1] @ L % P, banks[2] @ random_map(ac, rng) % P]
    if len(t) == 3:
        yield v, [list(range(len(a))) for a in v]
        return
    D = inv(L) @ random_map(ab, rng) % P
    groups = defaultdict(lambda: [[], [], []])
    for j, a in enumerate(v):
        b = a @ D % P
        same = (normalize(a) == normalize(b)).all(axis=1)
        for i in np.flatnonzero(same).tolist():
            k = np.flatnonzero(a[i])[0]
            eig = int(b[i, k]) * pow(int(a[i, k]), -1, P) % P
            groups[eig][j].append(i)
    for g in groups.values():
        if min(map(len, g)) < 5:
            continue
        _, cols = rref(v[0][g[0]])
        if len(cols) != 3:
            continue
        yield [b[ids][:, cols] for b, ids in zip(v, g)], g


def incidences(m, ids, common, rng):
    # For each chord of the shared points, store a bit set of potential
    # centers on that line. Two bitwise intersections test a quadrangle.
    n = len(common)
    points = common + sorted(m.keys()-set(common))
    u = np.frombuffer(b''.join(points), dtype=np.int64).reshape(-1, 3)
    num = [ids[m[v]] for v in points]
    chords = [[0]*n for _ in range(n)]
    candidates = defaultdict(list)
    count = 0
    for line in lines(u, rng):
        on = [i for i in line if i < n]
        if len(on) < 2:
            continue
        all_ids = sum(1 << num[i] for i in line)
        for i, j in combinations(on, 2):
            chords[i][j] = chords[j][i] = all_ids
        for i in line:
            ends = [v for v in on if v != i]
            if len(ends) > 1:
                c = num[i]
                nk = len(ends)*(len(ends)-1)//2
                count += nk*sum(len(e)*(len(e)-1)//2 for e in candidates[c])
                candidates[c].append(ends)
    return count, num[:n], chords, candidates


def block_schemes(banks, ids, rng):
    # Four directions occur in all three banks. Their three diagonal points
    # (intersections of opposite sides) provide the remaining product.
    maps = [lookup(b) for b in banks]
    common = sorted(maps[0].keys() & maps[1].keys() & maps[2].keys())
    if len(common) < 4:
        return []
    info = [incidences(m, g, common, rng) for m, g in zip(maps, ids)]
    axis = min(range(3), key=lambda i: info[i][0])
    _, A, _, candidates = info[axis]
    _, B, b_chord, _ = info[(axis+1)%3]
    _, C, c_chord, _ = info[(axis+2)%3]
    out = []
    for a, directions in candidates.items():
        for u, v in combinations(directions, 2):
            for i, j in combinations(u, 2):
                bi, bj = b_chord[i], b_chord[j]
                ci, cj = c_chord[i], c_chord[j]
                for k, l in combinations(v, 2):
                    # The two chords involved in each intersection have
                    # no common endpoint, and are necessarily distinct.
                    for h, m in ((k, l), (l, k)):
                        b = bi[h] & bj[m]
                        if b and (c := ci[m] & cj[h]):
                            p = [(a, b.bit_length()-1, c.bit_length()-1),
                                 (A[i], B[m], C[h]), (A[j], B[h], C[m]),
                                 (A[h], B[j], C[i]), (A[m], B[i], C[j])]
                            out.append(tuple(x[3-axis:]+x[:3-axis] for x in p))
    return out


def solve(mode, rng):
    t, banks = unpack(mode)
    programs = [block_schemes(v, g, rng) for v, g in split(t, banks, rng)]
    if len(programs) == len(t)//3 and all(programs):
        return programs
    return []
