"""Geometry and clocked responses of the two sweeps."""

import itertools
import re

import numpy as np


def joints():
    with open("/app/merlin.step") as step:
        entities = dict(re.findall(r"^#(\d+)=(.*);", step.read(), re.MULTILINE))
    locations = {}
    for line in entities.values():
        match = re.match(r"MANIFOLD_SOLID_BREP\('Ball([AB]\d)'", line)
        if not match:
            continue
        # solid -> shell -> face -> sphere -> placement -> point
        while not line.startswith("CARTESIAN_POINT"):
            refs = re.findall(r"#(\d+)", line)
            line = entities[refs[-1 if line.startswith("ADVANCED_FACE") else 0]]
        locations[match[1]] = np.fromstring(line.split("(")[2].split(")")[0], sep=",")
    return np.array([[locations[label + str(i)] for i in range(6)] for label in "AB"])


def dot(a, b):
    return np.einsum("...i,...i->...", a, b)


def cluster(station):
    """Make a representative pose for each set of closely spaced ports."""
    ports = np.array(station["ports"], dtype=float)
    sets = []
    for i, pt in enumerate(ports):
        for grp in sets:
            delta = ports[grp[0]] - pt
            if (
                np.linalg.norm(delta[:3]) < 2.3
                and np.linalg.norm(delta[3:7]) < 0.003
                and abs(delta[7]) < 0.0004
            ):
                grp.append(i)
                break
        else:
            sets.append([i])
    return sets, np.array([ports[g].mean(0) for g in sets])


