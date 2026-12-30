"""Continuous closed-stroke replay. Polynomial coefficients are in ascending powers
of x = 2*tau - 1; centering keeps the quaternion denominator well conditioned.
"""
from functools import cache
from math import comb

import numpy as np
from scipy.optimize import brentq


@cache
def _bernstein(n):
    # x^j = (t - (1-t))^j (t + (1-t))^(n-j). Collect the coefficients
    # of binom(n,k) t^k (1-t)^(n-k), where t = (x+1)/2.
    convert = np.zeros((n+1, n+1))
    half = np.zeros_like(convert)
    for k in range(n+1):
        for j in range(n+1):
            convert[k, j] = sum((-1)**(j-i)*comb(j, i)*comb(n-j, k-i)
                                for i in range(min(j, k)+1))/comb(n, k)
            half[k, j] = comb(k, j)/2**k
    # De Casteljau subdivision gives the two halves in the same basis.
    return convert, half, half[::-1, ::-1].copy()


def _roots(coeff):
    """Isolate real roots in (-1,1), including clustered stationary points.

    The Bernstein sign variation bounds the number of interior roots. An
    identically zero derivative needs no samples beyond the piece boundaries.
    """
    convert, left, right = _bernstein(len(coeff)-1)
    stack = [(-1., 1., convert @ coeff)]
    power = coeff[::-1].tolist()

    def value(x):
        y = 0.
        for c in power:
            y = y*x+c
        return y

    while stack:
        lo, hi, b = stack.pop()
        if b.min() >= 0 or b.max() <= 0:
            continue
        signs = b[b != 0] > 0
        if np.count_nonzero(signs[1:] != signs[:-1]) == 1 and value(lo)*value(hi) < 0:
            root, result = brentq(value, lo, hi, xtol=1e-14, full_output=True, disp=False)
            if result.converged:
                yield root
                continue
        mid = (lo+hi)/2
        if hi-lo < 2e-14:
            yield mid
            continue
        a, c = left @ b, right @ b
        c[0] = a[-1]
        if c[0] == 0:
            yield mid
        stack.extend(((mid, hi, c), (lo, mid, a)))


def _deriv(p):
    return np.arange(1, len(p))*p[1:]


def _squared(v):
    return sum(np.convolve(c, c) for c in v.T)


def _stationary(p, q, exponent=1):
    # Numerator of d(p / q**exponent) after a common factor is removed.
    return _roots(np.convolve(_deriv(p), q) - exponent*np.convolve(p, _deriv(q)))


def _rotation(q):
    """Homogeneous active quaternion rotation matrix: ||q||^2 R(q/||q||)."""
    x, y, z, w = q
    skew = np.array([[0., -z, y], [z, 0., -x], [-y, x, 0.]])
    return (w*w-q[:3] @ q[:3])*np.eye(3) + 2*np.outer(q[:3], q[:3]) + 2*w*skew


def _scaled_line(mid, slope, r):
    """Vector coefficients of (mid + slope*x)*r for all six legs."""
    out = np.zeros((len(mid), 4, 3))
    out[:, :3] = mid[:, None]*r[:, None]
    out[:, 1:] += slope*r[:, None]
    return out


def _candidates(u, r, p, tip, cross):
    # The leg vector is U/r and the probe relative to the bed is P. Write
    # S=U.U and Z=P.U. Evaluate both endpoints, the requested half step,
    # and all extrema of squared length (S/r²) and squared distance:
    #   bed cap: P.P, crown cap: (U-rP)²/r², line: |P x U|²/S.
    # Include the feature boundaries Z=0 and rZ=S. Extra candidates on
    # inactive pieces are harmless: always reproject onto the closed segment.
    s = _squared(u)
    z = sum(np.convolve(a, b) for a, b in zip(p.T, u.T))
    return np.array([-1., 0., 1., *_stationary(s, r, 2), *_roots(_deriv(_squared(p))),
                     *_stationary(_squared(tip), r, 2), *_stationary(_squared(cross), s),
                     *_roots(z), *_roots(np.convolve(z, r)-s)])


def sweep(left, right, bed, crown, guard):
    """Return half-step lengths, per-leg (value,tau) minima/maxima and the
    closest (distance,leg,tau,segment fraction) for a pair of unit-quat poses.
    """
    q0, q1 = left[3:7], right[3:7]
    q, dq = (q1+q0)/2, (q1-q0)/2
    r = np.array([q @ q, 2*(q @ dq), dq @ dq])
    # q+dq*x is affine, so r is positive quadratic and the rotated joint
    # numerator is quadratic. Adding the translation gives cubic U.
    u = _scaled_line((left[:3]+right[:3])/2-bed, (right[:3]-left[:3])/2, r)
    u[:, 0] += crown @ _rotation(q).T
    u[:, 1] += crown @ ((_rotation(q1)-_rotation(q0))/2).T
    u[:, 2] += crown @ _rotation(dq).T
    head = np.asarray(guard[:6], float).reshape(2, 3)
    p, dp = head.mean(axis=0)-bed, (head[1]-head[0])/2
    tip = u-_scaled_line(p, dp, r)
    cross = np.zeros((6, 5, 3))
    cross[:, :4] = np.cross(p[:, None], u)
    cross[:, 1:] += np.cross(dp, u)

    samples = np.empty((3, 6))
    low, high, nearest = [], [], []
    for i in range(6):
        t = _candidates(u[i], r, np.array([p[i], dp]), tip[i], cross[i])
        x = t[:, None]
        v = ((u[i, 3]*x+u[i, 2])*x+u[i, 1])*x+u[i, 0]
        v /= (r[2]*x+r[1])*x+r[0]
        probe = p[i]+x*dp
        sq = (v*v).sum(axis=1)
        length = np.sqrt(sq)
        samples[:, i] = length[:3]
        k, j = length.argmin(), length.argmax()
        low.append((length[k], (t[k]+1)/2))
        high.append((length[j], (t[j]+1)/2))
        # If the segment collapses, its bed endpoint remains well-defined.
        along = np.divide((probe*v).sum(axis=1), sq, out=np.zeros_like(sq), where=sq > 0)
        along = np.clip(along, 0., 1.)
        distance = np.linalg.norm(probe-v*along[:, None], axis=1)
        k = distance.argmin()
        nearest.append((distance[k], i, (t[k]+1)/2, along[k]))
    return samples, low, high, min(nearest)
