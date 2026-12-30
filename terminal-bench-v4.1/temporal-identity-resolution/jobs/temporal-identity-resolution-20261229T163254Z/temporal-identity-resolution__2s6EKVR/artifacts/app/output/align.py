"""Symmetric quadratic assignment with direct charges."""
import threading
import time
import numpy as np
from numba import njit
from ortools.graph.python import linear_sum_assignment


def assignment(a):
    n = len(a)
    s = linear_sum_assignment.SimpleLinearSumAssignment()
    ii = np.arange(n, dtype=np.int32)
    s.add_arcs_with_cost(np.repeat(ii, n), np.tile(ii, n), np.rint(a).astype(np.int64).ravel())
    if s.solve() != s.OPTIMAL:
        return ii.astype(np.int64)
    return np.array([s.right_mate(i) for i in range(n)], dtype=np.int64)


def relax(f, d, c, p):
    """Use a doubly stochastic relaxation to get a structured initial map."""
    n = len(f)
    x = np.full((n, n), .7/n)
    x[np.arange(n), p] += .3
    a = f.astype(float)
    b = d.astype(float)
    best = None
    for k in range(18):
        grad = a@x@b + c
        q = assignment(grad*100)
        v = int(np.sum(c[np.arange(n), q])+np.sum(f*d[q][:, q])//2)
        if best is None or v < best[0]:
            best = v, q
        h = -x
        h[np.arange(n), q] += 1
        linear = (grad*h).sum()
        quad = ((a@h@b)*h).sum()
        if linear >= -.001:
            break
        t = 1.0 if quad <= 0 else min(1., -linear/quad)
        x += t*h
    return best[1]


@njit(inline="always")
def difference(f, q, c, p, i, j):
    # q is the distance matrix in the current order.
    a, b = p[i], p[j]
    v = c[i, b]+c[j, a]-c[i, a]-c[j, b]+2*f[i, j]*q[i, j]
    for k in range(len(p)):
        v += (f[i, k]-f[j, k])*(q[j, k]-q[i, k])
    return v


@njit
def update(f, q, c, p, deltas, x, y, r, s):
    n = len(p)
    old = deltas[r, s]
    for i in range(n):
        x[i] = f[r, i]-f[s, i]
        y[i] = q[r, i]-q[s, i]
    for i in range(n):
        u, v = x[i], y[i]
        for j in range(i+1, n):
            if j != r and j != s and i != r and i != s:
                deltas[i, j] += (u-x[j])*(v-y[j])
    for i in range(n):
        q[r, i], q[s, i] = q[s, i], q[r, i]
    for i in range(n):
        q[i, r], q[i, s] = q[i, s], q[i, r]
    p[r], p[s] = p[s], p[r]
    # For three positions the restricted objective is a linear assignment:
    # an internal pair is identified by the omitted position and its image.
    # Thus the sum of the two incident swap deltas decreases by old.
    for i in range(n):
        if i == r or i == s:
            continue
        a, b = min(i, r), max(i, r)
        h, k = min(i, s), max(i, s)
        val = difference(f, q, c, p, i, r)
        deltas[h, k] += deltas[a, b]-old-val
        deltas[a, b] = val
    deltas[r, s] = -old


@njit(nogil=True)
def search(f, d, c, start, seed, steps, mode, target):
    np.random.seed(seed)
    p = start.copy()
    n = len(p)
    q = np.empty_like(f)
    deltas = np.empty_like(f)
    x = np.empty(n, dtype=np.int64)
    y = np.empty(n, dtype=np.int64)
    cost = 0
    for i in range(n):
        cost += c[i, p[i]]
        for j in range(n):
            q[i, j] = d[p[i], p[j]]
            if j < i:
                cost += f[i, j]*q[i, j]
    best = cost
    winner = p.copy()
    for i in range(n):
        for j in range(i+1, n):
            deltas[i, j] = difference(f, q, c, p, i, j)
    forbid = np.zeros((n, n), np.int32)
    changed = np.zeros(n, np.int32)
    aspiration = int(n*n*(1.0+np.random.random()*2.5))
    freq = 0
    strict = mode in (1, 3)
    breakout = mode in (2, 3)
    strength = max(2, int(n*(.06+np.random.random()*.09)))
    jump = 0
    random_jump = False
    last = -1
    current = strength
    limit = 1<<59
    for it in range(1, steps+1):
        if best <= target:
            break
        r, s = 0, 1
        freeval, tabuval, aspval = limit, limit, limit
        ar, ass, tr, ts = 0, 1, 0, 1
        if breakout and jump == 0:
            for i in range(n-1):
                for j in range(i+1, n):
                    if deltas[i, j] < freeval:
                        r, s = i, j
                        freeval = deltas[i, j]
            if freeval >= 0:
                if cost == last:
                    current = min(current+1, n//2+2)
                else:
                    current = strength
                last = cost
                jump = current
                random_jump = np.random.random() < min(.45, .04+freq/(50*n))
                if freq > n*20:
                    random_jump = True
                    jump = max(current, n//3)
                    freq = 0
        if breakout and jump > 0:
            jump -= 1
            if random_jump:
                r, s = np.random.randint(n), np.random.randint(n-1)
                if s >= r:
                    s += 1
                if r > s:
                    r, s = s, r
            else:
                age = it-np.random.randint(1, max(2, n//3))
                chosen = limit
                for i in range(n-1):
                    if changed[i] > age:
                        continue
                    for j in range(i+1, n):
                        if changed[j] <= age and deltas[i, j] < chosen:
                            r, s = i, j
                            chosen = deltas[i, j]
                if chosen == limit:
                    r, s = np.random.randint(n), np.random.randint(n-1)
                    if s >= r:
                        s += 1
                    if r > s:
                        r, s = s, r
        if not breakout:
            for i in range(n-1):
                a = p[i]
                for j in range(i+1, n):
                    val = deltas[i, j]
                    ex, ey = forbid[i, p[j]], forbid[j, a]
                    if mode == 0 and min(ex, ey) < it-aspiration:
                        if val < aspval:
                            ar, ass, aspval = i, j, val
                    if val >= freeval:
                        continue
                    if (max(ex, ey) if strict else min(ex, ey)) < it or val+cost < best:
                        r, s, freeval = i, j, val
                    elif val < tabuval:
                        tr, ts, tabuval = i, j, val
            if aspval < limit and freeval+cost >= best:
                r, s = ar, ass
            elif freeval == limit:
                r, s = tr, ts
            if mode == 0:
                a1 = int(np.random.random()**3*n*7.5)+1
                a2 = int(np.random.random()**3*n*7.5)+1
            elif mode == 1:
                a1 = int((.22+np.random.random()*.55)*n)+1
                a2 = int((.22+np.random.random()*.55)*n)+1
            else:
                a1 = int((.65+np.random.random()*.65)*n)+1
                a2 = int((.65+np.random.random()*.65)*n)+1
            forbid[r, p[r]] = it+a1
            forbid[s, p[s]] = it+a2
        changed[r], changed[s] = it, it
        cost += deltas[r, s]
        update(f, q, c, p, deltas, x, y, r, s)
        freq += 1
        if cost < best:
            best = cost
            winner[:] = p
            freq = 0
    return best, winner


@njit(nogil=True)
def polish(f, d, c, p, initial, target, maxpasses):
    # Exact best improvement over all swaps and length-three cycles. The
    # linearization is corrected for the pairs with two moved endpoints.
    n = len(p)
    q = np.empty_like(f)
    cost = initial
    g = np.empty_like(f)
    for it in range(maxpasses):
        if cost <= target:
            break
        for i in range(n):
            for j in range(n):
                q[i, j] = d[p[i], p[j]]
        for i in range(n):
            for j in range(n):
                v = c[i, p[j]]
                for k in range(n):
                    v += f[i, k]*q[j, k]
                g[i, j] = v
            base = g[i, i]
            for j in range(n):
                g[i, j] -= base
        delta = 0
        x, y, z = 0, 0, 0
        for i in range(n):
            for j in range(i+1, n):
                a, b = q[i, j], f[i, j]
                swap = g[i, j]+g[j, i]+2*a*b
                if swap < delta:
                    delta = swap
                    x, y, z = i, j, i
                for k in range(j+1, n):
                    h, l = q[j, k], q[k, i]
                    u, v = f[j, k], f[k, i]
                    step1 = (g[i, j]+g[j, k]+g[k, i] + b*(a+h-l)+u*(h+l-a)+v*(l+a-h))
                    step2 = (g[i, k]+g[k, j]+g[j, i] + b*(a+l-h)+u*(h+a-l)+v*(l+h-a))
                    if step1 < delta:
                        delta = step1
                        x, y, z = i, j, k
                    if step2 < delta:
                        delta = step2
                        x, y, z = i, k, j
        if not delta:
            break
        cost += delta
        if z == x:
            p[x], p[y] = p[y], p[x]
        else:
            p[x], p[y], p[z] = p[y], p[z], p[x]
    return cost


class Solver:
    def __init__(self, o, seed):
        f, d, c = self.data = tuple(np.asarray(o[k], dtype=np.int64) for k in ("flow", "distance", "fees"))
        n = self.n = len(f)
        self.target = o["target"]
        self.lock = threading.Lock()
        self.rng = [np.random.default_rng(seed+i) for i in range(2)]
        self.steps = [max(500, min(14000, 65000000//max(n*n, 1)))]*2
        self.archive = []
        if n <= 1:
            self.initial = list(range(n))
            return
        linear = np.outer(f.sum(axis=0), d.sum(axis=0))/(n-1)
        gl = np.sort(f, axis=1)[:, 1:][:, ::-1]@np.sort(d, axis=1)[:, 1:].T
        self.seeds = [assignment(c), assignment(2*c+linear), assignment(2*c+gl),
                      np.arange(n, dtype=np.int64)]
        self.seeds.sort(key=lambda p:c[np.arange(n), p].sum()+(f*d[p][:, p]).sum()//2)
        self.initial = self.seeds[0].tolist()

    def step(self, slot, attempt, deadline):
        n = self.n
        f, d, c = self.data
        rng = self.rng[slot]
        with self.lock:
            archive = list(self.archive)
        if attempt < len(self.seeds):
            p = self.seeds[attempt]
        elif attempt < 7:
            p = relax(f, d, c, self.seeds[attempt-4])
        elif archive and rng.random() < .72:
            rank = int(rng.random()**2*len(archive))
            p = archive[rank][1].copy()
            if len(archive) > 1 and rng.random() < .68:
                q = archive[rng.integers(len(archive))][1]
                # Partially transform one elite map into another by swaps.
                pos = np.argsort(p)
                for i in rng.permutation(n)[:rng.integers(max(1, n//10), max(2, 2*n//3))]:
                    j = pos[q[i]]
                    pos[p[i]], pos[p[j]] = j, i
                    p[i], p[j] = p[j], p[i]
            k = min(n, 2+int(rng.random()**1.5*n*.32))
            idx = rng.choice(n, k, replace=False)
            p[idx] = p[np.roll(idx, 1)]
        else:
            p = rng.permutation(n)
        mode = [0, 2, 1, 4, 0, 3, 1, 0, 2, 4][attempt%10]
        ti = time.monotonic()
        steps = self.steps[slot]
        cost, p = search(f, d, c, p, int(rng.integers(1<<30)), steps, mode, self.target)
        duration = time.monotonic()-ti
        if cost > self.target and duration < 2:
            self.steps[slot] = max(200, min(150000, int(steps*min(3., .48/max(.0001, duration)))))
        if cost > self.target and (not archive or cost <= archive[0][0] or attempt%3 == 1):
            cost = polish(f, d, c, p, cost, self.target, 18)
        with self.lock:
            if not any(v == cost for v, q in self.archive):
                self.archive.append((cost, p))
                self.archive.sort(key=lambda t:t[0])
                del self.archive[20:]
        return p if not archive or cost < archive[0][0] or cost <= self.target else None
