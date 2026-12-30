"""Spectral factorization and phase constraints for the spin scans.

Write A and B for the final spinor polynomials. Unitarity and the
longitudinal scan L fix |A|^2=(1+L)/2 and |B|^2=(1-L)/2. Each of these
trigonometric polynomials has reciprocal-conjugate root pairs. Selecting
one root from each pair constructs a possible factor. The transverse
polynomial 2 conj(A) B contains the B selections directly, and the A
selections reflected across the unit circle.

The imaginary part of a cross spectrum has a known square. Recovering
its sign up to a global choice per edge gives linear equations for the
differences between neighboring shots' root counts. Shared zeros can
leave discrete choices even after all the edges have been used.
"""

from itertools import product

import numpy as np
from scipy.linalg import lstsq, svd
from scipy.optimize import linear_sum_assignment


def derivative(v):
    k = v.shape[-1]
    return np.fft.ifft(np.fft.fft(v) * (1j * np.fft.fftfreq(k, 1 / k)))


def quadrature(l, h):
    # If R=m_i conj(m_j)=h+i q, then q is a real trig polynomial of
    # degree <= 2d, known via D=q^2.  Hence 2D q' - D' q = 0.
    k = len(h)
    d = (k - 1) // 8
    D = (1 - l[0] ** 2) * (1 - l[1] ** 2) - h**2
    if np.max(D) < 5.0e-14:
        return np.zeros(k)
    size = D.max()
    D = D / size
    t = np.arange(k) * (2 * np.pi / k)
    j = np.arange(1, 2 * d + 1)
    w = np.outer(t, j)
    a, b = np.cos(w), np.sin(w)
    v = np.column_stack([np.ones(k), a, b])
    dv = np.column_stack([np.zeros(k), -j * b, j * a])
    diff = derivative(D).real
    sys = 2 * D[:, None] * dv - diff[:, None] * v
    sys /= (np.maximum(D, 0)[:, None] + 1e-8) ** 0.75
    _, _, vh = svd(sys, full_matrices=False, check_finite=False)
    q = v @ vh[-1]
    # Project back to bandlimited functions, using only the sign of q.
    target = np.sqrt(np.maximum(D, 0)) * np.sign(q)
    # Weighted least squares avoids loss of precision near zeros.
    W = np.abs(target)
    coef = lstsq(W[:, None] * v, W * target, lapack_driver="gelsy", check_finite=False)[0]
    q = v @ coef
    return np.sqrt(size) * q


def round_fit(P, vel, center, lo, hi):
    # Round well-determined coefficients first, then refit. A group of
    # nearly coincident poles can otherwise spoil the whole solution.
    idx = np.arange(P.shape[1])
    ans = np.zeros_like(lo)
    remain = vel.copy()
    eps = max(np.linalg.norm(vel) * 1e-11, 1e-13)
    while len(idx):
        u, s, vh = svd(P[:, idx], full_matrices=False, check_finite=False)
        w = 1.0 / (s * s + eps * eps)
        x = vh.T @ ((s * w) * (u.T @ remain)) + center[idx]
        uncertainty = np.sqrt(w @ (vh * vh))
        take = uncertainty < 0.0001 / eps
        take[np.argmin(uncertainty)] = True
        got = idx[take]
        ans[got] = np.clip(np.rint(x[take]), lo[got], hi[got]).astype(int)
        remain -= P[:, got] @ (ans[got] - center[got])
        idx = idx[~take]
    return ans


