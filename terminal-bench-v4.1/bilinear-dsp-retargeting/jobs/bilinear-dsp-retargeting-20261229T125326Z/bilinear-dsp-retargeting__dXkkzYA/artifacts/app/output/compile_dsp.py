"""Compile one Bracken board from JSON on stdin.

A solver produces independent choice groups (one for each block, or one
for the whole mode). The page planner works only on their footprints.
All selected triples are fitted and certified against the original tensor.
"""
import itertools
import json
import os
import signal
import sys
import time

os.environ['OPENBLAS_NUM_THREADS'] = '1'
os.environ['OMP_NUM_THREADS'] = '1'
import numpy as np

import field
import blend
import cascade
import stencil
import wedge
import pages


SOLVERS = {'blend':blend, 'cascade':cascade, 'wedge':wedge, 'stencil':stencil}


def page_mask(mode, program):
    mask = 0
    for term in program:
        for i, bank in enumerate(mode['banks']):
            mask |= 1 << bank[term[i]][0]
    return mask


def combine(progs):
    return tuple(t for p in progs for t in p)


def zero_programs(mode):
    # Any instruction and its negative suffice, so only page choices matter.
    per_bank = [{p:i for i, (p, v) in enumerate(b)} for b in mode['banks']]
    options = {}
    for triple in itertools.product(*per_bank):
        mask = (1 << triple[0]) | (1 << triple[1]) | (1 << triple[2])
        if mask not in options:
            options[mask] = (tuple(d[p] for d, p in zip(per_bank, triple)),)
    return [list(options.values())]


def solve_mode(mode, rng):
    if not np.asarray(mode['target'], dtype=object).any():
        groups = zero_programs(mode)
    else:
        groups = SOLVERS[mode['family']].solve(mode, rng)
    if not groups or not all(groups):
        return None
    data = []
    for group in groups:
        choices = [(page_mask(mode, p), p) for p in group]
        choices.sort(key=lambda pair:pair[0].bit_count())
        data.append(choices)

    # Establish one exact solution before cache planning. Independent
    # blocks let us discard any option whose gains exceed the word size.
    while all(data):
        base = [g[0][1] for g in data]
        program = field.recover(mode, combine(base), strict=False)
        if program is None:
            if len(data) == 1:
                data[0].pop(0)
                continue
            return None
        oversized = {tuple(t[:3]) for t in program if not field.legal_gain(t)}
        if not oversized:
            return data, base, program
        for g, p in zip(data, base):
            if oversized.intersection(p):
                g.pop(0)
    return None


def individual(results):
    # Preserve the output slots even if a board cannot be completed.
    return [r[2] if r else [[0, 0, 0, 1, 1]] for r in results]


def plan(board, results, deadline):
    B = board['budget']
    modes = board['modes']
    answer = individual(results)
    while True:
        groups = [[x for x, p in g] for result in results if result for g in result[0]]
        used = pages.fit(groups, B, deadline)
        if used is None:
            return False, answer
        retry = False
        for i, (mode, result) in enumerate(zip(modes, results)):
            if result is None:
                continue
            data, base, program = result
            progs = [next(p for x, p in g if x & used == x) for g in data]
            exact = program if progs == base else field.recover(mode, combine(progs))
            if exact is None:
                # Screen out an accidental field match and re-plan.
                for j, (p, g) in enumerate(zip(progs, data)):
                    if p != base[j]:
                        test = base.copy()
                        test[j] = p
                        if field.recover(mode, combine(test)) is None:
                            g.remove((page_mask(mode, p), p))
                            retry = True
                if not retry:
                    return False, answer
                break
            answer[i] = exact
        if not retry:
            return all(results), answer


def compile_board(board, deadline, best=None):
    rng = np.random.default_rng(82018)
    results = [None]*len(board['modes'])
    if best is None:
        best = results.copy()
    for prime in (4194301, 3145739, 4000037):
        for module in (field, *SOLVERS.values()):
            module.P = prime
        for i, mode in enumerate(board['modes']):
            if results[i] or time.monotonic() >= deadline:
                continue
            try:
                results[i] = solve_mode(mode, rng)
            except (ArithmeticError, ValueError, IndexError, StopIteration):
                # A special reduction may cause a direction or minor to
                # disappear. Repeat the search over a different field.
                continue
            if results[i]:
                best[i] = results[i]
        if time.monotonic() >= deadline:
            break
        if all(results):
            success, answer = plan(board, results, deadline)
            if success:
                return answer
            # Another prime may uncover an option lost to a collision.
            results = [None]*len(results)
    return plan(board, best, deadline)[1]


def timeout(signum, frame):
    raise TimeoutError


def main():
    deadline = time.monotonic()+114.0
    board = json.load(sys.stdin)
    best = [None]*len(board['modes'])
    # Leave time for serialization even on a difficult combinatorial search.
    signal.signal(signal.SIGALRM, timeout)
    signal.setitimer(signal.ITIMER_REAL, 116.0)
    try:
        programs = compile_board(board, deadline, best)
    except TimeoutError:
        programs = individual(best)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(programs, separators=(',', ':')))


if __name__ == '__main__':
    main()
