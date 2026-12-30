"""Continuous part of the compiler. All calibrations use the same variables."""

import numpy as np
from scipy.optimize import minimize


def dot(a, b):
    return np.einsum("...i,...i->...", a, b)


def norm(a):
    return np.sqrt(dot(a, a))


def contact_values(o, e, l, u, x):
    # Paired lists of edges, world/leg indices and stroke parameters.
    p = o.P[e, :7]
    m = p + (o.Q[e, :7] - p) * u[:, None]
    v = m[:, 3:6]
    cross = np.cross(v, o.B[l])
    vec = (
        m[:, :3]
        - o.A[l]
        + o.B[l]
        + (2 / dot(m[:, 3:], m[:, 3:]))[:, None] * (m[:, 6, None] * cross + np.cross(v, cross))
    )
    g = o.G[e]
    probe = g[:, :3] - o.A[l] + u[:, None] * (g[:, 3:6] - g[:, :3])
    return vec + (1 - u[:, None]) * x[o.I[e]] + u[:, None] * x[o.J[e]], probe


def sample_geometry(o, edges, x, count=48):
    u = np.linspace(0.0, 1.0, count + 1)[:, None, None, None]
    v = o.leg(edges, u[..., 0])
    v += (1 - u) * x[o.I[edges], None, :] + u * x[o.J[edges], None, :]
    g = o.G[edges, None]
    w = g[..., :3] - o.A + u * (g[..., 3:6] - g[..., :3])
    ll = dot(v, v)
    proj = (dot(w, v) / ll).clip(0, 1)
    w -= v * proj[..., None]
    return np.stack([dot(w, w), ll, -ll])


def fine_parameters(o, kind, e, l, u, x, step):
    # Parabolic interpolation on squared distance, including the end caps.
    for _ in range(4):
        z = np.concatenate([u - step, u, u + step])
        v, w = contact_values(o, np.tile(e, 3), np.tile(l, 3), z, x)
        ll = dot(v, v)
        w -= (dot(w, v) / ll).clip(0, 1)[:, None] * v
        k = np.tile(kind, 3)
        a, b, c = np.where(k == 0, dot(w, w), np.where(k == 1, ll, -ll)).reshape(3, -1)
        delta = ((a - c) * 0.5 / np.maximum(a - 2 * b + c, 1.0e-15)).clip(-1, 1)
        u = (u + step * delta).clip(0, 1)
        step *= 0.08
    return u


def contacts(o, edges, x, margin):
    m = 32
    val = sample_geometry(o, edges, x, m)
    cut = np.stack(
        [
            np.broadcast_to((o.r[edges, None] + margin) ** 2, val.shape[2:]),
            np.broadcast_to((o.stroke[:, 0] + margin) ** 2, val.shape[2:]),
            np.broadcast_to(-(np.maximum(o.stroke[:, 1] - margin, 0) ** 2), val.shape[2:]),
        ]
    )
    near = val <= cut[:, None]
    near[:, 1:] &= val[:, 1:] <= val[:, :-1]
    near[:, :-1] &= val[:, :-1] <= val[:, 1:]
    k, t, i, l = np.nonzero(near)
    u = fine_parameters(o, k, edges[i], l, t / m, x, 1 / m)
    return k, i, l, u


def sumsq_penalty(o):
    s = np.eye(2 * o.n) * (1 + 2 * o.smooth)
    for i in range(1, o.n):
        if i != o.ns[0]:
            for j in (2 * i, 2 * i + 1):
                s[j, j - 2] = s[j - 2, j] = -o.smooth
    return s


