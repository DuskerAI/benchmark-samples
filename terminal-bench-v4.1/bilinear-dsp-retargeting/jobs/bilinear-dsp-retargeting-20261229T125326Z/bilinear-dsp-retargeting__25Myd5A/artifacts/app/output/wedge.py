"""Five products for an alternating three-form in dimension three."""

from collections import defaultdict
from itertools import combinations
import numpy as np

from modlin import kernel, inverse, unit_rows
from geometry import through, span_rows, intersection


def align(slices, blocks, p, rng):
    # A change S of the second input that makes all slices skew
    # symmetric aligns that input with the first. Such changes have
    # just one free scalar for each determinant block.
    d = len(slices)
    ix, jx = np.triu_indices(d)
    a = np.zeros((len(ix), d, d, d), np.int64)
    a[np.arange(len(ix)), :, :, jx] += slices[:, ix, :].transpose(1, 0, 2)
    a[np.arange(len(ix)), :, :, ix] += slices[:, jx, :].transpose(1, 0, 2)
    basis = kernel(a.reshape(-1, d*d) % p, p)
    if len(basis) != blocks:
        raise ValueError('unexpected space of skew symmetrizers')
    return (rng.integers(1, p, (2, blocks)) @ basis % p).reshape(2, d, d)


def pencils(points, table, p):
    centers = list(table)
    result = []
    for g, lines in through(points, np.array(centers, np.int64), p, 2):
        labels = {i:j for j, line in enumerate(lines) for i in line}
        mask = sum(1 << i for i in labels)
        result.append((centers[g], labels, mask))
    return result


def quadrangles(tables, p):
    # Four common points form a quadrangle. Its three diagonal
    # points must occur on the three respective axes.
    common = sorted(set(tables[0]) & set(tables[1]) & set(tables[2]))
    if len(common) < 4:
        return
    v = np.array(common, np.int64)
    first = pencils(v, tables[0], p)
    second = pencils(v, tables[1], p)
    for a, left, amask in first:
        for b, right, bmask in second:
            shared = amask & bmask
            if a == b or shared.bit_count() < 4:
                continue
            # Label a common point by the two lines from a and b
            # to it. The four vertices must give all combinations
            # of two lines through a and two lines through b.
            rows = {}
            while shared:
                bit = shared & -shared
                shared ^= bit
                i = bit.bit_length() - 1
                rows.setdefault(left[i], {})[right[i]] = i
            for row, col in combinations((d for d in rows.values() if len(d) > 1), 2):
                for j, k in combinations(row.keys() & col.keys(), 2):
                    indices = (row[j], row[k], col[j], col[k])
                    i0, i1, i2, i3 = indices
                    c = intersection(v[i0], v[i3], v[i1], v[i2], p)
                    if c not in tables[2]:
                        continue
                    center = (tables[0][a], tables[1][b], tables[2][c])
                    # The B and C factors pair across the C and B
                    # diagonals respectively.
                    yield [center] + [
                        (tables[0][common[indices[t]]],
                         tables[1][common[indices[t ^ 3]]],
                         tables[2][common[indices[t ^ 2]]]) for t in range(4)
                    ]


def wedge(t, banks, p, rng):
    d = len(t)
    blocks = d//3
    s, r = align(t.transpose(2, 0, 1), blocks, p, rng)
    u, _ = align(t.transpose(1, 0, 2), blocks, p, rng)
    aligned = [banks[0], banks[1] @ s % p, banks[2] @ u % p]
    # A second alignment labels each block by a different eigenvalue.
    z = inverse(s, p) @ r % p
    parts = defaultdict(list)
    a = aligned[0]
    az = a @ z % p
    for i, (v, w) in enumerate(zip(a, az)):
        h = v.argmax()
        if v[h] and not np.any((v*w[h] - w*v[h]) % p):
            parts[int(w[h])*pow(int(v[h]), -1, p) % p].append(i)
    if len(parts) != blocks:
        raise ValueError('could not separate alternating blocks')
    choices = []
    for indices in parts.values():
        basis, keep = span_rows(a[indices], p)
        if len(keep) != 3:
            raise ValueError('degenerate determinant')
        tables = []
        for vecs in aligned:
            inside = np.flatnonzero(~np.any((vecs[:, keep] @ basis - vecs) % p, axis=1))
            dirs = unit_rows(vecs[inside][:, keep], p)
            tables.append({tuple(v):int(i) for i, v in zip(inside, dirs) if v.any()})
        choices.append(list(quadrangles(tables, p)))
    return choices
