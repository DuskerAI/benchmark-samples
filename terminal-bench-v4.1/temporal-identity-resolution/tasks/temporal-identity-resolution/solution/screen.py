"""Max-min panel search with incremental, scenario-specific exchange values."""

import numpy as np
from numba import njit


def _tables(data, members):
    groups = data["groups"]
    n = len(groups)
    quota = data["quota"]
    starts = [0]
    for row in members:
        starts.append(starts[-1] + len(row))

    # The no-loss scenario cannot be worse than any outage. Each additional
    # row after the n singletons is an unordered within-budget exchange.
    losses = [lost for lost in data["losses"] if lost] or [[]]
    edge = np.empty((n, n), np.int32)
    links = []
    for row in members:
        for pos, i in enumerate(row):
            for j in row[:pos]:
                edge[i, j] = edge[j, i] = n + len(links)
                links.append((i, j))
    lanes = len(losses)
    live = np.full((n + len(links), lanes), -1, np.int32)
    for f, lost in enumerate(losses):
        live[lost, f] = 0
    for e, (i, j) in enumerate(links, n):
        live[e] = live[i] & live[j]

    # Inverted index for the flip, forward index for its affected gains.
    occurrences = [[] for _ in groups]
    effects = []
    offsets = [0]
    weights, thresholds = [], []
    for p, (w, k, tests) in enumerate(data["pairs"]):
        weights.append(w)
        thresholds.append(k)
        effects.extend(tests)
        buckets = {}
        for i in tests:
            occurrences[i].append(p)
            peers = buckets.setdefault(groups[i], [])
            effects.extend(edge[i, j] for j in peers)
            peers.append(i)
        offsets.append(len(effects))
    ptr = [0]
    for row in occurrences:
        ptr.append(ptr[-1] + len(row))

    def ints(a):
        return np.asarray(a, np.int32)

    # kind 0: available to add; 1: available to drop; 2: joint correction.
    kind = np.full(len(live), 2, np.int32)
    kind[:n] = 0
    score = np.zeros(lanes, np.int32)
    count = np.repeat(-ints(thresholds)[:, None], lanes, axis=1)
    gain = np.zeros_like(live)
    for p, k in enumerate(thresholds):
        if k == 1:
            for j in effects[offsets[p]:offsets[p + 1]]:
                gain[j] += (weights[p] if j < n else -weights[p]) & live[j]
    delta = np.empty((3, lanes), np.int32)
    state = (live, ints(weights), ints(offsets), ints(effects), ints(ptr),
             ints([p for row in occurrences for p in row]), kind, count, gain, score, delta)
    scale = int(np.sqrt(ptr[-1] / n) * sum(weights) / len(weights) * .5)
    return (state, edge, ints(starts), ints(quota), ints([i for row in members for i in row]), scale)


@njit
def _flip(i, state):
    live, weight, offsets, effects, ptr, occ, kind, count, gain, score, delta = state
    step = 1 - 2 * kind[i]
    kind[i] ^= 1
    for ix in range(ptr[i], ptr[i + 1]):
        p = occ[ix]
        w = weight[p]
        affected = False
        for f in range(len(score)):
            before = count[p, f]  # live selections minus threshold
            after = before + (step & live[i, f])
            count[p, f] = after
            # Insertion benefits at -1, removal costs at 0. If both tests
            # survive and appear in p, a swap leaves its count unchanged:
            # the correction cancels the two single-instrument terms.
            inc = w * (int(after == -1) - int(before == -1))
            dec = w * (int(after == 0) - int(before == 0))
            delta[0, f] = inc
            delta[1, f] = dec
            delta[2, f] = dec - inc
            score[f] += w * (int(after >= 0) - int(before >= 0))
            affected |= inc != 0 or dec != 0
        if affected:
            for q in range(offsets[p], offsets[p + 1]):
                j = effects[q]
                # i's own marginal (conditional on all other selections)
                # stays constant when its selected flag changes.
                if j != i:
                    d = kind[j]
                    for f in range(len(score)):
                        gain[j, f] += delta[d, f] & live[j, f]


