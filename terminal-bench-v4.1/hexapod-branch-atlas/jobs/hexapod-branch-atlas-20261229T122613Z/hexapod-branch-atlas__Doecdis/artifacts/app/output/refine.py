"""Local continuous solve and validation for a fixed path and timer basin."""

import numpy as np
from scipy.optimize import minimize

from model import dot, sweep


class Trajectory:
    def __init__(self, stage, edges):
        self.s = s = stage
        self.edges = e = np.asarray(edges)
        self.n = n = 2 * s.n
        self.raw = s.sample[e]
        self.src, self.dst = s.src[e], s.dst[e]
        self.h = s.h[e]
        self.timeco = (2 / self.h).repeat(2)
        # Jacobian from trims to translations at all clock samples.
        self.axes = np.zeros((s.n + 1, 3, n))
        for i in range(s.n):
            self.axes[i, :, 2 * i : 2 * i + 2] = s.axis[i].T
        self.Jx = np.stack(
            (
                self.axes[self.src],
                0.5 * (self.axes[self.src] + self.axes[self.dst]),
                self.axes[self.dst],
            ),
            axis=1,
        )
        cut = self.cut = 2 * (s.split + 1)
        self.coeffs = []
        self.decs = []
        self.timers = self.h.repeat(2) * 0.5
        for times in [self.timers[:cut], self.timers[cut:]]:
            remaining = np.cumsum(times[::-1])[::-1] - times
            self.decs.append(np.exp(times.sum() * s.move))
            f = np.exp(s.move[:, None] * remaining)
            self.coeffs.append(f[:, :, None] * s.weights[:, None, :])
        self.initial = s.start * self.decs[0]
        self.set_cuts([])

    def set_cuts(self, cuts):
        self.cuts = cuts
        if not cuts:
            return
        i, k, kind, u = np.array(cuts).T
        i, k, kind = i.astype(int), k.astype(int), kind.astype(int)
        self.kind = kind
        e = self.edges[i]
        s = self.s
        b = u[:, None] ** np.arange(4)
        self.D = np.einsum("ij,ijx->ix", b, s.coef[e, k]) / dot(b[:, :3], s.g[e])[:, None]
        self.probe = s.probe[e, k] + u[:, None] * s.velocity[e]
        self.map = (
            self.axes[self.src[i]] * (1 - u[:, None, None])
            + self.axes[self.dst[i]] * u[:, None, None]
        )
        self.target = np.choose(kind, (s.stroke[k % 6, 0], s.stroke[k % 6, 1], s.rad[e]))

    def geometry(self, x):
        d = self.D + self.map @ x
        a = (dot(self.probe, d) / dot(d, d)).clip(0, 1)
        r = self.probe - d * a[:, None]
        L = np.sqrt(dot(d, d))
        C = np.sqrt(np.maximum(1e-20, dot(r, r)))
        slack = np.choose(self.kind, (L - self.target, self.target - L, C - self.target))
        grad = np.where(
            (self.kind == 2)[:, None],
            (-a / C)[:, None] * r,
            np.where(self.kind[:, None] == 0, 1, -1) * d / L[:, None],
        )
        return slack, np.einsum("ij,ijk->ik", grad, self.map)

    def states(self, x):
        s = self.s
        d = self.raw + (self.Jx @ x)[:, :, None, :]
        L = np.sqrt(dot(d, d))
        jac = np.einsum("ijkl,ijlm->ijkm", d / L[..., None], self.Jx)
        delta = np.diff(L, axis=1).reshape(-1, s.nlegs)
        ddelta = np.diff(jac, axis=1).reshape(-1, s.nlegs, self.n)
        heat = self.timeco @ (delta * delta)
        dh = np.einsum("ij,ijk->jk", 2 * self.timeco[:, None] * delta, ddelta)
        push = delta.reshape(-1, s.nw, 6).transpose(1, 0, 2)[s.world]
        der = ddelta.reshape(-1, s.nw, 6, self.n).transpose(1, 0, 2, 3)[s.world]
        out = []
        for coeff, col in zip(self.coeffs, (slice(None, self.cut), slice(self.cut, None))):
            out.append(
                (
                    np.einsum("ijk,ijk->i", coeff, push[:, col]),
                    np.einsum("ijk,ijkl->il", coeff, der[:, col]),
                )
            )
        a, da = out[0]
        b, db = out[1]
        return (a + self.initial, da, b, db), heat, dh

    def response(self, ab, hold):
        a, da, b, db = ab
        s = self.s
        e0, e1 = np.exp(s.r * hold).T
        f = e1 * self.decs[1]
        x = f * e0 * a
        y = x + f * s.kick
        z = y + b
        j = np.column_stack(((f * e0)[:, None] * da + db, x * s.r[:, 0], y * s.r[:, 1]))
        return z, j

    def evaluate(self, v):
        ab, h, dh = self.states(v[:-2])
        z, j = self.response(ab, v[-2:])
        hslack = np.tile(self.s.heat, self.s.nw) - h
        return z, j, hslack, -dh

    def assess(self, v):
        s = self.s
        x = v[:-2]
        z, _, h, _ = self.evaluate(v)
        strain = x @ s.penalty @ x
        return strain, abs(z), h

    def run(self, initial, exact=True, maxiter=60, guard=1.2e-5):
        s = self.s
        n = self.n
        # Keep the columns of the response derivative comparable in size.
        _z, j, h, dh = self.evaluate(initial)
        # Whiten the two time derivatives jointly. One combination of
        # holds may control a fast phase, the other only weak damping.
        origin = initial[-2:]
        a = np.vstack((j[:, -2:].real, j[:, -2:].imag))
        _, sing, vh = np.linalg.svd(a, full_matrices=False)
        if s.m:
            transform = vh.T * (np.sqrt(s.m) / np.maximum(0.05, sing))
        else:
            transform = np.eye(2)
        tnorm = np.sqrt(dot(transform, transform))

        def physical(u):
            v = u.copy()
            v[-2:] = origin + transform @ u[-2:]
            return v

        hscale = 1 / np.maximum(1.0, np.linalg.norm(dh, axis=1))
        heatmask = (h * hscale < s.radius * 1.35 + 0.5) | (not exact)
        hscale = hscale[heatmask]
        self.cache = None
        eq = (s.limit < 0.001) & exact
        if 2 * eq.sum() > n + 2:
            eq[:] = False
        # For modes with finite tolerances use disks. Smoothing the norm
        # keeps the gradient bounded as we approach the center.
        lim = s.limit[~eq]
        eps = lim * 0.25
        target = np.hypot(lim * (0.99997 if guard > 0 else 0.999999) + 2e-8, eps)

        def eval_all(u):
            if self.cache is not None and np.array_equal(self.cache[0], u):
                return self.cache
            x = u[:n]
            v = physical(u)
            z, j, h, dh = self.evaluate(v)
            j[:, -2:] = j[:, -2:] @ transform
            e = np.r_[z.real[eq], z.imag[eq]]
            de = np.concatenate((j.real[eq], j.imag[eq]))
            mod = np.sqrt(abs(z[~eq]) ** 2 + eps**2 + 1e-30)
            di = -np.real((z[~eq].conj() / mod)[:, None] * j[~eq])
            vals = [(h[heatmask] - (0.0002 if guard > 0 else -3.0e-6)) * hscale]
            grads = [dh[heatmask] * hscale[:, None]]
            if self.cuts:
                q, dq = self.geometry(x)
                vals.append(q - guard)
                grads.append(dq)
            td = v[-2:]
            timelimits = [(td - s.windows[:, 0]) / tnorm, (s.windows[:, 1] - td) / tnorm]
            y = np.concatenate([target - mod] + vals + timelimits)
            dy = np.zeros((len(y), n + 2))
            dy[: len(mod)] = di
            dy[len(mod) : -4, :n] = np.concatenate(grads)
            dy[-4:-2, -2:] = transform / tnorm[:, None]
            dy[-2:, -2:] = -dy[-4:-2, -2:]
            self.cache = u.copy(), e, de, y, dy
            return self.cache

        bounds = [(-6.0, 6.0)] * n + [(None, None)] * 2
        con = [{"type": "ineq", "fun": lambda u: eval_all(u)[3], "jac": lambda u: eval_all(u)[4]}]
        if eq.any():
            con.append(
                {"type": "eq", "fun": lambda u: eval_all(u)[1], "jac": lambda u: eval_all(u)[2]}
            )

        def cost(u):
            g = s.penalty @ u[:n]
            return 0.5 * u[:n] @ g, np.r_[g, 0.0, 0.0]

        res = minimize(
            cost,
            np.r_[initial[:n], 0.0, 0.0],
            jac=True,
            method="SLSQP",
            constraints=con,
            bounds=bounds,
            options={"maxiter": maxiter, "ftol": 2e-10, "disp": False},
        )
        return physical(res.x)

    def solve(self, hold, exact=True, maxiter=60, guard=1.2e-5, x0=None):
        s = self.s
        v = np.r_[np.zeros(self.n) if x0 is None else x0, np.clip(hold, *s.windows.T)]
        self.set_cuts(sweep(s, self.edges, None, min(0.9, max(s.sigma * 4, 0.34))))
        for it in range(5):
            v = self.run(v, exact, maxiter, guard)
            v[:-2] = np.clip(v[:-2], -6, 6)
            v[-2:] = np.clip(v[-2:], *s.windows.T)
            if not np.isfinite(v).all():
                return None, False
            cost, z, h = self.assess(v)
            if cost > s.r2 + 8e-8 or (z > s.limit + 8e-8).any() or h.min() < -9e-6:
                break
            add = sweep(s, self.edges, v[:-2], -4e-7)
            if not add:
                return v, True
            self.set_cuts(self.cuts + add)
        return v, False
