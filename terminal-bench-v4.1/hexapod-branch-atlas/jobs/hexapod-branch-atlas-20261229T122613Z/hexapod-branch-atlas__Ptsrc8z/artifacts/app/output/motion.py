"""Analytic derivatives of the controller, static cuts and sweep certification."""

from math import comb

import numpy as np

from stage import dot


def product(a, b):
    c = np.zeros((len(a) + len(b) - 1, *np.broadcast_shapes(a.shape[1:], b.shape[1:])))
    for i, p in enumerate(a):
        c[i : i + len(b)] += p * b
    return c


def squared(a):
    return product(a, a).sum(-1)


def bernstein(m):
    return np.array([[comb(i, j) / comb(m, j) for j in range(m + 1)] for i in range(m + 1)])


CONVERT = {k: bernstein(k) for k in range(10)}


def possible_negatives(poly):
    n = len(poly) - 1
    controls = CONVERT[n] @ poly.reshape(n + 1, -1)
    uncertain = np.flatnonzero(controls.min(0) < 0.0)
    for k in uncertain:
        i, j = np.unravel_index(k, poly.shape[1:])
        z = poly[:, i, j]
        roots = np.roots((z[1:] * np.arange(1, n + 1))[::-1])
        # Any negative component has an endpoint or a negative local minimum.
        us = [0.0, 1.0]
        us.extend(r.real for r in roots if abs(r.imag) < 1.0e-6 and 0.0 < r.real < 1.0)
        for u in us:
            if np.polynomial.polynomial.polyval(u, z) < 0:
                yield int(i), int(j), float(u)


def violations(s, edges, xyz, pad=0.0):
    """All stroke and probe comparisons reduce to polynomial signs.
    For clearance use the two caps and the infinite line restricted to
    where the projection lies on the leg. At a projection switch the
    infinite-line distance equals the distance to the corresponding cap.
    """
    d = s.D[:, edges, None]
    shift = np.vstack((xyz, np.zeros(3)))
    x = shift[s.left]
    dx = shift[s.right] - x
    n = s.N[:, edges] + product(d[..., None], np.stack((x, dx))[:, :, None, :])
    p = s.P[:, edges]
    q = squared(n)
    d2 = product(d, d)
    low, high = s.stroke.T
    diff = q.copy()
    diff[:5] -= d2 * np.tile((low + pad) ** 2, s.nw)
    out = [(0, *row) for row in possible_negatives(diff)]
    diff = -q
    diff[:5] += d2 * np.tile((high - pad) ** 2, s.nw)
    out.extend((1, *row) for row in possible_negatives(diff))
    r2 = (s.radius[edges, None] + pad) ** 2
    cap_a = squared(p)
    cap_a[0] -= r2
    cap_b = squared(n - product(p, d[..., None]))
    cap_b[:5] -= d2 * r2
    for cap in (cap_a, cap_b):
        out.extend((2, *row) for row in possible_negatives(cap))
    h = product(p, n).sum(-1)
    side = product(cap_a, q) - product(h, h)
    top = product(h, d) - q
    val = np.polynomial.polynomial.polyval
    for i, j, u in possible_negatives(side):
        if val(u, h[:, i, j]) >= 0.0 and val(u, top[:, i, j]) <= 0.0:
            out.append((2, i, j, u))
    return out


class Cuts:
    """Geometry evaluated at fixed fractions during a local solve."""

    def __init__(self, s, edges, cuts):
        kind, i, l, u = np.array(cuts).reshape(-1, 4).T
        i, l = i.astype(int), l.astype(int)
        e = edges[i]
        self.v, self.p = s.at(e, l, u)
        self.sign = np.where(kind == 1, -1.0, 1.0)
        self.bound = np.where(kind == 0, s.stroke[l % 6, 0], s.stroke[l % 6, 1])
        self.clear = np.flatnonzero(kind == 2)
        self.bound[self.clear] = s.radius[e[self.clear]]
        self.left, self.right = s.left[i], s.right[i]
        self.u = u[:, None]
        self.rows = np.arange(len(i))
        self.n = s.n

    def evaluate(self, xyz):
        r = np.vstack((xyz, np.zeros(3)))
        v = self.v + (1 - self.u) * r[self.left] + self.u * r[self.right]
        lengths = np.sqrt(dot(v, v))
        margin = (lengths - self.bound) * self.sign
        grad = v * (self.sign / np.maximum(lengths, 1e-10))[:, None]
        if len(self.clear):
            i = self.clear
            leg, p = v[i], self.p[i]
            f = (dot(p, leg) / lengths[i] ** 2).clip(0.0, 1.0)
            residual = p - leg * f[:, None]
            d = np.sqrt(dot(residual, residual))
            margin[i] = d - self.bound[i]
            grad[i] = residual * (-f / np.maximum(d, 1e-10))[:, None]
        jac = np.zeros((len(v), self.n + 1, 3))
        jac[self.rows, self.left] = grad * (1.0 - self.u)
        jac[self.rows, self.right] = grad * self.u
        return margin, jac[:, :-1]