@njit
def _tabu(state, edge, starts, quota, members, panel, tabu, tenures, width):
    kind, gain, score = state[6], state[8], state[9]
    # Restore the starting panel by changing only differing decisions.
    for g in range(len(quota)):
        cut = starts[g] + quota[g]
        for pos in range(starts[g], starts[g + 1]):
            i = members[pos]
            if kind[i] != int(pos < cut):
                _flip(i, state)
    best = -1
    for t in range(len(tenures) + 1):
        worst_now = score.min()
        if worst_now > best:
            best = worst_now
            for pos in range(len(panel)):
                panel[pos] = members[pos]
        if t == len(tenures):
            break
        # The capped secondary sum gives credit to improving several
        # stressed scenarios together. Finish each run on the true min.
        remaining = len(tenures) - t
        cap = worst_now + width * min(len(tenures), 2 * remaining) // len(tenures)
        if remaining <= 10:
            cap = 0
        priority = -1
        a, b = -1, -1
        for g in range(len(quota)):
            cut = starts[g] + quota[g]
            for out_pos in range(starts[g], cut):
                i = members[out_pos]
                for in_pos in range(cut, starts[g + 1]):
                    j = members[in_pos]
                    e = edge[i, j]
                    worst = 1 << 30
                    total = 0
                    for f in range(len(score)):
                        value = score[f] + gain[j, f] - gain[i, f] + gain[e, f]
                        worst = min(worst, value)
                        total += min(cap, value)
                    if worst <= best and max(tabu[i], tabu[j]) > t:
                        continue
                    rank = worst + total
                    if rank > priority:
                        priority = rank
                        a, b = out_pos, in_pos
        if a < 0:
            break
        i, j = members[a], members[b]
        members[a], members[b] = j, i
        tabu[i] = t + tenures[t, 0]
        tabu[j] = t + tenures[t, 1]
        _flip(i, state)
        _flip(j, state)
    return best


def _search(state, edge, starts, quota, members, scale, rounds, steps):
    rng = np.random.default_rng(30941)
    n = len(members)
    span = 3 + n // 96
    panel = np.empty_like(members)
    winner = members.copy()
    tabu = np.empty(n, np.int32)
    best = -1
    region = members.copy()
    for epoch in range(rounds):
        # Alternate fresh starts with intensification on the best panel
        # in this region. Recombine complete groups with the global winner
        # so a good slate in one office can transfer to another solution.
        fresh = epoch % 6 == 0
        if fresh:
            local_best = -1
        rate = rng.uniform(.03, .22)
        for g, q in enumerate(quota):
            start, end = starts[g:g + 2]
            if fresh:
                rng.shuffle(members[start:end])
            else:
                parent = region if epoch % 6 < 3 or rng.random() < .35 else winner
                members[start:end] = parent[start:end]
                if start + q < end:
                    for pos in range(start, start + q):
                        if rng.random() < rate:
                            dest = rng.integers(start + q, end)
                            members[pos], members[dest] = members[dest], members[pos]
        tabu.fill(0)
        width = int(scale * rng.integers(4, 15))
        tenures = rng.integers(0, span, size=(steps, 2), dtype=np.int32)
        tenures += int(rng.integers(1, span + 1))
        tenures[-10:] = 1
        value = _tabu(state, edge, starts, quota, members, panel, tabu, tenures, width)
        if value > local_best:
            local_best = value
            region[:] = panel
        if value > best:
            best = value
            winner[:] = panel
    return winner, best


def solve(instance):
    quota = instance["quota"]
    members = [[] for _ in quota]
    for i, g in enumerate(instance["groups"]):
        members[g].append(i)

    # All yields are nonnegative. If no group permits an exchange, the
    # unique legal panel must meet the promised feasible target.
    if instance["target"] <= 0 or not any(0 < q < len(row) for row, q in zip(members, quota)):
        return [row[j] for row, q in zip(members, quota) for j in range(q)]

    # A feasible positive target implies at least one dispute with a test,
    # so the instrument, weight and effect counts are all positive.
    tables = _tables(instance, members)
    starts = tables[2]
    # The denser districts have more gain updates per flip. Scale run
    # lengths deterministically with the size of the forward index.
    effects = tables[0][3]
    steps = min(400, 72_000 * len(instance["groups"]) // len(effects))
    panel, _ = _search(*tables, 30, steps)
    return [int(i) for start, size in zip(starts, quota) for i in panel[start:start + size]]
