"""Recover compatible spectral factors, then invert the pulse recursion."""

from itertools import batched, product, repeat, zip_longest
import json
import sys

import numpy as np


def derivative(samples):
    k = len(samples)
    return np.fft.ifft(1j * np.fft.fftfreq(k, 1 / k) * np.fft.fft(samples))


def complete(real, square, d, angle):
    # The missing quadrature h has bandwidth 2d and g=h² is sampled above
    # Nyquist. The linear equation 2g h' - g' h = 0 fixes h up to scale.
    if square.max() < 1e-12:
        return real.astype(complex)
    freq = np.arange(1, 2 * d + 1)
    arg = angle[:, None] * freq
    c, s = np.cos(arg), np.sin(arg)
    basis = np.column_stack((np.ones(len(real)), c, s))
    dbasis = np.column_stack((np.zeros(len(real)), -s * freq, c * freq))
    system = 2 * square[:, None] * dbasis - derivative(square).real[:, None] * basis
    h = basis @ np.linalg.svd(system, full_matrices=False)[2][-1]
    h *= np.sqrt(square.mean() / np.mean(h**2))
    return real + 1j * h


def _repeated_stage(scan, d):
    # For d identical stages, P^(1/d) is proportional to |z-r|². Fit the
    # well-lit part only: taking roots of the noise floor would bias the fit.
    power = scan / scan.max()
    strong = power > 0.01
    z = np.exp(2j * np.pi * np.arange(len(scan)) / len(scan))
    fit = np.column_stack((np.ones(strong.sum()), z[strong].real, z[strong].imag))
    c, x, y = np.linalg.lstsq(fit, power[strong] ** (1 / d), rcond=None)[0]
    if c <= np.hypot(x, y):
        return None
    contrast = -(x + 1j * y) / c
    r = contrast / (1 + np.sqrt(1 - abs(contrast) ** 2))
    predicted = abs(z - r) ** (2 * d)
    if max(abs(predicted / predicted.max() - power)) < 1e-9:
        return r
    return None


