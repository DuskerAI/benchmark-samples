"""Choose one implementation of each independent block at a shared page cost."""
import functools
import math
import operator
import time

import numpy as np


def union(values):
    return functools.reduce(operator.or_, values, 0)


def minimal(options):
    masks = sorted(set(options), key=int.bit_count)
    # Dominance is optional. For very large design pools a quadratic
    # comparison of all pairs can cost more than the search.
    if len(masks) > 512:
        return masks
    chosen = []
    for m in masks:
        if not any(x & m == x for x in chosen):
            chosen.append(m)
    return chosen


def simplify(groups, budget):
    """Remove forced pages and redundant alternatives until stable."""
    fixed = 0
    while True:
        start = fixed
        kept = []
        for row in groups:
            row = minimal(w & ~fixed for w in row if (w | fixed).bit_count() <= budget)
            if not row:
                return None, None
            if not row[0]:
                continue
            must = functools.reduce(operator.and_, row)
            fixed |= must
            if len(row) > 1:
                kept.append(row)
        groups = kept
        if start == fixed:
            break

    def priority(opts):
        mean = sum(m.bit_count() for m in opts) / len(opts)
        return math.log(len(opts)) / mean, len(opts)

    groups.sort(key=priority)
    return fixed, groups


def small_search(used, groups, budget):
    while groups:
        least = None
        force = 0
        active = []
        for opts in groups:
            avail = []
            for m in opts:
                x = used | m
                if x == used:
                    break
                if x.bit_count() <= budget:
                    avail.append(x)
            else:
                if not avail:
                    return
                if len(avail) == 1:
                    force |= avail[0]
                else:
                    active.append(avail)
                    if least is None or len(avail) < len(least):
                        least = avail
        if not active:
            return used | force if (used | force).bit_count() <= budget else None
        if not force:
            active.remove(least)
            for choice in minimal(least):
                ans = small_search(choice, active, budget)
                if ans is not None:
                    return ans
            return
        used |= force
        if used.bit_count() > budget:
            return
        groups = active
    return used


def score_table(pages, limit):
    # For a partial union using s pages, the probability that a random
    # extension covers a particular option depends only on the new pages.
    prob = np.zeros((65, 65))
    base = np.zeros(65)
    for s in range(limit + 1):
        base[s] = math.log(math.comb(pages - s, limit - s))
        for n in range(limit - s + 1):
            prob[s, s + n] = math.comb(limit - s, n) / math.comb(pages - s, n)
    return -np.log1p(-np.minimum(prob, 1 - 1e-14)), base


def extend(masks, opts, limit):
    # A mask that already satisfies this group doesn't have to be extended.
    x = masks[:, None] | opts
    done = (x == masks[:, None]).any(axis=1)
    x = x[~done].ravel()
    x = x[np.bitwise_count(x) <= limit]
    return np.unique(np.concatenate((masks[done], x)))


