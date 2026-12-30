"""Port path enumeration, screening and ranking.

Profile 0 scores slack using the ranges of guard, length and heat
margins seen in the examples. Profile 1 has wider tails and profile
2 only penalizes potential physical violations. These are search
heuristics. The final acceptance tests are in refine.py.
"""

import numpy as np

from merlin import dot


def geometry(m):
    # Find closest approaches and estimate their sensitivity to the two trims.
    u0 = np.linspace(0.0, 1.0, 101)
    e = np.arange(len(m.h))
    l, c = m.samples(e, u0)
    low = l.min(1) - m.lmin
    high = m.lmax - l.max(1)
    stroke = np.hstack([x.reshape(len(e), -1, 6).min(1) for x in [low, high]])
    ii, jj = np.unravel_index(c.reshape(len(e), -1).argmin(1), c.shape[1:])
    center = c[e, ii, jj]
    left = c[e, np.maximum(ii - 1, 0), jj]
    right = c[e, np.minimum(ii + 1, len(u0) - 1), jj]
    off = np.clip((left - right) / np.maximum(2 * (left + right - 2 * center), 1e-12), -0.5, 0.5)
    off[(ii == 0) | (ii == len(u0) - 1)] = 0.0
    u = (ii + off) / (len(u0) - 1)
    L = m.vectors(e, u[:, None])[e, 0, jj]
    g = m.g
    H = g[:, :3] + (g[:, 3:6] - g[:, :3]) * u[:, None] - m.A[jj]
    a = np.clip(dot(H, L) / dot(L, L), 0, 1)
    C = H - a[:, None] * L
    dist = np.linalg.norm(C, axis=1)
    slack = dist - m.r
    grad = (a / np.maximum(dist, 1e-10))[:, None] * C
    proj = (m.axis[m.ij] @ grad[:, None, :, None])[..., 0] * np.stack([1 - u, u], 1)[..., None]
    sens = np.linalg.norm(proj, axis=(1, 2))
    return stroke, slack, sens


def guard_score(m, slack, sens):
    sd = scale(m)
    sig = np.hypot(sens * sd, 0.011)
    # Two common ranges in the examples - a broad range of clearance, and
    # small margins whose scale depends strongly on the station directions.
    tightly = 0.5 * ((slack - 0.013) / sig) ** 2 + np.log(sig)
    band = np.where(m.r <= 9.000001, 0, 1.45)
    wide = 0.5 * (np.maximum(0, np.maximum(band - slack, slack - 9.0)) / (sig + 0.055)) ** 2
    return np.minimum(tightly, wide)


def scale(m):
    return max(0.01, np.sqrt(m.strain / (max(2 * m.n, 1) * (1 + 2 * m.smooth))))


def top_indices(val, k):
    return np.argpartition(val, k)[:k] if len(val) > k else np.arange(len(val))


def generate(m, b, stroke, gc, sd, keep=550000):
    # Layered graph of possible transitions within one bank. The row at
    # the last station determines which edges extend the current prefix.
    paths = np.empty((1, 0), np.int32)
    cost = np.zeros(1)
    last = np.zeros(1, int)
    penalty = 0.1 * (np.minimum(0.0, stroke.min(1)) / sd) ** 2
    for edges in m.edges[b]:
        ee = edges[last]
        cc = cost[:, None] + (gc + penalty)[ee]
        i, j = np.nonzero(cc <= max(32, cc.min() + 20))
        cost = cc[i, j]
        if len(cost) > keep:
            k = top_indices(cost, keep)
            i, j, cost = i[k], j[k], cost[k]
        paths = np.column_stack((paths[i], ee[i, j].astype(np.int32)))
        last = j
    return paths


def edge_stats(m):
    stroke, slack, sens = geometry(m)
    gc = guard_score(m, slack, sens)
    heat, gain, kick = m.updates(slice(None))
    return stroke, slack, gc, heat, gain, kick


