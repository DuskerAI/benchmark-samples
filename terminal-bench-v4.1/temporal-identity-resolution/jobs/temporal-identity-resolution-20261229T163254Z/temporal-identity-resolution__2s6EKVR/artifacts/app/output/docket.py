"""Set packing with shared setup charges."""
import math
import threading
import time
import numpy as np
from numba import njit


@njit
def flip(data, state, i):
    gross, fees, rp, rs, cp, cs, _, _, _, _ = data
    on, taken, count, which = state
    adding = not on[i]
    on[i] = adding
    val = gross[i]
    for h in range(rp[i], rp[i+1]):
        taken[rs[h]] = i if adding else -1
    for h in range(cp[i], cp[i+1]):
        c = cs[h]
        which[c] ^= i
        if adding:
            if not count[c]:
                val -= fees[c]
            count[c] += 1
        else:
            count[c] -= 1
            if not count[c]:
                val -= fees[c]
    return val if adding else -val


@njit(inline='always')
def free_gain(data, state, i):
    gross, fees, rp, rs, cp, cs, _, _, _, _ = data
    on, taken, count, which = state
    for h in range(rp[i], rp[i+1]):
        if taken[rs[h]] != -1:
            return -1
    gain = gross[i]
    for h in range(cp[i], cp[i+1]):
        c = cs[h]
        if not count[c]:
            gain -= fees[c]
    return gain


@njit
def seed_solution(data, state, order):
    score = 0
    for i in order:
        if free_gain(data, state, i) > 0:
            score += flip(data, state, i)
    return score


@njit
def fill(data, state, log, length, marked, candidates, iteration, scale, depth):
    """Repair vacated records. Include plans benefiting from any newly
    paid customer and remove plans left bearing an unprofitable charge."""
    gross, fees, rp, rs, cp, cs, rr, ri, cc, ci = data
    on, taken, count, which = state
    found = 0
    processed = 0
    value = 0
    for step in range(depth):
        start = processed
        # Dropping one plan may leave another as the only user of a fee.
        while processed < length:
            i = log[processed]
            processed += 1
            if on[i]:
                continue
            for h in range(cp[i], cp[i+1]):
                c = cs[h]
                if count[c] == 1 and fees[c]:
                    j = which[c]
                    m = gross[j]
                    for b in range(cp[j], cp[j+1]):
                        d = cs[b]
                        if count[d] == 1:
                            m -= fees[d]
                    if m < 0:
                        value += flip(data, state, j)
                        log[length] = j
                        length += 1
        for a in range(start, processed):
            i = log[a]
            if not on[i]:
                for h in range(rp[i], rp[i+1]):
                    r = rs[h]
                    if taken[r] < 0:
                        for k in range(rr[r], rr[r+1]):
                            j = ri[k]
                            if marked[j] != iteration:
                                marked[j] = iteration
                                candidates[found] = j
                                found += 1
            else:
                for h in range(cp[i], cp[i+1]):
                    c = cs[h]
                    if count[c] == 1 and fees[c]:
                        for k in range(cc[c], cc[c+1]):
                            j = ci[k]
                            if marked[j] != iteration:
                                marked[j] = iteration
                                candidates[found] = j
                                found += 1
        top = 0.
        candidate = -1
        kept = 0
        for a in range(found):
            j = candidates[a]
            gain = free_gain(data, state, j)
            if gain > 0:
                merit = gain*scale[j]
                if merit > top:
                    top, candidate = merit, j
            else:
                # A loss may be reversed when the next plan opens a customer.
                blocked = False
                for h in range(rp[j], rp[j+1]):
                    if taken[rs[h]] >= 0:
                        blocked = True
                        break
                if blocked:
                    continue
            candidates[kept] = j
            kept += 1
        found = kept
        if candidate < 0:
            break
        log[length] = candidate
        length += 1
        value += flip(data, state, candidate)
    return value, length


