"""Find compatible latch states. Each bank traces a curve in complex mode space."""
import numpy as np
from scipy.spatial import cKDTree
from paths import best_indices


def magnitude_fit(D, P, Q, I, J):
    """Rank pairs without a two-dimensional search.

    Sample s, then project the vector of magnitudes onto an approximation
    of the exponential decay curve for the other timer. Use the reverse
    direction too when only one of the clocks varies appreciably.
    """
    if not D.nm:
        return np.zeros(len(I))
    u, v = D.windows
    r, t, k = D.r, -D.t, D.kick
    if np.max(abs(r))*np.ptp(u) > 1.25*np.max(abs(t))*np.ptp(v):
        r, t, k = t, r, -k
        P, Q, I, J, u, v = Q, P, J, I, v, u
    # With no kicks the magnitudes vary smoothly, independently of phase.
    freq = np.max(np.where(abs(k) > 1.e-4, abs(r), abs(r.real)))
    n = min(2400, max(5, int(np.ptp(u)*freq/.38)+1))
    grid = np.exp(np.linspace(*u, n)[:, None]*r)
    mid = np.exp(v.mean()*t.real)
    ds = np.ptp(v)/2
    # Allow for the error of the linear approximation in the denominator.
    sigma = .7+.32*np.sqrt(D.budget)+2.5*P.spread+2*D.limit
    speed = 1/np.maximum(1., np.exp(np.maximum(-D.t.real*D.windows[1,1], 0.)))
    out = np.empty(len(I))
    chunk = min(1500, max(8, 2400000//(n*D.nm)))
    for m in range(0, len(I), chunk):
        i, j = I[m:m+chunk], J[m:m+chunk]
        a = P.z[i]
        b = Q.amp[j]*mid
        h = b*t.real
        w = speed / (sigma+.45*b*(ds*t.real)**2 + .035*abs(a))
        h *= w
        errors = np.abs(a[:, None, :]*grid+k)
        errors -= b[:, None, :]
        errors *= w[:, None, :]
        dt = np.einsum('ijk,ik->ij', errors, h)
        dt /= (np.einsum('ik,ik->i', h, h) + 1.e-15)[:, None]
        errors -= np.clip(dt, -ds, ds)[:, :, None]*h[:, None, :]
        out[m:m+chunk] = np.min(np.einsum('ijk,ijk->ij', errors, errors), axis=1)
    return out


def inner_re(a, b):
    return (np.einsum('...i,...i->...', a.real, b.real) +
            np.einsum('...i,...i->...', a.imag, b.imag))


def adjust(D, a, b, x, weights, steps=5):
    """Gauss-Newton on s,t for one or several pairs of route responses."""
    x = x.copy()
    for it in range(steps):
        p = (a*weights)*np.exp(x[:, :1]*D.r)
        q = (b*weights)*np.exp(-x[:, 1:]*D.t)
        f = p + weights*D.kick - q
        ds, dt = p*D.r, q*D.t
        u, v, w = inner_re(ds, ds), inner_re(ds, dt), inner_re(dt, dt)
        g, h = -inner_re(ds, f), -inner_re(dt, f)
        reg = (u+w)*1.e-11+1.e-15
        u += reg
        w += reg
        div = u*w-v*v
        dx = (g*w-v*h)/div
        dy = (h*u-v*g)/div
        # Constrained least squares in a box. If one timer is clamped,
        # recompute the optimum for the remaining timer.
        lo, hi = D.windows.T
        dx1 = dx.clip(lo[0]-x[:, 0], hi[0]-x[:, 0])
        dy1 = dy.clip(lo[1]-x[:, 1], hi[1]-x[:, 1])
        tx = np.where(dy == dy1, dx1, (g-dy1*v)/u)
        ty = np.where(dx == dx1, dy1, (h-dx1*v)/w)
        x[:, 0] += tx
        x[:, 1] += ty
        np.clip(x, lo, hi, out=x)
    f = (a*np.exp(x[:, :1]*D.r)+D.kick-b*np.exp(-x[:, 1:]*D.t))*weights
    return x, inner_re(f, f)


class Timers:
    def __init__(self, D, step=.25):
        self.D = D
        self.s, self.v = [np.linspace(lo, hi, min(250000, 1+int(np.ceil(
            (hi-lo)*np.max(abs(r), initial=0.)/step))))
            for r, (lo, hi) in zip([D.r, D.t], D.windows)]
        self.es = np.exp(self.s[:, None]*D.r)
        self.et = np.exp(-self.v[:, None]*D.t)

    def match(self, a, b, time1, count=12, thorough=False):
        D = self.D
        if not D.nm:
            return D.windows.mean(1)[None, :], np.zeros(1)
        # For searching the curves, equalize contributions from high
        # amplitude modes and downweight small signals that trim can move.
        amp = np.hypot(abs(a)*np.exp(D.r.real*D.windows[0].mean()),
                       abs(b)*np.exp(-D.t.real*D.windows[1].mean()))
        floor = 6. + .13*np.median(amp) + 3.*np.sqrt(D.budget)
        w = 1/np.hypot(floor, amp)
        U = np.ascontiguousarray((self.es*a + D.kick)*w).view(float)
        V = np.ascontiguousarray(self.et*(b*w)).view(float)
        reverse = len(U)>len(V)
        if reverse:
            U, V = V, U
        # Use only close neighbours in the first pass. This suppresses
        # most work for a route pair with incompatible drive phases.
        k = min(len(V), 6 if thorough else 2)
        dist, jj = cKDTree(V).query(U, k=k,
                       distance_upper_bound=np.inf if thorough else .20*np.sqrt(D.nm))
        dist, jj = dist.ravel(), jj.ravel()
        sel = best_indices(dist, 3000 if thorough else 600)
        sel = sel[dist[sel] < np.inf]
        if not len(sel):
            return np.empty((0, 2)), np.empty(0)
        i, j = sel//k, jj[sel]
        if reverse:
            i, j = j, i
        x = np.stack((self.s[i], self.v[j]), axis=1)
        w = np.exp(D.move.real*time1+D.t.real*D.windows[1].mean())
        x, cost = adjust(D, a, b, x, w, steps=7)
        # Merge seeds from the same phase minimum. Flat directions can
        # leave tiny numerical differences between their final times.
        unit = np.array([np.max(abs(r), initial=1.) for r in (D.r, D.t)])
        order = cost.argsort()
        keep = []
        while len(order) and len(keep) < count:
            i = order[0]
            keep.append(i)
            separate = np.max(np.abs(x[order]-x[i])*unit, axis=1) > .022
            order = order[separate]
        return x[keep], cost[keep]
