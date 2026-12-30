"""Small exact linear algebra operations and program reconstruction."""
import math
from fractions import Fraction
import numpy as np

# Under this prime, even sums of 512 products are exact in binary64.
P = 4194301


def ints(a):
    try:
        return np.array(a, dtype=np.int64) % P
    except OverflowError:
        return np.asarray(np.asarray(a, dtype=object) % P, dtype=np.int64)


def inverse(a):
    return pow(int(a), -1, P)


def inverses(x):
    """Array of reciprocals, with zeros mapped to zeros."""
    x = np.asarray(x)
    if x.size < 32:
        return np.array([inverse(i) if i else 0 for i in x.ravel()],
                        dtype=np.int64).reshape(x.shape)
    # A product tree needs only one scalar inversion.
    v = x.ravel().copy()
    nz = v != 0
    v[~nz] = 1
    stack = []
    while v.size > 16:
        m = v.size // 2
        stack.append((v, m))
        v = v[:m] * v[m:2*m] % P
    w = np.array([inverse(i) for i in v], dtype=np.int64)
    while stack:
        v, m = stack.pop()
        z = np.empty_like(v)
        z[m:2*m] = w * v[:m] % P
        z[:m] = w * v[m:2*m] % P
        if v.size & 1:
            z[-1] = inverse(v[-1])
        w = z
    w[~nz] = 0
    return w.reshape(x.shape)


def normalize(a):
    """Projective representative of each vector on the last axis."""
    a = np.asarray(a)
    nz = a != 0
    col = nz.argmax(axis=-1, keepdims=True)
    x = np.take_along_axis(a, col, axis=-1)
    return a * inverses(x) % P


def key(a):
    for x in a:
        if x:
            return (a * inverse(x) % P).tobytes()
    return a.tobytes()


def lookup(a):
    return {v.tobytes(): i for i, v in enumerate(normalize(a)) if v.any()}


def rref(a, ncols=None):
    a = np.array(a, dtype=np.int64, copy=True, order='C')
    if ncols is None:
        ncols = a.shape[1]
    r = 0
    piv = []
    for j in range(ncols):
        if r == len(a):
            break
        nonzero = np.flatnonzero(a[r:, j])
        if not nonzero.size:
            continue
        i = r + nonzero[0]
        if r != i:
            a[[r, i]] = a[[i, r]]
        row = a[r] * inverse(a[r, j]) % P
        a -= a[:, j, None] * row
        a %= P
        a[r] = row
        piv.append(j)
        r += 1
    return a, piv


def null(a):
    R, piv = rref(a)
    free = np.ones(a.shape[1], bool)
    free[piv] = False
    Z = np.eye(a.shape[1], dtype=np.int64)[free]
    Z[:, piv] = -R[:len(piv), free].T % P
    return Z


def inv(a):
    n = len(a)
    R, p = rref(np.column_stack((a, np.eye(n, dtype=np.int64))), n)
    return R[:, n:] if len(p) == n else None


def batch_inv(a):
    """Invert a stack of small square matrices. Return validity mask as well."""
    b, n, _ = a.shape
    r = np.concatenate([a, np.broadcast_to(np.eye(n, dtype=np.int64), (b, n, n))], axis=2)
    rows = np.arange(b)
    ok = np.ones(b, bool)
    for j in range(n):
        i = j + np.argmax(r[:, j:, j] != 0, axis=1)
        t = r[rows, i]
        r[rows, i] = r[:, j]
        v = t[:, j]
        ok &= v != 0
        t = t * inverses(v)[:, None] % P
        r -= r[:, :, j, None] * t[:, None, :]
        r %= P
        r[:, j] = t
    return r[:, :, n:], ok


def projections(x, rng):
    """Put projective points in a generic affine chart with distinct x-coordinates."""
    for _ in range(20):
        h = x @ rng.integers(0, P, (x.shape[1], 2)) % P
        if not np.all(h[:, 0]):
            continue
        d = inverses(h[:, 0])
        t = h[:, 1]*d % P
        if np.unique(t).size == len(t):
            return x*d[:, None] % P, t
    raise ArithmeticError("degenerate projective chart")


