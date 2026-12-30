"""Search block formulas for matrix multiplication and the alternating tensor."""
import itertools
import math
from collections import defaultdict

import numpy as np

import field
from field import echelon, invert, line_groups, mod_array
from matrix import solve_matrix
from wedge import solve_wedge


def stars(lines, size):
    through = defaultdict(list)
    for line in lines:
        for o in line:
            through[o].append(tuple(i for i in line if i != o))
    return {i: ls for i, ls in through.items() if len(ls) >= size - 1}


def spaces(A, lines, size):
    """A connected component of collinear triples usually identifies one block."""
    graph = defaultdict(set)
    for line in lines:
        for x in line:
            graph[x].update(line)
    spaces = {}
    while graph:
        todo = {next(iter(graph))}
        stack = list(todo)
        while stack:
            adj = graph.pop(stack.pop())
            stack.extend(adj - todo)
            todo.update(adj)
        if len(todo) < 2 * size - 1:
            continue
        red, pivots, _ = echelon(A[sorted(todo)])
        if len(pivots) == size:
            spaces[red[:size].tobytes()] = red[:size]
        elif len(pivots) > size:
            # There can also be lines crossing between components. A single
            # star still supplies a basis for its block.
            for o, arms in stars([l for l in lines if l[0] in todo], size).items():
                for sel in itertools.combinations(arms, size - 1):
                    Q = A[[o] + [l[0] for l in sel]]
                    red, pivots, _ = echelon(Q)
                    if len(pivots) == size:
                        spaces[red.tobytes()] = red
    return list(spaces.values())


def splits(A, lines, size):
    nblocks = A.shape[1] // size
    if nblocks == 1:
        yield np.eye(size, dtype=np.int64), [lines]
        return
    candidates = []
    for sub in spaces(A, lines, size):
        piv = (sub != 0).argmax(axis=1)
        inside = np.all((A[:, piv] @ sub) % field.P == A, axis=1)
        ls = [l for l in lines if inside[l[0]] and inside[l[1]]]
        if len(ls) >= size - 1:
            candidates.append((sub, ls))
    candidates.sort(key=lambda x: -len(x[1]))
    for sel in itertools.combinations(candidates, nblocks):
        basis = np.concatenate([x[0] for x in sel])
        transform = invert(basis)
        if transform is not None:
            yield transform, [x[1] for x in sel]


def blocks(mode, rng):
    T = mod_array(mode['target'])
    banks = [mod_array([v for _, v in b]) for b in mode['banks']]
    size = 3 if mode['family'] == 'wedge' else 4
    nblocks = mode['limit'] // (2 * size - 1)
    axes = []
    for i, length in enumerate(T.shape):
        if length != nblocks * size:
            continue
        lines = line_groups(banks[i], rng)
        cost = sum(math.comb(len(ls), size - 1) for ls in stars(lines, size).values())
        if cost:
            axes.append((cost, i, lines))
    for _, i, lines in sorted(axes):
        perm = (i, (i + 1) % 3, (i + 2) % 3)
        back = [perm.index(x) for x in range(3)]
        A, B, C = [banks[t] for t in perm]
        U = T.transpose(perm)
        for transform, parts in splits(A, lines, size):
            V = (transform.T @ U.reshape(len(U), -1) % field.P).reshape(U.shape)
            points = A @ transform % field.P
            groups = []
            for r, ls in enumerate(parts):
                cols = slice(r * size, (r + 1) * size)
                if size == 3:
                    supported = solve_wedge(V[cols], points[:, cols], B, C, ls, rng)
                else:
                    supported = solve_matrix(V[cols], points[:, cols], B, C, stars(ls, size))
                if not supported:
                    break
                groups.append([tuple(tuple(t[x] for x in back) for t in g) for g in supported])
            if len(groups) == nblocks:
                return groups
    return []
