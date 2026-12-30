"""Select one alternative per independent block under a common page budget."""

from functools import reduce
from operator import and_
from time import monotonic


def minimal(group):
    ordered = sorted(set(group), key=int.bit_count)
    if len(ordered) > 400:
        return ordered
    out = []
    for mask in ordered:
        if not any(v & mask == v for v in out):
            out.append(mask)
    return out


def by_group(groups, budget, deadline):
    """Branch on a constrained group, propagating mandatory pages."""
    rows = [minimal(g) for g in groups]
    if any(not g for g in rows):
        return None
    seen = set()

    def descend(used, choices):
        if monotonic() > deadline:
            raise TimeoutError
        while choices:
            room = budget - used.bit_count()
            if room < 0:
                return None
            if used in seen:
                return None
            required = 0
            rest = []
            for group in choices:
                if any(u & used == u for u in group):
                    continue
                options = [u for u in group if (u | used).bit_count() <= budget]
                if not options:
                    return None
                required |= reduce(and_, options)
                rest.append(options)
            if required & ~used:
                used |= required
                choices = rest
                continue
            if not rest:
                return used
            def priority(i):
                smallest = min((x | used).bit_count() for x in rest[i])
                return len(rest[i]), -smallest

            j = min(range(len(rest)), key=priority)
            next_masks = minimal(x | used for x in rest.pop(j))
            for u in next_masks:
                found = descend(u, rest)
                if found is not None:
                    return found
            if len(seen) < 400000:
                seen.add(used)
            return None
        return used if used.bit_count() <= budget else None

    return descend(0, rows)


def pack(rows):
    # Allocate one bit per option and one high guard bit per group.
    # With flag bits set, subtracting 1 from each group clears its
    # flag precisely when the group contains no available option.
    lo = hi = opts = 0
    pos = 0
    pages = {}
    for group in rows:
        lo |= 1 << pos
        for mask in group:
            bit = 1 << pos
            opts |= bit
            while mask:
                page = mask & -mask
                pages[page] = pages.get(page, 0) | bit
                mask ^= page
            pos += 1
        hi |= 1 << pos
        pos += 1
    keeps = {u: opts ^ v for u, v in pages.items()}
    return lo, hi, opts, keeps


def swaps(rows, budget, deadline, result=None):
    """Try to exclude enough pages by local search with tabu moves."""
    from random import Random
    rng = Random(38029)
    lo, hi, opts, keep = pack(rows)
    allpages = list(keep)
    total = sum(keep)
    k = len(allpages) - budget
    if k <= 0:
        return total
    count = len(rows)
    until = {}
    iteration = 0
    best = -1
    last = -100
    while monotonic() < deadline:
        if result is not None and iteration % 32 == 0 and result.poll():
            return result.recv()
        if iteration - last > 50:
            until.clear()
            last = iteration
            best = -1
            rng.shuffle(allpages)
            excluded = allpages[:k]
            pool = allpages[k:]
        before = [opts]
        for u in excluded:
            before.append(before[-1] & keep[u])
        if (((hi | before[-1]) - lo) & hi) == hi:
            return total - sum(excluded)
        score = -1
        move = None
        suffix = opts
        for i in range(k - 1, -1, -1):
            avail = suffix & before[i]
            suffix &= keep[excluded[i]]
            for j, v in enumerate(pool):
                cand = avail & keep[v]
                test = (hi | cand) - lo
                alive = test & hi
                if alive == hi:
                    return total - sum(excluded) + excluded[i] - v
                if until.get(v, -1) >= iteration:
                    continue
                merit = alive.bit_count()*20000
                if merit + count*100 + 99 <= score:
                    continue
                # Prefer moves leaving more than one option available
                # in multiple groups. Randomize equivalent moves.
                again = ((hi | (cand & test)) - lo) & hi
                merit += again.bit_count()*100 + rng.randrange(100)
                if merit > score:
                    move = i, j
                    score = merit
        if move is None:
            break
        if score > best:
            best = score
            last = iteration
        i, j = move
        until[excluded[i]] = iteration + rng.randrange(3, 10)
        excluded[i], pool[j] = pool[j], excluded[i]
        iteration += 1
    raise TimeoutError


def exact_worker(pipe, groups, budget, deadline):
    try:
        pipe.send(by_group(groups, budget, deadline))
    except TimeoutError:
        pass
    finally:
        pipe.close()


def search(groups, budget, deadline):
    try:
        return by_group(groups, budget, min(deadline, monotonic() + 0.12))
    except TimeoutError:
        pass
    # On a difficult board, run the exact search alongside the
    # complementary search over pages to omit, on the second CPU.
    import multiprocessing
    ctx = multiprocessing.get_context('fork')
    recv, send = ctx.Pipe(False)
    job = ctx.Process(target=exact_worker, args=(send, groups, budget, deadline))
    job.start()
    try:
        return swaps(groups, budget, deadline, recv)
    finally:
        if job.is_alive():
            job.terminate()
        job.join()
        recv.close()
        send.close()
