"""Synthesize a physically feasible two-sweep controller from an operating order."""
import json
from pathlib import Path
import sys
import numpy as np
from clocks import candidates
from fit import Fit
from frontier import frontier
from plant import Machine, Route


def neighbors(m, ports):
    # A fine port offset can improve the untrimmed score but use up the
    # freedom needed for a tight heat or clearance limit. Test local exchanges.
    yield ports
    for side, (bank, labels) in enumerate(zip(m.nodes, ports)):
        for k, (node, label) in enumerate(zip(bank[1:-1], labels)):
            for alt in np.flatnonzero(np.linalg.norm(node-node[label], axis=1) < 2.):
                if alt != label:
                    other = [s.copy() for s in ports]
                    other[side][k] = alt
                    yield other


def solve(run, step=Path('/app/merlin.step'), audit=None):
    m = Machine(run, step)
    a, left = frontier(m, 0)
    b, right = frontier(m, 1)
    if audit is not None:
        audit.update(frontiers=[len(left), len(right)], trials=[])
    for wide in [False, True]:
        tried = set()
        for i, j, times, error in candidates(m, a, b, wide):
            if error > 7*np.sqrt(run['strain']):
                break
            choice = [left[i], right[j]]
            for ports in neighbors(m, choice):
                key = tuple(map(tuple, ports))
                if key in tried:
                    continue
                tried.add(key)
                path = Route(m, ports)
                x = Fit(path, times).solve()
                if audit is not None:
                    audit['trials'].append(dict(wide=wide, mismatch=float(error), exchange=ports is not choice,
                                                feasible=x is not None))
                if x is not None:
                    return m.program(path.ports, x)
    raise ValueError('could not synthesize a safe program')


if __name__ == '__main__':
    print(json.dumps(solve(json.load(sys.stdin)), allow_nan=False, separators=(',', ':')))
