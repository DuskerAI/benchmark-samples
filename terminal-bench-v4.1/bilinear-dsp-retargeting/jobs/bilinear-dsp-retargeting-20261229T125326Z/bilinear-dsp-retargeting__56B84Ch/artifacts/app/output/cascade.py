"""Blockwise matrix multiplication, allowing rectangular input maps."""
from collections import defaultdict
from itertools import combinations, product
import numpy as np
from dsp_math import rich_lines, reduce_rows, inverse, key, normal, proj_dict, nullspace, reciprocals


def patterns(problem, v):
    """On a full bank a seven-product formula has a center H and
    three lines through H, each containing two more taps. In the
    multiblock case collect configurations by their 4-space.
    """
    through = defaultdict(list)
    for line in rich_lines(v, problem.p, problem.rng):
        for h in line:
            through[h].append(tuple(j for j in line if j != h))
    groups = {}
    n = v.shape[1]
    if n == 4:
        groups[0] = (np.eye(4, dtype=np.int64), list(range(4)), [])

    def insert(h, lines):
        if n == 4:
            k = 0
        else:
            basis, piv = reduce_rows(v[[h]+[x[0] for x in lines]], problem.p)
            if len(piv) > 4:
                for triple in combinations(lines, 3):
                    insert(h, triple)
                return
            if len(piv) < 4:
                return
            k = basis[:4].tobytes()
            if k not in groups:
                groups[k] = (basis[:4], piv, [])
        groups[k][2].append((h, lines))

    for h, incident in through.items():
        if len(incident) >= 3:
            insert(h, incident)
    return sorted(groups.values(), key=lambda g:-len(g[2]))


def triangles(v, h, lines, t, b, c, p, rng):
    """Check pairs of lines before taking triples at a busy center.

    An input annihilating H and two lines leaves just the two terms
    on the third line. Its slice has rank at most two. Where dimensions
    are too small to see this rank drop, test the possible taps instead.
    """
    if len(lines) <= 5:
        yield from combinations(lines, 3)
        return
    basis = nullspace(v[h:h+1], p)
    x = v[[l[0] for l in lines]] @ basis.T % p
    i, j = np.triu_indices(len(lines), 1)
    a = np.cross(x[i], x[j]) % p
    if b.shape[1] < c.shape[1]:
        b, c = c, b
        t = t.swapaxes(1, 2)
    nb, nc = min(3, b.shape[1]), min(3, c.shape[1])
    rb, rc = rng.integers(p, size=(b.shape[1], nb)), rng.integers(p, size=(c.shape[1], nc))
    y, z = b @ rb % p, c @ rc % p
    s = ((rb.T @ t % p) @ rc % p).reshape(4, -1)
    u = ((a @ basis % p) @ s % p).reshape(-1, nb, nc)
    if nc == 3:
        minor = np.cross(u[:, :, 0], u[:, :, 1]) % p
        valid = (minor*u[:, :, 2]).sum(axis=1) % p == 0
    elif nb == 3:
        minor = np.cross(u[:, :, 0], u[:, :, 1]) % p
        valid = np.empty(len(u), bool)
        for pos in range(0, len(u), 512):
            sl = slice(pos, pos+512)
            valid[sl] = ((minor[sl] @ y.T % p == 0).sum(axis=1) >= 2)
    else:
        # If a rank-two slice splits using b1,b2 then b1^perp
        # contracts it to the opposite tap c2, and vice versa.
        valid = ((u[:, 0, 0]*u[:, 1, 1] - u[:, 1, 0]*u[:, 0, 1]) % p == 0)
        yn = y[:, ::-1]*[-1, 1]
        lookup = np.zeros(p+1, dtype=bool)
        def slope(arr):
            den, num = arr[..., 0], arr[..., 1]
            return np.where(den, num*reciprocals(den, p) % p, p)
        lookup[slope(z)] = True
        for pos in range(0, len(u), 512):
            sl = slice(pos, pos+512)
            hits = lookup[slope(yn @ u[sl] % p)]
            valid[sl] |= hits.sum(axis=1) >= 2
    edges = [set() for _ in lines]
    for x, y in zip(i[valid].tolist(), j[valid].tolist()):
        edges[x].add(y)
    for x, neighbors in enumerate(edges):
        for y in neighbors:
            for z in neighbors & edges[y]:
                yield lines[x], lines[y], lines[z]


def det2(m, p):
    return (m[0, 0]*m[1, 1] - m[0, 1]*m[1, 0]) % p


def adj(m):
    return m[..., ::-1, ::-1].swapaxes(-1, -2) * np.array([[1, -1], [-1, 1]])