@njit
def insert(data, state, log, length, i):
    gross, fees, rp, rs, cp, cs, _, _, _, _ = data
    on, taken, count, which = state
    value = 0
    for h in range(rp[i], rp[i+1]):
        j = taken[rs[h]]
        if j >= 0:
            value += flip(data, state, j)
            log[length] = j
            length += 1
    value += flip(data, state, i)
    log[length] = i
    return value, length+1


@njit(nogil=True)
def improve(data, seed, order, start, scale, records, steps, temp, mode, target):
    np.random.seed(seed)
    gross, fees, rp, rs, cp, cs, rr, ri, cc, ci = data
    n = len(gross)
    on = np.zeros(n, np.bool_)
    taken = np.full(records, -1, np.int32)
    count = np.zeros(len(fees), np.int32)
    which = np.zeros(len(fees), np.int32)
    state = on, taken, count, which
    score = 0
    for i in start:
        score += flip(data, state, i)
    score += seed_solution(data, state, order)
    best = score
    winner = on.copy()
    log = np.empty(4*n+80, np.int32)
    candidates = np.empty(n, np.int32)
    marked = np.zeros(n, np.int32)
    temperature = temp
    tries = 0
    successes = 0
    for it in range(1, steps+1):
        if best >= target:
            break
        # Try an unselected plan, sometimes favoring the most profitable
        # plans in the current perturbed construction order.
        j = np.random.randint(n)
        if mode != 1 and np.random.random() < .62:
            j = order[int(np.random.random()**2*n)]
        if on[j]:
            continue
        delta, length = insert(data, state, log, 0, j)
        # Extend some proposals through another row or a shared customer.
        # In particular neither of two complementary plans needs to earn
        # a positive net benefit by itself.
        chain = .32 if mode == 0 else .55 if mode == 1 else .18
        for move in range(1+mode%2):
            if np.random.random() >= chain:
                break
            first = log[length-1]
            chosen = -1
            merit = -1.e30
            for _ in range(5):
                if (length == 1 or np.random.random() < .48) and cp[first+1] > cp[first]:
                    c = cs[np.random.randint(cp[first], cp[first+1])]
                    p = ci[np.random.randint(cc[c], cc[c+1])]
                else:
                    pick = log[np.random.randint(length)]
                    if on[pick]:
                        continue
                    r = rs[np.random.randint(rp[pick], rp[pick+1])]
                    if taken[r] != -1:
                        continue
                    p = ri[np.random.randint(rr[r], rr[r+1])]
                if on[p]:
                    continue
                z = gross[p]*1.
                for h in range(cp[p], cp[p+1]):
                    c = cs[h]
                    if not count[c]:
                        z -= fees[c]
                valid = True
                for h in range(rp[p], rp[p+1]):
                    x = taken[rs[h]]
                    if x >= 0:
                        if x == first or x == j:
                            valid = False
                            break
                        z -= gross[x]*.57
                if valid and z > merit:
                    merit, chosen = z, p
            if chosen < 0:
                break
            gain, length = insert(data, state, log, length, chosen)
            delta += gain
        gain, length = fill(data, state, log, length, marked, candidates, it, scale, 12)
        delta += gain
        if delta < 0:
            tries += 1
        if delta >= 0 or np.random.random() < math.exp(delta/max(temperature, .0001)):
            if delta < 0:
                successes += 1
            score += delta
            if score > best:
                best = score
                winner[:] = on
        else:
            for k in range(length-1, -1, -1):
                flip(data, state, log[k])
        if it%256 == 0:
            part = it/steps
            rate = (.085 if mode == 1 else .027 if mode == 0 else .012)*(1.-part)**3
            if successes > rate*max(1, tries):
                temperature *= .885
            else:
                temperature = min(temp*2., temperature*1.10)
            if part > .88:
                temperature *= .83
            successes, tries = 0, 0
        if it%4096 == 0:
            score += seed_solution(data, state, order)
            if score > best:
                best = score
                winner[:] = on
    return best, winner


