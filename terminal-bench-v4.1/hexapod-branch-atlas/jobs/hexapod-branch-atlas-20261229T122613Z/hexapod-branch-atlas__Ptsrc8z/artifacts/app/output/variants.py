"""Resolve near-coincident port alternatives after the clock search."""

import numpy as np

from motion import Cuts, Motion, close_points, commands
from routes import best_ids
from stage import dot


def projection(s, grad, timer, noise):
    # Estimate squared trim cost in units of the strain allowance.  Project
    # away the two adjustable timers without requiring independent modes.
    j = commands(s, grad) @ s.unscale
    cov = s.strain * (j @ j.T)
    cov.flat[:: len(cov) + 1] += np.asarray(noise) ** 2 * (2 * max(1, s.n))
    whitening = np.linalg.inv(np.linalg.cholesky(cov))
    time = whitening @ timer
    return whitening - time @ np.linalg.pinv(time, rcond=1.0e-10) @ whitening


def variable_rows(s, m, hold):
    """Linearize residuals and estimate the effect of changing each port."""
    zero = np.zeros((s.n, 3))
    z, dz, dt, h, dh = m.dynamics(zero, hold)
    values = np.r_[z.real, z.imag]
    jac = np.concatenate([dz.real, dz.imag])
    timer = np.vstack([dt.real, dt.imag])
    errors = 0.004 + s.limits * 0.56
    noise = np.tile(errors, 2)
    return values, jac, timer, noise, h, dh


def extra_rows(s, m, h, dh):
    # Add observations for likely close limits to disambiguate alternatives.
    # They are soft estimates only. Local optimization has one-sided bounds.
    cuts = close_points(s, m.edges, 0.92)
    c = Cuts(s, m.edges, cuts)
    val, der = c.evaluate(np.zeros((s.n, 3)))
    take = {}
    for k, (kind, i, l, u) in enumerate(cuts):
        key = (kind, -1 if kind < 2 else i)
        if key not in take or val[k] < val[take[key]]:
            take[key] = k
    sel = [k for k in take.values() if abs(val[k]) < 0.65]
    top = h.reshape(-1, 6).argmax(axis=0) * 6 + np.arange(6)
    heat_gap = abs(h[top] / np.maximum(s.heat, 1e-6) - 1)
    order = np.argsort(heat_gap)[:2]
    hot = top[order[heat_gap[order] < 0.073]]
    values = np.r_[val[sel] - 0.013, h[hot] - np.tile(s.heat, s.nw)[hot] + 0.42]
    jac = np.concatenate([der[sel], dh[hot]])
    noise = np.r_[np.full(len(sel), 0.021), np.full(len(hot), 1.5 + s.strain * 2.0)]
    return values, jac, noise


def linear_cost(s, m, hold):
    if s.nm == 0:
        return 0.0
    val, jac, timer, noise, _, _ = variable_rows(s, m, hold)
    proj = projection(s, jac, timer, noise)
    d = proj @ val
    return d @ d


def split_choices(groups):
    halves = [[], []]
    sizes = [1, 1]
    for j, g in sorted(enumerate(groups), key=lambda x: -len(x[1])):
        if len(g) > 1:
            k = int(sizes[0] > sizes[1])
            halves[k].append(j)
            sizes[k] *= len(g)
    return halves, sizes


def combinations(groups, ids, contrib, initial):
    pts = initial[None, :]
    labels = np.zeros((1, 0), int)
    for j in ids:
        width = len(groups[j])
        pts = (pts[:, None, :] + contrib[j]).reshape(len(pts) * width, -1)
        labels = np.column_stack(
            (np.repeat(labels, width, axis=0), np.tile(groups[j], len(labels)))
        )
        if len(pts) > 40000:
            idx = best_ids(dot(pts, pts), 40000)
            pts = pts[idx]
            labels = labels[idx]
    return pts, labels


