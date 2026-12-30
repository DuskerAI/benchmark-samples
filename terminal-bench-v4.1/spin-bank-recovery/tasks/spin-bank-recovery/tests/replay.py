"""Grade physical observables directly, without spectral factorization or a waveform key."""

import numpy as np


def _valid(shot, n):
    return (
        isinstance(shot, list)
        and len(shot) == n
        and all(
            isinstance(pair, list)
            and len(pair) == 2
            and all(type(v) in (int, float) and np.isfinite(v) for v in pair)
            for pair in shot
        )
    )


def _replay(shot, z):
    # Rotate the three real components of the Bloch vector, not the two
    # complex amplitudes used in the instrument description.
    x, y = np.asarray(shot, dtype=float).T
    theta = 2 * np.arctan(np.hypot(x, y))
    axis = np.exp(1j * np.arctan2(y, x))
    m, height = 0j, 1.0
    for direction, c, s in zip(axis, np.cos(theta), np.sin(theta)):
        local = z * m * direction.conjugate()
        m = direction * (c * local.real + s * height + 1j * local.imag)
        height = c * height - s * local.real
    return theta, height, m


def _error(actual, target):
    errors = np.abs(actual - target)
    k = int(errors.argmax())
    if errors[k] <= 2e-6:
        return ""
    return f"sample {k}: absolute error {errors[k]:.9g} exceeds 2e-6"


def checks(bank, pulses):
    s = len(bank["longitudinal"])
    n = bank["n"]
    phases = np.exp(2j * np.pi * np.arange(8 * (n - 1) + 1) / (8 * (n - 1) + 1))
    if not isinstance(pulses, list) or len(pulses) != s:
        pulses = [None] * s
    shots = [_replay(row, phases) if _valid(row, n) else None for row in pulses]
    for j, shot in enumerate(shots):
        if shot is None:
            yield f"longitudinal.{j}", f"blocked: expected {s} shots of {n} finite control pairs"
        else:
            yield f"longitudinal.{j}", _error(shot[1], bank["longitudinal"][j])
    for j, scan in enumerate(bank["overlap"]):
        left, right = shots[j : j + 2]
        if left is None or right is None:
            yield f"overlap.{j}", "blocked: malformed shot"
        else:
            yield f"overlap.{j}", _error((left[2] * right[2].conj()).real, scan)
    if any(shot is None for shot in shots):
        yield "peak", "blocked: malformed shot"
        yield "heat", "blocked: malformed shot"
        return
    drive = np.concatenate([shot[0] for shot in shots])
    k = int(drive.argmax())
    yield "peak", ("" if drive[k] <= bank["peak"] + 1e-7 else f"tick {k}: angle {drive[k]:.9g} above peak")
    w = bank["window"]
    cyclic = np.concatenate((drive, drive[: w - 1]))
    loads = np.convolve(cyclic**2, np.ones(w), mode="valid")
    k = int(loads.argmax())
    yield "heat", ("" if loads[k] <= bank["budget"] + 1e-6 else f"window at tick {k}: load {loads[k]:.9g} over budget")
