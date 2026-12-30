"""Meet two sampled complex response curves, then optimize their parameters."""

import numpy as np

from routes import best_ids
from stage import dot


def terms(s, a, b, i, j):
    return a.z[i] * b.factor[j], s.kick * b.factor[j], b.z[j]


def norm2(z):
    return z.real * z.real + z.imag * z.imag


def bands(s):
    unassigned = list(range(s.nm))
    while unassigned:
        i = unassigned[0]
        size = np.maximum(np.abs(s.windows).max(0), 1.0)
        ids = [
            k
            for k in unassigned
            if abs(s.r[i] - s.r[k]) * size[0] + abs(s.t[i] - s.t[k]) * size[1] < 0.23
        ]
        for k in ids:
            unassigned.remove(k)
        if len(ids) >= 2:
            yield ids


def rank(s, a, b, x, y, prior):
    """Cheap timer-independent screens. In a band of nearly coincident rates,
    cancellation requires W to lie close to the complex span of U and V.
    This is only used for sorting. The full search uses the individual rates.
    """
    if not s.nm:
        return np.arange(len(prior)), prior
    u, v, w = terms(s, a, b, x, y)
    mid = s.windows.mean(0)
    g = np.sort(np.exp(np.outer(s.windows[:, 0], s.r.real)), axis=0)
    h = np.sort(np.exp(np.outer(s.windows[:, 1], s.t.real)), axis=0)
    absu, absv, absw = np.abs(u), np.abs(v), np.abs(w)
    # Triangle inequalities hold even with arbitrary phases.
    err = np.maximum(
        absw - h[1] * (absu * g[1] + absv),
        h[0] * np.maximum(absu * g[0] - absv, absv - absu * g[1]) - absw,
    )
    err = (np.maximum(err, 0.0) ** 2).sum(1)
    for sel in bands(s):
        r0, r1 = s.r[sel], s.t[sel]
        p = u[:, sel] * np.exp(mid[0] * (r0 - r0.mean()) + mid[1] * (r1 - r1.mean()))
        q = v[:, sel] * np.exp(mid[1] * (r1 - r1.mean()))
        d = w[:, sel]
        pp = norm2(p).sum(1) + 1e-10
        qq = norm2(q).sum(1) + 1e-10
        pq = dot(p.conj(), q)
        pd, qd = dot(p.conj(), d), dot(q.conj(), d)
        det = np.maximum(pp * qq - norm2(pq), 1.0e-19)
        c = ((qq * pd - pq * qd) / det)[:, None]
        f = ((pp * qd - pq.conj() * pd) / det)[:, None]
        miss = norm2(d - c * p - f * q).sum(1)
        err += 0.8 * miss
    sigma = 0.12 + 2.0 * np.sqrt(s.sigma**2 + 0.5 * (a.scatter + b.scatter))
    score = prior + err / (sigma**2)
    order = np.argsort(score)
    return order, score[order]