def bank_result(paths, stats):
    st, _, gc, heat, _, _ = stats
    s = st[paths[:, 0]]
    h = heat[paths[:, 0]]
    c = gc[paths[:, 0]]
    for ids in paths[:, 1:].T:
        np.minimum(s, st[ids], out=s)
        h += heat[ids]
        c += gc[ids]
    return s, h, c


def bank_state(m, b, paths, stats):
    gain, kick = stats[-2:]
    if b:
        z = 0.0
        for i in paths.T[::-1]:
            z = (z - kick[i]) / gain[i]
    else:
        z = m.start
        for i in paths.T:
            z = z * gain[i] + kick[i]
    return z


def shared_rates(m):
    """Combine modes with close hold rates to cancel their latch kick.

    For both timers factor out a common exponential. The residual ratio
    of the two exponentials is enclosed in a disk about its value at
    mid-window. Very different rates would make that disk uninformative.
    """
    width = np.diff(m.windows, axis=1).ravel()
    for i in range(len(m.move)):
        for j in range(i):
            if min(abs(m.kick[i]), abs(m.kick[j])) < 1.0:
                continue
            conj = (
                abs((m.rates[i].imag + m.rates[j].imag) * width).sum()
                < abs((m.rates[i].imag - m.rates[j].imag) * width).sum()
            )
            g = np.conj if conj else np.asarray
            dr = g(m.rates[j]) - m.rates[i]
            half = 0.5 * width
            err = np.abs(dr) * half * np.exp(abs(dr.real) * half)
            if np.max(err) > 0.32:
                continue
            k1, k2 = m.kick[i], g(m.kick[j])
            scale = np.hypot(abs(k1), abs(k2))
            yield i, j, g, k2 / scale, k1 / scale, dr, err


def radial_bounds(m, z, b):
    # Range of reachable magnitudes at the fixture change.
    rate = m.rates[:, b] * (-1 if b else 1)
    lo, hi = np.sort(np.exp(rate.real[:, None] * m.windows[b]), axis=1).T
    u, v = abs(z) * lo, abs(z) * hi
    if not b:
        k = abs(m.kick)
        u, v = np.maximum(u - k, k - v), v + k
    mins, maxs = [u], [v]
    for i, j, g, ci, cj, dr, err in shared_rates(m):
        ratio = np.exp(dr[b] * m.windows[b].mean() * (-1 if b else 1))
        x, y = ci * z[:, i : i + 1], cj * ratio * g(z[:, j : j + 1])
        r = abs(x - y)
        delta = abs(y) * err[b]
        mins.append((r - delta) * lo[i])
        maxs.append((r + delta) * hi[i])
    return np.hstack(mins), np.hstack(maxs)


