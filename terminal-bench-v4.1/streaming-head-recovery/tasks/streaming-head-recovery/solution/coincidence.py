"""Resolve a complete set of intensity readings, even if the whole burst dies out."""
from itertools import product

import numpy as np
from scipy.linalg import qr


def _candidates(design, magnitude, rows, target, k):
    # A zero reading fixes a coordinate outright. For the rest, a global
    # negation preserves all magnitudes, so enumerate only relative signs.
    d = len(target)
    active = magnitude[rows] != 0
    if not active.any():
        return [] if magnitude.any() else [np.zeros((d, d))]
    basis = np.linalg.inv(design[rows])[:, active] * magnitude[rows[active]]
    bits = np.arange(basis.shape[1] - 1)
    size = 1 << len(bits)
    matches = []
    for start in range(0, size, 4096):
        ids = np.arange(start, min(start + 4096, size))
        signs = np.ones((len(ids), basis.shape[1]))
        signs[:, 1:] -= 2 * ((ids[:, None] >> bits) & 1)
        trial = (signs @ basis.T).reshape(-1, d, d)
        powered = np.linalg.matrix_power(trial, k)
        for sign in (-1, 1):
            good = np.linalg.norm(powered * sign**k - target, axis=(1, 2)) < 1e-8
            for matrix in trial[good]:
                # The other measurements constrain the signs of the basis
                # readings; they do not introduce independent sign choices.
                if np.allclose(abs(design @ matrix.ravel()), magnitude, rtol=1e-8, atol=1e-8):
                    matches.append(matrix * sign)
    return matches


def intensity(cal, L, R):
    d = cal['width']
    count = cal['alphabet']
    k = cal['stride']
    readings = [[] for _ in range(count)]
    mixed = []
    for a, b, y in cal['pairs']:
        if a == b:
            readings[a['word'][0]].append((a, np.sqrt(y)))
        else:
            mixed.append((a, b, y))
    if any(len(row) < d*d for row in readings):
        return None

    # Check every token before any exponential work. With at most 48 pairs
    # and at least two tokens a complete design has width at most four.
    designs = []
    for row in readings:
        design = np.array([np.outer(t['launch'] @ L, R @ t['pickup']).ravel() for t, _ in row])
        _, pivots = qr(design.T, mode='r', pivoting=True)
        rows = pivots[:d*d]
        if np.linalg.matrix_rank(design[rows]) != d*d:
            return None
        designs.append((design, np.array([v for _, v in row]), rows))

    blocks = np.linalg.pinv(L) @ cal['bursts'] @ np.linalg.pinv(R)
    repeat = (count**k - 1) // (count - 1)
    bank = [_candidates(*design, blocks[token * repeat], k)
            for token, design in enumerate(designs)]

    def score(tap, matrix):
        return (tap['launch'] @ L) @ matrix @ (R @ tap['pickup'])

    for tap, sign in cal['polarity']:
        i = tap['word'][0]
        bank[i] = [A for A in bank[i] if score(tap, A) * sign > 0]
    for tap, value in cal['levels']:
        i = tap['word'][0]
        bank[i] = [A for A in bank[i] if np.isclose(score(tap, A), value, rtol=1e-8, atol=1e-8)]

    valid = []
    for matrices in product(*bank):
        if any(not np.isclose(score(a, matrices[a['word'][0]]) * score(b, matrices[b['word'][0]]),
                              value, rtol=1e-8, atol=1e-8) for a, b, value in mixed):
            continue
        ops = np.stack(matrices)
        seq = ops
        for _ in range(k - 1):
            seq = (seq[:, None] @ ops).reshape(-1, d, d)
        if np.max(abs(seq - blocks)) < 1e-8:
            valid.append(ops)
    result, = valid
    return result
