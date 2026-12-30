"""Set packing with activation costs: anneal whole ruin/refill transactions."""
import math

import numpy as np
from numba import njit


@njit
def _value(p, plans, fees, freq):
    value = plans[p, 2]
    for j in range(3 + plans[p, 0], 3 + plans[p, 0] + plans[p, 1]):
        c = plans[p, j]
        if freq[c] == 0:
            value -= fees[c]
    return value


@njit
def _apply(p, sign, plans, fees, owner, freq):
    end = 3 + plans[p, 0]
    for j in range(3, end):
        owner[plans[p, j]] = p if sign > 0 else -1
    delta = sign * plans[p, 2]
    for j in range(end, end + plans[p, 1]):
        c = plans[p, j]
        if freq[c] == (sign < 0):
            delta -= sign * fees[c]
        freq[c] += sign
    return delta


@njit
def _free(p, plans, owner):
    for j in range(3, 3 + plans[p, 0]):
        if owner[plans[p, j]] >= 0:
            return False
    return True


@njit
def _block(p, plans, blocks, ptr, adj):
    for j in range(3, 3 + plans[p, 0]):
        r = plans[p, j]
        for k in range(ptr[r], ptr[r + 1]):
            blocks[adj[k]] += 1


@njit
def _search(plans, fees, records, ptr, adj, rounds, scale):
    np.random.seed(415092)
    size = len(plans)
    owner = np.full(records, -1, np.int32)
    freq = np.zeros(len(fees), np.int32)
    blocks = np.zeros(size, np.int32)
    pool = np.empty(size, np.int32)
    added = np.empty(size, np.int32)
    lost = np.empty(size, np.int32)
    seeds = np.empty(3, np.int32)
    best = np.zeros(size, np.bool_)
    score = top = 0
    start = 0
    cycle = rounds // 2
    peak = .38 * scale * ptr[records] / size
    for step in range(rounds + 2 * size):
        # Spend half the budget on a long anneal, the rest on shorter,
        # milder reheats about the best complete packing found so far.
        if step <= rounds and step == start + cycle:
            start = step
            cycle = rounds // 4
            peak *= .57
            owner[:] = -1
            freq[:] = 0
            blocks[:] = 0
            for i in range(size):
                if best[i]:
                    _apply(np.int32(i), 1, plans, fees, owner, freq)
                    _block(np.int32(i), plans, blocks, ptr, adj)
            score = top
        if step >= rounds:
            # Finish with two cold sweeps. Try even the low-ranked pivots,
            # and let a selected plan be dropped without replacement.
            heat = 0.
            i = step - rounds
            p = i if i < size else 2 * size - i - 1
            mode = 6
        else:
            heat = peak * (1 - (step - start) / cycle)
            # Tournament bias towards good yield per record. Sometimes
            # discount unpaid fees to cross a notification barrier.
            discount = np.random.random()
            rank = -1.e20
            p = -1
            price = scale * np.random.random() * 1.6
            for _ in range(1 + step % 10):
                q = int(np.random.random() * size)
                if owner[plans[q, 3]] == q:
                    continue
                gross = plans[q, 2]
                value = (gross + discount * (_value(q, plans, fees, freq) - gross)
                         - price * blocks[q]) / plans[q, 0]
                if value > rank:
                    p, rank = q, value
            if p < 0:
                continue
            mode = step % 23
        seeds[0] = p
        count = 1
        if mode < 3 and plans[p, 1]:
            # Open a customer jointly or release a neighbourhood linked
            # by one notification, not just the records of one repair.
            c = plans[p, 3 + plans[p, 0] + int(np.random.random() * plans[p, 1])]
            a, b = ptr[records + c], ptr[records + c + 1]
            for _ in range(4):
                q = adj[a + int(np.random.random() * (b - a))]
                if q != p:
                    seeds[count] = q
                    count += 1
                    if count == 3:
                        break
        elif mode < 6:
            # Follow a displaced plan out to an adjacent alternative.
            r = plans[p, 3 + int(np.random.random() * plans[p, 0])]
            q = owner[r]
            if q >= 0:
                r = plans[q, 3 + int(np.random.random() * plans[q, 0])]
                seeds[1] = adj[ptr[r] + int(np.random.random() * (ptr[r + 1] - ptr[r]))]
                count = 2

        release = owner[plans[p, 3]] == p
        n = drops = gains = delta = 0
        for i in range(count):
            q = seeds[i]
            for j in range(3, 3 + plans[q, 0]):
                old = owner[plans[q, j]]
                if old >= 0:
                    lost[drops] = old
                    drops += 1
                    delta += _apply(old, -1, plans, fees, owner, freq)
                    # blocks counts occupied records, not distinct occupants.
                    # Only a last release puts a proposal in the refill pool.
                    for h in range(3, 3 + plans[old, 0]):
                        r = plans[old, h]
                        for k in range(ptr[r], ptr[r + 1]):
                            t = adj[k]
                            blocks[t] -= 1
                            pool[n] = t
                            n += blocks[t] == 0

        # Force the pivot on most moves. On joint moves let the additional
        # proposals through even at a loss: each can help pay for the rest.
        force = count if mode == 0 else 1
        if release or (mode in (2, 5) and drops):
            force = 0
        for i in range(force):
            q = seeds[i]
            if _free(q, plans, owner):
                added[gains] = q
                gains += 1
                delta += _apply(q, 1, plans, fees, owner, freq)

        # Rerank every time a notification is activated. Previously
        # unprofitable plans can become competitive during the refill.
        offset = np.random.random() * 5
        while n:
            rank = 0.
            p = -1
            live = 0
            for i in range(n):
                q = pool[i]
                if _free(q, plans, owner):
                    pool[live] = q
                    live += 1
                    value = _value(q, plans, fees, freq) / (plans[q, 0] + offset)
                    if value > rank:
                        p, rank = q, value
            if p == -1:
                break
            added[gains] = p
            gains += 1
            delta += _apply(np.int32(p), 1, plans, fees, owner, freq)
            n = live

        if delta >= 0 or (heat > 0 and np.random.random() < math.exp(delta / heat)):
            # Update the inverse index only for the accepted version of
            # the refill, never for speculative proposals and their undo.
            for i in range(gains):
                _block(added[i], plans, blocks, ptr, adj)
            score += delta
            if score > top:
                top = score
                for p in range(size):
                    best[p] = owner[plans[p, 3]] == p
        else:
            for i in range(gains):
                _apply(added[i], -1, plans, fees, owner, freq)
            for i in range(drops):
                _apply(lost[i], 1, plans, fees, owner, freq)
                _block(lost[i], plans, blocks, ptr, adj)
    return best, top