def orientations(s, delta, p):
    """Label the two points on each of three lines.

    The two forms can be rescaled to sum to H. Use the canonical labels
    U=(a,a+b,c+d), V=(d,d-b,a-c), H=a+d for the matrix [[a,b],[c,d]].
    For any such labeling the four slices A,B,C,D (coefficients of
    a,b,c,d) give a matrix [[A,C],[B,D]] of rank at most two because the shared
    index of Y and Z has length two. After projecting the other axes to
    dimension two, invertible B and C imply D ~ B adj(A) C.
    A and D each depend on just ONE point of each pair, so we can
    match two lists of triples instead of enumerating six-tuples.
    """
    order = np.indices([len(v) for v in delta]).reshape(3, -1)
    ds = np.stack([v[o] for v, o in zip(delta, order)]).T
    blocks = (s[0] - (ds @ s[1:].reshape(3, -1)).reshape(-1, 2, 2)) % p
    det = det2(s[2], p)
    if det and det2(s[3], p):
        mapped = ((s[2] @ adj(blocks) % p) @ s[3]) % p
        lookup = defaultdict(list)
        for j, v in enumerate(normal(blocks.reshape(-1, 4), p)):
            lookup[v.tobytes()].append(j)
        hits = ((i, j) for i, v in enumerate(normal(mapped.reshape(-1, 4), p))
                for j in lookup.get(v.tobytes(), ()))
    else:
        hits = product(range(len(blocks)), repeat=2)
    for i, j in hits:
        if (order[:, i] == order[:, j]).any():
            continue
        scale = (ds[j, 1]-ds[i, 1])*(ds[i, 2]-ds[j, 2]) % p
        if det and ((blocks[i] @ adj(s[2]) % p @ blocks[j] -
                     ((scale*det) % p)*s[3]) % p).any():
            continue
        yield (order[0, j], order[1, j], order[2, i]), (order[0, i], order[1, i], order[2, j])


def rank_two(m, p):
    """Return F,G with F G^T = m and both of width two."""
    i = np.flatnonzero(m)
    if not len(i):
        return None
    i, j = divmod(int(i[0]), m.shape[1])
    z = np.flatnonzero((m*m[i, j] - m[:, j, None]*m[i]) % p)
    if not len(z):
        return None
    u, w = divmod(int(z[0]), m.shape[1])
    f = m[:, [j, w]]
    g = (inverse(f[[i, u]], p) @ m[[i, u]] % p).T
    if np.array_equal(f @ g.T % p, m):
        return f, g


def directions(m, v, p):
    """Directions x on P^1 with m*x in the bank v."""
    a = (m[:, 0, None]*m[:, 1] - m[:, 1, None]*m[:, 0]) % p
    nz = np.flatnonzero(a)
    if not len(nz):
        return None
    i, j = divmod(int(nz[0]), len(m))
    x = v[:, [i, j]] @ adj(m[[i, j]]).T % p
    match = (x @ m.T - v*a[i, j]) % p
    ok = np.flatnonzero(~match.any(axis=1))
    return {tuple(xx): int(k) for xx, k in zip(normal(x[ok], p).tolist(), ok)}


def possibilities(m, n, b, c, indexes, p):
    u = directions(m, b, p)
    v = directions(n, c, p)
    if u is not None and v is not None:
        return {x: (u[x], v[x]) for x in u.keys() & v.keys()}
    if u is not None:
        return {x: (u[x], j) for x in u
                if (j := indexes[1].get(key(n @ x, p))) is not None}
    if v is not None:
        return {x: (i, v[x]) for x in v
                if (i := indexes[0].get(key(m @ x, p))) is not None}
    return None


def vector_splits(q, v, p):
    """All splits of a vector into two independently scaled taps."""
    nz = np.flatnonzero(q)
    if not len(nz):
        return None
    i = nz[0]
    offset = (v*q[i] - v[:, i, None]*q) % p
    groups = defaultdict(list)
    for j, x in enumerate(normal(offset, p)):
        if x.any():
            groups[x.tobytes()].append(j)
    out = []
    for g in groups.values():
        if len(g) < 2:
            continue
        j = np.flatnonzero(offset[g[0]])[0]
        ia, ib = np.triu_indices(len(g), 1)
        a, b = np.array(g)[ia], np.array(g)[ib]
        det = (v[a, i]*v[b, j] - v[a, j]*v[b, i]) % p
        scale = (q[i]*v[b, j] - q[j]*v[b, i]) % p * reciprocals(det, p) % p
        x = v[a]*scale[:, None] % p
        out.extend([(a, b, x), (b, a, (q-x) % p)])
    if out:
        return tuple(np.concatenate(u) for u in zip(*out))


