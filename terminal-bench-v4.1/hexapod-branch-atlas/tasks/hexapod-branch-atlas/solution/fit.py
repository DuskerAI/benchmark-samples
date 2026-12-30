"""Local minimum-strain synthesis with inserted contact constraints."""
import numpy as np
from scipy.optimize import minimize
from envelope import Constraints


class Fit:
    def __init__(self, route, clocks):
        m = route.m
        self.route = route
        self.cuts = Constraints(route)
        self.origin = np.r_[np.zeros(m.dim-2), clocks]
        self.scale = np.ones(m.dim)
        _, jac, _, _ = route.calc(self.origin)
        self.scale[-2:] = 1/np.maximum(1, np.mean(abs(jac[:, -2:]), axis=0))
        self.bounds = [(-6., 6.)]*(m.dim-2)+list((m.windows-clocks[:, None])/self.scale[-2:, None])
        self.last = None

    def evaluate(self, y):
        if self.last is None or not np.array_equal(y, self.last):
            x = self.origin+y*self.scale
            m = self.route.m
            z, dz, heat, dh = self.route.calc(x)
            gap, dg = self.cuts.calc(x)
            # An exact null is useful for tight independent modes, not for two
            # conflicting surveys. Keep finite-radius specifications as disks.
            exact = m.limit < .001
            ze, de = z[exact], dz[exact]
            self.eq = np.r_[ze.real, ze.imag], np.vstack([de.real, de.imag])*self.scale
            zd, dd = z[~exact], dz[~exact]
            length = np.hypot(abs(zd), 1e-8)
            clearance = .9995*m.limit[~exact]-length
            grad = -(dd*(zd.conj()/length)[:, None]).real
            g = np.r_[((m.heat-heat-.001)/100).ravel(), gap-.00008, clearance]
            jac = np.vstack([-dh.reshape(-1, m.dim)/100, dg, grad])*self.scale
            self.ge = g, jac
            self.last = y.copy()

    def constraints(self):
        def get(y, attr, idx):
            self.evaluate(y)
            return getattr(self, attr)[idx]
        return [dict(type=kind, fun=lambda y, k=k: get(y, k, 0), jac=lambda y, k=k: get(y, k, 1))
                for kind, k in [('eq', 'eq'), ('ineq', 'ge')]]

    def solve(self):
        r = self.route
        m = r.m
        y = np.zeros(m.dim)
        self.cuts.add(self.origin, min(1.5, np.sqrt(m.run['strain'])))
        for _ in range(6):
            self.last = None
            result = minimize(lambda y: (y@m.cost@y, 2*m.cost@y), y, method='SLSQP', jac=True,
                              bounds=self.bounds, constraints=self.constraints(),
                              options={'ftol': 1e-10, 'maxiter': 65})
            y = result.x
            x = self.origin+y*self.scale
            z, _, heat, _ = r.calc(x)
            if ((abs(z) > m.limit).any() or (heat > m.heat).any() or x@m.cost@x > m.run['strain']):
                return None
            if self.cuts.add(x, .00004) >= 0 and (x[-2:] >= m.windows[:, 0]).all() and (x[-2:] <= m.windows[:, 1]).all():
                return x
        return None
