"""Continuous trim, hold, and motion-extremum calculations."""

import numpy as np
from scipy.optimize import minimize

from merlin import dot


def poly_product(x, y):
    # Row-wise multiplication in the power basis, low powers first.
    out = np.zeros((len(x), x.shape[1] + y.shape[1] - 1))
    for i in range(x.shape[1]):
        out[:, i : i + y.shape[1]] += x[:, i, None] * y
    return out


def poly_dot(x, y):
    out = np.zeros((len(x), x.shape[1] + y.shape[1] - 1))
    for i in range(x.shape[1]):
        out[:, i : i + y.shape[1]] += dot(x[:, i : i + 1], y)
    return out


def dpoly(p):
    return np.arange(1, p.shape[1]) * p[:, 1:]


def stationary(f, g):
    return poly_product(dpoly(f), g) - poly_product(f, dpoly(g))


def roots(p):
    # Endpoints are handled separately. Scale before companion eigensolve.
    val = np.max(np.abs(p))
    if val == 0.0:
        return []
    p = p[: np.nonzero(abs(p) > val * 1e-14)[0][-1] + 1]
    if len(p) < 2:
        return []
    if abs(p[0]) > np.sum(np.abs(p[1:])):
        return []
    if len(p) == 2:
        r = -p[0] / p[1]
        return [r] if 0 < r < 1 else []
    z = np.roots(p[::-1])
    return z.real[(np.abs(z.imag) < 1e-6) & (z.real > 0) & (z.real < 1)].tolist()


def extrema(m, e, trim):
    """Return worst stroke and clearance margins and their abscissae.

    In each stroke the leg vector is a cubic N divided by a strictly
    positive quadratic D. Differentiate squared lengths, distances to
    each end cap, and squared distance to the infinite line separately.
    At a switch of the closest point, squared distance is C1, so its
    extrema are included in the union of the stationary points.
    """
    p, q = m.p[e], m.q[e]
    corr = np.vstack((np.einsum("ij,ijk->ik", trim, m.axis[:-1]), np.zeros(3)))
    x, y = p[:, :3] + corr[m.ij[e, 0]], q[:, :3] + corr[m.ij[e, 1]]
    i, j = np.indices((len(e), len(m.A))).reshape(2, -1)
    b = m.B[j]
    qp = p[i, 3:7]
    dq = q[i, 3:7] - qp
    D = np.column_stack([dot(qp, qp), 2 * dot(qp, dq), dot(dq, dq)])
    x0, dx = x[i] + b - m.A[j], y[i] - x[i]
    N = np.zeros((len(i), 4, 3))
    N[:, :3] = D[:, :, None] * x0[:, None]
    N[:, 1:] += D[:, :, None] * dx[:, None]
    vs = [qp[:, :3], dq[:, :3]]
    ws = [qp[:, 3:4], dq[:, 3:4]]
    for a in range(2):
        cross = 2 * np.cross(vs[a], b)
        for c in range(2):
            N[:, a + c] += np.cross(vs[c], cross) + ws[c] * cross
    g = m.g[e[i]]
    H = np.stack((g[:, :3] - m.A[j], g[:, 3:6] - g[:, :3]), axis=1)
    U = -N
    for a in range(2):
        U[:, a : a + 3] += D[:, :, None] * H[:, a : a + 1]
    nn, hn, hh = poly_dot(N, N), poly_dot(H, N), poly_dot(H, H)
    dd = poly_product(D, D)
    dl = stationary(nn, dd)
    dc0 = dpoly(hh)
    dc1 = stationary(poly_dot(U, U), dd)
    dcline = stationary(poly_product(hh, nn) - poly_product(hn, hn), nn)
    xx = []
    ii = []
    for k in range(len(i)):
        us = [0.0, 1.0]
        for d in (dl, dc0, dc1, dcline):
            us.extend(roots(d[k]))
        xx.extend(us)
        ii.extend([k] * len(us))
    ii = np.asarray(ii)
    u = np.asarray(xx)
    v = u[:, None]
    n = N[ii]
    lvec = (((n[:, 3] * v + n[:, 2]) * v + n[:, 1]) * v + n[:, 0]) / (
        (D[ii, 2:3] * v + D[ii, 1:2]) * v + D[ii, :1]
    )
    hvec = H[ii, 0] + v * H[ii, 1]
    l = np.linalg.norm(lvec, axis=1)
    offset = hvec - np.clip(dot(lvec, hvec) / (l * l), 0.0, 1.0)[:, None] * lvec
    c = np.linalg.norm(offset, axis=1) - m.r[e[i[ii]]]
    margins = np.column_stack((l - m.lmin[j[ii]], m.lmax[j[ii]] - l, c))
    return i[ii], j[ii], u, margins


