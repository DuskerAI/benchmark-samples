"""Expand the fine port choices within a selected pair of sweeps."""

import numpy as np
from refine import Route
from scipy.spatial import cKDTree
from search import variants
from timers import least


def real(z):
    return np.concatenate((z.real, z.imag), axis=-1)


def vibration_fit(route, time):
    """Linearized minimum strain. Eliminate the two holds first, then
    whiten responses using the smoothness metric and the mode limits.
    """
    o = route.o
    inv = np.linalg.inv(route.cost)
    heat, jh, z, jz = route.response(np.r_[np.zeros(route.n), time])
    J = real(jz.T).T
    U, s, _V = np.linalg.svd(J[:, -2:], full_matrices=True)
    U = U[:, np.count_nonzero(s > 1e-8) :].T
    A = U @ J[:, :-2]
    sd = np.sqrt(o.strain / (max(1, 2 * o.n)))
    var = 0.018**2 + (np.tile(o.limit, 2) * 0.52 / max(1.0e-5, sd)) ** 2
    C = (A @ inv) @ A.T + (U * var) @ U.T
    W = np.linalg.solve(np.linalg.cholesky(C), U)
    M = W @ J[:, :-2] @ inv
    return W, M, inv - M.T @ M, heat, jh, z


def sweep_data(o, paths, bank):
    z = np.zeros((len(paths), o.nm), complex)
    if not bank:
        z[:] = o.start
    F = np.ones_like(z)
    h = np.zeros((len(paths), o.nl))
    for e in paths.T:
        f = o.f[e] ** 2
        z = z * f + o.madd[e]
        F *= f
        h += o.H[e]
    return z, F, h


