"""Kinematics, polynomial sweep checks, and untrimmed transition tables."""

import itertools
import math
import re

import numpy as np


def dot(x, y):
    return np.einsum("...j,...j->...", x, y)


def joints():
    # Follow the reference chain from each named BREP through shell, face,
    # sphere and placement. Only the placement's first reference is a point.
    with open("/app/merlin.step") as f:
        records = dict(line.rstrip().split("=", 1) for line in f if line.startswith("#"))
    centers = {}
    for item in records.values():
        if not item.startswith("MANIFOLD_SOLID_BREP('Ball"):
            continue
        name = item.split("'")[1]
        while not item.startswith("CARTESIAN_POINT"):
            refs = re.findall(r"#\d+", item)
            item = records[refs[1 if item.startswith("ADVANCED_FACE") else 0]]
        centers[name] = np.fromstring(item.split("(")[2].split(")")[0], sep=",")
    return np.array([[centers["Ball" + c + str(i)] for i in range(6)] for c in "AB"])


def rate(pair):
    return complex(-pair[0], pair[1])


def rotate_term(q, b):
    v, w = q[:, None, :3], q[:, None, 3:4]
    return 2 * np.cross(v, np.cross(v, b) + w * b)


class Stage:
    def __init__(self, order):
        self.p = order
        self.banks = order["banks"]
        self.split = len(self.banks[0])
        self.n = self.split + len(self.banks[1])
        self.r2 = order["strain"]
        self.radius = math.sqrt(self.r2)
        self.smooth = order["smooth"]
        self.sigma = self.radius / math.sqrt(2 * self.n * (1 + 2 * self.smooth))
        self.windows = np.array(order["windows"], float)
        self.heat = np.array(order["heat"], float)
        self.stroke = np.array(order["stroke"], float)
        A, B = joints()
        worlds = order["worlds"]
        self.nw = len(worlds)
        self.nlegs = 6 * self.nw
        self.bed = (A + np.array([w["bed"] for w in worlds])).reshape(-1, 3)
        self.crown = (B - [0, 0, 210] + np.array([w["crown"] for w in worlds])).reshape(-1, 3)

        modes = [m for w in worlds for m in w["modes"]]
        self.m = len(modes)
        self.world = np.array([i for i, w in enumerate(worlds) for m in w["modes"]], int)
        self.weights = np.array([m["weights"] for m in modes]).reshape(-1, 6)
        self.start = np.array([complex(*m["start"]) for m in modes], complex)
        self.move = np.array([rate(m["move"]) for m in modes], complex)
        self.kick = np.array([complex(*m["kick"]) for m in modes], complex)
        self.r = np.array([[rate(a) for a in m["hold"]] for m in modes], complex).reshape(-1, 2)
        self.limit = np.array([m["limit"] for m in modes])
        self.axis = np.array([s["axis"] for bank in self.banks for s in bank] + [[[0.0] * 3] * 2])
        self.penalty = np.eye(self.n) * (1 + 2 * self.smooth)
        for i in range(1, self.n):
            if i != self.split:
                self.penalty[i - 1, i] = self.penalty[i, i - 1] = -self.smooth
        self.penalty = np.kron(self.penalty, np.eye(2))
        self.invpen = np.linalg.inv(self.penalty)
        self.basis = np.linalg.cholesky(self.invpen)
        self.period = np.zeros(2)
        self.make_edges()
        self.tabulate()

    def make_edges(self):
        ps, qs, guard, ids, src, dst, port = [], [], [], [[], []], [], [], []
        for b, bank in enumerate(self.banks):
            home = np.array([self.p["home"]], float)
            poses = [home] + [np.array(s["ports"], float) for s in bank] + [home]
            first = b * self.split
            stops = [self.n] + list(range(first, first + len(bank))) + [self.n]
            for j, (p, q) in enumerate(itertools.pairwise(poses)):
                n = len(p) * len(q)
                ids[b].append(np.arange(len(ps), len(ps) + n).reshape(len(p), len(q)))
                ps.extend(p.repeat(len(q), axis=0))
                qs.extend(np.tile(q, (len(p), 1)))
                guard.extend([self.p["guards"][b][j]] * n)
                src.extend([stops[j]] * n)
                dst.extend([stops[j + 1]] * n)
                port.extend(list(range(len(q))) * len(p))
        ps, qs, g = map(np.array, (ps, qs, guard))
        self.ids = ids
        self.src, self.dst, self.port = map(np.array, (src, dst, port))
        self.h = 0.5 * (ps[:, 7] + qs[:, 7])
        self.probe = g[:, None, :3] - self.bed
        self.velocity = g[:, 3:6] - g[:, :3]
        self.rad = 8 + g[:, 6]
        p, q = ps[:, 3:7], qs[:, 3:7]
        p /= np.linalg.norm(p, axis=1)[:, None]
        q /= np.linalg.norm(q, axis=1)[:, None]
        # D = C-A is a cubic vector polynomial divided by the positive
        # squared norm of the interpolated quaternion (degree two).
        dq = q - p
        c = dot(dq, dq)
        self.g = np.stack((np.ones_like(c), -c, c), axis=1)
        t0 = ps[:, None, :3] + (self.crown - self.bed)
        t1 = (qs[:, :3] - ps[:, :3])[:, None, :]
        w0 = rotate_term(p, self.crown)
        w2 = rotate_term(dq, self.crown)
        w1 = rotate_term(q, self.crown) - w0 - w2
        c = c[:, None, None]
        self.coef = np.stack(
            (t0 + w0, t1 - c * t0 + w1, c * (t0 - t1) + w2, np.broadcast_to(c * t1, t0.shape)),
            axis=2,
        )

    def grid(self, u):
        u = np.asarray(u)
        basis = u[:, None] ** np.arange(4)
        a = np.einsum("uj,ekjx->eukx", basis, self.coef)
        return a / (self.g @ basis[:, :3].T)[:, :, None, None]

    def tabulate(self):
        # Cheap estimates for ranking, including an interpolation at the
        # closest approach. Final validation uses polynomials, below.
        n = 32
        u = np.linspace(0, 1, n + 1)
        D = self.grid(u)
        self.sample = D[:, :: n // 2].copy()
        ll = dot(D, D)
        L = np.sqrt(ll)
        lo = L.min(axis=(1,)).reshape(len(D), -1, 6).min(axis=1) - self.stroke[:, 0]
        hi = self.stroke[:, 1] - L.max(axis=1).reshape(len(D), -1, 6).max(axis=1)
        self.slack = np.hstack((lo, hi))
        Q = self.probe[:, None] + u[None, :, None, None] * self.velocity[:, None, None, :]
        frac = (dot(Q, D) / ll).clip(0, 1)
        R = Q - frac[:, :, :, None] * D
        dd = dot(R, R)
        row = np.arange(len(D))
        j, k = np.divmod(dd.reshape(len(D), -1).argmin(axis=1), self.nlegs)
        v = dd[row, j, k]
        l = dd[row, np.maximum(j - 1, 0), k]
        r = dd[row, np.minimum(j + 1, n), k]
        off = np.where(
            (j > 0) & (j < n), ((l - r) * 0.5 / np.maximum(1e-14, l + r - 2 * v)).clip(-0.5, 0.5), 0
        )
        self.gap = np.sqrt(np.maximum(v + 0.25 * (r - l) * off, 0)) - self.rad
        umin = (j + off) / n
        pr = R[row, j, k] * (frac[row, j, k] / np.sqrt(np.maximum(v, 1e-12)))[:, None]
        grad0 = dot(self.axis[self.src], pr[:, None, :]) * (1 - umin[:, None])
        grad1 = dot(self.axis[self.dst], pr[:, None, :]) * umin[:, None]
        self.gscale = np.sqrt(dot(grad0, grad0) + dot(grad1, grad1))
        self.ggrad = -np.column_stack((grad0, grad1))
        # Gradients of the worst lower and upper stroke margins on the
        # untrimmed path. Used for a first-order estimate only.
        all_lengths = L.reshape(len(D), -1, 6)
        idx = np.hstack((all_lengths.argmin(axis=1), all_lengths.argmax(axis=1)))
        ell = np.arange(12) % 6
        ii = row[:, None]
        u = (idx // self.nw) / n
        unit = D[ii, idx // self.nw, (idx % self.nw) * 6 + ell] / all_lengths[ii, idx, ell, None]
        unit[:, 6:] *= -1
        self.sgrad = np.concatenate(
            (
                dot(self.axis[self.src, None], unit[:, :, None, :]) * (1 - u[..., None]),
                dot(self.axis[self.dst, None], unit[:, :, None, :]) * u[..., None],
            ),
            axis=2,
        )
        delta = np.diff(L[:, :: n // 2], axis=1).reshape(len(D), 2, self.nw, 6)
        self.energy = (delta**2).sum(axis=1) * (2 / self.h)[:, None, None]
        e = np.exp(0.5 * self.h[:, None] * self.move)
        pushes = dot(self.weights, delta[:, :, self.world, :])
        self.factor = e * e
        self.input = pushes[:, 0] * e + pushes[:, 1]

    def edges(self, ports):
        return np.array(
            [
                table[i, j]
                for b, seq in enumerate(ports)
                for table, i, j in zip(self.ids[b], [0] + list(seq), list(seq) + [0])
            ]
        )

    def plan(self, edges, x, hold):
        p = self.port[edges].tolist()
        a = np.asarray(x).reshape(-1, 2).clip(-6, 6).tolist()
        b = self.split
        return {
            "ports": [p[:b], p[b + 1 : -1]],
            "trim": [a[:b], a[b:]],
            "hold": np.clip(hold, *self.windows.T).tolist(),
        }

    def response(self, b, paths):
        # State at the fixture. Propagate backwards in bank 1 to obtain
        # the state which the two holds should supply to the second bank.
        if b == 0:
            z = self.start
            for ix in paths.T:
                z = z * self.factor[ix] + self.input[ix]
        else:
            z = 0
            for ix in paths.T[::-1]:
                z = (z - self.input[ix]) / self.factor[ix]
        return z


# Polynomial operations on batches with degree along the last axis.
def product(a, b):
    n, m = a.shape[-1], b.shape[-1]
    out = np.zeros(np.broadcast_shapes(a.shape[:-1], b.shape[:-1]) + (n + m - 1,))
    for i in range(n):
        out[..., i : i + m] += a[..., i, None] * b
    return out


def inner(p, q):
    return sum(product(p[..., j], q[..., j]) for j in range(3))


def pad(a, n):
    return np.pad(a, ((0, 0), (0, 0), (0, n - a.shape[2])))


BERN = {
    n: np.array(
        [
            [math.comb(i, j) / math.comb(n, j) if j <= i else 0.0 for i in range(n + 1)]
            for j in range(n + 1)
        ]
    )
    for n in range(1, 9)
}


def lower(a):
    return (a @ BERN[a.shape[-1] - 1]).min(axis=-1)


def minima(a):
    # Include the endpoints and all interior stationary points.
    roots = np.polynomial.polynomial.polyroots(a[1:] * np.arange(1, len(a)))
    u = np.r_[
        0.0, 1.0, roots.real[(np.abs(roots.imag) < 1e-7) & (roots.real > 0) & (roots.real < 1)]
    ]
    return u, np.polynomial.polynomial.polyval(u, a)


def sweep(stage, edges, trims, margin):
    """Find threatened continuous constraints. Returns fixed-u cuts.

    Clear denominators first. Positive Bernstein coefficients certify
    most intervals outright. On the rest check the polynomial extrema.
    Both endpoint balls must always clear. A closest point on the line
    matters only between the caps, where projection is in [0,1].
    """
    d = stage.coef[edges].copy()
    g = stage.g[edges, None, :]
    if trims is not None:
        shifts = np.einsum("ij,ijk->ik", trims.reshape(-1, 2), stage.axis[:-1])
        shifts = np.vstack((shifts, np.zeros(3)))
        v = shifts[stage.src[edges]]
        dv = shifts[stage.dst[edges]] - v
        d[:, :, :3] += g[..., None] * v[:, None, None, :]
        d[:, :, 1:] += g[..., None] * dv[:, None, None, :]
    pp = inner(d, d)
    gg = pad(product(g, g), 7)
    low, high = np.tile(stage.stroke, (stage.nw, 1)).T
    checks = [
        pp - (low + margin)[None, :, None] ** 2 * gg,
        (high - margin)[None, :, None] ** 2 * gg - pp,
    ]
    q = np.stack(
        (stage.probe[edges], np.broadcast_to(stage.velocity[edges, None, :], d.shape[:2] + (3,))),
        axis=2,
    )
    bed = inner(q, q)
    bed[:, :, 0] -= (stage.rad[edges, None] + margin) ** 2
    qp = inner(q, d)
    qpg = product(qp, g)
    cap = product(bed, product(g, g)) - 2 * qpg + pp
    side = product(bed, pp) - product(qp, qp)
    checks.extend((bed, cap, side))
    cuts = []
    for kind, a in enumerate(checks):
        mask = lower(a) <= 0
        if kind == 4:
            mask &= (lower(-qp) < 0) & (lower(qpg - pp) < 0)
        for i, j in zip(*np.nonzero(mask)):
            u, f = minima(a[i, j])
            if kind == 4:
                # At an interior/cap transition a negative value is
                # already covered by the corresponding endpoint check.
                f[
                    (np.polynomial.polynomial.polyval(u, qp[i, j]) <= 0)
                    | (np.polynomial.polynomial.polyval(u, qpg[i, j] - pp[i, j]) >= 0)
                ] = np.inf
            idx = np.argmin(f)
            if f[idx] <= 0:
                cuts.append((int(i), int(j), min(kind, 2), float(u[idx])))
    return cuts
