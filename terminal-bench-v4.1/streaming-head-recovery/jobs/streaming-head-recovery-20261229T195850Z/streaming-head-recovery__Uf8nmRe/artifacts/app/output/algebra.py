"""Small linear algebra and finite projective intersection routines."""
import numpy as np
import scipy.linalg as la


def svd(a, full_matrices=True, compute_uv=True):
    # For tightly repeated singular values LAPACK's divide-and-conquer
    # driver can fail to converge. Retry with ordinary bidiagonal QR.
    try:
        return np.linalg.svd(a,full_matrices=full_matrices,compute_uv=compute_uv)
    except np.linalg.LinAlgError:
        return la.svd(a,full_matrices=full_matrices,compute_uv=compute_uv,
                      lapack_driver='gesvd')


def unit(a, axis=0):
    return a / np.linalg.norm(a, axis=axis, keepdims=True)


def solve(a, b, tol=None):
    try:
        return np.linalg.lstsq(a, b, rcond=tol)[0]
    except np.linalg.LinAlgError:
        return la.lstsq(a, b, cond=tol, lapack_driver="gelss")[0]


def orth(a, rank=None, tol=1e-10):
    u, s, _ = svd(a, full_matrices=False)
    if rank is None:
        rank = np.sum(s > s[0] * tol)
    return u[:, :rank]


def kernel(a, dim=None, tol=1e-10):
    m, n = a.shape
    if dim == n or m == 0:
        return np.eye(n)
    # Use a complete right factor when there are fewer equations than variables.
    _, s, v = svd(a, full_matrices=m < n)
    rank = n-dim if dim is not None else np.sum(s > tol * s[0])
    return v[rank:].conj().T.copy()


def square_cols(x):
    return (x[:, None, :] * x[None, :, :]).reshape(-1, x.shape[1])


def diag_products(blocks):
    """Read the joint eigenvectors of a projective multiplication pencil.

    blocks[i] maps the point at degree t to its value at degree t-1
    times coordinate i. Use two linear forms for a generalized eigensolve,
    then read off all the coordinates without any affine chart assumption.
    """
    d, m, n = blocks.shape
    rng = np.random.default_rng(362391)
    a, b = (rng.standard_normal((2, d)) @ blocks.reshape(d, -1)).reshape(2, m, n)
    if m > n:
        a, b = np.linalg.qr(b, mode='reduced')[0].T @ np.array([a, b])
    eig, z = la.eig(a, b, check_finite=False)
    real = np.abs(eig.imag) < 1e-5 * (1 + np.abs(eig.real))
    z = z[:, real]
    z = z * np.conj(z[np.argmax(abs(z), axis=0), np.arange(z.shape[1])])
    v = (blocks @ unit(z.real)).transpose(2, 0, 1)
    # For an exact point each slice is x times a common row.
    u = np.linalg.eigh(v @ v.transpose(0, 2, 1))[1]
    return u[:, :, -1].T


def prolong(last, more=None, size=None, tol=1e-9):
    """One symmetric extension of a graded dual space.

    The last basis lives in R^d tensor the preceding basis. Impose
    commutation when adding one more symmetric factor. All multiples of
    lower-degree relations are automatically imposed this way.
    """
    d, a, b = last.shape
    i, j = np.triu_indices(d, k=1)
    system = np.zeros((len(i), a, d, b))
    system[np.arange(len(i)), :, i] = last[j]
    system[np.arange(len(i)), :, j] = -last[i]
    system = system.reshape(-1, d*b)
    if more is not None:
        system = np.vstack((system, unit(more, 1)))
    return kernel(system, size, tol=tol).reshape(d, b, -1)


def unique_dirs(x, tol=1e-7):
    cols = []
    for u in x.T:
        if cols:
            y = np.asarray(cols)
            if np.min(np.linalg.norm(y - (y @ u)[:, None] * u, axis=1)) < tol:
                continue
        cols.append(u)
    return np.array(cols).T if cols else x


