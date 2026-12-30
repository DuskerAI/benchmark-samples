"""Enumeration, ranking and pairing of single-bank routes."""

import numpy as np
from refine import contact_values, dot, fine_parameters, norm, sample_geometry
from scipy.special import ndtr
from timers import least


def tail(z):
    # Smooth quadratic near zero with less influence from outliers.
    z = np.maximum(z, 0)
    return np.where(z < 3, 0.5 * z**2, 3 * z - 4.5)


class Geometry:
    def __init__(self, o):
        self.o = o
        self.sig = np.sqrt(o.strain / (max(1, 2 * o.n) * (1 + 2 * o.smooth))) + 0.002
        x = np.zeros((o.n + 1, 3))
        steps = 40
        D, L, _ = sample_geometry(o, o.e, x, steps)
        L = np.sqrt(L)
        # Nominal stroke margins for both sides of each leg, worst world.
        self.clear = np.stack(
            [
                (L - o.stroke[:, 0]).min(0).reshape(-1, o.nw, 6).min(1),
                (o.stroke[:, 1] - L).min(0).reshape(-1, o.nw, 6).min(1),
            ],
            axis=1,
        )
        i = D.min(0).argmin(1)
        u = D[:, o.e, i].argmin(0) / steps
        u = fine_parameters(o, np.zeros_like(i), o.e, i, u, x, 1 / steps)
        v, w = contact_values(o, o.e, i, u, x)
        proj = (dot(w, v) / dot(v, v)).clip(0, 1)
        diff = w - proj[:, None] * v
        nd = norm(diff)
        gap = nd - o.r
        self.gap = gap
        normal = (proj / np.maximum(nd, 1.0e-10))[:, None] * diff
        di = dot(o.axes[o.I], normal[:, None]) * (1 - u[:, None])
        dj = dot(o.axes[o.J], normal[:, None]) * u[:, None]
        spread = self.sig * np.sqrt(dot(di, di) + dot(dj, dj))
        self.violation = tail(-gap / (spread + 0.025))
        # The examples suggest two types of constraints: probes set
        # near tangency and probes with substantial free travel. Model
        # both, convolving with the expected displacement from trimming.
        # This prior is used to prioritize searches only.
        sd = np.hypot(spread, 0.010)
        tight = 0.89 * np.exp(-tail(abs((gap - 0.013) / sd))) / sd
        loose = ndtr((gap - 1.46) / np.hypot(sd, 0.065)) * ndtr((9.04 - gap) / np.hypot(sd, 0.065))
        cost = -np.log(tight + loose + 1e-100)
        self.cost = np.maximum(cost, tail(-gap / (sd + 0.01)) - 4.0)
        self.tight = (tight > loose).astype(int)
        self.hs = 5.0 * self.sig / np.sqrt(np.maximum(1, o.heat[:6])) + 0.0025
        self.ss = self.sig + 0.012

    def stroke_cost(self, s, partial=False):
        # Per side, consider which individual jack may be close to
        # the limit. A partial path can still acquire a new extremum.
        wide = tail((3.82 - s) / self.ss)
        if partial:
            near = tail((0.012 - s) / self.ss)
        else:
            wide += tail((s - 16.2) / self.ss)
            near = tail(np.abs(s - 0.012) / self.ss)
        return (wide.sum(axis=2) + (near - wide).min(axis=2)).sum(axis=1)

    def heat_cost(self, h):
        # Like the stroke score, this is a search heuristic. The optimizer
        # eventually enforces all individual inequalities in every world.
        near = tail(abs(h - 1.0) / self.hs)
        wide = tail((0.686 - h) / self.hs) + tail((h - 0.924) / self.hs)
        extra = np.partition(near - wide, 1, axis=1)[:, :2]
        return wide.sum(axis=1) + extra.sum(axis=1)


