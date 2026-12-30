"""Local replay correction for roundoff in ill-conditioned factors."""

import time

import numpy as np
from scipy.linalg import LinAlgError, solve

from pulses import limits, replay


def scan_error(u, spec):
    l, m = replay(u, spec.z)
    h = (m[:-1] * m[1:].conj()).real
    return max(np.max(abs(l - spec.L)), np.max(abs(h - spec.H)))


def check(u, spec, data):
    if not np.isfinite(u).all():
        return False
    p, b = limits(u, data["window"])
    return (
        p <= data["peak"] + 9.99e-8
        and b <= data["budget"] + 9.99e-7
        and scan_error(u, spec) <= 1.999e-6
    )


def derivatives(u, z):
    # Only the component c=a db - b da orthogonal to the final spinor
    # affects the scans. Each subsequent tick multiplies it by det(U)=z.
    s, n = u.shape
    k = len(z)
    a = np.ones((s, k), complex)
    b = np.zeros_like(a)
    c = np.empty((s, n, 2, k), complex)
    for j, x in enumerate(u.T[:, :, None]):
        v = z * b
        t = 1 / np.sqrt(1 + abs(x) ** 2)
        old = a
        a, b = (old - x.conj() * v) * t, (x * old + v) * t
        c[:, j, 0] = (a * old + b * v) * t
        c[:, j, 1] = 1j * (a * old - b * v) * t
    c = c.reshape(s, 2 * n, k)
    c *= z ** np.repeat(np.arange(n - 1, -1, -1), 2)[:, None]
    dl = -4 * (c * (a * b).conj()[:, None, :]).real
    dm = 2 * (c * (a.conj() ** 2)[:, None, :] - c.conj() * (b * b)[:, None, :])
    return abs(a) ** 2 - abs(b) ** 2, 2 * a.conj() * b, dl, dm


def residual(u, spec, data, jac=True):
    s, n = u.shape
    k = len(spec.z)
    if jac:
        l, m, dl, dm = derivatives(u, spec.z)
    else:
        l, m = replay(u, spec.z)
    h = (m[:-1] * m[1:].conj()).real
    r1 = l - spec.L
    r2 = h - spec.H
    r = np.r_[r1.ravel(), r2.ravel()]
    scan = np.max(abs(r))
    t = 2 * np.arctan(abs(u.ravel()))
    w = data["window"]
    wi = (np.arange(s * n)[:, None] + np.arange(w)) % (s * n)
    e = (t[wi] ** 2).sum(axis=1)
    dt = t - data["peak"]
    de = e - data["budget"]
    psel = np.flatnonzero(dt > 0)
    bsel = np.flatnonzero(de > 0)
    pweight = np.sqrt(k)
    bweight = pweight / max(1.0, 2 * np.sqrt(max(data["budget"], 0)))
    r = np.r_[r, dt[psel] * pweight, de[bsel] * bweight]
    if not jac:
        return r
    done = scan < 5e-7 and dt.max() < 5e-8 and de.max() < 5e-7
    J = np.zeros((len(r), 2 * n * s))
    for j in range(s):
        col = slice(j * 2 * n, (j + 1) * 2 * n)
        J[j * k : (j + 1) * k, col] = dl[j].T
        for i in (j - 1, j + 1):
            if 0 <= i < s:
                row = (s + min(i, j)) * k
                J[row : row + k, col] = (dm[j] * m[i].conj()).real.T
    if len(psel) + len(bsel):
        g = 2 * u.ravel() / (np.maximum(1e-20, abs(u.ravel())) * (1 + abs(u.ravel()) ** 2))
        dg = np.stack([g.real, g.imag], axis=1)
        row = (2 * s - 1) * k
        for i in psel:
            J[row, 2 * i : 2 * i + 2] = pweight * dg[i]
            row += 1
        for i in bsel:
            ii = wi[i]
            J[row].reshape(-1, 2)[ii] = bweight * 2 * t[ii, None] * dg[ii]
            row += 1
    return r, J, done


def refine(u, spec, data, deadline, steps=40, power=2):
    """Damped least squares with active peak and rolling energy penalties."""
    if not np.isfinite(u).all():
        return u
    alpha = 1e-9
    for _ in range(steps):
        if time.monotonic() >= deadline:
            break
        r, J, done = residual(u, spec, data)
        if done or not np.isfinite(r).all():
            break
        if power > 2:
            size = np.max(abs(r))
            weights = (abs(r) / size) ** (power // 2 - 1)
            r *= weights
            J *= weights[:, None]
        cost = r @ r
        A = J.T @ J
        g = J.T @ r
        diag = A.diagonal().copy()
        scales = np.maximum(diag, 1.0e-4)
        while alpha < 1e7:
            np.fill_diagonal(A, diag + alpha * scales)
            try:
                step = solve(A, g, assume_a="pos", check_finite=False)
            except LinAlgError:
                alpha *= 10
                continue
            v = u - step.reshape(-1, 2).view(complex).reshape(u.shape)
            rv = residual(v, spec, data, False)
            if power > 2:
                rv *= (abs(rv) / size) ** (power // 2 - 1)
            if rv @ rv < cost:
                u = v
                alpha = max(1.0e-13, alpha * 0.2)
                break
            alpha *= 10
        else:
            break
    return u
