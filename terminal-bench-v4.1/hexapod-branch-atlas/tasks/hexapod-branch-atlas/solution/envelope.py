"""Find active sweep constraints for the local solver by exchange of contact points."""
import numpy as np
from plant import dot, normalize, rotate


def geometry(path, e, w, k, t):
    m = path.m
    p, q = path.p[e], path.q[e]
    s = p+(q-p)*t[:, None]
    u = s[:, :3]+rotate(normalize(s[:, 3:7]), m.b[w, k])-m.a[w, k]
    guard = m.guards[e]
    g = guard[:, :3]+(guard[:, 3:6]-guard[:, :3])*t[:, None]-m.a[w, k]
    return u, g


def gap(kind, u, g, r, low, high):
    norm = dot(u, u)
    lam = np.clip(dot(g, u)/norm, 0., 1.)
    diff = u*lam[..., None]-g
    dist = np.sqrt(dot(diff, diff))
    ext = np.sqrt(norm)
    return np.where(kind == 0, dist-r, np.where(kind == 1, ext-low, high-ext))


def minima(path, x):
    """Refine a local bracket for each (constraint, stroke, survey, leg)."""
    m = path.m
    n = len(m.guards)
    ngrid = 32
    ts = np.linspace(0., 1., ngrid+1)
    v = m.adjust@x
    p, q = path.p.copy(), path.q.copy()
    p[:, :3] += v[:, 0]
    q[:, :3] += v[:, 1]
    u = m.legs(p, q, ts)
    g = (m.guards[:, None, :3]+np.diff(m.guards[:, :6].reshape(n, 2, 3), axis=1)*ts[:, None])
    g = g[:, :, None, None]-m.a
    radii = m.guards[:, 6]+8
    vals = gap(np.arange(3)[:, None, None, None, None], u, g, radii[:, None, None, None], m.low, m.high)
    i = np.argmin(vals, axis=2)
    kind, e, w, k = np.indices(i.shape).reshape(4, -1)
    t = ts[i.ravel()]
    radius = radii[e]
    low, high = m.low[k], m.high[k]

    def at(a):
        u, g = geometry(path, e, w, k, a)
        u += v[e, 0]+(v[e, 1]-v[e, 0])*a[:, None]
        return gap(kind, u, g, radius, low, high)

    # Endpoints can be active; retain them, not just the interior minimizer.
    a = np.maximum(0., t-1/ngrid)
    b = np.minimum(1., t+1/ngrid)
    best = vals[kind, e, i.ravel(), w, k]
    rho = (np.sqrt(5.)-1)/2
    c = b-rho*(b-a)
    d = a+rho*(b-a)
    fc, fd = at(c), at(d)
    for _ in range(25):
        first = fc < fd
        a, b = np.where(first, a, c), np.where(first, d, b)
        t1, t2 = b-rho*(b-a), a+rho*(b-a)
        val = at(np.where(first, t1, t2))
        fc, fd = np.where(first, val, fd), np.where(first, fc, val)
        c, d = t1, t2
    new = fc < best
    return np.minimum(fc, best), (kind, e, w, k, np.where(new, c, t))


class Constraints:
    def __init__(self, path):
        self.path = path
        self.points = []

    def add(self, x, margin):
        val, idx = minima(self.path, x)
        mask = val < margin
        if mask.any():
            self.points.append(tuple(a[mask] for a in idx))
            kind, e, w, k, t = map(np.concatenate, zip(*self.points))
            m = self.path.m
            self.u, self.g = geometry(self.path, e, w, k, t)
            self.du = np.einsum('ij,ijkd->ikd', np.stack([1-t, t], axis=1), m.adjust[e])
            self.r = m.guards[e, 6]+8
            self.lo = m.low[k]
            self.hi = m.high[k]
            self.kind = kind
        return val.min()

    def calc(self, x):
        if not self.points:
            return np.empty(0), np.empty((0, len(x)))
        u = self.u+self.du@x
        lam = np.clip(dot(self.g, u)/dot(u, u), 0., 1.)[:, None]
        v = u*lam-self.g
        normal = np.where((self.kind == 0)[:, None], lam*v/np.maximum(1e-12, np.linalg.norm(v, axis=1, keepdims=True)),
                          np.where((self.kind == 1)[:, None], 1., -1.)*normalize(u))
        val = gap(self.kind, u, self.g, self.r, self.lo, self.hi)
        return val, np.einsum('ij,ijd->id', normal, self.du)