class Bank:
    def __init__(self, m, b, stats, limit=70000, profile=0):
        sd = scale(m)
        st, slack, gc, heat, gain, kick = stats
        if profile:
            # Wider search when the margins in the examples are poor
            # predictors. A long tail keeps unusual clearances in play.
            gc = 0.5 * (np.minimum(0.0, slack) / (0.6 * sd + 0.015)) ** 2
            if profile == 1:
                gc += np.log1p((np.maximum(0.0, slack - 9.0) / 2.5) ** 2)
                gc += 0.6 * np.maximum(0.0, 1.0 - slack)
            stats = (st, slack, gc, heat, gain, kick)
        paths = generate(m, b, st, gc, sd)
        s, h, c = bank_result(paths, stats)
        # A path can contain just one of the two global length extrema,
        # or neither. Avoid requiring a tight upper/lower bound per bank.
        a = np.sort(s.reshape(-1, 2, 6), axis=-1)
        penalty = 0.5 * np.sum((np.minimum(a[:, :, 0], 0.0) / sd) ** 2, 1)
        priority = c + penalty
        if not profile:
            extra = np.maximum(0.0, 3.8 - a[:, :, 1:]) / (sd + 0.055)
            tight = np.minimum(3.5, 0.5 * ((a[:, :, 0] - 0.013) / sd) ** 2) - 1.8
            priority += 0.5 * np.sum(extra**2, (1, 2))
            priority += np.sum(np.where(a[:, :, 0] < 3.25, tight, 0), 1)
        elif profile == 1:
            priority += np.sum(np.log1p(np.maximum(0.0, 3.5 - s) ** 2), 1)
        priority += 0.5 * np.sum(
            (np.maximum(h - m.heat, 0.0) / (5 * sd * np.sqrt(m.heat_scale))) ** 2, 1
        )
        order = top_indices(priority, limit)
        order = order[np.argsort(priority[order])]
        self.paths, self.s, self.h, self.c, self.priority = [
            ar[order] for ar in (paths, s, h, c, priority)
        ]
        self.h = (self.h / m.heat_scale).reshape(len(order), -1, 6)
        self.z = bank_state(m, b, self.paths, stats)
        self.lo, self.hi = radial_bounds(m, self.z, b)

    def count(self, budget):
        return min(
            len(self.c),
            max(75, np.searchsorted(self.priority, max(budget, self.priority[0] + budget + 2))),
        )


def search_boxes(m, left, right, na, nb, profile):
    """Simple necessary conditions for overlapping time/heat ranges.

    Each pair of columns describes a comparison left[i] <= right[j].
    Extrema of the magnitudes suffice for the triangle inequalities.
    The allowances cover expected changes due to the later trim search.
    """
    sd = scale(m)
    ha, hb = left.h[:na], right.h[:nb]
    zm = (4.5 if profile != 2 else 7.0) * (4.3 * sd + m.limit + 0.04)
    zm = np.pad(zm, (0, left.lo.shape[1] - len(zm)), constant_values=6.0 + sd)
    hm = (4.5 if profile != 2 else 7.0) * 4.8 * sd / np.sqrt(m.heat_scale[:6])
    l = [ha.mean(1), left.lo[:na], -left.hi[:na]]
    u = [1 + hm - hb.mean(1), right.hi[:nb] + zm, -right.lo[:nb] + zm]
    if profile == 1:
        l.append(0.635 - hm - ha.max(1))
        u.append(hb.max(1))
    if not profile:
        l.append(0.68 - hm - ha.max(1))
        u.append(hb.max(1))
        # At least one bank must attain either end of each leg's range.
        # The lower and upper extrema need not be on the same bank.
        l.append((left.s[:na] > (16.15 + 4 * sd)).astype(float))
        u.append((right.s[:nb] <= (16.15 + 4 * sd)).astype(float))
    return np.hstack(l), np.hstack(u)


