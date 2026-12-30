"""Choose one program per independent block with a common resident set."""
from functools import reduce
from operator import or_, and_
import random
from math import comb, log, log1p, prod
from time import monotonic
import numpy as np


def minimal(masks):
    out = []
    for a in sorted(set(masks), key=int.bit_count):
        if not any((b & a) == b for b in out):
            out.append(a)
    return out


def greedy(groups, base, limit, rng):
    # Grow a solution one mode at a time and improve it by reselecting
    # each program against the union used by all the others.
    chosen = []
    used = base
    for group in groups:
        if rng is None:
            new = min(group, key=lambda x: (x | used).bit_count())
        else:
            new = min(group, key=lambda x: (x | used).bit_count() + 2*rng.random())
        chosen.append(new)
        used |= new
    for _ in range(4):
        if used.bit_count() <= limit:
            return used
        old = used
        suffix = [0]
        for a in reversed(chosen):
            suffix.append(suffix[-1] | a)
        prefix = base
        for i, group in enumerate(groups):
            other = prefix | suffix[-2-i]
            chosen[i] = min(group, key=lambda x: (x | other).bit_count())
            prefix |= chosen[i]
        used = prefix
        if used == old:
            break
    return used


class PageBeam:
    """Rank partial resident sets by the availability of completions.

    For a set with s pages, there are C(u-s, u-limit) possible ways of
    choosing the pages to exclude. A choice that increases s to t keeps
    C(u-t, u-limit) of them. Approximate overlaps as independent for
    ordering only. Failure in a truncated beam never proves infeasibility.
    """
    def __init__(self, groups, base, limit):
        self.groups = groups
        self.base = base
        self.limit = limit
        self.mask = np.array([v for g in groups for v in g], np.uint64)
        sizes = list(map(len, groups))
        self.start = np.cumsum([0]+sizes)[:-1]
        self.table = np.zeros((len(groups), max(sizes)), np.uint64)
        for i, g in enumerate(groups):
            self.table[i, :len(g)] = g
        union = base | int(np.bitwise_or.reduce(self.mask))
        u = union.bit_count()
        # Greedy already takes care of boards whose whole union fits.
        q = u-limit
        self.weight = np.zeros((65, 65))
        self.prior = np.zeros(65)
        for s in range(min(limit, u)+1):
            total = comb(u-s, q)
            self.prior[s] = log(total)
            for t in range(s, min(limit, u)+1):
                count = comb(u-t, q)
                self.weight[s, t] = log1p(-count / total) if count < total else -np.inf

    def run(self, first, width):
        parents = np.array([self.base], np.uint64)
        branch = np.array([first])
        complete = True
        for _ in self.groups:
            children = parents[:, None] | self.table[branch]
            keep = (children != parents[:, None]) & (np.bitwise_count(children) <= self.limit)
            children = np.unique(children[keep])
            if not len(children):
                return None, complete
            scores, branches = [], []
            for lo in range(0, len(children), 512):
                x = children[lo:lo+512]
                sizes = np.bitwise_count(x)
                enlarged = np.bitwise_count(x[:, None] | self.mask)
                costs = self.weight[sizes[:, None], enlarged]
                sums = np.add.reduceat(costs, self.start, axis=1)
                # A group is covered iff some option adds no pages.
                done = np.isneginf(sums.max(axis=1))
                if done.any():
                    return int(x[done.argmax()]), True
                branches.append(sums.argmax(axis=1))
                with np.errstate(divide='ignore'):
                    scores.append(self.prior[sizes] + np.log(-np.expm1(sums)).sum(axis=1))
            score = np.concatenate(scores)
            viable = np.flatnonzero(np.isfinite(score))
            if len(viable) > width:
                complete = False
                viable = viable[np.argpartition(-score[viable], width)[:width]]
            parents = children[viable]
            branch = np.concatenate(branches)[viable]
        return None, complete


def search(groups, limit):
    base = 0
    groups = list(groups)
    while True:
        forced = base
        for group in groups:
            forced |= reduce(and_, group)
        if forced.bit_count() > limit:
            return None
        new = []
        for group in groups:
            opts = {a & ~forced for a in group if (a | forced).bit_count() <= limit}
            if not opts:
                return None
            if 0 not in opts:
                new.append(minimal(opts))
        groups = new
        if forced == base and not any(len(g) <= 1 for g in groups):
            break
        base = forced
    if not groups:
        return base
    groups.sort(key=lambda g: (len(g), -g[0].bit_count()))
    found = greedy(groups, base, limit, None)
    if found.bit_count() <= limit:
        return found
    rng = random.Random(54321)
    order = groups[:]
    trials = min(160, 3*len(groups)**2)
    for _ in range(trials):
        rng.shuffle(order)
        found = greedy(order, base, limit, rng)
        if found.bit_count() <= limit:
            return found

    if prod(map(len, groups)) > 40000:
        beam = PageBeam(groups, base, limit)
        roots = list(range(len(groups)))
        rng.shuffle(roots)
        until = monotonic()+24
        for r, group in enumerate([0] + roots + roots):
            result, complete = beam.run(group, 384 if r < len(roots) else 1600)
            if result is not None or complete:
                return result
            if monotonic() >= until:
                break

    failed = set()

    def visit(used, remaining):
        if used in failed:
            return None
        if len(failed) < 300000:
            failed.add(used)
        room = limit - used.bit_count()
        active = []
        must = 0
        for g in remaining:
            opts = []
            required = -1
            cost = room+1
            for v in g:
                extra = v & ~used
                if not extra:
                    break
                n = extra.bit_count()
                if n <= room:
                    opts.append(extra)
                    required &= extra
                    if n < cost:
                        cost = n
            else:
                if not opts:
                    return None
                active.append((len(opts), -cost, opts))
                must |= required
        if not active:
            return used
        if must:
            if must.bit_count() > room:
                return None
            return visit(used | must, [g for _, _, g in active])
        active.sort(key=lambda a: a[:2])
        rest = [g for _, _, g in active[1:]]
        for extra in minimal(active[0][2]):
            result = visit(used | extra, rest)
            if result is not None:
                return result
        return None
    return visit(base, groups)


def choose(parts, budget):
    groups = [g for mode in parts for g in mode]
    if not groups:
        return [[] for _ in parts]
    selected = reduce(or_, (min(g, key=int.bit_count) for g in groups), 0)
    if selected.bit_count() > budget:
        selected = search(groups, budget)
        if selected is None:
            return None
    out = []
    for mode in parts:
        prog = []
        for group in mode:
            key = next(v for v in group if (v | selected) == selected)
            prog.extend(group[key])
        out.append(prog)
    return out