class Bank:
    def __init__(self, geo, b, size=50000, breadth=1, physical=False):
        o = geo.o
        delta = geo.ss
        # Optimistic per-edge screen followed by a layered path search.
        s = geo.clear
        viable = (
            (geo.cost < 7 * breadth**2)
            & (s.min((1, 2)) >= -min(np.sqrt(o.strain) + 0.03, delta * 4.5 * breadth))
            & (geo.stroke_cost(s, True) < 16 * breadth**2)
        )
        if physical:
            viable = np.minimum(s.min((1, 2)), geo.gap) > -np.sqrt(o.strain) - 0.02

        def stroke_penalty(x):
            if physical:
                return tail(-x / geo.ss).sum((1, 2))
            return geo.stroke_cost(x, True)

        edge_cost = geo.violation if physical else geo.cost
        self.bank = b
        code = np.zeros(1, dtype=np.int64)
        paths = np.zeros((1, 0), np.int32)
        last = np.zeros(1, int)
        score = np.zeros(1)
        gap = np.full((1, 2, 6), np.inf)
        hot = np.zeros((1, o.nl))
        H = o.H / np.maximum(o.heat, 1.0e-6)
        for edges in o.edges[b]:
            ei, j = np.nonzero(viable[edges[last]])
            if not len(ei):
                ei, j = np.nonzero(np.ones_like(edges[last]))
            e = edges[last[ei], j]
            g = np.minimum(gap[ei], s[e])
            total = score[ei] + edge_cost[e]
            h = hot[ei] + H[e]
            est = total + stroke_penalty(g)
            est += tail((h.reshape(-1, o.nw, 6).max(1) - 1) / geo.hs).sum(1)
            valid = np.flatnonzero(est < est.min() + 12 * breadth**2 + 2.0)
            if o.counts[b] > 1:
                # The next stroke needs just the last port. Among prefixes
                # differing only at earlier, almost identical ports keep a
                # representative for each possible last port. All the
                # alternatives are made available again at refinement.
                new_code = code[ei] * 4 + o.group[e]
                key = new_code[valid] * 4 + j[valid]
                order = np.lexsort((est[valid], key))
                first = np.r_[True, np.diff(key[order]) != 0]
                valid = valid[order[first]]
            if len(valid) > size:
                valid = valid[least(est[valid], size)]
            if o.counts[b] > 1:
                code = new_code[valid]
            paths = np.column_stack([paths[ei[valid]], e[valid]]).astype(np.int32, copy=False)
            last, score, gap, hot = j[valid], total[valid], g[valid], h[valid]
        self.rank = score + stroke_penalty(gap)
        idx = np.argsort(self.rank)
        self.rank = self.rank[idx]
        self.paths = paths[idx]
        self.hot = hot[idx].reshape(-1, o.nw, 6)
        self.heat = self.hot.mean(1)
        self.gap = gap[idx]
        self.score = score[idx]
        self.tight = geo.tight[self.paths].sum(1)
        # States immediately before the holds (bank zero) and the negative
        # state needed to cancel bank one, in the latch reference frame.
        z = np.zeros((len(paths), o.nm), complex)
        if b == 0:
            z[:] = o.start
        trans = np.ones_like(z)
        for e in self.paths.T:
            f = o.f[e] ** 2
            z = z * f + o.madd[e]
            trans *= f
        self.z = z if not b else z / trans
        self.trans = trans

    def __len__(self):
        return len(self.paths)


def bitmask(values):
    return int.from_bytes(np.packbits(values, bitorder="little").tobytes(), "little")


