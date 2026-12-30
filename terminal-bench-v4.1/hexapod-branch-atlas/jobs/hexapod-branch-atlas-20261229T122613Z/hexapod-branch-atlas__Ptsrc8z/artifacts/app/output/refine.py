"""Local constrained optimization in command and timer coordinates."""

import numpy as np
from scipy.optimize import minimize

from motion import Cuts, Motion, close_points, commands, translation, violations


class Local:
    def __init__(self, s, ports, times):
        self.s = s
        self.ports = ports
        self.times = np.clip(times, *s.windows)
        self.edges = s.route(ports)
        self.motion = Motion(s, self.edges)
        self.points = close_points(s, self.edges, max(0.4, min(2.5, np.sqrt(s.strain) + 0.02)))
        zero = np.zeros((s.n, 3))
        _, dz, dt, _, dh = self.motion.dynamics(zero, self.times)
        self.speed = np.maximum(0.1, np.linalg.norm(dt, axis=0) / np.sqrt(max(1, s.nm) * 3))
        self.scaled = np.maximum(np.linalg.norm(commands(s, dz), axis=1), 0.3)
        self.hscale = np.maximum(1.0, np.linalg.norm(commands(s, dh), axis=1))
        self.heat = np.tile(s.heat, s.nw)
        self.bounds = [(-6.0, 6.0)] * (s.n * 2) + list(
            zip(*((s.windows - self.times) * self.speed))
        )
        self.cache = None

    def objective(self, x):
        g = self.s.metric @ x[:-2]
        return 0.5 * x[:-2] @ g, np.r_[g, 0.0, 0.0]

    def decode(self, x):
        return x[:-2], np.clip(self.times + x[-2:] / self.speed, *self.s.windows)

    def constraints(self, x):
        if self.cache is not None and np.array_equal(x, self.cache[0]):
            return self.cache[1:]
        s = self.s
        tr, times = self.decode(x)
        xyz = translation(s, tr)
        z, dz, dt, h, dh = self.motion.dynamics(xyz, times)
        geo, dgeo = self.cuts.evaluate(xyz)
        # A regular polygon inscribed in each residual disk. Each row is
        # a smooth scalar function, even at exact cancellation.
        gz = np.hstack((commands(s, dz), dt / self.speed)) / self.scaled[:, None]
        if self.use_disk:
            # On a close retry use the full circular region.
            radius = np.sqrt(abs(z) ** 2 + 1.0e-22)
            vib = (s.limits + 2.0e-8 - radius) / self.scaled
            dv = -(gz * (z.conj() / radius)[:, None]).real
        else:
            vib = (self.goal[:, None] - (z[:, None] * self.dirs).real) / self.scaled[:, None]
            dv = (
                gz.imag[:, None, :] * self.dirs.imag[:, None]
                - gz.real[:, None, :] * self.dirs.real[:, None]
            )
        heat = (self.heat - h - self.hpad) / self.hscale
        values = np.concatenate([geo - self.pad, heat, vib.ravel()])
        der = np.empty((len(values), len(x)))
        split = len(geo) + len(h)
        der[: len(geo), :-2] = commands(s, dgeo)
        der[len(geo) : split, :-2] = -commands(s, dh) / self.hscale[:, None]
        der[:split, -2:] = 0.0
        der[split:] = dv.reshape(-1, len(x))
        self.cache = x.copy(), values, der
        return values, der

    def inspect(self, x):
        s = self.s
        tr, times = self.decode(x)
        xyz = translation(s, tr)
        z, _, _, h, _ = self.motion.dynamics(xyz, times)
        cost = tr @ s.metric @ tr
        phys = violations(s, self.edges, xyz, -0.8e-6)
        return cost, abs(z), h, phys

    def solve(self, x0=None, effort=0):
        s = self.s
        x = np.zeros(2 * s.n + 2) if x0 is None else x0.copy()
        self.use_disk = effort == 2
        sides = 12 if not effort else 24
        self.dirs = np.exp(2j * np.pi * np.arange(sides) / sides)
        self.goal = (s.limits + 1.0e-9) * np.cos(np.pi / sides) * (0.99 if not effort else 0.9997)
        self.pad = (2.0e-4, 1.0e-6, -0.3e-6)[effort]
        self.hpad = (0.005, 0.0001, 0.0)[effort]
        # Add a constraint at every newly discovered violation, and solve
        # again. Only the continuous checks can terminate this loop early
        # with an accepted plan.
        for _ in range(7):
            self.cuts = Cuts(s, self.edges, self.points)
            self.cache = None
            res = minimize(
                self.objective,
                x,
                jac=True,
                method="SLSQP",
                bounds=self.bounds,
                constraints={
                    "type": "ineq",
                    "fun": lambda x: self.constraints(x)[0],
                    "jac": lambda x: self.constraints(x)[1],
                },
                options={"ftol": 2.0e-10, "maxiter": (28, 55, 85)[effort]},
            )
            x = res.x
            tr, times = self.decode(x)
            cost = tr @ s.metric @ tr
            if not np.all(np.isfinite(x)) or cost > s.strain + 9e-8:
                return x, False
            xyz = translation(s, tr)
            z, _, _, h, _ = self.motion.dynamics(xyz, times)
            if np.any(abs(z) > s.limits + 7.0e-8) or np.max(h - self.heat) > 8.0e-6:
                return x, False
            extra = violations(s, self.edges, xyz, -0.7e-6)
            if not extra:
                return x, True
            self.points.extend(extra)
        return x, False

    def plan(self, x):
        tr, times = self.decode(x)
        tr = tr.reshape(-1, 2).clip(-6.0, 6.0)
        return {
            "ports": [list(map(int, b)) for b in self.ports],
            "trim": [tr[: self.s.n0].tolist(), tr[self.s.n0 :].tolist()],
            "hold": times.tolist(),
        }
