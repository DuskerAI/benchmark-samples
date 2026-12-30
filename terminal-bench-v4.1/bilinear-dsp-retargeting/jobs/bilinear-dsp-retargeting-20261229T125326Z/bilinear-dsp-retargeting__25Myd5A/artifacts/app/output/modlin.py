"""Linear algebra for the candidate search. Array entries are residues in [0,p)."""

import numpy as np


def residues(values, p):
    a = np.asarray(values)
    if a.dtype.kind != 'i':
        a = np.asarray(values, dtype=object)
    return (a % p).astype(np.int64, copy=False)


def invs(x, p):
    """Elementwise reciprocals (zero on zeros)."""
    x = np.asarray(x, dtype=np.int64)
    if x.size < 35:
        return np.array([pow(int(v), -1, p) if v else 0 for v in x.flat],
                        np.int64).reshape(x.shape)
    if x.size >= 1024:
        # Batch inversion by a product tree. Reuse its partial
        # products to descend from the reciprocal of the root.
        f = x.ravel()
        nz = np.where(f == 0, 1, f)
        layers = []
        while len(nz) >= 256:
            k = len(nz)
            if k%2:
                nz = np.append(nz, 1)
            h = len(nz)//2
            layers.append((nz, k, h))
            nz = nz[:h]*nz[h:] % p
        r = invs(nz, p)
        for a, k, h in reversed(layers):
            r = np.concatenate((a[h:]*r, a[:h]*r))[:k] % p
        r[f == 0] = 0
        return r.reshape(x.shape)
    r = x
    for bit in bin(p - 2)[3:]:
        r = r*r % p
        if bit == '1':
            r = r*x % p
    return r


def unit_rows(a, p):
    """Canonical representative of each projective row, allowing zero."""
    a = np.asarray(a)
    i = (a != 0).argmax(axis=-1)
    x = np.take_along_axis(a, i[..., None], axis=-1)
    return a*invs(x, p) % p


def key(a, p):
    for x in a:
        if x:
            return tuple(a*pow(int(x), -1, p) % p)
    return tuple(a)


def rref(matrix, p, ncols=None):
    """Return reduced row echelon form and pivot columns.

    Only use the first ncols columns for pivoting.
    """
    a = matrix.copy(order='C')
    m, n = a.shape
    if ncols is None:
        ncols = n
    piv = []
    i = 0
    for j in range(ncols):
        if i == m:
            break
        if not a[i, j]:
            nz = np.flatnonzero(a[i + 1:, j])
            if not len(nz):
                continue
            k = i + 1 + nz[0]
            a[[i, k]] = a[[k, i]]
        row = a[i, j:]*pow(int(a[i, j]), -1, p) % p
        a[:, j:] = (a[:, j:] - a[:, j:j + 1]*row) % p
        a[i, j:] = row
        piv.append(j)
        i += 1
    return a, piv


def kernel(matrix, p):
    """Row basis of the right nullspace."""
    a, ix = rref(matrix, p)
    free = [i for i in range(a.shape[1]) if i not in ix]
    k = np.zeros((len(free), a.shape[1]), np.int64)
    k[:, free] = np.eye(len(free), dtype=np.int64)
    k[:, ix] = -a[:len(ix), free].T % p
    return k


def inverse(a, p):
    n = len(a)
    aug = np.concatenate((a, np.eye(n, dtype=np.int64)), axis=1)
    b, piv = rref(aug, p, n)
    if len(piv) != n:
        raise ValueError('singular')
    return b[:, n:]


def solve(a, b, p):
    """Solve a full-column-rank system, or return None."""
    n = a.shape[1]
    aug = np.concatenate((a, b), axis=1)
    c, piv = rref(aug, p, n)
    if len(piv) != n or np.any(c[n:, n:]):
        return None
    return c[:n, n:]


def center(a, p):
    # For large matrices use BLAS to multiply integer-valued doubles.
    # All products and partial sums have magnitude less than 2**53.
    return a - np.rint(a * (1.0/p))*p


def block_inv(a, p):
    """Schur-complement recursion with balanced residues. Input is randomized."""
    n = len(a)
    if n <= 32:
        return center(inverse(a.astype(np.int64) % p, p).astype(float), p)
    h = n//2
    a00 = block_inv(a[:h, :h], p)
    x = center(a00 @ a[:h, h:], p)
    y = center(a[h:, :h] @ a00, p)
    s = block_inv(center(a[h:, h:] - a[h:, :h] @ x, p), p)
    ans = np.empty_like(a)
    ans[h:, h:] = s
    ans[:h, h:] = center(-x @ s, p)
    ans[h:, :h] = center(-s @ y, p)
    ans[:h, :h] = center(a00 - ans[:h, h:] @ y, p)
    return ans


def generalized_inverse(a, rank, p, rng):
    """Inverse on the image of a square matrix, requiring the expected rank."""
    n = len(a)
    if n < 32 and n == rank:
        return inverse(a, p)
    m = center(a.astype(float), p)
    for _ in range(2):
        left = rng.integers(-p//2, p//2, (rank, n)).astype(float)
        right = rng.integers(-p//2, p//2, (n, rank)).astype(float)
        mix = center(center(left @ m, p) @ right, p)
        try:
            mi = block_inv(mix, p)
        except ValueError:
            continue
        return center(center(right @ mi, p) @ left, p).astype(np.int64) % p
    raise ValueError('deficient rank')