def _representatives(scan, d):
    """Return one disk root per reciprocal pair, including coincident pairs."""
    spectrum = np.fft.fft(scan) / len(scan)
    harmonics = np.flatnonzero(abs(spectrum[1 : d + 1]) > 1e-14)
    if not len(harmonics):
        # A constant power has no finite nonzero roots. Its factor may
        # still carry any delay z^k, represented by k roots at the origin.
        yield from repeat(0j, d)
        return

    # Try the full degree before trimming roundoff: a repeated stage can
    # have a genuine highest harmonic below the noise floor.
    stage = _repeated_stage(scan, d)
    if stage is not None:
        yield from repeat(stage, d)
        return
    degree = int(harmonics[-1]) + 1
    if degree < d:
        yield from repeat(0j, d - degree)
        stage = _repeated_stage(scan, degree)
        if stage is not None:
            yield from repeat(stage, degree)
            return
    coeff = spectrum[np.arange(-degree, degree + 1)]
    roots = np.roots(coeff[::-1])
    fixed = np.zeros(len(roots), bool)
    for i in np.flatnonzero(abs(abs(roots) - 1) < 0.05):
        if fixed[i]:
            continue
        # Nearby roots only propose a merger. A true order-q null contributes
        # 2q power roots, whose mean is much more accurate than any one root.
        group = abs(roots - roots[i] / abs(roots[i])) < 0.05
        if group.sum() % 2 or fixed[group].any():
            continue
        center = roots[group].mean()
        center /= abs(center)
        probe = np.where(group, center, roots)
        # Expanding into monomials suffers severe cancellation here. Evaluate
        # the factored polynomial directly at the measured frequencies.
        z = np.exp(2j * np.pi * np.arange(len(scan)) / len(scan))
        predicted = abs(coeff[-1] * np.prod(z - probe[:, None], axis=0))
        if np.max(abs(predicted - scan)) < 1e-9:
            fixed[group] = True
            roots[group] = center
            yield from [center] * (group.sum() // 2)
    # Each remaining reciprocal pair contributes one root. Select the
    # inner half by radius rather than counting strict |r| < 1 tests at
    # the roundoff boundary, preserving the search order of the roots.
    remaining = roots[~fixed]
    inner = np.argsort(abs(remaining))[: len(remaining) // 2]
    yield from remaining[np.sort(inner)]


def root_inventory(power, d):
    # A# is the reversed conjugate of A. T=z^d m/2 = A# B. Each
    # reciprocal pair of power zeros supplies one root of T per copy.
    roots, labels = [], []
    for row in power:
        shot = []
        for scan in (1 - row, row):
            ids = []
            for r in _representatives(scan, d):
                for j, group in enumerate(roots):
                    if (r == 0) == (group[0] == 0) and abs(r - group[0]) < 1e-5:
                        group.append(r)
                        break
                else:
                    j = len(roots)
                    roots.append([r])
                ids.append(j)
            shot.append(ids)
        labels.append(shot)
    rho = np.array([np.mean(group) for group in roots])
    counts = np.array([[np.bincount(ids, minlength=len(rho)) for ids in shot] for shot in labels])
    return rho, counts


def orientations(height, overlaps, rho, counts, angle):
    # For a zero r inside the disk, the two possible phase slopes differ
    # by its Poisson kernel. The constant terms cancel between equal lengths.
    z = np.exp(1j * angle)
    unit = abs(abs(rho) - 1) < 1e-12
    movable = rho[~unit]
    kernels = np.zeros((len(z), len(rho)))
    kernels[:, ~unit] = (1 - abs(movable) ** 2) / abs(z[:, None] - movable) ** 2
    totals = counts.sum(axis=1)
    signs_per_edge = []
    differences = np.zeros((len(overlaps), len(rho)), dtype=int)
    for j, real in enumerate(overlaps):
        square = (1 - height[j] ** 2) * (1 - height[j + 1] ** 2) - real**2
        cross = complete(real, square, int(totals[j].sum() // 2), angle)
        active = (totals[j] + totals[j + 1] > 0) & ~unit
        # Multiply through by |cross|² instead of dividing at small signals.
        system = abs(cross[:, None]) ** 2 * kernels[:, active]
        rhs = 2 * (derivative(cross) * cross.conj()).imag
        differences[j, active] = np.rint(np.linalg.lstsq(system, rhs, rcond=None)[0]).astype(int)
        signs_per_edge.append((1, -1) if cross.imag.any() else (1,))

    # x = 2*inside - total. Each edge fixes x[j]-x[j+1] up to sign.
    # For fixed signs every column has only one free integer: its first count.
    families = []
    origin = rho == 0
    weights = -np.log(abs(rho[~origin]))
    for signs in product(*signs_per_edge):
        steps = np.diff(totals, axis=0) - np.array(signs, int)[:, None] * differences
        # On the circle both factors differ only by a constant phase.
        steps[:, unit] = 0
        if np.any(steps % 2):
            continue
        offsets = np.vstack((np.zeros(len(rho), int), np.cumsum(steps // 2, axis=0)))
        lo, hi = -offsets.min(axis=0), (totals - offsets).min(axis=0)
        # A(0) is a product of positive cosines. All the origin factors
        # of A# must therefore be inside; only B can choose its delay.
        lo[origin] = (counts[:, 0, origin] - offsets[:, origin]).max(axis=0)
        hi[unit] = 0
        if np.all(lo <= hi):
            # Prefer large |A(0)| (lower drive energy). This only orders search.
            outside = np.maximum(counts[:, 0] - offsets - hi, 0)
            cost = (outside[:, ~origin] @ weights).sum()
            families.append((cost, offsets + lo, hi - lo))
    return sorted(families, key=lambda f: f[0])


def factor(rho, multiplicity, inside, energy):
    """Batched ascending coefficients. Both choices have the same modulus."""
    poly = np.ones((len(inside), 1), complex)
    for j in multiplicity.nonzero()[0]:
        r = rho[j]
        for copy in range(multiplicity[j]):
            flip = inside[:, j : j + 1] > copy
            out = np.zeros((len(poly), poly.shape[1] + 1), complex)
            out[:, :-1] = poly * np.where(flip, -r, 1)
            out[:, 1:] += poly * np.where(flip, 1, -r.conjugate())
            poly = out
    poly *= np.sqrt(energy / np.sum(abs(poly) ** 2, axis=1, keepdims=True))
    return poly


def peel(a, b):
    # At z=0 the last rotation alone sets B(0)/A(0). Undo it, remove
    # one delay and repeat. Common normalizations cancel in the ratio.
    pulses = np.empty_like(a)
    for i in range(a.shape[1] - 1, -1, -1):
        u = b[:, :1] / a[:, :1]
        pulses[:, i] = u[:, 0]
        a, b = a[:, :-1] + u.conj() * b[:, :-1], b[:, 1:] - u * a[:, 1:]
    return pulses


def candidates(bank, rho, counts, energy, base, widths):
    # Try all time shifts of a factor before changing the factor itself.
    free = sorted(widths.nonzero()[0], key=lambda k: rho[k] == 0)
    order = [range(widths[k], -1, -1) for k in free]
    w = bank["window"]
    for assignments in batched(product(*order), 512):
        inside = np.broadcast_to(base, (len(assignments), *base.shape)).copy()
        inside[:, :, free] += np.asarray(assignments, int)[:, None, :]
        alive = np.arange(len(assignments))
        bank_pulses = []
        for j, (ca, cb) in enumerate(counts):
            # Only the origin can occur in both complementary powers.
            # Allocate its mandatory A# copies before the B delay.
            chosen = inside[alive, j]
            a = factor(rho, ca, chosen, 1 - energy[j])[:, ::-1].conj()
            b = factor(rho, cb, chosen - ca, energy[j])
            u = peel(a, b)
            ok = 2 * np.arctan(np.max(abs(u), axis=1)) <= bank["peak"] + 1e-7
            if not ok.any():
                break
            bank_pulses = [prior[ok] for prior in bank_pulses] + [u[ok]]
            alive = alive[ok]
        else:
            flat = np.hstack(bank_pulses)
            loads = (2 * np.arctan(abs(flat))) ** 2
            if len(counts) == len(bank["longitudinal"]):
                loads = np.hstack((loads, loads[:, : w - 1]))
            heat = np.lib.stride_tricks.sliding_window_view(loads, w, axis=1).sum(axis=-1)
            for i in np.where(heat.max(axis=1) <= bank["budget"] + 1e-6)[0]:
                yield flat[i].reshape(len(counts), -1)


def phased(pulses, angle, heights, overlaps):
    z = np.exp(1j * angle)
    a, b = 1.0, 0.0
    for u in pulses.T[:, :, None]:
        c = 1 / np.sqrt(1 + abs(u) ** 2)
        a, b = c * (a - u.conj() * z * b), c * (u * a + z * b)
    if np.max(abs(abs(a) ** 2 - abs(b) ** 2 - heights)) > 2e-6:
        return None
    m = 2 * a.conj() * b
    phase = 1
    for j, target in enumerate(overlaps):
        cross = m[j] * m[j + 1].conj()
        if np.max(abs(cross) + abs(target)) <= 1e-7:
            phase = 1
            continue
        axes = np.column_stack((cross.real, cross.imag))
        # Real overlap fixes a projection of a unit vector. For collinear
        # signals either sign of the perpendicular component is admissible.
        v, _, rank, _ = np.linalg.lstsq(axes, target, rcond=1e-8)
        if rank == 1:
            direction = axes[np.argmax(abs(cross))]
            normal = np.array([-direction[1], direction[0]]) / np.linalg.norm(direction)
            v += normal * np.sqrt(max(0, 1 - v @ v))
        norm = np.linalg.norm(v)
        if not norm or np.max(abs(axes @ (v / norm) - target)) > 1e-7:
            return None
        phase *= complex(*v) / norm
        pulses[j + 1] *= phase
    return pulses


def _solutions(bank, angle, heights, overlaps):
    """Generate driven shots connected by measurements, in firing order."""
    power = (1 - heights) / 2
    rho, counts = root_inventory(power, bank["n"] - 1)
    # A nearly inverted constant scan can round to -1 despite finite drive.
    energy = np.minimum(power.mean(axis=1), np.nextafter(1.0, 0.0))
    # Where each B is a different single stage repeated d times, try an
    # outer A and all d+1 reflection counts per shot. This avoids taking
    # derivatives of a cross signal that vanishes over most of the band.
    stages = counts[:, 1]
    if (len(counts) > 1 and np.all(np.count_nonzero(stages, axis=0) <= 1)
            and np.all(np.count_nonzero(stages, axis=1) == 1)):
        for pulses in candidates(bank, rho, counts, energy, counts[:, 0], stages.sum(axis=0)):
            fitted = phased(pulses, angle, heights, overlaps)
            if fitted is not None:
                yield fitted
    for _, base, widths in orientations(heights, overlaps, rho, counts, angle):
        for pulses in candidates(bank, rho, counts, energy, base, widths):
            fitted = phased(pulses, angle, heights, overlaps)
            if fitted is not None:
                yield fitted


def _join_seam(first, last, window, budget):
    # No phase measurement crosses the seam. Pair candidates by the heat
    # of each possible prefix/suffix, keeping only nondominated profiles.
    options = [[], []]
    for pair in zip_longest(first, last):
        for side, pulses in enumerate(pair):
            if pulses is None:
                continue
            edge = pulses[0] if side == 0 else pulses[-1, ::-1]
            heat = np.cumsum((2 * np.arctan(abs(edge[: window - 1]))) ** 2)
            if side:
                heat = heat[::-1]
            if any(np.all(prev <= heat) for prev, _ in options[side]):
                continue
            for other, partner in options[1 - side]:
                if np.max(heat + other) <= budget + 1e-6:
                    return (partner, pulses) if side else (pulses, partner)
            options[side] = [(prev, p) for prev, p in options[side] if not np.all(heat <= prev)]
            options[side].append((heat, pulses.copy()))
    raise ValueError("no feasible seam")


def recover(bank):
    heights = np.asarray(bank["longitudinal"])
    overlaps = np.asarray(bank["overlap"])
    angle = 2 * np.pi * np.arange(heights.shape[1]) / heights.shape[1]
    pulses = np.zeros((len(heights), bank["n"]), complex)

    # A shot with B identically zero needs no drive and supplies no phase
    # information to either neighbor. A window fits inside one shot, so
    # only the cyclic seam can still couple separate runs of active shots.
    active = np.any(heights < 1, axis=1)
    cuts = np.flatnonzero(np.diff(active, prepend=False, append=False))
    runs = [slice(start, end) for start, end in cuts.reshape(-1, 2)]

    def solutions(run):
        return _solutions(bank, angle, heights[run], overlaps[run.start : run.stop - 1])

    if len(runs) > 1 and active[0] and active[-1]:
        first, last = runs.pop(0), runs.pop()
        pulses[first], pulses[last] = _join_seam(
            solutions(first), solutions(last), bank["window"], bank["budget"]
        )
    for run in runs:
        pulses[run] = next(solutions(run))
    return np.stack((pulses.real, pulses.imag), axis=-1).tolist()


if __name__ == "__main__":
    json.dump(recover(json.load(sys.stdin)), sys.stdout, allow_nan=False)