def amplitude_score(s, u, v, w, k=512):
    """Match magnitudes along the first hold, with one linearized fit
    to the damping of the second hold. Vectorized over candidate pairs."""
    span = s.windows[1] - s.windows[0]
    grid = np.linspace(*s.windows[:, 0], int(np.clip(span[0] * np.max(abs(s.r)) * 2, 24, k)))
    if np.all(v == 0):
        grid = np.linspace(*s.windows[:, 0], 32)
    g = np.exp(np.outer(grid, s.r))
    h = np.exp(s.t.real * s.windows[:, 1].mean())
    d = 0.5 * span[1]
    scale = np.maximum(1.0, np.exp(-s.t.real * d) * 0.5)
    results = []
    for start in range(0, len(u), max(1, 50000 // len(g))):
        idx = slice(start, start + max(1, 50000 // len(g)))
        z = np.abs(u[idx, None, :] * g + v[idx, None, :]) * h
        target = np.abs(w[idx, None, :])
        # Approximate the exponential using the average of its two endpoints.
        diff = (z - target) / scale
        slope = (0.5 * (z + target) * s.t.real) / scale
        dt = (-dot(diff, slope) / (dot(slope, slope) + 1e-18)).clip(-d, d)
        residual = diff + dt[..., None] * slope
        results.append(dot(residual, residual).min(1))
    return np.concatenate(results)


def polish(s, u, v, w, points, weights):
    """Batched Gauss-Newton on real and imaginary response components."""
    low, high = s.windows
    for k in range(10):
        g = u * np.exp(points[:, :1] * s.r)
        h = np.exp(points[:, 1:] * s.t)
        z = (g + v) * h
        ds = g * h * s.r
        dt = z * s.t
        z = z + w
        a = norm2(ds) @ weights
        b = (ds.conj() * dt).real @ weights
        c = norm2(dt) @ weights
        reg = (a + c) * max(1e-12, 1e-4 * (0.1**k)) + 1e-18
        a += reg
        c += reg
        m = -(ds.conj() * z).real @ weights
        n = -(dt.conj() * z).real @ weights
        det = np.maximum(a * c - b * b, 1e-40)
        x = (c * m - b * n) / det
        y = (a * n - b * m) / det
        # Reoptimize one timer along the window edge if the other is clipped.
        xs = x.clip(low[0] - points[:, 0], high[0] - points[:, 0])
        ys = np.where(xs == x, y, (n - b * xs) / c).clip(
            low[1] - points[:, 1], high[1] - points[:, 1]
        )
        xs = np.where(ys == y, xs, (m - b * ys) / a)
        step = np.column_stack((xs, ys))
        points = np.clip(points + step, low, high)
        if k == 4 and len(points) > 200:
            good = best_ids(norm2(z) @ weights, 200)
            points = points[good]
    z = (u * np.exp(points[:, :1] * s.r) + v) * np.exp(points[:, 1:] * s.t) + w
    return points, norm2(z).sum(1)


def grid_meet(x, y, quota):
    # Search the corners of timer cells by a batched Euclidean distance
    # computation. Use both row and column minima for nearly parallel curves.
    m, n = len(x), len(y)
    if m * n > 2400000 and max(m, n) > 1800:
        from scipy.spatial import cKDTree

        # In a frequency band several columns describe almost the same
        # sinusoid. Rotate coordinates to keep the spatial index effective.
        if y.shape[1] > 5:
            _, r = np.linalg.eigh(y.T @ y)
            x, y = x @ r, y @ r
        tree = cKDTree(y)
        nnear = min(4, n)
        dist, idx = tree.query(x, k=nnear, distance_upper_bound=0.41)
        good = np.flatnonzero(np.isfinite(dist.ravel()))
        if len(good):
            good = good[best_ids(dist.ravel()[good], quota * 2)]
            return good // nnear, idx.ravel()[good]
        # If widely separated, obtain some seeds from coarser subgrids.
        si, sj = max(1, m // 850), max(1, n // 850)
        if si * sj > 1 and min(m, n) > 0:
            i, j = grid_meet(x[::si], y[::sj], quota)
            return i * si, j * sj
    x = np.ascontiguousarray(x, np.float32)
    y = np.ascontiguousarray(y, np.float32)
    xx, yy = dot(x, x), dot(y, y)
    y *= -2.0
    col = np.full(n, np.inf)
    ci = np.zeros(n, dtype=int)
    ri = []
    row = []
    for i in range(0, m, 768):
        d = x[i : i + 768] @ y.T
        d += yy
        d += xx[i : i + 768, None]
        idx = d.argmin(1)
        ri.append(idx)
        row.append(d[np.arange(len(idx)), idx])
        # Only need columns for which this slab improved the best match.
        val = d.min(0)
        take = np.flatnonzero(val < col)
        ci[take] = i + d[:, take].argmin(0)
        col[take] = val[take]
    rows = best_ids(np.concatenate(row), quota)
    cols = best_ids(col, quota)
    return np.r_[rows, ci[cols]], np.r_[np.concatenate(ri)[rows], cols]


class TimerSearch:
    def __init__(self, s, step=0.43):
        self.s = s
        self.grid = []
        for (lo, hi), r in zip(s.windows.T, (s.r, s.t)):
            n = int(min(85000, np.ceil(np.max(abs(r), initial=0.0) * (hi - lo) / step)))
            self.grid.append(np.linspace(lo, hi, max(int(hi > lo), n) + 1))
        self.g = np.exp(np.outer(self.grid[0], s.r))
        self.hs = np.exp(s.t.real * s.windows[:, 1].mean())
        self.inv = self.hs / np.exp(np.outer(self.grid[1], s.t))
        self.quota = 256 if step <= 0.45 else 100

    def find(self, u, v, w, count=12):
        s = self.s
        if not s.nm:
            return s.windows.mean(0)[None], np.array([0.0])
        # z = (U exp(rs)+V) exp(qt)+W
        # Search for intersections of U exp(rs)+V and -W exp(-qt).
        scale = (
            5.0
            + np.abs(w)
            + (np.abs(u) * np.exp(s.r.real * s.windows[:, 0].mean()) + np.abs(v)) * self.hs
        )
        x = (self.g * u + v) * (self.hs / scale)
        y = self.inv * (-w / scale)
        i, j = grid_meet(x.view(float), y.view(float), self.quota)
        seeds = np.column_stack((self.grid[0][i], self.grid[1][j]))
        # First iterations weight modes to prevent one high amplitude
        # component from hiding the others. Then minimize absolute errors.
        pts, val = polish(s, u, v, w, seeds, 1 / scale)
        idx = val.argsort()
        if len(idx) > count * 2:
            idx = idx[: max(count * 2, 32)]
        pts, val = polish(s, u, v, w, pts[idx], np.ones(s.nm))
        idx = val.argsort()
        chosen = []
        for k in idx:
            if not chosen or np.min(np.max(abs(pts[chosen] - pts[k]), axis=1)) > 1.0e-5:
                chosen.append(k)
                if len(chosen) == count:
                    break
        return pts[chosen], val[chosen]
