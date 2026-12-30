"""Robust threshold coverage. All exchanges preserve each group quota."""
from time import monotonic
import threading
import numpy as np
from numba import njit


@njit
def adjust(row, tests, ptr, alive, group, members, pop, change, add, drop,
           pair, diff_add, diff_drop, diff_both, selected):
    # A row affects an insertion at k-1, and a deletion at k. For a
    # simultaneous exchange cancel both effects if both tests survive.
    # Only a bought test can be removed. Store its corrections for every
    # prospective replacement, even one currently in the selection.
    n = alive.size
    end = ptr[row+1]
    start = ptr[row]
    for x in range(start, end):
        i = tests[x]
        if group[i] != group[tests[start]]:
            start = x
        mask = alive[i] & change
        if mask == 0:
            continue
        for z in range(pop[mask]):
            s = members[mask,z]
            add[i,s] += diff_add[s]
            drop[i,s] += diff_drop[s]
        if selected[i]:
            for y in range(start, end):
                j = tests[y]
                if group[i] != group[j]:
                    break
                common = mask & alive[j]
                k = i*n+j
                for z in range(pop[common]):
                    s = members[common,z]
                    pair[k,s] += diff_both[s]


@njit
def exchange(i, j, params, workspace, selected):
    group, tests, ptr, rows, offsets, w, needed, alive, members, pop = params
    val, count, add, drop, pair, da, dr, dp = workspace
    n = group.size
    pair[j*n:(j+1)*n,:] = 0
    a = offsets[i]
    b = offsets[j]
    finish = offsets[i+1]
    stop = offsets[j+1]
    while a < finish or b < stop:
        u = rows[a] if a < finish else w.size
        v = rows[b] if b < stop else w.size
        row = min(u,v)
        left = 0
        right = 0
        if u == row:
            a += 1
            left = alive[i]
        if v == row:
            b += 1
            right = alive[j]
        mask = left ^ right
        change = 0
        for z in range(pop[mask]):
            t = members[mask,z]
            old = count[row,t]
            new = old+1 if ((right >> t) & 1) else old-1
            count[row,t] = new
            if min(old,new) < -2 or min(old,new) > 0:
                continue
            price = w[row]
            val[t] += price*(int(new >= 0)-int(old >= 0))
            da[t] = price*(int(new == -1)-int(old == -1))
            dr[t] = price*(int(old == 0)-int(new == 0))
            dp[t] = -da[t]-dr[t]
            change |= 1 << t
        if change:
            adjust(row, tests, ptr, alive, group, members, pop, change, add, drop,
                   pair, da, dr, dp, selected)
        if right:
            # Initialize the newly bought instrument even on rows where
            # this exchange left the total number of usable tests unchanged.
            mask = 0
            for z in range(pop[right]):
                t = members[right,z]
                r = count[row,t]
                if r == 0 or r == -1:
                    dp[t] = w[row] if r == 0 else -w[row]
                    mask |= 1 << t
            if mask:
                for y in range(ptr[row],ptr[row+1]):
                    other = tests[y]
                    if group[other] == group[j]:
                        common = mask & alive[other]
                        for z in range(pop[common]):
                            t = members[common,z]
                            pair[j*n+other,t] += dp[t]


@njit
def initialize(params, selected):
    group, tests, ptr, rows, offsets, w, needed, alive, members, pop = params
    n = group.size
    m = w.size
    L = members.shape[1]
    count = np.empty((m, L), np.int32)
    val = np.zeros(L, np.int64)
    add = np.zeros((n,L), np.int32)
    drop = np.zeros((n,L), np.int32)
    pair = np.zeros((n*n,L), np.int32)
    da = np.zeros(L,np.int32)
    dr = np.zeros(L,np.int32)
    dp = np.zeros(L,np.int32)
    for row in range(m):
        for t in range(L):
            count[row,t] = -needed[row]
        for a in range(ptr[row],ptr[row+1]):
            i = tests[a]
            if selected[i]:
                mask = alive[i]
                for z in range(pop[mask]):
                    count[row,members[mask,z]] += 1
        mask = 0
        for t in range(L):
            x = count[row,t]
            if x >= 0:
                val[t] += w[row]
            if x == 0 or x == -1:
                da[t] = w[row] if x == -1 else 0
                dr[t] = -w[row] if x == 0 else 0
                dp[t] = -da[t]-dr[t]
                mask |= 1 << t
        if mask:
            adjust(row, tests, ptr, alive, group, members, pop, mask, add,
                   drop, pair, da, dr, dp, selected)
    return val, count, add, drop, pair, da, dr, dp


