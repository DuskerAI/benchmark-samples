"""Set packing with customer opening costs."""
import time
import numpy as np
from numba import njit
from ortools.sat.python import cp_model


def packed(rows):
    offsets = np.zeros(len(rows) + 1, dtype=np.int32)
    np.cumsum([len(row) for row in rows], out=offsets[1:])
    return offsets, np.array([v for row in rows for v in row], dtype=np.int32)


@njit
def change(data, chosen, owner, usage, i, direction):
    gross, rs, rows, cs, clients, fees, nrow = data
    chosen[i] = direction > 0
    value = direction * gross[i]
    for z in range(rs[i], rs[i+1]):
        owner[rows[z]] = i if direction > 0 else -1
    for z in range(cs[i], cs[i+1]):
        c = clients[z]
        if direction == 1 and usage[c] == 0:
            value -= fees[c]
        usage[c] += direction
        if usage[c] == 0:
            value += fees[c]
    return value


@njit(inline='always')
def conflicts(i, owner, blocked, marked, stamp, rs, rows):
    k = 0
    for z in range(rs[i], rs[i+1]):
        b = owner[rows[z]]
        if b >= 0 and marked[b] != stamp:
            marked[b] = stamp
            blocked[k] = b
            k += 1
    return k


@njit
def construct(data, chosen, owner, usage, tabu, step, factor, bias, allow_loss):
    gross, rs, rows, cs, clients, fees, nrow = data
    n = len(gross)
    priority = np.empty(n)
    exponent = 0.58 + np.random.random() * 0.5
    for i in range(n):
        priority[i] = -1.0
        if chosen[i] or tabu[i] > step:
            continue
        adj = 0
        for k in range(cs[i], cs[i+1]):
            c = clients[k]
            if usage[c] == 0:
                adj += fees[c]
        value = (gross[i] - factor * adj) / (rs[i+1] - rs[i]) ** exponent
        priority[i] = value * (1.0 + bias * np.random.random())
    result = 0
    for t in np.argsort(-priority):
        if priority[t] <= 0:
            break
        free = True
        for z in range(rs[t], rs[t+1]):
            if owner[rows[z]] >= 0:
                free = False
                break
        if free:
            net = gross[t]
            for z in range(cs[t], cs[t+1]):
                c = clients[z]
                if usage[c] == 0:
                    net -= fees[c]
            if net > 0 or allow_loss:
                result += change(data, chosen, owner, usage, t, 1)
    return result


