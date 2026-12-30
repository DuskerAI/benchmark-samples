"""Lookup and local refinement of the two free settling intervals."""

import numpy as np
from scipy.spatial import cKDTree


def least(a, n):
    if n >= len(a):
        return np.argsort(a)
    ind = np.argpartition(a, n)[:n]
    return ind[np.argsort(a[ind])]


def refine_times(o, a, k, b, times, weight, steps=8):
    # Vectorized Gauss-Newton on all the promising pairs of phase wraps.
    low, high = o.windows.T
    s, t = times.copy().T
    r0, r1 = o.hrate.T
    for i in range(steps + 1):
        u = a * np.exp(r0 * s[:, None] + r1 * t[:, None])
        v = u + k * np.exp(r1 * t[:, None])
        z = v + b
        if i == steps:
            break
        p = u * r0
        q = v * r1

        def inner(x, y):
            return (x.real * y.real + x.imag * y.imag) @ weight

        g0 = -inner(p, z)
        g1 = -inner(q, z)
        A, C, B = inner(p, p), inner(p, q), inner(q, q)
        damping = (A + B) * (1.0e-5 if i < 2 else 1.0e-12) + 1.0e-16
        A += damping
        B += damping
        det = A * B - C * C
        ds, dt = (B * g0 - C * g1) / det, (A * g1 - C * g0) / det
        mask = (ds + s < low[0]) | (ds + s > high[0])
        ds = (s + ds).clip(low[0], high[0]) - s
        dt = np.where(mask, (g1 - C * ds) / B, dt)
        dt = (t + dt).clip(low[1], high[1]) - t
        ds = ((g0 - C * dt) / A + s).clip(low[0], high[0]) - s
        s, t = s + ds, t + dt
    return (abs(z) ** 2) @ weight, np.column_stack([s, t]), z


def grid(o, axis, step, cap):
    lo, hi = o.windows[axis]
    rate = np.max(abs(o.hrate[:, axis]), initial=0.0)
    count = min(cap, max(1, int(np.ceil((hi - lo) * rate / step))))
    return np.linspace(lo, hi, count + 1) if hi > lo and rate else np.array([lo])


def time_search(o, a, k, b, step=0.26, cap=50000, keep=96):
    """At the fixture, each sweep gives a curve in complex mode space.
    Match samples of the two curves, then optimize off the grid.
    """
    if not o.nm:
        return [(0.0, o.windows.mean(1))]
    r0, r1 = o.hrate.T
    S = grid(o, 0, step, cap)
    T = grid(o, 1, step, cap)
    mean = o.windows.mean(1)
    decay = np.exp(o.hrate.real * mean)
    # A mix of absolute and relative error. It keeps large modes from
    # obscuring good matches of the smaller responses on the coarse grid.
    scale = np.maximum(0.0001, abs(b) + abs(k) * decay[:, 1] + abs(a) * decay.prod(1))
    unit = 1 / np.sqrt(scale**2 + (0.25 * np.median(scale)) ** 2)
    wt = unit * decay[:, 1]
    X = ((np.exp(S[:, None] * r0) * a + k) * wt).view(float)
    Y = (-np.exp(-T[:, None] * r1) * b * wt).view(float)
    # Choose the closest pairs in the full response space. Several
    # neighboring samples can represent the same wrapped phase.
    if len(S) * len(T) <= 1200000:
        dist = (X * X).sum(1)[:, None] + (Y * Y).sum(1) - 2 * (X @ Y.T)
        it = np.argmin(dist, axis=1)
        js = least(dist.min(axis=1), keep)
        t0 = np.column_stack([S[js], T[it[js]]])
        js = np.argmin(dist, axis=0)
        it = least(dist.min(axis=0), keep)
        t0 = np.vstack([t0, np.column_stack([S[js[it]], T[it]])])
    else:
        # A radius first pass avoids work on distant portions of long,
        # multi-cycle sweeps.
        tree = cKDTree(Y)
        dist, it = tree.query(X, k=min(len(T), 4), distance_upper_bound=0.43)
        if not np.isfinite(dist).any():
            # Limit work on a very poor pair of routes. Their curves
            # can be far apart at every time in both windows.
            stride_s = max(1, len(S) // 1350)
            stride_t = max(1, len(T) // 1350)
            S, T = S[::stride_s], T[::stride_t]
            X, Y = X[::stride_s], Y[::stride_t]
            dist, it = cKDTree(Y).query(X, k=min(len(T), 4))
        dist = dist.reshape(len(S), -1)
        js = least(dist.ravel(), keep * 2)
        js = js[np.isfinite(dist.ravel()[js])]
        t0 = np.column_stack([S[js // dist.shape[1]], T[it.ravel()[js]]])
    t0 = np.unique(t0, axis=0)
    _, times, _ = refine_times(o, a, k, b, t0, unit, steps=5)
    # Refit emphasizing absolute response at the end of the second bank.
    loss, times, _z = refine_times(o, a, k, b, times, 1 / (1 + o.limit**2), steps=6)
    opt = []
    for j in np.argsort(loss):
        if any(np.max(abs(times[j] - t)) < 1e-6 for _, t in opt):
            continue
        opt.append((loss[j], times[j]))
        if len(opt) >= 8:
            break
    return opt