def pair_fit(P, vel, center, lo, hi, noise):
    # Fix either a variable or a sum of two variables at a time. The
    # latter is often much better conditioned for two close roots.
    k = len(lo)
    lo, hi = lo.copy(), hi.copy()
    ans = np.zeros_like(lo)
    decoder = np.eye(k, dtype=int)
    v = vel + P @ center
    P = P.copy()
    eps = max(np.linalg.norm(vel), 0.01) * noise
    while len(lo):
        mid = (lo + hi) * 0.5
        u, s, vh = svd(P, full_matrices=False, check_finite=False)
        scale = 1.0 / (s * s + eps * eps)
        x = mid + vh.T @ ((s * scale) * (u.T @ (v - P @ mid)))
        cov = (vh.T * (scale * eps**2)) @ vh
        diag = cov.diagonal()
        sure = (diag < 0.00005) | (hi == lo)
        if not np.any(sure):
            # Estimate uncertainty in each pair sum.
            sums = diag[:, None] + diag - 2 * abs(cov)
            np.fill_diagonal(sums, np.inf)
            i, j = np.unravel_index(sums.argmin(), sums.shape)
            if sums[i, j] < diag.min() * 0.95:
                sign = 1 if cov[i, j] < 0 else -1
                y = int(
                    np.clip(
                        np.rint(x[i] + sign * x[j]),
                        lo[i] + min(sign * lo[j], sign * hi[j]),
                        hi[i] + max(sign * lo[j], sign * hi[j]),
                    )
                )
                if sign > 0:
                    lo[j] = max(lo[j], y - hi[i])
                    hi[j] = min(hi[j], y - lo[i])
                else:
                    lo[j] = max(lo[j], lo[i] - y)
                    hi[j] = min(hi[j], hi[i] - y)
                P[:, j] -= sign * P[:, i]
                decoder[:, j] -= sign * decoder[:, i]
                x[i] = lo[i] = hi[i] = y
                sure[i] = True
            else:
                sure[diag.argmin()] = True
        got = np.clip(np.rint(x[sure]), lo[sure], hi[sure]).astype(int)
        ans += decoder[:, sure] @ got
        v -= P[:, sure] @ got
        P = P[:, ~sure]
        lo, hi = lo[~sure], hi[~sure]
        decoder = decoder[:, ~sure]
    return ans


def improve_fit(P, vel, center, lo, hi, x):
    # Correct any low-cost swaps or single rounding mistakes.
    n = len(x)
    gram = P.T @ P
    diag = gram.diagonal()
    dist = diag[:, None] + diag - 2 * gram
    x = x.copy()
    for _ in range(2 * n):
        r = P @ (x - center) - vel
        grad = 2 * (P.T @ r)
        up = np.where(x < hi, grad, np.inf)
        down = np.where(x > lo, -grad, np.inf)
        scores = dist + up[:, None] + down
        i, j = np.unravel_index(scores.argmin(), scores.shape)
        a, b = (diag + up).argmin(), (diag + down).argmin()
        move = min((scores[i, j], i, j), (diag[a] + up[a], a, n), (diag[b] + down[b], n, b))
        if move[0] >= -1.0e-24:
            break
        if move[1] < n:
            x[move[1]] += 1
        if move[2] < n:
            x[move[2]] -= 1
        if np.linalg.norm(P @ (x - center) - vel) >= np.linalg.norm(r):
            if move[1] < n:
                x[move[1]] -= 1
            if move[2] < n:
                x[move[2]] += 1
            break
    return x


def repeated_roots(r, poly, values):
    """Detect multiplicity using the polynomial and its derivatives.

    Multiple zeros split into little clusters under roundoff, with
    splitting roughly the m-th root of the perturbation. After testing
    them we fit the common centers back to the original power spectrum.
    """
    n = len(r)
    if n < 2:
        return r
    distances = abs(r[:, None] - r)
    neighbors = np.argsort(distances, axis=1)
    threshold = 0.055
    if distances[np.arange(n), neighbors[:, 1]].min() > threshold:
        return r
    derivs = [poly]

    def possible(x, order):
        # Compare each residual to propagated Fourier coefficient error.
        while len(derivs) < order:
            derivs.append(np.polyder(derivs[-1]))
        z = abs(x)
        b = 1.0
        for i in range(order):
            if abs(np.polyval(derivs[i], x)) > 1.2e-14 * b * np.polyval(falling[i], z):
                return False
            b *= 2 * n - i
        return True

    falling = [np.ones(len(poly))]
    for i in range(min(2 * n - 1, 16)):
        falling.append(np.polyder(falling[-1]) / (2 * n - i))
    merged = []
    used = np.zeros(n, bool)
    for m in range(min(8, n), 1, -1):
        for row in neighbors:
            cluster = row[:m]
            if used[cluster].any():
                continue
            x = r[cluster].mean()
            spread = abs(r[cluster] - x).max()
            if spread > threshold:
                continue
            if m < n and abs(r[row[m]] - x) < 2 * spread:
                continue
            if 1 - abs(x) < 3 * spread and possible(x / abs(x), 2 * m):
                x /= abs(x)
            elif not possible(x, m):
                continue
            merged.append((x, cluster))
            used[cluster] = True
    if not merged:
        return r
    merged.extend((r[j], np.array([j])) for j in np.flatnonzero(~used))
    count = np.array([len(c) for x, c in merged])
    centers = np.array([x for x, c in merged])
    unit = abs(abs(centers) - 1) < 1e-7
    centers[unit] /= abs(centers[unit])
    z = np.exp(2j * np.pi * np.arange(len(values)) / len(values))
    for i in range(8):
        gap = z[:, None] - centers
        power = (np.abs(gap) ** 2) ** count
        p = power.prod(axis=1)
        p *= values.mean() / p.mean()
        if abs(p - values).max() < 5e-15:
            break
        J = (-2 * p[:, None] * count) / np.where(abs(gap) > 1e-15, gap, 1)
        matrix = np.column_stack([J.real, -J.imag, p])
        step = lstsq(matrix, values - p, cond=1e-12, lapack_driver="gelsy", check_finite=False)[0]
        dc = step[:-1].reshape(2, -1).T @ [1, 1j]
        if abs(dc).max() > 0.02:
            break
        centers += dc
        centers[unit] /= abs(centers[unit])
        if abs(dc).max() < 2e-15:
            break
    out = r.copy()
    for x, (_, group) in zip(centers, merged):
        out[group] = x
    return out