def expand_choices(g, ids, time, count=64):
    o = g.o
    left = variants(o, 0, ids[: o.first])
    right = variants(o, 1, ids[o.first :])
    if len(left) * len(right) == 1:
        return [(0.0, ids)]
    route = Route(o, ids)
    W, M, V, _, jh, _ = vibration_fit(route, time)
    a, _, ha = sweep_data(o, left, 0)
    b, f, hb = sweep_data(o, right, 1)
    mid = np.prod(o.f[ids[o.first :]] ** 2, axis=0)
    s, t = np.exp(o.hrate * time).T
    X = real((a * s + o.kick) * t * mid) @ W.T
    Y = real(-(b / f) * mid) @ W.T
    if len(X) * len(Y) < 100000:
        i = np.repeat(np.arange(len(X)), len(Y))
        j = np.tile(np.arange(len(Y)), len(X))
    else:
        # Avoid materializing a product of two large variant families.
        k = min(len(Y), max(4, 50000 // len(X)))
        if Y.shape[1]:
            _, ind = cKDTree(Y).query(X, k=k)
        else:
            tree = cKDTree(hb / np.maximum(1, o.heat))
            _, ind = tree.query(0.9 - ha / np.maximum(1, o.heat), k=k)
        i = np.repeat(np.arange(len(X)), k)
        j = ind.ravel()
    diff = X[i] - Y[j]
    fit = np.sum(diff * diff, axis=1)
    trim = -diff @ M
    h = ha[i] + hb[j]
    excess = (h - o.heat) + trim @ jh.T
    hvar = ((jh @ V) * jh).sum(1) + 0.005 * ((jh * jh).sum(1) + 1)
    extra = (np.maximum(0, excess) ** 2 / hvar).reshape(-1, o.nw, 6).max(1).sum(1)
    estimate = fit + 0.7 * extra
    # Geometry and untrimmed heat serve as a secondary preference.
    penalty = g.heat_cost((h / np.maximum(o.heat, 1.0e-6)).reshape(-1, o.nw, 6).max(1))
    penalty += g.cost[left].sum(1)[i] + g.cost[right].sum(1)[j]
    estimate += 0.008 * o.strain * penalty.clip(-20, 60)
    ix = least(estimate, count)
    return [(estimate[m], np.r_[left[i[m]], right[j[m]]]) for m in ix]


def phase_shifts(o, a, k, t, max_points=180000):
    """Generate phase repeats around t, using two independent phases.
    The other modes and the decay terms will rank the resulting aliases.
    """
    rates = o.hrate.imag
    F = np.vstack([rates, np.column_stack([np.zeros(o.nm), rates[:, 1]])])
    F = F[np.r_[abs(a), abs(k)] > 1.0e-7]
    if len(F) < 2:
        return t[None]
    det = np.abs(F[:, 0, None] * F[:, 1] - F[:, 1, None] * F[:, 0])
    basis = F[list(np.unravel_index(det.argmax(), det.shape))] / (2 * np.pi)
    if np.abs(np.linalg.det(basis)) < 1.0e-8:
        return t[None]
    inv = np.linalg.inv(basis)
    diff = o.windows - t[:, None]
    rr = basis[:, :, None] * diff
    lo = np.ceil(rr.min(2).sum(1) - 0.02)
    hi = np.floor(rr.max(2).sum(1) + 0.02)
    if np.prod(hi - lo + 1) > max_points:
        # Stay local for very long windows.
        ratio = np.sqrt(max_points / np.prod(hi - lo + 1))
        lo, hi = np.ceil(lo * ratio), np.floor(hi * ratio)
    x, y = np.meshgrid(np.arange(lo[0], hi[0] + 1.0), np.arange(lo[1], hi[1] + 1.0))
    times = t + np.column_stack([x.ravel(), y.ravel()]) @ inv.T
    low, high = o.windows.T
    return times[((times >= low - 0.01) & (times <= high + 0.01)).all(1)].clip(low, high)


def rank_times(g, ids, opts):
    """Distinguish similar raw vibration minima by the trim needed in
    the different response directions. Include the covariance of small
    alternative port offsets in the same metric.
    """
    o = g.o
    if o.nm < 2:
        return opts
    seed = opts[0][1]
    route = Route(o, ids)
    first = variants(o, 0, ids[: o.first])
    second = variants(o, 1, ids[o.first :])
    za = sweep_data(o, first, 0)[0]
    zb, tr, _ = sweep_data(o, second, 1)
    mid = np.prod(o.f[ids[o.first :]] ** 2, axis=0)
    za = za * mid
    zb = (zb / tr) * mid
    a, b, k = za.mean(0), zb.mean(0), o.kick * mid
    r0, r1 = o.hrate.T
    s, t = np.exp(o.hrate * seed).T
    J = real(route.response(np.r_[np.zeros(route.n), seed])[-1][:, :-2].T)
    A = real((za - a) * s * t)
    B = real(zb - b)
    C = (
        (g.sig**2) * (J.T @ J)
        + A.T @ A / len(A)
        + B.T @ B / len(B)
        + np.diag(np.tile((o.limit * 0.60) ** 2 + 0.00015, 2))
    )
    W = np.linalg.inv(np.linalg.cholesky(C))
    basis = real(np.stack([a * s * t * r0, (a * s + k) * t * r1])) @ W.T
    _U, sv, V = np.linalg.svd(basis)
    proj = V[np.count_nonzero(sv > 1.0e-7) :] @ W
    samples = [np.array([w for l, w in opts])]
    tt = phase_shifts(o, a, k, seed)
    # Evaluate only the directions orthogonal to a local time step in
    # this first pass, since phase matches can require small retiming.
    shortlist = []
    for i in range(0, len(tt), 10000):
        x = tt[i : i + 10000]
        z = (a * np.exp(x[:, :1] * r0) + k) * np.exp(x[:, 1:] * r1) + b
        dist = np.sum((real(z) @ proj.T) ** 2, axis=1)
        j = least(dist, 300)
        shortlist.append(np.column_stack([dist[j], x[j]]))
    best = np.concatenate(shortlist)
    samples.append(best[least(best[:, 0], 300), 1:])
    tt = np.vstack(samples)
    # Whitened time refinement, including the imaginary and damping
    # parts of each rate, with a small regularizer for proportional rates.
    for it in range(9):
        u = a * np.exp(tt[:, :1] * r0 + tt[:, 1:] * r1)
        v = u + k * np.exp(tt[:, 1:] * r1)
        z = real(v + b) @ W.T
        if it == 8:
            break
        ds = real(u * r0) @ W.T
        dt = real(v * r1) @ W.T
        aa = np.sum(ds * ds, axis=1)
        ab = np.sum(ds * dt, axis=1)
        bb = np.sum(dt * dt, axis=1)
        reg = (aa + bb) * (1.0e-6 if it < 2 else 1.0e-13) + 1.0e-12
        aa += reg
        bb += reg
        az = np.sum(ds * z, axis=1)
        bz = np.sum(dt * z, axis=1)
        step = np.column_stack([ab * bz - bb * az, ab * az - aa * bz]) / (aa * bb - ab**2)[:, None]
        tt = (tt + step).clip(*o.windows.T)
    dist = np.sum(z * z, axis=1)
    unique = []
    for i in np.argsort(dist):
        if any(np.max(abs(tt[i] - old)) < 2e-5 for _, old in unique):
            continue
        unique.append((dist[i], tt[i]))
        if len(unique) >= 18:
            break
    return unique
