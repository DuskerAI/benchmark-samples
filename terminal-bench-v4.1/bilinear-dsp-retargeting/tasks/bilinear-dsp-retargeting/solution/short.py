"""Exact one- and two-slot compilation, including nonminimal representations."""

from collections import defaultdict
from fractions import Fraction
from itertools import chain, combinations, product
from math import gcd, isqrt, prod

import numpy as np

from linear import MAX_GAIN, instruction


def direction(v):
    """Primitive integer representative of a nonzero rational direction."""
    unit = gcd(*v)
    if next(x for x in v if x) < 0:
        unit = -unit
    return tuple(x // unit for x in v)


def two_plane(rows, u, v, r, s, banks, order, lookup):
    # u,v are independent columns of this unfolding with a nonzero r,s minor.
    # Each possible first tap annihilates one term, exposing the other as
    # a rank-one matrix. Store its two indices and scale, not a guessed pairing.
    a, b, c = (banks[i] for i in order)
    det = u[r] * v[s] - u[s] * v[r]
    hits = []
    for i, x in enumerate(a):
        if not np.array_equal(det * x, (x[r] * v[s] - x[s] * v[r]) * u + (u[r] * x[s] - u[s] * x[r]) * v):
            continue
        m = (x[r] * rows[s] - x[s] * rows[r]).reshape(b.shape[1], c.shape[1])
        p, q = next(zip(*np.nonzero(m)))
        j = lookup[order[1]].get(direction(m[:, q]))
        k = lookup[order[2]].get(direction(m[p]))
        if j is None or k is None or not np.array_equal(m * m[p, q], np.outer(m[:, q], m[p])):
            continue
        hits.append((i, j, k, Fraction(m[p, q], b[j, p] * c[k, q])))

    inv = np.argsort(order)
    for (i, j, k, w), (h, l, n, z) in combinations(hits, 2):
        # Distinct catalogue rays in this plane have a nonzero minor.
        minor = a[i, r] * a[h, s] - a[i, s] * a[h, r]
        first = instruction([(i, l, n)[d] for d in inv], -z / minor)
        second = instruction([(h, j, k)[d] for d in inv], w / minor)
        if first and second:
            yield [first, second]


def denominators(d, factors):
    # Assign each prime power of the reduced denominator to one slot
    # containing it. The coordinate factors often supply the split directly.
    for f in factors:
        yield gcd(pow(f, d.bit_length(), d), d)
    remaining = d
    parts = [1]
    for p in chain([2], range(3, isqrt(d) + 1, 2)):
        if p * p > remaining:
            break
        if remaining % p:
            continue
        power = 1
        while remaining % p == 0:
            power *= p
            remaining //= p
        if power > MAX_GAIN or remaining == 1:
            return
        new = [a * power for a in parts if a * power <= MAX_GAIN]
        yield from new
        parts.extend(new)


def repeated(ids, gain, factors):
    """Split a gain with an oversized denominator across identical slots."""
    n, d = abs(gain.numerator), gain.denominator
    # For coprime a,b solve xb + ya = n. Choose the largest x <= MAX_GAIN
    # that leaves y positive; then x > -a, and either y < b or x is maximal.
    for a in denominators(d, factors):
        b = d // a
        if max(a, b) > MAX_GAIN:
            continue
        x = n * pow(b, -1, a) % a
        x += (min(MAX_GAIN, n // b) - x) // a * a
        if abs(n - x * b) <= MAX_GAIN * a:
            part = Fraction(x if gain > 0 else -x, a)
            yield [instruction(ids, part), instruction(ids, gain - part)]
            return


def one_ray(t, banks, anchor, columns, lookup, limit, pending):
    ids = [table.get(direction(v)) for table, v in zip(lookup, columns)]
    split = None
    if None not in ids:
        factors = [bank[i, j] for bank, i, j in zip(banks, ids, anchor)]
        gain = Fraction(t[anchor], prod(factors))
        slot = instruction(ids, gain)
        if slot:
            yield [slot]
        elif limit == 2 and gain.denominator <= MAX_GAIN:
            # Beyond the gain bound at least one summand must be integral.
            part = min(abs(gain.numerator) // gain.denominator, MAX_GAIN)
            if gain < 0:
                part = -part
            rest = instruction(ids, gain - part)
            if rest:
                yield [instruction(ids, part), rest]
        elif limit == 2 and gain.denominator <= MAX_GAIN**2:
            split = repeated(ids, gain, factors)
    if limit == 1:
        return
    # A sum of two nonzero products can have rank one only if two axes
    # are shared. On the remaining axis group secants by their projection
    # modulo the desired direction. Include these even if a direct tap exists:
    # the secant may be the only choice that fits the board's page budget.
    for axis, (bank, u) in enumerate(zip(banks, columns)):
        fixed = [d for d in range(3) if d != axis]
        if any(ids[d] is None for d in fixed):
            continue
        scale = prod(banks[d][ids[d], anchor[d]] for d in fixed)
        r = anchor[axis]
        groups = defaultdict(list)
        for i, x in enumerate(bank):
            if i != ids[axis]:
                groups[direction(u[r] * x - x[r] * u)].append(i)
        for ray, group in groups.items():
            s = next(j for j, x in enumerate(ray) if x)
            for i, j in combinations(group, 2):
                x, y = bank[i], bank[j]
                det = (x[r] * y[s] - x[s] * y[r]) * scale
                taps = ids.copy()
                taps[axis] = i
                first = instruction(taps, Fraction(u[r] * y[s] - u[s] * y[r], det))
                taps[axis] = j
                second = instruction(taps, Fraction(x[r] * u[s] - x[s] * u[r], det))
                if first and second:
                    yield [first, second]
    # A direct tap with an enormous scale may just be a decoy. Only
    # investigate its denominator if the ordinary choices cannot fit.
    if split is not None:
        if pending is None:
            yield from split
        else:
            pending.append(split)


def short(t, banks, mode, pending):
    anchor = next(zip(*np.nonzero(t)), None)
    if anchor is None:
        # Opposite instructions on any one triple; only the pages matter.
        pages = [{page: i for i, (page, _) in enumerate(bank)} for bank in mode["banks"]]
        for ids in product(*(p.values() for p in pages)):
            yield [[*ids, 1, 1], [*ids, -1, 1]]
        return
    lookup = [{direction(x): i for i, x in enumerate(bank)} for bank in banks]
    columns = []
    for axis in range(3):
        order = [axis, (axis + 1) % 3, (axis + 2) % 3]
        view = t.transpose(order)
        rows = view.reshape(len(view), -1)
        r, p, q = (anchor[d] for d in order)
        u = view[:, p, q]
        columns.append(u)
        minor = next(zip(*np.nonzero(u[r] * rows - np.outer(u, rows[r]))), None)
        if minor is not None:
            s, j = minor
            yield from two_plane(rows, u, rows[:, j], r, s, banks, order, lookup)
            return
    yield from one_ray(t, banks, anchor, columns, lookup, mode["limit"], pending)
