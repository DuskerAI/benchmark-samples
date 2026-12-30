"""Quadratic assignment search with incremental exchange costs."""
from time import monotonic
import threading
import numpy as np
from numba import njit
from ortools.graph.python import linear_sum_assignment


@njit(inline='always')
def delta(f, g, fees, p, i, j):
    a = p[i]
    b = p[j]
    s = fees[i,b]+fees[j,a]-fees[i,a]-fees[j,b]
    for k in range(p.size):
        s += (f[i,k]-f[j,k])*(g[j,k]-g[i,k])
    return s+2*f[i,j]*g[i,j]


@njit(nogil=True)
def improve(f, d, fees, initial, goal, mode, iterations, seed):
    np.random.seed(seed)
    n = initial.size
    p = initial.copy()
    g = np.empty_like(d)
    value = 0
    for i in range(n):
        value += fees[i,p[i]]
        for j in range(n):
            g[i,j] = d[p[i],p[j]]
        for j in range(i):
            value += f[i,j]*g[i,j]
    best = value
    winner = p.copy()
    if best <= goal or n <= 1:
        return best, winner
    diff = np.empty_like(d)
    for i in range(n):
        for j in range(i+1, n):
            diff[i,j] = delta(f, g, fees, p, i, j)
    x = np.empty(n, dtype=np.int64)
    y = x.copy()
    tabu = np.zeros_like(f)
    age = 0
    jump = 0
    random_jump = False
    prev_min = -1
    strength = max(2, n//10)
    r = 0
    s = 1
    for t in range(1, iterations+1):
        # Tabu search alternates with runs of steepest descent and directed
        # perturbations from local minima.
        tabu_step = (mode == 0 or jump > 0)
        if jump > 0 and random_jump:
            r = np.random.randint(n)
            s = (r+np.random.randint(1,n)) % n
            if s < r:
                r, s = s, r
            move = diff[r,s]
        else:
            move = 1 << 60
            if tabu_step:
                aspiration = best-value
                for i in range(n-1):
                    a = p[i]
                    for j in range(i+1,n):
                        v = diff[i,j]
                        if v < move and (v < aspiration or tabu[i,p[j]] < t or tabu[j,a] < t):
                            move, r, s = v, i, j
            else:
                for i in range(n-1):
                    for j in range(i+1,n):
                        v = diff[i,j]
                        if v < move:
                            move, r, s = v, i, j
                if move >= 0:
                    if value == prev_min:
                        strength = min(n, strength+1)
                    else:
                        strength = max(2, n//12+np.random.randint(1+n//18))
                    prev_min = value
                    jump = strength
                    random_jump = np.random.random() < min(.7, .07 + age/(18.*n))
                    continue
            if move == 1 << 60:
                r = np.random.randint(n)
                s = (r+np.random.randint(1,n)) % n
                if s < r:
                    r,s = s,r
                move = diff[r,s]
        if jump:
            jump -= 1
        age += 1
        if mode == 0:
            tenure = n*(.35 + np.random.random()*.9)
        else:
            tenure = n*(.45 + np.random.random()*.4)
        tabu[r,p[r]] = t+int(tenure*(.3+.8*np.random.random()))
        tabu[s,p[s]] = t+int(tenure*(.3+.8*np.random.random()))
        p[r],p[s] = p[s],p[r]
        value += move
        if value < best:
            age = 0
            best = value
            winner[:] = p
            if best <= goal:
                break
        for i in range(n):
            x[i] = f[r,i]-f[s,i]
            y[i] = g[r,i]-g[s,i]
        for i in range(n):
            g[r,i],g[s,i] = g[s,i],g[r,i]
        for i in range(n):
            g[i,r],g[i,s] = g[i,s],g[i,r]
        for i in range(n-1):
            a = x[i]
            b = y[i]
            for j in range(i+1,n):
                diff[i,j] += (a-x[j])*(b-y[j])
        for i in range(n):
            if i != r:
                diff[min(i,r),max(i,r)] = delta(f,g,fees,p,i,r)
            if i != s:
                diff[min(i,s),max(i,s)] = delta(f,g,fees,p,i,s)
    return best, winner


def assignment(cost):
    n = len(cost)
    if not n:
        return np.zeros(0, dtype=np.int64)
    solver = linear_sum_assignment.SimpleLinearSumAssignment()
    solver.add_arcs_with_cost(np.repeat(np.arange(n), n), np.tile(np.arange(n), n),
                              np.rint(cost.ravel()).astype(np.int64))
    if solver.solve() == solver.OPTIMAL:
        return np.array([solver.right_mate(i) for i in range(n)], dtype=np.int64)
    return np.arange(n, dtype=np.int64)


class Align:
    def __init__(self, o, seed):
        self.goal = o['target']
        self.n = n = len(o['flow'])
        self.f, self.d, self.fees = (np.array(o[k], dtype=np.int64).reshape(n, n)
                                    for k in ('flow', 'distance', 'fees'))
        self.lock = threading.Lock()
        self.rng = [np.random.default_rng(seed+lane) for lane in range(2)]
        self.elite = []
        self.best = 1 << 62
        direct = assignment(self.fees)
        approx = np.outer(self.f.sum(axis=1), self.d.sum(axis=1))/max(1, n-1)
        bound = np.sort(self.f,axis=1)[:,1:] @ np.sort(self.d,axis=1)[:,1:][:,::-1].T
        self.start = [[assignment(self.fees + approx), direct],
                      [assignment(self.fees + .5*bound), np.arange(n, dtype=np.int64)]]
        for starts in self.start:
            for p in starts:
                self.record(int(self.fees[np.arange(n),p].sum()+
                                (self.f*self.d[p][:,p]).sum()//2), p)
        self.loops = [0,0]

    def done(self):
        return self.best <= self.goal

    def record(self, value, sol):
        with self.lock:
            if value < self.best:
                self.best, self.answer = value, sol
            for j, (v, p) in enumerate(self.elite):
                if np.count_nonzero(sol != p) < max(2, self.n//10):
                    if v <= value:
                        return
                    self.elite.pop(j)
                    break
            self.elite.append((value, sol))
            self.elite.sort(key=lambda x: x[0])
            del self.elite[20:]

    def restart(self, lane):
        rng, n = self.rng[lane], self.n
        if self.start[lane]:
            return self.start[lane].pop(0)
        if rng.random() < (.17 if not lane else .06):
            return rng.permutation(n)
        with self.lock:
            parents = [x for _,x in self.elite]
        p = parents[int(rng.random()**2*len(parents))].copy()
        if len(parents)>1 and rng.random()<.6:
            other = parents[rng.integers(len(parents))]
            inv = np.argsort(p)
            for i in rng.permutation(n)[:rng.integers(max(1,n//8), max(2,2*n//3))]:
                j = inv[other[i]]
                inv[p[i]], inv[p[j]] = j, i
                p[i], p[j] = p[j], p[i]
        if rng.random()<.75:
            k = min(n, 3+int(n*rng.uniform(.02, .45 if not lane else .23)))
            ids = rng.choice(n, k, replace=False)
            p[ids] = p[rng.permutation(ids)]
        return p

    def run(self, lane, end):
        rng = self.rng[lane]
        while monotonic() < end and not self.done():
            p = self.restart(lane)
            count = self.loops[lane]
            self.loops[lane] += 1
            it = max(80, int(self.n*rng.uniform(4, 18 if not lane else 10)))
            if not count % 12:
                it *= 3
            v, q = improve(self.f, self.d, self.fees, p, self.goal, lane, it, int(rng.integers(2**31)))
            self.record(v, q)

    def solution(self):
        return self.answer.tolist()
