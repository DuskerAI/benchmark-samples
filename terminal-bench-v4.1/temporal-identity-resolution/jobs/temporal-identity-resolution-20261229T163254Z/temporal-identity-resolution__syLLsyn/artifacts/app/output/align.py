"""Quadratic crosswalk search with incremental symmetric swap costs."""
import time
import numpy as np
from numba import njit


@njit
def assignment(cost):
    n = cost.shape[0]
    u = np.zeros(n + 1)
    v = np.zeros(n + 1)
    assign = np.zeros(n + 1, np.int64)
    prev = np.zeros(n + 1, np.int64)
    for i in range(1, n + 1):
        assign[0] = i
        j = 0
        delta = np.full(n + 1, 1e99)
        chosen = np.zeros(n + 1, np.bool_)
        while assign[j] != 0:
            chosen[j] = True
            row = assign[j]
            best = 1e99
            col = 0
            for y in range(1, n + 1):
                if not chosen[y]:
                    value = cost[row-1, y-1] - u[row] - v[y]
                    if value < delta[y]:
                        delta[y] = value
                        prev[y] = j
                    if delta[y] < best:
                        col = y
                        best = delta[y]
            for y in range(n + 1):
                if chosen[y]:
                    u[assign[y]] += best
                    v[y] -= best
                else:
                    delta[y] -= best
            j = col
        while j:
            assign[j] = assign[prev[j]]
            j = prev[j]
    p = np.empty(n, np.int64)
    for j in range(n):
        p[assign[j + 1]-1] = j
    return p


@njit(inline='always')
def change(f, aligned, fees, p, i, j):
    a, b = p[i], p[j]
    value = fees[i, b] + fees[j, a] - fees[i, a] - fees[j, b]
    total = 0
    for k in range(p.size):
        total += (f[i, k] - f[j, k]) * (aligned[j, k] - aligned[i, k])
    return value + total + 2 * f[i, j] * aligned[i, j]


@njit
def setup(f, d, fees, p):
    n = len(p)
    aligned = np.empty_like(d)
    delta = np.zeros((n, n), np.int64)
    value = 0
    for i in range(n):
        for j in range(n):
            aligned[i, j] = d[p[i], p[j]]
    for i in range(n):
        value += fees[i, p[i]]
        for j in range(i+1, n):
            delta[i, j] = change(f, aligned, fees, p, i, j)
            value += f[i, j] * aligned[i, j]
    return value, aligned, delta


@njit
def exchange(f, aligned, fees, p, delta, r, s, tmp):
    n = p.size
    old = delta[r, s]
    for i in range(n):
        tmp[0, i] = f[r, i] - f[s, i]
        tmp[1, i] = aligned[s, i] - aligned[r, i]
        tmp[2, i] = (delta[min(i, r), max(i, r)] + delta[min(i, s), max(i, s)] - old)
        aligned[r, i], aligned[s, i] = aligned[s, i], aligned[r, i]
    for i in range(n):
        aligned[i, r], aligned[i, s] = aligned[i, s], aligned[i, r]
        for j in range(i + 1, n):
            delta[i, j] += (tmp[0, i] - tmp[0, j]) * (tmp[1, j] - tmp[1, i])
    p[r], p[s] = p[s], p[r]
    # In a symmetric problem the sum of the two new deltas involving
    # the moved entries and a third index equals the old sum minus old.
    for i in range(n):
        if i != r and i != s:
            v = change(f, aligned, fees, p, r, i)
            delta[min(i, r), max(i, r)] = v
            delta[min(i, s), max(i, s)] = tmp[2, i] - v
    delta[r, s] = -old


