"""Recover finite spin rotations from longitudinal scans and cross terms.

The final spinor is a polynomial pair A, B with |A|² + |B|² = 1.
The two powers are fixed by the longitudinal reading. Factor them,
keeping the choice of side of the circle for each reciprocal zero pair.
Neighboring overlaps give integer differences of the choices. Search
the remaining choices against the cyclic limits and strip the selected
polynomials into controls. Verify the result in the original scan domain.
"""

import itertools
import json
import sys
import time

import numpy as np
from scipy.linalg import cho_factor, cho_solve
from scipy.optimize import linear_sum_assignment


def coeff(x, d):
    """Laurent coefficients, ordered from -d to d."""
    c = np.fft.fft(x) / len(x)
    return np.r_[c[len(c) - d :], c[: d + 1]]


def evaluate(c, n, derivative=False):
    d = len(c) // 2
    if derivative:
        c = c * (1j * np.arange(-d, d + 1))
    return np.fft.ifft(np.r_[c[d:], np.zeros(n - len(c)), c[:d]]) * n


def quadrature(l, h, r):
    # Y = Im(M1 conj(M2)). The data determine Q = Y^2. Since Y is
    # bandlimited, Q' Y - 2 Q Y' = 0 is a *linear* homogeneous system.
    # Sampling above the bandwidth of that identity avoids any sign
    # tracking at zeros (which can have arbitrary multiplicity).
    n = len(r)
    d = (n - 1) // 4
    q = (1 - l * l) * (1 - h * h) - r * r
    if np.max(q) < 1.0e-13:
        return np.zeros(n)
    c = coeff(q, 2 * d)
    k = 6 * d + 1
    Q = evaluate(c, k).real
    Qp = evaluate(c, k, True).real
    j = np.arange(1, d + 1)
    z = np.exp(2j * np.pi / k * np.outer(np.arange(k), j))
    B = np.c_[np.ones(k), z.real, z.imag]
    Bp = np.c_[np.zeros(k), -z.imag * j, z.real * j]
    mat = Qp[:, None] * B - (2 * Q)[:, None] * Bp
    mat /= (np.hypot(Q, Qp / d)[:, None] + 1.0e-13) ** 0.60
    v = np.linalg.svd(mat, full_matrices=False)[2][-1]
    y = B @ v
    y *= np.sqrt(max(q.mean(), 0) / np.mean(y * y))
    for _ in range(6):
        res = Q - y * y
        if np.max(np.abs(res)) < 3.0e-15:
            break
        y += B @ np.linalg.lstsq((2 * y)[:, None] * B, res, rcond=None)[0]
    return evaluate(coeff(y, d), n).real


def factor_roots(c):
    """One representative inside the disk from each reciprocal pair."""
    d = len(c) // 2
    if not d:
        return []
    z = np.roots(c[::-1])
    idx = np.argsort(np.abs(z))
    a = z[idx[:d]]
    b = 1 / z[idx[d:]].conj()
    b = b[linear_sum_assignment(np.abs(a[:, None] - b))[1]]
    roots = (a + b) / 2
    # Multiple roots can split under tiny perturbations of the scan.
    # Estimate the uncertainty of their positions from the derivative.
    dp = np.polyval(np.polyder(c[::-1]), a)
    radii = 8.0e-14 / np.maximum(np.abs(dp), 1.0e-12)
    radii = np.clip(radii, 1.0e-8, 0.048)
    return list(zip(roots, radii))