def beam(groups, limit, table, width, deadline):
    """Prioritize unions that leave many feasible choices in the other groups."""
    prob, base = table
    masks = np.zeros(1, dtype=np.uint64)
    for i, opts in enumerate(groups):
        if time.monotonic() > deadline:
            return
        if len(opts) * len(masks) > 2500000:
            return
        masks = extend(masks, opts, limit)
        if not len(masks):
            return
        if i + 1 == len(groups):
            return int(masks[0])
        if len(masks) <= width:
            continue
        sizes = np.bitwise_count(masks)
        score = base[sizes]
        for row in groups[i+1:]:
            size = max(1, 2000000 // len(row))
            f = np.empty(len(masks))
            for start in range(0, len(masks), size):
                if time.monotonic() > deadline:
                    return
                sub = slice(start, start + size)
                p = prob[sizes[sub, None], np.bitwise_count(masks[sub, None] | row)]
                f[sub] = -np.expm1(-p.sum(axis=1))
            ok = f > 0
            if not ok.all():
                masks, sizes, score, f = masks[ok], sizes[ok], score[ok], f[ok]
                if len(masks) <= width:
                    break
            score += np.log(f)
        if len(masks) > width:
            masks = masks[np.argpartition(score, -width)[-width:]]
    return None


def exact(masks, groups, limit, deadline):
    if not len(masks) or time.monotonic() > deadline:
        return
    if not groups:
        return int(masks[0])
    nextrow = groups[0]
    batch = max(1, 150000 // len(nextrow))
    for pos in range(0, len(masks), batch):
        if time.monotonic() > deadline:
            return
        a = extend(masks[pos:pos+batch], nextrow, limit)
        if not len(a):
            continue
        if len(groups) == 1:
            return int(a[0])
        if len(groups) > 2:
            for row in groups[2:]:
                ok = np.empty(len(a), dtype=bool)
                size = max(1, 4000000 // len(row))
                for start in range(0, len(a), size):
                    if time.monotonic() > deadline:
                        return
                    sub = slice(start, start + size)
                    ok[sub] = (np.bitwise_count(a[sub, None] | row) <= limit).any(axis=1)
                a = a[ok]
                if not len(a):
                    break
        if len(a):
            a = a[np.argsort(np.bitwise_count(a), kind='stable')]
            ans = exact(a, groups[1:], limit, deadline)
            if ans is not None:
                return ans


def exclude(groups, available, k, width, deadline):
    # Each bit represents an option that still avoids all excluded pages.
    pages = np.array([1 << i for i in range(64) if available & (1 << i)], dtype=np.uint64)
    sz = [len(g) for g in groups]
    words = (max(sz) + 63) // 64
    dtype = np.uint64
    keep = np.zeros((len(pages), len(groups), words), dtype=dtype)
    mean = []
    for i, row in enumerate(groups):
        values = np.array(row, dtype=np.uint64)
        mean.append(float(np.mean(np.bitwise_count(values))))
        ok = np.zeros((len(pages), words * 64), dtype=bool)
        ok[:, :len(values)] = (pages[:, None] & values) == 0
        keep[:, i, :] = np.packbits(ok, axis=1).view(dtype)
    masks = np.zeros(1, dtype=dtype)
    alive = np.full((1, len(groups), words), 2**64 - 1, dtype=dtype)
    remaining = len(pages)
    for step in range(k):
        if time.monotonic() > deadline:
            return
        scoretable = np.empty((len(groups), max(sz) + 1))
        scoretable[:, 0] = -np.inf
        for i, avg in enumerate(mean):
            count = max(1, int(avg))
            q = math.comb(len(pages) - k, count) / max(1, math.comb(remaining - 1, count))
            factor = math.log(max(1e-8, 1 - max(.00001, min(1, q))))
            scoretable[i, 1:] = np.log(-np.expm1(factor * np.arange(1, max(sz) + 1)))
        vals = masks[:, None] | pages
        ix = np.flatnonzero((masks[:, None] != vals).ravel())
        candidates, first = np.unique(vals.ravel()[ix], return_index=True)
        src, dst = np.divmod(ix[first], len(pages))
        result = np.zeros(len(src))
        batch = max(20, 500000 // (len(groups) * words))
        for pos in range(0, len(src), batch):
            if time.monotonic() > deadline:
                return
            sub = slice(pos, pos + batch)
            choices = alive[src[sub]] & keep[dst[sub]]
            hits = np.bitwise_count(choices)
            if words == 1:
                hits = hits[:, :, 0]
            else:
                hits = hits.sum(axis=2)
            result[sub] = scoretable[np.arange(len(groups)), hits].sum(axis=1)
        selected = np.flatnonzero(np.isfinite(result))
        if not len(selected):
            return
        if step == k-1:
            return int(candidates[selected[0]]) ^ available
        if len(selected) > width:
            selected = np.argpartition(result, -width)[-width:]
        masks = candidates[selected]
        alive = alive[src[selected]] & keep[dst[selected]]
        remaining -= 1


def choose(groups, budget, deadline):
    allpages = union(union(g) for g in groups)
    if allpages.bit_count() <= budget:
        return allpages
    fixed, rows = simplify(groups, budget)
    if rows is None:
        return
    if not rows:
        return fixed
    limit = budget - fixed.bit_count()
    avail = union(union(g) for g in rows)
    if avail.bit_count() <= limit:
        return fixed | avail
    if math.prod(map(len, rows)) <= 1000000:
        return small_search(fixed, rows, budget)
    rows = [np.array(g, dtype=np.uint64) for g in rows]
    table = score_table(avail.bit_count(), limit)
    maxrow = max(map(len, rows))
    if maxrow > 512:
        # A dense pool often fits directly by reusing as many pages as
        # possible, even before the combinatorial search.
        rng = np.random.default_rng(7452)
        for attempt in range(50):
            used = 0
            for i in (range(len(rows)) if attempt == 0 else rng.permutation(len(rows))):
                nxt = rows[i] | used
                cost = np.bitwise_count(nxt)
                hits = np.flatnonzero(cost == cost.min())
                used = int(nxt[rng.choice(hits)])
                if used.bit_count() > limit:
                    break
            if used.bit_count() <= limit:
                return used | fixed
            if time.monotonic() > deadline:
                return
    # Depending on the budget, the smaller search can be either the
    # union of the chosen implementations or the set of excluded pages.
    gap = avail.bit_count() - limit
    for width in (128, 1024, 8192, 24576):
        if time.monotonic() > deadline:
            return
        if width * maxrow * len(rows) < 30000000:
            res = exclude(rows, avail, gap, width, deadline)
            if res is not None:
                return res | fixed
        if width * maxrow**2 < 24000000:
            res = beam(rows, limit, table, width, deadline)
            if res is not None:
                return res | fixed
    res = exact(np.zeros(1, dtype=np.uint64), rows, limit, deadline)
    if res is not None:
        return res | fixed