def close_points(s, edges, near):
    pts = []
    legs = np.arange(6 * s.nw)[None, :]
    for kind, us, bound in (
        (0, s.low_u[edges], s.stroke[:, 0]),
        (1, s.high_u[edges], s.stroke[:, 1]),
    ):
        v, _ = s.at(edges[:, None], legs, us)
        val = (np.sqrt(dot(v, v)) - bound[legs % 6]) * (1 - 2 * kind)
        for j, l in zip(*np.where(val < near)):
            u = us[j, l]
            pts.append((kind, j, l, u))
    for j, l in zip(*np.where(s.clear[edges] < near)):
        pts.append((2, j, l, s.clear_u[edges[j], l]))
    # A stop is an endpoint of both neighbouring strokes.
    keys = {}
    for k, j, l, u in pts:
        key = (k, j, l, round(float(u), 9))
        if k != 2 and u < 1.0e-10 and j > 0 and j != s.n0 + 1:
            key = (k, j - 1, l, 1.0)
        keys[key] = (k, j, l, u)
    return list(keys.values())


class Motion:
    def __init__(self, s, edges):
        self.s = s
        self.edges = edges
        self.vec = s.vec[edges]
        self.dt = s.dt[edges]
        self.split = s.n0 + 1
        self.prev = np.r_[np.arange(s.n0), np.arange(s.n0 + 1, s.n + 1)]
        # A sample contributes to all later updates through one exponent.
        remaining = np.cumsum(self.dt[::-1])[::-1] - self.dt
        mult = np.exp(2 * remaining[:, None] * s.move)
        half = s.step[edges]
        transfer = np.stack([-half, half - 1, np.ones_like(half)], axis=1) * mult[:, None, :]
        self.matrix = transfer[:, :, None, :] * s.weights[None, None, :, :]
        self.initial = s.start * np.exp(2 * self.dt.sum() * s.move)
        self.kick = s.kick * np.exp(2 * self.dt[self.split :].sum() * s.move)
        self.t0 = self.matrix[: self.split].reshape(-1, s.nm) if s.nm else None
        self.t1 = self.matrix[self.split :].reshape(-1, s.nm) if s.nm else None

    def dynamics(self, xyz, hold):
        """Return z, dz/dXYZ, dz/dhold, heat and dheat/dXYZ."""
        s = self.s
        r = np.vstack((xyz, np.zeros(3)))
        lo, hi = r[s.left], r[s.right]
        v = self.vec + np.stack([lo, 0.5 * (lo + hi), hi], axis=1)[:, :, None, :]
        lengths = np.sqrt(dot(v, v))
        unit = v / lengths[..., None]
        i = self.prev
        delta = np.diff(lengths, axis=1)
        heat = np.einsum("esl,esl,e->l", delta, delta, 1.0 / self.dt)
        deriv = delta * (2 / self.dt)[:, None, None]
        grad_mid = 0.5 * (deriv[:, 0] - deriv[:, 1])[..., None] * unit[:, 1]
        left = grad_mid - deriv[:, 0, :, None] * unit[:, 0]
        right = grad_mid + deriv[:, 1, :, None] * unit[:, 2]
        dh = (right[i] + left[i + 1]).transpose(1, 0, 2)
        if not s.nm:
            return (
                np.zeros(0, complex),
                np.zeros((0, s.n, 3), complex),
                np.zeros((0, 2), complex),
                heat,
                dh,
            )
        f, g = np.exp(hold[0] * s.r), np.exp(hold[1] * s.t)
        first = self.initial + lengths[: self.split].ravel() @ self.t0
        second = lengths[self.split :].ravel() @ self.t1
        carry = (first * f + self.kick) * g
        z = carry + second
        dtime = np.stack([first * f * g * s.r, carry * s.t], axis=1)
        grad = np.einsum("eslm,eslk->esmk", self.matrix, unit)
        grad[: self.split] *= (f * g)[None, None, :, None]
        dz = (grad[i, 2] + grad[i + 1, 0] + 0.5 * (grad[i, 1] + grad[i + 1, 1])).transpose(1, 0, 2)
        return z, dz, dtime, heat, dh


def commands(s, grad):
    return np.einsum("ijk,jlk->ijl", grad, s.axis).reshape(len(grad), s.n * 2)


def translation(s, trims):
    return np.einsum("ij,ijk->ik", trims.reshape(-1, 2), s.axis)
