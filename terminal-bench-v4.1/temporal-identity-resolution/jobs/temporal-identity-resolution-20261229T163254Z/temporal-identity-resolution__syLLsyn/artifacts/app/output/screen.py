"""Quota-preserving robust threshold-coverage search."""
import time
import numpy as np
from numba import njit


def packed(rows):
    offsets = np.zeros(len(rows) + 1, dtype=np.int32)
    np.cumsum([len(row) for row in rows], out=offsets[1:])
    return offsets, np.array([v for row in rows for v in row], dtype=np.int32)


@njit
def pair_index(n, groups, starts, tests):
    # Rows with an extremely long pair list use lazy intersection updates.
    offsets = np.zeros(starts.size, np.int32)
    lazy = np.zeros(starts.size - 1, np.bool_)
    pairs = np.empty(2400000, np.int32)
    tail = 0
    for u in range(lazy.size):
        for i in range(starts[u], starts[u+1]):
            x = tests[i]
            for j in range(i+1, starts[u+1]):
                y = tests[j]
                if groups[x] == groups[y]:
                    pairs[tail] = min(x,y)*n + max(x,y)
                    tail += 1
                    if tail == pairs.size or tail - offsets[u] > 500:
                        tail = offsets[u]
                        lazy[u] = True
                        break
            if lazy[u]:
                break
        offsets[u+1] = tail
    return offsets, pairs[:tail].copy(), lazy


@njit
def update(i, j, init, data, scores, counts, gain, loss, overlap, selection):
    (weights, needs, rows, row_ids, starts, items, alive, pairs, pair_ids,
     lazy, includes, group_ptr, group_items) = data
    scenarios = len(scores)
    da = np.empty(scenarios, np.int32)
    dr = np.empty(scenarios, np.int32)
    if init:
        length = len(weights)
        cut = length
    else:
        cut = rows[i + 1] - rows[i]
        length = cut + rows[j + 1] - rows[j]
    for index in range(length):
        if init:
            u = index
            a = b = 0
        elif index < cut:
            u = row_ids[rows[i] + index]
            a, b = 1, includes[u,j]
        else:
            u = row_ids[rows[j] + index - cut]
            if includes[u,i]:
                continue
            a, b = 0, 1
        w = weights[u]
        changed = False
        for s in range(scenarios):
            if init:
                old = -10
                new = -needs[u]
                for t in range(starts[u], starts[u+1]):
                    x = items[t]
                    if selection[x]:
                        new += alive[x,s]
            else:
                old = counts[u,s]
                new = old + b * alive[j,s] - a * alive[i,s]
            scores[s] += w * (int(new >= 0) - int(old >= 0))
            counts[u,s] = new
            da[s] = w * (int(new == -1) - int(old == -1))
            dr[s] = w * (int(new == 0) - int(old == 0))
            changed |= da[s] != 0 or dr[s] != 0
        if not changed:
            continue
        # Marginals ignore outages here. The live flags are applied once
        # at lookup, including for the pair's common-row correction.
        for t in range(starts[u], starts[u+1]):
            x = items[t]
            for s in range(scenarios):
                gain[x,s] += da[s]
                loss[x,s] += dr[s]
        for t in range(pairs[u], pairs[u+1]):
            x = pair_ids[t]
            for s in range(scenarios):
                overlap[x,s] += dr[s] - da[s]


