"""Independent, exact B-series execution. There is no table of preferred programs."""

from math import lcm


def decode(mode, program):
    if not isinstance(program, list) or not 1 <= len(program) <= mode["limit"]:
        raise ValueError(f"need 1..{mode['limit']} multipliers")
    slots, pages = [], set()
    for number, row in enumerate(program):
        if not isinstance(row, list) or len(row) != 5 or not all(type(x) is int for x in row):
            raise ValueError(f"slot {number}: expected five integers")
        p, q = row[3:]
        if not (0 < abs(p) < 2**127 and 0 < q < 2**127):
            raise ValueError(f"slot {number}: gain outside range")
        vectors = []
        for axis, (bank, i) in enumerate(zip(mode["banks"], row)):
            if not 0 <= i < len(bank):
                raise ValueError(f"slot {number}: invalid bank {axis} tap")
            page, vector = bank[i]
            pages.add(page)
            vectors.append(vector)
        slots.append((p, q, *vectors))
    return slots, pages


def discrepancy(target, slots):
    # Clear denominators once. Python integers avoid floating point and fixed-width overflow.
    unit = lcm(*(q for p, q, a, b, c in slots))
    terms = [(p * (unit // q), a, b, c) for p, q, a, b, c in slots]
    for i, plane in enumerate(target):
        for j, outputs in enumerate(plane):
            contributions = [(scale * a[i] * b[j], c) for scale, a, b, c in terms]
            for k, expected in enumerate(outputs):
                actual = sum(v * c[k] for v, c in contributions)
                if actual != expected * unit:
                    return f"wrong output {k} for unit inputs {i},{j}: expected {expected}"
    return ""


def checks(board, answer):
    modes = board["modes"]
    complete = isinstance(answer, list) and len(answer) == len(modes)
    used = set()
    all_decoded = complete
    for i, mode in enumerate(modes):
        prefix = f"{i:02}.{mode['family']}"
        try:
            if not complete:
                raise ValueError(f"expected a list of {len(modes)} programs")
            slots, pages = decode(mode, answer[i])
        except ValueError as exc:
            yield prefix + ".slots", str(exc)
            yield prefix + ".map", "blocked: cannot execute invalid slots"
            all_decoded = False
        else:
            used.update(pages)
            yield prefix + ".slots", ""
            yield prefix + ".map", discrepancy(mode["target"], slots)
    if not all_decoded:
        yield "resident", "blocked: invalid program"
    else:
        n, cap = len(used), board["budget"]
        yield "resident", f"{n} pages used, {cap} available" if n > cap else ""