def indices(lst, n):
    ptr = np.zeros(len(lst)+1, np.int32)
    ptr[1:] = np.cumsum([len(a) for a in lst])
    val = np.array([j for a in lst for j in a], np.int32)
    inv = np.zeros(n+1, np.int32)
    if len(val):
        inv[1:] = np.bincount(val, minlength=n).cumsum()
    ind = np.repeat(np.arange(len(lst), dtype=np.int32), np.diff(ptr))[np.argsort(val)]
    return ptr, val, inv, ind


class Solver:
    def __init__(self, o, seed):
        self.target = o["target"]
        self.plans = plans = o["plans"]
        self.n = len(plans)
        self.initial = []
        self.lock = threading.Lock()
        self.archive = []
        self.rng = [np.random.default_rng(seed+j) for j in range(2)]
        self.steps = [30000, 30000]
        if not plans or self.target <= 0:
            return
        # Compress sparse row ids. Unused rows have no effect on decisions.
        lookup = {}
        rows = [[lookup.setdefault(j, len(lookup)) for j in p[1]] for p in plans]
        self.records = len(lookup)
        rp, rs, rr, ri = indices(rows, self.records)
        cp, cs, cc, ci = indices([p[2] for p in plans], len(o["fees"]))
        self.gross = gross = np.asarray([p[0] for p in plans], np.int32)
        self.fees = fees = np.asarray(o["fees"], np.int32)
        self.data = gross, fees, rp, rs, cp, cs, rr, ri, cc, ci
        self.mult = np.diff(rp)
        self.charge = np.array([sum(o["fees"][i] for i in p[2]) for p in plans])
        self.temp = max(1., float(gross.mean())*.27)
        self.steps = [max(400, min(30000, int(2.e6/(max(1, np.diff(rr).mean())+
                      max(1, len(cs)/max(1, len(fees)))))))]*2

    def step(self, slot, attempt, deadline):
        rng = self.rng[slot]
        with self.lock:
            pop = list(self.archive)
        if (attempt < 2 and self.n <= 1200) or (attempt >= 2 and attempt%4 == 2):
            from pack_model import optimize
            candidate = optimize(self, pop, attempt, rng, deadline)
            if candidate is not None:
                benefit = 0
                charged = set()
                for i in candidate:
                    w, rows, customers = self.plans[i]
                    benefit += w
                    charged.update(customers)
                benefit -= sum(int(self.fees[j]) for j in charged)
                if benefit > 0:
                    v = np.zeros(self.n, np.bool_)
                    v[candidate] = True
                    self.remember(benefit, v)
                    return candidate
            if self.n <= 1200 and attempt == 0:
                return None
        if time.monotonic() >= deadline:
            return None
        a = rng.random()*.78
        scale = (1+rng.random(self.n)*rng.random()*.55)/(self.mult**(rng.random()*.95))
        order = np.argsort(-(self.gross-a*self.charge)*scale).astype(np.int32)
        start = np.empty(0, np.int32)
        mode = attempt%3
        if pop and rng.random() < .87:
            idx = int(rng.random()**3*len(pop))
            p = pop[idx][1]
            if len(pop) > 1 and rng.random() < .39:
                q = pop[int(rng.integers(len(pop)))][1]
                part = p & (q | (rng.random(self.n) < rng.random()*.75))
                order = np.concatenate((np.flatnonzero(q), order[~q[order]])).astype(np.int32)
            else:
                part = p & (rng.random(self.n) < (1-rng.random()**2*.32))
            start = np.flatnonzero(part).astype(np.int32)
        steps = self.steps[slot]
        t = time.monotonic()
        best, sol = improve(self.data, int(rng.integers(1<<30)), order, start, scale,
                         self.records, steps, self.temp, mode, self.target)
        elapsed = time.monotonic()-t
        if elapsed < 2 and best < self.target:
            self.steps[slot] = max(100, min(1200000, int(steps*min(5., .48/max(.00001, elapsed)))))
        self.remember(best, sol)
        return np.flatnonzero(sol) if not pop or best > pop[0][0] or best >= self.target else None

    def remember(self, best, sol):
        with self.lock:
            if not any(v == best for v, p in self.archive):
                self.archive.append((best, sol))
                self.archive.sort(key=lambda x:-x[0])
                del self.archive[24:]
