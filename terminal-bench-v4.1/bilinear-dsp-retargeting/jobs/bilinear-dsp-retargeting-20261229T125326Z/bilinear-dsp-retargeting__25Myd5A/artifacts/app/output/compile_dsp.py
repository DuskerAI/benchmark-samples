"""Synthesize a board, select resident pages and emit exact programs.

The family solvers work with directions over a prime field. Each returns
independent groups of choices of tap triples. We need one choice per group.
Only after choosing the pages do we solve for the gains on the original
integer data and check every coordinate over the rationals.
"""

from itertools import product
import json
from math import gcd
import sys
from time import monotonic

import numpy as np

from blend import blend
from cascade import cascade
from gain import realize
from modlin import residues, unit_rows
from resident import search
from stencil import stencil
from wedge import wedge


def page_mask(mode, support):
    mask = 0
    for term in support:
        for bank, i in zip(mode['banks'], term):
            mask |= 1 << bank[i][0]
    return mask


def directions(bank, p):
    vs = residues([v for _, v in bank], p)
    for i in np.flatnonzero(~np.any(vs, axis=1)):
        v = bank[i][1]
        factor = gcd(*v)
        vs[i] = [(x // factor) % p for x in v]
    if len(set(map(tuple, unit_rows(vs, p)))) < len(vs):
        raise ValueError('distinct taps coincide modulo this prime')
    return vs


def candidates(mode, trial, rng):
    family = mode['family']
    primes = ((1000003, 1000033, 1000037) if family == 'blend'
              else (100000007, 100000037, 100000039))
    p = primes[trial]
    t = residues(mode['target'], p)
    if not t.any():
        raw = np.asarray(mode['target'], dtype=object)
        common = gcd(*raw.ravel())
        if not common:
            # A pair of opposite gains implements a zero operator.
            # Only one representative of each page is needed.
            reps = [{page: i for i, (page, _) in enumerate(bank)}
                    for bank in mode['banks']]
            row = {}
            for pages in product(*reps):
                mask = (1 << pages[0]) | (1 << pages[1]) | (1 << pages[2])
                if mask not in row:
                    term = tuple(r[j] for r, j in zip(reps, pages))
                    row[mask] = [[term]]
            return [row]
        t = residues(raw // common, p)
    banks = [directions(bank, p) for bank in mode['banks']]

    if family in ('cascade', 'blend'):
        extreme = (max if family == 'cascade' else min)(t.shape)
        axes = [i for i, d in enumerate(t.shape) if d == extreme]
        first = axes[trial % len(axes)]
        order = [first] + [i for i in range(3) if i != first]
        t = t.transpose(order)
        banks = [banks[i] for i in order]
        if family == 'cascade':
            groups = cascade(t, banks, p)
        else:
            # Generic coordinates keep the individual exterior matrix
            # tests informative even for sparse small-axis taps.
            d = len(t)
            change = rng.integers(p, size=(d, d))
            t = (change @ t.reshape(d, -1) % p).reshape(t.shape)
            banks[0] = banks[0] @ change.T % p
            terms = blend(t, banks, mode['limit'], p, rng)
            groups = [[terms]] if terms else []
        undo = [order.index(i) for i in range(3)]
        groups = [[[tuple(int(term[i]) for i in undo) for term in opt]
                   for opt in g] for g in groups]
    elif family == 'wedge':
        groups = wedge(t, banks, p, rng)
    else:
        groups = stencil(t, banks, p, rng)

    result = []
    for opts in groups:
        row = {}
        for support in opts:
            if len(support) > mode['limit']:
                # Exclude redundant terms from the resident set.
                pr = realize(mode, support)
                support = [tuple(term[:3]) for term in pr] if pr else []
            if support:
                row.setdefault(page_mask(mode, support), []).append(support)
        if not row:
            return []
        result.append(row)
    return result


def pick(mode, groups, used):
    masks = []
    support = []
    for row in groups:
        mask = min(row, key=lambda u: (u | used).bit_count())
        support.extend(row[mask][-1])
        masks.append(mask)
        used |= mask
    oversized = set()
    program = realize(mode, support, oversized)
    if oversized:
        # A block's gains are independent of the other blocks. Drop
        # just the offending choice, retaining other uses of its pages.
        for row, mask in zip(groups, masks):
            if oversized.intersection(row[mask][-1]):
                row[mask].pop()
                if not row[mask]:
                    del row[mask]
        return None, all(groups)
    return program, False


def compile_board(board, deadline):
    modes = board['modes']
    rng = np.random.default_rng(34653311)
    choices = [[] for _ in modes]
    programs = [None] * len(modes)
    for trial in range(3):
        for i, mode in enumerate(modes):
            if choices[i]:
                continue
            try:
                choices[i] = candidates(mode, trial, rng)
            except ValueError:
                # A modular collision or singular specialization.
                continue
        if not all(choices) and trial < 2:
            continue
        while True:
            rows = [row for groups in choices for row in groups]
            try:
                used = search(rows, board['budget'], deadline)
            except TimeoutError:
                used = None
            retry = False
            for i, mode in enumerate(modes):
                if choices[i]:
                    pr, removed = pick(mode, choices[i], used or 0)
                    if pr:
                        programs[i] = pr
                    elif removed:
                        retry = True
                    else:
                        choices[i] = []
            if not retry or monotonic() > deadline:
                break
        if used is not None and all(choices) and all(programs):
            break
        if monotonic() > deadline:
            break
        if used is None:
            choices = [[] for _ in modes]

    # The interface requires an entry for each mode even on a partial board.
    return [pr if pr else [[0, 0, 0, 1, 1]] for pr in programs]


def main():
    deadline = monotonic() + 110
    board = json.load(sys.stdin)
    result = compile_board(board, deadline)
    print(json.dumps(result, separators=(',', ':')))


if __name__ == '__main__':
    main()
