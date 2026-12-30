"""Recover a cyclic bank of complex spin controls from its scan archive.

For each shot, a and b are polynomials. The longitudinal data give
their powers (1+L)/2 and (1-L)/2, so the possible factors are obtained
by reflecting roots across the unit circle. Use the recovered complex
overlaps to constrain the root counts of conj(a)*b for successive shots.
Once these differences are fixed only shared roots and idle ticks
remain free. Search those choices by inverting the spin recursion and
checking the entire periodic drive. Verify the result by forward replay.
"""
import itertools
import json
import math
import sys
import time

import numpy as np
from scipy.linalg import svd, qr
from scipy.special import comb
from scipy.optimize import linear_sum_assignment


def derivative(f):
    k = len(f)
    return np.fft.irfft(np.fft.rfft(f) * (1j * np.arange(k//2 + 1)), n=k)


def quadrature(f, degree):
    """A band-limited real square root, unique up to a global sign.

    If f=q^2 then 2f q' - f' q vanishes. Use the known bandwidth
    to solve this linear identity without sign tests near the zeros.
    """
    if f.max() < 2e-12:
        return np.zeros_like(f)
    k = len(f)
    w = np.arange(1, degree+1)
    e = np.exp((2j*np.pi/k)*np.arange(k)[:, None]*w)
    de = (1j*w)*e
    t = np.column_stack([np.ones(k), e.real, e.imag])
    dt = np.column_stack([np.zeros(k), de.real, de.imag])
    h = 2*f[:, None]*dt - derivative(f)[:, None]*t
    h /= (np.maximum(abs(f), 1e-14)**.7)[:, None]
    coeff = svd(h, full_matrices=False, check_finite=False)[2][-1]
    q = t @ coeff
    q *= np.sqrt(max(0., f.sum()) / (q @ q))
    # Polish the square itself. Differentiation amplifies roundoff.
    if np.median(abs(f)) < 1.e-5*f.max():
        magnitude = np.sqrt(np.maximum(0, f))
        # Alternate the magnitude constraint with the Fourier support.
        for _ in range(12):
            a = np.fft.rfft(np.copysign(magnitude, q))
            a[degree+1:] = 0
            q = np.fft.irfft(a, n=k)
    for _ in range(8):
        err = f-q*q
        scale = max(np.sqrt(np.max(abs(err)))*.1, 1.e-8)
        dq = t @ np.linalg.lstsq((2*q[:, None])*t, err, rcond=scale)[0]
        if np.linalg.norm(f-(q+dq)**2) > np.linalg.norm(err)*1.01:
            break
        q += dq
        if abs(dq).max() < 1.e-13:
            break
    return q


def merge_multiples(raw, c):
    """Find clusters attributable to a multiple zero before spectral splitting.

    A zero of multiplicity m is a simple zero of derivative m-1. Check
    the lower derivatives as well, using the coefficient roundoff scale.
    In particular the two halves of a repeated unit zero must be
    recognized together, before separating interior and exterior roots.
    """
    dist = abs(raw[:, None]-raw)
    near = np.argsort(dist, axis=1)
    candidates = set()
    for i, ix in enumerate(near):
        for m in range(2, min(13, len(raw)+1)):
            radius = dist[i, ix[m-1]]
            if radius > .07:
                break
            if m == 2 and radius > 2e-4:
                continue
            if m < len(raw) and dist[i, ix[m]] < 1.6*radius:
                continue
            candidates.add(tuple(sorted(ix[:m])))
    used = np.zeros(len(raw), bool)
    for group in sorted(candidates, key=lambda g: -len(g)):
        ix = list(group)
        w = center = raw[ix].mean()
        m = len(ix)
        if used[ix].any() or abs(w) > 1.03:
            continue
        ks = np.arange(len(c))
        js = np.arange(m+1)[:, None]
        # Taylor coefficients in ascending powers of z-w.
        exponents = np.maximum(ks-js, 0)
        weights = comb(ks, js)
        for _ in range(4):
            v = (weights*w**exponents) @ c
            if abs(v[-1]) < 1e-25:
                break
            h = v[-2]/(m*v[-1])
            if abs(h) > .02:
                break
            w -= h
        if abs(w-center) > .002:
            continue
        p = weights*w**exponents
        error = abs(p@c) / np.sum(abs(p), axis=1)
        if np.max(error[:-1]) > 1e-13:
            continue
        if m == 2 and abs(w) < .73 and abs(raw[ix[0]]-raw[ix[1]]) > 1e-6:
            continue
        if abs(abs(w)-1) < 1e-6:
            if m % 2 or (m == 2 and abs(raw[ix[0]]-raw[ix[1]]) > 1e-7):
                continue
            w /= abs(w)
        elif abs(w) < 1:
            matched = abs(raw.conj()*w - 1).argsort()[:m]
            if set(ix).intersection(matched) or np.max(abs(raw[matched].conj()*w-1)) > .05:
                continue
            used[matched] = True
            raw[matched] = 1/w.conjugate()
        else:
            continue
        used[ix] = True
        raw[ix] = w


def refine_centers(r, coeff):
    """Polish a spectral factor against the original power samples."""
    centers, ids, mult = np.unique(r, return_inverse=True, return_counts=True)
    k = 4*len(r)+1
    z = np.exp((2j*np.pi/k)*(np.arange(k)+.37))
    target = coeff[0].real + 2*(np.polynomial.polynomial.polyval(z, coeff)-coeff[0]).real
    unit = abs(centers) > 1-1e-10
    old = np.inf
    best = r
    for _ in range(5):
        v = centers-z[:, None]
        p = np.prod(abs(v)**(2*mult), axis=1)
        p *= coeff[0].real/p.mean()
        err = target-p
        if np.linalg.norm(err) >= old:
            break
        old = np.linalg.norm(err)
        best = centers[ids]
        if old < 2e-13:
            break
        jac = 2*p[:, None]*mult/v
        jac[:, unit] *= 1j*centers[unit]
        jac = np.column_stack([jac.real, -jac[:, ~unit].imag])
        jac -= p[:, None]*(jac.sum(axis=0)/p.sum())
        step = np.linalg.lstsq(jac, err, rcond=1.e-10)[0]
        if abs(step).max() > .005:
            break
        centers[unit] *= np.exp(1j*step[:len(unit)][unit])
        centers[~unit] += step[:len(unit)][~unit] + 1j*step[len(unit):]
        if np.any(abs(centers[~unit]) >= 1):
            break
    return best


def inside_roots(coeff):
    """One member of each reciprocal-conjugate pair of spectral zeros."""
    if len(coeff) == 1:
        return np.empty(0, complex)
    c = np.r_[coeff[:0:-1].conj(), coeff]
    raw = np.roots(c[::-1])
    merge_multiples(raw, c)
    unit = abs(abs(raw)-1) < 3e-8
    if unit.sum() % 2:
        unit[:] = False
    uc = raw[unit]
    raw = raw[~unit]
    raw = raw[np.argsort(abs(raw))]
    d = len(raw)//2
    r, s = raw[:d], 1/raw[d:].conj()
    r = (r + s[linear_sum_assignment(abs(r[:, None]-s))[1]])/2
    if len(uc):
        # Pair the self-reciprocal zeros, including ones near angle pi.
        while len(uc):
            i = 1+np.argmin(abs(uc[1:]-uc[0]))
            t = uc[i]+uc[0]
            r = np.append(r, t/abs(t))
            uc = np.delete(uc, [0,i])
    unit = abs(r) > 1-5e-8
    r[unit] /= abs(r[unit])
    return refine_centers(r, coeff)


class Spectrum:
    def __init__(self, scan):
        self.mean = (1 + np.array([1., -1.])*scan.mean())/2
        self.mean = np.maximum(0., self.mean)
        c = np.fft.rfft(scan)/len(scan)
        self.d = np.flatnonzero(np.r_[True, abs(c[1:len(c)//4+1]) > 3e-14])[-1]
        self.roots = [inside_roots(np.r_[self.mean[j], sign*.5*c[1:self.d+1]])
                      for j, sign in enumerate((1, -1))]
        self.zero = self.d == 0 and self.mean.min() < 1.e-14


def root_classes(specs, n):
    """Give a shared index to equal factors, even under complementation."""
    s = len(specs)
    groups = []
    counts = []
    ids = []
    for j, spec in enumerate(specs):
        jj = []
        for side, roots in enumerate(spec.roots):
            indices = []
            for r in roots:
                if abs(r) >= 1-1.e-10:
                    indices.append(-1)
                    continue
                i = min((t for t, g in enumerate(groups)
                         if not counts[t][j, 1-side] and abs(g[0] - r) < 2.e-7),
                        key=lambda t: abs(groups[t][0] - r), default=-1)
                if i < 0:
                    i = len(groups)
                    groups.append([])
                    counts.append(np.zeros((s, 2), int))
                groups[i].append(r)
                counts[i][j, side] += 1
                indices.append(i)
            jj.append(np.array(indices, int))
        ids.append(jj)
    # Trailing idle ticks delay b by z^q. They give an extra column
    # with constant phase slope (the Poisson kernel at zero).
    rs = np.array([np.mean(g) for g in groups]+[0j])
    mult = np.zeros((s, 2, len(rs)), int)
    if counts:
        mult[:, :, :-1] = np.stack(counts, axis=-1)
    mult[:, 1, -1] = [n-1-spec.d for spec in specs]
    return rs, mult, ids


def integer_fit(m, y, lo, hi, beam=256):
    """Fit the discrete numbers of inside zeros using phase slopes."""
    x = np.linalg.lstsq(m, y, rcond=1e-11)[0]
    x = np.clip(np.rint(x), lo, hi).astype(int)
    if np.linalg.norm(m @ x - y) < 1.e-7 or not len(x):
        return x
    # Solve the correlated rounding problem, leaving a small set of
    # alternatives open when multiple zeros have nearly equal kernels.
    # Put easily determined coordinates at the back of the triangular
    # system. Order with a regularized inverse.
    n = m.shape[1]
    _, s, vt = np.linalg.svd(m, full_matrices=False)
    a = (vt.T / np.hypot(s, 1e-9)) @ vt
    # Pick the shortest row of the dual basis, then project it out.
    ix = np.arange(n)
    for i in range(n-1, -1, -1):
        j = np.argmin(np.einsum('ij,ij->i', a[:i+1], a[:i+1]))
        a[[i, j]] = a[[j, i]]
        ix[[i, j]] = ix[[j, i]]
        v = a[i] / np.linalg.norm(a[i])
        a[:i] -= (a[:i] @ v)[:, None] * v
    q, r = qr(m[:, ix], mode='economic')
    y2 = q.T @ y
    score = np.zeros(1)
    pts = np.zeros((1, n))
    for j in range(n-1, -1, -1):
        e = y2[j] - pts[:, j+1:] @ r[j, j+1:]
        choices = np.arange(lo[ix[j]], hi[ix[j]]+1)
        err = (score[:, None] + (e[:, None]-r[j, j]*choices)**2).ravel()
        keep = np.argpartition(err, min(len(err)-1, beam))[:beam]
        score = err[keep]
        pts = pts[keep // len(choices)]
        pts[:, j] = choices[keep % len(choices)]
    best = x.copy()
    best[ix] = pts[np.argmin(score)]
    return best if np.linalg.norm(m @ best - y) <= np.linalg.norm(m @ x - y) else x


def phase_difference(z, r, l0, l1, o, count0, count1, d):
    """Recover inside-count differences for one choice of quadrature."""
    q = quadrature((1-l0*l0)*(1-l1*l1) - o*o, 2*d)
    # A root r contributes (1+g_r)/2 to d(arg)/dt, where
    # g_r=(1-|r|^2)/|z-r|^2. Reflecting it changes +g_r to -g_r.
    # For a^* b the constant halves cancel and a is reflected.
    ix = np.flatnonzero(count0 + count1)
    diff = count0-count1
    diff[-1] = 0
    if not np.any(q) and not np.any(diff % 2):
        return q, diff//2
    rad = r[ix]
    kernel = (1-abs(rad)**2)/abs(z[:, None]-rad)**2
    mag = np.hypot(o, q)
    w = 1/np.maximum(mag, 1.e-4)
    m = kernel * (mag**2*w)[:, None]
    y = (o*derivative(q) - q*derivative(o))*w + .5*(m @ diff[ix])
    delta = np.zeros_like(count0)
    delta[ix] = integer_fit(m, y, -count1[ix], count0[ix])
    return q, delta


class Bank:
    def __init__(self, data):
        self.n = n = data['n']
        self.l = np.array(data['longitudinal'], dtype=float)
        self.o = np.array(data['overlap'], dtype=float)
        self.s, k = self.l.shape
        self.peak, self.budget, self.window = data['peak'], data['budget'], data['window']
        self.z = np.exp((2j*np.pi/k)*np.arange(k))
        # Equivalent profiles give the same power polynomials. Pool
        # their samples before rooting, including complementary scans.
        profiles = self.l.copy()
        for j, row in enumerate(self.l):
            signs = np.where(self.l @ row < 0, -1., 1.)[:, None]
            aligned = self.l*signs
            profiles[j] = aligned[np.max(abs(row-aligned), axis=1) < 4e-9].mean(axis=0)
        self.specs = [Spectrum(row) for row in profiles]
        self.r, self.mult, self.ids = root_classes(self.specs, n)
        self.count = self.mult.sum(axis=1)
        self.edges = []
        for j, o in enumerate(self.o):
            if self.specs[j].zero or self.specs[j+1].zero:
                self.edges.append(None)
                continue
            q, delta = phase_difference(self.z, self.r, *self.l[j:j+2], o,
                                        *self.count[j:j+2], n-1)
            shift = self.count[j] - self.count[j+1]
            shift[-1] = 0
            self.edges.append((q, delta, shift-delta))

        # Nearly coincident factors of a and b can be indistinguishable
        # in the phase data. If the two slopes cancel, placing both roots
        # outside minimizes the required total log attenuation.
        for j, edge in enumerate(self.edges):
            if edge is None:
                continue
            for k, direction in ((j, 1), (j+1, -1)):
                isolated = self.count[j]+self.count[j+1] == 1
                ia = np.flatnonzero((self.mult[k, 0] == 1) & isolated)
                ib = np.flatnonzero((self.mult[k, 1] == 1) & isolated)
                for a,b in zip(*np.nonzero(abs(self.r[ia, None]-self.r[ib]) < 2e-7)):
                    i, h = ia[a], ib[b]
                    for delta in edge[1:]:
                        if delta[i]+delta[h] == direction:
                            delta[i], delta[h] = direction, 0

    def branches(self):
        """Along each connected chain, all counts follow from the first
        shot. Intersect their allowed integer intervals, root by root."""
        options = [(0,) if e is None or np.array_equal(e[1], e[2]) else (0, 1)
                   for e in self.edges]
        for signs in itertools.product(*options):
            base = np.zeros_like(self.count)
            free = []
            start = 0
            for j in range(self.s):
                if j < self.s-1 and self.edges[j] is not None:
                    base[j+1] = base[j] - self.edges[j][1+signs[j]]
                    continue
                sl = slice(start, j+1)
                base[sl] -= np.min(base[sl], axis=0)
                cap = np.min(self.count[sl]-base[sl], axis=0)
                if np.min(cap) < 0:
                    break
                for i in np.flatnonzero(cap):
                    free.append((start, j+1, i, cap[i]))
                start = j+1
            else:
                yield signs, base, free

    def joint_branches(self):
        """Retry inconsistent edges as one integer fit.

        A zero present throughout a chain has an undetermined common
        offset. Use differences from the least-multiplicity shot for
        these columns, then restore the feasible interval of offsets.
        """
        segments = []
        start = 0
        for i in range(self.s):
            if i == self.s-1 or self.edges[i] is None:
                segments.append(slice(start,i+1))
                start = i+1
        use = self.count > 0
        low = np.zeros_like(self.count)
        for sl in segments:
            caps = self.count[sl]
            common = caps.min(axis=0)
            low[sl] = -common
            idx = np.flatnonzero(common)
            use[sl][np.argmin(caps[:,idx], axis=0),idx] = False
        which, idx = np.nonzero(use)
        z = self.z
        kernel = (1-abs(self.r)**2)/abs(z[:, None]-self.r)**2
        rows, targ, bias = [], [], []
        for j, edge in enumerate(self.edges):
            if edge is None:
                continue
            q, o = edge[0], self.o[j]
            mag = np.hypot(o,q)
            w = 1/np.maximum(mag,1.e-4)
            m = kernel*(mag**2*w)[:, None]
            count_diff = self.count[j]-self.count[j+1]
            count_diff[-1] = 0
            bias.append(.5*(m @ count_diff))
            targ.append((o*derivative(q)-q*derivative(o))*w)
            rows.append(m[:, idx]*((which == j).astype(float) - (which == j+1)))
        if not rows or not len(idx):
            return
        mat = np.vstack(rows)
        # Reversing every sign gives the reflected solution.
        options = [(0,) if e is None or not np.any(e[0]) else (0,1) for e in self.edges]
        first = next((i for i, o in enumerate(options) if len(o) > 1), 0)
        tests = []
        for signs in itertools.product(*options):
            if signs[first]:
                continue
            off = np.zeros_like(self.count)
            for j,e in enumerate(self.edges):
                if e is not None:
                    off[j+1] = off[j]-e[1+signs[j]]
            conflict = 0
            for sl in segments:
                gap = (off[sl]-self.count[sl]).max(axis=0)-off[sl].min(axis=0)
                conflict += np.maximum(gap, 0).sum()
            tests.append((conflict,signs))
        for _, signs in sorted(tests):
            polarity = [1-2*signs[j] for j,e in enumerate(self.edges) if e is not None]
            y = np.concatenate([b+p*t for b,p,t in zip(bias,polarity,targ)])
            v = integer_fit(mat, y, low[use], self.count[use], beam=512)
            for reverse in (False,True):
                key = tuple((1-t if e is not None else 0) if reverse else t
                            for t, e in zip(signs,self.edges))
                base = np.zeros_like(self.count)
                base[use] = v
                if reverse:
                    base[:, :-1] = self.count[:, :-1] - base[:, :-1]
                    base[:, -1] *= -1
                free = []
                for sl in segments:
                    x = base[sl]
                    c = self.count[sl]
                    x -= x.min(axis=0)
                    for i in np.flatnonzero((x>c).any(axis=0)):
                        pts = x[:,i,None] - np.arange(x[:,i].max()+1)
                        clipped = np.clip(pts, 0, c[:,i,None])
                        x[:,i] = clipped[:,np.argmin(((pts-clipped)**2).sum(axis=0))]
                    cap = np.min(c-x, axis=0)
                    for i in np.flatnonzero(cap):
                        free.append((sl.start,sl.stop,i,cap[i]))
                    for j in range(sl.start,sl.stop):
                        ia = np.flatnonzero((self.mult[j,0] == 1) & (cap == 0))
                        ib = np.flatnonzero((self.mult[j,1] == 1) & (cap == 0))
                        for a,b in zip(*np.nonzero(abs(self.r[ia,None]-self.r[ib]) < 2e-7)):
                            i, h = ia[a], ib[b]
                            if base[j,i]+base[j,h] == 1:
                                base[j,i],base[j,h] = 1,0
                yield key, base, free

    def drive(self, u):
        a = np.ones((self.s, len(self.z)), complex)
        b = np.zeros_like(a)
        for v in u.T:
            v = v[:, None]
            c = 1/np.hypot(1, abs(v))
            b = self.z*b
            a, b = c*(a - v.conj()*b), c*(v*a + b)
        return abs(a)**2 - abs(b)**2, 2*a.conj()*b

    def finish(self, controls, signs):
        """Fix constant shot phases, then independently check all readings."""
        u = controls.copy()
        _, m = self.drive(u)
        phase = 1.
        for j, edge in enumerate(self.edges):
            p = m[j]*m[j+1].conj()
            if edge is not None:
                target = self.o[j] + (1-2*signs[j])*1j*edge[0]
                a = np.vdot(target, p)
                if abs(a):
                    phase *= a/abs(a)
            u[j+1] *= phase
        return self.check(u), u

    def check(self, u):
        if not np.isfinite(u).all():
            return np.inf
        l, m = self.drive(u)
        o = (m[:-1]*m[1:].conj()).real
        err = max(abs(l-self.l).max(), abs(o-self.o).max())
        theta = 2*np.arctan(abs(u.ravel()))
        power = sum(np.roll(theta**2, i) for i in range(self.window))
        return max(err/2e-6, (theta.max()-self.peak)/1e-7,
                   (power.max()-self.budget)/1e-6)

    def limit_drive(self, u):
        """Keep both drive limits even if the search runs out of time."""
        mag = abs(u.ravel())
        theta = np.minimum(2*np.arctan(mag), self.peak)
        windows = (np.arange(mag.size)[:, None]+np.arange(self.window)) % mag.size
        power = (theta**2)[windows].sum(axis=1)
        shrink = np.sqrt(self.budget/np.maximum(power, 1.e-300))
        # Each tick gets at least the reduction required by every
        # window containing it, including those across the repeat seam.
        factor = np.ones_like(theta)
        np.minimum.at(factor, windows, shrink[:, None])
        new_mag = np.tan(.5*theta*factor)
        scale = np.divide(new_mag, mag, out=np.zeros_like(mag), where=mag > 0)
        return u*scale.reshape(u.shape)


def peel(a, b):
    """Undo the last rotation and remove the delay, one layer at a time.
    Coefficients are in increasing order, with batch indices last.
    """
    u = np.empty_like(a)
    for i in range(len(a)-1, -1, -1):
        v = b[0]/a[0]
        u[i] = v
        if i:
            c = 1/np.sqrt(1+v.real*v.real+v.imag*v.imag)
            # Scaling both polynomials by the same number is immaterial.
            a, b = (a[:-1]+v.conj()*b[:-1])*c, (b[1:]-v*a[1:])*c
    return u


class Family:
    """One consistent choice of overlap signs. Each free digit chooses
    how many copies of a common zero to reflect in every affected shot.
    """

    def __init__(self, bank, signs, base, free):
        self.bank, self.signs, self.base, self.free = bank, signs, base, free
        self.dims = np.array([m+1 for _, _, _, m in free], dtype=np.int64)
        self.size = math.prod(map(int, self.dims))
        # For very large disconnected spaces keep the digits directly.
        self.steps = None
        if self.size < 2**63:
            self.steps = np.cumprod(np.r_[1, self.dims[:-1]])[:len(free)]
        n = bank.n
        z = np.exp((2j*np.pi/n)*np.arange(n))
        self.samples = np.empty((bank.s, 2, n), complex)
        self.blocks = []
        start = 0
        while start < len(free):
            size = 1
            strides = []
            stop = start
            while stop < len(free) and size*self.dims[stop] <= 256:
                strides.append(size)
                size *= self.dims[stop]
                stop += 1
            self.blocks.append((slice(start, stop), np.array(strides), size))
            start = stop

        # The ratios of the first and last b coefficients to a(0) give
        # the first and last active drive magnitudes. Their logarithms
        # are affine in the digits, as is -log |a(0)|.
        self.tables = []
        loga = np.zeros((bank.s, 1+len(free)))
        logb = np.zeros_like(loga)
        logend = np.zeros_like(loga)
        for j, spec in enumerate(bank.specs):
            tables = []
            for side in range(2):
                roots = spec.roots[side]
                ids = bank.ids[j][side]
                p = np.ones(n, complex)
                rem = base[j].copy()
                logleft = logright = 0.
                for r, i in zip(roots, ids):
                    inside = i >= 0 and rem[i] > 0
                    if inside:
                        rem[i] -= 1
                    if inside == bool(side):
                        p *= z-r
                        logleft += np.log(abs(r))
                    else:
                        p *= 1-r.conjugate()*z
                        logright += np.log(abs(r))
                if side:
                    p *= z**base[j, -1]
                scale = np.sqrt(spec.mean[side]/np.mean(abs(p)**2))
                self.samples[j, side] = p*scale
                if scale > 0:
                    logscale = np.log(scale)
                    if side:
                        logb[j, 0] = logleft+logscale
                        logend[j, 0] = logright+logscale
                    else:
                        loga[j, 0] = logleft+logscale
                # Precompute products of all-pass factors in small blocks.
                # An FFT then forms the polynomial for any assignment.
                values = []
                for sl, strides, size in self.blocks:
                    table = None
                    for t, stride in enumerate(strides, sl.start):
                        a, b, i, m = free[t]
                        if not (a <= j < b and bank.mult[j, side, i]):
                            continue
                        if i == len(bank.r)-1:
                            factors = np.tile(z, (m,1))
                        else:
                            start = base[j,i]
                            rr = roots[ids == i][start:start+m, None]
                            factors = (z-rr)/(1-rr.conj()*z)
                            lr = np.log(abs(rr)).mean()
                            if side:
                                logb[j,t+1] = lr
                                logend[j,t+1] = -lr
                            else:
                                loga[j,t+1] = -lr
                                factors = factors.conj()
                        factors = np.vstack([np.ones(n), np.cumprod(factors, axis=0)])
                        digit = np.arange(size)//stride%(m+1)
                        if table is None:
                            table = factors[digit]
                        else:
                            table *= factors[digit]
                    values.append(table)
                tables.append(values)
            self.tables.append(tables)
        self.setup_bounds(loga, logb, logend)
        self.order = np.arange(bank.s)

    def setup_bounds(self, loga, logb, logend):
        bank = self.bank
        peak = min(bank.peak+2e-6, np.sqrt(bank.budget+5e-6))
        self.favor = loga[:, 1:].sum(axis=0) > 0
        self.bound = np.empty((0, len(self.free)+1))
        self.impossible = False
        if peak >= np.pi:
            return
        # -log cos(theta/2) is convex in theta^2. An upper bound on
        # its sum packs the window budget into as few ticks as possible.
        full = min(bank.window, int((bank.budget+5e-6)/(peak*peak)))
        tail = np.sqrt(max(0., (bank.budget+5e-6)-full*peak*peak))
        h = -np.log(np.cos(peak/2))
        cap = full*h
        if full < bank.window:
            cap -= np.log(np.cos(tail/2))
        upper = np.log(np.tan(peak/2))
        rows = []
        for j, spec in enumerate(bank.specs):
            if spec.zero:
                continue
            a = loga[j]
            first, last = logend[j]-a, logb[j]-a
            first[0] -= upper
            last[0] -= upper
            q, rem = divmod(spec.d+1, bank.window)
            energy = -a
            energy[0] -= q*cap + min(cap, rem*h)
            rows.extend([first, last, energy])
        total = -loga.sum(axis=0)
        total[0] -= bank.n*bank.s*cap/bank.window
        rows.append(total)
        self.bound = np.array(rows)
        low = self.bound[:, 0] + np.minimum(self.bound[:, 1:], 0) @ (self.dims-1)
        self.impossible = np.any(low > .0002)

    def digits(self, codes):
        if codes.ndim == 2:
            return codes
        return codes[:, None]//self.steps % self.dims

    def block_indices(self, codes):
        if codes.ndim == 2:
            return [codes[:, sl] @ stride for sl, stride, _ in self.blocks]
        return [codes//self.steps[sl.start] % size for sl, _, size in self.blocks]

    def shot(self, j, codes, indices=None):
        if self.bank.specs[j].zero:
            u = np.zeros((self.bank.n, len(codes)), complex)
            if self.bank.specs[j].mean[0] < .5:
                delays = np.full(len(codes), self.base[j, -1])
                for h, (s, e, i, _) in enumerate(self.free):
                    if s <= j < e and i == len(self.bank.r)-1:
                        delays += self.digits(codes)[:, h]
                theta = min(np.pi-2e-10, self.bank.peak, np.sqrt(self.bank.budget))
                u[self.bank.n-1-delays, np.arange(len(codes))] = np.tan(.5*theta)
            return u
        if indices is None:
            indices = self.block_indices(codes)
        pq = []
        for side in range(2):
            p = self.samples[j, side]
            for ix, table in zip(indices, self.tables[j][side]):
                if table is not None:
                    p = p*table[ix]
            if p.ndim == 1:
                pq.append(np.fft.fft(p)[:, None])
            else:
                pq.append(np.ascontiguousarray(np.fft.fft(p).T))
        u = peel(*np.broadcast_arrays(*pq))
        return np.broadcast_to(u, (self.bank.n, len(codes)))

    def evaluate(self, codes, details=False):
        bank = self.bank
        indices = self.block_indices(codes)
        u = np.stack([self.shot(j, codes, indices) for j in range(bank.s)])
        sq = (2*np.arctan(abs(u.reshape(-1,len(codes)))))**2
        w = bank.window
        sums = np.cumsum(np.vstack([np.zeros((1,len(codes))), sq, sq[:w-1]]), axis=0)
        power = (sums[w:]-sums[:-w])/(bank.budget+8e-7)
        sq /= (bank.peak+8e-8)**2
        score = np.maximum(sq.max(axis=0), power.max(axis=0))
        score[~np.isfinite(score)] = np.inf
        if not details:
            return score, u
        # Include all constraint violations to guide local search even
        # when a single tick remains the location of the maximum.
        p = np.maximum(sq-1, 0)
        q = np.maximum(power-1, 0)
        loss = score + np.sqrt(np.sum(p*p, axis=0) + (2/w)*np.sum(q*q, axis=0))
        loss[~np.isfinite(loss)] = np.inf
        individual = (p*p+q*q).reshape(bank.s,bank.n,-1).sum(axis=(1,2))
        self.order = np.argsort(-individual)
        return score, u, loss

    def screen(self, codes):
        """Reject failed shots early during full enumeration."""
        if len(self.bound):
            ok = (self.digits(codes) @ self.bound[:, 1:].T + self.bound[:, 0] < 2e-4)
            codes = codes[ok.all(axis=1)]
        bank = self.bank
        for j in self.order[:-1]:
            if len(codes) < 16:
                break
            u = self.shot(j, codes)
            th = 2*np.arctan(abs(u))
            good = th.max(axis=0) < bank.peak + 1.1e-7
            if good.any():
                sums = np.cumsum(np.vstack([np.zeros(len(codes)), th*th]), axis=0)
                good &= (sums[bank.window:]-sums[:-bank.window]).max(axis=0) < bank.budget+1.1e-6
            codes = codes[good]
        return codes


def model(bank, u, jacobian=False):
    """Residuals and optional analytic Jacobian of the original experiment."""
    s, n = u.shape
    z = bank.z
    k = len(z)
    a = np.ones((s,k), complex)
    b = np.zeros_like(a)
    states = []
    for v in u.T:
        v = v[:, None]
        c = 1/np.hypot(1, abs(v))
        bz = b*z
        a1, b1 = c*(a-v.conj()*bz), c*(v*a+bz)
        if jacobian:
            states.append((a, bz, a1, b1, v, c))
        a, b = a1, b1
    l = abs(a)**2-abs(b)**2
    m = 2*a.conj()*b
    o = (m[:-1]*m[1:].conj()).real
    th = 2*np.arctan(abs(u.ravel()))
    windows = (np.arange(s*n)[:,None]+np.arange(bank.window))%(s*n)
    power = (th**2)[windows].sum(axis=1)
    # Include active drive constraints when improving the scan fit.
    res = np.r_[(l-bank.l).ravel(), (o-bank.o).ravel(),
                np.maximum(0, th-bank.peak)*4, np.maximum(0, power-bank.budget)]
    if not jacobian:
        return res
    # Propagate each single-tick derivative through the suffix matrix.
    aa = np.ones_like(a)
    bb = np.ones_like(a)
    ab = np.zeros_like(a)
    ba = np.zeros_like(a)
    dl = np.empty((s,k,n,2))
    dm = np.empty((s,k,n,2), complex)
    for i in range(n-1,-1,-1):
        a0,bz,a1,b1,v,c = states[i]
        for j, dv in enumerate((1, 1j)):
            fac = (v*dv.conjugate()).real*c*c
            da = -c*dv.conjugate()*bz - fac*a1
            db = c*dv*a0 - fac*b1
            da, db = aa*da+ab*db, ba*da+bb*db
            dl[:,:,i,j] = 2*(a.conj()*da-b.conj()*db).real
            dm[:,:,i,j] = 2*(da.conj()*b+a.conj()*db)
        aa, ab = (aa+ab*v)*c, (ab-aa*v.conj())*c*z
        ba, bb = (ba+bb*v)*c, (bb-ba*v.conj())*c*z
    jac = np.zeros((len(res),2*s*n))
    for j in range(s):
        target = jac[:,j*2*n:(j+1)*2*n]
        target[j*k:(j+1)*k] = dl[j].reshape(k,-1)
        for h in (j-1, j+1):
            if 0 <= h < s:
                off = (s+min(j,h))*k
                target[off:off+k] = (dm[j].reshape(k,-1)*m[h,:,None].conj()).real
    mag = abs(u.ravel())
    dt = u.ravel()*2/((1+mag**2)*np.maximum(mag,1.e-30))
    for i in np.flatnonzero(th > bank.peak):
        jac[i-2*s*n,2*i:2*i+2] = 4*dt[i].real,4*dt[i].imag
    for i in np.flatnonzero(power > bank.budget):
        js = windows[i]
        part = 2*th[js]*dt[js]
        jac[i-s*n,2*js] = part.real
        jac[i-s*n,2*js+1] = part.imag
    return res, jac


def polish(bank, u, deadline, steps=28):
    """Damped Gauss-Newton correction for ill-conditioned factorization."""
    rate = 1.e-5
    for _ in range(steps):
        if time.monotonic() >= deadline:
            break
        res, jac = model(bank, u, True)
        if abs(res).max() < 1.8e-6 and bank.check(u) < .95:
            break
        cost = res @ res
        h = jac.T @ jac
        rhs = -(jac.T @ res)
        diag = np.diag_indices(len(h))
        base = h[diag].copy()
        for _ in range(8):
            h[diag] = base + rate*np.maximum(base, .001)
            try:
                step = np.linalg.solve(h, rhs)
            except np.linalg.LinAlgError:
                rate *= 8
                continue
            v = u + (step[::2]+1j*step[1::2]).reshape(u.shape)
            rv = model(bank,v)
            if rv@rv < cost:
                u = v
                rate = max(rate*.16, 1.e-13)
                break
            rate *= 8
        else:
            break
    return u


class Search:
    def __init__(self, family, rng):
        self.f = family
        self.rng = rng
        self.best = np.inf
        self.closest = (np.inf, None)
        self.elite = None
        self.cursor = 0

    def test(self, codes, details=False):
        f = self.f
        values = f.evaluate(codes, details)
        score, u = values[:2]
        i = np.argmin(score)
        if score[i] < self.best or score[i] <= 1:
            self.best = min(self.best, score[i])
            val, p = f.bank.finish(u[:, :, i], f.signs)
            if val < self.closest[0]:
                self.closest = val, p
            if val < .99999:
                return p, None
            # A different assignment may have a better-conditioned
            # factorization even though its drive score is slightly worse.
            if score[i] <= 1:
                feasible = np.flatnonzero(score <= 1)
                for j in feasible[::max(1, len(feasible)//4)][:4]:
                    if j == i:
                        continue
                    val, p = f.bank.finish(u[:, :, j], f.signs)
                    if val < self.closest[0]:
                        self.closest = val, p
                    if val < .99999:
                        return p, None
        return None, (values[2] if details else score)

    def enumerate(self, limit, deadline):
        stop = min(self.f.size, self.cursor+limit)
        while self.cursor < stop and time.monotonic() < deadline:
            end = min(self.cursor+1024, stop)
            codes = np.arange(self.cursor, end)
            self.cursor = end
            if self.f.size > 32768:
                codes = self.f.screen(codes)
            if len(codes):
                result, _ = self.test(codes)
                if result is not None:
                    return result
        return None

    def refine(self, deadline, steps):
        val, p = self.closest
        if p is not None and val > .99999 and time.monotonic() < deadline:
            p = polish(self.f.bank, p, deadline, steps)
            val = self.f.bank.check(p)
            if val < self.closest[0]:
                self.closest = val,p
            if val < .99999:
                return p
        return None

    def initial(self, count):
        f, rng = self.f, self.rng
        # When a root occurs in a, reflecting it out increases |a(0)|
        # and reduces the total required attenuation.
        m = count*4 if f.favor.any() else count
        x = rng.integers(f.dims, size=(m,len(f.dims)))
        if f.favor.any():
            bias = rng.random((m,1))**.55
            bias[:m//4] = 1
            bias[-m//4:] = 0
            x = np.where(f.favor & (rng.random(x.shape) < bias), f.dims-1, x)
        if len(f.bound):
            bad = np.maximum(x @ f.bound[:, 1:].T + f.bound[:, 0], 0.)
            penalty = np.sum(bad*bad, axis=1)
            x = x[np.argsort(penalty+rng.random(m)*.001)[:count]]
        x = x[:count]
        x[:2] = [f.dims-1, np.zeros_like(f.dims)]
        return x

    def evolve(self, deadline, rounds=16):
        # Nearby choices share almost all of their factors. Try mutations
        # at several distances along with crossovers between good banks.
        f, rng = self.f, self.rng
        batch = 768
        x = self.initial(batch)
        dim = len(f.dims)
        if self.elite is not None and rng.random() < .65:
            x[2:10] = self.elite[:8]
        survivors = None
        for step in range(rounds):
            if time.monotonic() >= deadline:
                break
            if f.size < 2**63:
                codes = np.unique(x @ f.steps)
            else:
                codes = x
            result, loss = self.test(codes, details=True)
            if result is not None:
                return result
            x = f.digits(codes)
            if survivors is not None:
                x = np.vstack([survivors,x])
                loss = np.r_[fitness,loss]
            order = np.argsort(loss)
            if f.size < 2**63:
                _, distinct = np.unique(x[order] @ f.steps, return_index=True)
                order = order[np.sort(distinct)]
            order = order[:80]
            survivors, fitness = x[order], loss[order]
            if len(survivors) >= 8:
                self.elite = survivors
            choice = (len(survivors)*rng.random(batch)**2).astype(int)
            x = survivors[choice]
            part = batch//3
            other = survivors[rng.integers(len(survivors), size=part)]
            x[:part] = np.where(rng.random((part,dim)) < .5, other, x[:part])
            rates = (1+5*rng.random((batch,1))**2)/dim
            rates[:part] *= .45
            changes = rng.random(x.shape) < rates
            changes[np.arange(part,batch),rng.integers(dim,size=batch-part)] = True
            if np.all(f.dims == 2):
                x ^= changes
            else:
                x = (x + changes*rng.integers(1,f.dims,size=x.shape))%f.dims
        return None


def solve(data, seconds=111):
    deadline = time.monotonic()+seconds
    bank = Bank(data)
    rng = np.random.default_rng(37073)
    choices = [Search(Family(bank, *branch), rng) for branch in bank.branches()]
    if not choices:
        choices = [Search(Family(bank, *branch), rng) for branch in bank.joint_branches()]
    choices.sort(key=lambda search: (search.f.impossible, search.f.size))
    active = []
    for search in choices:
        if search.f.size <= 32768:
            result = search.enumerate(32768, deadline)
        else:
            result = search.evolve(deadline, 2)
            if not search.f.impossible:
                active.append(search)
        if result is not None:
            return result
    for search in sorted(choices, key=lambda s: s.closest[0]):
        if search.closest[0] < 2e5:
            result = search.refine(deadline, 48)
            if result is not None:
                return result
    active.sort(key=lambda s: s.best)
    for search in active:
        result = search.evolve(deadline)
        if result is not None:
            return result
    # Allow time to polish candidates when root finding loses precision.
    end_search = deadline - min(10., seconds*.12)
    while active and time.monotonic() < end_search:
        for search in active:
            if search.f.size <= 2**25:
                result = search.enumerate(196608, end_search)
            else:
                result = search.evolve(end_search)
            if result is not None:
                return result
        active = [s for s in active if s.cursor < s.f.size]
    # Revisit the best starting points in increasing iteration budgets.
    for steps in (160, 640, 1600):
        for search in sorted(choices, key=lambda s: s.closest[0]):
            result = search.refine(deadline, steps)
            if result is not None:
                return result
    # No verified combination within the available time. Compare the
    # residuals again after enforcing the drive limits on each finalist.
    limited = (bank.limit_drive(s.closest[1]) for s in choices if s.closest[1] is not None)
    return min(limited, key=bank.check)


if __name__ == '__main__':
    result = solve(json.load(sys.stdin))
    json.dump(np.stack([result.real, result.imag], axis=-1).tolist(), sys.stdout, allow_nan=False)
