"""Recover a cyclic RF pulse bank from longitudinal and overlap scans."""

import json
import sys
import time

import numpy as np

from fit import check, refine, scan_error
from joint import joint_candidates
from pulses import Family, limits
from search import drive_search
from spectra import Spectrum


def families(spec):
    seen = set()
    for cfg in spec.families():
        key = cfg[1].tobytes()
        if key in seen:
            continue
        seen.add(key)
        yield Family(spec, *cfg)


def solve(data, timeout=111):
    deadline = time.monotonic() + timeout
    rng = np.random.default_rng(6507)
    best_score = np.inf
    answer = np.zeros((len(data["longitudinal"]), data["n"]), complex)

    def remember(u):
        nonlocal best_score, answer
        p, b = limits(u, data["window"])
        quality = max(scan_error(u, spec), 20 * (p - data["peak"]), 2 * (b - data["budget"]))
        if quality < best_score:
            best_score, answer = quality, u

    def attempt(fs, until):
        nonlocal answer
        if not fs:
            return False
        job = drive_search(fs, data, until, rng)
        tried.add(job.f.base.tobytes())
        u, err = job.f.recover(job.x)
        if check(u, spec, data):
            answer = u
            return True
        if not np.isfinite(u).all():
            return False
        if job.best < 1.45 and err < 0.6 and time.monotonic() < deadline:
            u = refine(u, spec, data, deadline, steps=55)
            if check(u, spec, data):
                answer = u
                return True
        remember(u)
        return False

    for tol in (2.0e-7, 3.0e-9, 5.0e-6, 1.0e-4):
        if time.monotonic() >= deadline:
            break
        spec = Spectrum(data, tol=tol)
        fs = list(families(spec))
        tried = set()
        if fs:
            # Reserve time to revisit near-coincident roots if this
            # orientation is not accurate enough to reproduce the data.
            err = min(f.recover(f.radix - 1)[1] for f in fs)
            until = deadline - 1 if err < 1e-5 else min(deadline, time.monotonic() + 1.0)
            if attempt(fs, until):
                return answer
            for f in fs:
                if f.base.tobytes() in tried or time.monotonic() >= deadline:
                    continue
                if attempt([f], min(deadline, time.monotonic() + 1.0)):
                    return answer
        if not spec.cap.any() or time.monotonic() >= deadline:
            break
        # Now share the unknown counts between adjacent pair solves.
        for cfg in joint_candidates(spec):
            if time.monotonic() >= deadline:
                break
            key = cfg[1].tobytes()
            if key in tried:
                continue
            f = Family(spec, *cfg)
            if attempt([f], min(deadline, time.monotonic() + 1.5)):
                return answer
    # For particularly ill-conditioned banks a small RMS misfit can
    # hide a few bad readings. Progressively favor the largest errors.
    if best_score < 0.05 and time.monotonic() < deadline:
        trial = answer
        for power in (2, 4, 8, 12, 2, 6, 12):
            trial = refine(trial, spec, data, deadline, steps=420, power=power)
            if check(trial, spec, data):
                return trial
            remember(trial)
            if time.monotonic() >= deadline:
                break
    return answer


def protect_drive(u, data):
    """Keep both hard limits even if the numerical search times out."""
    p, b = limits(u, data["window"])
    if p <= data["peak"] + 9.99e-8 and b <= data["budget"] + 9.99e-7:
        return u
    theta = 2 * np.arctan(abs(u.ravel()))
    theta = np.minimum(theta, max(0.0, data["peak"] + 5e-8))
    w = data["window"]
    for start in range(len(theta)):
        idx = (start + np.arange(w)) % len(theta)
        energy = theta[idx] @ theta[idx]
        if energy > data["budget"] + 5e-7:
            theta[idx] *= np.sqrt(max(0.0, data["budget"] + 5e-7) / energy)
    return np.tan(0.5 * theta.reshape(u.shape)) * np.exp(1j * np.angle(u))


def main():
    data = json.load(sys.stdin)
    with np.errstate(all="ignore"):
        u = protect_drive(solve(data), data)
    json.dump(np.stack([u.real, u.imag], axis=-1).tolist(), sys.stdout, allow_nan=False)


if __name__ == "__main__":
    main()
