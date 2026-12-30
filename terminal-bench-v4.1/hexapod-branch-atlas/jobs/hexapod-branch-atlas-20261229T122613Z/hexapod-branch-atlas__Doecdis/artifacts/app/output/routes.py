"""Build bank paths, combine them by energy and modal compatibility."""

from time import monotonic

import numpy as np

from model import dot


def small(score, k):
    if len(score) <= k:
        return np.arange(len(score))
    return np.argpartition(score, k)[:k]


def grouping(bank):
    """Preserve the individual options, but allow similar ports to
    share the search for the right pair of timer cycles."""
    groups = []
    for st in bank:
        pts = np.array(st["ports"], float)
        pts[:, 3:7] /= np.linalg.norm(pts[:, 3:7], axis=1)[:, None]
        feature = pts * [1, 1, 1, 115, 115, 115, 115, 220]
        centers, labels = [], []
        for x in feature:
            for j, c in enumerate(centers):
                if np.linalg.norm(x - c) < 1.95:
                    labels.append(j)
                    break
            else:
                labels.append(len(centers))
                centers.append(x)
        groups.append(np.array(labels))
    return groups


def guard_scores(s, wide=0):
    # Both near-tangencies and generous retractions occur in the examples.
    # Estimate the uncertainty of each minimum from its trim gradient.
    std = 0.020 + s.sigma * s.gscale
    gap = s.gap
    a = abs(gap - 0.013) / std
    if wide == 1:
        b = np.maximum(0, np.maximum(1.10 - gap, gap - 11.5)) / (std + 0.04)
    else:
        b = np.maximum(0, np.maximum(1.48 - gap, gap - 9.02)) / std
    b = np.where(s.rad <= 9.00001, np.maximum(-gap, 0) / std, b)
    return np.minimum(a, b) ** 2, (a <= b).astype(np.int32)


def partial_stroke(s, m):
    # One extreme on each side can be much closer than the others.
    low = m[:, :6].min(axis=1)
    hi = m[:, 6:].min(axis=1)
    penalty = np.maximum(3.96 - m, 0) ** 2
    return (
        np.maximum(-low, 0) ** 2
        + np.maximum(-hi, 0) ** 2
        + np.maximum(
            0, penalty.sum(axis=1) - np.maximum(3.96 - low, 0) ** 2 - np.maximum(3.96 - hi, 0) ** 2
        )
    ) / (s.sigma + 0.033) ** 2


def enumerate_paths(s, bank, wide):
    g, t = guard_scores(s, wide)
    margin = s.slack.min(axis=1)
    tables = s.ids[bank]
    if wide >= 2:
        valid = (margin > -s.radius - 0.01) & (s.gap > -s.radius - 0.01)
        g = np.minimum(g, 9.0) * 0.18 + (np.minimum(0, s.gap) / (s.sigma + 0.04)) ** 2
    else:
        valid = (margin > -(4.5 + 2 * wide) * s.sigma - 0.04) & (g < (5.0 + 3 * wide) ** 2)
    # Remove options which cannot finish at home before growing prefixes.
    possible = np.array([True])
    for table in reversed(tables):
        valid[table] &= possible[None, :]
        possible = valid[table].any(axis=1)
    last = np.array([0], int)
    paths = np.empty((1, 0), np.int16)
    score = np.zeros(1)
    maxpaths = 360000
    for table in tables:
        i, j = np.nonzero(valid[table[last]])
        e = table[last[i], j]
        score = score[i] + g[e]
        pick = np.flatnonzero(score <= (44 + 60 * wide))
        if len(pick) > maxpaths:
            pick = pick[small(score[pick] - 0.5 * t[e[pick]], maxpaths)]
        last = j[pick]
        paths = np.column_stack((paths[i[pick]], e[pick].astype(np.int16)))
        score = score[pick]
    if not len(paths):
        return None
    tight = t[paths].sum(axis=1)
    stroke = s.slack[paths[:, 0]].copy()
    for col in paths[:, 1:].T:
        np.minimum(stroke, s.slack[col], out=stroke)
    val = partial_stroke(s, stroke)
    ids = np.flatnonzero(val <= (35 + 90 * wide)) if wide < 2 else np.arange(len(score))
    if not len(ids):
        return None
    return paths[ids], score[ids], tight[ids], stroke[ids], val[ids]


