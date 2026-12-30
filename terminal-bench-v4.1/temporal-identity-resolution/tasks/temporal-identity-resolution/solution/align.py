"""Permutation search for the crosswalk, with exact incremental swap costs."""

from random import Random

import numpy as np
from numba import njit


@njit
def _delta(flow, price, fees, p, i, j):
    # price[a,b] is distance[p[a],p[b]]. Undo the two diagonal terms:
    # the relationship between i and j itself doesn't change in a swap.
    change = 2 * flow[i, j] * price[i, j]
    change += fees[i, p[j]] + fees[j, p[i]] - fees[i, p[i]] - fees[j, p[j]]
    for k in range(len(p)):
        # Weights are at most 10,000. One product fits in a vector lane,
        # but the sum and cached deltas need 64 bits.
        change += np.int32((flow[i, k] - flow[j, k]) * (price[j, k] - price[i, k]))
    return change


@njit
def _swap(flow, price, fees, p, delta, work, r, s):
    n = len(p)
    step = delta[r, s]
    # For disjoint swaps only the four links crossing between the pairs
    # change. Save the old incident costs before the triangular update.
    for i in range(n):
        work[0, i] = flow[r, i] - flow[s, i]
        work[1, i] = price[r, i] - price[s, i]
        work[2, i] = (delta[min(i, r), max(i, r)]
                      + delta[min(i, s), max(i, s)] - step)
    for i in range(n):
        a, b = work[0, i], work[1, i]
        for j in range(i + 1, n):
            delta[i, j] += np.int32((a - work[0, j]) * (b - work[1, j]))

    p[r], p[s] = p[s], p[r]
    for k in range(n):
        price[r, k], price[s, k] = price[s, k], price[r, k]
    for k in range(n):
        price[k, r], price[k, s] = price[k, s], price[k, r]
    # On three indices the sum over even permutations equals that over
    # odd ones by symmetry. Thus only one new dot product per i is needed:
    # new(ri) + new(si) = old(ri) + old(si) - old(rs), including fees.
    for i in range(n):
        if i != r and i != s:
            cost = _delta(flow, price, fees, p, r, i)
            delta[min(i, r), max(i, r)] = cost
            delta[min(i, s), max(i, s)] = work[2, i] - cost
    delta[r, s] = -step


@njit
def _tabu(flow, distance, fees, start, limit, patience, strict, seed):
    n = len(start)
    p = start.copy()
    price = np.empty_like(distance)
    delta = np.zeros((n, n), np.int64)
    work = np.empty((3, n), np.int64)
    expires = np.zeros((n, n), np.int32)
    score = 0
    for i in range(n):
        score += fees[i, p[i]]
        for j in range(n):
            price[i, j] = distance[p[i], p[j]]
        for j in range(i):
            score += flow[i, j] * price[i, j]
            delta[j, i] = _delta(flow, price, fees, p, j, i)

    best = score
    last = 0
    for t in range(limit):
        change = 1 << 60
        r, s = 0, 1
        for i in range(n):
            for j in range(i + 1, n):
                d = delta[i, j]
                if d < change:
                    # The two variants bar either lost assignment, or only
                    # their conjunction. A new record overrides both rules.
                    a = expires[i, p[j]] > t
                    b = expires[j, p[i]] > t
                    if score + d >= best and ((a or b) if strict else (a and b)):
                        continue
                    change, r, s = d, i, j
        seed = seed * 48271 % 2147483647
        expires[r, p[r]] = t + 2 + seed % n
        seed = seed * 48271 % 2147483647
        expires[s, p[s]] = t + 2 + seed % n
        _swap(flow, price, fees, p, delta, work, r, s)
        score += change
        if score < best:
            best, last = score, t
            for i in range(n):
                start[i] = p[i]
        if t - last >= patience:
            break
    return best, t + 1