@njit(nogil=True)
def improve(data, initial, target, steps, method, seed):
    np.random.seed(seed)
    (weights, needs, rows, row_ids, starts, items, alive, pairs, pair_ids,
     lazy, includes, group_ptr, group_items) = data
    n, scenarios = alive.shape
    bought = initial.copy()
    tabu = np.zeros(n, np.int64)
    scores = np.zeros(scenarios, np.int64)
    counts = np.zeros((len(weights), scenarios), np.int16)
    gain = np.zeros((n, scenarios), np.int32)
    loss = np.zeros_like(gain)
    overlap = np.zeros((n*n, scenarios), np.int32)
    update(0, 0, True, data, scores, counts, gain, loss, overlap, bought)
    best = scores.min()
    winner = bought.copy()
    if best >= target:
        return best, winner
    trial = np.empty(scenarios, np.int64)
    penalties = np.ones(scenarios, np.float64)
    mean = max(100., scores.mean() / max(1, bought.sum()))
    scale = int(max(100., (0.12 + np.random.random() * 0.72) * mean))
    tenure = max(3, int(np.sqrt(n) * (0.36 + 0.95 * np.random.random())))
    has_lazy = lazy.any()
    last = 0
    for iteration in range(1, steps + 1):
        low = scores.min()
        # In addition to strict max-min search, use short periods of
        # optimizing the lower tail to cross a plateau of tied outages.
        mode = method
        if iteration <= 15 or (iteration - last) % 70 < 14:
            mode = 0
        if method == 3:
            for s in range(scenarios):
                penalties[s] = 0.94 * penalties[s] + (1. if scores[s] <= low + scale/5 else 0.1)
        top = -1e100
        chosen_i = chosen_j = -1
        ties = 0
        for group in range(len(group_ptr)-1):
            begin, end = group_ptr[group], group_ptr[group+1]
            for out in range(begin, end):
                i = group_items[out]
                if not bought[i]:
                    continue
                for ins in range(begin, end):
                    j = group_items[ins]
                    if bought[j]:
                        continue
                    idx = min(i, j)*n + max(i, j)
                    for s in range(scenarios):
                        ai, aj = alive[i,s], alive[j,s]
                        trial[s] = (scores[s] - ai * loss[i,s] + aj * gain[j,s]
                                    + ai * aj * overlap[idx,s])
                    # Very large rows are usually far above threshold.
                    # Their pair correction can never create an incorrect
                    # acceptance: all moves are rescored exactly on commit.
                    floor = trial[0]
                    for s in range(1, scenarios):
                        floor = min(floor, trial[s])
                    if floor <= best and (tabu[i] >= iteration or tabu[j] >= iteration):
                        continue
                    score = float(floor)
                    secondary = 0.
                    for s in range(scenarios):
                        secondary += min(scale, trial[s] - floor) * penalties[s]
                    if mode == 0:
                        score += 0.01 * secondary / (scale * scenarios)
                    elif mode == 1:
                        score += 0.75 * secondary / scenarios
                    elif mode == 2:
                        score += 0.45 * secondary / scenarios
                    else:
                        score += 0.4 * secondary / (scenarios + 5.)
                    if floor >= target and not has_lazy:
                        winner = bought.copy()
                        winner[i], winner[j] = False, True
                        return floor, winner
                    if floor > best:
                        score += 2 * scale
                    if score >= top:
                        if score > top:
                            ties = 0
                        ties += 1
                        if ties == 1 or np.random.randint(ties) == 0:
                            top = score
                            chosen_i, chosen_j = i, j
        if chosen_i < 0:
            tabu[:] = 0
            continue
        i, j = chosen_i, chosen_j
        tabu[i] = iteration + np.random.randint(1, tenure + 1)
        tabu[j] = iteration + np.random.randint(1, tenure + 1)
        bought[i], bought[j] = False, True
        update(i, j, False, data, scores, counts, gain, loss, overlap, bought)
        value = scores.min()
        if value > best:
            best = value
            winner[:] = bought
            last = iteration
            if best >= target:
                return best, winner
        elif iteration - last > 3*n + 150:
            break
    return best, winner


