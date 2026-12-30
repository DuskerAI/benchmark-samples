"""Continuous checks for strokes using polynomial inequalities on [0, 1]."""
from math import comb
import numpy as np

# Power coefficients to Bernstein coefficients (for an inexpensive range test).
bernstein = {n: np.array([[comb(i, k)/comb(n, k) for i in range(n+1)]
                          for k in range(n+1)]) for n in (2, 6, 8)}


def product(a, b):
    """Convolution along the final dimension."""
    out = np.zeros(np.broadcast_shapes(a.shape[:-1], b.shape[:-1]) +
                   (a.shape[-1]+b.shape[-1]-1,))
    for i in range(a.shape[-1]):
        out[..., i:i+b.shape[-1]] += a[..., i:i+1]*b
    return out


def square(v):
    return sum(product(x, x) for x in np.moveaxis(v, -2, 0))


def extrema(a):
    d = a[1:]*np.arange(1, len(a))
    roots = np.polynomial.polynomial.polyroots(d)
    real = roots.real[(abs(roots.imag) < 1.e-6) & (roots.real > 0.) & (roots.real < 1.)]
    return np.r_[0., 1., real]


def sweep(D, edges, x, margin=0.):
    """Return constraints cutting off this motion, as (stroke, leg, u, kind).

    Lengths and probe distances are compared after clearing the positive
    denominator of the normalized quaternion rotation. Only the sign of
    each polynomial matters, so stationary points of the polynomial suffice.
    """
    shift = np.vstack((np.einsum('ni,nij->nj', x.reshape(-1, 2), D.axes[:D.n]), np.zeros(3)))
    p0, p1 = shift[D.from_], shift[D.to]
    v0, vm, v1 = D.lvec[edges].transpose(1, 0, 2, 3)
    v0 = v0+p0[:, None]
    v1 = v1+p1[:, None]
    vm = vm+.5*(p0+p1)[:, None]
    # |q(u)|^2 = 1 + d u (1-u). The cubic term in the numerator
    # of the leg vector comes only from the linear translation.
    d = -np.sum((D.Q[edges, 1]-D.Q[edges, 0])**2, axis=1)
    den = np.column_stack((np.ones_like(d), d, -d))[:, None]
    d2 = np.pad(product(den, den), ((0, 0), (0, 0), (0, 2)))
    cubic = -d[:, None]*(D.X[edges, 1]-D.X[edges, 0]+p1-p0)
    cubic = np.broadcast_to(cubic[:, None], v0.shape)
    quad = 2*(v0+v1-2*(1+d[:, None, None]/4)*vm) - 1.5*cubic
    V = np.stack((v0, v1-v0-quad-cubic, quad, cubic), -1)
    vv = square(V)
    lo, hi = D.stroke.T
    r = D.guards[:, 6]+8.+margin
    rad = (r*r)[:, None, None]
    p = D.guards[:, None, :3] - D.A
    dp = np.broadcast_to((D.guards[:, 3:6]-D.guards[:, :3])[:, None], p.shape)
    P = np.stack((p, dp), -1)
    pv = sum(product(P[:, :, i], V[:, :, i]) for i in range(3))
    cap_a = square(P)
    cap_a[..., 0] -= r[:, None]**2
    cap_c = square(product(P, den[:, :, None]) - V) - rad*d2
    line = product(cap_a, vv) - product(pv, pv)
    proj = product(pv, den)
    cuts = []
    for kind, poly in ((1, vv-np.maximum(lo[None, :, None]+margin, 0.)**2*d2),
                       (2, (hi[None, :, None]-margin)**2*d2-vv),
                       (3, cap_a), (4, cap_c), (5, line)):
        candidates = (poly @ bernstein[poly.shape[-1]-1]).min(axis=-1) < 0.
        if kind == 5:
            # Projection outside the closed segment is handled by the
            # cap tests. At both transitions the two formulas agree.
            candidates &= ((proj @ bernstein[6]).max(axis=-1) > 0.)
            candidates &= (((vv-proj) @ bernstein[6]).max(axis=-1) > 0.)
        for j, i in zip(*np.nonzero(candidates)):
            a = poly[j, i]
            u = extrema(a)
            bad = np.polynomial.polynomial.polyval(u, a) < 0.
            if kind == 5:
                g = np.polynomial.polynomial.polyval(u, proj[j, i])
                bad &= (g >= 0.) & (g <= np.polynomial.polynomial.polyval(u, vv[j, i]))
            for z in u[bad]:
                cuts.append((int(j), int(i), float(z), kind if kind <= 2 else 0))
    return cuts
