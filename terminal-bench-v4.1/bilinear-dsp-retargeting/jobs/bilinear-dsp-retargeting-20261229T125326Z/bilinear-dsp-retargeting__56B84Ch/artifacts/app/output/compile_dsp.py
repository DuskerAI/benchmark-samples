"""Bracken board compiler. Read one board on stdin."""
import json
import signal
import sys
import time

from blend import blend
from cache_plan import search
from cascade import cascade
from dsp_math import Problem, exact_program
from stencil import stencil
from wedge import wedge


SOLVERS = dict(blend=blend, stencil=stencil, cascade=cascade, wedge=wedge)


def options(mode, attempt):
    """Find supports, keeping alternatives separate for independent blocks."""
    family = mode['family']
    moduli = ((1048573, 2097143, 1048571) if family == 'blend'
              else (33554393, 33554383, 33554371))
    pr = Problem(mode, moduli[attempt], attempt)
    if not pr.t.any() and pr.limit >= 2:
        # A zero mixer can cancel two copies of any product. Select its
        # three taps independently to give the cache planner full freedom.
        return [{1 << page: i for i, (page, _) in enumerate(bank)}
                for bank in mode['banks']]
    programs = SOLVERS[family](pr)
    page = [[1 << t[0] for t in bank] for bank in mode['banks']]
    result = []
    for group in programs:
        masks = {}
        for terms in group:
            mask = 0
            for i, j, k in terms:
                mask |= page[0][i] | page[1][j] | page[2][k]
            masks[mask] = terms
        if not masks:
            return []
        result.append(masks)
    return result


def assemble(mode, groups, selection):
    blocks = [g[mask] for g, mask in zip(groups, selection)]
    if isinstance(blocks[0], int):
        return [blocks + [1, 1], blocks + [-1, 1]]
    return exact_program(mode, [q for block in blocks for q in block])


def reference(mode, groups):
    """Get a certified independent program for this mode, also useful for
    isolating any failed verification to one block later on.
    """
    if not groups:
        return None, None
    masks = [sorted(g, key=int.bit_count) for g in groups]
    for i in range(min(12, max(map(len, masks)))):
        selected = [g[i % len(g)] for g in masks]
        program = assemble(mode, groups, selected)
        if program:
            return selected, program
    return None, None


def plan_board(board, choices, refs, programs, end):
    """Cache search works on supports. Check rational gains at the end,
    dropping a spurious modular hit or an out-of-range choice if needed.
    """
    while time.monotonic() < end:
        groups = [list(g) for blocks in choices for g in blocks]
        resident = search(groups, board['budget'], end)
        if resident is None:
            return False
        retry = False
        for i, (m, blocks) in enumerate(zip(board['modes'], choices)):
            if not blocks:
                continue
            selected = [min((x for x in g if x & ~resident == 0), key=int.bit_count)
                        for g in blocks]
            program = assemble(m, blocks, selected)
            if program:
                programs[i] = program
                continue
            removed = False
            for j, mask in enumerate(selected):
                test = refs[i].copy()
                test[j] = mask
                if not assemble(m, blocks, test):
                    del blocks[j][mask]
                    removed = retry = True
            if not removed:
                return False
        if not retry:
            return True
    return False


def timeout(*args):
    raise TimeoutError


def compile_board(board):
    modes = board['modes']
    end = time.monotonic() + 112
    choices = [[] for _ in modes]
    refs = [None]*len(modes)
    programs = [None]*len(modes)
    # Keep enough time to print every mode even if one pool is very deep.
    previous = signal.signal(signal.SIGALRM, timeout)
    try:
        for attempt in range(3):
            for i, m in enumerate(modes):
                if choices[i]:
                    continue
                left = end - time.monotonic()
                reserve = 2*sum(not g for g in choices[i+1:])
                if left <= 0:
                    break
                signal.setitimer(signal.ITIMER_REAL, max(0.1, left - reserve))
                try:
                    groups = options(m, attempt)
                    selected, program = reference(m, groups)
                    if program:
                        programs[i] = program
                        choices[i], refs[i] = groups, selected
                except (ArithmeticError, ValueError, TimeoutError):
                    # An exceptional modular reduction can be singular.
                    # Retry it with a different prime and chart.
                    continue
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)
            if time.monotonic() >= end:
                break
            if not all(choices) and attempt < 2:
                continue
            signal.setitimer(signal.ITIMER_REAL, max(0.1, end - time.monotonic()))
            try:
                if plan_board(board, choices, refs, programs, end):
                    break
            except TimeoutError:
                break
            finally:
                signal.setitimer(signal.ITIMER_REAL, 0)
            choices = [[] for _ in modes]
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    # Preserve the board's nesting and mode order even on partial success.
    return [program or [[0, 0, 0, 1, 1]] for program in programs]


if __name__ == '__main__':
    print(json.dumps(compile_board(json.load(sys.stdin)), separators=(',', ':')))