def pair_blocks(geo, left, right, breadth, strict=True, block=40000):
    """Intersect heat and stroke ranges using bitsets of right-hand paths.
    Quantizing outward makes the first range test cheap for large banks.
    """
    m, n = len(left), len(right)
    if m * n <= 200000:
        yield np.repeat(np.arange(m), n), np.tile(np.arange(n), m)
        return
    masks = []
    allbits = (1 << n) - 1
    if strict:
        for side in range(2):
            # A small stroke window can be attained on either path.
            hi = 0.04 + geo.ss * 4.2 * breadth
            far = max(hi + 0.05, 3.8 - geo.ss * 4 * breadth)
            gap = right.gap[:, side, :]
            near = [bitmask(gap[:, k] < hi) for k in range(6)]
            farbits = [bitmask(gap[:, k] > far) for k in range(6)]
            table = []
            for k in range(6):
                mask = allbits
                for a in range(6):
                    if a != k:
                        mask &= farbits[a]
                table.append((mask, mask & near[k]))
            hits = 0
            for t in table:
                hits |= t[1]
            options = [hits] + [a for pair in table for a in pair]
            gap = left.gap[:, side, :]
            idx = np.where(gap.min(1) > far, 0, 1 + 2 * gap.argmin(1) + (gap.min(1) > hi))
            masks.append([options[i] for i in idx])
    # Combine the six heat bands. Use a separate mask for paths near
    # each limiting value, allowing all choices of the limiting legs.
    tight = []
    for k, sig in enumerate(geo.hs):
        lo, hi = 0.667 - 3.7 * sig * breadth, 1.003 + 4.2 * sig * breadth
        tlo = 0.976 - 4.1 * sig * breadth
        if not strict:
            lo = tlo = 0.0
        x = left.heat[:, k]
        y = right.heat[:, k]
        # Buckets indexed by the left path's contribution to this drive.
        bins, idx = np.unique(np.floor(110 * x), return_inverse=True)
        good = [bitmask((y >= lo - (h + 1) / 110) & (y <= hi - h / 110)) for h in bins]
        masks.append([good[i] for i in idx])
        if strict:
            hit = [bitmask(y >= tlo - (h + 1) / 110) for h in bins]
            tight.append([hit[i] for i in idx])
    bytecount = (n + 7) // 8
    rows = []
    data = bytearray()
    count = 0

    def expand():
        ii, jj = np.nonzero(
            np.unpackbits(
                np.frombuffer(data, np.uint8).reshape(-1, bytecount), axis=1, bitorder="little"
            )
        )
        return np.array(rows)[ii], jj

    for i in range(m):
        bits = masks[0][i]
        for ms in masks[1:]:
            bits &= ms[i]
            if not bits:
                break
        if bits and tight:
            once = twice = 0
            for ms in tight:
                twice |= once & ms[i]
                once |= bits & ms[i]
            bits = twice
        if bits:
            rows.append(i)
            count += bits.bit_count()
            data.extend(bits.to_bytes(bytecount, "little"))
            if count >= block or len(data) > 500000:
                yield expand()
                count = 0
                rows.clear()
                data.clear()
    if rows:
        yield expand()


def pair_score(g, a, b, i, j):
    heat = (a.hot[i] + b.hot[j]).max(1)
    stroke = np.minimum(a.gap[i], b.gap[j])
    ng = a.tight[i] + b.tight[j]
    typical = (g.o.n + 2) * 0.235
    cost = a.score[i] + b.score[j] + g.stroke_cost(stroke) + g.heat_cost(heat)
    cost += 1.5 * abs(ng - typical)
    return cost


def make_groups(o):
    """Compress close translation alternatives for the timing search."""
    o.port = np.zeros(len(o.e), np.int32)
    o.group = np.zeros_like(o.port)
    o.variants = []
    o.counts = []
    for edges in o.edges:
        choices = []
        n = 1
        for edge in edges:
            p = o.Q[edge[0]]
            groups = []
            for j, q in enumerate(p):
                for group in groups:
                    h = q - p[group[0]]
                    if abs(h[7]) < 0.001 and norm(h[3:7]) < 0.004 and norm(h[:3]) < 2.1:
                        group.append(j)
                        break
                else:
                    groups.append([j])
            arr = np.zeros(len(p), int)
            for j, g in enumerate(groups):
                arr[g] = j
            o.port[edge] = np.arange(len(p))
            o.group[edge] = arr
            n *= max(map(len, groups))
            choices.append(groups)
        o.variants.append(choices)
        o.counts.append(n)


def variants(o, b, ids):
    items = [g[j] for g, j in zip(o.variants[b], o.group[ids])]
    n = np.prod(list(map(len, items)), dtype=int)
    if n == 1:
        return ids[None, :]
    if n > 8192:
        # Also bound memory for orders with more than two close ports
        # at many successive stations.
        rng = np.random.default_rng(17 + b)
        selection = rng.choice(n, 8192, replace=False)
        selection[0] = np.ravel_multi_index(
            tuple(ports.index(o.port[e]) for ports, e in zip(items, ids)), tuple(map(len, items))
        )
        n = len(selection)
    else:
        selection = np.arange(n)
    which = np.unravel_index(selection, tuple(map(len, items)))
    paths = np.empty((n, len(ids)), np.int32)
    prev = 0
    for i, (edge, ports, indices) in enumerate(zip(o.edges[b], items, which)):
        curr = np.asarray(ports)[indices]
        paths[:, i] = edge[prev, curr]
        prev = curr
    return paths