class Route:
    def __init__(self, o, ids):
        self.o = o
        self.ids = ids
        self.n = 2 * o.n
        self.cost = sumsq_penalty(o)
        self.zero = np.zeros((o.n + 1, 3))
        self.B = np.zeros((o.n + 1, 3, self.n))
        for i in range(o.n):
            self.B[i, :, 2 * i : 2 * i + 2] = o.axes[i].T
        P, Q = self.B[o.I[ids]], self.B[o.J[ids]]
        self.F = np.stack([P, (P + Q) / 2, Q], axis=1)
        self.V0 = o.LE[ids]
        self.h2 = 2 / o.h[ids, None]
        # Collapse all move propagators. The result is
        # (a(lengths)*exp(r0*s) + kick')*exp(r1*t) + b(lengths).
        f = np.repeat(o.f[ids], 2, axis=0)
        tail = np.cumprod(f[::-1], axis=0)[::-1]
        self.start = tail[0] * o.start
        self.kick = tail[2 * o.first] * o.kick
        c = np.vstack((tail[1:], np.ones((1, o.nm), complex)))
        coeff = np.stack([-c[::2], c[::2] - c[1::2], c[1::2]], axis=1)
        mat = coeff.transpose(2, 0, 1)[:, :, :, None] * o.weights.T[:, None, None, :]
        self.M0 = np.ascontiguousarray(mat[:, : o.first].reshape(o.nm, 3 * o.nl * o.first))
        self.M1 = np.ascontiguousarray(
            mat[:, o.first :].reshape(o.nm, 3 * o.nl * (len(ids) - o.first))
        )
        self.mid = self.M0.shape[1]
        self.cut = None

    def update_contacts(self, extra):
        if self.cut is not None:
            extra = tuple(np.r_[old, new] for old, new in zip(self.cut, extra))
        self.cut = extra
        k, i, l, u = self.cut
        o = self.o
        e = self.ids[i]
        self.vbase, self.w = contact_values(o, e, l, u, self.zero)
        self.C = self.B[o.I[e]] * (1 - u[:, None, None]) + self.B[o.J[e]] * u[:, None, None]
        self.kind = k
        self.offset = np.choose(k, [o.r[e], o.stroke[l, 0], o.stroke[l, 1]])
        self.sign = np.where(k == 2, -1.0, 1.0)

    def response(self, x):
        t = x[: self.n]
        v = self.V0 + (self.F @ t)[:, :, None, :]
        length = norm(v)
        unit = v / length[..., None]
        dl = (unit @ self.F).reshape(length.size, self.n)
        delta = np.diff(length, axis=1)
        heat = np.sum((delta[:, 0] ** 2 + delta[:, 1] ** 2) * self.h2, axis=0)
        hc = (2 * self.h2[:, None, :]) * np.stack(
            [-delta[:, 0], delta[:, 0] - delta[:, 1], delta[:, 1]], axis=1
        )
        jh = np.einsum(
            "il,ilj->lj",
            hc.reshape(-1, self.o.nl),
            dl.reshape(3 * len(self.ids), self.o.nl, self.n),
        )
        E0, E1 = np.exp(self.o.hrate * x[-2:]).T
        lengths = length.ravel()
        a = (self.start + self.M0 @ lengths[: self.mid]) * E0 * E1
        c = a + self.kick * E1
        z = c + self.M1 @ lengths[self.mid :]
        jz = np.empty((self.o.nm, self.n + 2), complex)
        jz[:, : self.n] = (E0 * E1)[:, None] * (self.M0 @ dl[: self.mid]) + self.M1 @ dl[self.mid :]
        jz[:, -2] = a * self.o.hrate[:, 0]
        jz[:, -1] = c * self.o.hrate[:, 1]
        return heat, jh, z, jz

    def clearance(self, t):
        v = self.vbase + self.C @ t
        vlen = norm(v)
        proj = (dot(self.w, v) / (vlen * vlen)).clip(0, 1)
        d = v * proj[:, None] - self.w
        dist = norm(d)
        probe = self.kind == 0
        gap = (np.where(probe, dist, vlen) - self.offset) * self.sign
        jac = np.where(
            probe[:, None],
            d * (proj / np.maximum(dist, 1e-12))[:, None],
            v * (self.sign / vlen)[:, None],
        )
        return gap, np.einsum("ij,ijk->ik", jac, self.C)

    def solve(self, guess, slack=1.0, maxiter=90):
        o = self.o
        n = self.n
        if self.cut is None:
            self.update_contacts(contacts(o, self.ids, self.zero, 0.5 + np.sqrt(o.strain)))
        _heat, jh, _z, jz = self.response(guess)
        h_scale = 1 / np.maximum(20, norm(jh))
        scales = np.ones(n + 2)
        if o.nm:
            scales[-2:] = 1 / np.maximum(1, np.sqrt(np.mean(abs(jz[:, -2:]) ** 2, axis=0)))
        lo = np.r_[np.full(n, -6.0), o.windows[:, 0]]
        hi = np.r_[np.full(n, 6.0), o.windows[:, 1]]
        bounds = list(zip((lo - guess) / scales, (hi - guess) / scales))
        # Keep a small numerical reserve under each physical limit.
        lim = o.limit * (1 - 0.003 * slack) + (1 - slack) * 6e-8
        eps = lim * 0.25
        target = np.hypot(lim, eps)
        last = None

        def calc(y):
            nonlocal last
            if last is not None and np.array_equal(y, last[0]):
                return last
            x = guess + scales * y
            heat, jh, z, jz = self.response(x)
            gap, jg = self.clearance(x[:n])
            mag = np.sqrt(z.real**2 + z.imag**2 + eps**2 + 1e-30)
            jv = jz.real * (z.real / mag)[:, None] + jz.imag * (z.imag / mag)[:, None]
            f = np.concatenate(
                [target - mag, (o.heat - heat - 0.001 * slack) * h_scale, gap - 5e-6 * slack]
            )
            J = np.zeros((len(f), n + 2))
            J[: o.nm] = -jv * scales
            J[o.nm : o.nm + o.nl, :n] = -jh * h_scale[:, None]
            J[o.nm + o.nl :, :n] = jg
            last = y.copy(), f, J
            return last

        def objective(y):
            t = guess[:n] + y[:n]
            g = self.cost @ t
            return 0.5 * t.dot(g), np.append(g, [0.0, 0.0])

        con = {"type": "ineq", "fun": lambda y: calc(y)[1], "jac": lambda y: calc(y)[2]}
        result = minimize(
            objective,
            np.zeros(n + 2),
            method="SLSQP",
            jac=True,
            bounds=bounds,
            constraints=con,
            options={"ftol": 3e-10, "maxiter": maxiter},
        )
        return np.clip(guess + scales * result.x, lo, hi), result


