"""Resolve slow beats between timers with nearly harmonic mode rates."""

import numpy as np

from model import dot


def periods(stage):
    # Fit small integer ratios, including signed and zero angular rates.
    # Only use a period if the drift per cycle is small across all modes.
    out = np.zeros(2)
    if not stage.m:
        return out
    for i, omega in enumerate(stage.r.imag.T):
        peak = max(abs(omega))
        if peak < 1.0e-8:
            continue
        for j in range(1, 33):
            n = np.round(omega * (j / peak))
            w = omega @ n / (n @ n)
            period = 2 * np.pi / w
            if period > np.ptp(stage.windows[i]):
                break
            if np.max(abs((omega - w * n) * period)) < 0.105:
                out[i] = period
                break
    return out


def slow_rates(s):
    period = s.period
    w = s.r.copy()
    ids = period > 0
    w[:, ~ids] = 0.0
    turn = (2 * np.pi) / period[ids]
    w.imag[:, ids] -= np.round(w.imag[:, ids] / turn) * turn
    return w


def beat_columns(stage, jac):
    # The derivative of an exponential wrt a change in cycle count
    # includes its real part (attenuation) and unwrapped phase drift.
    r = stage.r
    slow = slow_rates(stage)
    slopes = jac[:, -2:] * np.divide(slow, r, out=np.zeros_like(r), where=abs(r) > 0)
    return np.vstack((slopes.real, slopes.imag))


def physical_rows(tr, hg, hj):
    """Approximate the additional observations from the close clearances,
    stroke and heat limits in an order. These rows only prioritize paths."""
    s, e = tr.s, tr.edges
    src, dst = tr.src, tr.dst
    ids = np.flatnonzero(s.gap[e] < 0.72)
    edge = s.slack[e].argmin(axis=0)
    leg = np.arange(12)
    margin = s.slack[e[edge], leg]
    leg = leg[margin < 1.1]
    action = np.r_[ids, edge[leg]]
    grad = np.vstack((s.ggrad[e[ids]], s.sgrad[e[edge[leg]], leg]))
    A = np.zeros((len(action), tr.n + 2))
    ix = np.arange(len(action))[:, None]
    A[ix, 2 * src[action, None] + np.arange(2)] += grad[:, :2]
    A[ix, 2 * dst[action, None] + np.arange(2)] += grad[:, 2:]
    g = np.r_[s.gap[e[ids]], margin[leg]] - 0.013
    # Heat is convex to first order in the changes of sampled lengths.
    pick = 6 * hg.reshape(-1, 6).argmin(axis=0) + np.arange(6)
    pick = pick[np.argsort(abs(hg[pick]) / s.heat)[:2]]
    scale = np.maximum(1, np.sqrt(dot(hj[pick], hj[pick])))
    H = hj[pick] / scale[:, None]
    e = (hg[pick] - 0.00013 * s.heat[pick % 6]) / scale
    return np.vstack((A[:, : tr.n], H)), np.r_[g, e], np.r_[np.full(len(g), 0.022), 0.042, 0.042]


def cycle_fit(tr, h, time_basis):
    """Estimate the two whole-cycle shifts and a trim simultaneously.

    Locally a change of one period has only a small effect. Fit the slow
    part as continuous for prediction, then test nearby integers with the
    original rates and the exact trajectory.
    """
    s = tr.s
    z, j, hg, hj = tr.evaluate(np.r_[np.zeros(tr.n), h])
    M = np.vstack((j.real, j.imag))
    Q, g, eps = physical_rows(tr, hg, hj)
    D = np.vstack((M[:, : tr.n], Q)) @ s.basis * (s.radius / np.sqrt(tr.n))
    T = M[:, -2:] @ time_basis
    noise = np.r_[np.tile(0.009 + 0.74 * s.limit, 2), eps]
    K = D @ D.T + np.diag(noise**2)
    k = 2 * s.m
    K[:k, :k] += T @ T.T
    v = np.r_[z.real, z.imag, g]
    slow = beat_columns(s, j) * s.period
    dr = np.vstack((slow, np.zeros((len(g), 2))))
    rhs = np.column_stack((v, dr))
    gram = rhs.T @ np.linalg.solve(K, rhs)
    prior = np.maximum(np.ptp(s.windows, axis=1) * 0.23, 1.0e-6)
    gram[1:, 1:] += np.diag((s.period / prior) ** 2 + (s.period == 0))
    pred = -np.linalg.solve(gram[1:, 1:], gram[0, 1:])
    safe = np.where(s.period > 0, s.period, 1.0)
    bounds = (s.windows - h[:, None]) / safe[:, None]
    lo, hi = np.ceil(bounds[:, 0]), np.floor(bounds[:, 1])
    center = np.round(pred).clip(lo, hi) * (s.period > 0)
    opts = np.array(
        [
            [i, j]
            for i in (-1, 0, 1)
            if i == 0 or s.period[0]
            for j in (-1, 0, 1)
            if j == 0 or s.period[1]
        ]
    )
    shifts = center + opts
    shifts = shifts[((shifts >= lo) & (shifts <= hi)).all(axis=1)]
    xx = np.column_stack((np.ones(len(shifts)), shifts))
    val = dot(xx @ gram, xx)
    order = np.argsort(val)
    return val[order], h + shifts[order] * s.period