def mode_groups(o):
    # Modes with closely spaced rates share almost the same two factors.
    # Group only for a low-cost test of a pair of paths.
    groups = []
    span = np.max(abs(o.windows), axis=1)
    for i, r in enumerate(o.hrate):
        for group in groups:
            if np.max(abs(o.hrate[group] - r) * span) < 0.12:
                group.append(i)
                break
        else:
            groups.append([i])
    return [group for group in groups if len(group) > 1]


def mode_scale(g):
    o = g.o
    home = o.LE[0, 0]
    unit = home / norm(home)[:, None]
    gain = norm(o.weights.T @ unit)
    sig = g.sig
    if max(o.counts) > 1:
        sig = np.hypot(sig, 0.13 * np.sqrt(np.log2(np.prod(o.counts)) / o.n) * 2)
    return o.limit + 0.045 + (gain + 0.15) * (0.65 * sig * np.sqrt(o.n))


def modal_cost(g, left, right, i, j, groups):
    o = g.o
    if not o.nm:
        return np.zeros(len(i))
    a = left.z[i]
    b = right.z[j]
    aa, bb, k = abs(a), abs(b), abs(o.kick)
    da = np.exp(o.hrate[:, 0, None].real * o.windows[0])
    db = np.exp(-o.hrate[:, 1, None].real * o.windows[1])
    amin, amax = aa * da.min(1), aa * da.max(1)
    bmin, bmax = bb * db.min(1), bb * db.max(1)
    inv = abs(right.trans[j]) * np.exp(o.hrate[:, 1].real * o.windows[1].mean()) / mode_scale(g)
    # The three phasors must at least be capable of forming a triangle.
    miss = np.maximum(np.maximum(amin - bmax, bmin - amax) - k, k - amax - bmax)
    cost = np.log1p((np.maximum(miss, 0) * inv) ** 2).sum(1)
    # For modes with a common pair of rates, project away the kick.
    # The two remaining vectors have to be nearly collinear.
    for cols in groups:
        q = o.hrate[cols]
        drift = np.max(abs(q - q.mean(0)) * np.max(abs(o.windows), axis=1), axis=0)
        sd = 1 / inv[:, cols] + drift[0] * amax[:, cols] + drift[1] * bmax[:, cols]
        x, y, z = a[:, cols] / sd, b[:, cols] / sd, o.kick[cols] / sd

        def inner(x, y):
            return np.einsum("ij,ij->i", x.conj(), y)

        zn = inner(z, z).real.clip(1e-25)
        x -= (inner(z, x) / zn)[:, None] * z
        y -= (inner(z, y) / zn)[:, None] * z
        xn = np.sqrt(inner(x, x).real)
        yn = np.sqrt(inner(y, y).real)
        cs = (abs(inner(x, y)) / (xn * yn + 1e-15)).clip(0, 1)
        xu, xv = xn * da[cols].min(), xn * da[cols].max()
        yu, yv = yn * db[cols].min(), yn * db[cols].max()
        residual = np.maximum(0, np.maximum(xu - yv, yu - xv)) ** 2 + 2 * xu * yu * (1 - cs)
        cost += (len(cols) - 1) * np.log1p(residual / (len(cols) - 1))
    return cost