@njit(nogil=True)
def improve(params, selected, goal, iterations, mode, scale, seed):
    np.random.seed(seed)
    selected = selected.copy()
    n = selected.size
    workspace = initialize(params, selected)
    val, count, add, drop, pair, da, dr, dp = workspace
    group = params[0]
    L = val.size
    winner = selected.copy()
    best = val.min()
    if best >= goal or iterations == 0:
        return best, winner
    tabu = np.zeros(n, np.int64)
    since = 0
    length = max(2, int(min(selected.sum(),n-selected.sum())**.5))
    softness = 0.
    margin = 1.
    jitter = 0.
    for step in range(1,iterations+1):
        if step % 19 == 1:
            if not mode:
                softness = np.random.choice(np.array([.0,.01,.03,.12]))
                margin = scale*(.35+np.random.random())
            else:
                softness = .08+np.random.random()*.8
                margin = scale*(.15+np.random.random()*.85)
            jitter = 1.e-7 * (np.random.random()+.1)
        threshold = val.min()+margin
        if mode:
            threshold = min(threshold, max(best, val.min()+margin*.2))
        merit = -1.e40
        rem, ins = -1, -1
        newval = -1
        for i in range(n):
            if not selected[i]:
                continue
            for j in range(n):
                if selected[j] or group[i] != group[j]:
                    continue
                k = i*n+j
                worst = 1 << 32
                penalty = 0.
                total = 0
                for s in range(L):
                    x = val[s]+drop[i,s]+add[j,s]+pair[k,s]
                    if x < worst:
                        worst = x
                    gap = max(0., threshold-x)
                    penalty += gap*gap
                    total += x
                if worst < goal and worst <= best and (tabu[i] >= step or tabu[j] >= step):
                    continue
                q = worst - softness*penalty/margin + total*jitter
                if worst >= goal:
                    q += 1.e30
                elif worst > best:
                    q += .3*(worst-best)
                if q > merit:
                    merit = q
                    rem, ins, newval = i, j, worst
        if rem < 0:
            tabu[:] = 0
            continue
        selected[rem] = False
        exchange(rem, ins, params, workspace, selected)
        selected[ins] = True
        since += 1
        if newval > best:
            winner[:] = selected
            best = newval
            since = 0
            if best >= goal:
                break
        tenure = length*(.15 + np.random.random()*(1.6 if mode == 0 else 1.0))
        tabu[rem] = step+1+int(tenure)
        tabu[ins] = step+int(tenure*np.random.random()*.85)
        if since > (7 if mode else 12)*length+30:
            break
    return best, winner


class Screen:
    def __init__(self, o, seed):
        self.goal = o['target']
        n = self.n = len(o['groups'])
        self.lock = threading.Lock()
        self.rng = [np.random.default_rng(seed+k) for k in range(2)]
        self.quota = o['quota']
        self.groups = [np.flatnonzero(np.array(o['groups'])==i) for i in range(len(o['quota']))]
        # Losses which are strict subsets of another cannot set a lower yield.
        losses = sorted(set(map(frozenset,o['losses'])),key=len,reverse=True)
        active = []
        for lost in losses:
            if not any(lost <= other for other in active):
                active.append(lost)
        L = len(active)
        members = np.zeros((1<<L,L), dtype=np.int32)
        pop = np.zeros(1<<L,dtype=np.int32)
        for b in range(1<<L):
            s = [j for j in range(L) if b>>j & 1]
            members[b,:len(s)] = s
            pop[b] = len(s)
        alive = [sum(1<<j for j, lost in enumerate(active) if i not in lost) for i in range(n)]
        group = o['groups']
        tests, ptr, w, K = [], [0], [], []
        rows = [[] for _ in range(n)]
        density = np.zeros(n)
        self.scale = 0.
        aggregated = {}
        for weight, need, query in o['pairs']:
            key = (need, tuple(sorted(query)))
            aggregated[key] = aggregated.get(key,0)+weight
        for (need, query), weight in aggregated.items():
            j = len(w)
            items = sorted(query, key=lambda i: (group[i],i))
            tests.extend(items)
            w.append(weight)
            K.append(need)
            ptr.append(len(tests))
            self.scale += weight**2*len(items)
            for i in items:
                rows[i].append(j)
                density[i] += weight/max(need,len(items))
        self.scale = max(1.,(.5*self.scale/max(1,n))**.5)
        offsets = np.cumsum([0]+[len(x) for x in rows])
        csr = [j for a in rows for j in a]
        self.params = tuple(np.asarray(x,np.int32) for x in (group,tests,ptr,csr,offsets,w,K,alive,members,pop))
        self.density = density*np.array([v.bit_count() for v in alive])
        self.elite = []
        self.best = -1
        self.rounds = [0,0]
        self.rate = [0.,0.]
        self.answer = self.construct(self.density)

    def done(self):
        return self.best >= self.goal

    def construct(self, key):
        selected = np.zeros(self.n,dtype=np.bool_)
        for g, k in zip(self.groups,self.quota):
            selected[g[np.argsort(-key[g])[:k]]] = True
        return selected

    def start(self, lane):
        rng = self.rng[lane]
        count = self.rounds[lane]
        self.rounds[lane] += 1
        if count == 0:
            return self.answer if lane==0 else self.construct(rng.random(self.n))
        with self.lock:
            parents = [x for _,x in self.elite]
        if not parents or rng.random()<.13:
            return self.construct(self.density*rng.uniform(.4,1.5,size=self.n))
        x = parents[int(len(parents)*rng.random()**2)]
        y = parents[rng.integers(len(parents))] if rng.random() < .75 else x
        a = rng.uniform(.3,.7)
        return self.construct(a*x+(1-a)*y + rng.normal(0,rng.uniform(.23,.58),self.n))

    def record(self, value, selected):
        with self.lock:
            if value>self.best:
                self.best, self.answer = value, selected
            for j,(v,x) in enumerate(self.elite):
                if np.count_nonzero(selected != x)<max(2,self.n//16):
                    if v>=value:
                        return
                    self.elite.pop(j)
                    break
            self.elite.append((value,selected))
            self.elite.sort(key=lambda x:-x[0])
            del self.elite[20:]

    def run(self, lane, end):
        rng = self.rng[lane]
        while monotonic() < end and not self.done():
            x = self.start(lane)
            before = monotonic()
            steps = min(max(80, self.n), max(20, int(self.rate[lane]*.7))) if self.rate[lane] else min(80,self.n+20)
            value, sol = improve(self.params, x, self.goal, steps, lane, self.scale,
                                 int(rng.integers(2**31)))
            self.rate[lane] = steps/max(1.e-6,monotonic()-before)
            self.record(value, sol)

    def solution(self):
        return np.flatnonzero(self.answer).tolist()
