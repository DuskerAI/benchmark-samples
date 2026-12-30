"""Fit the two holds and the common command vector, with analytic derivatives."""
import numpy as np
from scipy.optimize import minimize
from station import dot


def motion_coefficients(D, e):
    # Coefficient of each sampled leg increment in the state at bank end.
    times = np.repeat(.5*D.h[e], 2)
    left = times.sum() - np.cumsum(times)
    coef = np.exp(D.move[:, None, None]*left[None, :, None])*D.weights[:, None, :]
    return coef.reshape(D.nm, len(times)*D.nleg), np.exp(times.sum()*D.move)


class Motion:
    def __init__(self, D, edges):
        self.D, self.edges = D, edges
        self.v0 = D.lvec[edges]
        self.heat_weight = 2./D.h[edges]
        self.n0 = D.n0+1
        self.c0, first = motion_coefficients(D, edges[:self.n0])
        self.c1, self.after = motion_coefficients(D, edges[self.n0:])
        self.start = D.start*first
        # Translation derivatives at the two ends and midpoint of every stroke.
        axes = np.zeros((D.n+1, 3, D.dim))
        i = np.arange(D.n)
        axes[i, :, 2*i] = D.axes[:-1, 0]
        axes[i, :, 2*i+1] = D.axes[:-1, 1]
        self.axes = axes
        a, b = axes[D.from_], axes[D.to]
        self.maps = np.stack((a, (a+b)*.5, b), axis=1)
        self.cuts = []

    def add_cuts(self, cuts):
        for cut in cuts:
            if cut not in self.cuts:
                self.cuts.append(cut)
        if not self.cuts:
            return
        D = self.D
        j, i, u, kind = map(np.asarray, zip(*self.cuts))
        e = self.edges[j]
        self.cv = D.leg_vectors(e, u)[np.arange(len(i)), i]
        self.cp = (1-u[:, None])*D.guards[j, :3] + u[:, None]*D.guards[j, 3:6]-D.A[i]
        self.cm = ((1.-u[:, None, None])*self.axes[D.from_[j]] +
                   u[:, None, None]*self.axes[D.to[j]])
        self.ctarget = np.select((kind == 0, kind == 1),
                                 (D.guards[j, 6]+8, D.stroke[i, 0]), D.stroke[i, 1])
        self.csign = np.where(kind == 2, -1., 1.)
        self.isclear = kind == 0

    def geometry(self, x):
        if not self.cuts:
            return np.empty(0), np.empty((0, self.D.dim))
        v = self.cv + self.cm @ x
        y = np.clip(dot(self.cp, v)/dot(v, v), 0., 1.)
        dist = np.where(self.isclear[:, None], self.cp-y[:, None]*v, v)
        length = np.sqrt(dot(dist, dist))
        normal = dist * (np.where(self.isclear, -y, self.csign)/np.maximum(length, 1.e-15))[:, None]
        return (length-self.ctarget)*self.csign, np.einsum('bi,bij->bj', normal, self.cm)

    def values(self, x, hold):
        D = self.D
        v = self.v0 + (self.maps @ x)[:, :, None, :]
        length = np.sqrt(dot(v, v))
        jl = (v @ self.maps)/length[..., None]
        dl = length[:, 1:]-length[:, :-1]
        jd = jl[:, 1:]-jl[:, :-1]
        heat = np.einsum('ijk,ijk,i->k', dl, dl, self.heat_weight)
        jh = 2*np.einsum('ijkl,ijk,i->kl', jd, dl, self.heat_weight)
        a, b = self.n0, D.dim
        z0 = self.start + self.c0 @ dl[:a].ravel()
        z1 = self.c1 @ dl[a:].ravel()
        j0 = self.c0 @ jd[:a].reshape(self.c0.shape[1], b)
        j1 = self.c1 @ jd[a:].reshape(self.c1.shape[1], b)
        first = np.exp(D.r*hold[0])
        second = np.exp(D.t*hold[1])*self.after
        term = z0*first*second
        latch = term+D.kick*second
        z = z1+latch
        jz = np.column_stack((j1+(first*second)[:, None]*j0, term*D.r, latch*D.t))
        return z, jz, heat, jh