def grouped_roots(c):
    # Estimate multiplicities before refining split roots. Fit the
    # nonnegative scan with factors 1 - x cos(t) - y sin(t). In these
    # coordinates even a double zero on the circle is regular.
    rt = factor_roots(c)
    if not rt:
        return []
    groups = []
    for r, t in rt:
        # At high degree many simple interior roots can also have
        # small derivatives. Preserve those as separate choices.
        if abs(r) < 0.6 and len(rt) > 20:
            t = min(t, 4.0e-7)
        for g in groups:
            if any(abs(r - x) < min(t, h) for x, h in g):
                g.append((r, t))
                break
        else:
            groups.append([(r, t)])
    mult = np.array([len(g) for g in groups])
    if np.max(mult) == 1 and all(abs(r) < 0.99995 for r, t in rt):
        return [(r, 1) for r, t in rt]
    u = np.array([np.mean([(x + 1 / x.conjugate()) * 0.5 for x, _ in g]) for g in groups])
    rho = 1 / u.conj()
    K = 2 * len(c) + 1
    z = np.exp(2j * np.pi * (np.arange(K) + 0.25379) / K)
    data = evaluate(
        c * np.exp(2j * np.pi * 0.25379 / K * (np.arange(len(c)) - len(c) // 2)), K
    ).real
    data /= data.mean()
    for _ in range(10):
        fac = 1 - (z[:, None] * rho.conj()).real
        y = np.prod(fac**mult, axis=1)
        y /= y.mean()
        d = -y[:, None] * mult * z[:, None] / np.where(fac != 0, fac, 1)
        d -= y[:, None] * d.mean(axis=0)
        jac = np.c_[d.real, d.imag]
        step = np.linalg.lstsq(jac, data - y, rcond=1.0e-11)[0]
        if np.max(abs(step)) > 0.1:
            break
        rho += step[: len(rho)] + 1j * step[len(rho) :]
        if np.max(abs(step)) < 2.0e-14:
            break
    if np.max(abs(y - data)) > 1.0e-11 or np.max(abs(rho)) > 1 + 1.0e-8:
        return [(r, 1) for r, t in rt]
    unit = 1 - abs(rho) < 5.0e-10
    root = rho / (1 + np.sqrt(np.maximum(0.0, 1 - abs(rho) ** 2)))
    root[unit] = rho[unit] / abs(rho[unit])
    return list(zip(root, mult))


def spectral_groups(L):
    # A and B have equal effective span. A has a nonzero constant
    # coefficient. B may also have a monomial delay.
    d = (L.shape[1] - 1) // 8
    s = len(L)
    degrees = []
    entries = []
    for j, reading in enumerate(L):
        f = coeff(reading, d)
        nz = np.flatnonzero(abs(f[d + 1 :]) > 5.0e-15)
        e = int(nz[-1] + 1) if len(nz) else 0
        degrees.append(e)
        for kind in (0, 1):
            c = f[d - e : d + e + 1].copy()
            c[e] += 1 - 2 * kind
            for r, m in grouped_roots(c):
                entries.append((r, m, j, kind))
    centers = []
    data = []
    for r, m, j, b in entries:
        for i, x in enumerate(centers):
            if abs(r - x) < 1.0e-7 and data[i][j, 1 - b] == 0:
                break
        else:
            i = len(centers)
            centers.append(r)
            data.append(np.zeros((s, 2), int))
        cnt = data[i].sum()
        data[i][j, b] += m
        centers[i] = (centers[i] * cnt + r * m) / (cnt + m)
    # Last column represents the delay of B.
    ab = np.zeros((s, len(data) + 1, 2), int)
    if data:
        ab[:, :-1] = np.stack(data, axis=1)
    ab[:, -1, 1] = d - np.array(degrees)
    ab[np.max(abs(L - 1), axis=1) < 1.0e-14, -1, 1] = 0
    return np.r_[np.array(centers, complex), 0j], ab


def discrete_lstsq(A, y, lb, ub, regularization=None, polish=True):
    # Solve first for those coefficients that are well determined at
    # the current noise level. Refitting after each rounding pass resolves
    # much smaller differences between nearly co-located zeros.
    x = np.zeros(len(lb), int)
    active = np.arange(len(lb))
    while len(active):
        u, s, vh = np.linalg.svd(A[:, active], full_matrices=False)
        center = 0.5 * (lb[active] + ub[active])
        diff = y - A @ x - A[:, active] @ center
        projection = u.T @ diff
        noise = max(5.0e-13, np.linalg.norm(diff - u @ projection))
        noise = min(noise, 0.001) if regularization is None else regularization
        step = vh.T @ ((s * projection) / (s * s + noise**2))
        sol = center + step
        rn = np.clip(np.rint(sol), lb[active], ub[active]).astype(int)
        uncertainty = np.linalg.norm(vh.T * (noise / np.hypot(s, noise)), axis=1)
        score = (0.5 - abs(sol - rn)) / np.maximum(uncertainty, 1.0e-30)
        keep = score > max(3.0, 1.0e-4 * score.max())
        if not np.any(keep):
            keep[np.argmax(score)] = True
        x[active[keep]] = rn[keep]
        active = active[~keep]
    # Clean up the discrete solution using simultaneous changes in
    # two entries. This also handles an exchange of nearby roots.
    resid = y - A @ x
    if polish and len(x) and np.linalg.norm(resid) > 2.0e-9:
        gram = A.T @ A
        diag = gram.diagonal()
        for _ in range(50):
            corr = A.T @ resid
            gain = np.inf
            for i in (-1, 1):
                a = diag - 2 * i * corr
                a[(x + i < lb) | (x + i > ub)] = np.inf
                ii = a.argmin()
                if a[ii] < gain:
                    gain = a[ii]
                    move = [(ii, i)]
                for j in (-1, 1):
                    if i < j:
                        continue
                    b = diag - 2 * j * corr
                    b[(x + j < lb) | (x + j > ub)] = np.inf
                    delta = a[:, None] + b + 2 * i * j * gram
                    np.fill_diagonal(delta, np.inf)
                    val = delta.min()
                    if val < gain:
                        ii, jj = np.unravel_index(delta.argmin(), delta.shape)
                        gain = val
                        move = [(ii, i), (jj, j)]
            if gain >= -1.0e-13:
                break
            for idx, direction in move:
                x[idx] += direction
                resid -= direction * A[:, idx]
    return x


def edge_difference(C, roots, m):
    # Inside factor z-r and outside factor 1-conj(r) z have the same
    # modulus on the circle. Their phase derivatives differ by the
    # Poisson kernel P_r. Let t be the inside counts of z^d M.
    # Then arg(M)' = delay + sum_r (t_r - m_r/2) P_r.
    # C determines differences of these counts across the edge.
    n = len(C)
    total = m[0] + m[1]
    active = (total > 0) & (abs(roots) < 1 - 1.0e-9)
    delta = np.zeros(len(roots), int)
    if not active.any():
        return delta
    x = roots[active]
    z = np.exp(2j * np.pi * np.arange(n) / n)
    P = (1 - abs(x) ** 2) / abs(z[:, None] - x) ** 2
    Cp = evaluate(coeff(C, (n - 1) // 4), n, True)
    # Weight by |C| to avoid dividing by small magnitudes.
    v = (Cp * np.exp(-1j * np.angle(C))).imag
    D = abs(C[:, None]) * P
    weight = np.minimum(1.0, abs(C) * 20.0)
    D *= weight[:, None]
    v *= weight
    offset = (m[0] - m[1]) * 0.5
    offset[-1] = 0
    # The sign of C's quadrature may reverse the relative delay.
    lb, ub = -m[1].copy(), m[0].copy()
    ub[-1] = max(m[:, -1])
    lb[-1] = -ub[-1]
    delta[active] = discrete_lstsq(D, v + D @ offset[active], lb[active], ub[active])
    return delta


def shot_blocks(L):
    disconnected = np.max(abs(L - 1), axis=1) < 1.0e-14
    start = 0
    for i in range(1, len(L)):
        if disconnected[i - 1] or disconnected[i]:
            yield slice(start, i)
            start = i
    yield slice(start, len(L))


def joint_differences(sp, regularization):
    # In a poorly conditioned scan, two edges can disagree on a count in
    # their shared shot. Fit all edges together for the most consistent
    # orientations. Eliminate one redundant variable for each root that
    # occurs in every shot.
    m = sp.m.copy()
    m[:, sp.unit] = 0
    shared = m.min(axis=0) > 0
    k = sp.L.shape[1]
    n = sp.s
    r = sp.roots
    z = np.exp((2j * np.pi / k) * np.arange(k))
    P = (1 - abs(r) ** 2) / np.maximum(abs(z[:, None] - r) ** 2, 1.0e-30)
    P[:, sp.unit] = 0
    variables = m > 0
    variables[0, shared] = False
    ii, gg = np.nonzero(variables)
    a = np.zeros(((n - 1) * k, len(ii)))
    bias = np.zeros((n - 1, k))
    target = np.zeros_like(bias)
    for j, c in enumerate(sp.C):
        scale = np.minimum(1.0, abs(c) * 20.0)
        cp = evaluate(coeff(c, (k - 1) // 4), k, True)
        target[j] = scale * (cp * np.exp(-1j * np.angle(c))).imag
        D = (scale * abs(c))[:, None] * P
        mult = m[j] - m[j + 1]
        mult[-1] = 0
        bias[j] = D @ (mult * 0.5)
        a[j * k : (j + 1) * k] = D[:, gg] * ((ii == j).astype(float) - (ii == j + 1))
    ub = m[ii, gg]
    lb = -m[0, gg] * shared[gg]
    guesses = []
    for signs in itertools.product(*[range(len(e)) for e in sp.edge]):
        edges = np.array([e[t] for e, t in zip(sp.edge, signs)])
        offsets = np.vstack((np.zeros_like(m[0]), -np.cumsum(edges, axis=0)))
        mismatch = np.maximum(0, (-offsets).max(axis=0) - (m - offsets).min(axis=0)).sum()
        guesses.append((mismatch, signs))
    for mismatch, signs in sorted(guesses):
        if mismatch > min(guesses)[0] + 4:
            break
        y = (bias + (1 - 2 * np.array(signs)[:, None]) * target).ravel()
        q = np.zeros_like(m)
        if regularization == "rounded":
            # A small local improvement of the slope fit can choose
            # a worse allocation for a cluster near the unit circle.
            q[ii, gg] = discrete_lstsq(a, y, lb, ub, polish=False)
        else:
            q[ii, gg] = discrete_lstsq(a, y, lb, ub, regularization)
        yield q


class Spectra:
    def __init__(self, request):
        self.L = L = np.asarray(request["longitudinal"], dtype=float)
        self.R = R = np.asarray(request["overlap"], dtype=float)
        self.n = request["n"]
        self.s = len(L)
        self.peak = request["peak"]
        self.window = request["window"]
        self.budget = request["budget"]
        self.roots, self.ab = spectral_groups(L)
        self.unit = abs(self.roots) > 1 - 1.0e-9
        self.m = self.ab.sum(axis=-1)
        self.C = np.array([r + 1j * quadrature(l, h, r) for l, h, r in zip(L, L[1:], R)])
        self.blocks = list(shot_blocks(L))
        self.edge = []
        for j, c in enumerate(self.C):
            m = self.m[j : j + 2]
            if np.max(abs(c)) < 1.0e-14:
                self.edge.append([np.zeros_like(m[0])])
                continue
            diff = edge_difference(c, self.roots, m)
            opp = m[0] - m[1] - diff
            opp[-1] = -diff[-1]
            opp[self.unit] = 0
            self.edge.append([diff] if np.array_equal(diff, opp) else [diff, opp])

    def branches(self, joint=False, regularization=None):
        # Each sign choice gives pairwise count differences. Intersect
        # all the intervals 0 <= t_j <= m_j along the path of shots.
        if joint:
            candidates = joint_differences(self, regularization)
        else:
            candidates = (
                np.vstack([np.zeros_like(self.m[0]), -np.cumsum(edges, axis=0)])
                for edges in itertools.product(*self.edge)
            )
        for offsets in candidates:
            high = np.empty_like(offsets)
            free = []
            for block in self.blocks:
                a = offsets[block]
                lo = (-a).max(axis=0)
                hi = (self.m[block] - a).min(axis=0)
                if np.any(hi < lo):
                    break
                high[block] = a + hi
                for g in np.flatnonzero((hi > lo) & ~self.unit):
                    free.extend([(block, g)] * int(hi[g] - lo[g]))
            else:
                yield high, free


def replay(u):
    n = u.shape[1]
    k = 8 * (n - 1) + 1
    z = np.exp(2j * np.pi / k * np.arange(k))
    a, b = 1, 0
    for t in u.T:
        v = t[:, None]
        norm = np.sqrt(1 + abs(v) ** 2)
        a, b = (a - v.conj() * z * b) / norm, (v * a + z * b) / norm
    return abs(a) ** 2 - abs(b) ** 2, 2 * a.conj() * b


def align(spec, u):
    # An independent constant phase of each shot changes no drive
    # loads. Fit these phases successively using the real overlaps.
    L, M = replay(u)
    worst = np.max(abs(L - spec.L))
    phase = 1.0
    for j, r in enumerate(spec.R):
        c = M[j] * M[j + 1].conj()
        fit = np.stack((c.real, -c.imag), axis=1)
        v = np.linalg.lstsq(fit, r, rcond=1.0e-8)[0]
        candidates = [np.arctan2(v[1], v[0])]
        for target in (spec.C[j], spec.C[j].conj()):
            candidates.append(np.angle(np.vdot(c, target)))
        er, t = min((np.max(abs((c * np.exp(1j * t)).real - r)), t) for t in candidates)
        phase *= np.exp(-1j * t)
        u[j + 1] *= phase
        worst = max(worst, er)
    return u, worst


def inverse(a, b):
    # Strip off one rotation at a time, using both ends of the
    # polynomials to estimate the direction of the constant vector.
    n = len(a)
    result = np.empty(n, complex)
    for k in range(n - 1, -1, -1):
        v = b[0] * a[0].conj()
        diff = abs(a[0]) ** 2 - abs(b[0]) ** 2
        if k:
            v -= b[-1] * a[-1].conj()
            diff += abs(b[-1]) ** 2 - abs(a[-1]) ** 2
        t = 0.5 * np.arctan2(2 * abs(v), diff)
        direction = v / abs(v) if v != 0 else 1
        result[k] = np.tan(t) * direction
        c, s = np.cos(t), np.sin(t) * direction
        a, b = c * a[:-1] + s.conjugate() * b[:-1], c * b[1:] - s * a[1:]
    return result


def loads(theta, spec):
    flat = theta.reshape((-1, spec.s * spec.n))
    p = flat.max(axis=1)
    w = spec.window
    energy = np.cumsum(np.concatenate([flat[:, -w:], flat], axis=1) ** 2, axis=1)
    windows = energy[:, w:] - energy[:, :-w]
    return p, windows.max(axis=1)


class Bank:
    def __init__(self, spec, high, free):
        self.spec = spec
        free = free.copy()
        high = high.copy()
        # Deep roots of A and B can almost coincide. In that case two
        # opposite allocations can be indistinguishable within tolerance.
        # Include both in the drive search, then check by exact replay.
        swaps = {}
        swap_tol = 1.0e-7
        for j in range(spec.s):
            singles = (spec.m.sum(axis=0) == 1) & (spec.m[j] == 1)
            a_idx = np.flatnonzero(singles & spec.ab[j, :, 0].astype(bool))
            b_idx = np.flatnonzero(singles & spec.ab[j, :, 1].astype(bool))
            dist = np.abs(spec.roots[a_idx, None] - spec.roots[b_idx])
            for gi, hi in zip(*linear_sum_assignment(np.minimum(dist, 2 * swap_tol))):
                g, h = a_idx[gi], b_idx[hi]
                if dist[gi, hi] >= swap_tol:
                    continue
                if high[j, h] + high[j, g] == 1:
                    high[j, g], high[j, h] = 1, 0
                    swaps[len(free)] = h
                    free.append((slice(j, j + 1), g))
        self.bits = len(free)
        self.free = free
        s, n = spec.s, spec.n
        z = np.exp(2j * np.pi / n * np.arange(n))
        # Search on an n-point grid. Multiplication of unit modulus
        # factors on this grid avoids ill-conditioned polynomial division.
        roots = spec.roots
        inside = z - roots[:, None]
        outside = 1 - z * roots[:, None].conj()
        self.base = np.ones((s, 2, n), complex)
        for j in range(s):
            for b in (0, 1):
                x = self.base[j, b]
                for g in np.flatnonzero(spec.ab[j, :, b]):
                    m = spec.ab[j, g, b]
                    t = high[j, g]
                    if b == 0:
                        t = m - t
                    x *= inside[g] ** t * outside[g] ** (m - t)
                power = (1 + (1 - 2 * b) * spec.L[j].mean()) / 2
                x *= np.sqrt(max(power, 0) / np.mean(abs(x) ** 2))
        self.changes = np.ones((s, 2, self.bits, n), complex)
        for k, (block, g) in enumerate(free):
            for j in range(block.start, block.stop):
                if spec.ab[j, g, 1] > 0:
                    self.changes[j, 1, k] = outside[g] / inside[g]
                else:
                    self.changes[j, 0, k] = inside[g] / outside[g]
                    if k in swaps:
                        h = swaps[k]
                        self.changes[j, 1, k] = inside[h] / outside[h]

    def pulses(self, bits):
        f = self.base * self.changes[:, :, bits.astype(bool)].prod(axis=2)
        coeffs = np.fft.fft(f) / self.spec.n
        u = np.asarray([inverse(a, b) for a, b in coeffs])
        return align(self.spec, u)


def series(base, changes):
    """Product tables for groups of eight independent root choices."""
    tables = []
    for i in range(0, len(changes), 8):
        part = changes[i : i + 8]
        if np.any(part != 1):
            t = np.ones((1, len(base)), complex)
            for fac in part:
                t = np.vstack((t, t * fac))
            tables.append((i // 8, t))
    if not tables:
        return np.fft.fft(base)[:, None]
    idx, t = tables[0]
    tables[0] = idx, t * base
    return tables


def polynomials(table, packed):
    if isinstance(table, np.ndarray):
        return table
    i, t = table[0]
    y = t[packed[:, i]]
    for i, t in table[1:]:
        y *= t[packed[:, i]]
    return np.fft.fft(y).T.copy()


def angle_batch(tables, packed):
    """Peel many candidate pairs, omitting the common normalizations."""
    a, b = [polynomials(table, packed) for table in tables]
    n = len(a)
    out = np.empty((n, len(packed)))
    for k in range(n - 1, -1, -1):
        u = b[0] / a[0]
        out[k] = 2 * np.arctan(abs(u))
        if k:
            a, b = a[:-1] + u.conj() * b[:-1], b[1:] - u * a[1:]
    return out.T


def energy_limits(sp):
    # Since |A(0)| = product cos(theta/2), -log|A(0)| is additive
    # and bounded above on a feasible shot. -log cos is convex as a
    # function of squared angle, so fill up to peak first.
    peak = min(sp.peak + 1.0e-7, np.sqrt(sp.budget + 1.0e-6))
    if peak >= np.pi:
        return np.inf, np.inf

    def cap(length):
        power = min(length * peak**2, sp.budget + 1.0e-6)
        q, r = divmod(power, peak**2)
        return -q * np.log(np.cos(peak / 2)) - np.log(np.cos(np.sqrt(r) / 2))

    full = cap(sp.window)
    q, r = divmod(sp.n, sp.window)
    return q * full + cap(r) + 1.0e-7, sp.n * sp.s / sp.window * full + 1.0e-7


class Evaluator:
    def __init__(self, bank):
        self.bank = bank
        self.spec = sp = bank.spec
        self.tables = []
        self.reuse = []
        for j in range(sp.s):
            for k in range(j):
                if np.max(abs(bank.base[j] - bank.base[k])) < 1.0e-12 and np.array_equal(
                    bank.changes[j], bank.changes[k]
                ):
                    self.reuse.append(k)
                    break
            else:
                self.reuse.append(j)
            self.tables.append([series(bank.base[j, b], bank.changes[j, b]) for b in (0, 1)])

        # The base assignment maximizes |A(0)| in every shot.
        self.energy = -np.log(np.maximum(abs(bank.base[:, 0].mean(axis=1)), 1.0e-30))
        self.cost = np.zeros((bank.bits, sp.s))
        self.groups = []
        for v, indices in itertools.groupby(range(bank.bits), key=bank.free.__getitem__):
            block, g = v
            ix = list(indices)
            self.groups.append(ix)
            for j in range(block.start, block.stop):
                if sp.ab[j, g, 0]:
                    self.cost[ix, j] = -np.log(abs(sp.roots[g]))
        self.cap, self.total = energy_limits(sp)
        self.size = 1
        for ix in self.groups:
            self.size *= len(ix) + 1
        self.start = 0
        self.restrict = np.argsort(-self.energy)
        self.best = np.inf
        self.choice = np.zeros(bank.bits, np.uint8)
        self.elite = None
        self.starts = 0

    def theta(self, bits):
        packed = np.packbits(bits, axis=1, bitorder="little")
        result = []
        for j, k in enumerate(self.reuse):
            result.append(result[k] if k < j else angle_batch(self.tables[j], packed))
        return np.stack(result, axis=1)

    def numbered(self, start, stop):
        t = np.arange(start, stop)
        if len(self.groups) == self.bank.bits:
            return ((t[:, None] >> np.arange(self.bank.bits)) & 1).astype(np.uint8)
        values = []
        for ix in self.groups:
            t, r = np.divmod(t, len(ix) + 1)
            values.extend(r > k for k in range(len(ix)))
        return np.stack(values, axis=1).astype(np.uint8)

    def enumerate(self, deadline):
        # Discard a candidate after its first failing shot. Candidates
        # that survive all individual tests still need the cyclic check.
        sp = self.spec
        while self.start < self.size and time.monotonic() < deadline:
            end = min(self.size, self.start + 1024)
            bits = self.numbered(self.start, end)
            self.start = end
            if self.cost.any():
                e = self.energy + bits @ self.cost
                bits = bits[(e.max(axis=1) <= self.cap) & (e.sum(axis=1) <= self.total)]
            if not len(bits):
                continue
            packed = np.packbits(bits, axis=1, bitorder="little")
            selected = np.arange(len(bits))
            theta = np.empty((len(bits), sp.s, sp.n))
            for j in self.restrict:
                k = self.reuse[j]
                if k < j:
                    continue
                t = angle_batch(self.tables[k], packed[selected])
                theta[selected, k] = t
                e = np.cumsum(t * t, axis=1)
                w = sp.window
                e[:, w:] -= e[:, :-w]
                ok = (t.max(axis=1) <= sp.peak + 1.5e-7) & (e.max(axis=1) <= sp.budget + 1.5e-6)
                selected = selected[ok]
                if not len(selected):
                    break
            if len(selected):
                t = theta[selected][:, self.reuse]
                p, b = loads(t, sp)
                ok = (p <= sp.peak + 1.2e-7) & (b <= sp.budget + 1.2e-6)
                if ok.any():
                    return bits[selected[ok][0]]
        return None

    def evolve(self, rng, rounds, deadline):
        # Search large sets of free factors in batches. Penalize all
        # overloaded windows, including the cyclic seam, and retain a
        # mix of the best candidates for the next neighborhood.
        sp = self.spec
        self.starts += 1
        d = self.bank.bits
        population = 640
        sensitive = self.cost.max(axis=1) > 0
        elite = scores = None
        for step in range(rounds):
            if time.monotonic() >= deadline:
                break
            if step == 0:
                prob = np.full((population, d), 0.5)
                prob[:, sensitive] = 0.54 * rng.random((population, 1)) ** 2
                bits = (rng.random(prob.shape) < prob).astype(np.uint8)
                bits[0] = 0
                bits[1] = 1
                if self.elite is not None and self.starts % 4 == 0:
                    bits[2:18] = self.elite[:16]
            else:
                a, b = rng.integers(0, len(elite), size=(2, population))
                bits = elite[a]
                mask = rng.random((population // 3, d)) < 0.5
                bits[: len(mask)] = np.where(mask, bits[: len(mask)], elite[b[: len(mask)]])
                count = np.minimum(d, rng.geometric(0.5, size=population))
                rows = np.repeat(np.arange(population), count)
                bits[rows, rng.integers(d, size=len(rows))] ^= 1
                # Include single flips of some of the very best.
                k = min(6, population // (2 * d))
                bits[: k * d] = np.repeat(elite[:k], d, axis=0)
                bits[np.arange(k * d), np.tile(np.arange(d), k)] ^= 1
            t = self.theta(bits)
            flat = t.reshape(population, -1)
            w = sp.window
            e = np.cumsum(np.column_stack((flat[:, -w:], flat)) ** 2, axis=1)
            e = e[:, w:] - e[:, :-w]
            pmax = flat.max(axis=1)
            bmax = e.max(axis=1)
            ok = (pmax <= sp.peak + 9.0e-8) & (bmax <= sp.budget + 9.0e-7)
            if step == 0:
                unrolled = np.cumsum(t * t, axis=2)
                unrolled[:, :, w:] -= unrolled[:, :, :-w]
                reject = (t.max(axis=-1) > sp.peak) | (unrolled.max(axis=-1) > sp.budget)
                self.restrict = np.argsort(-reject.sum(axis=0))
            p = max(sp.peak, 1.0e-10)
            b = max(sp.budget, 1.0e-12)
            hi = np.maximum(pmax / p, np.sqrt(np.maximum(0, bmax / b)))
            i = hi.argmin()
            if hi[i] < self.best:
                self.best = hi[i]
                self.choice = bits[i].copy()
            if ok.any():
                return bits[ok][np.argmin(hi[ok])]
            score = np.maximum(0, hi - 1) ** 2
            score += np.sum(np.maximum(flat / p - 1, 0) ** 2, axis=1)
            score += 0.25 * np.sum(np.maximum(e / b - 1, 0) ** 2, axis=1) / np.sqrt(w)
            if elite is not None:
                bits = np.vstack((bits, elite))
                score = np.r_[score, scores]
            order = np.argsort(score)
            _, keep = np.unique(np.packbits(bits[order], axis=1), axis=0, return_index=True)
            idx = order[np.sort(keep)[:60]]
            elite, scores = bits[idx], score[idx]
            if len(elite) < 16:
                break
        if elite is not None and len(elite) >= 16:
            self.elite = elite
        return None


class Answer:
    def __init__(self, sp):
        self.sp = sp
        self.penalty = np.inf
        self.u = None
        self.error = np.inf
        self.success = False

    def consider(self, ev, bits):
        sp = self.sp
        u, err = ev.bank.pulses(bits)
        p, b = loads(2 * np.arctan(abs(u)), sp)
        penalty = max(0.0, p[0] - sp.peak, b[0] - sp.budget) + 10 * err
        if err < 1.995e-6 and p[0] <= sp.peak + 9.95e-8 and b[0] <= sp.budget + 9.95e-7:
            self.u = u
            self.error = err
            self.success = True
            return True
        if penalty < self.penalty:
            self.u = u
            self.penalty = penalty
            self.error = err
        return False


def search(sp, deadline, joint=False, regularization=None):
    rng = np.random.default_rng(85898)
    ans = Answer(sp)
    possible = []
    for h, f in sp.branches(joint, regularization):
        if time.monotonic() >= deadline and possible:
            break
        ev = Evaluator(Bank(sp, h, f))
        if np.max(ev.energy) > ev.cap or ev.energy.sum() > ev.total:
            continue
        possible.append(ev)
    possible.sort(key=lambda ev: (ev.energy.max(), ev.energy.sum()))
    active = []
    for ev in possible:
        if ans.consider(ev, ev.choice):
            return ans
        if ev.size <= 16384:
            bits = ev.enumerate(deadline)
            if bits is not None and ans.consider(ev, bits):
                return ans
        else:
            bits = ev.evolve(rng, 27, deadline)
            if bits is not None:
                if ans.consider(ev, bits):
                    return ans
            else:
                ans.consider(ev, ev.choice)
                active.append(ev)
    while active and time.monotonic() < deadline:
        active.sort(key=lambda e: e.best)
        for ev in active[:]:
            t = time.monotonic()
            if t >= deadline:
                break
            if ev.size <= 2**19 or (ev.size <= 2**25 and ev.starts >= 5):
                bits = ev.enumerate(min(deadline, t + 2.0))
            else:
                bits = ev.evolve(rng, 30, deadline)
            if bits is not None:
                if ans.consider(ev, bits):
                    return ans
                active.remove(ev)
            elif ev.start == ev.size:
                active.remove(ev)
            else:
                ans.consider(ev, ev.choice)
    return ans


def objective(sp, u, derivatives=True):
    s, n = u.shape
    K = sp.L.shape[1]
    z = np.exp(2j * np.pi / K * np.arange(K))
    a, b = 1.0, 0.0
    if derivatives:
        omega = np.empty((s, n, 2, K), complex)
    # The scalar tangent a*db-b*da propagates by the determinant z
    # through every subsequent step. The parallel (phase) component
    # of the spinor derivative has no effect on the measured scans.
    for i, t in enumerate(u.T):
        v = t[:, None]
        c = 1 / np.sqrt(1 + abs(v) ** 2)
        zb = z * b
        ap, bp = (a - v.conj() * zb) * c, (v * a + zb) * c
        if derivatives:
            x, y = ap * a, bp * zb
            scale = c * z ** (n - 1 - i)
            omega[:, i, 0, :] = scale * (x + y)
            omega[:, i, 1, :] = 1j * scale * (x - y)
        a, b = ap, bp
    M = 2 * a.conj() * b
    L = abs(a) ** 2 - abs(b) ** 2
    R = (M[:-1] * M[1:].conj()).real
    res = np.concatenate(((L - sp.L).ravel(), (R - sp.R).ravel()))
    length = n * s
    absu = abs(u.ravel())
    theta = 2 * np.arctan(absu)
    wi = (np.arange(length)[:, None] + np.arange(sp.window)) % length
    energy = (theta[wi] ** 2).sum(axis=1)
    over = np.r_[theta - sp.peak, energy - sp.budget]
    success = (
        np.max(abs(res)) < 1.96e-6 and max(over[:length]) < 9.0e-8 and max(over[length:]) < 9.0e-7
    )
    active = np.flatnonzero(over > 0)
    weight = 4.0
    f = np.r_[res, weight * over[active]]
    if success or not derivatives:
        return f, None, success
    omega = omega.reshape(s, 2 * n, K)
    dl = -4 * ((a * b).conj()[:, None] * omega).real
    dm = 2 * ((a.conj() ** 2)[:, None] * omega - (b**2)[:, None] * omega.conj())
    J = np.zeros((len(res), 2 * length))
    for j in range(s):
        cols = slice(j * 2 * n, (j + 1) * 2 * n)
        J[j * K : (j + 1) * K, cols] = dl[j].T
        for neighbor in (j - 1, j + 1):
            if 0 <= neighbor < s:
                row = (s + min(j, neighbor)) * K
                J[row : row + K, cols] = (dm[j].T * M[neighbor].conj()[:, None]).real
    return f, J, False


def refine(sp, u, deadline, steps):
    """Damped Gauss-Newton refinement in flip angle and RF phase."""
    K = sp.L.shape[1] * (2 * sp.s - 1)
    N = u.size
    wi = (np.arange(N)[:, None] + np.arange(sp.window)) % N
    damp = 2.0e-7
    for iteration in range(steps):
        if time.monotonic() >= deadline:
            break
        f, J, ok = objective(sp, u)
        if ok:
            return u, True
        if iteration == 170 and np.max(abs(f)) > 2.0e-4:
            break
        loss = f @ f
        f = f[:K]
        mag = np.abs(u).ravel()
        theta = 2 * np.arctan(mag)
        angle = np.angle(u).ravel()
        cs, sn = np.cos(angle), np.sin(angle)
        jr, ji = J[:, ::2], J[:, 1::2]
        jj = np.column_stack([0.5 * (1 + mag**2) * (jr * cs + ji * sn), mag * (ji * cs - jr * sn)])
        H = jj.T @ jj
        grad = jj.T @ f
        d = np.maximum(0.01, H.diagonal())
        windows = np.zeros((N, N))
        windows[np.arange(N)[:, None], wi] = 2 * theta[wi]
        A = np.vstack((np.eye(N), windows))
        b = np.r_[sp.peak - theta, sp.budget - (theta[wi] ** 2).sum(axis=1)]
        active = np.flatnonzero(b <= 1.0e-6)
        # Use an active set for the linearized peak and window inequalities.
        for _ in range(12):
            try:
                cf = cho_factor(H + np.diag(damp * d), check_finite=False)
            except np.linalg.LinAlgError:
                damp *= 5
                continue

            def step_for(force, rhs, cf=cf, A=A):
                nonlocal active
                x = cho_solve(cf, force, check_finite=False)
                y = x
                for _ in range(10):
                    if len(active):
                        G = A[active]
                        h = cho_solve(cf, np.vstack((G.T, np.zeros_like(G.T))), check_finite=False)
                        v = np.linalg.solve(
                            G @ h[:N] + np.eye(len(active)) / 16, G @ x[:N] - rhs[active]
                        )
                        y = x - h @ v
                    else:
                        y = x
                    binding = A @ y[:N] > rhs + 1.0e-12
                    if len(active):
                        binding[active] = v >= 0
                    new = np.flatnonzero(binding)
                    if np.array_equal(active, new):
                        break
                    active = new
                return y

            step = step_for(-grad, b)

            def candidate(x, theta=theta, angle=angle, shape=u.shape):
                v = (np.tan((theta + x[:N]) / 2) * np.exp(1j * (angle + x[N:]))).reshape(shape)
                r, _, ok = objective(sp, v, False)
                return v, r, ok

            v, r, ok = candidate(step)
            if ok:
                return v, True
            # Correct for the curvature of the measured spin responses
            # and of squared window loads using the same factorization.
            for correction in range(4):
                if r @ r < loss * 0.01:
                    break
                delta = r[:K] - f - jj @ step
                curvature = np.r_[np.zeros(N), (step[:N][wi] ** 2).sum(axis=1)]
                newstep = step_for(-grad - jj.T @ delta, b - curvature)
                if np.linalg.norm(newstep - step) < np.linalg.norm(step) * 1.3:
                    w, rr, ok = candidate(newstep)
                    if ok:
                        return w, True
                    if rr @ rr < r @ r:
                        v, r = w, rr
                        step = newstep
                    else:
                        break
                else:
                    break
            if r @ r < loss:
                u = v
                damp = max(1.0e-15, damp * 0.32)
                break
            damp *= 6
        else:
            break
    return u, False


def solve(x):
    start = time.monotonic()
    deadline = start + 114.0
    sp = Spectra(x)
    seeds = []
    # A separate fit for each edge is usually enough. The joint fit
    # also lets two edges disambiguate roots in their common shot.
    for joint, regularization in (
        (False, None),
        (True, None),
        (True, "rounded"),
        (True, 1.0e-5),
        (True, 0.001),
    ):
        if time.monotonic() >= deadline - 2:
            break
        search_end = start + (98 if not joint else 108)
        if regularization is not None:
            search_end = min(deadline - 2, time.monotonic() + 3)
        ans = search(sp, search_end, joint, regularization)
        if ans.success:
            return ans.u
        if ans.u is not None:
            if any(np.max(abs(seed - ans.u)) < 1.0e-10 for seed in seeds):
                continue
            seeds.append(ans.u)
            u, ok = refine(sp, ans.u, min(deadline, time.monotonic() + 26), steps=1450)
            if ok:
                return u
            seeds.append(u)
    if not seeds:
        # If the inferred counts exceed the energy bound, still try
        # refining the corresponding waveforms directly.
        for h, f in sp.branches(True):
            ev = Evaluator(Bank(sp, h, f))
            u, _ = ev.bank.pulses(ev.choice)
            seeds.append(u)
    if not seeds:
        # A low-drive initial shot from the linearized spin response.
        t = np.sqrt(np.maximum(0.0, (1 - sp.L) / 2))
        seeds.append((np.fft.fft(t, axis=1)[:, : sp.n] / t.shape[1])[:, ::-1])

    def loss(u):
        residual = objective(sp, u, False)[0]
        return np.dot(residual, residual)

    best = min(seeds, key=loss)
    u, ok = refine(sp, best, deadline, steps=1900)
    if ok:
        return u
    # If the time-limited search ever falls short, enforce the amplifier
    # bounds on the closest result. Each operation only reduces angles,
    # so later windows cannot invalidate one that has already been checked.
    theta = np.minimum(2 * np.arctan(abs(u.ravel())), sp.peak)
    for i in range(len(theta)):
        ix = (np.arange(sp.window) + i) % len(theta)
        load = np.dot(theta[ix], theta[ix])
        if load > sp.budget:
            theta[ix] *= np.sqrt(sp.budget / load)
    return np.tan(theta.reshape(u.shape) / 2) * np.exp(1j * np.angle(u))


if __name__ == "__main__":
    req = json.load(sys.stdin)
    result = solve(req)
    json.dump(np.stack((result.real, result.imag), axis=-1).tolist(), sys.stdout, allow_nan=False)
