"""Resolve nearby discrete poses using the motion and timing sensitivities."""

import numpy as np
from scipy.spatial.distance import cdist

from cycles import slow_columns
from merlin import dot
from refine import Route
from routes import bank_result, bank_state, top_indices


def real(x):
    return np.concatenate((x.real, x.imag), axis=-1)


def response_metric(route, samples, hold, cycles=True):
    # Project the residuals onto the covariance induced by the two
    # timing directions and one unit of the quadratic trim budget.
    _, j, jt = route.modes(samples, hold)
    m = route.m
    j = np.vstack((j.real, j.imag))
    jt = np.vstack((jt.real, jt.imag))
    qinv = np.linalg.inv(route.q)
    slack = 0.54 * m.limit * np.sqrt(route.nv / max(m.strain, 1e-9)) + 0.009
    c = (j @ qinv) @ j.T + np.diag(np.tile(slack, 2) ** 2)
    # A small regularization for a rank-deficient timing Jacobian.
    c += 0.25 * jt @ jt.T
    if cycles:
        macro = slow_columns(route, samples, hold)
        c += macro @ macro.T
    try:
        w = np.linalg.inv(np.linalg.cholesky(c)).T
    except np.linalg.LinAlgError:
        # Large near-identical modes can lose precision in the product.
        vals, vectors = np.linalg.eigh(c)
        w = vectors / np.sqrt(np.maximum(vals, 1.0e-5))
    return w, qinv, j


def estimate(route, hold):
    """Linearized trim demand, allowing for remaining heat/geometry."""
    m = route.m
    x0 = np.zeros(route.nv)
    s = route.samples(x0)
    z = route.modes(s, hold)[0]
    w, qinv, j = response_metric(route, s, hold)
    u = real(z) @ w
    basis = qinv @ j.T @ w
    x = -basis @ u
    cost = u @ u
    if cost > 20 * m.strain:
        return cost
    route.choose_cuts(x0, False)
    g, dg = route.margins(x)
    heat = (m.heat - s[0] - s[1] @ x) / route.hs
    val = np.concatenate((g, heat))
    if np.any(val < 0.0):
        dirs = np.vstack((dg, -s[1] / route.hs[:, None]))[val < 0]
        var = qinv - basis @ basis.T
        cov = dirs @ var @ dirs.T
        extra = (-val[val < 0]) ** 2 / np.maximum(np.diag(cov), 0.0005)
        cost += 0.65 * np.max(extra) + 0.35 * np.sum(extra)
    return cost


def variants(m, stats, b, choices, limit=24000):
    # Each leg of the discrete search is local to the coarse port that
    # was selected. Only the actual port indices are returned.
    paths = np.empty((1, 0), np.int32)
    last = np.zeros(1, int)
    for table, group in zip(m.edges[b], choices + [[0]]):
        col = np.array(group)
        ee = table[last[:, None], col]
        paths = np.column_stack((np.repeat(paths, len(col), axis=0), ee.ravel()))
        last = np.tile(col, len(ee))
        if len(last) > limit:
            v = stats[2][paths].sum(1)
            k = top_indices(v, limit)
            paths, last = paths[k], last[k]
    s, h, _ = bank_result(paths, stats)
    z = bank_state(m, b, paths, stats)
    error = np.minimum(0, s)
    clear = np.minimum(0, stats[1][paths])
    pen = 0.30 * dot(error, error) + 0.75 * dot(clear, clear)
    return paths, z, pen, h


def rank_variants(m, stats, coarse, groups, ep, hold, keep=1500):
    ports = coarse.path_ports(ep)
    choices = [[g[i] for g, i in zip(gs, p)] for gs, p in zip(groups, ports)]
    if all(len(p) == 1 for row in choices for p in row):
        return [m.indices([[p[0] for p in row] for row in choices])]
    lp, a, p1, h1 = variants(m, stats, 0, choices[0])
    rp, b, p2, h2 = variants(m, stats, 1, choices[1])
    # Factor out the response of each bank. In this local metric we
    # can score all pairs of ports with a single distance calculation.
    route = Route(coarse, ep)
    samples = route.samples(np.zeros(route.nv))
    w, _, _ = response_metric(route, samples, hold)
    gain = np.exp(m.move * coarse.h[ep[m.n0 + 1 :]].sum())
    e, f = np.exp(m.rates * hold).T
    x = real((a * e + m.kick) * (f * gain)) @ w
    y = real(b * gain) @ w
    nrow = max(1, 1000000 // len(rp))
    out = []
    for base in range(0, len(lp), nrow):
        sl = slice(base, base + nrow)
        z = cdist(x[sl], y, "sqeuclidean")
        z += p1[sl, None] + p2
        for k in range(len(m.heat)):
            high = np.maximum(0, h1[sl, k, None] + h2[None, :, k] - m.heat[k])
            z += high * high / (40 * m.heat_scale[k])
        best = top_indices(z.ravel(), keep)
        i, j = np.unravel_index(best, z.shape)
        out.append(np.column_stack((z[i, j], base + i, j)))
    out = np.vstack(out)
    order = np.argsort(out[:, 0])[:keep]
    i, j = out[order, 1:].astype(int).T
    return np.hstack((lp[i], rp[j]))
