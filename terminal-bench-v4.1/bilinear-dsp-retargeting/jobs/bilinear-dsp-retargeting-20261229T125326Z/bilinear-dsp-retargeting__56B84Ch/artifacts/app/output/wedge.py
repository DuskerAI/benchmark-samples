"""Five-term decompositions of the alternating three-form."""
from collections import defaultdict
from itertools import combinations
import numpy as np
from dsp_math import align, inverse, normal, rich_lines


def block_indices(problem):
    """Put covectors from all banks into the first coordinate system.

    The space of skew alignments consists of independent scalar choices
    on the blocks. A ratio of two alignments acts by a different eigenvalue
    on each block, so we can test membership without finding eigenvalues.
    """
    p, t = problem.p, problem.t
    n = len(t)
    aligned = [problem.v[0]]
    for other in (t, t.transpose(0, 2, 1)):
        maps = align(other, p, True).reshape(-1, n*n)
        m = (problem.random(len(maps)) @ maps % p).reshape(n, n)
        im = inverse(m, p)
        if im is None:
            return []
        if len(aligned) == 1:
            m1 = (problem.random(len(maps)) @ maps % p).reshape(n, n)
            ratio = im @ m1 % p
        aligned.append(problem.v[len(aligned)] @ m % p)
    blocks = defaultdict(lambda: [{}, {}, {}])
    for j, v in enumerate(aligned):
        a = normal(v, p)
        b = a @ ratio % p
        s = b[np.arange(len(a)), (a != 0).argmax(axis=1)]
        ok = np.all(s[:, None]*a % p == b, axis=1)
        for i in np.flatnonzero(ok):
            blocks[s[i]][j][a[i].tobytes()] = int(i)
    return [g for g in blocks.values() if all(len(bank) >= 5 for bank in g)]


def lines_in_bank(bank, common, problem):
    """Lines joining two common points that also contain a third tap."""
    shared = set(common)
    points = common + [x for x in bank if x not in shared]
    m = len(common)
    v = np.frombuffer(b''.join(points), np.int64).reshape(len(points), -1)
    for line in rich_lines(v, problem.p, problem.rng):
        if line[1] < m:
            yield [i for i in line if i < m], [bank[points[i]] for i in line]


def side_index(bank, common, problem):
    """Index the possible diagonal taps on each side. Also store a
    64-bit summary for vectorized filtering of pairs of opposite sides.
    """
    m = len(common)
    ids = [bank[i] for i in common]
    exact = {}
    hashes = np.zeros((m, m), dtype=np.uint64)
    for points, taps in lines_in_bank(bank, common, problem):
        mask = sum(1 << i for i in taps)
        for i, j in combinations(points, 2):
            other = mask ^ (1 << ids[i]) ^ (1 << ids[j])
            exact[i, j] = exact[j, i] = other
            sign = 0
            while other:
                sign |= 1 << (other.bit_length() % 64)
                other ^= 1 << (other.bit_length()-1)
            hashes[i, j] = hashes[j, i] = sign
    return hashes, exact


def quadrangles(banks, common, problem):
    # Four shared points give a frame. Each bank supplies one of the
    # three diagonal points, where a pair of opposite sides meet.
    a, b, c = banks
    hb, eb = side_index(b, common, problem)
    hc, ec = side_index(c, common, problem)
    rays = defaultdict(list)
    ids = [a[i] for i in common]
    for shared, taps in lines_in_bank(a, common, problem):
        for d in taps:
            others = [i for i in shared if ids[i] != d]
            if len(others) >= 2:
                rays[d].append(others)
    for da, lines in rays.items():
        if len(lines) < 2:
            continue
        # Pair disjoint sides through da. Both ways of connecting
        # their endpoints must yield the other two diagonals.
        edges = np.array([(n, i, j) for n, s in enumerate(lines)
                          for i, j in combinations(s, 2)], dtype=np.int32)
        index, u, v = edges.T
        for start in range(0, len(edges), 256):
            row, x, y = edges[start:start+256].T[:, :, None]
            order = row < index
            for k, l in ((u, v), (v, u)):
                ok = order & ((hb[x, k] & hb[y, l]) != 0) & ((hc[x, l] & hc[y, k]) != 0)
                r, s = np.nonzero(ok)
                for i, j, w, z in zip(x[r, 0].tolist(), y[r, 0].tolist(), k[s].tolist(), l[s].tolist()):
                    db = eb[i, w] & eb[j, z]
                    dc = ec[i, z] & ec[j, w]
                    if db and dc:
                        yield (i, j, w, z), (da, db.bit_length()-1, dc.bit_length()-1)


def wedge(problem):
    result = []
    for banks in block_indices(problem):
        common = sorted(set.intersection(*(set(b) for b in banks)))
        if len(common) < 4:
            continue
        programs = []
        for frame, diagonal in quadrangles(banks, common, problem):
            a, b, c = [[bank[common[i]] for i in frame] for bank in banks]
            # The double transpositions for A,B,C are xor 1,2,3.
            programs.append(tuple([(a[t], b[t ^ 3], c[t ^ 2]) for t in range(4)]+[diagonal]))
        if programs:
            result.append(programs)
    return result if len(result) == len(problem.t)//3 else []