def select_roots(longitudinal, deg):
    # Spectra are self-reciprocal. Average the two estimates of each
    # inside-disk representative, pairing opposite roots by reflection.
    c = np.fft.fft(longitudinal) / len(longitudinal)
    nz = np.flatnonzero(np.abs(c[1 : deg + 1]) > 2e-14)
    if not len(nz):
        return 0, []
    d = nz[-1] + 1
    roots = []
    for p in (1.0, -1.0):
        a = np.r_[c[d:0:-1], c[0].real + p, c[1 : d + 1].conj()]
        r = np.roots(a)
        r = r[np.argsort(abs(r))]
        inside, out = r[:d], 1 / r[d:].conj()
        ii, jj = linear_sum_assignment(abs(inside[:, None] - out[None, :]))
        r = 0.5 * (inside[ii] + out[jj])
        roots.extend(repeated_roots(r, a, 1 + p * longitudinal))
    return d, roots


class Spectrum:
    def __init__(self, data, tol=2e-7):
        L = self.L = np.array(data["longitudinal"])
        H = self.H = np.array(data["overlap"])
        self.s, k = L.shape
        d = self.d = data["n"] - 1
        self.z = np.exp(2j * np.pi * np.arange(k) / k)
        self.R = H + 1j * np.array([quadrature(L[j : j + 2], h) for j, h in enumerate(H)])
        # Build common indices for all copies of each reciprocal root pair.
        self.deg = np.zeros(self.s, dtype=int)
        roots = []
        labels = []
        for j, l in enumerate(L):
            deg, r = select_roots(l, d)
            self.deg[j] = deg
            for i, x in enumerate(r):
                labels.append((j, int(i >= deg)))
                roots.append(x)
        roots = np.asarray(roots, complex)
        groups = []
        used = np.zeros(len(roots), bool)
        for i, x in enumerate(roots):
            if used[i]:
                continue
            group = np.where((abs(roots - x) < tol) & ~used)[0]
            used[group] = True
            groups.append(group)
        rs = np.array([roots[g].mean() for g in groups], complex)
        unit = abs(abs(rs) - 1) < 1e-7
        rs[unit] /= abs(rs[unit])
        self.r = rs
        self.counts = np.zeros((self.s, 2, len(rs)), int)
        self.local = np.broadcast_to(rs, self.counts.shape).copy()
        for i, g in enumerate(groups):
            for v in g:
                self.counts[labels[v] + (i,)] += 1
                if not unit[i]:
                    self.local[labels[v] + (i,)] = roots[v]
        # For each shot, x counts factors z-r in z^d m, as opposed
        # to 1-conj(r)z. The last variable is a possible delay of B.
        self.cap = np.column_stack((self.counts.sum(axis=1), d - self.deg))
        self.cap[:, np.where(unit)[0]] = 0
        # An empty response carries no phase information to its neighbor.
        self.blank = np.max(abs(abs(L) - 1), axis=1) < 2e-14
        self.cap[self.blank & (L.mean(axis=1) > 0)] = 0
        split = np.flatnonzero(self.blank[:-1] | self.blank[1:]) + 1
        self.blocks = np.split(np.arange(self.s), split)
        # d arg m / dt = sum (x - t/2) P_r + delay, where P_r is
        # the Poisson kernel. A cross spectrum measures a difference.
        distance2 = np.maximum(abs(self.z[:, None] - rs) ** 2, 1e-30)
        self.P = np.column_stack(((1.0 - abs(rs) ** 2) / distance2, np.ones(k)))
        self.P[:, np.where(unit)[0]] = 0
        self.models = [None] * (self.s - 1)
        self.edges = [self.edge(j) for j in range(self.s - 1)]

    def edge(self, j):
        cap = self.cap[j : j + 2]
        if self.blank[j] or self.blank[j + 1]:
            return (np.zeros_like(cap[0]),) * 2
        lo, hi = -cap[1], cap[0].copy()
        # The imaginary part may have the opposite sign. Allow both
        # signs of the measured delay until the orientations are known.
        hi[-1] = max(hi[-1], -lo[-1])
        lo[-1] = -hi[-1]
        center = (lo + hi) * 0.5
        center[-1] = 0
        idx = np.flatnonzero(hi > lo)
        r = self.R[j]
        mag = np.abs(r)
        vel = (derivative(r) * (r.conj() / np.maximum(mag, 1e-15))).imag
        P = self.P[:, idx] * mag[:, None]
        h = r.real
        if abs(r.imag).max() > 1e-6:
            # For R=h+iq=|R| exp(i phi), differentiating h gives
            # q phi' = h (log |R|)' - h'. Weight by q to suppress
            # numerical error near the zeros. This only needs sign(q).
            l = self.L[j : j + 2]
            dl = derivative(l).real
            T = 1 - l**2
            D = T.prod(axis=0) - h * h
            q = np.sign(r.imag) * np.sqrt(np.maximum(0.0, D))
            vel = q * (-h * (dl * l / np.maximum(T, 1.0e-14)).sum(axis=0) - derivative(h).real)
            P = self.P[:, idx] * (q * q)[:, None]
        norm = np.maximum(np.linalg.norm(P, axis=0), 1.0e-30)
        y = lstsq(P / norm, vel, lapack_driver="gelsy", check_finite=False)[0] / norm
        x = y + center[idx]
        xr = np.clip(np.rint(x), lo[idx], hi[idx])
        scale = max(np.max(abs(P), initial=0), 1e-25)
        P /= scale
        vel /= scale
        self.models[j] = (idx, P, vel, center[idx])
        if np.max(abs(P @ (xr - center[idx]) - vel)) > 1e-10:
            xr = round_fit(P, vel, center[idx], lo[idx], hi[idx])
        if np.linalg.norm(P @ (xr - center[idx]) - vel) > 1e-9 and len(idx):

            def quality(w):
                return np.linalg.norm(P @ (w - center[idx]) - vel)

            xr = improve_fit(P, vel, center[idx], lo[idx], hi[idx], xr)
            for noise in (1e-9, 1e-6, 1e-12, 1.0e-4):
                if quality(xr) < 1e-9:
                    break
                trial = pair_fit(P, vel, center[idx], lo[idx], hi[idx], noise)
                trial = improve_fit(P, vel, center[idx], lo[idx], hi[idx], trial)
                if quality(trial) < quality(xr):
                    xr = trial
        diff = np.zeros_like(lo)
        diff[idx] = xr.astype(int)
        return diff, (2 * center).astype(int) - diff

    def offsets(self, delta):
        # Each column is determined up to a constant common to all
        # the shots connected by nonzero transverse responses.
        base = np.vstack([np.zeros_like(delta[:1]), -delta.cumsum(axis=0)])
        free = np.zeros_like(base)
        for block in self.blocks:
            base[block] -= base[block].min(axis=0)
            free[block] = (self.cap[block] - base[block]).min(axis=0)
        return base, free

    def families(self):
        for signs in product(range(2), repeat=self.s - 1):
            delta = np.stack([e[i] for e, i in zip(self.edges, signs)])
            base, free = self.offsets(delta)
            if np.all(free >= 0):
                yield signs, base, free