def _pack(instance):
    offers, records = instance['plans'], instance['records']
    fees = np.asarray(instance['fees'], dtype=np.int32)
    width = max(len(r) + len(c) for _, r, c in offers)
    plans = np.empty((len(offers), 3 + width), dtype=np.int32)
    by_id = [[] for _ in range(records + len(fees))]
    units = 0
    for p, (gross, rows, customers) in enumerate(offers):
        length = 3 + len(rows) + len(customers)
        plans[p, :length] = len(rows), len(customers), gross, *rows, *customers
        units += gross / len(rows)
        for r in rows:
            by_id[r].append(p)
        for c in customers:
            by_id[records + c].append(p)
    ptr = np.cumsum([0] + [len(group) for group in by_id], dtype=np.int32)
    adj = np.fromiter((p for group in by_id for p in group), dtype=np.int32, count=ptr[-1])
    # An expensive customer warrants a hotter first pass. The average
    # record return remains the dominant temperature scale.
    unit = units / len(offers)
    exposure = fees.mean() if len(fees) else 0.
    return plans, fees, records, ptr, adj, .70 * unit + .22 * exposure


def solve(instance):
    if not instance['plans']:
        return []
    plans, fees, records, ptr, adj, scale = _pack(instance)
    rounds = min(120 * len(plans), 245000)
    best, _ = _search(plans, fees, records, ptr, adj, rounds, scale)
    return np.flatnonzero(best).tolist()
