"""Evaluation of spectral factors, inverse pulse recurrence, and replay."""

import numpy as np


class Polynomial:
    """Tabulate independent products in small groups, then use an FFT to
    get the coefficients for a batch of different root choices.
    """

    def __init__(self, fixed, changes):
        self.n = len(fixed)
        self.blocks = []
        table = fixed[None, :]
        idx, steps = [], []
        for var, choice in changes:
            if len(table) * len(choice) > 256:
                self.blocks.append((np.array(idx), np.array(steps), table))
                table = np.ones((1, self.n), complex)
                idx, steps = [], []
            idx.append(var)
            steps.append(len(table))
            table = (choice[:, None, :] * table[None, :, :]).reshape(-1, self.n)
        if idx:
            self.blocks.append((np.array(idx), np.array(steps), table))
        else:
            self.const = np.fft.fft(fixed)[:, None] / self.n

    def coeff(self, x):
        if not self.blocks:
            return self.const
        samples = None
        for i, k, table in self.blocks:
            factor = table[x[:, i] @ k]
            if samples is None:
                samples = factor
            else:
                samples *= factor
        return (np.fft.fft(samples) / self.n).T.copy()


class Shot:
    def __init__(self, f, family, j):
        bank = f.bank
        self.n = n = bank.n
        self.deg = f.degree[j]
        base_shift = family.base[j, 0]
        var_shift = family.index[j, 0]
        z = np.exp(2j * np.pi / n * np.arange(n))
        # A factor inside z^d * conj(a) corresponds to an outside factor
        # of a. For b the correspondence is direct.
        za, zb = np.ones(n, complex), z**base_shift
        ca, cb = [], []
        if var_shift >= 0:
            p = var_shift
            cb.append((p, z ** np.arange(family.upper[p] + 1)[:, None]))
        # Log-magnitudes of a[0], b[0], b[degree] determine both ends
        # of the pulse, without running the inverse recurrence.
        log0 = np.zeros(3)
        self.logdiff = []
        for g in np.flatnonzero(f.ma[j] + f.mb[j]):
            ma, mb = f.ma[j, g], f.mb[j, g]
            r = f.roots[g]
            inside, outside = z - r, 1 - r.conjugate() * z
            count = family.base[j, g]
            xa, xb = min(ma, count), max(0, count - ma)
            za *= outside**xa * inside ** (ma - xa)
            zb *= inside**xb * outside ** (mb - xb)
            logr = np.log(max(abs(r), 1e-300))
            log0 += np.array([ma - xa, xb, mb - xb]) * logr
            p = family.index[j, g]
            if p >= 0:
                xx = count + np.arange(family.upper[p] + 1)
                da, db = np.minimum(ma, xx) - xa, np.maximum(0, xx - ma) - xb
                if da[-1]:
                    ca.append((p, (outside / inside) ** da[:, None]))
                if db[-1]:
                    cb.append((p, (inside / outside) ** db[:, None]))
                self.logdiff.append((p, np.column_stack((-da, db, -db)) * logr))
        ga = np.sqrt(max(f.energy[j, 0], 1e-30) / np.mean(abs(za) ** 2))
        gb = np.sqrt(f.energy[j, 1] / np.mean(abs(zb) ** 2))
        self.a = Polynomial(ga * za, ca)
        self.b = Polynomial(gb * zb, cb)
        self.logs = log0 + np.log([ga, max(gb, 1e-300), max(gb, 1e-300)])

    def pulses(self, x):
        """Peel the last control u=b[0]/a[0], undo its rotation and
        remove the delay in b. Both polynomials may be scaled together.
        """
        n = self.n
        a, b = self.a.coeff(x), self.b.coeff(x)
        u = np.empty((n, len(x)), complex)
        with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
            for k in reversed(range(n)):
                v = u[k] = b[0] / a[0]
                if k:
                    a, b = a[:k] + v.conj() * b[:k], b[1:] - v * a[1:]
        return u.T


def replay(U, z):
    a, b = 1.0, 0.0
    for u in U.T[..., None]:
        c = 1 / np.sqrt(1 + abs(u) ** 2)
        a, b = (a - u.conj() * (z * b)) * c, (u * a + z * b) * c
    return abs(a) ** 2 - abs(b) ** 2, 2 * a.conj() * b


def set_phases(bank, family, U):
    """The scalar phase of b rotates all controls of a shot equally.
    Fit one such angle per edge, then accumulate along the chain.
    """
    _, m = replay(U, bank.z)
    cc = m[:-1] * m[1:].conj()
    rot = 1.0
    for j, (raw, sgn) in enumerate(zip(cc, family.signs, strict=True)):
        target = bank.cross[j]
        if sgn < 0:
            target = target.conj()
        dot = np.vdot(raw, target)
        phase = np.angle(dot)
        for _ in range(4):
            fitted = raw * np.exp(1j * phase)
            slope = -fitted.imag
            delta = (slope @ (bank.over[j] - fitted.real)) / max(1e-20, slope @ slope)
            if abs(delta) > 0.25 or abs(delta) < 1e-15:
                break
            trial = (raw * np.exp(1j * (phase + delta))).real
            if np.linalg.norm(trial - bank.over[j]) >= np.linalg.norm(fitted.real - bank.over[j]):
                break
            phase += delta
        rot *= np.exp(-1j * phase)
        U[j + 1] *= rot
    return U


def passes(error):
    # Reserve a little roundoff for conversion to JSON and independent replay.
    return (error < (1.9999e-6, 1.9999e-6, 9.999e-8, 9.999e-7)).all()


def errors(bank, U):
    if not np.isfinite(U).all():
        return np.full(4, np.inf)
    L, m = replay(U, bank.z)
    h = (m[:-1] * m[1:].conj()).real
    t = 2 * np.arctan(abs(U.ravel()))
    W = sum(np.roll(t * t, i) for i in range(bank.window))
    return np.array(
        [
            abs(L - bank.long).max(),
            abs(h - bank.over).max(),
            t.max() - bank.peak,
            W.max() - bank.budget,
        ]
    )
