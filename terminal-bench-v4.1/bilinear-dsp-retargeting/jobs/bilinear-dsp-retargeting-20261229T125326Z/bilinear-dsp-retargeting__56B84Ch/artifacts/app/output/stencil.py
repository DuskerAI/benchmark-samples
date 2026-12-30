"""Interpolation in the algebra defined by the target trilinear form."""
from itertools import combinations, product
import numpy as np
from stencil_subsets import supports
from dsp_math import inverse, key, normal, nullspace, products, proj_dict, rich_lines, solve


def algebra(problem):
    """Recover a common algebra without factoring a polynomial.

    Use generic elements x0,y0,z0 as the identity on the three axes.
    The slice pairings identify the axes and their duals. After alignment
    the tensor is L(x y z). Raising an index with L(x y) gives x*y.
    """
    p, t = problem.p, problem.t
    n = len(t)
    for _ in range(4):
        x, y, z = problem.random((3, n))
        yz = (x @ t.reshape(n, -1) % p).reshape(n, n)
        xz = y @ t % p
        xy = t @ z % p
        r = inverse(yz, p)
        if r is not None:
            ymap, zmap = r.T @ xz.T % p, r @ xy.T % p
            g = inverse(xy @ ymap % p, p)
            if g is not None:
                break
    else:
        return None
    maps = (g, ymap @ g % p, zmap @ g % p)
    v = [a @ b % p for a, b in zip(problem.v, maps)]
    m = (g @ t.reshape(n, -1) % p).reshape(t.shape)
    m = (ymap.T @ m % p) @ zmap % p
    # Rows of mul are flattened multiplication operators.
    mul = m.transpose(1, 0, 2).reshape(n, -1)
    banks = []
    for a in v:
        ops = (a @ mul % p).reshape(-1, n, n)
        inv = np.zeros_like(a)
        roots = {}
        for i, op in enumerate(ops):
            h = inverse(op, p)
            if h is not None:
                inv[i] = h @ x % p
            elif op.any():
                u, w = (r[0] for r in op.nonzero())
                if not ((op*op[u, w] - op[:, w, None]*op[u]) % p).any():
                    roots[key(a[i], p)] = i
        lines = rich_lines(inv, p, problem.rng, n)
        banks.append((a, inv, roots, lines))
    return mul, banks, maps


def match_lines(ia, la, ib, lb, mul, p):
    """In the quotient ring the covector of evaluation at t corresponds
    to (f(s)-f(t))/(s-t), up to fixed units. Its reciprocal, if defined,
    is a multiple of s-t. Infinity gives 1. Match two such lines by
    multiplication with a common unit.
    """
    n = ia.shape[1]
    plane = ia[list(la[:2])]
    ops = (plane @ mul % p).reshape(2, n, n)
    equations = nullspace(ib[list(lb[:2])], p) @ ops % p
    maps = nullspace(equations.reshape(-1, n), p)
    if len(maps) != 1:
        return []
    h = (maps[0] @ mul % p).reshape(n, n)
    look = {a.tobytes(): j for j, a in zip(lb, normal(ib[list(lb)], p))}
    result = []
    for i, a in zip(la, normal(ia[list(la)] @ h.T % p, p)):
        j = look.get(a.tobytes())
        if j is not None:
            result.append((i, j))
    return result


def folded_groups(pairs, ia, c, mul, p):
    """The folded tap at t is proportional to H(s)/(s-t), H being
    the node polynomial. Multiplying by the reciprocal evaluation
    must give the same direction on all non-root nodes.
    """
    n = ia.shape[1]
    ops = (ia[[i for i, j in pairs]] @ mul % p).reshape(-1, n, n)
    hs = normal(c @ ops.swapaxes(1, 2) % p, p).reshape(-1, n)
    # Sort on a projection first to keep the cost of grouping small.
    tag = hs @ np.arange(1, n+1, dtype=np.int64)**2 % p
    tag = tag*p + (hs @ np.arange(1, n+1, dtype=np.int64)**3 % p)
    ind = tag.argsort()
    tags = tag[ind]
    starts = np.flatnonzero((tags[n-1:] == tags[:len(tags)-n+1]) & 
                            np.r_[True, tags[1:len(tags)-n+1] != tags[:len(tags)-n]])
    for st in starts:
        h = hs[ind[st]]
        if not h.any():
            continue
        group = []
        for ix in ind[st:tags.searchsorted(tags[st], 'right')].tolist():
            if np.array_equal(hs[ix], h):
                group.append((*pairs[ix//len(c)], ix % len(c)))
        if len(group) >= n:
            yield h, group


def with_roots(terms, roots, v, t, p):
    """Eliminate any unknown root outputs as whole vectors. After
    solving, the remainder directly specifies each of those taps.
    """
    n = len(t)
    mat = products(v, terms, p)
    if roots:
        extra = []
        for i, j in roots:
            ab = np.outer(v[0][i], v[1][j]) % p
            extra.append(np.kron(ab.reshape(-1, 1), np.eye(n, dtype=np.int64)))
        mat = np.column_stack([mat] + extra)
    gains, piv = solve(mat, t.ravel(), p)
    if gains is None:
        return None, False
    free = len(piv) != mat.shape[1]
    out = [q for q, g in zip(terms, gains) if g]
    if roots:
        lookup = proj_dict(v[2], p)
        for (i, j), a in zip(roots, gains[len(terms):].reshape(-1, n)):
            if a.any():
                k = lookup.get(key(a, p))
                if k is None:
                    return None, free
                out.append((i, j, k))
    return out, free


def stencil(problem):
    p, n = problem.p, len(problem.t)
    data = algebra(problem)
    if data is None:
        return []
    mul, banks, maps = data
    programs = set()
    common = set.intersection(*(set(b[2]) for b in banks))
    if len(common) == n:
        programs.add(tuple(sorted(tuple(b[2][r] for b in banks) for r in common)))
    for ai, bi in combinations(range(3), 2):
        ci = 3-ai-bi
        a, ia, ra, la = banks[ai]
        b, ib, rb, lb = banks[bi]
        c = banks[ci][0]
        axes = (ai, bi, ci)
        undo = np.argsort(axes)
        t = problem.t.transpose(axes)
        v = [problem.v[i] for i in axes]
        for l, r in product(la, lb):
            pairs = match_lines(ia, l, ib, r, mul, p)
            if len(pairs) < n:
                continue
            for h, group in folded_groups(pairs, ia, c, mul, p):
                h_op = (h @ mul % p).reshape(n, n)
                roots = [(ra[k], rb[k]) for k in ra.keys() & rb.keys()
                         if not (h_op @ a[ra[k]] % p).any()]
                need = 2*n - 1 - len(roots)
                if len(group) < need or len(nullspace(h_op, p)) != len(roots):
                    continue
                use, free = with_roots(group, roots, v, t, p)
                if use and len(use) <= problem.limit:
                    programs.add(tuple(sorted(tuple(q[i] for i in undo) for q in use)))
                if free and len(group) > need:
                    for subset in supports(problem, group, need, roots, h, t, v, a, ia, c, maps[ci], mul):
                        use, _ = with_roots(subset, roots, v, t, p)
                        if use:
                            programs.add(tuple(sorted(tuple(q[i] for i in undo) for q in use)))
    return [sorted(programs)] if programs else []