def poly_mul(a, b):
    result = np.zeros((a.shape[0], a.shape[1] + b.shape[1] - 1))
    for j in range(a.shape[1]):
        result[:, j : j + b.shape[1]] += a[:, j, None] * b
    return result


def poly_dot(a, b):
    return sum(poly_mul(a[:, :, j], b[:, :, j]) for j in range(3))


def check_motion(o, ids, x, tolerance=6.0e-7):
    """Certify the whole path using Bernstein bounds on polynomial signs.

    With D = q.q and N = D*(C-A), the length and all three branches
    of the probe test reduce to polynomials of degree at most eight.
    An undecided interval is split until proved safe or a new contact
    is found. The projection tests also have to hold over the interval.
    """
    from math import comb

    e = np.repeat(ids, o.nl)
    l = np.tile(np.arange(o.nl), len(ids))
    p = o.P[e, :7].copy()
    q = o.Q[e, :7].copy()
    p[:, :3] += x[o.I[e]]
    q[:, :3] += x[o.J[e]]
    diff = q - p
    q0, q1 = p[:, 3:], diff[:, 3:]
    D = np.column_stack([dot(q0, q0), 2 * dot(q0, q1), dot(q1, q1)])
    B = o.B[l]
    N = np.zeros((len(e), 4, 3))
    N[:, :3] = D[:, :, None] * (p[:, :3] - o.A[l] + B)[:, None]
    N[:, 1:] += D[:, :, None] * diff[:, None, :3]
    for a, qa in enumerate((q0, q1)):
        for b, qb in enumerate((q0, q1)):
            cross = np.cross(qb[:, :3], B)
            N[:, a + b] += 2 * (qa[:, 3:] * cross + np.cross(qa[:, :3], cross))
    W = np.stack([o.G[e, :3] - o.A[l], o.G[e, 3:6] - o.G[e, :3]], axis=1)
    d2 = np.pad(poly_mul(D, D), ((0, 0), (0, 2)))
    F = poly_dot(N, N)
    H = poly_dot(W, W)
    H[:, 0] -= (o.r[e] - tolerance) ** 2
    g = poly_dot(W, N)
    gd = poly_mul(g, D)
    low = F - d2 * np.maximum(0, o.stroke[l, 0, None] - tolerance) ** 2
    high = d2 * (o.stroke[l, 1, None] + tolerance) ** 2 - F
    body = poly_mul(H, F) - poly_mul(g, g)
    tip = poly_mul(H, d2)
    tip[:, :7] += F - 2 * gd
    T = np.array([[comb(j, i) / comb(8, i) for j in range(9)] for i in range(9)])

    def bern(poly):
        return poly @ T[: poly.shape[1]]

    coeff = np.stack(list(map(bern, [low, high, H, body, tip, g, F - gd])), axis=1)
    left = np.array([[comb(i, j) / 2.0**i for i in range(9)] for j in range(9)])
    right = left[::-1, ::-1].copy()
    index = np.arange(len(e))
    u0 = np.zeros(len(e))
    step = 1.0
    for depth in range(28):
        lo, hi, base, bar, cap, b, t = (coeff.min(2) >= 0).T
        can_skip_base = b
        can_skip_cap = t
        can_skip_bar = (coeff[:, 5:].max(2) <= 0).any(1)
        safe = lo & hi & (base | can_skip_base) & (bar | can_skip_bar) & (cap | can_skip_cap)
        if safe.all():
            return None
        index, u0, coeff = index[~safe], u0[~safe], coeff[~safe]
        step *= 0.5
        mid = u0 + step
        # Use the original rational motion here, also for unresolved
        # intervals too close to the tolerance for a strict sign test.
        v, w = contact_values(o, e[index], l[index], mid, x)
        length = norm(v)
        w -= v * (dot(w, v) / dot(v, v)).clip(0, 1)[:, None]
        gap = np.array(
            [
                norm(w) - o.r[e[index]],
                length - o.stroke[l[index], 0],
                o.stroke[l[index], 1] - length,
            ]
        )
        bad = np.min(gap, axis=0) < -tolerance
        if depth == 27 or len(index) > 20000:
            bad[:] = True
        if bad.any():
            return (gap[:, bad].argmin(0), index[bad] // o.nl, l[index[bad]], mid[bad])
        coeff = np.concatenate((coeff @ left, coeff @ right))
        index = np.tile(index, 2)
        u0 = np.r_[u0, mid]
