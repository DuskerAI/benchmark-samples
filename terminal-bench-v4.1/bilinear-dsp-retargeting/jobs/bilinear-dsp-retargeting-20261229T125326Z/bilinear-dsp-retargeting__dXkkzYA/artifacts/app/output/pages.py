"""A single resident cache shared across independent choice groups."""
import time
import math
import random
import numpy as np


def minimize(group):
    # Page supersets never help.
    ordered = sorted(set(group), key=int.bit_count)
    if len(ordered) > 1200:
        return ordered
    masks = []
    for p in ordered:
        if not any(q & p == q for q in masks):
            masks.append(p)
    return masks


def reduce_groups(groups, B):
    fixed = 0
    while True:
        common = fixed
        new = []
        for group in groups:
            g = minimize([p & ~fixed for p in group if (p | fixed).bit_count() <= B])
            if not g:
                return None, []
            if g[0]:
                h = g[0]
                for p in g[1:]:
                    h &= p
                common |= h
                new.append(g)
        if fixed == common:
            return fixed, new
        fixed, groups = common, new


def greedy(groups, B, rng, trials):
    # Prefer low incremental costs, breaking ties by future reuse.
    freq = [0.0]*64
    for group in groups:
        for mask in group:
            while mask:
                bit = mask & -mask
                freq[bit.bit_length()-1] += 1/len(group)
                mask ^= bit
    weight = {}
    for g in groups:
        for m in g:
            weight[m] = sum(freq[i] for i in range(64) if (1 << i) & m)
    order = list(groups)
    for trial in range(trials):
        used = 0
        if trial:
            rng.shuffle(order)
        for g in order:
            if not trial:
                p = min(g, key=lambda m: ((m | used).bit_count(), -weight[m]))
            else:
                p = min(g, key=lambda m: (m | used).bit_count()+rng.random()*2-weight[m]*0.015)
            used |= p
            if used.bit_count() > B:
                break
        if used.bit_count() <= B:
            return used
    return None


def small_search(groups, B):
    def search(used, k):
        for i in range(k, len(groups)):
            g = groups[i]
            if any(p & used == p for p in g):
                continue
            for v in sorted((p | used for p in g), key=int.bit_count):
                if v.bit_count() > B:
                    break
                ans = search(v, i+1)
                if ans is not None:
                    return ans
            return None
        return used
    return search(0, 0)


def unique_masks(items):
    x = np.sort(np.concatenate(items))
    return x[np.r_[True, x[:-1] != x[1:]]] if len(x) else x


def beam(groups, B, width, deadline):
    """Rank partial caches by estimated number of feasible extensions."""
    universe = 0
    for g in groups:
        for p in g:
            universe |= p
    n = universe.bit_count()
    if n <= B:
        return universe
    masks = [np.array(g, dtype=np.uint64) for g in groups]
    # A uniformly random B-page extension of a c-page cache contains
    # any given v-page superset with the following binomial probability.
    # Tabulate -log(1-probability) for fast coverage estimates.
    weights = np.zeros((n+1, n+1))
    logcnt = np.zeros(n+1)
    for c in range(B+1):
        total = math.comb(n-c, B-c)
        logcnt[c] = math.log(total)
        weights[c, c] = 1e80
        for v in range(c+1, B+1):
            weights[c, v] = -math.log1p(-math.comb(n-v, B-v)/total)
    chunk = max(1, 1200000//max(map(len, groups)))
    U = np.array([0], dtype=np.uint64)
    for _ in range(len(groups)+1):
        scores, choices = [], []
        for start in range(0, len(U), chunk):
            if time.monotonic() > deadline:
                return None
            u = U[start:start+chunk]
            count = np.bitwise_count(u)
            score = logcnt[count]
            low = np.full(len(u), 1e70)
            choice = np.full(len(u), -1, dtype=np.int32)
            for k, g in enumerate(masks):
                d = np.bitwise_count(g[:, None] | u)
                w = weights[count, d].sum(axis=0)
                better = w < low
                np.minimum(low, w, out=low)
                choice[better] = k
                score += np.log(np.maximum(1e-200, -np.expm1(-w)))
            done = choice < 0
            if done.any():
                return int(u[done.argmax()])
            score[low == 0] = -np.inf
            scores.append(score)
            choices.append(choice)
        score = np.concatenate(scores)
        valid = np.flatnonzero(np.isfinite(score))
        if not len(valid):
            return None
        if len(valid) > width:
            valid = valid[np.argpartition(score[valid], -width)[-width:]]
        U = U[valid]
        choice = np.concatenate(choices)[valid]
        children = []
        for k in np.unique(choice):
            v = U[choice == k, None] | masks[k]
            children.append(v[np.bitwise_count(v) <= B])
        U = unique_masks(children)
    return None


def batch_search(groups, B, deadline):
    # Run a branch and bound search on many partial caches simultaneously.
    # For each cache, branch on an unsatisfied group with few options and
    # high incremental cost. Discard it if any group is already infeasible.
    bysize = sorted(groups, key=lambda g:(len(g), -g[0].bit_count()))
    masks = [np.array(g, dtype=np.uint64) for g in bysize]
    batch = max(512, min(8192, 250000//max(map(len, groups))))
    stack = [np.zeros(1, dtype=np.uint64)]
    while stack:
        if time.monotonic() > deadline:
            return None
        U = stack.pop()
        cost = np.bitwise_count(U)
        best = np.full(len(U), -1, dtype=np.int16)
        choice = np.full(len(U), -1, dtype=np.int16)
        valid = np.ones(len(U), bool)
        for k, g in enumerate(masks):
            d = np.bitwise_count(g[:, None] | U)
            lo = d.min(axis=0)
            valid &= lo <= B
            score = 16*(lo.astype(np.int16)-cost) - (d <= B).sum(axis=0, dtype=np.int16)
            select = (lo > cost) & ((score > best) | (choice < 0))
            best[select] = score[select]
            choice[select] = k
            if k%4 == 3 and valid.sum() < len(U)*0.75:
                if not valid.any():
                    break
                U, cost, best, choice = (x[valid] for x in (U, cost, best, choice))
                valid = np.ones(len(U), bool)
        if not valid.any():
            continue
        done = (choice < 0) & valid
        if done.any():
            return int(U[done.argmax()])
        children = []
        for k in np.unique(choice[valid]):
            v = U[(choice == k) & valid, None] | masks[k]
            children.append(v[np.bitwise_count(v) <= B])
        child = unique_masks(children)
        # Put the least expensive children on top of the stack.
        child = child[np.argsort(np.bitwise_count(child))[::-1]]
        for j in range(0, len(child), batch):
            stack.append(child[j:j+batch])
    return None


def fit(groups, B, deadline=float('inf')):
    fixed, groups = reduce_groups(groups, B)
    if fixed is None:
        return None
    if not groups:
        return fixed
    B -= fixed.bit_count()
    groups.sort(key=lambda g: (len(g), -g[0].bit_count()))
    size = 1
    for g in groups:
        size *= len(g)
    if size <= 200000:
        extra = small_search(groups, B)
    else:
        rng = random.Random(104)
        extra = greedy(groups, B, rng, 20)
        if extra is None and size > 10**10:
            # Try a few inexpensive searches before full enumeration.
            for width in (192, 1400, 4000):
                if width > 192 and size < 10**16:
                    break
                rng.shuffle(groups)
                width = min(width, 1_000_000//max(map(len, groups)))
                extra = beam(groups, B, width, deadline)
                if extra is not None or time.monotonic() >= deadline:
                    break
        if extra is None:
            extra = batch_search(groups, B, deadline)
    return fixed | extra if extra is not None else None