def box_join(l, r):
    """Filter the Cartesian product with packed masks for threshold tests."""
    na, nb = len(l), len(r)
    if na > nb:
        for j, i in box_join(-r, -l):
            yield i, j
        return
    # Strongest rejection tests first. Binning rounds outwards.
    nbin = 128
    tests = []
    for k, (x, y) in enumerate(zip(l.T, r.T)):
        if x.max() <= y.min():
            continue
        ys = np.sort(y)
        ish = np.searchsorted(ys, x)
        tests.append((ish.mean(), k, ys, ish))
    tests.sort(reverse=True, key=lambda v: v[0])
    count = min(len(tests), 24)
    if na * nb < 140000:
        good = np.ones((na, nb), bool)
        for _, k, _, _ in tests[:count]:
            good &= l[:, k, None] <= r[None, :, k]
        yield np.nonzero(good)
        return
    masks = []
    size = (nb + nbin - 1) // nbin
    for _, k, ys, ish in tests[:count]:
        cuts = ys[::size]
        packed = np.packbits(r[None, :, k] >= cuts[:, None], axis=1)
        packed = np.vstack((packed, np.zeros_like(packed[0])))
        masks.append((packed, np.where(ish == nb, len(cuts), ish // size)))
    nr = max(1, min(1024, 12000000 // nb))
    for base in range(0, na, nr):
        end = min(na, base + nr)
        f = np.full((end - base, (nb + 7) // 8), 255, np.uint8)
        for packed, bins in masks:
            f &= packed[bins[base:end]]
        # Usually only a small fraction of bytes are nonzero.
        ii, jj = np.nonzero(f)
        if not len(ii):
            yield np.empty(0, int), np.empty(0, int)
            continue
        idx, offs = np.nonzero(np.unpackbits(f[ii, jj, None], axis=1))
        jj = jj[idx] * 8 + offs
        ok = jj < nb
        yield ii[idx[ok]] + base, jj[ok]


def pair_score(m, left, right, i, j, profile=0):
    sd = scale(m)
    cost = left.c[i] + right.c[j]
    gap = np.minimum(left.s[i], right.s[j])
    if profile:
        cost += 0.5 * np.sum((np.minimum(gap, 0.0) / sd) ** 2, 1)
    else:
        z = np.sort(gap.reshape(-1, 2, 6), axis=2)
        near = (z[:, :, 0] - 0.013) / sd
        wide = np.maximum(np.maximum(0.0, 3.85 - z[:, :, 1:]), z[:, :, 1:] - 16.05) / (sd + 0.06)
        cost += 0.5 * np.sum(near**2, 1) + 0.5 * np.sum(wide**2, (1, 2))
    h = (left.h[i] + right.h[j]).max(1)
    sigma = 4.8 * sd / np.sqrt(m.heat_scale[:6])
    if profile:
        hz = np.maximum(h - 1.0, 0.0) / sigma
        if profile == 1:
            hz += np.maximum(0.0, 0.68 - h) / np.hypot(sigma, 0.018)
            cost += np.sum(np.log1p((np.maximum(0.0, 3.6 - gap) / 0.8) ** 2), 1)
            cost += np.sum(np.log1p((np.maximum(0.0, gap - 16.0) / 1.3) ** 2), 1)
    else:
        thresh = np.partition(h, 4, axis=1)[:, 4:5]
        hz = (
            np.where(h >= thresh, h - 0.9999, np.maximum(np.maximum(h - 0.93, 0.682 - h), 0.0))
            / sigma
        )
    cost += 0.5 * dot(hz, hz)
    err = np.maximum(left.lo[i] - right.hi[j], right.lo[j] - left.hi[i])
    err = np.maximum(err, 0.0)
    nm = len(m.limit)
    err[:, :nm] /= sd * 4.5 + m.limit + 0.02
    err[:, nm:] /= sd * 6.0 + 0.15
    cost += 0.5 * dot(err, err)
    return cost


def pair_search(m, left, right, na, nb, stop, profile=0, keep=30000):
    l, r = search_boxes(m, left, right, na, nb, profile)
    ii, jj, cost = [], [], []
    total = 0
    for a, b in box_join(l, r):
        for z in range(0, len(a), 50000):
            i, j = a[z : z + 50000], b[z : z + 50000]
            val = pair_score(m, left, right, i, j, profile)
            mask = top_indices(val, keep)
            ii.append(i[mask])
            jj.append(j[mask])
            cost.append(val[mask])
            total += len(mask)
            if total > 4 * keep:
                key = np.concatenate(cost)
                idx = top_indices(key, keep)
                ii = [np.concatenate(ii)[idx]]
                jj = [np.concatenate(jj)[idx]]
                cost = [key[idx]]
                total = keep
            if stop():
                break
        if stop():
            break
    if not total:
        return np.empty(0, int), np.empty(0, int), np.empty(0)
    val = np.concatenate(cost)
    k = top_indices(val, keep)
    k = k[val[k].argsort()]
    return np.concatenate(ii)[k], np.concatenate(jj)[k], val[k]