class Bank:
    def __init__(self, s, b, wide=0):
        self.s = s
        self.b = b
        data = enumerate_paths(s, b, wide)
        self.n = 0
        if data is None:
            return
        paths, score, tight, stroke, partial = data
        labels = grouping(s.banks[b])
        code = np.zeros(len(paths), np.int64)
        for j, label in enumerate(labels):
            code = code * 4 + label[s.port[paths[:, j]]]
        order = np.argsort(code, kind="stable")
        self.starts = starts = np.r_[0, np.flatnonzero(np.diff(code[order])) + 1]
        self.counts = size = np.diff(np.r_[starts, len(paths)])
        self.n = len(size)

        def mean(x):
            return np.add.reduceat(x, starts, axis=0) / size.reshape((-1,) + (1,) * (x.ndim - 1))

        self.paths = paths[order]
        self.cost = score[order]
        self.tight = tight[order]
        self.margins = stroke[order]
        h = s.energy[self.paths[:, 0]].copy()
        for col in self.paths[:, 1:].T:
            h += s.energy[col]
        self.heat = h / s.heat
        self.z = s.response(b, self.paths)
        self.energy = mean(self.heat)
        self.zbar = mean(self.z)
        self.slack = mean(self.margins)
        self.ng = mean(self.tight)
        self.zerr = np.sqrt(np.maximum(0, mean(abs(self.z) ** 2) - abs(self.zbar) ** 2))
        self.herr = np.sqrt(
            np.maximum(0, mean(self.heat.mean(axis=1) ** 2) - self.energy.mean(axis=1) ** 2)
        )
        self.var = np.sqrt(np.maximum(0, mean(self.margins**2) - self.slack**2))
        self.pen = np.minimum.reduceat(self.cost, starts)
        self.pre = self.pen + np.minimum.reduceat(partial[order], starts) - 1.7 * self.ng
        if wide >= 2:
            self.pre = (
                self.pen + (np.minimum(self.slack, 0) ** 2).sum(axis=1) / (s.sigma + 0.04) ** 2
            )

    def members(self, i):
        return np.arange(self.starts[i], self.starts[i] + self.counts[i])


def quality(s, h, he, m, se):
    """Soft ranking priors from margins in the worked orders.
    A grouping's spread widens the estimates. All final checks use the
    actual limits and the individual (ungrouped) vectors."""
    sig = (s.sigma * 4.35 / np.sqrt(s.heat) + 0.003) + he
    hr = h.max(axis=1)
    lo = np.maximum(np.maximum(0.70 - hr, hr - 0.93), 0) / sig
    hi = abs(1.0 - hr) / sig
    loss = lo**2
    delta = hi**2 - loss
    best = np.partition(delta, 1, axis=1)
    heat_cost = np.maximum(0, loss.sum(axis=1) + best[:, 0] + best[:, 1])
    wid = s.sigma + 0.025 + se
    loss = (np.maximum(np.maximum(3.95 - m, m - 16.1), 0) / wid) ** 2
    delta = ((m - 0.013) / wid) ** 2 - loss
    stroke_cost = np.maximum(
        0, loss.sum(axis=1) + delta[:, :6].min(axis=1) + delta[:, 6:].min(axis=1)
    )
    return heat_cost, stroke_cost


def clusters(s):
    # A group of similar hold rates gives a small complex least squares
    # problem even if the individual modes have different movement rates.
    remaining = set(range(s.m))
    groups = []
    while remaining:
        i = min(remaining)
        diff = np.abs(s.r - s.r[i]) * s.windows[:, 1]
        ids = [j for j in sorted(remaining) if (diff[j] < 0.24).all()]
        remaining.difference_update(ids)
        if len(ids) > 1:
            groups.append(np.array(ids))
    return groups


