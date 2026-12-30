"""Consolidate numerical splittings of multiple spectral zeros."""

import numpy as np


def fit(z, target, roots, counts, unit):
    """Fit one location per cluster and an overall gain to |p(z)|^2."""
    r = np.asarray(roots)
    count = np.asarray(counts)
    dz = z[:, None] - r
    v = np.prod((abs(dz) ** 2) ** count, axis=1)
    gain = target.mean() / v.mean()
    for _ in range(10):
        dz = z[:, None] - r
        v = gain * np.prod((abs(dz) ** 2) ** count, axis=1)
        error = target - v
        if abs(error).max() < 5e-15:
            break
        dr = -2 * v[:, None] * count * dz / np.maximum(1e-30, abs(dz) ** 2)
        # For a zero on the unit circle use just the tangential derivative.
        dr[:, unit] = (dr[:, unit] * r[unit].conj()).imag
        J = np.column_stack((v, dr.real, dr[:, ~unit].imag))
        step = np.linalg.lstsq(J, error, rcond=1e-11)[0]
        if max(abs(step)) > 0.05:
            return None
        gain *= 1 + step[0]
        move = step[1 : 1 + len(r)]
        r[unit] *= np.exp(1j * move[unit])
        r[~unit] += move[~unit] + 1j * step[1 + len(r) :]
    if max(abs(error)) > 3e-13 or max(abs(r)) > 1 + 1e-8:
        return None
    return np.repeat(r, count)


def consolidate(r, coeff):
    """Very close or repeated roots can split under roundoff. A split
    multiple root typically forms a small ring. Propose a common center,
    then test the hypothesis against the original trigonometric polynomial.
    """
    n = len(r)
    if not n:
        return r
    distances = abs(r[:, None] - r)
    order = np.argsort(distances, axis=1)
    if min(1 - abs(r)) > 1e-7 and (n == 1 or min(distances[np.arange(n), order[:, 1]]) > 0.04):
        return r
    used = np.zeros(n, bool)
    groups = []
    for i in range(n):
        if used[i]:
            continue
        for m in reversed(range(1, min(n, 9) + 1)):
            idx = order[i, :m]
            if distances[i, idx[-1]] > 0.115 or used[idx].any():
                continue
            pts = r[idx]
            center = pts.mean()
            if abs(center) > 0.92:
                on_circle = center / abs(center)
                # A root on the circle is doubled by reflection.
                half = pts - on_circle
                radius = max(abs(half))
                split = (
                    m > 1
                    and radius < min(0.06, (2.0e-12) ** (0.5 / m))
                    and min(abs(half)) > 0.4 * radius
                    and abs(((half / on_circle) ** 2).real.sum()) < 0.25 * (abs(half) ** 2).sum()
                )
                if (m == 1 and radius < 6e-8) or split:
                    groups.append((m, on_circle, True))
                    used[idx] = True
                    break
            if m == 1:
                continue
            offsets = pts - center
            rho = max(abs(offsets))
            if rho < min(0.055, (2.0e-10) ** (1 / m)) and (
                (m == 2 and rho < 1e-6)
                or (
                    m >= 3
                    and min(abs(offsets)) > 0.45 * rho
                    and abs(np.sum(offsets**2)) < 0.1 * np.sum(abs(offsets) ** 2)
                )
            ):
                groups.append((m, center, False))
                used[idx] = True
                break
    if not groups:
        return r
    groups.extend((1, v, False) for v in r[~used])
    counts, centers, unit = zip(*groups, strict=True)
    k = 4 * n + 1
    z = np.exp(2j * np.pi / k * np.arange(k))
    target = np.fft.irfft(coeff, n=k) * k
    new = fit(z, target, centers, counts, np.array(unit))
    return r if new is None else new