@njit
def _polish(flow, distance, fees, p):
    # Best descent over transpositions and BOTH orientations of 3-cycles.
    # move[i,j] prices changing i alone; links inside a cycle need correcting
    # because both endpoints change simultaneously.
    n = len(p)
    price = np.empty_like(distance)
    move = np.empty((n, n), np.int64)
    while True:
        for i in range(n):
            for j in range(n):
                price[i, j] = distance[p[i], p[j]]
        for i in range(n):
            for j in range(n):
                cost = np.int64(fees[i, p[j]])
                for k in range(n):
                    cost += np.int32(flow[i, k] * price[j, k])
                move[i, j] = cost
            base = move[i, i]
            for j in range(n):
                move[i, j] -= base
        best = 0
        a, b, c = 0, 0, -1
        for i in range(n):
            for j in range(i + 1, n):
                x = price[i, j]
                d = move[i, j] + move[j, i] + 2 * flow[i, j] * x
                if d < best:
                    best, a, b, c = d, i, j, -1
                for k in range(j + 1, n):
                    y, z = price[j, k], price[i, k]
                    inside = flow[i, j] * x + flow[j, k] * y + flow[i, k] * z
                    skew = (flow[i, j] * (y - z) + flow[j, k] * (z - x)
                            + flow[i, k] * (x - y))
                    d = move[i, j] + move[j, k] + move[k, i] + inside + skew
                    if d < best:
                        best, a, b, c = d, i, j, k
                    d = move[i, k] + move[k, j] + move[j, i] + inside - skew
                    if d < best:
                        best, a, b, c = d, i, k, j
        if best == 0:
            return
        if c < 0:
            p[a], p[b] = p[b], p[a]
        else:
            p[a], p[b], p[c] = p[b], p[c], p[a]


def _child(draw, elite, n):
    # Bias toward better parents. Copy selected assignments from the second
    # parent via swaps, so agreed assignments survive and no repair is needed.
    parent = int(len(elite) * draw() ** 2)
    p = elite[parent][1].copy()
    if len(elite) > 1 and draw() < 0.6:
        mate = int((len(elite) - 1) * draw())
        other = elite[mate + (mate >= parent)][1]
        where = np.empty_like(p)
        where[p] = np.arange(n)
        fraction = 0.12 + 0.48 * draw()
        for i in range(n):
            if draw() < fraction:
                j = where[other[i]]
                where[p[i]], where[p[j]] = j, i
                p[i], p[j] = p[j], p[i]
        kicks = int(draw() * n / 25)
    else:
        kicks = 2 + int(n * (0.025 + 0.18 * draw() ** 2))
    for _ in range(kicks):
        i, j = int(n * draw()), int(n * draw())
        p[i], p[j] = p[j], p[i]
    return p


def solve(instance):
    flow, distance, fees = (np.asarray(instance[k], dtype=np.int32)
                            for k in ("flow", "distance", "fees"))
    n = len(flow)
    draw = Random(84673).random
    elite = []
    remaining = min(128 * n * n, 800_000_000 // (n * n))
    epoch = 0
    while remaining > 0:
        # Fresh starts remain useful when different basins share few pairs.
        if epoch < 5 or epoch % 7 == 0:
            p = np.arange(n)
            for i in range(n - 1, 0, -1):
                j = int((i + 1) * draw())
                p[i], p[j] = p[j], p[i]
        else:
            p = _child(draw, elite, n)
        strict = draw() < 0.4
        patience = 2 + int(2 * draw()) if strict else 3 + int(6 * draw())
        score, moves = _tabu(flow, distance, fees, p, min(remaining, 20 * n),
                             patience * n, strict, 1 + int(2147483646 * draw()))
        remaining -= moves
        epoch += 1
        # Compete against close relatives first, to preserve distinct basins.
        for k, (old, q) in enumerate(elite):
            if np.count_nonzero(q != p) < n // 6:
                if score < old:
                    elite[k] = (score, p)
                break
        else:
            elite.append((score, p))
        elite.sort(key=lambda item: item[0])
        del elite[10:]
    winner = elite[0][1]
    _polish(flow, distance, fees, winner)
    return winner.tolist()
