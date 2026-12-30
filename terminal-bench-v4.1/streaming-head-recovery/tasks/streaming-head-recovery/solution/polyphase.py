"""Recover sparse real modal heads from independently decimated factory traces."""

import itertools
import math
from typing import NamedTuple

import numpy as np
from scipy.linalg import eigvals


UNIT = 256


def _pencil(samples):
    # Shift on the signal subspace has one Jordan block per surviving bin.
    hankel = np.lib.stride_tricks.sliding_window_view(samples, len(samples) // 2)
    u, s, _ = np.linalg.svd(hankel, full_matrices=False)
    u = u[:, s > max(1e-10, s[0] * 1e-11)]
    if not u.shape[1]:
        return []
    shift = np.linalg.lstsq(u[:-1], u[1:], rcond=None)[0]
    roots = np.linalg.eigvals(shift)
    bins = []
    while roots.size:
        cluster = abs(roots - roots[0]) < 0.003
        bins.append((roots[cluster].mean(), int(cluster.sum())))
        roots = roots[~cluster]
    return bins


def _orbits(clocks, period):
    # Each folded pole gives the same full-period multiplier as its source.
    spectra = [_pencil(c['samples']) for c in clocks]
    lifts = np.array([
        z ** (period // c['stride']) for c, bins in zip(clocks, spectra) for z, _ in bins
    ])
    groups = []
    while lifts.size:
        cluster = abs(lifts - lifts[0]) < 0.001
        center = lifts[cluster].mean()
        lifts = lifts[~cluster]
        if center.imag < -1e-5:
            continue  # This orbit is the conjugate of another one.
        real = abs(center.imag) < 1e-5
        angle = np.angle(center.real if real else center)
        phases = (angle + 2 * np.pi * np.arange(period)) / period
        poles = abs(center) ** (1 / period) * np.exp(1j * phases)
        groups.append((poles, None if not real else int(center.real < 0), []))

    for c, bins in zip(clocks, spectra):
        d = c['stride']
        n = np.arange(len(c['samples']))
        columns = []
        keys = []
        for poles, parity, traces in groups:
            traces.append(np.zeros((period // d, 3), complex))
            for k, v in enumerate(poles[:period // d] ** d):
                for z, count in bins:
                    if abs(z - v) < 0.003:
                        for q in range(count):
                            column = v ** n * (n * d / UNIT) ** q
                            columns.append(column)
                            keys.append((traces[-1], k, q))
                            if parity is None:
                                columns.append(column.conj())
                                keys.append(None)
                        break
        if columns:
            coeffs = np.linalg.lstsq(np.stack(columns, axis=1), c['samples'], rcond=None)[0]
            for key, x in zip(keys, coeffs):
                if key is not None:
                    matrix, k, q = key
                    matrix[k, q] = x
    return groups


def _choose(items, size):
    if size == 0:
        return np.empty((1, 0), int)
    return np.fromiter(
        itertools.combinations(items, size), dtype=(int, size), count=math.comb(len(items), size)
    )


def _supports(period, width, parity, traces):
    # Conjugation on a real orbit maps k to -k (positive) or -k-1 (negative).
    index = np.arange(period)
    mirror = index if parity is None else (-index - parity) % period
    single = index[mirror == index]
    pairs = index[mirror > index]
    for pair_count in range(min(len(pairs), width // 2) + 1):
        count = width - 2 * pair_count
        if count > len(single):
            continue
        choices = _choose(single, count)
        if pair_count:
            paired = _choose(pairs, pair_count)
            members = np.column_stack((paired, mirror[paired]))
            choices = np.column_stack((
                np.repeat(choices, len(paired), axis=0), np.tile(members, (len(choices), 1))
            ))
        # An empty bin may contain a cancellation, never a single mode.
        for trace in traces:
            residues = choices % len(trace)
            keep = np.ones(len(choices), bool)
            for b, row in enumerate(trace):
                occupancy = np.count_nonzero(residues == b, axis=1)
                keep &= (occupancy != 0) if row.any() else (occupancy != 1)
            choices = choices[keep]
        for start in range(0, len(choices), 512):
            yield choices[start:start + 512]


def _equations(clocks, poles, traces):
    # At order q the contribution from order p>=q involves the (p-q)-th
    # aperture moment. The diagonal block in this triangular system repeats.
    period = len(poles)
    order = max(np.nonzero(np.vstack(traces))[1])
    rows = sum(map(len, traces))
    gains = 1 + sum(c['gain'] is None for c in clocks)
    a = np.zeros((order + 1, period, rows), complex)
    y = np.zeros((order + 1, rows, gains), complex)
    start = unknown = 0
    for c, trace in zip(clocks, traces):
        if c['gain'] is None:
            unknown += 1
            y[:, start:start + len(trace), unknown] = trace[:, :order + 1].T
        else:
            y[:, start:start + len(trace), 0] = trace[:, :order + 1].T / c['gain']
        k = np.arange(period)
        b = start + k % len(trace)
        t = c['first'] + np.arange(len(c['aperture']))
        taps = poles[:, None] ** t * c['aperture']
        for p in range(order + 1):
            a[p, k, b] = taps @ ((t / UNIT) ** p)
        start += len(trace)
    return a, y


def _candidates(clocks, width, group):
    poles, parity, traces = group
    a, y = _equations(clocks, poles, traces)
    # The no-notch guarantee concerns each individual pole, even when
    # a different pole in that same folded bin would keep it visible.
    visible = (abs(a[0]) > 1e-9).sum(axis=1) == len(clocks)
    for choices in _supports(len(poles), width, parity, traces):
        choices = choices[visible[choices].all(axis=1)]
        if not len(choices):
            continue
        u, s, vh = np.linalg.svd(a[0, choices].transpose(0, 2, 1), full_matrices=False)
        good = s[:, -1] > 1e-8
        if not good.any():
            continue
        ids = choices[good]
        v_scaled = vh[good].conj().transpose(0, 2, 1) / s[good, None, :]
        inverse = v_scaled @ u[good].conj().transpose(0, 2, 1)
        # Eliminate modal coefficients, retaining the linear conditions on
        # reciprocal gains. Crucially these gains are shared across orbits.
        x = np.empty((len(ids), len(y), width, y.shape[2]), complex)
        residuals = []
        for q in reversed(range(len(y))):
            rhs = y[q]
            for p in range(q + 1, len(y)):
                rhs = rhs - math.comb(p, q) * (a[p - q, ids].transpose(0, 2, 1) @ x[:, p])
            x[:, q] = inverse @ rhs
            residual = a[0, ids].transpose(0, 2, 1) @ x[:, q] - rhs
            residuals.extend((residual.real, residual.imag))
        system = np.concatenate(residuals, axis=1)
        for i in np.flatnonzero(_possible(system)):
            yield system[i].copy(), poles[ids[i]], x[i].copy(), parity is None


def _possible(system):
    # The real nullspace must allow every gain to be nonzero.
    _, s, vh = np.linalg.svd(system, full_matrices=False)
    return np.all(np.sum((s[..., None] < 1e-7) * vh ** 2, axis=-2) > 1e-5, axis=-1)


def _join(families, chosen=()):
    if not families:
        system = np.vstack([part[0] for part in chosen])
        _, s, vh = np.linalg.svd(system, full_matrices=False)
        if len(s) > 1 and s[-2] <= 1e-7:
            return
        gains = vh[-1] / vh[-1, 0]
        if np.any((abs(gains) < 0.5 - 1e-6) | (abs(gains) > 2.5 + 1e-6)):
            return
        for _, _, maps, _ in chosen:
            peaks = np.max(abs(maps @ gains), axis=0)
            if np.any((peaks < 0.01 - 1e-6) | (peaks > 1 + 1e-6)):
                return
        yield chosen, gains
        return
    for candidate in families[0]:
        parts = (*chosen, candidate)
        if not chosen or _possible(np.vstack([part[0] for part in parts])):
            yield from _join(families[1:], parts)


def _profiles(cal):
    # A null combination of the simultaneous readings annihilates the
    # temporal components. Its polynomial may have many admissible zeros
    # besides the true multipliers, even with the right multiplicities.
    code = np.array(cal['windows'])
    samples = np.array([p['samples'] for p in cal['ports']])
    weights = np.linalg.svd(samples, full_matrices=True)[2][-1]
    roots = np.polynomial.polynomial.polyroots(weights @ code)
    period = cal['period']
    options = []
    while roots.size:
        same = abs(roots - roots[0]) < 0.002
        z, count = roots[same].mean(), int(same.sum())
        roots = roots[~same]
        if .992 ** period - 1e-6 <= abs(z) <= .9995 ** period + 1e-6 and z.imag > -1e-6:
            real = abs(z.imag) < 1e-6
            options.append((z.real if real else z, count))

    n = np.arange(code.shape[1])
    for size in range(1, min(4, len(options)) + 1):
        for choice in itertools.combinations(options, size):
            all_groups = [*choice, *((z.conjugate(), d) for z, d in choice if z.imag)]
            if len(all_groups) > 4 or sum(d for z, d in all_groups) != len(code) - 1:
                continue
            if period > 12 and len(all_groups) > len(choice):
                continue
            if period % 2 == 0 and cal['width'] % 2 and any(not z.imag and z < 0 for z, _ in choice):
                continue
            if any(abs(a - b) < .04 - 1e-6 for (a, _), (b, _) in itertools.combinations(all_groups, 2)):
                continue
            design = np.column_stack([
                code @ (z ** n * (n * period / UNIT) ** q)
                for z, d in all_groups for q in range(d)
            ])
            values, _, rank, _ = np.linalg.lstsq(design, samples.T, rcond=1e-10)
            if rank == design.shape[1]:
                start = 0
                profile = []
                for z, d in choice:
                    profile.append(_block(cal, z, values[start:start+d]))
                    start += d
                yield profile


class _Block(NamedTuple):
    roots: np.ndarray
    choices: np.ndarray
    double: bool
    direct: np.ndarray
    echo: np.ndarray
    measured: np.ndarray
    fir: np.ndarray


def _block(cal, z, values):
    period = cal['period']
    parity = None if z.imag else int(z < 0)
    roots = abs(z) ** (1 / period) * np.exp(1j * (np.angle(z) + 2*np.pi*np.arange(period)) / period)
    choices = np.vstack(list(_supports(period, cal['width'], parity, [])))
    gains = cal['gains']
    lost = [j for j, g in enumerate(gains) if g is None]
    degree = np.arange(len(values))[:, None]
    measured = np.zeros((*values.shape, 1 + len(lost)), complex)
    direct = np.empty((*values.shape, period), complex)
    echo = np.empty_like(direct)
    for i, port in enumerate(cal['ports']):
        meter = port['meter']
        if meter in lost:
            measured[:, i, lost.index(meter) + 1] = values[:, i]
        else:
            measured[:, i, 0] = values[:, i] / gains[meter]
        for array, field in ((direct, 'aperture'), (echo, 'echo')):
            t = port['first'] + np.arange(len(port[field]))
            array[:, i] = ((t / UNIT) ** degree * port[field]) @ (roots ** t[:, None])
    delays = np.arange(1, cal['taps'] + 1)
    fir = z ** delays * (delays * period / UNIT) ** degree
    return _Block(roots, choices, bool(z.imag), direct, echo, measured, fir)


def _spectrum(left, right):
    # Find rank drops of right - u*left with full-column-rank left.
    # A pseudoinverse alone throws away the perpendicular equations.
    # Restrict the domain to their kernel and repeat: on termination
    # right maps into the image of left, so the square problem is exact.
    while True:
        w = left.shape[1]
        q, s, vh = np.linalg.svd(left)
        if s[-1] < 1e-8:
            return []
        image = q.conj().T @ right
        if len(q) == w:
            return np.linalg.eigvals((vh.conj().T / s) @ image)
        _, residual, basis = np.linalg.svd(image[w:])
        rank = np.count_nonzero(residual > 1e-8)
        if rank == w:
            return []
        if not rank:
            return np.linalg.eigvals((vh.conj().T / s) @ image[:w])
        keep = basis[rank:].conj().T
        left, right = left @ keep, right @ keep


def _decode(block, ids, v):
    # v is the unknown echo polynomial at this multiplier. Descend the
    # triangular system; at each step one *new* echo moment multiplies
    # just the already determined leading coefficient vector.
    a, b, y = block.direct[:, :, ids], block.echo[:, :, ids], block.measured
    top = len(y) - 1
    d = a[0] + v * b[0]
    m = np.column_stack((d, -y[top, :, 1:]))
    sol, _, rank, _ = np.linalg.lstsq(m, y[top, :, 0], rcond=1e-10)
    if rank < len(sol) or np.linalg.norm(m @ sol - y[top, :, 0]) > 1e-7:
        return
    g = sol[len(ids):]
    if np.any((abs(g) < .499999) | (abs(g) > 2.500001) | (abs(g.imag) > 1e-6)):
        return
    gain = np.r_[1., g.real]
    x = np.zeros((3, len(ids)), complex)
    x[top] = sol[:len(ids)]
    if len(d) == len(ids) + 2 and y.shape[-1] == 3:
        # At the recovered gains only v may explain this group. Rank
        # loss elsewhere, including at infinity, disqualifies the support
        # even when it reproduces every port at the operating point.
        h = d @ x[top]
        project = np.linalg.qr(h[:, None], mode='complete')[0][:, 1:].conj().T
        roots = _spectrum(project @ b[0], -project @ a[0])
        if len(roots) != 1 or abs(roots[0] - v) > 1e-6:
            return
    moments = np.zeros(len(y), complex)
    moments[0] = v
    for q in reversed(range(top)):
        rhs = y[q] @ gain
        for p in range(q + 1, top + 1):
            j = p - q
            response = a[j] + sum(math.comb(j, k)*moments[k]*b[j-k] for k in range(j + 1))
            rhs -= math.comb(p, q) * (response @ x[p])
        m = np.column_stack((d, math.comb(top, q) * (b[0] @ x[top])))
        sol, _, rank, _ = np.linalg.lstsq(m, rhs, rcond=1e-10)
        if rank < len(sol) or np.linalg.norm(m @ sol - rhs) > 1e-7:
            return
        x[q], moments[top-q] = sol[:-1], sol[-1]
    peaks = abs(x).max(axis=0)
    if np.all((peaks >= .009999) & (peaks <= 1.000001)):
        return gain, moments, (block.roots[ids], x, block.double)


def _isolated(block):
    # Project the unknown gain columns out of the leading-order readings.
    # At a solution (A + v B)x = 0, so x is an eigenvector of
    # pinv(A + 2B) B with eigenvalue 1/(2-v).
    y = block.measured[-1]
    project = np.linalg.qr(y, mode='complete')[0][:, y.shape[1]:].conj().T
    a, b = project @ block.direct[0], project @ block.echo[0]
    anchor = a + 2*b
    for ids in block.choices:
        for u in _spectrum(anchor[:, ids], b[:, ids]):
            if abs(u) < .25:
                continue
            v = 2 - 1/u
            if abs(v) > 1.500001 or (not block.double and abs(v.imag) > 1e-6):
                continue
            result = _decode(block, ids, v)
            if result is not None:
                yield result


def _primitive(curve):
    # Homogeneous minors may have a common polynomial factor. For a
    # primitive triple of degree d, all triples of degree < w with
    # curve × triple = 0 are scalar polynomial multiples, dimension w-d.
    # The lowest-degree such triple is unique up to normalization.
    w = len(curve) - 1
    cross = np.cross(curve[:, None], np.eye(3)).reshape(-1, 3)
    system = np.zeros((6*w, 3*w), complex)
    for i in range(w):
        system[3*i:3*i+len(cross), 3*i:3*i+3] = cross
    s = np.linalg.svd(system, compute_uv=False)
    d = w - np.count_nonzero(s < 1e-9*s[0])
    if d == w:
        return curve
    if d > 0:
        return np.linalg.svd(system[:, :3*(d+1)], full_matrices=False)[2][-1].conj().reshape(-1, 3)


def _curves(block):
    # For the compact array each support defines a projective gain curve.
    # Its three coordinates are maximal minors; interpolate their degree-w
    # polynomials on the unit circle.
    w = block.choices.shape[1]
    grid = np.exp(2j * np.pi * np.arange(w + 1) / (w + 1))[:, None, None]
    y = block.measured[-1]
    for ids in block.choices:
        matrix = block.direct[0][:, ids] + grid * block.echo[0][:, ids]
        mat = np.concatenate((matrix, np.broadcast_to(-y, (w+1, *y.shape))), axis=2)
        minors = np.column_stack([
            (-1)**j * np.linalg.det(np.delete(mat, w+j, axis=2)) for j in range(3)
        ])
        norm = np.linalg.norm(minors)
        if norm:
            curve = _primitive(np.fft.fft(minors, axis=0) / norm)
            if curve is not None:
                yield ids, curve


def _bezout(curve):
    # The moving line through two points of a rational plane curve,
    # divided by the parameter difference. Contracting this tensor with
    # any point of the curve gives a singular matrix.
    w = len(curve) - 1
    cross = np.cross(curve[:, None], curve[None])
    out = np.empty((w, w, 3), complex)
    out[0] = cross[0, 1:]
    for i in range(1, w):
        out[i] = cross[i, 1:]
        out[i, :-1] += out[i-1, 1:]
    return out


def _intersections(f, g):
    # Substitute the first parametrization in the second implicit curve.
    # A block companion pencil avoids expanding a degree w^2 determinant.
    d, w = len(f) - 1, len(g) - 1
    coeff = (f @ _bezout(g).reshape(-1, 3).T).reshape(d+1, w, w)
    a = np.eye(d*w, k=w, dtype=complex)
    b = np.eye(d*w, dtype=complex)
    a[-w:] = -np.hstack(coeff[:-1])
    b[-w:, -w:] = coeff[-1]
    for v in eigvals(a, b):
        if not abs(v) <= 1.500001:
            continue
        if w == 1:
            offset, slope = np.cross(g, np.polynomial.polynomial.polyval(v, f))
            t = -np.vdot(slope, offset) / np.vdot(slope, slope)
        else:
            m = np.polynomial.polynomial.polyval(v, coeff)
            r = np.linalg.svd(m)[2][-1].conj()
            t = np.vdot(r[:-1], r[1:]) / np.vdot(r[:-1], r[:-1])
        if abs(t) <= 1.500001:
            yield v, t


def _crossed(blocks):
    # A nonreal orbit must intersect its own conjugate curve, on the
    # same indices. Otherwise use two distinct real orbits.
    a = blocks[0]
    right = None if a.double else list(_curves(blocks[1]))
    for ids, f in _curves(a):
        for jds, g in [(ids, f.conj())] if a.double else right:
            for v, t in _intersections(f, g):
                if a.double:
                    if abs(v - t.conj()) > 1e-5:
                        continue
                elif abs(v.imag) + abs(t.imag) > 1e-6:
                    continue
                left = _decode(a, ids, v)
                if left is None:
                    continue
                if a.double:
                    yield [left]
                else:
                    other = _decode(blocks[1], jds, t)
                    if other is not None:
                        yield [left, other]


def _coded(cal):
    for blocks in _profiles(cal):
        blocks.sort(key=lambda b: not b.double)
        compact = len(cal['ports']) == cal['width'] + 2 and cal['gains'].count(None) == 2
        if compact:
            if sum(2 if b.double else 1 for b in blocks) != 2:
                continue
            combinations = _crossed(blocks)
        else:
            combinations = itertools.product(*map(_isolated, blocks))
        fir = np.vstack([b.fir for b in blocks])
        system = np.vstack((fir.real, fir.imag))
        for combination in combinations:
            if any(np.linalg.norm(g - combination[0][0]) > 1e-6 for g, _, _ in combination):
                continue
            moments = np.concatenate([m for _, m, _ in combination])
            rhs = np.r_[moments.real, moments.imag]
            taps = np.linalg.lstsq(system, rhs, rcond=None)[0]
            if np.linalg.norm(system @ taps - rhs) < 1e-7 and abs(taps).sum() <= 1.500001:
                yield [part for _, _, part in combination]


def _recover(calibration):
    if 'windows' in calibration:
        solution, = _coded(calibration)
        return solution
    clocks = calibration['clocks']
    period = math.lcm(*(c['stride'] for c in clocks))
    groups = _orbits(clocks, period)
    families = [list(_candidates(clocks, calibration['width'], g)) for g in groups]
    families.sort(key=len)
    (parts, gains), = _join(families)
    return [(poles, maps @ gains, doubled) for _, poles, maps, doubled in parts]


def predict(calibration, probes):
    parts = _recover(calibration)
    n = np.array(sorted({p['end'] - t for p in probes for t, _ in p['events']}))
    h = np.zeros(len(n))
    for poles, coefficients, doubled in parts:
        poly = np.polynomial.polynomial.polyval(n / UNIT, coefficients)
        h += (2 if doubled else 1) * np.sum((poly * poles[:, None] ** n).real, axis=0)
    impulse = dict(zip(n.tolist(), h.tolist()))
    return [sum(value * impulse[p['end'] - t] for t, value in p['events']) for p in probes]