def one_sided(y0, y1, z0, z1, h, au, av, c, y_lookup, p):
    """In a rank-one unfolding the two rows of Y are y0*(1,t), y1*(1,t).
    We know three pairs of B taps immediately. Write Z=[[i,j],[k,l]].
    The remaining vectors must split as
        z0 = (1+t)i + t(k-i),   z1 = (1+t)l + (j-l),
        z0+z1 = (i+j) + t(k+l).
    The first summands, taken with signs +,-,+ and subtracting z1
    from the last, coincide modulo the central tap i+l.
    """
    fixed = [y_lookup.get(key(z, p)) for z in (y0-y1, y1, y0)]
    if None in fixed:
        return
    splits = [vector_splits(q, c, p) for q in (z0, z1, (z0+z1) % p)]
    if any(s is None for s in splits):
        return
    (ia, qa, a), (lb, pb, b), (sc, rc, d) = splits
    b, d = (-b) % p, (d-z1) % p
    rng = np.random.default_rng(432)
    proj = rng.integers(p, size=(c.shape[1], 2))
    # A projected test suffices to shortlist matches. Check them again
    # in the full space before returning any support.
    projected = [(w @ proj % p) for w in (a, b, d)]
    marks = np.zeros(p, dtype=np.int16) if len(a) > 5000 else None
    for k, vec in enumerate(c @ proj % p):
        perp = vec[::-1]*[-1, 1]
        x, y, z = [w @ perp % p for w in projected]
        if marks is None:
            good = np.intersect1d(np.intersect1d(x, y), z)
            if not len(good):
                continue
            hits = [np.flatnonzero(np.isin(r, good)) for r in (x, y, z)]
        else:
            token = k*2+1
            marks[x] = token
            yy = np.flatnonzero(marks[y] == token)
            marks[y[yy]] = token+1
            zz = np.flatnonzero(marks[z] == token+1)
            if not len(zz):
                continue
            marks[z[zz]] = -token
            hits = [np.flatnonzero(marks[x] == -token), yy[marks[y[yy]] == -token], zz]
        groups = defaultdict(lambda:[[], [], []])
        for n, (s, ii) in enumerate(zip((x, y, z), hits)):
            for j in ii:
                groups[s[j]][n].append(int(j))
        for lists in groups.values():
            for i, j, r in product(*lists):
                # A-D = t(D-B), A-B proportional to i+l.
                num = (a[i]-d[r]) % p
                den = (d[r]-b[j]) % p
                nz = np.flatnonzero(den)
                if not len(nz):
                    continue
                w = nz[0]
                scale = int(num[w])*pow(int(den[w]), -1, p) % p
                if scale in (0, p-1) or ((num-scale*den) % p).any():
                    continue
                if key(den, p) != key(c[k], p):
                    continue
                center = y_lookup.get(key(y0+scale*y1, p))
                if center is None:
                    continue
                taps = [(h, center, k)]
                for u, v, m, cu, cv in zip(au, av, fixed, (rc[r], qa[i], pb[j]), (sc[r], ia[i], lb[j])):
                    taps.extend([(u, m, int(cu)), (v, m, int(cv))])
                yield tuple(sorted(taps))


def rank_one_programs(mat, h, au, av, b, c, indexes, p):
    nz = np.flatnonzero(mat)
    if not len(nz):
        return
    i, j = divmod(int(nz[0]), mat.shape[1])
    f, g = mat[:, j], mat[i]*pow(int(mat[i, j]), -1, p) % p
    if (np.outer(f, g) % p != mat).any():
        return
    y0, y1 = np.split(f, 2)
    z0, z1 = np.split(g, 2)
    yield from one_sided(y0, y1, z0, z1, h, au, av, c, indexes[0], p)
    # Exchange Y and Z by applying the 2-by-2 adjugate to all inputs.
    for terms in one_sided(z1, -z0, y1, -y0, h, av, au, b, indexes[1], p):
        yield tuple(sorted((i, k, j) for i, j, k in terms))


