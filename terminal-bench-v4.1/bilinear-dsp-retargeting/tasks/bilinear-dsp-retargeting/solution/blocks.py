"""The 5- and 7-product formulas have a central tap and complementary pairs."""

from collections import Counter, defaultdict
from itertools import combinations, product

import numpy as np

from linear import P, inverse, key, normal, pivots


def stars(bank, d):
    # Project away each potential centre. Coincident images give its secants.
    for i, v in enumerate(bank):
        j = np.flatnonzero(v)[0]
        groups = defaultdict(list)
        for k, ray in enumerate(normal(v[j] * bank - bank[:, j, None] * v)):
            if i != k:
                groups[ray.tobytes()].append(k)
        double = [list(combinations(g, 2)) for g in groups.values() if len(g) >= 2]
        for lines in combinations(double, d - 1):
            for pairs in product(*lines):
                raw = bank[[i, *(a for a, b in pairs)]]
                cols, space, op = pivots(raw)
                if len(cols) != d:
                    continue
                # Express one member of each pair as e0 - ej in a rescaled basis.
                other = bank[[b for a, b in pairs]][:, cols] @ op % P
                scale = -np.diag(normal(other)[:, 1:]) % P
                basis = raw * np.r_[1, scale][:, None] % P
                yield space.tobytes(), (i, pairs, basis)


def chords(ray, bank):
    # The two complementary terms can use the same input. In this case
    # neither of their other taps need lie in the surviving rank-one span.
    pivot = np.flatnonzero(ray)[0]
    groups = defaultdict(list)
    for i, direction in enumerate(normal(ray[pivot] * bank - bank[:, pivot, None] * ray)):
        if direction.any():
            groups[direction.tobytes()].append(i)
    for group in groups.values():
        for i, j in combinations(group, 2):
            cols, _, op = pivots(bank[[i, j]])
            u, v = ray[cols] @ op % P
            yield i, j, u * bank[i] % P, v * bank[j] % P


def split_slice(matrix, bank, other, left, lookup):
    """Factor a two-plane using a pair of catalogue rays on one side."""
    cols, _, _ = pivots(matrix)
    if len(cols) == 1:
        ray = matrix[:, cols[0]]
        i = left.get(key(ray))
        row = matrix[np.flatnonzero(ray)[0]]
        j = lookup.get(key(row))
        if i is not None:
            axis = np.flatnonzero(bank[i])[0]
            v = matrix[axis] * pow(int(bank[i, axis]), -1, P) % P
            for a, b, x, y in chords(v, other):
                yield (i, a), (i, b), np.outer(bank[i], y) % P
                yield (i, b), (i, a), np.outer(bank[i], x) % P
        if j is not None:
            axis = np.flatnonzero(other[j])[0]
            v = matrix[:, axis] * pow(int(other[j, axis]), -1, P) % P
            for a, b, x, y in chords(v, bank):
                yield (a, j), (b, j), np.outer(y, other[j]) % P
                yield (b, j), (a, j), np.outer(x, other[j]) % P
        return
    if len(cols) != 2:
        return
    frame = matrix[:, cols]
    loc, _, op = pivots(frame.T)
    uv = bank[:, loc] @ op % P
    inside = np.flatnonzero(np.all(uv @ frame.T % P == bank, axis=1))
    # Project off one left direction. What survives must itself be a tap
    # on the right. Useful when a two-wire bank fits the entire plane.
    if len(inside) > 2:
        perps = bank[inside][:, loc][:, ::-1] * np.array([-1, 1])
        keep = [ray.tobytes() in lookup for ray in normal(perps @ matrix[loc])]
        inside = inside[keep]
    for i, j in combinations(inside, 2):
        inv = inverse(bank[[i, j]][:, loc].T)
        if inv is None:
            continue
        right = inv @ matrix[loc] % P
        first, second = (lookup.get(ray.tobytes()) for ray in normal(right))
        if first is not None and second is not None:
            yield (i, first), (j, second), np.outer(bank[j], right[1]) % P
            yield (j, second), (i, first), np.outer(bank[i], right[0]) % P


def residual(matrix, left, right):
    i, j = np.unravel_index(np.argmax(matrix), matrix.shape)
    if not matrix[i, j] or np.any((np.outer(matrix[:, j], matrix[i]) - matrix[i, j] * matrix) % P):
        return None
    b, c = left.get(key(matrix[:, j])), right.get(key(matrix[i]))
    if b is not None and c is not None:
        return b, c


def blocks(t, banks, family, limit):
    d = 4 if family == "cascade" else 3
    count = limit // (2 * d - 1)
    lead = t.shape.index(d * count)
    perm = [lead, (lead + 1) % 3, (lead + 2) % 3]
    a, b, c = [banks[k] % P for k in perm]
    x = t.transpose(perm).reshape(len(a[0]), -1) % P
    left = {r.tobytes(): i for i, r in enumerate(normal(b))}
    right = {r.tobytes(): i for i, r in enumerate(normal(c))}
    candidates = defaultdict(list)
    for space, star in stars(a, d):
        candidates[space].append(star)
    # Whole families of local frames span each block, including alternate designs.
    spans = [s for s, _ in Counter({s: len(g) for s, g in candidates.items()}).most_common(count)]
    fixed = [candidates[s][0][2] for s in spans]
    for block, span in enumerate(spans):
        menus = []
        for center, pairs, basis in candidates[span]:
            frames = fixed.copy()
            frames[block] = basis
            transform = inverse(np.vstack(frames).T)
            if transform is None:
                continue
            rows = transform[d * block : d * (block + 1)] @ x % P
            head, *tail = rows.reshape(d, b.shape[1], c.shape[1])
            choices = [list(split_slice(m, b, c, left, right)) for m in tail]
            for selection in product(*choices):
                rest = (head + sum(term[2] for term in selection)) % P
                top = residual(rest, left, right)
                if top is None:
                    continue
                triples = [(center, *top)]
                for (i, j), (v, w, _) in zip(pairs, selection):
                    triples.extend([(i, *v), (j, *w)])
                menus.append([tuple(r[q] for q in np.argsort(perm)) for r in triples])
        yield menus