def homogeneous(quadrics, sextics=()):
    """Real simple points cut out in projective space by quadrics and sextics."""
    d = quadrics.shape[1]
    extra = len(sextics)
    exact = len(quadrics) + extra == d-1
    # Hilbert function of the complete intersection.
    reg = d-1+4*extra
    h = np.ones(reg+2)
    for deg in [2] * (d-1-extra) + [6] * extra:
        h = np.convolve(h, np.ones(deg))
    q = (quadrics + quadrics.transpose(0, 2, 1))*0.5
    last = np.eye(d).reshape(d, 1, d)
    expanded = np.eye(d)
    for t in range(2, reg+3):
        more = None
        if t == 2:
            more = q.reshape(len(q), d*d)
        if extra and t == 6:
            more = (sextics.reshape(extra*d, -1) @ expanded).reshape(extra, -1)
        size = int(h[t]) if exact else None
        last = prolong(last, more, size)
        if extra and t < 6:
            expanded = (expanded @ last).reshape(d**t, -1)
        # Below full density we know the number of solutions. The
        # dimensions can coincide at intermediate degrees before dropping.
        if exact and t >= reg+1:
            break
        if not exact and last.shape[2]==d*(d+1)//2-len(q) and last.shape[1]>=last.shape[2]:
            break
    return diag_products(last)


def rank_one(space, a, b):
    """Find all real rank-one matrices of shape a,b in a linear subspace."""
    space = orth(space, space.shape[1])
    r = space.shape[1]
    if r == 1:
        return space
    # Keep degree one in the second factor, and lift in the smaller
    # first factor. For a complete intersection degree b suffices.
    last = space.reshape(a, b, r)
    for t in range(2, 2*b+3):
        last = prolong(last, tol=2e-8)
        if last.shape[2] <= last.shape[1] and (t >= b or last.shape[2] == r):
            # Check for stabilization. When every direction spans its own
            # point of the linear section we are already done.
            if last.shape[2] == last.shape[1] or last.shape[2] == r:
                break
    x = diag_products(last)
    blocks = space.reshape(a, b, r)
    out = []
    for u in x.T:
        # Intersect the space with u tensor R^b.
        v = svd(np.einsum('i,ijk->jk', u, blocks),
                          full_matrices=False)[0][:, 0]
        # Newton correction on the two spheres, eliminating the subspace
        # coefficients by orthogonal projection.
        for _ in range(6):
            w = np.outer(u, v).ravel()
            e = w - space @ (space.T @ w)
            if np.linalg.norm(e) < 1e-14:
                break
            jac = np.hstack((np.kron(np.eye(a), v[:, None]),
                             np.kron(u[:, None], np.eye(b))))
            jac[:, :a] -= np.outer(w, u)
            jac[:, a:] -= np.outer(w, v)
            duv = solve(jac - space @ (space.T @ jac), -e, tol=1e-9)
            u = unit(u + duv[:a])
            v = unit(v + duv[a:])
        w = np.outer(u, v).ravel()
        if np.linalg.norm(w - space @ (space.T @ w)) < 1e-6:
            out.append(w)
    return unique_dirs(np.array(out).T)


def orthogonal_basis(points, form, r):
    """Select a basis whose squared columns give a prescribed bilinear form.

    True directions are pairwise orthogonal for the inverse on its image.
    """
    if points.shape[1] == r:
        return points
    inv = np.linalg.pinv(form, rcond=1e-12, hermitian=True)
    gram = points.T @ inv @ points
    scale = np.sqrt(abs(gram.diagonal()))
    corr = abs(gram) / np.maximum(1e-24, scale[:, None] * scale)
    np.fill_diagonal(corr, np.inf)
    order = np.argsort(np.partition(corr, r-2, axis=1)[:, r-2]) if r > 1 else np.arange(len(scale))
    best = [np.inf, None]

    def dfs(current, pool):
        if len(current) == r:
            cols = square_cols(points[:, current])
            resid = np.linalg.norm(cols @ solve(cols, form.ravel()) - form.ravel())
            if resid < best[0]:
                best[:] = resid, current
            return resid < 1e-9*np.linalg.norm(form)
        while len(current) + len(pool) >= r:
            i, pool = pool[0], pool[1:]
            if dfs(current+[i], pool[corr[i, pool] < cutoff]):
                return True
        return False

    for cutoff in (2e-6, 2e-4, 1e-2):
        dfs([], order)
        if best[1] is not None:
            return points[:, best[1]]
    return points[:, order[:r]]