def compatibility(s, f, b, err, groups):
    """Lower bounds and approximations independent of the cycle count."""
    R = s.r.real
    low = np.exp(R[:, 0] * s.windows[0, 1])
    high = np.exp(R[:, 0] * s.windows[0, 0])
    low2 = np.exp(-R[:, 1] * s.windows[1, 0])
    high2 = np.exp(-R[:, 1] * s.windows[1, 1])
    k = abs(s.kick)
    A, B = abs(f), abs(b)
    d = np.maximum(
        np.maximum(A * low - B * high2 - k, B * low2 - A * high - k), k - A * high - B * high2
    )
    v = np.maximum(0, d) / err
    score = (v * v).sum(axis=1)
    ix = np.flatnonzero(k < 1e-8)
    if len(ix) >= 2:
        # The log magnitudes are linear in the two hold times here.
        x = A[:, ix] + 1e-8
        y = B[:, ix] + 1e-8
        w = np.minimum(x, y) / err[:, ix]
        t = w * np.log(x / y)
        l = w * (-R[ix, 0])
        r = w * (-R[ix, 1])
        mid = s.windows.mean(axis=1)
        sd = np.maximum(0.4 * np.ptp(s.windows, axis=1), 0.01)
        t -= l * mid[0] + r * mid[1]
        a, c, g = dot(l, l) + 1 / sd[0] ** 2, dot(r, r) + 1 / sd[1] ** 2, dot(l, r)
        p, q = dot(t, l), dot(t, r)
        det = np.maximum(a * c - g * g, 1.0e-20)
        u = ((p * c - q * g) / det).clip(-1.25 * sd[0], 1.25 * sd[0])
        v = ((q * a - p * g) / det).clip(-1.25 * sd[1], 1.25 * sd[1])
        rem = t - l * u[:, None] - r * v[:, None]
        score += dot(rem, rem)
    for ix in groups:
        # F * a - B * b = -kick, where a,b are nearly common
        # complex factors. Keep only residual directions outside the fit.
        span = np.ptp(s.windows, axis=1)
        dr = s.r[ix] - s.r[ix].mean(axis=0)
        df = f[:, ix] * np.exp(dr[:, 0] * s.windows[0].mean())
        db = b[:, ix] * np.exp(-dr[:, 1] * s.windows[1].mean())
        scale = err[:, ix] + 0.32 * (
            abs(df) * abs(dr[:, 0]) * span[0] + abs(db) * abs(dr[:, 1]) * span[1]
        )
        x, y, z = df / scale, -db / scale, -s.kick[ix] / scale
        if k[ix].max() < 1e-9:
            y, z = None, -db / scale
        aa = dot(x.conj(), x).real + 1.0e-8
        coef = dot(x.conj(), z) / aa
        resid = z - coef[:, None] * x
        if y is not None:
            v = dot(x.conj(), y) / aa
            u = y - v[:, None] * x
            bb = dot(u.conj(), u).real + 1.0e-8
            beta = dot(u.conj(), resid) / bb
            resid -= beta[:, None] * u
            coef -= beta * v
            siga = np.sqrt(1 / aa + abs(v) ** 2 / bb) + 0.05
            sigb = 1 / np.sqrt(bb) + 0.05
            dy = np.maximum(abs(beta) - high2[ix].max(), low2[ix].min() - abs(beta))
            score += (np.maximum(dy, 0) / sigb) ** 2
            dx = np.maximum(abs(coef) - high[ix].max(), low[ix].min() - abs(coef))
        else:
            siga = 1 / np.sqrt(aa) + 0.05
            dx = np.maximum(
                abs(coef) - high[ix].max() / low2[ix].min(),
                low[ix].min() / high2[ix].max() - abs(coef),
            )
        score += dot(resid.conj(), resid).real + (np.maximum(dx, 0) / siga) ** 2
    return score


