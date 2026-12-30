"""Compile one board to exact programs using a shared set of pages."""
import json
import sys
import time

import numpy as np

import field
from blend import blend
from blocks import blocks
from stencil import stencil
from pages import choose, union


SOLVERS = {'blend': blend, 'cascade': blocks, 'wedge': blocks, 'stencil': stencil}
PRIMES = (100000007, 100000037, 67108859)
ALL_PAGES = (1 << 64) - 1


def page_mask(mode, support):
    return union(1 << mode['banks'][i][x][0] for term in support for i, x in enumerate(term))


def find_groups(mode, rng):
    # A block can be chosen independently. Keeping its options separate
    # avoids forming a Cartesian product of whole-mode implementations.
    solver = SOLVERS[mode['family']]
    choices = solver(mode, rng)
    groups = []
    for group in choices:
        alternatives = {}
        for support in group:
            alternatives.setdefault(page_mask(mode, support), []).append(support)
        groups.append(alternatives)
    return groups


def discover(mode, rng, start=0):
    for prime in PRIMES[start:]:
        field.P = prime
        try:
            groups = find_groups(mode, rng)
            if groups and all(groups):
                return groups
        except (ArithmeticError, ValueError, IndexError):
            # A reduction modulo this prime may merge projective points
            # or make a required coordinate change singular.
            continue
        if mode['family'] == 'blend':
            break  # The Koszul solver already tries multiple primes.
    return []


def select_program(mode, groups, mask):
    selected = [min(g, key=lambda x: ((x & ~mask).bit_count(), x.bit_count())) for g in groups]
    support = [term for group, key in zip(groups, selected) for term in group[key][-1]]
    program = field.exact_program(mode, support, enforce_bounds=False)
    if program is None:
        return None, False
    large = {(i, j, k) for i, j, k, a, b in program if max(abs(a), b) >= 2**127}
    if not large:
        return program, False
    # The modular search doesn't know the bit sizes of rational gains.
    # Drop the offending block choice, leaving the others available.
    for group, key in zip(groups, selected):
        if large.intersection(group[key][-1]):
            group[key].pop()
            if not group[key]:
                del group[key]
    return None, True


def compile_board(board):
    deadline = time.monotonic() + 114
    rng = np.random.default_rng(651677)
    modes = board['modes']
    choices = [discover(m, rng) for m in modes]
    programs = [None] * len(modes)
    retried = set()
    while True:
        options = [list(g) for groups in choices for g in groups if g]
        mask = choose(options, board['budget'], deadline)
        if mask is None:
            mask = ALL_PAGES
        changed = False
        for i, (mode, groups) in enumerate(zip(modes, choices)):
            if not groups or not all(groups):
                continue
            program, removed = select_program(mode, groups, mask)
            if program:
                programs[i] = program
            elif removed:
                changed = True
            elif i not in retried:
                # Rebuild only this mode with another modulus, then
                # choose a resident set again across the entire board.
                retried.add(i)
                choices[i] = discover(mode, rng, 1)
                changed = True
        if not changed or time.monotonic() >= deadline:
            break
    # Preserve the mode positions even if synthesis was incomplete.
    return [program or [[0, 0, 0, 1, 1]] for program in programs]


if __name__ == '__main__':
    request = json.load(sys.stdin)
    json.dump(compile_board(request), sys.stdout, separators=(',', ':'))
    sys.stdout.write('\n')
