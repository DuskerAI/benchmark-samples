"""Plan shared resident pages. Each block requires one of a list of masks."""
import math
import time
from functools import reduce
from operator import and_, or_

import numpy as np


def simplify(groups, budget):
    """Remove redundant masks and include pages forced in every choice."""
    used = 0
    while True:
        cost = budget - used.bit_count()
        if cost < 0:
            return None
        new = []
        required = used
        for g in groups:
            opts = set(m & ~used for m in g)
            if 0 in opts:
                continue
            keep = []
            for m in sorted(opts, key=int.bit_count):
                if m.bit_count() > cost:
                    break
                if len(opts) > 512 or not any(m & a == a for a in keep):
                    keep.append(m)
            if not keep:
                return None
            required |= reduce(and_, keep)
            if len(keep) > 1:
                new.append(keep)
        groups = new
        if required == used:
            return groups, used
        used = required


def greedy(groups, budget):
    u = 0
    for g in groups:
        u = min((u | x for x in g), key=int.bit_count)
        if u.bit_count() > budget:
            return None
    return u


def ranking_table(n, budget):
    # For a partial cache of size s and a candidate whose union has
    # size t, what fraction of size-budget completions include it?
    # Store -log(1-fraction) for adding over alternative programs.
    table = np.zeros((budget+1, 65), dtype=np.float32)
    counts = []
    for s in range(budget+1):
        completions = math.comb(n-s, budget-s)
        counts.append(math.log(completions))
        table[s, s] = np.inf
        for t in range(s+1, budget+1):
            f = math.comb(n-t, budget-t) / completions
            table[s, t] = -math.log1p(-f)
    return table.ravel(), np.array(counts)


def plan(groups, n, budget, deadline):
    table, log_count = ranking_table(n, budget)
    arrays = [np.array(g, dtype=np.uint64) for g in groups]
    size = max(len(g) for g in groups)
    chunk = max(1, min(8192, 1000000//size))
    rng = np.random.default_rng(481)

    def evaluate(states, weights, factor):
        """Rank partial caches approximately. Dead ends and solutions
        are determined exactly. The approximation is only for ordering.
        """
        costs = np.bitwise_count(states)
        score = log_count[costs]*factor
        off = costs.astype(np.intp)*65
        hardest = np.full(len(states), np.inf, dtype=np.float32)
        next_group = np.zeros(len(states), dtype=np.uint8)
        for i, g in enumerate(arrays):
            t = np.bitwise_count(states | g[:, None])
            w = table[off + t].sum(axis=0)
            score += np.log(1e-30 - np.expm1(-w))
            w *= weights[i]
            np.copyto(next_group, i, where=(w < hardest))
            np.minimum(hardest, w, out=hardest)
        score[hardest == 0] = -np.inf
        score[np.isinf(hardest)] = np.inf
        return score, next_group

    def children(states, ix):
        out = []
        for i in np.unique(ix):
            a = (states[ix == i] | arrays[i][:, None]).ravel()
            a = a[np.bitwise_count(a) <= budget]
            if len(a):
                out.append(a)
        if not out:
            return np.empty(0, dtype=np.uint64)
        return np.unique(np.concatenate(out))

    def ranked_search(width, weights, factor, stop):
        # Branch on the least easily covered group for each state.
        # No partial state can need more steps than there are groups.
        states = np.zeros(1, dtype=np.uint64)
        clipped = False
        while len(states):
            batches = []
            for i in range(0, len(states), chunk):
                if time.monotonic() > stop:
                    return None, False
                batches.append(evaluate(states[i:i+chunk], weights, factor))
            score, ix = map(np.concatenate, zip(*batches))
            if score.max() == np.inf:
                return int(states[score.argmax()]), True
            take = np.flatnonzero(score > -np.inf)
            if len(take) > width:
                clipped = True
                take = take[np.argpartition(-score[take], width)[:width]]
            states = children(states[take], ix[take])
        return None, not clipped

    def exhaustive(states):
        # Batch a depth-first search. Prune whenever one block has no
        # choice within budget. Branch on the largest required increase.
        if time.monotonic() > deadline:
            raise TimeoutError
        costs = np.bitwise_count(states)
        worst = costs
        ix = np.zeros(len(states), dtype=np.uint8)
        for i, g in enumerate(arrays):
            need = np.bitwise_count(states | g[:, None]).min(axis=0)
            np.copyto(ix, i, where=(need > worst))
            worst = np.maximum(worst, need)
            if i % 4 == 3:
                good = worst <= budget
                if not good.any():
                    return None
                if good.sum() < len(states)*0.6:
                    states, ix, costs, worst = states[good], ix[good], costs[good], worst[good]
        sol = np.flatnonzero(worst == costs)
        if len(sol):
            return int(states[sol[0]])
        ok = worst <= budget
        new = children(states[ok], ix[ok])
        step = min(2048, chunk)
        if len(new) > step:
            new = new[np.bitwise_count(new).argsort()]
        for j in range(0, len(new), step):
            hit = exhaustive(new[j:j+step])
            if hit is not None:
                return hit
        return None

    stop = time.monotonic() + max(0, (deadline-time.monotonic())*0.45)
    for i, factor in enumerate([1, .7, 1, .3, .5, .7, 1, .3, .5, .7, 1, .5]):
        if time.monotonic() >= stop:
            break
        weights = np.ones(len(groups)) if i == 0 else rng.uniform(.5, 1.5, len(groups))
        width = min(1024*4**(i//4), max(1, 500000//size))
        result, done = ranked_search(width, weights, factor, stop)
        if done:
            return result
    return exhaustive(np.zeros(1, dtype=np.uint64))


def search(groups, budget, deadline):
    simple = simplify(groups, budget)
    if simple is None:
        return None
    groups, forced = simple
    if not groups:
        return forced
    groups.sort(key=lambda g:(len(g), -g[0].bit_count()))
    budget -= forced.bit_count()
    result = greedy(groups, budget)
    if result is None:
        pages = reduce(or_, (m for g in groups for m in g))
        result = plan(groups, pages.bit_count(), budget, deadline)
    return None if result is None else result | forced