@njit(nogil=True)
def search(f, d, c, initial, target, iterations, method, seed):
    np.random.seed(seed)
    p = initial.copy()
    n = len(p)
    cost, matrix, delta = setup(f, d, c, p)
    best, winner = cost, p.copy()
    if cost <= target or n < 2:
        return best, winner
    taboo = np.empty((n, n), np.int64)
    recent = np.zeros(n, np.int64)
    tmp = np.empty((3, n), np.int64)
    age = max(6, int((0.7 + 1.8 * np.random.random()) * n * n))
    for i in range(n):
        for j in range(n):
            taboo[i, j] = -np.random.randint(1, max(2, age // 2))
        taboo[i, p[i]] = 0
    last = 0
    local = -1
    length = max(3, n // 12)
    perturb = 0
    force = 0
    strength = np.random.random() * 0.5 + 0.55
    breakout = method >= 2
    for it in range(1, iterations + 1):
        least = 1 << 60
        r, s = -1, -1
        if breakout and perturb == 0:
            for i in range(n-1):
                for j in range(i+1, n):
                    if delta[i, j] < least:
                        least, r, s = delta[i, j], i, j
            if least >= 0:
                # Vary both the strength and the direction of perturbations.
                if local == cost:
                    length = min(n // 2 + 2, length + 1)
                else:
                    length = max(2, int(n * (0.04 + 0.09 * np.random.random())))
                local = cost
                perturb = length
                chance = np.random.random()
                force = 1 if chance < 0.7 else (2 if chance < 0.9 else 3)
                if it - last > max(150, 8 * n):
                    perturb = max(3, n // 3)
                    force = 3
                    last = it
                r = -1
        if breakout and perturb:
            if force == 3:
                r = np.random.randint(0, n)
                s = np.random.randint(0, n-1)
                if s >= r:
                    s += 1
                if r > s:
                    r, s = s, r
            else:
                least = 1 << 60
                for i in range(n-1):
                    for j in range(i+1, n):
                        allowed = (taboo[i,p[j]] < it and taboo[j,p[i]] < it)
                        if force == 2:
                            allowed = allowed and max(recent[i], recent[j]) < it - length
                        if delta[i,j] < least and (allowed or cost + delta[i,j] < best):
                            least, r, s = delta[i,j], i, j
            perturb -= 1
        elif not breakout:
            aspiration = False
            for i in range(n-1):
                for j in range(i+1, n):
                    t = min(taboo[i,p[j]], taboo[j,p[i]])
                    v = delta[i,j]
                    aspire = t < it - age or cost + v < best
                    if (aspire and not aspiration) or ((aspire or (not aspiration and t < it)) and v < least):
                        aspiration = aspire
                        least, r, s = v, i, j
        if r == -1:
            r = np.random.randint(0, n-1)
            s = np.random.randint(r+1, n)
        if method == 0:
            t1 = int(n * 8 * np.random.random() ** 3)
            t2 = int(n * 8 * np.random.random() ** 3)
        elif breakout:
            t1 = int(n * (0.7 + np.random.random() * 0.5))
            t2 = int(n * (0.7 + np.random.random() * 0.5))
        else:
            t1 = int(n * (strength + 0.4 * np.random.random()))
            t2 = int(n * (strength + 0.4 * np.random.random()))
        taboo[r, p[r]] = it + t1
        taboo[s, p[s]] = it + t2
        recent[r] = recent[s] = it
        cost += delta[r,s]
        exchange(f, matrix, c, p, delta, r, s, tmp)
        if cost < best:
            best = cost
            winner[:] = p
            last = it
            if cost <= target:
                break
    return best, winner


class Search:
    def __init__(self, order, seed):
        self.order = order
        self.f, self.d, self.c = [np.array(order[k], dtype=np.int64)
                                  for k in ('flow', 'distance', 'fees')]
        self.target = int(order['target'])
        self.n = n = len(self.f)
        self.rng = np.random.default_rng(seed)
        self.answer = list(range(n))
        self.done = n <= 1
        self.best = 10**25
        self.elite = []
        self.runs = 0
        self.chunk = max(800, 20000000 // (n*n + 1000))

    def start(self):
        n, k, rng = self.n, self.runs, self.rng
        self.runs += 1
        if k == 0:
            return assignment(self.c.astype(np.float64))
        if k == 1:
            fa = self.f.sum(1).astype(float)
            da = self.d.sum(1).astype(float)
            return assignment(self.c + np.outer(fa - fa.mean(), da - da.mean()) / max(n-2, 1))
        if k == 2:
            return np.arange(n, dtype=np.int64)
        if k == 3:
            x = np.sort(self.f, axis=1)[:, 1:]
            y = np.sort(self.d, axis=1)[:, :0:-1]
            return assignment(self.c + 0.5 * x @ y.T)
        if not self.elite or rng.random() < 0.16:
            return rng.permutation(n)
        first = int(rng.random() ** 2 * len(self.elite))
        p = self.elite[first][1].copy()
        if len(self.elite) > 1 and rng.random() < 0.55:
            j = rng.integers(len(self.elite) - 1)
            q = self.elite[j + int(j >= first)][1]
            # Choose assignments from both parents without duplicating a
            # destination. Complete conflicts by displacing the current match.
            inverse = np.argsort(p)
            for a in rng.permutation(n)[:rng.integers(max(1, n//5), n)]:
                b = inverse[q[a]]
                inverse[p[a]], inverse[p[b]] = b, a
                p[a], p[b] = p[b], p[a]
        if rng.random() < 0.7:
            ids = rng.permutation(n)[:max(2, int((rng.random()**2 * .45 + .04) * n))]
            p[ids] = p[np.roll(ids, 1)]
        return p

    def advance(self, pool, seconds):
        end = time.monotonic() + seconds
        while not self.done:
            work = []
            for _ in range(2):
                p = self.start()
                method = [0, 2, 1, 2, 0, 1][(self.runs - 1) % 6]
                work.append(pool.submit(search, self.f, self.d, self.c, p, self.target,
                                        self.chunk, method, int(self.rng.integers(1 << 31))))
            for result in work:
                cost, p = result.result()
                if cost < self.best:
                    self.best = cost
                    self.answer = p.tolist()
                    self.done = cost <= self.target
                if not any(cost == c and np.array_equal(p, q) for c, q in self.elite):
                    self.elite.append((cost, p))
                    self.elite.sort(key=lambda x: x[0])
                    if len(self.elite) > 18:
                        del self.elite[18:]
            if time.monotonic() >= end:
                break
            if self.runs % 12 == 0 and self.chunk < 50000000 // (self.n**2 + 500):
                self.chunk *= 2