def lines(x, rng, minimum=3):
    """Maximal collinear sets of projective points. Indices sorted."""
    if len(x) < minimum:
        return []
    v, t = projections(x, rng)
    y = v @ rng.integers(0, P, x.shape[1]) % P
    dx = (t[:, None]-t) % P
    slopes = (y[:, None]-y) * inverses(dx) % P
    # Each set is emitted only from the point with the smallest index.
    slopes[np.tril_indices(len(t))] = P
    out = []
    order = np.argsort(slopes, axis=1)
    s = np.take_along_axis(slopes, order, axis=1)
    good = (s[:, :-1] == s[:, 1:]) & (s[:, :-1] < P)
    rows, cols = np.where(good & ~np.pad(good[:, :-1], ((0, 0), (1, 0))))
    for i, j in zip(rows.tolist(), cols.tolist()):
        k = j+2
        while k < len(t) and s[i, k] == s[i, j]:
            k += 1
        if k-j+1 < minimum:
            continue
        # Separate accidental coincidences in the 2D projection.
        group = order[i, j:k]
        dirs = (v[group]-v[i])*inverses(dx[group, i])[:, None] % P
        groups = {}
        for idx, vec in zip(group.tolist(), dirs):
            groups.setdefault(vec.tobytes(), [i]).append(idx)
        for g in groups.values():
            if len(g) >= minimum:
                out.append(tuple(sorted(g)))
    # A line of more than three points also produces proper suffixes.
    out.sort(key=len, reverse=True)
    done = set()
    maximal = []
    for g in out:
        if (g[0], g[1]) not in done:
            maximal.append(g)
            for j in range(1, len(g)-1):
                done.add((g[j], g[j+1]))
    return maximal


def matrix_terms(banks, prog):
    ids = np.array(prog, dtype=int).T
    u, v, w = [b[s] for b, s in zip(banks, ids)]
    uv = u[:, :, None]*v[:, None, :] % P
    return (uv.reshape(len(u), -1, 1)*w[:, None, :] % P).reshape(len(u), -1)


def mod_solution(mat, target):
    """Solve g @ mat = target over the field. Return None if inconsistent."""
    n = len(mat)
    R, piv = rref(mat)
    b = target.ravel()
    if not np.array_equal(b[piv] @ R[:len(piv)] % P, b):
        return None
    eq, ind = rref(np.column_stack([mat[:, piv].T, b[piv]]), n)
    g = np.zeros(n, dtype=np.int64)
    g[ind] = eq[:len(ind), n]
    return g


def exact_square(a, b):
    # Bareiss elimination with row pivoting
    rows = [list(row)+[int(x)] for row, x in zip(a, b)]
    n = len(rows)
    last = 1
    for j in range(n):
        if not rows[j][j]:
            k = next((i for i in range(j+1, n) if rows[i][j]), None)
            if k is None:
                return None
            rows[j], rows[k] = rows[k], rows[j]
        p = rows[j]
        factor = p[j]
        for i in range(j+1, n):
            r = rows[i]
            c = r[j]
            for k in range(j+1, n+1):
                r[k] = (r[k]*factor - c*p[k]) // last
        last = factor
    x = [None] * n
    for i in reversed(range(n)):
        r = rows[i]
        x[i] = (Fraction(r[n]) - sum(r[j]*x[j] for j in range(i+1, n))) / r[i]
    return x


def legal_gain(term):
    return 0 < abs(term[3]) < 2**127 and 0 < term[4] < 2**127


def recover(mode, program, strict=True):
    """Recover exact gains from independent entries, then certify all entries."""
    if not program:
        return None
    program = list(dict.fromkeys(tuple(map(int, t)) for t in program))
    banks = mode['banks']
    vectors = [[banks[j][t[j]][1] for t in program] for j in range(3)]
    u, v, w = [np.asarray(a, dtype=object) for a in vectors]
    terms = ((u[:, :, None, None]*v[:, None, :, None])*w[:, None, None, :]).reshape(len(u), -1)
    target = np.asarray(mode['target'], dtype=object).ravel()
    if not target.any() and mode['limit'] >= 2:
        return [[*program[0], sign, 1] for sign in (1, -1)]
    m = ints(terms)
    _, piv = rref(m)
    if not piv:
        return None
    ind = list(range(len(program)))
    if len(piv) < len(ind):
        _, ind = rref(m[:, piv].T)
    terms = terms[ind]
    gains = exact_square(terms[:, piv].T.tolist(), target[piv].tolist())
    if gains is None:
        return None
    D = math.lcm(*(g.denominator for g in gains))
    nums = np.asarray([g.numerator*(D//g.denominator) for g in gains], dtype=object)
    if not np.array_equal(nums @ terms, target*D):
        return None
    result = []
    for i, g in zip(ind, gains):
        if g:
            term = [*program[i], g.numerator, g.denominator]
            if strict and not legal_gain(term):
                return None
            result.append(term)
    if not 1 <= len(result) <= mode['limit']:
        return None
    return result


def unpack(mode, order=(0, 1, 2)):
    T = ints(mode['target']).transpose(order)
    taps = [ints([tap for page, tap in mode['banks'][i]]) for i in order]
    return T, taps


def restore(prog, order):
    axes = [order.index(i) for i in range(3)]
    return tuple(tuple(int(t[i]) for i in axes) for t in prog)