class Search:
    def __init__(self, order, seed):
        self.order = order
        self.rng = np.random.default_rng(seed)
        self.target = order['target']
        self.n = n = len(order['groups'])
        self.groups = groups = np.array(order['groups'], np.int32)
        self.partition = [np.flatnonzero(groups == g) for g in range(len(order['quota']))]
        self.quota = order['quota']
        self.answer = [int(j) for row, q in zip(self.partition, self.quota) for j in row[:q]]
        self.done = self.target <= 0
        self.best = -1
        self.runs = self.calls = 0
        self.elite = []
        self.data = None
        self.steps = max(25, min(300, int(400000 / max(1,len(order['pairs'])))))

    def prepare(self):
        n = self.n
        rows = [[] for _ in range(n)]
        sets = sorted({frozenset(v) for v in self.order['losses']}, key=len)
        sets = [a for a in sets if not any(a < b for b in sets)]
        alive = np.ones((n,len(sets)), np.int32)
        for s, lost in enumerate(sets):
            if lost:
                alive[list(lost),s] = 0
        weights, needs, tests = [], [], []
        includes = np.zeros((len(self.order['pairs']), n), np.int8)
        for i, (w, k, members) in enumerate(self.order['pairs']):
            weights.append(w)
            needs.append(k)
            tests.append(members)
            for j in members:
                rows[j].append(i)
                includes[i,j] = 1
        starts, items = packed(tests)
        pairs = pair_index(n, self.groups, starts, items)
        self.data = (np.array(weights, np.int32), np.array(needs, np.int32), *packed(rows),
                     starts, items, alive, *pairs, includes, *packed(self.partition))

    def initial(self):
        rng = self.rng
        if not self.elite or rng.random() < .19:
            priority = rng.random(self.n)
        else:
            elite = self.elite
            a = elite[int(rng.random() ** 2 * len(elite))][1]
            b = elite[rng.integers(len(elite))][1]
            priority = rng.random(self.n) * .8 + a * .6 + b * .6
            flip = rng.random(self.n) < 0.015 + 0.18 * rng.random()**2
            priority[flip] = 2.0 - priority[flip]
        p = np.zeros(self.n, np.bool_)
        for ids, q in zip(self.partition, self.quota):
            if q:
                p[ids[np.argsort(priority[ids])[-q:]]] = True
        return p

    def solve_small(self, seconds):
        """For a small stalled order, ask for feasibility at the target.
        Identical threshold tests across outages share one reward variable.
        """
        from ortools.sat.python import cp_model
        start = time.monotonic()
        model = cp_model.CpModel()
        x = [model.new_bool_var('') for _ in range(self.n)]
        for ids, need in zip(self.partition, self.quota):
            model.add(sum(x[j] for j in ids) == need)
        indicators = {}
        for s in range(self.data[6].shape[1]):
            terms, weights = [], []
            for weight, k, members in self.order['pairs']:
                live = tuple(sorted(j for j in members if self.data[6][j, s]))
                if len(live) < k:
                    continue
                key = k, live
                if key not in indicators:
                    if len(live) == 1:
                        indicators[key] = x[live[0]]
                    else:
                        reward = model.new_bool_var('')
                        model.add(sum(x[j] for j in live) >= k * reward)
                        indicators[key] = reward
                terms.append(indicators[key])
                weights.append(weight)
            model.add(cp_model.LinearExpr.weighted_sum(terms, weights) >= self.target)
        hint = set(self.answer)
        for j, v in enumerate(x):
            model.add_hint(v, int(j in hint))
        solver = cp_model.CpSolver()
        solver.parameters.num_workers = 2
        solver.parameters.random_seed = self.runs
        solver.parameters.max_time_in_seconds = max(.02, seconds - time.monotonic() + start)
        status = solver.solve(model)
        if status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
            self.answer = [j for j, v in enumerate(x) if solver.value(v)]
            self.done = True

    def advance(self, pool, seconds):
        end = time.monotonic() + seconds
        if self.data is None:
            self.prepare()
        self.calls += 1
        if self.calls % 3 == 0 and self.n <= 90 and len(self.order['pairs']) <= 600:
            self.solve_small(seconds)
            return
        while not self.done:
            start = time.monotonic()
            tasks = []
            for k in range(2):
                tasks.append(pool.submit(improve, self.data, self.initial(), self.target,
                                         self.steps, self.runs % 4, int(self.rng.integers(1<<31))))
                self.runs += 1
            for task in tasks:
                score, choice = task.result()
                if score > self.best:
                    self.best = score
                    self.answer = np.flatnonzero(choice).tolist()
                    self.done = score >= self.target
                if not any(v == score and np.array_equal(p, choice) for v, p in self.elite):
                    self.elite.append((score, choice))
                    self.elite.sort(key=lambda x: -x[0])
                    self.elite = self.elite[:15]
            if self.runs > 2:
                elapsed = time.monotonic() - start
                if elapsed < .22:
                    self.steps = min(4*self.n+160, self.steps * 2)
                elif elapsed > .65:
                    self.steps = max(4, int(self.steps * .5))
            if time.monotonic() >= end:
                break
