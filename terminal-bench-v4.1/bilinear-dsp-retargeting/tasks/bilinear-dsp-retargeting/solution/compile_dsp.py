"""Compile a board using only the delivered integer maps and tap catalogues."""

from itertools import chain, product
import json
import sys

import numpy as np

from blocks import blocks
from linear import fit, primitive, residues
from mixer import mixer
from pinched import collapsed
from shared import shared
from short import short
from stencil import stencil


def alternatives(mode, pending=None):
    t = np.asarray(mode["target"], dtype=object)
    banks = [np.array([v for page, v in group], dtype=object) for group in mode["banks"]]
    family, k = mode["family"], mode["limit"]
    if family == "blend" and k <= 2:
        yield from short(t, banks, mode, pending)
        return

    unit, scales = primitive(t, banks)
    reduced = residues(t)
    tables = [residues(bank) for bank in banks]
    if family == "blend":
        supports = [shared(reduced, tables, k) or mixer(t, banks, k)]
    elif family == "stencil":
        supports = chain(collapsed(reduced, tables), stencil(reduced, tables))
    else:
        menus = blocks(reduced, tables, family, k)
        supports = (sum(components, []) for components in product(*menus))
    seen = set()
    for taps in supports:
        taps = tuple(sorted(taps))
        if taps in seen:
            continue
        seen.add(taps)
        program = fit(t, banks, taps, unit, scales)
        if program:
            yield program


def mask(mode, program):
    result = 0
    for row in program:
        for bank, i in zip(mode["banks"], row):
            result |= 1 << bank[i][0]
    return result


def compile_board(board):
    budget = board["budget"]
    modes = board["modes"]
    if budget == 64:
        return [next(alternatives(m)) for m in modes]
    pending = [[] for _ in modes]
    choices = [{mask(m, prog): prog for prog in alternatives(m, late)} for m, late in zip(modes, pending)]
    chosen = [None] * len(modes)

    def pick(remaining, loaded):
        if not remaining:
            return True
        viable = {i: [m for m in choices[i] if (loaded | m).bit_count() <= budget] for i in remaining}
        i = min(viable, key=lambda j: len(viable[j]))
        for pages in sorted(viable[i], key=lambda m: (loaded | m).bit_count()):
            chosen[i] = choices[i][pages]
            if pick(remaining - {i}, loaded | pages):
                return True
        return False

    required = set(range(len(modes)))
    if pick(required, 0):
        return chosen
    for i in sorted(required, key=lambda i: len(choices[i])):
        for program in chain.from_iterable(pending[i]):
            choices[i][mask(modes[i], program)] = program
            if pick(required, 0):
                return chosen
    raise ValueError("no resident combination of programs")


if __name__ == "__main__":
    sys.set_int_max_str_digits(0)
    json.dump(compile_board(json.load(sys.stdin)), sys.stdout)