def stack_real(a):
    return np.concatenate((a.real, a.imag), axis=0)


def metric(D, jz, soften=.025):
    """Minimum linearized strain to cancel a modal error, allowing both
    timers to move. A small diagonal term accounts for finite mode limits.
    """
    u = stack_real(jz)
    j, times = u[:, :D.dim], u[:, D.dim:]
    col = np.maximum(np.linalg.norm(times, axis=0), 1.e-12)
    times = times/col
    inv = np.linalg.solve(D.M, j.T)
    err = np.tile(D.limit, 2)
    diagonal = soften**2 + (.52*err)**2*D.dim/max(.02, D.budget)
    h = np.linalg.inv(j @ inv + np.diag(diagonal))
    t = np.linalg.solve(times.T @ h @ times + np.eye(2)*1.e-9, times.T @ h)
    h -= h @ times @ t
    return h, -np.vstack((inv @ h, t/col[:, None]))


class Fit:
    def __init__(self, motion, hold):
        self.motion = motion
        self.D = D = motion.D
        self.base = np.array(hold)
        self.zero = np.zeros(D.dim)
        z, jz, heat, jh = motion.values(self.zero, self.base)
        self.z, self.jz, self.heat, self.jh = z, jz, heat, jh
        self.tscale = np.maximum(1., np.linalg.norm(jz[:, -2:], axis=0)/max(1., np.sqrt(D.nm)))
        self.hscale = np.maximum(5., np.linalg.norm(jh, axis=1))
        self.mscale = np.maximum(.15, np.linalg.norm(jz[:, :-2], axis=1))

    def solve(self, start=None, exact=False, safety=1., maxiter=60):
        D = self.D
        # Small independent modes can usually be nulled. The more general
        # inequality formulation is also used for small coincident modes.
        eq = (D.limit < .001) & exact
        target = np.maximum(1.e-9, D.limit*(1-.002*safety))
        smooth = .2*target
        safe_geo = safety * .00004
        safe_heat = safety * .0005
        last = None
        data = None

        def evaluate(y):
            nonlocal last, data
            if last is not None and np.array_equal(last, y):
                return data
            last = y.copy()
            x = y[:-2]
            hold = self.base + y[-2:]/self.tscale
            z, jz, heat, jh = self.motion.values(x, hold)
            jz[:, -2:] /= self.tscale
            c, jc = self.motion.geometry(x)
            re = np.sqrt(abs(z)**2+smooth**2)
            mode = (np.hypot(target, smooth) - re) / self.mscale
            jm = -(z.real[:, None]*jz.real + z.imag[:, None]*jz.imag)/(re*self.mscale)[:, None]
            vals = np.concatenate(((D.heat-heat-safe_heat)/self.hscale,
                                   c-safe_geo, mode[~eq]))
            jac = np.zeros((len(vals), D.dim+2))
            jac[:D.nleg, :D.dim] = -jh/self.hscale[:, None]
            jac[D.nleg:D.nleg+len(c), :D.dim] = jc
            jac[D.nleg+len(c):] = jm[~eq]
            data = vals, jac, stack_real(z[eq]), stack_real(jz[eq])
            return data

        def objective(y):
            g = D.M @ y[:-2]
            return .5*y[:-2] @ g, np.r_[g, 0., 0.]

        lower, upper = (D.windows.T-self.base)*self.tscale
        bounds = [(-6., 6.)]*D.dim + list(zip(lower, upper))
        con = [dict(type='ineq', fun=lambda y: evaluate(y)[0], jac=lambda y: evaluate(y)[1])]
        if eq.any():
            con.append(dict(type='eq', fun=lambda y: evaluate(y)[2], jac=lambda y: evaluate(y)[3]))
        if start is None:
            initial = np.zeros(D.dim+2)
        else:
            initial = np.r_[start[0], (start[1]-self.base)*self.tscale]
        result = minimize(objective, initial, jac=True, constraints=con, bounds=bounds,
                          method='SLSQP', options={'ftol': 3.e-10, 'maxiter': maxiter})
        y = result.x
        return y[:-2], np.clip(self.base+y[-2:]/self.tscale, *D.windows.T), result.nit
