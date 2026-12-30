"""Simultaneously fit all pairs when individual phase fits are ill-conditioned."""

from itertools import product

import numpy as np

from spectra import improve_fit, pair_fit


def joint_candidates(sp):
    """Use a single count for a root seen from both sides of a shot.

    For a root shared by a whole connected block, the data identify
    only differences, so use differences as the unknowns instead.
    """
    s, k = sp.L.shape
    position = np.full_like(sp.cap, -1)
    shared = np.zeros_like(sp.cap, bool)
    for block in sp.blocks:
        shared[block] = sp.cap[block].min(axis=0) > 0
    active = (sp.cap > 0) & ~shared
    position[active] = np.arange(active.sum())
    linked = ~(sp.blank[1:] | sp.blank[:-1])
    diffs = shared[1:] & shared[:-1] & linked[:, None]
    position[:-1][diffs] = active.sum() + np.arange(diffs.sum())
    lo = np.r_[np.zeros(active.sum(), int), -sp.cap[1:][diffs]]
    hi = np.r_[sp.cap[active], sp.cap[:-1][diffs]]
    if not len(lo):
        return
    M = np.zeros((s - 1, k, len(lo)))
    rhs = np.zeros((s - 1, k))
    offset = np.zeros_like(rhs)
    for j, model in enumerate(sp.models):
        if model is None:
            continue
        idx, P, v, c = model
        rhs[j] = v
        offset[j] = P @ c
        for i, row in zip(idx, P.T):
            if position[j, i] >= 0:
                M[j, :, position[j, i]] += row
            if active[j + 1, i]:
                M[j, :, position[j + 1, i]] -= row
    M = M.reshape(-1, len(lo))
    # Choose relative signs by first checking count compatibility.
    guesses = []
    for signs in product(range(2), repeat=s - 1):
        if signs[0]:
            continue
        delta = np.stack([edge[sign] for edge, sign in zip(sp.edges, signs)])
        _, free = sp.offsets(delta)
        guesses.append((-np.minimum(free, 0).sum(), signs))
    guesses.sort()
    best = guesses[0][0]
    for viol, signs in guesses:
        if viol > best + 6:
            break
        for inv in range(2):
            choice = tuple(x ^ inv for x in signs)
            target = (offset + (1.0 - 2 * np.array(choice)[:, None]) * rhs).ravel()
            # In the absence of delays the inverted choice is obtained
            # for free by replacing each count by its complement.
            both = not sp.cap[:, -1].any()
            if both and inv:
                break
            center = (hi + lo) * 0.5
            vel = target - M @ center
            prev = set()
            for eps in (1e-9, 1e-6, 1e-12, 1e-4):
                y = pair_fit(M, vel, center, lo, hi, eps)
                y = improve_fit(M, vel, center, lo, hi, y)
                x = np.zeros_like(sp.cap)
                x[active] = y[: active.sum()]
                delta = x[:-1] - x[1:]
                delta[diffs] = y[active.sum() :]
                base, free = sp.offsets(delta)
                if np.min(free) < 0 or base.tobytes() in prev:
                    continue
                prev.add(base.tobytes())
                yield choice, base, free
                if both:
                    yield tuple(x ^ 1 for x in choice), sp.cap - base - free, free