def amplitude_cost(g, left, right, i, j, step=0.18, cap=3000):
    """Compare the magnitudes through the first hold and impulse to
    those required by the return sweep. For the second hold these vary
    monotonically, and their logarithms form a straight line."""
    from timers import grid

    o = g.o
    S = grid(o, 0, step, cap)
    if not np.any(o.kick):
        S = np.linspace(*o.windows[0], 51)
    dt = np.max(np.diff(S), initial=0.0)
    r = -o.hrate[:, 1].real
    expa = np.exp(S[:, None] * o.hrate[:, 0])
    size = max(4, min(1024, 180000 // len(S)))
    costs = []
    for start in range(0, len(i), size):
        ai, bj = i[start : start + size], j[start : start + size]
        a, b = left.z[ai], right.z[bj]
        target = abs(b) + 1e-14
        err = mode_scale(g) / np.maximum(1e-12, abs(right.trans[bj]))
        # Contribution of the angular discretization to magnitude error
        # vanishes for modes without a kick.
        err = err + 0.24 * dt * abs(o.hrate[:, 0]) * np.minimum(abs(a), abs(o.kick))
        w = (target / err) ** 2
        w = w / (1 + w / 4000)
        inv = 1.0 / np.maximum(1e-16, w @ (r * r))
        a2 = abs(a) ** 2
        cross = a * np.conj(o.kick)
        m = np.zeros((len(ai), len(S)))
        p = np.zeros_like(m)
        for col in range(o.nm):
            f = expa[:, col]
            sq = a2[:, col, None] * (abs(f) ** 2) + abs(o.kick[col]) ** 2
            if o.kick[col]:
                c = cross[:, col, None]
                sq += 2 * (c.real * f.real - c.imag * f.imag)
            d = 0.5 * np.log(np.maximum(sq, 1.0e-24)) - np.log(target[:, col, None])
            t = d * w[:, col, None]
            m += t * d
            p += t * r[col]
        t = (p * inv[:, None]).clip(*o.windows[1])
        costs.append(np.min(m - 2 * p * t + t * t / inv[:, None], axis=1))
    return np.concatenate(costs)


def candidates(g, stage, deadline):
    """Rank bank pairs, spending the more expensive phase tests only
    on promising matches. Later passes broaden all the search bands."""
    from time import monotonic

    o = g.o
    width = [1.0, 1.55, 2.35, 3.0][stage]
    size = [52000, 100000, 155000, 65000][stage]
    left, right = [Bank(g, b, size, width, physical=stage == 3) for b in (0, 1)]
    groups = mode_groups(o)
    target = [8000, 30000, 60000, 50000][stage]
    pool = []
    top = np.inf
    rows = 0
    for i, j in pair_blocks(
        g, left, right, width * (1.28 if max(o.counts) > 1 else 1.0), stage < 3
    ):
        if stage == 3:
            h = (left.hot[i] + right.hot[j]).max(1)
            cost = tail((h - 1.0) / g.hs).sum(1)
            cost += left.rank[i] + right.rank[j]
        else:
            cost = pair_score(g, left, right, i, j)
        if len(cost) == 0:
            continue
        keep = cost <= min(cost.min() + 30 * width, top + 30 * width)
        i, j, cost = i[keep], j[keep], cost[keep]
        if len(i):
            mcost = modal_cost(g, left, right, i, j, groups)
            total = cost + mcost * (1.7 + stage * 0.75)
            sel = least(total, target)
            top = min(top, total.min())
            pool.append((i[sel], j[sel], total[sel]))
            rows += len(sel)
        if rows > 4 * target:
            u, v, c = map(np.concatenate, zip(*pool))
            sel = least(c, target)
            pool = [(u[sel], v[sel], c[sel])]
            rows = len(sel)
        if pool and monotonic() > deadline:
            break
    if not pool:
        return []
    i, j, cost = map(np.concatenate, zip(*pool))
    keep = least(cost, target)
    keep = keep[cost[keep] < cost.min() + 38 * width]
    i, j, cost = i[keep], j[keep], cost[keep]
    if o.nm:
        S = np.ptp(o.windows[0]) * np.max(abs(o.hrate[:, 0]))
        steps = min(3000, 1 + int(S / 0.21)) if np.any(o.kick) else 51
        n = int(min(len(i), max(160, [850000, 4000000, 7000000, 4000000][stage] // steps)))
        amp = amplitude_cost(g, left, right, i[:n], j[:n], 0.21)
        rank = np.log1p(amp / max(1, o.nm * 0.5)) * o.nm * 2 + (cost[:n] - cost[0]) * 0.7
        keep = least(rank, [80, 350, 750, 500][stage])
    else:
        keep = np.arange(min(120, len(i)))
    return [np.r_[left.paths[i[h]], right.paths[j[h]]] for h in keep]