def attach_taps(s, delta, h, lines, u, w, b, c, indexes, p):
    du = np.array([d[j] for d, j in zip(delta, u)])
    dv = np.array([d[j] for d, j in zip(delta, w)])
    coeff = (s[0] - (du @ s[1:].reshape(3, -1)).reshape(s.shape[1:])) % p
    f, g, z = s[1:] * (du-dv)[:, None, None] % p
    matrix = np.block([[coeff+f+g, z], [g, coeff+z]]) % p
    au = [line[j] for line, j in zip(lines, u)]
    av = [line[j] for line, j in zip(lines, w)]
    fg = rank_two(matrix, p)
    if fg is None:
        yield from rank_one_programs(matrix, h, au, av, b, c, indexes, p)
        return
    # F and G are the entries of Y and Z up to one unknown 2x2
    # change of basis. Write x,y for its columns. The columns of the
    # inverse transpose are proportional to Jy, -Jx (J a quarter-turn).
    y0, y1 = np.split(fg[0], 2)
    z0, z1 = np.split(fg[1][:, ::-1] * [-1, 1] % p, 2)
    sub = [(y0-y1, z0+z1), (y1, z0), (y0, z1)]
    d = [possibilities(m, n, b, c, indexes, p) for m, n in sub]
    for j in range(3):
        if d[j] is None:
            m, n = sub[j]
            d[j] = {x:(r, t) for x in set().union(*(a for a in d if a))
                    if (r := indexes[0].get(key(m @ x, p))) is not None
                    and (t := indexes[1].get(key(n @ x, p))) is not None}
    # x, y, and x+y must each be compatible with four rank-one forms.
    valid = [d[i].keys() & d[j].keys() for i, j in [(0, 2), (0, 1), (1, 2)]]
    for x, y, z in product(*valid):
        if len({x, y, z}) < 3:
            continue
        # Scale x,y so their sum points along z.
        rx = (z[0]*y[1] - z[1]*y[0]) % p
        ry = (x[0]*z[1] - x[1]*z[0]) % p
        xx, yy = np.array(x)*rx % p, np.array(y)*ry % p
        i = indexes[0].get(key(y0 @ xx + y1 @ yy, p))
        if i is None:
            continue
        j = indexes[1].get(key(z0 @ yy - z1 @ xx, p))
        if j is None:
            continue
        terms = [(h, i, j)]
        for k, (a1, a2) in enumerate([(y, x), (y, z), (x, z)]):
            terms.extend([(au[k], d[k][a1][0], d[k][a2][1]), (av[k], d[k][a2][0], d[k][a1][1])])
        yield tuple(sorted(terms))


def block_programs(t, v, b, c, configs, indexes, p):
    rng = np.random.default_rng(123)
    proj = (rng.integers(p, size=(2, len(b[0]))) @ t % p) @ rng.integers(p, size=(len(c[0]), 2)) % p
    programs = set()
    triples = ((h, triple) for h, lines in configs
               for triple in triangles(v, h, lines, t, b, c, p, rng))
    for h, lines in triples:
        dual = inverse(v[[h]+[line[0] for line in lines]].T, p)
        if dual is None:
            continue
        ss = (dual @ proj.reshape(4, -1) % p).reshape(4, 2, 2)
        order = sorted(range(1, 4), key=lambda r:bool(det2(ss[r], p)))
        lines = [lines[i-1] for i in order]
        delta=[]
        for r, line in zip(order, lines):
            x, y = dual[[0, r]] @ v[list(line)].T % p
            delta.append(np.array([int(i)*pow(int(j), -1, p) % p for i, j in zip(x, y)]))
        s = None
        for u, w in orientations(ss[[0]+order], delta, p):
            if s is None:
                s = (dual[[0]+order] @ t.reshape(4, -1) % p).reshape(t.shape)
            programs.update(attach_taps(s, delta, h, lines, u, w, b, c, indexes, p))
    return sorted(programs)


def cascade(problem):
    t, p = problem.t, problem.p
    count = problem.limit // 7
    # At least one axis is uncompressed. If there are several, prefer
    # the one with fewer projective configurations.
    choices = []
    for i, dim in enumerate(t.shape):
        if dim == 4*count:
            g = patterns(problem, problem.v[i])
            if len(g) >= count and all(x[2] for x in g):
                choices.append((len(g), sum(len(x[2]) for x in g), i, g))
    for _, _, i, groups in sorted(choices):
        axes = (i, (i+1) % 3, (i+2) % 3)
        a, b, c = (problem.v[j] for j in axes)
        st = t.transpose(axes)
        indexes = proj_dict(b, p), proj_dict(c, p)
        for partition in combinations(groups, count):
            basis = np.concatenate([g[0] for g in partition])
            dual = inverse(basis.T, p)
            if dual is None:
                continue
            slices = (dual @ st.reshape(len(st), -1) % p).reshape(st.shape)
            results = []
            for j, (_, cols, configs) in enumerate(partition):
                programs = block_programs(slices[4*j:4*j+4], a[:, cols], b, c, configs, indexes, p)
                if not programs:
                    break
                results.append([tuple(q[-i:]+q[:-i] for q in terms)
                                for terms in programs])
            if len(results) == count:
                return results
    return []