def nearest(left, right, n):
    a, b = len(left), len(right)
    if a * b > 24_000_000:
        from scipy.spatial import cKDTree

        tree = cKDTree(-right)
        dist, idx = tree.query(left, k=min(b, 4))
        order = best_ids(dist.ravel(), n, True)
        return order // min(b, 4), idx.ravel()[order], dist.ravel()[order] ** 2
    norms = dot(right, right)
    ids = []
    vals = []
    step = max(1, 1_000_000 // b)
    for i in range(0, a, step):
        p = left[i : i + step]
        d = (p @ right.T) * 2.0
        d += dot(p, p)[:, None]
        d += norms
        keep = best_ids(d.ravel(), n)
        vals.append(d.ravel()[keep])
        ids.append(keep + i * b)
    vals = np.concatenate(vals)
    ids = np.concatenate(ids)
    good = best_ids(vals, n, True)
    return ids[good] // b, ids[good] % b, vals[good]


def choose(s, sequence, hold, n=128):
    groups = s.set_options(sequence)
    base = np.array([g[0] for g in groups])
    halves, sizes = split_choices(groups)
    m = Motion(s, s.route(sequence, True))
    if max(sizes) == 1:
        return [(linear_cost(s, m, hold), base)]
    offsets = []
    for st, g in zip(s.banks[0] + s.banks[1], groups):
        p = np.array(st["ports"])[g, :3]
        offsets.append(p - p.mean(axis=0))
    val, jac, timer, noise, h, dh = variable_rows(s, m, hold)
    physical, der, std = extra_rows(s, m, h, dh)
    output = {}
    for include in (True, False):
        if include:
            values = np.r_[val, physical]
            grad = np.concatenate([jac, der])
            t = np.pad(timer, ((0, len(physical)), (0, 0)))
            err = np.r_[noise, std]
        else:
            values, grad, t, err = val, jac, timer, noise
        if not len(values):
            continue
        mat = projection(s, grad, t, err)
        contrib = [off @ (mat @ grad[:, k]).T for k, off in enumerate(offsets)]
        lhs, l = combinations(groups, halves[0], contrib, mat @ values)
        rhs, r = combinations(groups, halves[1], contrib, np.zeros(len(values)))
        i, j, dist = nearest(lhs, rhs, n)
        opts = np.tile(base, (len(i), 1))
        opts[:, halves[0]] = l[i]
        opts[:, halves[1]] = r[j]
        # Interleave both rankings, favouring estimates that include the
        # tight mechanical limits.
        for k, (p, d) in enumerate(zip(opts, dist)):
            val0 = d if include else d + 0.30
            key = tuple(p)
            output[key] = min(
                output.get(key, (np.inf, np.inf)),
                (k * (1 if include else 2.5) + int(not include), val0),
            )
    if not output:
        return [(0.0, base)]
    return [(q[1], np.array(p)) for p, q in sorted(output.items(), key=lambda x: x[1])][:n]


def cycle_seeds(s, terms, ref):
    """Enumerate phase wraps around a near cancellation. Two strong,
    independent phasors define the integer grid of alternate cycles.
    This also handles signed frequencies and a vanishing fixture kick."""
    u, v, w = terms
    phase = np.column_stack([s.r.imag, s.t.imag]) / (2 * np.pi)
    angles = np.vstack((phase, phase * [0.0, 1.0], phase * [1.0, 0.0]))
    h = np.exp(s.t.real * ref[1])
    a = abs(u) * np.exp(s.r.real * ref[0]) * h
    b = abs(v) * h
    c = abs(w)
    power = np.r_[np.minimum(a, c), np.minimum(b, c), np.minimum(a, b)]
    if not len(power) or max(power) == 0:
        return
    basis = angles * power[:, None]
    det = np.abs(basis[:, 0, None] * basis[:, 1] - basis[:, 1, None] * basis[:, 0])
    i, j = np.unravel_index(det.argmax(), det.shape)
    if det[i, j] <= np.max(np.abs(basis)) ** 2 * 1.0e-5:
        return
    mat = angles[[i, j]]
    inv = np.linalg.inv(mat)
    low, high = s.windows
    corners = np.array([[x, y] for x in s.windows[:, 0] for y in s.windows[:, 1]])
    rect = (corners - ref) @ mat.T
    lower = np.floor(rect.min(0)).astype(int)
    upper = np.ceil(rect.max(0)).astype(int) + 1
    size = upper - lower
    if int(size[0]) * int(size[1]) > 5000000:
        return
    # Compute responses in chunks so memory is independent of turn count.
    for start in range(0, int(size[0] * size[1]), 32000):
        n = np.arange(start, min(start + 32000, int(size[0] * size[1])))
        ab = np.column_stack(np.divmod(n, size[1])) + lower
        pt = ab @ inv.T + ref
        valid = ((pt >= low - 0.01) & (pt <= high + 0.01)).all(1)
        if valid.any():
            yield np.clip(pt[valid], low, high)


def alternatives(s, sequence, ref, terms):
    """Rank alternative timer cycles by estimated trim cost."""
    from timers import polish

    m = Motion(s, s.route(sequence, True))
    u, v, w = terms
    val, jac, timer, noise, h, dh = variable_rows(s, m, ref)
    physical, der, std = extra_rows(s, m, h, dh)
    grad = np.concatenate([jac, der])
    t = np.pad(timer, ((0, len(physical)), (0, 0)))
    mat = projection(s, grad, t, np.r_[noise + 0.011, std])
    pred = mat[:, : len(val)].T
    offset = mat[:, len(val) :] @ physical

    def scores(z):
        diff = np.hstack((z.real, z.imag)) @ pred + offset
        return dot(diff, diff)

    pool = []
    for pts in cycle_seeds(s, terms, ref):
        z = (u * np.exp(pts[:, :1] * s.r) + v) * np.exp(pts[:, 1:] * s.t) + w
        cost = scores(z)
        keep = best_ids(cost, 1400)
        pool.append((pts[keep], cost[keep]))
    if not pool:
        return []
    pts, cost = map(np.concatenate, zip(*pool))
    keep = best_ids(cost, 1600)
    pts = pts[keep]
    # Correct small frequency differences within a family.
    refined = []
    for i in range(0, len(pts), 200):
        p, _ = polish(s, u, v, w, pts[i : i + 200], np.ones(s.nm))
        refined.append(p)
    pts = np.concatenate(refined)
    z = (u * np.exp(pts[:, :1] * s.r) + v) * np.exp(pts[:, 1:] * s.t) + w
    cost = scores(z)
    return [(pts[k], cost[k]) for k in best_ids(cost, 48, True)]
