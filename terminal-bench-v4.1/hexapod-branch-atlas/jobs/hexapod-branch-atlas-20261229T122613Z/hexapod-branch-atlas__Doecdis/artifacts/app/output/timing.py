"""Meet the two complex state curves at the change of fixture."""

import itertools

import numpy as np
from scipy.spatial import cKDTree

from model import dot
from routes import small


def improve(s, f, b, holds, weight, niter=7):
    """Vectorized damped Gauss-Newton on candidate pairs of cycles."""
    k = s.kick
    rs, rt = s.r.T
    # Use the final, post-latch residual. Without an impulse, phase
    # changes depend on rs*ds + rt*dt and a step along a slow direction
    # can safely be much larger than a cycle of either individual timer.
    kick_rate = abs(rt[abs(k) > 1e-8]).max(initial=0.0)
    for it in range(niter):
        e = np.exp(holds[:, 1:2] * rt)
        x = np.exp(holds @ s.r.T) * f
        y = x + k * e
        w = weight / np.maximum(abs(e), 1.0e-20)
        err = (y - b) * w
        a, b1 = x * rs * w, y * rt * w
        p = dot(a.conj(), a).real
        q = dot(b1.conj(), b1).real
        c = dot(a.conj(), b1).real
        r = dot(a.conj(), err).real
        t = dot(b1.conj(), err).real
        ridge = (p + q) * (1.0e-9 if it < 2 else 1.0e-13) + 1.0e-15
        p += ridge
        q += ridge
        det = np.maximum(1.0e-30, p * q - c * c)
        ds = (q * r - c * t) / det
        dt = (p * t - c * r) / det
        # Resolve an active box side by minimizing on that side, which
        # preserves the fast phase even when the slow step hits a bound.
        sl, tl = (holds - s.windows[:, 1]).T
        sh, th = (holds - s.windows[:, 0]).T
        clipped = ds.clip(sl, sh)
        dt = np.where(clipped != ds, (t - c * clipped) / q, dt)
        ds = np.where((dt < tl) | (dt > th), (r - c * dt.clip(tl, th)) / p, clipped)
        step = np.column_stack((ds.clip(sl, sh), dt.clip(tl, th)))
        angle = np.maximum(abs(step @ s.r.T).max(axis=1), kick_rate * abs(step[:, 1]))
        holds = (holds - step / np.maximum(1.0, angle)[:, None]).clip(*s.windows.T)
    z = np.exp(holds[:, 0:1] * rs) * f + k - np.exp(-holds[:, 1:2] * rt) * b
    return holds, (abs(z * weight) ** 2).sum(axis=1)


class TimerGrid:
    def __init__(self, s, step=0.29, maxgrid=80000):
        self.s = s
        self.step = step
        self.rs, self.rt = s.r.T
        self.grid = []
        for w, freq in zip(s.windows, s.r.T):
            count = min(
                maxgrid, 1 + int(np.ceil((w[1] - w[0]) * np.max(abs(freq), initial=0.1) / step))
            )
            self.grid.append(np.linspace(*w, count))
        self.a = np.exp(self.grid[0][:, None] * self.rs)
        self.b = np.exp(-self.grid[1][:, None] * self.rt)
        self.mid = s.windows.mean(axis=1)
        self.mag0 = np.exp(self.rs.real * self.mid[0])
        self.mag1 = np.exp(-self.rt.real * self.mid[1])

    def search(self, f, b, sigma, k=4, top=120, nout=6, range_scale=1.0):
        s = self.s
        if not s.m:
            return self.mid[None, :], np.zeros(1)
        norm = self.mag0 * abs(f) + self.mag1 * abs(b)
        # De-emphasize very large modes so the grid need not resolve
        # them to full precision before fitting the two times.
        w = 1 / (sigma + norm * (0.14 * self.step + 0.016))
        x = ((self.a * f + s.kick) * w).view(float)
        y = (self.b * (b * w)).view(float)
        k = min(k, len(y))
        # The two sampled sets are only linear in the window spans.
        # Bound the radius and query in blocks to cap the cost of each
        # individual tree call, even if many modes coincide.
        tree = cKDTree(y, leafsize=24)
        radius = 2.05 * np.sqrt(s.m) * range_scale
        block = max(32, 20000000 // len(y))
        hits = [
            tree.query(x[i : i + block], k=k, distance_upper_bound=radius)
            for i in range(0, len(x), block)
        ]
        cost = np.concatenate([hit[0] for hit in hits]).ravel()
        valid = np.flatnonzero(np.isfinite(cost))
        if not len(valid):
            return np.empty((0, 2)), np.empty(0)
        ii = valid // k
        jj = np.concatenate([hit[1] for hit in hits]).ravel()[valid]
        cost = cost[valid]
        pick = small(cost, top)
        h = np.column_stack((self.grid[0][ii[pick]], self.grid[1][jj[pick]]))
        h, c = improve(s, f, b, h, 1 / sigma, niter=8)
        # Several adjacent samples usually converge to the same basin.
        use = []
        freq = np.maximum(abs(s.r).max(axis=0), 0.01)
        for i in np.argsort(c):
            if not use or np.all(np.max(abs(h[use] - h[i]) * freq, axis=1) > 0.025):
                use.append(i)
                if len(use) >= nout:
                    break
        return h[use], c[use]

    def radial_score(self, f, b, sigma):
        # For any fixed first time, the vector of required magnitudes
        # lies along a slow exponential curve in t. Approximate that curve
        # with straight segments. This can cheaply rank many path pairs.
        s = self.s
        x = abs(self.a * f + s.kick)
        y = abs(b)
        dx = 0.1 * self.step * (abs(f) + abs(s.kick))
        wt = 1 / (sigma + dx)
        x *= wt
        y *= wt
        xx = dot(x, x)
        best = np.inf
        m = int(max(1, np.ceil(abs(self.rt.real).max(initial=0.0) * np.ptp(s.windows[1]) / 0.42)))
        pts = np.exp(-np.linspace(*s.windows[1], min(7, m) + 1)[:, None] * self.rt.real) * y
        for a, c in itertools.pairwise(pts):
            d = c - a
            dd = dot(d, d)
            r = dot(x, d) - dot(a, d)
            t = (r / max(1e-20, dd)).clip(0, 1)
            err = xx + dot(a, a) - 2 * dot(x, a) + t * (t * dd - 2 * r)
            best = min(err.min(), best)
        return best
