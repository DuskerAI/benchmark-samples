"""Read a Bracken board, synthesize the modes and allocate shared pages."""
import json
import signal
import sys

import dsp_blocks
import dsp_blend
import dsp_stencil
import dsp_pages
from dsp_math import Mode, PRIMES


SOLVER = {
    'wedge': dsp_blocks.solve,
    'cascade': dsp_blocks.solve,
    'blend': dsp_blend.solve,
    'stencil': dsp_stencil.solve,
}


def compile_modes(board, parts, zero_modes):
    # Each mode supplies one or more independent groups. One alternative
    # from every group is needed. Each alternative has already passed the
    # exact tensor check and is keyed by its page mask.
    tested = set()
    for p in PRIMES:
        retry_pages = all(parts)
        for idx, desc in enumerate(board['modes']):
            if idx in zero_modes or (parts[idx] and not retry_pages):
                continue
            try:
                mode = Mode(desc, p)
                if retry_pages and desc['family'] == 'blend':
                    opts = dsp_blend.solve(mode, alternatives=True)
                else:
                    opts = SOLVER[desc['family']](mode)
            except ArithmeticError:
                # A singular reduction or coincident taps can occur at an
                # unlucky prime. Retry over a different field.
                continue
            if not parts[idx]:
                parts[idx] = opts
            elif len(opts) == 1 and len(parts[idx]) == 1:
                parts[idx][0].update(opts[0])
            elif sum(map(len, opts)) > sum(map(len, parts[idx])):
                parts[idx] = opts
        if all(parts):
            signature = tuple(frozenset(g) for mode in parts for g in mode)
            if signature not in tested:
                tested.add(signature)
                answer = dsp_pages.choose(parts, board['budget'])
                if answer is not None:
                    return answer
    return None


def solve(board):
    parts = [[] for _ in board['modes']]
    zero_modes = set()
    for i, desc in enumerate(board['modes']):
        if desc['limit'] >= 2 and not any(
                x for plane in desc['target'] for row in plane for x in row):
            # The two opposite gains may use any triple. Keep the three
            # tap choices independent so the page allocator can reuse
            # pages occupied by other modes.
            zero_modes.add(i)
            parts[i] = [{1 << page: [idx] for idx, (page, _) in enumerate(bank)}
                        for bank in desc['banks']]
    answer = None
    try:
        answer = compile_modes(board, parts, zero_modes)
    except TimeoutError:
        pass
    # Keep the independently verified programs if joint allocation fails.
    if answer is None:
        answer = dsp_pages.choose(parts, 64)
    for i in zero_modes:
        answer[i] = [[*answer[i], 1, 1], [*answer[i], -1, 1]]
    return answer


def deadline(signum, frame):
    raise TimeoutError


if __name__ == '__main__':
    signal.signal(signal.SIGALRM, deadline)
    signal.setitimer(signal.ITIMER_REAL, 115)
    answer = solve(json.load(sys.stdin))
    signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(answer, separators=(',', ':')))
