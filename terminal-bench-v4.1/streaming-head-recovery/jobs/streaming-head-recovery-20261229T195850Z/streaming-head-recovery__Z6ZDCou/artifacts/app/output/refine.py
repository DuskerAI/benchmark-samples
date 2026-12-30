"""Continuous refinement once the discrete polyphase support is known."""
import numpy as np
import scipy.linalg as la


def clocks_operator(clocks, gain_rows):
    size = sum(len(c['samples']) for c in clocks)
    length = max(c['first'] + c['stride']*(len(c['samples']) - 1) + len(c['aperture']) for c in clocks)
    operator = np.zeros((1, size, length))
    target = np.empty((size, gain_rows.shape[1]))
    offset = 0
    for c, g in zip(clocks, gain_rows):
        samples = np.asarray(c['samples'])
        indices = np.arange(len(samples))
        pos = c['first'] + indices*c['stride']
        for j, a in enumerate(c['aperture']):
            operator[0, indices + offset, pos + j] = a
        target[indices + offset] = samples[:, None]*g
        offset += len(indices)
    return operator, target


def window_operator(cal, gain_rows):
    ports = cal['ports']
    windows = np.asarray(cal['windows'])
    m, n = windows.shape
    L, K = cal['period'], cal['taps']
    length = L*(n - 1 + K) + max(p['first'] + max(len(p['aperture']), len(p['echo'])) for p in ports)
    design = np.zeros((K + 1, len(ports)*m, length))
    target = np.empty((len(ports)*m, gain_rows.shape[1]))
    ticks = np.arange(n)*L
    for i, (port, g) in enumerate(zip(ports, gain_rows)):
        slot = slice(i*m, (i + 1)*m)
        for k in range(K + 1):
            ap = port['echo'] if k else port['aperture']
            pos = port['first'] + k*L + ticks
            for j, a in enumerate(ap):
                design[k, slot, pos + j] += a*windows.T
        target[slot] = np.asarray(port['samples'])[:, None]*g
    return design, target


def refine(groups, operator, target, fir):
    """Fit using real coefficient coordinates and all the original captures.
    Linear variables include the unknown reciprocal meter gains. The
    remaining variables are the log multipliers and the shared FIR.
    """
    poles, columns, labels, complex_groups = [], [], [], []
    for i, (z, d, is_pair) in enumerate(groups):
        if is_pair:
            complex_groups.append(i)
        for x in z:
            if not is_pair and x.imag < -1.e-9:
                continue
            real = not is_pair and abs(x.imag) < 1.e-9
            j = len(poles)
            poles.append(x.real if real else x)
            labels.append(i)
            for k in range(d):
                columns.append((j, k, 1. if real else 2.))
                if not real:
                    columns.append((j, k, 2j))
    idx = np.array([c[0] for c in columns])
    degree = np.array([c[1] for c in columns])
    mult = np.array([c[2] for c in columns])
    labels = np.array(labels)
    poles = np.array(poles, dtype=complex)
    t = np.arange(operator.shape[2])[:, None]
    ts = t/256.
    poly = (ts**degree)*mult
    counts = len(groups) + len(complex_groups)
    taps = np.array(fir, dtype=float)
    best = np.inf
    for it in range(9):
        op = np.einsum('j,jmn->mn', np.r_[1., taps], operator) if len(taps) else operator[0]
        functions = (poles**t)[:, idx]*poly
        mat = np.hstack([op @ functions.real, -target[:, 1:]])
        u, s, v = la.svd(mat, full_matrices=False)
        if s[-1] < 1.e-13*s[0]:
            break
        coeff = v.T @ ((u.T @ target[:, 0])/s)
        residual = target[:, 0] - mat @ coeff
        loss = np.linalg.norm(residual)
        if loss < best:
            co = np.zeros((3, len(poles)), complex)
            np.add.at(co, (degree, idx), coeff[:len(idx)]*mult/abs(mult))
            duplicate = np.flatnonzero(abs(poles.imag) > 1.e-10)
            spec = (np.r_[poles, poles[duplicate].conj()], np.hstack((co, co[:, duplicate].conj())))
            best = loss
            best_taps = taps.copy()
            best_gains = coeff[len(idx):]
        if it > 0 and loss >= best*1.01:
            break
        parts = np.zeros((len(t), len(groups)), complex)
        for j in range(len(groups)):
            mask = labels[idx] == j
            parts[:, j] = functions[:, mask] @ coeff[:len(idx)][mask]
        deriv = op @ (ts*np.hstack((parts.real, -parts[:, complex_groups].imag)))
        if len(taps):
            df = operator[1:] @ parts.real.sum(1)
            deriv = np.hstack((deriv, df.T))
        grad = deriv - u @ (u.T @ deriv)
        step = np.linalg.lstsq(grad, residual, rcond=1.e-11)[0]
        if np.linalg.norm(step) < 3.e-15 or np.max(abs(step[:counts])) > .01:
            break
        delta = step[:len(groups)].astype(complex)
        delta[complex_groups] += 1j*step[len(groups):counts]
        poles *= np.exp(delta[labels]/256.)
        taps += step[counts:]
    if best == np.inf:
        return None
    if best > 1.e-9*la.norm(target) or np.sum(abs(best_taps)) > 1.5005:
        return None
    if best_gains.size and (np.max(abs(best_gains)) > 2.5002 or np.min(abs(best_gains)) < .4998):
        return None
    if np.min(np.max(abs(spec[1]), axis=0)) < .0099 or np.max(abs(spec[1])) > 1.0001:
        return None
    return spec
