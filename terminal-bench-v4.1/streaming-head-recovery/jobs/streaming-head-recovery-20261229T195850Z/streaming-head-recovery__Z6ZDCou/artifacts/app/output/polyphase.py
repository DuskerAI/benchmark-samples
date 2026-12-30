"""Reconstruction of aliased polynomial-exponential impulse responses."""
import itertools as it
import math
from functools import lru_cache
import numpy as np
import scipy.linalg as la


def roots(lam, L):
    # Index the L possible tones in the group. A negative real
    # multiplier puts the whole lattice half a frequency step off zero.
    angle = np.pi if lam.imag == 0 and lam.real < 0 else np.angle(lam)
    return abs(lam)**(1./L)*np.exp(1j*(angle + 2*np.pi*np.arange(L))/L)


def real_type(lam):
    return 0 if lam.imag else (1 if lam.real > 0 else -1)


@lru_cache(None)
def supports(L, width, kind):
    if kind == 0:
        choices = list(it.combinations(range(L), width))
    else:
        ids = np.arange(L)
        other = (-ids - (kind < 0))%L
        singles = ids[ids == other]
        pairs = ids[ids < other]
        choices = []
        for n in range(len(singles) + 1):
            if (width - n)%2:
                continue
            for ss in it.combinations(singles, n):
                for pair in it.combinations(pairs, (width - n)//2):
                    choices.append(ss + pair + tuple(other[list(pair)]))
    return np.array(choices, dtype=int).reshape(-1, width)


def arm(lattice, port, name):
    w = np.asarray(port[name])
    ticks = port['first'] + np.arange(len(w))
    values = lattice[None, :]**ticks[:, None]
    return np.array([w*(ticks/256.)**j for j in range(3)]) @ values


def detect(samples, norm):
    # The shift on the signal subspace of a Hankel matrix has eigenvalues
    # z^stride with algebraic multiplicity the observed polynomial length.
    y = np.array(samples)
    a = la.hankel(y[:len(y)//2 + 1], y[len(y)//2:])
    u, s, _ = la.svd(a, full_matrices=False)
    rank = min(len(y)//5, np.count_nonzero(s > max(s[0]*8e-13, norm*1.e-13)))
    if not rank:
        return np.array([])
    u = u[:, :rank]
    shift = np.linalg.lstsq(u[:-1], u[1:], rcond=None)[0]
    return np.linalg.eigvals(shift).astype(complex)


def joint_period(clocks, L):
    # On difficult, closely spaced spectra the individual Hankel matrices
    # may be ill-conditioned. Stack all short full-period pencils before
    # estimating any eigenvalues. Each alias contributes to the same shift.
    sizes = [len(c['samples'])//(L//c['stride']) for c in clocks]
    for size in dict.fromkeys([min(30, int(np.median(sizes)*.64)),
                               min(22, min(sizes)*2//3), 13, 9, 6]):
        if size < 3:
            continue
        blocks = []
        for c in clocks:
            step = L//c['stride']
            y = np.asarray(c['samples'])
            cols = len(y) - (size - 1)*step
            if cols > 0:
                blocks.append(y[np.arange(size)[:, None]*step + np.arange(cols)])
        if not blocks:
            continue
        u, s, v = la.svd(np.hstack(blocks), full_matrices=False)
        rank = np.count_nonzero(s > max(1.e-12*s[0], 1.e-14))
        if not 1 <= rank <= min(12, size - 1, len(s) - 1):
            continue
        mu = la.eigvals(np.linalg.lstsq(u[:-1, :rank], u[1:, :rank], rcond=None)[0])
        clusters = []
        for z in mu:
            for group in clusters:
                if abs(z - np.mean(group)) < .017:
                    group.append(z)
                    break
            else:
                clusters.append([z])
        if (len(clusters) > 4 or any(len(g) > 3 for g in clusters)
              or any(abs(np.mean(g)) < .992**L - .003 or abs(np.mean(g)) > .9995**L + .003 for g in clusters)):
            continue
        params, deg = [], []
        for g in clusters:
            z = np.mean(g)
            if abs(z.imag) < 1.e-4:
                z = complex(z.real)
            if z.imag >= 0:
                params.append(z)
                deg.append(len(g))
        if not params or sum(k*(1 if z.imag == 0 else 2) for z, k in zip(params, deg)) != rank:
            continue
        if any((L//c['stride'])*rank > len(c['samples'])*.86 for c in clocks):
            continue
        return np.array(params), [np.tile(np.array(deg)[:, None], (1, L//c['stride'])) for c in clocks]
    return None


def separate_periods(clocks, L):
    norm = max(la.norm(c['samples']) for c in clocks)
    lists = [detect(c['samples'], norm) for c in clocks]
    # Cluster after raising to the common period. Count the individual
    # aliases separately, even if several map to the same multiplier.
    clusters = []
    for c, mu in zip(clocks, lists):
        t = L//c['stride']
        for z in mu:
            val = z**t
            if abs(val) < .992**L - .04 or abs(val) > .9995**L + .04:
                continue
            val = val.real + 1j*abs(val.imag)
            for group in clusters:
                if abs(np.mean(group) - val) < .019:
                    group.append(val)
                    break
            else:
                clusters.append([val])
    params = []
    for group in clusters:
        z = np.mean(group)
        if abs(z.imag) < .015:
            z = complex(z.real)
        params.append(z)
    if not params or len(params) + sum(bool(z.imag) for z in params) > 4:
        return None
    params = np.array(params)
    counts = []
    for c, mu in zip(clocks, lists):
        t = L//c['stride']
        lattice = np.array([roots(z, t) for z in params])
        # For nonreal groups the conjugate of every mode is implicit.
        cnt = np.zeros((len(params), t), int)
        for z in mu:
            if abs(z**t) < .992**L - .04 or abs(z**t) > .9995**L + .04:
                continue
            j = abs(params - (z**t).real - 1j*abs((z**t).imag)).argmin()
            if params[j].imag and (z**t).imag < 0:
                continue
            cnt[j, abs(lattice[j] - z).argmin()] += 1
        counts.append(np.minimum(cnt, 3))

    return params, counts


def fit_modes(clocks, L, joint=False):
    result = (joint_period if joint else separate_periods)(clocks, L)
    if result is None:
        return None
    params, counts = result

    # Refine all observed modes together. Each clock has an independent
    # polynomial for every visible alias. The log multiplier is shared.
    nonreal = np.flatnonzero(params.imag != 0)
    def adjust(params, final):
        errors, grad, records = [], [], []
        for c, cnt in zip(clocks, counts):
            stride = c['stride']
            t = L//stride
            y = np.array(c['samples'])
            samples = np.arange(len(y))
            time = samples*stride/256.
            columns = []
            index = []
            grid = [roots(z, t) for z in params]
            for g, idx in zip(*np.nonzero(cnt)):
                for j in range(cnt[g, idx]):
                    col = grid[g][idx]**samples * time**j
                    columns.append(col)
                    index.append((g, idx, j, 1))
                    if params[g].imag:
                        columns.append(col.conj())
                        index.append((g, idx, j, -1))
            record = np.zeros((len(params), t, 3), complex)
            if len(index):
                design = np.array(columns).T
                q, r = la.qr(design, mode='economic')
                coeff = la.solve_triangular(r, q.conj().T @ y)
                model = design*coeff
                deriv = np.zeros((len(y), len(params) + len(nonreal)), complex)
                for k, (g, idx, j, sign) in enumerate(index):
                    if sign == 1:
                        record[g, idx, j] = coeff[k]
                    deriv[:, g] += model[:, k]
                    if params[g].imag:
                        deriv[:, len(params) + np.searchsorted(nonreal, g)] += 1j*sign*model[:, k]
                deriv *= (samples/t)[:, None]
                if not final:
                    grad.append((deriv - q @ (q.conj().T @ deriv)).real)
                    errors.append(y - model.real.sum(1))
            records.append(record)
        if final:
            return records
        return np.linalg.lstsq(np.vstack(grad), np.concatenate(errors), rcond=1.e-12)[0]

    for _ in range(12):
        step = adjust(params, False)
        if np.linalg.norm(step) > .05:
            return None
        params *= np.exp(step[:len(params)])
        params[nonreal] *= np.exp(1j*step[len(params):])
        if np.linalg.norm(step) < 1.e-14:
            break
    if np.min(abs(params)) < .992**L - 1.e-6 or np.max(abs(params)) > .9995**L + 1.e-6:
        return None
    expanded = np.r_[params, params[nonreal].conj()]
    if any(abs(p - q) < .03999 for p, q in it.combinations(expanded, 2)):
        return None
    records = adjust(params, True)
    if joint:
        for c, r, k in zip(clocks, records, counts):
            norm = max(la.norm(c['samples'])/np.sqrt(len(c['samples'])), 1.e-5)
            invisible = np.abs(r).max(2) < norm*1.e-6
            k[invisible] = 0
            r[invisible] = 0.
    return params, counts, records


def linear_maps(clocks, L, lam, width, count, record, gain_rows):
    # Linear constraints on inverse gains and three pole coefficients.
    # Discard supports that miss a recorded bin or would have to hide
    # a single nonzero pole in a silent bin.
    candidate = supports(L, width, real_type(lam))
    z = roots(lam, L)
    matrices, readings = [], []
    for c, cnt, rec, g in zip(clocks, count, record, gain_rows):
        t = L//c['stride']
        which = np.arange(L)%t
        cl = candidate%t
        valid = np.ones(len(candidate), bool)
        for k in range(t):
            occ = (cl == k).sum(1)
            valid &= (occ > 0) if cnt[k] else (occ != 1)
        candidate = candidate[valid]
        matrices.append(arm(z, c, 'aperture')[:, None, :]*(np.arange(t)[:, None] == which))
        readings.append(rec.T[:, :, None]*g)
    if not len(candidate):
        return []
    A = np.concatenate(matrices, axis=1)
    Y = np.concatenate(readings, axis=1)
    yscale = la.norm(Y)
    if yscale == 0.:
        return []
    # The same leading matrix occurs on each diagonal block. Use one
    # pseudoinverse, then subtract higher-order contributions in turn.
    solutions = []
    for start in range(0, len(candidate), 600):
        batch = candidate[start:start + 600]
        a, b, c = A[:, :, batch].transpose(0, 2, 1, 3)
        u, s, v = np.linalg.svd(a, full_matrices=False)
        valid = s[:, -1] > 1e-10*s[:, 0]
        if not valid.any():
            continue
        batch = batch[valid]
        a, b, c = a[valid], b[valid], c[valid]
        inv = (v[valid].conj().transpose(0, 2, 1)/s[valid, None, :]) @ u[valid].conj().transpose(0, 2, 1)
        x2 = inv @ Y[2]
        y1 = Y[1] - 2*b @ x2
        x1 = inv @ y1
        y0 = Y[0] - b @ x1 - c @ x2
        x0 = inv @ y0
        residual = np.concatenate([a @ x2 - Y[2], a @ x1 - y1, a @ x0 - y0], axis=1)
        residual = np.concatenate([residual.real, residual.imag], axis=1)/yscale
        u, s, v = np.linalg.svd(residual, full_matrices=False)
        for i in np.flatnonzero(s[:, -1] < 2e-7):
            # The first coordinate represents all retained gains together.
            rank = np.count_nonzero(s[i] > 2e-7)
            space = v[i, rank:]
            if np.linalg.norm(space[:, 0]) < .2:
                continue
            coeff = np.array([x0[i], x1[i], x2[i]])
            if len(space) == 1:
                h = space[0]/space[0, 0]
                if not valid_gain(h) or not valid_coeff(coeff @ h):
                    continue
            solutions.append((v[i, :rank], coeff, z[batch[i]], lam.imag != 0, residual[i]))
    return solutions


def valid_gain(h, tol=1.e-5):
    return (np.min(abs(h)) >= .5 - tol and np.max(abs(h)) <= 2.5 + tol)

def valid_coeff(coeff, tol=2.e-5):
    size = abs(coeff).max(0)
    return size.min() >= .01 - tol and size.max() <= 1. + tol


def match_clocks(sets, dim):
    # Each multiplier gives a union of small linear subspaces of the
    # inverse-gain coordinates. Intersect them, using the most informative
    # group first. Once a unique gain vector remains, only filtering is left.
    def visit(groups, selected, space):
        if len(space) == 1:
            h = space[0]/space[0, 0]
            if not valid_gain(h):
                return
            if any(not valid_coeff(choice[1] @ h) for choice in selected):
                return
            matches = []
            for choices in groups:
                viable = [choice for choice in choices if la.norm(choice[-1] @ h) < 2.e-6
                          and valid_coeff(choice[1] @ h)]
                if not viable:
                    return
                matches.append(viable)
            for combination in it.product(*matches):
                yield selected + list(combination)
            return
        if not groups:
            return
        priority = [(sum(len(c[0]) == 0 for c in choices) > 0, len(choices), i)
                    for i, choices in enumerate(groups)]
        where = min(priority)[2]
        others = groups[:where] + groups[where + 1:]
        for choice in groups[where]:
            mat = choice[0] @ space.T
            if len(mat):
                _, s, vt = np.linalg.svd(mat, full_matrices=True)
                sub = vt[np.count_nonzero(s > 2.e-6):] @ space
                if not len(sub) or np.linalg.norm(sub[:, 0]) < .2:
                    continue
            else:
                sub = space
            yield from visit(others, selected + [choice], sub)
    return visit(sets, [], np.eye(dim))


def clock_solution_pass(cal, joint):
    clocks = cal['clocks']
    L = math.lcm(*(c['stride'] for c in clocks))
    width = cal['width']
    modes = fit_modes(clocks, L, joint)
    if modes is None:
        return None
    params, counts, records = modes
    dim = 1 + sum(c['gain'] is None for c in clocks)
    gain_rows = np.zeros((len(clocks), dim))
    row = 0
    for g, c in zip(gain_rows, clocks):
        if c['gain'] is None:
            row += 1
            g[row] = 1.
        else:
            g[0] = 1./c['gain']
    sets = []
    for j, lam in enumerate(params):
        sets.append(linear_maps(clocks, L, lam, width, [c[j] for c in counts],
                                [r[j] for r in records], gain_rows))
        if not sets[-1]:
            return None
    from refine import clocks_operator, refine
    operator, target = clocks_operator(clocks, gain_rows)
    for parts in match_clocks(sets, dim):
        groups = []
        for _, _, tones, paired, _ in parts:
            index = abs(params - tones[0]**L).argmin()
            degree = max(np.max(cnt[index]) for cnt in counts)
            groups.append((tones, degree, paired))
        refined = refine(groups, operator, target, [])
        if refined is not None:
            return refined
    return None


def clock_solution(cal):
    for joint in (False, True):
        try:
            result = clock_solution_pass(cal, joint)
        except (ValueError, StopIteration, la.LinAlgError):
            continue
        if result is not None:
            return result
    raise ValueError('No feasible clock spectrum')


def predict(cal, probes):
    if 'clocks' in cal:
        z, coeff = clock_solution(cal)
    else:
        from windows import window_solution
        z, coeff = window_solution(cal)
    if not probes:
        return []
    t = np.arange(max(p['end'] for p in probes) + 1)[:, None]
    polynomial = coeff[0] + (t/256.)*(coeff[1] + (t/256.)*coeff[2])
    h = np.sum(z[None, :]**t*polynomial, axis=1).real
    return [float(sum(x*h[p['end'] - tick] for tick, x in p['events'])) for p in probes]