class Route:
    def __init__(self, m, path):
        self.m = m
        self.e = path
        self.nv = nv = m.n * 2
        self.q = m.strain_matrix()
        self.ij = m.ij[path]
        self.axes = m.axis[self.ij]
        # Stencil for linearly interpolated translations during a stroke.
        self.basis = np.zeros((len(path), 2, nv + 2, 3))
        for k in range(2):
            slots = (2 * self.ij[:, k])[:, None] + np.arange(2)
            self.basis[np.arange(len(path))[:, None], k, slots] = self.axes[:, k]
        self.basis = self.basis[:, :, :nv, :]
        self.initial = m.vectors(path, np.array([0.0, 0.5, 1.0]))
        a, b = self.basis[:, 0], self.basis[:, 1]
        self.shift = np.stack((a, (a + b) * 0.5, b), axis=1)
        self.coef = 2 / m.h[path]
        # Modal transfer coefficients following each of the half-strokes.
        dt = np.repeat(m.h[path] * 0.5, 2)
        remaining = np.cumsum(dt[::-1])[::-1] - dt
        k = 2 * (m.n0 + 1)
        self.after = np.exp(m.move[:, None] * remaining)
        self.start = m.start * np.exp(m.move * dt.sum())
        self.kick = m.kick * np.exp(m.move * dt[k:].sum())
        self.split = k
        self.hs = np.sqrt(np.maximum(m.heat, 1.0)) * 4
        self.cut = None

    def samples(self, x):
        l = self.initial + np.einsum("j,esjk->esk", x, self.shift)[:, :, None, :]
        length = np.sqrt(dot(l, l))
        jac = np.einsum("esik,esjk->esij", l, self.shift) / length[:, :, :, None]
        diff = length[:, 1:] - length[:, :-1]
        dj = jac[:, 1:] - jac[:, :-1]
        heat = self.coef @ (diff[:, 0] ** 2 + diff[:, 1] ** 2)
        hj = 2 * np.einsum("e,esi,esij->ij", self.coef, diff, dj)
        eff = (diff.reshape(-1, len(heat)) @ self.m.weights.T).T * self.after
        ej = np.einsum("mi,esij->mesj", self.m.weights, dj)
        ej = ej.reshape(len(eff), diff.shape[0] * 2, self.nv)
        j0 = np.einsum("me,mej->mj", self.after[:, : self.split], ej[:, : self.split])
        j1 = np.einsum("me,mej->mj", self.after[:, self.split :], ej[:, self.split :])
        return (
            heat,
            hj,
            self.start + eff[:, : self.split].sum(1),
            eff[:, self.split :].sum(1),
            j0,
            j1,
        )

    def modes(self, samples, hold):
        _, _, a, b, ja, jb = samples
        e1, e2 = np.exp(self.m.rates * hold).T
        z0 = a * e1 * e2
        z1 = z0 + self.kick * e2
        jac = ja * (e1 * e2)[:, None] + jb
        jt = np.column_stack((z0, z1)) * self.m.rates
        return z1 + b, jac, jt

    def choose_cuts(self, trim, exact):
        m, e = self.m, self.e
        if exact:
            ii, jj, u, margins = extrema(m, e, trim.reshape(-1, 2))
        else:
            grid = np.linspace(0.0, 1.0, 49)
            l, c = m.samples(e, grid, trim.reshape(-1, 2))
            margins = np.stack((l - m.lmin, m.lmax - l, c), axis=-1).reshape(-1, 3)
            ii, kk, jj = np.indices(l.shape).reshape(3, -1)
            u = grid[kk]
        a, b = np.where(margins < min(np.sqrt(m.strain) + 0.2, 4.0))
        if len(a):
            # Keep the worst point for each surface and each stroke.
            ids = (ii[a] * len(m.A) + jj[a]) * 3 + b
            order = margins[a, b].argsort()
            ids, which = np.unique(ids[order], return_index=True)
            w = order[which]
            i, j, t, b = ii[a[w]], jj[a[w]], u[a[w]], b[w]
        else:
            i, j, t = ii[a], jj[a], u[a]
        L = m.vectors(e[i], t[:, None])[np.arange(len(t)), 0, j]
        G = m.g[e[i]]
        H = G[:, :3] + (G[:, 3:6] - G[:, :3]) * t[:, None] - m.A[j]
        mat = self.basis[i, 0] + (self.basis[i, 1] - self.basis[i, 0]) * t[:, None, None]
        self.cut = L, H, mat, b, m.lmin[j], m.lmax[j], m.r[e[i]]
        return margins.min()

    def margins(self, x):
        l, h, mat, b, lo, hi, r = self.cut
        v = l + np.einsum("j,ijk->ik", x, mat)
        d = np.sqrt(dot(v, v))
        ratio = np.clip(dot(h, v) / (d * d), 0, 1)
        off = h - ratio[:, None] * v
        c = np.maximum(1e-14, np.sqrt(dot(off, off)))
        f = np.where(b == 0, d - lo, np.where(b == 1, hi - d, c - r))
        grad = v * (np.where(b == 0, 1.0, -1.0) / d)[:, None]
        grad[b == 2] = (off * (-ratio / c)[:, None])[b == 2]
        return f, np.einsum("ik,ijk->ij", grad, mat)

    def optimize(self, hold, x=None, attempts=5, reserve=True, mechanical=False):
        """Minimize strain with analytic gradients, then check the sweeps.

        The first solve uses a conservative polygonal approximation to
        each disk. The retry uses exact circular inequalities so it also
        handles intersections near the edges of two disks.
        """
        m = self.m
        if x is None:
            x = np.zeros(self.nv)
        self.choose_cuts(x, False)
        ss = self.samples(x)
        _, _, jt = self.modes(ss, hold)
        # Whiten the two timing variables, including nearly parallel phases.
        realjt = np.vstack((jt.real, jt.imag))
        _, s, vh = np.linalg.svd(np.vstack((realjt, 0.05 * np.eye(2))), full_matrices=False)
        transform = vh.T / s
        reg = 1.0e-9
        center = np.asarray(hold)
        # Inner polygon for each allowed complex residual disk.
        im, angles, frac = [], [], []
        for k, limit in enumerate(m.limit):
            sides = 4 if limit < 0.001 else 16
            im.extend([k] * sides)
            angles.extend(np.arange(sides) * (2 * np.pi / sides))
            frac.extend([np.cos(np.pi / sides)] * sides)
        im = np.array(im, int)
        normals = np.exp(-1j * np.array(angles))
        bounds = m.limit[im] * np.array(frac) * np.where(m.limit[im] < 0.001, 0.9, 0.98)
        gap = 0.001 if reserve else -3.0e-7
        heat_pad = 0.05 if reserve else -3.0e-6
        wt = np.maximum(np.linalg.norm(transform, axis=1), 1.0e-8)
        tbound = m.windows - center[:, None]
        winjac = np.zeros((4, self.nv + 2))
        winjac[:, -2:] = np.vstack((transform, -transform)) / np.tile(wt, 2)[:, None]
        win0 = np.concatenate((-tbound[:, 0], tbound[:, 1])) / np.tile(wt, 2)
        state = [None, None, None]

        def constraints(y, jac=False):
            if state[0] is None or not np.array_equal(y, state[0]):
                xt, tt = y[:-2], center + transform @ y[-2:]
                # SLSQP can probe well outside the time window before
                # enforcing the linear inequalities in a trial step.
                tt = np.clip(tt, m.windows[:, 0] - 1.0, m.windows[:, 1] + 1.0)
                samp = self.samples(xt)
                z, ja, jt = self.modes(samp, tt)
                margins, mg = self.margins(xt)
                zj = np.column_stack((ja, jt @ transform))
                if mechanical:
                    modal, gm = np.empty(0), np.empty((0, len(y)))
                elif reserve:
                    modal = bounds - (normals * z[im]).real
                    gm = -(normals[:, None] * zj[im]).real
                else:
                    # Smooth at zero, with the same boundary as the disk.
                    eps = 0.3 * m.limit + 1.0e-8
                    norm = np.hypot(abs(z), eps)
                    modal = np.hypot(m.limit + 2.0e-8, eps) - norm
                    gm = -((z.conj() / norm)[:, None] * zj).real
                f = np.concatenate(
                    (
                        margins - gap,
                        (m.heat - samp[0] - heat_pad) / self.hs,
                        modal,
                        win0 + winjac @ y,
                    )
                )
                df = np.empty((len(f), len(y)))
                r = len(margins) + len(m.heat)
                df[:r, :-2] = np.vstack((mg, -samp[1] / self.hs[:, None]))
                df[:r, -2:] = 0.0
                df[r:-4, :] = gm
                df[-4:] = winjac
                state[:] = y.copy(), f, df
            return state[2 if jac else 1]

        def obj(y):
            g = np.concatenate((self.q @ y[:-2], reg * y[-2:]))
            return 0.5 * (y @ g), g

        y = np.concatenate([x, np.zeros(2)])
        for it in range(attempts):
            state[0] = None
            res = minimize(
                obj,
                y,
                jac=True,
                method="SLSQP",
                bounds=[(-6.0, 6.0)] * self.nv + [(None, None)] * 2,
                constraints={
                    "type": "ineq",
                    "fun": constraints,
                    "jac": lambda y: constraints(y, True),
                },
                options={"ftol": 1.0e-10, "maxiter": 60},
            )
            y = res.x
            x = y[:-2]
            hold = np.clip(center + transform @ y[-2:], *m.windows.T)
            if not np.all(np.isfinite(y)):
                return None
            samp = self.samples(x)
            z = self.modes(samp, hold)[0]
            strain = x @ self.q @ x
            modes_ok = np.all(abs(z) <= m.limit + 8.0e-8)
            if (
                strain > m.strain + 8.0e-8
                or (samp[0] - m.heat).max() > 8.0e-6
                or (not modes_ok and not mechanical)
            ):
                return False, x, hold, strain, None
            worst = self.choose_cuts(x, True)
            if worst >= -8e-7:
                return modes_ok, x, hold, strain, worst
        return False, x, hold, strain, worst