def merge(s, a, b, wide=0, maxkeep=12000, until=np.inf):
    if not a.n or not b.n:
        return np.empty((0, 4))
    ia, ib = np.argsort(a.pre), np.argsort(b.pre)
    # For very large products, grow the shortlist from low-cost paths.
    pairs = 70000000 if wide == 0 else 170000000
    if len(ia) * len(ib) > pairs:
        k = int(np.sqrt(pairs))
        ia = ia[: max(k, pairs // len(ib))]
        ib = ib[: max(k, pairs // len(ia))]
    n = len(ib)
    # A vectorized energy join. Check the range along the least uniform
    # legs first and only gather full world arrays for surviving pairs.
    ha = a.energy[ia].mean(axis=1).astype(np.float32).T.copy()
    hb = b.energy[ib].mean(axis=1).astype(np.float32).T.copy()
    legs = np.argsort(-(ha.var(axis=1) + hb.var(axis=1)))
    tol = (s.sigma * 4.5 / np.sqrt(s.heat) + 0.007) * (4.4 + 2 * wide)
    ds = min(1.0, np.sqrt(max(a.counts.max(), b.counts.max()) - 1) * 0.25)
    tol = np.maximum(0.055, tol) + 0.05 * ds
    low = 0.67 - tol if wide < 2 else np.full(6, -0.001)
    high = 1.0 + tol
    # For any timer pair the two state magnitudes and the impulse must
    # form a triangle. Bound each side over its own timer interval.
    # Test selective modes first, before constructing full path pairs.
    modes = []
    if s.m:
        f = abs(a.zbar[ia])
        g = abs(b.zbar[ib])
        ztol = [4.8, 6.5, 9.0][wide]
        err = (0.12 + 2.9 * s.sigma + s.limit) * ztol
        ea = ztol * a.zerr[ia]
        eb = ztol * b.zerr[ib]
        flo, fhi = np.exp(s.r[:, 0, None].real * s.windows[0, ::-1]).T
        blo, bhi = np.exp(-s.r[:, 1, None].real * s.windows[1]).T
        mag = abs(s.kick)

        # Given a magnitude interval for F, bound the possible B range.
        def columns(x):
            return x.astype(np.float32).T.copy()

        amin = columns(np.maximum(f * flo - mag, mag - f * fhi) - ea - err)
        amax = columns(f * fhi + mag + ea + err)
        bmin = columns(g * blo - eb)
        bmax = columns(g * bhi + eb)
        # Approximate rejection rates on a small, evenly spaced subset.
        u, v = max(1, len(ia) // 32), max(1, len(ib) // 32)
        retain = (
            (amin[:, ::u, None] <= bmax[:, None, ::v]) & (amax[:, ::u, None] >= bmin[:, None, ::v])
        ).mean(axis=(1, 2))
        modes = np.argsort(retain)
        del f, g, ea, eb
    groups = clusters(s)
    keep = []
    expected = (s.n + 2) // 4

    def rank(i, j):
        h = a.energy[i] + b.energy[j]
        he = a.herr[i] + b.herr[j]
        m = np.minimum(a.slack[i], b.slack[j])
        se = a.var[i] + b.var[j]
        hc, sc = quality(s, h, he, m, se)
        ng = a.ng[i] + b.ng[j]
        gc = a.pen[i] + b.pen[j] + np.minimum(32.0, 9.0 * abs(ng - expected))
        geom = hc + sc + gc
        if wide:
            hc2 = (
                (np.maximum(h.max(axis=1) - 1, 0) / (0.008 + he + 5 * s.sigma / np.sqrt(s.heat)))
                ** 2
            ).sum(axis=1)
            sc2 = ((np.maximum(-m, 0) / (0.02 + s.sigma + se)) ** 2).sum(axis=1)
            if wide == 1:
                geom = np.minimum(geom, 62 + hc2 + sc2 + 0.35 * gc + 0.025 * (hc + sc))
            else:
                geom = hc2 + sc2 + 0.22 * gc + np.minimum(15.0, 0.07 * (hc + sc))
        cut = np.flatnonzero(geom <= (65 + 70 * wide))
        if not len(cut):
            return
        i, j, geom = i[cut], j[cut], geom[cut]
        err = s.limit + 0.12 + 2.9 * s.sigma + a.zerr[i] + b.zerr[j]
        score = compatibility(s, a.zbar[i], b.zbar[j], err, groups)
        value = score + (0.72 if not wide else 0.24) * geom
        best = small(value, maxkeep)
        keep.append(np.column_stack((value[best], i[best], j[best], geom[best])))
        if len(keep) > 30:
            q = np.concatenate(keep)
            keep[:] = [q[small(q[:, 0], maxkeep)]]

    block = max(1, min(4096, 600000 // n))
    for start in range(0, len(ia), block):
        if keep and monotonic() > until:
            break
        sl = slice(start, start + block)
        valid = None
        for k in legs:
            h = ha[k, sl, None] + hb[k]
            ok = (h >= low[k]) & (h <= high[k])
            if valid is None:
                valid = ok
            else:
                valid &= ok
        for k in modes:
            if retain[k] > 0.998:
                break
            valid &= amin[k, sl, None] <= bmax[k]
            valid &= amax[k, sl, None] >= bmin[k]
        u, v = np.nonzero(valid)
        for offset in range(0, len(u), 20000):
            sl = slice(offset, offset + 20000)
            rank(ia[start + u[sl]], ib[v[sl]])
    if not keep:
        return np.empty((0, 4))
    q = np.concatenate(keep)
    return q[np.argsort(q[:, 0])[:maxkeep]]
