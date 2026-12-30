"""Synthesis of a bank for a given spectral factor selection."""

import math

import numpy as np


def strip(a, b):
    """Peel ticks off the polynomial pairs in reverse order.

    a,b have the Fourier coefficients along the first dimension. The
    common normalization at each stage cancels in all subsequent ratios.
    """
    u = np.empty(np.broadcast_shapes(a.shape, b.shape), complex)
    for i in range(len(u) - 1, -1, -1):
        v = b[0] / a[0]
        u[i] = v
        if i:
            a, b = a[:-1] + v.conj() * b[:-1], b[1:] - v * a[1:]
    return u


def replay(u, z):
    a = np.ones((len(u), len(z)), complex)
    b = np.zeros_like(a)
    for x in u.T[:, :, None]:
        v = z * b
        t = 1 / np.sqrt(1 + abs(x) ** 2)
        a, b = (a - x.conj() * v) * t, (x * a + v) * t
    return abs(a) ** 2 - abs(b) ** 2, 2 * a.conj() * b


def phase_align(u, spec, signs):
    l, m = replay(u, spec.z)
    h = m[:-1] * m[1:].conj()
    goal = np.where(np.array(signs)[:, None], spec.R.conj(), spec.R)
    # Rotating all controls of a shot rotates m by the same phase.
    phases = np.angle(np.einsum("ij,ij->i", goal.conj(), h))
    u = u * np.exp(1j * np.r_[0, phases.cumsum()])[:, None]
    err = max(abs(l - spec.L).max(), abs((h * np.exp(-1j * phases)[:, None]).real - spec.H).max())
    return u, err


def limits(u, w):
    t = 2 * np.arctan(abs(u.ravel()))
    return t.max(), np.convolve(np.r_[t, t[: w - 1]] ** 2, np.ones(w), "valid").max()


def indices(v, radix):
    """Convert a vector of mixed radix indices to columns of digits."""
    scale = np.r_[1, np.cumprod(radix)[:-1]]
    return v[:, None] // scale % radix


class Factor:
    def __init__(self, base, ratios, radix):
        # Small product tables make the cost per batch independent of
        # the number of factors within each table.
        self.base = base
        self.tables = []
        start = 0
        active = np.array(sorted(ratios), int)
        while start < len(active):
            end = start + 1
            size = radix[active[start]]
            while end < len(active) and size * radix[active[end]] <= 512:
                size *= radix[active[end]]
                end += 1
            ii = active[start:end]
            stride = np.r_[1, np.cumprod(radix[ii])[:-1]]
            table = np.ones((1, len(base)), complex)
            for k in ii:
                table = (ratios[k][:, None, :] * table[None, :, :]).reshape(-1, len(base))
            if not self.tables:
                table *= base
            self.tables.append((ii, stride, table))
            start = end
        if not self.tables:
            self.fixed = np.fft.fft(base) / len(base)

    def get(self, x):
        if not self.tables:
            return self.fixed[:, None]
        values = None
        for ii, stride, table in self.tables:
            idx = x[:, ii] @ stride
            if values is None:
                values = table[idx]
            else:
                values *= table[idx]
        return np.ascontiguousarray((np.fft.fft(values, axis=1) / len(self.base)).T)


class Family:
    """A bank with a fixed orientation of each overlap.

    A mixed-radix digit varies the number of inside roots at one shared
    zero. On a grid of n points each change multiplies the factor by
    (z-r)/(1-conj(r)z) or its inverse. These ratios have unit modulus,
    so a single normalization serves all choices. An n-point FFT then
    gives all coefficients without circular aliasing.
    """

    def __init__(self, spec, signs, base, free):
        self.spec, self.signs = spec, signs
        self.base = base
        columns = np.zeros_like(free)
        radices = []
        for block in spec.blocks:
            ids = np.flatnonzero(free[block[0]])
            columns[np.ix_(block, ids)] = len(radices) + np.arange(len(ids))
            radices.extend(free[block[0], ids] + 1)
        self.delay = np.where(free[:, -1] > 0, columns[:, -1], -1)
        self.radix = np.array(radices, int)
        self.total = math.prod(self.radix.tolist())
        self.n = n = spec.d + 1
        z = np.exp(2j * np.pi * np.arange(n) / n)
        self.factors = []
        start_cost = np.zeros(spec.s)
        self.min_energy = np.zeros(spec.s)
        slopes = np.zeros((len(self.radix), spec.s))
        radii = np.log(np.maximum(abs(spec.r), 1.0e-25))
        for j in range(spec.s):
            ca, cb = spec.counts[j]
            x = base[j, :-1]
            # If nearly identical A and B zeros were grouped, favor
            # the assignment with larger |A(0)|.
            ia = np.maximum(ca - x, 0)
            ib = np.maximum(x - ca, 0)
            start_cost[j] = -(ia @ radii)
            rai, rbi = spec.local[j, :, :, None]
            fia, foa = z - rai, 1 - rai.conj() * z
            fib, fob = z - rbi, 1 - rbi.conj() * z
            va = (fia ** ia[:, None] * foa ** (ca - ia)[:, None]).prod(axis=0)
            vb = (fib ** ib[:, None] * fob ** (cb - ib)[:, None]).prod(axis=0) * z ** base[j, -1]
            a0 = np.sqrt(max(1e-30, (1 + spec.L[j].mean()) * 0.5))
            b0 = np.sqrt(max(0.0, (1 - spec.L[j].mean()) * 0.5))
            scale = a0 / np.sqrt((abs(va) ** 2).mean())
            self.min_energy[j] = -np.log(scale) - np.maximum(ia - free[j, :-1], 0) @ radii
            va *= scale
            vb *= b0 / np.sqrt((abs(vb) ** 2).mean())
            ra, rb = {}, {}
            for i in np.flatnonzero(free[j]):
                k = columns[j, i]
                powers = np.arange(self.radix[k])[:, None]
                if i == len(spec.r):
                    rb[k] = z**powers
                else:
                    step_a = np.minimum(powers, ia[i])
                    if ia[i]:
                        ra[k] = (foa[i] / fia[i]) ** step_a
                        slopes[k, j] = radii[i] * min(1.0, ia[i] / free[j, i])
                    if free[j, i] > ia[i]:
                        rb[k] = (fib[i] / fob[i]) ** (powers - step_a)
            self.factors.append((Factor(va, ra, self.radix), Factor(vb, rb, self.radix)))
        self.cost = slopes.sum(axis=1)
        self.min_cost = start_cost.sum() + (self.cost * (self.radix - 1)).sum()

    def controls(self, x, j):
        if not self.spec.deg[j]:
            # For a constant scan B is just one monomial. Avoid FFT
            # leakage into empty ticks, especially for nearly pi pulses.
            level = self.spec.L[j].mean()
            magnitude = np.sqrt(max(0.0, 1.0 - level) / max(1e-30, 1.0 + level))
            u = np.zeros((self.n, len(x)), complex)
            delay = self.base[j, -1]
            if self.delay[j] >= 0:
                delay = delay + x[:, self.delay[j]]
            u[self.n - 1 - delay, np.arange(len(x))] = magnitude
            return u
        a, b = self.factors[j]
        return np.broadcast_to(strip(a.get(x), b.get(x)), (self.n, len(x)))

    def recover(self, x):
        u = np.array([self.controls(x[None, :], j)[:, 0] for j in range(self.spec.s)])
        return phase_align(u, self.spec, self.signs)

    def drives(self, x):
        return np.array([2 * np.arctan(abs(self.controls(x, j))) for j in range(self.spec.s)])
