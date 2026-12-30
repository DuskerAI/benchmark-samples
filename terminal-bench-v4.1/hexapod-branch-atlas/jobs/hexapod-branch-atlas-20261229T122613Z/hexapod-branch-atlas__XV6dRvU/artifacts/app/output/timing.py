"""Search the two hold intervals by matching the states at the latch."""

import numpy as np

from merlin import dot


def realdot(a, b):
    return dot(a.real, b.real) + dot(a.imag, b.imag)


def polish(m, a, b, holds, steps=6, weights=None):
    """Batched Gauss-Newton iterations for the two timers alone.

    A is the state propagated forward to the latch. B is the state
    propagated backwards from zero, to just after the two hold periods.
    """
    st = np.asarray(holds).reshape(-1, 2)
    lo, hi = m.windows.T
    r1, r2 = m.rates.T
    for i in range(steps):
        p = a * np.exp(r1 * st[:, :1])
        q = b * np.exp(-r2 * st[:, 1:])
        f = p + m.kick - q
        u, v = p * r1, q * r2
        if weights is not None:
            u, v, f = u * weights, v * weights, f * weights
        aa, bb, ab = realdot(u, u), realdot(v, v), realdot(u, v)
        fa, fb = -realdot(f, u), -realdot(f, v)
        # Damping early iterations helps in shallow directions.
        reg = (aa + bb) * (1e-4 if i < 2 else 1e-10) + 1e-14
        aa += reg
        bb += reg
        den = aa * bb - ab * ab
        dx, dy = (fa * bb - fb * ab) / den, (fb * aa - fa * ab) / den
        step = np.column_stack([dx, dy])
        # Project to the rectangle in the metric of the normal equations.
        x, y = np.clip(st + step, lo, hi).T
        cx, cy = x - st[:, 0], y - st[:, 1]
        cy2 = np.clip((fb - ab * cx) / bb, lo[1] - st[:, 1], hi[1] - st[:, 1])
        cx2 = np.clip((fa - ab * cy) / aa, lo[0] - st[:, 0], hi[0] - st[:, 0])
        better = aa * (cx - cx2) ** 2 > bb * (cy - cy2) ** 2
        step[:, 0] = np.where(better, cx2, cx)
        step[:, 1] = np.where(better, cy, cy2)
        # Limit step by the change of phase, allowing larger steps when
        # the frequencies are proportional and the kick is zero.
        dphase = np.max(np.abs(step @ m.rates.imag.T), axis=1, initial=0.0)
        if np.any(m.kick):
            dphase = np.maximum(
                dphase,
                np.abs(step[:, 1]) * np.max(abs(r2.imag) * np.minimum(abs(m.kick) / 1.0, 1.0)),
            )
        st = np.clip(st + step / np.maximum(dphase[:, None] / 1.1, 1.0), lo, hi)
    res = (a * np.exp(r1 * st[:, :1]) + m.kick) * np.exp(r2 * st[:, 1:]) - b
    return st, realdot(res, res)


def radial_fit(x, y, rate, width, wt):
    """Distance to the chord between the two extreme damping envelopes."""
    x = (x - y) * wt
    v = y * wt * np.expm1(rate * width)
    ft = np.clip(dot(x, v) / max(v @ v, 1.0e-20), 0.0, 1.0)
    d = x - ft[:, None] * v
    return dot(d, d)


def envelopes(m):
    intervals = []
    for i, r in enumerate([m.rates[:, 0], -m.rates[:, 1]]):
        lo, hi = m.windows[i]
        w = abs(r).max(initial=0.0)
        n = min(3200, int(np.ceil(w * (hi - lo) / 0.16)) + 1)
        sweep = np.exp(r * np.linspace(lo, hi, n)[:, None])
        intervals.append((sweep, r.real, hi - lo))
    return intervals


def amplitude_score(m, intervals, a, b):
    """Match radial ranges before doing a full two-time phase search."""
    (e, r, s), (f, u, t) = intervals
    if not len(a):
        return 0.0
    # With no impulse one magnitude fit is enough.
    w = 1.0 / (1.0 + 0.012 * (abs(a) + abs(b) + abs(m.kick)))
    x = radial_fit(abs(e * a + m.kick), abs(b * f[0]), u, t, w).min()
    if not np.any(m.kick):
        return x
    y = radial_fit(abs(f * b - m.kick), abs(a * e[0]), r, s, w).min()
    return 0.5 * (x + y)


