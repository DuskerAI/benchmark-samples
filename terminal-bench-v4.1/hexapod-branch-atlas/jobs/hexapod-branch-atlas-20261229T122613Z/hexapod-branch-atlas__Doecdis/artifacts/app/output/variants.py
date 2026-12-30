"""Resolve close alternatives at fixed coarse timing by a local linear model."""

import numpy as np

from aliases import beat_columns
from model import dot
from refine import Trajectory
from routes import quality, small


def time_basis(s, amp):
    # Invert the hold-rate metric. Retain freedom along weak timing
    # directions if the two periods enter only in combination.
    r = s.r
    cov = (r.conj().T @ r).real.copy()
    cov[1, 1] += np.sum(abs(r[abs(s.kick) > 1e-8, 1]) ** 2)
    cov = cov / (amp**2) + np.diag(4 / np.maximum(np.ptp(s.windows, axis=1), 1.0e-5) ** 2)
    return np.linalg.inv(np.linalg.cholesky(cov)).T


def whitening(s, jac, time_sigma, eps):
    # If the response were linear, min-strain trim to cancel residual r
    # would cost r' inv(J inv(P) J' + noise) r. Treat allowed mode
    # residuals and the two free time directions as extra covariance.
    modes = np.vstack((jac.real, jac.imag))
    u = modes[:, :-2] @ s.basis
    v = modes[:, -2:] @ time_sigma
    noise = np.tile((eps + 0.82 * s.limit) ** 2, 2)
    mat = (u @ u.T) * (s.radius**2 / max(1, 2 * s.n)) + v @ v.T + np.diag(noise)
    if s.period.any():
        extra = beat_columns(s, jac) * (0.18 * np.ptp(s.windows, axis=1))
        mat += extra @ extra.T
    return np.linalg.inv(np.linalg.cholesky(mat)).T


def alternate_pairs(s, a, b, i, j, h, keep=48):
    aa, bb = a.members(i), b.members(j)
    if (len(aa) == 1 and len(bb) == 1) or not s.m:
        return [(0.0, np.r_[a.paths[aa[0]], b.paths[bb[0]]], h)]
    # Use one representative for the derivatives, but exact untrimmed
    # responses for every individual path.
    ar = aa[np.argmin(a.cost[aa])]
    br = bb[np.argmin(b.cost[bb])]
    rep = Trajectory(s, np.r_[a.paths[ar], b.paths[br]])
    v = np.r_[np.zeros(s.n * 2), h]
    _, jac, _, _ = rep.evaluate(v)
    tw = time_basis(s, 0.28)
    w = whitening(s, jac, tw, 0.015 + 0.055 * s.sigma)
    e0, e1 = np.exp(s.r * h).T
    dec = rep.decs[1]
    za = ((a.z[aa] * e0 + s.kick) * e1) * dec
    zb = b.z[bb] * dec
    x = np.hstack((za.real, za.imag)) @ w
    y = np.hstack((zb.real, zb.imag)) @ w
    cap = max(2500, keep * 20)
    # Extremely dense families of nearly coincident ports can have a
    # huge Cartesian product. First project each point onto the other
    # bank's distribution, accounting for the remaining trim covariance.
    if len(aa) * len(bb) > 45000000:

        def thin(x, y, ns):
            if len(x) <= ns:
                return np.arange(len(x))
            center = y.mean(axis=0)
            spread = y - center
            cov = spread.T @ spread / len(y) + np.eye(y.shape[1])
            z = (x - center) @ np.linalg.inv(np.linalg.cholesky(cov)).T
            return small(dot(z, z), ns)

        k = 6200 if keep < 60 else 11000
        ix = thin(x, y, max(k, k * k // len(y)))
        iy = thin(y, x, max(k, k * k // len(x)))
        aa, bb, x, y = aa[ix], bb[iy], x[ix], y[iy]
    # BLAS join in chunks to bound memory.
    ii, jj = [], []
    chunk = max(1, 800000 // len(bb))
    for row in range(0, len(aa), chunk):
        sub = x[row : row + chunk]
        dist = (sub @ y.T) * (-2)
        dist += dot(sub, sub)[:, None]
        dist += dot(y, y)
        r, c = np.divmod(small(dist.ravel(), cap), len(bb))
        ii.append(r + row)
        jj.append(c)
    r, c = np.concatenate(ii), np.concatenate(jj)
    z = x[r] - y[c]
    d = dot(z, z)
    p = small(d, cap)
    ii, jj, d = aa[r[p]], bb[c[p]], d[p]
    heat = a.heat[ii] + b.heat[jj]
    slack = np.minimum(a.margins[ii], b.margins[jj])
    hc, sc = quality(s, heat, 0, slack, 0)
    gc = a.cost[ii] + b.cost[jj]
    physical = (np.maximum(heat.max(axis=1) - 1, 0) * np.sqrt(s.heat) / (s.sigma * 4.4 + 0.25)) ** 2
    scost = d + 0.35 * (np.minimum(hc, 50) + np.minimum(sc, 50) + gc) + 0.45 * physical.sum(axis=1)
    best = np.argsort(scost)[:keep]
    return [(scost[m], np.r_[a.paths[ii[m]], b.paths[jj[m]]], h) for m in best]


def estimate(tr, h):
    """Refine the prediction with that path's own response Jacobian.
    Estimate the strain and penalize violations after the linear solve.
    """
    s = tr.s
    v = np.r_[np.zeros(tr.n), h]
    z, j, hg, hj = tr.evaluate(v)
    # Linearized minimum norm, allowing for the finite mode disks.
    dt = time_basis(s, 0.40)
    w = whitening(s, j, dt, 0.003 + 0.023 * s.sigma)
    m = np.vstack((j.real, j.imag))
    r = np.r_[z.real, z.imag]
    dual = -w @ (r @ w)
    y = s.invpen @ (m[:, :-2].T @ dual) * (s.radius**2 / (2 * s.n))
    t = (dt @ dt.T) @ (m[:, -2:].T @ dual)
    val = max(0, -r @ dual)
    heat = np.maximum(0, -hg - hj @ y) / (np.linalg.norm(hj, axis=1) + 1e-8)
    return val + 1.5 * heat.max() ** 2 / (s.sigma**2 + 0.001), y, t
