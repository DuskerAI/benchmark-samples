"""Small corrections to a discrete reconstruction in waveform space."""

import time

import numpy as np
from scipy import linalg

from pulses import errors, replay


def derivatives(U, z):
    """Derivatives of L and m with respect to each real control parameter.

    Save the input to every rotation. A backward sweep accumulates the
    two-by-two matrix mapping that rotation's output to the final state.
    """
    s, n = U.shape
    k = len(z)
    A = np.ones((s, k), complex)
    B = np.zeros_like(A)
    states = []
    for u in U.T[..., None]:
        c = 1 / np.sqrt(1 + abs(u) ** 2)
        D = z * B
        states.append((u, c, A, D))
        A, B = c * (A - u.conj() * D), c * (u * A + D)
    L = abs(A) ** 2 - abs(B) ** 2
    m = 2 * A.conj() * B
    dL = np.empty((s, 2 * n, k))
    dm = np.empty((s, 2 * n, k), complex)
    P, Q, R, S = 1.0, 0.0, 0.0, 1.0
    for j in reversed(range(n)):
        u, c, a, d = states[j]
        px, qx, rx, sx = -c * P * d, c * Q * a, -c * R * d, c * S * a
        for t, (da, db, g) in enumerate(
            ((px + qx, rx + sx, u.real), (1j * (qx - px), 1j * (sx - rx), u.imag))
        ):
            da = da - (c * c * g) * A
            db = db - (c * c * g) * B
            dL[:, 2 * j + t] = 2 * (da.conj() * A - db.conj() * B).real
            dm[:, 2 * j + t] = 2 * (da.conj() * B + A.conj() * db)
        P, Q, R, S = (
            c * (P + u * Q),
            c * z * (Q - u.conj() * P),
            c * (R + u * S),
            c * z * (S - u.conj() * R),
        )
    return L, m, dL, dm


def residual(b, U, jac=True):
    if jac:
        L, m, dL, dm = derivatives(U, b.z)
    else:
        L, m = replay(U, b.z)
    h = (m[:-1] * m[1:].conj()).real
    diff = np.concatenate([(L - b.long).ravel(), (h - b.over).ravel()])
    mag = abs(U.ravel())
    t = 2 * np.arctan(mag)
    w = sum(np.roll(t * t, -i) for i in range(b.window))
    peak = np.flatnonzero(t > b.peak)
    heat = np.flatnonzero(w > b.budget)
    alpha = 3.0
    beta = alpha / max(1.0, 2 * np.sqrt(b.budget))
    y = np.r_[diff, alpha * (t[peak] - b.peak), beta * (w[heat] - b.budget)]
    if not jac:
        return y
    J = np.zeros((U.size * 2, len(y)))
    s, k, n = b.s, b.k, b.n
    for j in range(s):
        sl = slice(2 * j * n, 2 * (j + 1) * n)
        J[sl, j * k : (j + 1) * k] = dL[j]
        if j > 0:
            J[sl, (s + j - 1) * k : (s + j) * k] = (dm[j] * m[j - 1].conj()).real
        if j < s - 1:
            J[sl, (s + j) * k : (s + j + 1) * k] = (dm[j] * m[j + 1].conj()).real
    if len(peak) + len(heat):
        dt = 2 * U.ravel() / ((1 + mag * mag) * np.maximum(mag, 1.0e-30))
        for i, j in enumerate(peak):
            J[2 * j : 2 * j + 2, len(diff) + i] = alpha * np.array([dt[j].real, dt[j].imag])
        for i, j in enumerate(heat):
            cols = (j + np.arange(b.window)) % U.size
            J[2 * cols, len(diff) + len(peak) + i] = 2 * beta * t[cols] * dt[cols].real
            J[2 * cols + 1, len(diff) + len(peak) + i] = 2 * beta * t[cols] * dt[cols].imag
    return y, J


def polish(b, U, deadline, iters=50):
    """Damped Gauss-Newton on the readings and any active drive limits."""
    U = np.ascontiguousarray(U)
    if not np.isfinite(U).all():
        return U
    lam = None
    for _ in range(iters):
        if time.monotonic() > deadline:
            break
        y, J = residual(b, U)
        if np.max(abs(y)) < 2.0e-6 and (errors(b, U) < (1.995e-6, 1.995e-6, 9.9e-8, 9.9e-7)).all():
            break
        y2 = y @ y
        H = J @ J.T
        g = J @ y
        if lam is None:
            lam = min(0.05, max(1e-9, y2 * 0.001))
        diag = np.diag(H).copy()
        for _ in range(10):
            np.fill_diagonal(H, diag + lam)
            try:
                chol = linalg.cho_factor(H, check_finite=False)
                step = linalg.cho_solve(chol, -g, check_finite=False)
            except linalg.LinAlgError:
                lam *= 10
                continue
            V = U + step.view(np.complex128).reshape(U.shape)
            r = residual(b, V, False)
            predicted = step @ (lam * step - g)
            err = r @ r
            if err > y2 - 0.9 * predicted:
                # If the linear model misses the curvature, reuse the same
                # factorization for a second-order correction. Use the fixed
                # scan rows only, as the active drive constraints may change.
                n = (2 * b.s - 1) * b.k
                curve = r[:n] - y[:n] - (J.T @ step)[:n]
                corr = linalg.cho_solve(chol, -(J[:, :n] @ curve), check_finite=False)
                if corr @ corr < 0.25 * (step @ step):
                    Z = V + corr.view(np.complex128).reshape(U.shape)
                    w = residual(b, Z, False)
                    if w @ w < err:
                        V, err = Z, w @ w
            reduction = y2 - err
            if reduction > 0:
                U = V
                gain = reduction / max(1e-30, predicted)
                lam = max(1e-12, lam * (0.16 if gain > 0.85 else 0.75 if gain > 0.25 else 2.0))
                break
            lam *= 6.0
        else:
            break
    return U