class Stage:
    def __init__(self, data):
        self.data = data
        self.banks = data["banks"]
        self.n0, self.n1 = map(len, self.banks)
        self.n = self.n0 + self.n1
        self.ns = self.n + 2
        self.windows = np.array(data["windows"], float).T.copy()
        self.strain = float(data["strain"])
        self.smooth = data["smooth"]
        self.sigma = np.sqrt(max(self.strain, 1e-8) / (max(self.n, 1) * 2 * (1 + 2 * self.smooth)))
        self.stroke = np.array(data["stroke"], float)
        self.heat = np.array(data["heat"], float)
        self.axis = np.array([st["axis"] for bank in self.banks for st in bank]).reshape(-1, 2, 3)
        worlds = data["worlds"]
        self.nw = len(worlds)
        A, B = joints()
        self.A = (A + np.array([w["bed"] for w in worlds])).reshape(-1, 3)
        self.B = (B - [0, 0, 210] + np.array([w["crown"] for w in worlds])).reshape(-1, 3)
        modes = [(i, m) for i, world in enumerate(worlds) for m in world["modes"]]
        self.nm = len(modes)
        self.weights = np.zeros((self.nw * 6, self.nm))
        self.start, self.move, self.kick, self.r, self.t = np.empty((5, self.nm), complex)
        self.limits = np.empty(self.nm)

        def rate(pair):
            return complex(-pair[0], pair[1])

        for j, (i, m) in enumerate(modes):
            self.weights[6 * i : 6 * i + 6, j] = m["weights"]
            self.start[j] = complex(*m["start"])
            self.move[j] = rate(m["move"])
            self.kick[j] = complex(*m["kick"])
            self.r[j], self.t[j] = map(rate, m["hold"])
            self.limits[j] = m["limit"]

        self.groups = []
        self.edges = [[], []]  # first all individual port edges, then the cluster centres
        home = np.array([data["home"]], float)
        endpoints, guards = [], []
        left, right = [], []
        for ib, bank in enumerate(self.banks):
            groups, centres = zip(*(cluster(st) for st in bank)) if bank else ([], [])
            self.groups.append(groups)
            start = 0 if ib == 0 else self.n0
            ids = [self.n, *range(start, start + len(bank)), self.n]
            left.extend(ids[:-1])
            right.extend(ids[1:])
            individual = [np.array(st["ports"], float) for st in bank]
            for k, stops in enumerate((individual, centres)):
                if k and all(len(g) == len(a) for g, a in zip(groups, individual)):
                    self.edges[k].append(self.edges[0][ib])
                    continue
                p = [home, *stops, home]
                edges = []
                for j, (a, b) in enumerate(itertools.pairwise(p)):
                    size = len(a) * len(b)
                    edges.append(
                        np.arange(len(endpoints), len(endpoints) + size).reshape(len(a), len(b))
                    )
                    endpoints.extend((x, y) for x in a for y in b)
                    guards.extend([data["guards"][ib][j]] * size)
                self.edges[k].append(edges)
        self.left = np.array(left)
        self.right = np.array(right)
        # Trim metric including both home returns.
        diff = (np.eye(self.n + 1)[self.right] - np.eye(self.n + 1)[self.left])[:, :-1]
        self.metric = np.kron(np.eye(self.n) + self.smooth * diff.T @ diff, np.eye(2))
        self.unscale = np.linalg.inv(np.linalg.cholesky(self.metric).T)
        self.guards = np.array(guards, float)
        p, q = np.array(endpoints).transpose(1, 0, 2)
        self.dt = (p[:, 7] + q[:, 7]) * 0.25
        self._polynomials(p, q)
        self.vec = np.stack([self.vectors(u) for u in (0, 0.5, 1)], axis=1)
        self.lengths = np.sqrt(dot(self.vec, self.vec))
        self.delta = np.diff(self.lengths, axis=1)
        self.energy = np.sum(self.delta**2, axis=1) / self.dt[:, None]
        self.step = np.exp(self.dt[:, None] * self.move)
        kicks = self.delta @ self.weights
        self.source = self.step * kicks[:, 0] + kicks[:, 1]
        self.mult = self.step**2
        self._overview()

    def _polynomials(self, p, q):
        # The normalized quaternion interpolation gives C-A = N(u)/D(u).
        # D is positive on [0,1]. N is cubic and D is quadratic.
        a, b = p[:, 3:7], q[:, 3:7]
        a = a / np.linalg.norm(a, axis=1)[:, None]
        da = b / np.linalg.norm(b, axis=1)[:, None] - a
        v, w = a[:, None, :3], a[:, None, 3:]
        dv, dw = da[:, None, :3], da[:, None, 3:]
        x = p[:, None, :3] + self.B - self.A
        dx = (q[:, :3] - p[:, :3])[:, None, :]
        y = np.cross(v, self.B) + w * self.B
        dy = np.cross(dv, self.B) + dw * self.B
        d = dot(a, a)[:, None, None]
        e = 2 * dot(a, da)[:, None, None]
        f = dot(da, da)[:, None, None]
        self.D = np.stack([d, e, f])[:, :, 0, 0]
        self.N = np.stack(
            [
                d * x + 2 * np.cross(v, y),
                e * x + d * dx + 2 * (np.cross(v, dy) + np.cross(dv, y)),
                f * x + e * dx + 2 * np.cross(dv, dy),
                np.broadcast_to(f * dx, x.shape),
            ]
        )
        self.P = np.stack(
            [
                self.guards[:, None, :3] - self.A,
                np.broadcast_to((self.guards[:, 3:6] - self.guards[:, :3])[:, None, :], x.shape),
            ]
        )
        self.radius = self.guards[:, 6] + 8.0

    def vectors(self, u):
        a, b, c, d = self.N
        p, q, r = self.D[:, :, None, None]
        return (a + u * (b + u * (c + u * d))) / (p + u * (q + u * r))

    def _overview(self):
        # Sample each possible edge, then polish the minima of squared
        # distance. These values guide route selection only.
        n = 32
        lens, dist = [], []
        for u in np.linspace(0.0, 1.0, n + 1):
            v = self.vectors(u)
            l2 = dot(v, v)
            p = self.P[0] + u * self.P[1]
            sep = p - v * (dot(v, p) / l2).clip(0.0, 1.0)[..., None]
            lens.append(l2)
            dist.append(dot(sep, sep))
        lens, dist = np.array(lens), np.array(dist)

        def vertex(vals):
            j = vals.argmin(0)
            a, b = np.indices(j.shape)
            k = j.clip(1, n - 1)
            m, z, p = vals[k - 1, a, b], vals[k, a, b], vals[k + 1, a, b]
            h = m + p - 2 * z
            u = k + np.clip(0.5 * (m - p) / np.maximum(1e-12, h), -1, 1)
            return np.where(h > 0, u, j) / n

        def lengths_at(u):
            a, b, c, d = self.N
            p, q, r = self.D[:, :, None, None]
            t = u[..., None]
            v = (a + t * (b + t * (c + t * d))) / (p + t * (q + t * r))
            return np.sqrt(dot(v, v))

        self.low_u, self.high_u = vertex(lens), vertex(-lens)
        low = np.minimum(lengths_at(self.low_u), np.sqrt(lens.min(0)))
        high = np.maximum(lengths_at(self.high_u), np.sqrt(lens.max(0)))
        self.slack = np.hstack(
            [
                low.reshape(-1, self.nw, 6).min(1) - self.stroke[:, 0],
                self.stroke[:, 1] - high.reshape(-1, self.nw, 6).max(1),
            ]
        )
        self.clear_u = vertex(dist)
        edge, leg = np.indices(low.shape)
        v, p = self.at(edge, leg, self.clear_u)
        coef = (dot(p, v) / dot(v, v)).clip(0.0, 1.0)
        sep = p - v * coef[..., None]
        self.clear = np.sqrt(dot(sep, sep)) - self.radius[:, None]
        self.clearance = self.clear.min(axis=1)
        self.projection = coef

    def at(self, e, l, u):
        a, b, c, d = self.N[:, e, l]
        p, q, r = self.D[:, e, None]
        t = u[..., None]
        return (a + t * (b + t * (c + t * d))) / (p + t * (q + t * r)), self.P[
            0, e, l
        ] + t * self.P[1, e, l]

    def route(self, ports, grouped=False):
        edges = []
        for seq, bank in zip(ports, self.edges[int(grouped)]):
            idx = [0, *seq, 0]
            edges.extend(e[i, j] for e, i, j in zip(bank, idx, idx[1:]))
        return np.array(edges)

    def set_options(self, ports):
        return [g[j] for b, seq in zip(self.groups, ports) for g, j in zip(b, seq)]

    def response(self, edges, ib):
        """Sum the clocked response for a batch of paths in one bank."""
        z = self.start if not ib else np.zeros(self.nm, complex)
        for e in edges.T:
            z = z * self.mult[e] + self.source[e]
        if not ib:
            return z
        return z, np.exp(self.dt[edges].sum(1)[:, None] * (2 * self.move))