@njit(nogil=True)
def local_search(data, initial, target, steps, method, seed):
    np.random.seed(seed)
    gross, rs, rows, cs, clients, fees, nrow = data
    n = len(gross)
    chosen = np.zeros(n, np.bool_)
    usage = np.zeros(len(fees), np.int32)
    owner = np.full(nrow, -1, np.int32)
    score = 0
    for i in range(n):
        if initial[i]:
            score += change(data, chosen, owner, usage, i, 1)
    best, winner = score, chosen.copy()
    tabu = np.zeros(n, np.int32)
    if best >= target:
        return best, winner
    score += construct(data, chosen, owner, usage, tabu, 1, np.random.random() * 0.9,
                       0.12 + 0.6 * np.random.random(), method == 1)
    if score > best:
        best = score
        winner[:] = chosen
    blocked = np.empty(n, np.int32)
    marked = np.full(n, -1, np.int64)
    touched = np.zeros(len(usage), np.int32)
    usage_shift = np.zeros(len(usage), np.int32)
    size = max(5, int(chosen.sum()))
    base_tenure = max(5, int(size * (np.random.random() * 0.22 + 0.05)))
    last = 1
    last_kick = 0
    stamp = 0
    for it in range(1, steps+1):
        if best >= target:
            break
        # Diversify by temporarily opening a set of records. Start some
        # runs from the incumbent, others from the latest local solution.
        if it - max(last, last_kick) > max(55, size):
            last_kick = it
            ratio = 0.06 + np.random.random()**2 * 0.37
            reset = np.random.random() < 0.55
            if reset:
                owner[:] = -1
                usage[:] = 0
                score = 0
                chosen[:] = False
                for i in range(n):
                    if winner[i]:
                        score += change(data, chosen, owner, usage, i, 1)
            for i in range(n):
                if chosen[i] and np.random.random() < ratio:
                    score += change(data, chosen, owner, usage, i, -1)
                    tabu[i] = it + np.random.randint(2, 8)
            score += construct(data, chosen, owner, usage, tabu, it, np.random.random(),
                               np.random.random(), np.random.random() < 0.25)
            if score > best:
                best = score
                winner[:] = chosen
                last = it
                if best >= target:
                    break
        top = -1e30
        selected = -1
        threshold = best - score
        jitter = 0.0 if method == 0 else (0.025 if method == 1 else .1)
        factor = 1.0
        if method == 2 and it % 70 > 44:
            factor = 0.62
        for i in range(n):
            if chosen[i]:
                # A plan may be unprofitable with its remaining customers.
                val = -gross[i]
                for z in range(cs[i], cs[i+1]):
                    c = clients[z]
                    if usage[c] == 1:
                        val += fees[c]
                if val <= 0:
                    continue
                perturbed = float(val)
            else:
                stamp += 1
                k = conflicts(i, owner, blocked, marked, stamp, rs, rows)
                val = gross[i]
                forbidden = tabu[i] > it
                for j in range(k):
                    b = blocked[j]
                    val -= gross[b]
                    if tabu[b] > it:
                        forbidden = True
                # Compute the net change to the customer union only once,
                # including customers shared by multiple displaced plans.
                nt = 0
                for j in range(k):
                    b = blocked[j]
                    for z in range(cs[b], cs[b+1]):
                        c = clients[z]
                        if usage_shift[c] == 0:
                            touched[nt] = c
                            nt += 1
                        usage_shift[c] += 1
                extra = 0
                for z in range(cs[i], cs[i+1]):
                    c = clients[z]
                    if usage[c] == 0:
                        extra += fees[c]
                    elif usage_shift[c] != 0:
                        usage_shift[c] = 0
                for j in range(nt):
                    c = touched[j]
                    if usage_shift[c] == usage[c]:
                        val += fees[c]
                    usage_shift[c] = 0
                val -= extra
                if forbidden and val <= threshold:
                    continue
                perturbed = val + (1. - factor) * extra
                if k and val <= 0:
                    # Ejecting several plans can free valuable records.
                    # Give those moves a chance even before the refill.
                    if method != 0:
                        perturbed /= 1. + (k - 1) * 0.35
                    if jitter:
                        perturbed *= 1. - jitter * np.random.random()
            if val > threshold:
                perturbed += 1e9
            if perturbed > top:
                selected, top = i, perturbed
        if selected < 0:
            tabu[:] = 0
            continue
        i = selected
        if chosen[i]:
            score += change(data, chosen, owner, usage, i, -1)
            tabu[i] = it + 2
        else:
            stamp += 1
            k = conflicts(i, owner, blocked, marked, stamp, rs, rows)
            for j in range(k):
                b = blocked[j]
                score += change(data, chosen, owner, usage, b, -1)
                tabu[b] = it + np.random.randint(3, 2*base_tenure + 1)
            score += change(data, chosen, owner, usage, i, 1)
            # Protect an entering plan briefly, but make it possible to
            # replace it as soon as a better companion is discovered.
            tabu[i] = it + np.random.randint(1, max(3, base_tenure//2))
        if score > best:
            best = score
            winner[:] = chosen
            last = it
    return best, winner


class Search:
    def __init__(self, order, seed):
        self.order = order
        self.rng = np.random.default_rng(seed)
        self.plans, self.fees = order['plans'], order['fees']
        self.n = n = len(self.plans)
        numbers = {}
        records = [[numbers.setdefault(r, len(numbers)) for r in rs] for _, rs, _ in self.plans]
        self.data = (np.array([v for v, _, _ in self.plans], np.int64),
                     *packed(records),
                     *packed([cs for _, _, cs in self.plans]), np.array(self.fees, np.int64),
                     len(numbers))
        self.target = order['target']
        self.done = self.target <= 0
        self.answer = []
        self.best = 0
        self.elite = []
        self.runs = self.calls = 0
        self.cp_seed = seed
        self.steps = max(15, min(3000, 900000 // (n + 1),
                                 5000000 // (len(self.data[2]) + len(self.data[4]) + 1)))

    def remember(self, v, selected):
        if v > self.best:
            self.answer = np.flatnonzero(selected).tolist()
            self.best = v
            self.done = v >= self.target
        if v > 0 and not any(v == x and np.array_equal(selected, y) for x, y in self.elite):
            self.elite.append((v, selected))
            self.elite.sort(key=lambda x: -x[0])
            del self.elite[12:]

    def cp(self, duration, freeze=False, workers=1):
        return self.solve_cp(duration, freeze, workers, np.random.default_rng(self.cp_seed + self.runs))

    def solve_cp(self, duration, freeze, workers, rng):
        """Solve a restricted packing, accounting for fees already paid."""
        start = time.monotonic()
        if freeze and self.answer:
            # Let the solver exchange a bundle while holding the remaining
            # contracts fixed. Include all compatible unchosen proposals.
            p = min(.7, max(.035, 50 / (len(self.answer) + 1)))
            ratio = rng.uniform(.45, 1.25) * p
            if rng.random() < .5 and len(self.elite) > 1:
                # Recombine different packings by retaining their common
                # plans and optimizing over the remaining records.
                other = self.elite[rng.integers(1, len(self.elite))][1]
                fixed = [i for i in self.answer if other[i] and rng.random() > .05]
            else:
                fixed = [i for i in self.answer if rng.random() > ratio]
        else:
            fixed = []
        used = {r for i in fixed for r in self.plans[i][1]}
        paid = {c for i in fixed for c in self.plans[i][2]}
        choices = [i for i, (_, rows, _) in enumerate(self.plans) if used.isdisjoint(rows)]
        if not choices:
            return 0, np.zeros(self.n, bool)
        m = cp_model.CpModel()
        variables = []
        values = []
        clients = {}
        rows = {}
        hint = set(self.answer)
        for i in choices:
            gross, rs, cs = self.plans[i]
            x = m.new_bool_var('')
            variables.append(x)
            values.append(gross)
            for r in rs:
                rows.setdefault(r, []).append(x)
            for c in cs:
                if c not in paid and self.fees[c]:
                    if c not in clients:
                        clients[c] = m.new_bool_var('')
                    m.add_implication(x, clients[c])
            if self.answer:
                m.add_hint(x, int(i in hint))
        for row in rows.values():
            if len(row) > 1:
                m.add_at_most_one(row)
        if self.answer:
            active = {c for i in hint for c in self.plans[i][2]}
            for c, y in clients.items():
                m.add_hint(y, int(c in active))
        obj = cp_model.LinearExpr.weighted_sum(
            variables + list(clients.values()), values + [-self.fees[c] for c in clients])
        m.maximize(obj)
        solver = cp_model.CpSolver()
        param = solver.parameters
        param.num_workers = workers
        param.max_time_in_seconds = max(0.015, duration - (time.monotonic() - start))
        param.random_seed = int(rng.integers(1<<27))
        param.absolute_gap_limit = 0.5
        if len(choices) > 700:
            param.cp_model_probing_level = 0
            param.symmetry_level = 0
        status = solver.solve(m)
        p = np.zeros(self.n, bool)
        if status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            p[fixed] = True
            p[[i for i, x in zip(choices, variables) if solver.value(x)]] = True
            # Recover the actual charge on the selected union.
            ids = np.flatnonzero(p)
            return (sum(self.plans[i][0] for i in ids)
                    - sum(self.fees[c] for c in {k for i in ids for k in self.plans[i][2]})), p
        return 0, p

    def initial(self):
        rng = self.rng
        if not self.elite or rng.random() < 0.11:
            return np.zeros(self.n, bool)
        x = self.elite[int(rng.random()**3 * len(self.elite))][1].copy()
        if rng.random() < .4 and len(self.elite) > 1:
            y = self.elite[rng.integers(len(self.elite))][1]
            x &= y
        return x & (rng.random(self.n) > rng.random() ** 2 * .42)

    def advance(self, pool, seconds):
        end = time.monotonic() + seconds
        self.calls += 1
        if self.n <= 350 and (self.calls == 1 or self.calls % 3 == 0):
            self.remember(*self.cp(seconds, workers=2))
            if self.done or time.monotonic() >= end:
                return
        while not self.done:
            tasks = []
            start = time.monotonic()
            if self.runs >= 4 and self.runs % 5 == 0 and end - start > .15 and self.answer:
                tasks.append(pool.submit(self.cp, min(.45, end - start), True))
            for _ in range(2 - len(tasks)):
                tasks.append(pool.submit(local_search, self.data, self.initial(), self.target,
                                         self.steps, self.runs % 3, int(self.rng.integers(1<<31))))
                self.runs += 1
            for task in tasks:
                self.remember(*task.result())
            if self.runs > 2:
                elapsed = time.monotonic() - start
                if elapsed < .15:
                    self.steps = min(self.steps * 2, 18000)
                elif elapsed > .75:
                    self.steps = max(4, self.steps // 2)
            if time.monotonic() >= end:
                break