class Timer:
    def __init__(self, m, step=0.56):
        self.m = m
        self.step = step
        self.lo, self.hi = m.windows.T
        self.r1, self.r2 = m.rates.T
        width = self.hi - self.lo
        self.freq = np.max(abs(m.rates), axis=0, initial=0.0)
        ns, nt = np.minimum(np.ceil(self.freq * width / step), 200000).astype(int) + 1
        self.s = np.linspace(*m.windows[0], ns)
        self.t = np.linspace(*m.windows[1], nt)
        self.es = np.exp(self.r1 * self.s[:, None])
        self.et = np.exp(-self.r2 * self.t[:, None])
        self.er = np.exp(m.rates.real * m.windows.mean(1))

    def candidates(self, a, b, count=64):
        m = self.m
        if not len(m.move):
            return m.windows.mean(1)[None], np.zeros(1)
        mid1, mid2 = self.er.T
        # Limit domination by a single large oscillation on the coarse grid.
        scale = 1.0 / (abs(a) * mid1 + abs(b) / mid2 + abs(m.kick) + 10.0)
        ss, tt = self.s, self.t
        X = self.es * a + m.kick
        Y = self.et * b
        # For long sweeps use the possible magnitudes along each axis to
        # select columns/rows. When damping and kicks are absent they give
        # no information, so use nearest-neighbour searches in phase space.
        ns, nt = len(ss), len(tt)
        large = ns * nt > 4000000
        if large and np.any(m.kick) and self.step >= 0.35:
            # Prioritize nearby radial matches. The full complex phases
            # still determine which matches should be refined.
            rx = radial_fit(abs(X), abs(Y[0]), -self.r2.real, tt[-1] - tt[0], scale)
            ry = radial_fit(
                abs(Y - m.kick), abs(self.es[0] * a), self.r1.real, ss[-1] - ss[0], scale
            )
            ns = min(ns, max(1400, 3000000 // nt))
            nt = min(nt, max(1400, 3000000 // ns))
            left = np.argpartition(rx, ns - 1)[:ns]
            right = np.argpartition(ry, nt - 1)[:nt]
            ss, tt = ss[left], tt[right]
            X, Y = X[left], Y[right]
        X = X * scale
        Y = Y * scale
        results = []
        # One row per sample of s. In real coordinates the array of all
        # squared distances is a rank-2M product plus two offsets.
        xx = np.ascontiguousarray(X).view(float).astype("f")
        yy = np.ascontiguousarray(Y).view(float).astype("f")
        yy2 = dot(yy, yy)
        xx2 = dot(xx, xx)
        rows = max(1, 4000000 // len(yy))
        if ns * nt > 16000000:
            from scipy.spatial import cKDTree

            # Start with a few modes to avoid a high dimensional tree,
            # then check all modes for the retrieved neighbours.
            mag = np.minimum(abs(a) * mid1, abs(b) / mid2) * scale
            modes = np.argsort(-mag)[:4]
            col = np.column_stack([2 * modes, 2 * modes + 1]).ravel()
            tree = cKDTree(yy[:, col])
            for i0 in range(0, ns, 2048):
                ids = np.arange(i0, min(i0 + 2048, ns))
                _, nbr = tree.query(xx[ids][:, col], k=min(nt, 32))
                nbr = nbr.reshape(len(ids), -1)
                df = xx[ids, None] - yy[nbr]
                z = dot(df, df)
                kk = np.argpartition(z.ravel(), min(count, z.size) - 1)[:count]
                is_, it = np.unravel_index(kk, z.shape)
                results.append(np.column_stack([z[is_, it], ss[ids[is_]], tt[nbr[is_, it]]]))
        for i0 in range(0, len(xx) if not results else 0, rows):
            ii = slice(i0, i0 + rows)
            z = (-2 * xx[ii]) @ yy.T
            z += yy2
            z += xx2[ii, None]
            kk = np.argpartition(z.ravel(), min(count, z.size) - 1)[:count]
            is_, it = np.unravel_index(kk, z.shape)
            results.append(np.column_stack([z[is_, it], ss[i0 + is_], tt[it]]))
        r = np.vstack(results)
        seeds = r[np.argsort(r[:, 0])[:count], 1:]
        st, dist = polish(m, a, b, seeds, steps=7)
        idx = dist.argsort()
        _, keep = np.unique(np.round(st[idx], 4), axis=0, return_index=True)
        picks = idx[np.sort(keep)]
        return st[picks], dist[picks]
