"""Recover the spectral-factor choices compatible with adjacent scans.

A shot ends with polynomials a and b of degree at most d=n-1. Unitarity
gives |a|^2=(1+L)/2 and |b|^2=(1-L)/2 on the unit circle. For each zero
pair of either power spectrum, reflection in the circle leaves the power
unchanged. Encode a choice by the number of zeros on the inside in the
product z^d m, with m=2 conj(a) b.

The unobserved imaginary part of each complex overlap is determined up
to sign. The phase derivatives of the complex overlaps give linear
equations in the differences between adjacent shots' counts. Matching
these differences leaves only the shared counts to search.
"""

import itertools
from dataclasses import dataclass

import numpy as np
from scipy import linalg
from scipy.optimize import linear_sum_assignment

from clusters import consolidate


def project(x, degree):
    """Project the readings on their known Fourier support."""
    c = np.fft.rfft(x, axis=-1)
    c[..., degree + 1 :] = 0
    return np.fft.irfft(c, n=x.shape[-1], axis=-1)


def deriv(x):
    k = x.shape[-1]
    freq = np.rint(k * np.fft.fftfreq(k))
    return np.fft.ifft((1j * freq) * np.fft.fft(x))


def quadrature(f, df, mag):
    """Find a real trigonometric polynomial g with g^2=f, up to sign.

    f has bandwidth 4d, so the 8d+1 measurements suffice to differentiate
    it. The linear equation 2f g' - f' g = 0 has a one-dimensional kernel
    for nonzero f. Solve in a real basis, normalize and polish the square.
    """
    k = len(f)
    if np.max(f) < 5e-14:
        return np.zeros(k)
    v = np.arange(1, k // 4 + 1)
    t = (2 * np.pi / k) * np.arange(k)[:, None] * v
    si, co = np.sin(t), np.cos(t)
    basis = np.column_stack((np.ones(k), co, si))
    dbasis = np.column_stack((np.zeros(k), -v * si, v * co))
    # Weight weak sections of the scan, which otherwise get lost when
    # differentiating a quantity much smaller than the largest samples.
    mag = np.maximum(mag, 1.0e-10)
    mat = (2 * f[:, None] * dbasis - df[:, None] * basis) / mag[:, None] ** 1.5
    w = linalg.svd(mat, full_matrices=False, check_finite=False)[2][-1]
    y = basis @ w
    y *= np.sqrt(max(0, np.sum(f)) / (y @ y))
    weight = mag ** (-0.8)
    for _ in range(7):
        err = f - y * y
        if np.max(abs(err) * weight) < 3e-15:
            break
        inc = linalg.lstsq(
            (weight * 2 * y)[:, None] * basis,
            err * weight,
            cond=1e-11,
            lapack_driver="gelsy",
            check_finite=False,
        )[0]
        y += basis @ inc
        if np.max(abs(inc)) < 1e-14:
            break
    return y


def spectrum_roots(acoef):
    """One representative of each reciprocal conjugate pair, in the disk."""
    if len(acoef) == 1:
        return np.empty(0, complex)
    poly = np.r_[acoef[:0:-1].conj(), acoef]
    roots = np.roots(poly[::-1])
    seq = np.argsort(abs(roots))
    lo, hi = np.split(roots[seq], 2)
    reflected = 1 / hi.conj()
    match = linear_sum_assignment(abs(lo[:, None] - reflected))[1]
    return consolidate((lo + reflected[match]) / 2, acoef)


@dataclass
class Family:
    # In each column count the factors z-r of z^degree m (as opposed
    # to 1-conj(r) z). Column 0 counts trailing zero controls.
    base: np.ndarray
    index: np.ndarray
    upper: np.ndarray
    signs: tuple


class Bank:
    def __init__(self, data):
        self.n = data["n"]
        self.d = self.n - 1
        self.k = 8 * self.d + 1
        self.s = len(data["longitudinal"])
        self.peak = data["peak"]
        self.window = data["window"]
        self.budget = data["budget"]
        self.long = np.array(data["longitudinal"])
        self.over = np.array(data["overlap"])
        self.z = np.exp(2j * np.pi / self.k * np.arange(self.k))
        self.L = project(self.long, self.d)
        h = project(self.over, 2 * self.d)
        self.R = (1 - self.L) * (1 + self.L)
        # No transverse signal disconnects the two halves of the chain.
        self.dark = np.max(self.R, axis=1) < 5e-14
        self.cross = np.empty_like(h, complex)
        dR = -2 * self.L * deriv(self.L).real
        dh = deriv(h).real
        for i, line in enumerate(h):
            sq = self.R[i] * self.R[i + 1] - line * line
            dsq = dR[i] * self.R[i + 1] + self.R[i] * dR[i + 1] - 2 * line * dh[i]
            mag = np.sqrt(np.maximum(0, self.R[i] * self.R[i + 1]))
            g = quadrature(sq, dsq, mag)
            if np.any(abs(g) > mag + 1e-10):
                # In an almost blank region the square-root fit can miss
                # the amplitude yet still recover the signs. Enforce the
                # measured amplitude and the Fourier bandwidth alternately.
                root = np.sqrt(np.maximum(0, sq))
                for _ in range(4):
                    g = project(np.sign(g) * root, 2 * self.d)
            self.cross[i] = line + 1j * g


def integer_fit(M, y, low, high, regularization=0.0):
    """Fit bounded integer counts to a phase derivative. Column pivoting
    isolates nearly coincident zeros at the bottom of the triangular system.
    """
    if not len(low):
        return low.copy()
    if regularization:
        # In a deep spectral null several columns can be indistinguishable.
        # Apply a small ridge and put the counts with the smallest conditional
        # variance first in the back substitution. Update the covariance
        # after each choice by eliminating the corresponding row and column.
        n = len(low)
        weight = regularization * max(1.0e-13, np.linalg.norm(M, axis=0).mean())
        M = np.vstack((M, weight * np.eye(n)))
        y = np.r_[y, weight * 0.5 * (low + high)]
        R = linalg.qr(M, mode="economic", check_finite=False)[1]
        inv = linalg.solve_triangular(R, np.eye(n), check_finite=False)
        cov = inv @ inv.T
        perm = np.empty(n, int)
        for j in reversed(range(n)):
            i = perm[j] = np.argmin(np.diag(cov))
            cov -= np.outer(cov[:, i], cov[:, i]) / cov[i, i]
            cov[i, i] = np.inf
        q, r = linalg.qr(M[:, perm], mode="economic", check_finite=False)
    else:
        q, r, perm = linalg.qr(M, mode="economic", pivoting=True, check_finite=False)
    b = q.T @ y
    lo, hi = low[perm], high[perm]
    x = np.zeros_like(lo)
    for i in reversed(range(len(x))):
        rem = b[i] - r[i, i + 1 :] @ x[i + 1 :]
        if abs(r[i, i]) > 1e-12:
            x[i] = min(hi[i], max(lo[i], round(rem / r[i, i])))
    tol = 5e-9 * max(1.0, np.linalg.norm(y))
    if np.linalg.norm(r @ x - b) > tol:
        # Keep alternatives in the weakly determined directions until they
        # can be distinguished by the remaining rows.
        size = 128
        paths = np.zeros((1, len(x)), int)
        cost = np.zeros(1)
        for i in reversed(range(len(x))):
            rem = b[i] - paths[:, i + 1 :] @ r[i, i + 1 :]
            values = np.arange(lo[i], hi[i] + 1)
            err = rem[:, None] - values * r[i, i]
            total = cost[:, None] + err * err
            take = np.argsort(total, axis=None)[:size]
            src, which = np.divmod(take, len(values))
            paths = paths[src]
            paths[:, i] = values[which]
            cost = total.ravel()[take]
        x = paths[0]
    ans = np.empty_like(x)
    ans[perm] = x
    return ans


class Factors:
    def __init__(self, bank, group_tol=4e-7, cut=5e-15):
        self.bank = bank
        coeff = np.fft.rfft(bank.L) / bank.k
        deg = self.degree = np.zeros(bank.s, int)
        rows = []
        self.energy = np.empty((bank.s, 2))
        for j, c in enumerate(coeff):
            nonzero = np.flatnonzero(abs(c[1 : bank.n]) > cut)
            d = deg[j] = nonzero[-1] + 1 if len(nonzero) and not bank.dark[j] else 0
            for a, sg in enumerate((1, -1)):
                spec = sg * c[: d + 1] / 2
                spec[0] += 0.5
                self.energy[j, a] = max(spec[0].real, 0.0)
                rows.extend((root, j, a) for root in spectrum_roots(spec))
        # A shared root may occur with a different multiplicity and even
        # in the other component of a complementary shot.
        reps = [0j]
        sizes = [1]
        where = []
        for r, j, a in rows:
            dist = abs(np.asarray(reps) - r)
            pos = np.argmin(dist[1:]) + 1 if len(reps) > 1 else 0
            if not pos or dist[pos] > group_tol:
                pos = len(reps)
                reps.append(r)
                sizes.append(1)
            else:
                sizes[pos] += 1
                reps[pos] += (r - reps[pos]) / sizes[pos]
            where.append((pos, j, a))
        roots = self.roots = np.array(reps)
        self.unit = abs(roots) >= 1 - 5e-8
        roots[self.unit] /= abs(roots[self.unit])
        mult = np.zeros((2, bank.s, len(roots)), int)
        for pos, j, a in where:
            mult[a, j, pos] += 1
        self.ma, self.mb = mult
        self.total = mult.sum(axis=0)
        self.total[:, 0] = bank.d - deg
        self.total[bank.dark, 0] = 0
        self.total[:, self.unit] = 0
        # The phase derivative contributed by a pair of possible factors
        # is (1+P)/2 or (1-P)/2, where P is the Poisson kernel. In m,
        # the constants cancel the derivative of z^(-degree).
        self.P = (1 - abs(roots) ** 2) / np.maximum(1e-30, abs(bank.z[:, None] - roots) ** 2)
        self.edges = [self.edge(i) for i in range(bank.s - 1)]

    def edge(self, i):
        bank = self.bank
        if bank.dark[i] or bank.dark[i + 1]:
            return [(1, None)]
        a, b = self.total[i : i + 2]
        delta = a - b
        delta[0] = 0  # a pure delay contributes its whole count
        cols = np.flatnonzero(a + b)
        c = bank.cross[i]
        mag = abs(c)
        M = mag[:, None] * self.P[:, cols]
        y = (deriv(c) * c.conj()).imag / np.maximum(mag, 1.0e-18)
        y += M @ (delta[cols] * 0.5)
        lo, hi = -b.copy(), a.copy()
        hi[0] = max(a[0], b[0])
        lo[0] = -hi[0]
        x = np.zeros_like(a)
        x[cols] = integer_fit(M, y, lo[cols], hi[cols])
        # Conjugating c reverses every phase slope.
        if np.array_equal(delta - x, x):
            return [(1, x)]
        return [(1, x), (-1, delta - x)]

    def families(self):
        # Each edge gives differences of factor counts. For a fixed set
        # of signs their only freedom is a common integer shift per root.
        for orient in itertools.product(*self.edges):
            start = 0
            base = np.zeros_like(self.total)
            index = np.full_like(self.total, -1)
            upper = []
            for last in range(self.bank.s):
                if last < self.bank.s - 1 and orient[last][1] is not None:
                    base[last + 1] = base[last] - orient[last][1]
                    continue
                block = slice(start, last + 1)
                base[block] -= base[block].min(axis=0)
                margin = (self.total[block] - base[block]).min(axis=0)
                if np.any(margin < 0):
                    break
                free = np.flatnonzero(margin)
                index[block, free] = len(upper) + np.arange(len(free))
                upper.extend(margin[free])
                start = last + 1
            else:
                base[:, self.unit] = self.ma[:, self.unit]
                yield Family(base, index, np.array(upper, int), tuple(o[0] for o in orient))

    def joint_families(self, regularization=0.0):
        """A second fit for poorly separated spectra. Fit all edge slopes
        at once, so the two edges incident to a shot use the same counts.
        For a column present everywhere, remove a common unknown first.
        """
        b = self.bank
        if np.any(b.dark):
            return
        anchor = np.argmin(self.total, axis=0)
        small = np.min(self.total, axis=0)
        used = self.total.copy()
        used[anchor, np.arange(len(small))] = 0
        rows, cols = np.nonzero(used)
        a = np.zeros((b.s - 1, b.k, len(rows)))
        rhs = np.zeros((b.s - 1, b.k))
        offset = np.zeros_like(rhs)
        for i, c in enumerate(b.cross):
            mag = abs(c)
            M = mag[:, None] * self.P
            rhs[i] = (deriv(c) * c.conj()).imag / np.maximum(mag, 1e-18)
            half = (self.total[i] - self.total[i + 1]) * 0.5
            half[0] = 0
            offset[i] = M @ half
            a[i] = M[:, cols] * (np.equal(rows, i).astype(float) - np.equal(rows, i + 1))
        M = a.reshape(rhs.size, -1)
        lo, hi = -small[cols], self.total[rows, cols]
        for signs in itertools.product((1, -1), repeat=b.s - 1):
            y = (rhs * np.array(signs)[:, None] + offset).ravel()
            x = integer_fit(M, y, lo, hi, regularization)
            base = np.zeros_like(self.total)
            base[rows, cols] = x
            base -= base.min(axis=0)
            margin = np.min(self.total - base, axis=0)
            if margin.min() < 0:
                continue
            free = np.flatnonzero(margin)
            index = np.full_like(base, -1)
            index[:, free] = np.arange(len(free))
            base[:, self.unit] = self.ma[:, self.unit]
            yield Family(base, index, margin[free], signs)
