"""Search nearby cycles separately when the hold rates have harmonics."""

import numpy as np


def periods(m):
    # For each axis, look for an approximate fundamental below the
    # fastest mode, allowing signed harmonics. Estimate the phase error
    # over the entire window before admitting an approximate period.
    out = np.zeros(2)
    slow = m.rates.copy()
    if not len(slow):
        return out, slow
    for j, (lo, hi) in enumerate(m.windows):
        freq = m.rates[:, j].imag
        for k in range(1, 25):
            f = max(abs(freq)) / k
            if f * (hi - lo) < 2 * np.pi:
                break
            harmonic = np.rint(freq / f)
            f = (harmonic @ freq) / (harmonic @ harmonic)
            rem = freq - harmonic * f
            if max(abs(rem)) * (hi - lo) < 0.8:
                out[j] = 2 * np.pi / f
                slow[:, j].imag = rem
                break
    return out, slow


def slow_columns(route, samples, hold):
    m = route.m
    p, slow = periods(m)
    if not np.any(p):
        return np.empty((2 * len(m.move), 0))
    e1, e2 = np.exp(m.rates * hold).T
    z0 = samples[2] * e1 * e2
    dz = np.column_stack([z0, z0 + route.kick * e2]) * slow
    col = dz[:, p > 0]
    width = np.diff(m.windows, axis=1).ravel()[p > 0]
    return np.vstack((col.real, col.imag)) * (width / 3.0)


def cycle_grid(m, hold, period, span):
    grid = []
    for j, duration in enumerate(period):
        if duration == 0:
            grid.append(hold[j : j + 1])
            continue
        lo, hi = (m.windows[j] - hold[j]) / duration
        steps = int(np.ceil((hi - lo) / span))
        grid.append(hold[j] + duration * np.arange(np.ceil(lo), np.floor(hi) + 0.1, steps))
    return grid


def select_cycle(route, hold, metric):
    """Minimize predicted trim demand on the discrete grid of cycles."""
    m = route.m
    p, _ = periods(m)
    if not np.any(p):
        return hold
    ss = route.samples(np.zeros(route.nv))
    center = hold
    best = np.inf
    for _ in range(2):
        w, _, _ = metric(route, ss, center, False)
        s, t = cycle_grid(m, hold, p, 240)
        es = np.exp(m.rates[:, 0] * s[:, None])
        et = np.exp(m.rates[:, 1] * t[:, None])
        z = (ss[2] * es + route.kick)[:, None, :] * et + ss[3]
        r = z.reshape(-1, len(m.move))
        x = np.hstack((r.real, r.imag)) @ w
        dist = np.einsum("ij,ij->i", x, x)
        idx = np.argmin(dist)
        if dist[idx] >= best:
            break
        best = dist[idx]
        center = np.array([s[idx // len(t)], t[idx % len(t)]])
    return center
