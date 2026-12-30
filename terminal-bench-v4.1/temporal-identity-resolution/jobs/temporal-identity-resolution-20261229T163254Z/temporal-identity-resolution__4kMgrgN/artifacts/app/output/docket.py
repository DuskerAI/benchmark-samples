"""Fixed-charge packing with conflict exchanges and exact subproblems."""
from time import monotonic
import threading
from collections import defaultdict
import numpy as np
from numba import njit
from ortools.sat.python import cp_model


@njit
def evaluate(i, params, state, step):
    w, fee, rows, rp, clients, cp, ri, ro, ci, co, price = params
    selected, owner, cover, ban, gain, shadow, expiry, tmp, seen = state
    until = ban[i]
    if selected[i]:
        v = -w[i]
        for k in range(cp[i],cp[i+1]):
            c = clients[k]
            if cover[c] == 1:
                v += fee[c]
        gain[i] = v
        shadow[i] = price[i]
        expiry[i] = until
        return
    # Replacing all blockers at once can clear a fee even when none of
    # those plans was the sole user of the customer originally.
    v = w[i]
    q = -price[i]
    count = 0
    for k in range(rp[i],rp[i+1]):
        b = owner[rows[k]]
        if b != -1 and not seen[b]:
            tmp[count] = b
            count += 1
            seen[b] = True
            until = max(until, ban[b])
            v -= w[b]
            q += price[b]
            for z in range(cp[b],cp[b+1]):
                c = clients[z]
                cover[c] -= 1
                if not cover[c]:
                    v += fee[c]
    for k in range(cp[i], cp[i+1]):
        c = clients[k]
        if not cover[c]:
            v -= fee[c]
    for k in range(count):
        b = tmp[k]
        seen[b] = False
        for z in range(cp[b],cp[b+1]):
            cover[clients[z]] += 1
    gain[i] = v
    shadow[i] = q
    expiry[i] = until


@njit(inline='always')
def mark_rows(i, rows, rp, ri, ro, dirty, stamp, step, count):
    for j in range(rp[i], rp[i+1]):
        row = rows[j]
        for z in range(ro[row],ro[row+1]):
            p = ri[z]
            if stamp[p] != step:
                stamp[p] = step
                dirty[count] = p
                count += 1
    return count


@njit
def apply_move(i, params, state, marks, step, tenure, maxrows):
    w, fee, rows, rp, clients, cp, ri, ro, ci, co, price = params
    selected, owner, cover, ban, gain, shadow, expiry, tmp, seen = state
    stamp, dirty, changed, changed_clients = marks
    insert = not selected[i]
    nc = 0
    for k in range(rp[i],rp[i+1]):
        b = owner[rows[k]]
        if b != -1:
            changed[nc] = b
            nc += 1
            ban[b] = step + np.random.randint(1,tenure+2)
            selected[b] = False
            for z in range(rp[b],rp[b+1]):
                owner[rows[z]] = -1
            for z in range(cp[b],cp[b+1]):
                cover[clients[z]] -= 1
    if insert:
        changed[nc] = i
        nc += 1
        selected[i] = True
        ban[i] = step+1+np.random.randint(1,tenure+1)
        for k in range(rp[i],rp[i+1]):
            owner[rows[k]] = i
        for k in range(cp[i],cp[i+1]):
            cover[clients[k]] += 1
    count = 0
    for j in range(nc):
        b = changed[j]
        count = mark_rows(b, rows,rp,ri,ro,dirty,stamp,step,count)
        for k in range(cp[b],cp[b+1]):
            c = clients[k]
            if cover[c] > maxrows+1 or changed_clients[c] == step:
                continue
            changed_clients[c] = step
            for z in range(co[c],co[c+1]):
                p = ci[z]
                if stamp[p] != step:
                    stamp[p] = step
                    dirty[count] = p
                    count += 1
                if selected[p]:
                    count = mark_rows(p,rows,rp,ri,ro,dirty,stamp,step,count)
    for j in range(count):
        evaluate(dirty[j], params, state, step)


@njit(nogil=True)
def improve(params, initial, goal, iterations, mode, seed):
    np.random.seed(seed)
    w, fee, rows, rp, clients, cp, ri, ro, ci, co, price = params
    n = w.size
    chosen = initial.copy()
    owner = np.full(ro.size-1, -1, np.int32)
    cover = np.zeros(fee.size,np.int32)
    ban = np.zeros(n,np.int32)
    gain = np.empty(n,np.int64)
    shadow = np.empty(n,np.float64)
    expiry = np.empty(n,np.int32)
    tmp = np.empty(n,np.int32)
    seen = np.zeros(n,np.bool_)
    state = chosen,owner,cover,ban,gain,shadow,expiry,tmp,seen
    marks = (np.zeros(n,np.int32), np.empty(n,np.int32),
             np.empty(n+1,np.int32), np.zeros(fee.size,np.int32))
    value = 0
    maxrows = 0
    for i in range(n):
        maxrows = max(maxrows, rp[i+1]-rp[i])
        if not chosen[i]:
            continue
        value += w[i]
        for k in range(rp[i],rp[i+1]):
            owner[rows[k]] = i
        for k in range(cp[i],cp[i+1]):
            c = clients[k]
            if not cover[c]:
                value -= fee[c]
            cover[c] += 1
    winner = chosen.copy()
    best = value
    for i in range(n):
        evaluate(i,params,state,0)
    stale = 0
    length = max(3,int(owner.size**.5))
    alpha = 0.
    tenure = 1
    for step in range(1,iterations+1):
        if step % 27 == 1:
            tenure = max(2, int(length*(.18+np.random.random()*(1.4 if mode==0 else .8))))
            alpha = np.random.random() * (.34 if mode==0 else .70)
        k = -1
        high = -1.e50
        for i in range(n):
            delta = gain[i]
            if chosen[i] and delta <= 0:
                continue
            if expiry[i] >= step and delta+value <= best:
                continue
            q = delta + shadow[i]*alpha
            if delta > 0:
                q += 1000000.
                if delta+value >= goal:
                    q += 1000000.
            if q > high:
                k, high = i, q
        if k < 0:
            if stale > max(30,4*length):
                break
            stale += 1
            continue
        value += gain[k]
        apply_move(k,params,state,marks,step,tenure,maxrows)
        if value > best:
            winner[:] = chosen
            best = value
            stale = 0
            if best >= goal:
                break
        else:
            stale += 1
            if stale > 100 + max(30, length*length//2):
                break
    return best, winner


def graph(items, n):
    inverse = [[] for _ in range(n)]
    for i, group in enumerate(items):
        for r in group:
            inverse[r].append(i)
    def pack(x):
        return (np.array([i for l in x for i in l],np.int32),
                np.cumsum([0]+list(map(len,x)),dtype=np.int32))
    return pack(items), pack(inverse), inverse


class Docket:
    def __init__(self, order, seed):
        self.goal = order['target']
        self.n = n = len(order['plans'])
        self.gross = np.asarray([p[0] for p in order['plans']],np.int64)
        self.fees = np.asarray(order['fees'],np.int64)
        self.rows = [p[1] for p in order['plans']]
        self.customers = [[c for c in p[2] if self.fees[c]] for p in order['plans']]
        self.records = order['records']
        (rs,rp), (ri,ro), self.rowusers = graph(self.rows,self.records)
        (cs,cp), (ci,co), self.users = graph(self.customers,len(self.fees))
        cost = np.zeros(self.records)
        for i,rows in enumerate(self.rows):
            for r in rows:
                cost[r] = max(cost[r],self.gross[i]/len(rows))
        price = np.array([sum(cost[r] for r in rows) for rows in self.rows],np.float64)
        self.params = (self.gross,self.fees,rs,rp,cs,cp,ri,ro,ci,co,price)
        self.lock = threading.Lock()
        self.rng = [np.random.default_rng(seed+k) for k in range(2)]
        self.best = 0
        self.answer = np.zeros(n,np.bool_)
        self.elite = []
        self.rounds = [0,0]
        self.rate = [0.,0.]

    def done(self):
        return self.best >= self.goal

    def record(self, value, selected):
        with self.lock:
            if value > self.best:
                self.best, self.answer = int(value), selected
            for j,(v,x) in enumerate(self.elite):
                if np.count_nonzero(selected != x)<max(2,self.records//35):
                    if v>=value:
                        return
                    self.elite.pop(j)
                    break
            self.elite.append((value,selected))
            self.elite.sort(key=lambda x:-x[0])
            del self.elite[18:]

    def score(self,x):
        used = set()
        for i in np.flatnonzero(x):
            used.update(self.customers[i])
        return int(self.gross[x].sum() - sum(self.fees[c] for c in used))

    def start(self,lane):
        rng = self.rng[lane]
        with self.lock:
            parents = [x for _,x in self.elite]
        if not parents or rng.random()<.09:
            return np.zeros(self.n,np.bool_)
        x = parents[int(len(parents)*rng.random()**3)]
        if len(parents)>1 and rng.random()<.6:
            y = parents[rng.integers(len(parents))]
            occupied = set()
            child = np.zeros(self.n,np.bool_)
            for j in rng.permutation(np.flatnonzero(x|y)):
                if not occupied.intersection(self.rows[j]):
                    occupied.update(self.rows[j])
                    child[j] = True
            x = child
        return x & (rng.random(self.n)>rng.uniform(0.,.42))

    def neighborhood(self,rng):
        with self.lock:
            parents = [x for _,x in self.elite]
            current = self.answer
        if not parents or self.n < 350:
            return current, list(range(self.n))
        selected = np.flatnonzero(current)
        if len(selected)==0:
            return current, list(range(self.n))
        union = current.copy()
        if len(parents)>1:
            for k in rng.choice(len(parents),size=min(len(parents),rng.integers(2,7)),replace=False):
                union |= parents[k]
        if len(parents)>1 and rng.random()<.27:
            return current,list(np.flatnonzero(union))
        # Fix the packing outside a connected local neighborhood, then make
        # every plan compatible with the fixed part available for repair.
        goal = int(rng.integers(20,65))
        remove = set()
        pool = set()
        owner = {}
        for i in selected:
            for r in self.rows[i]:
                owner[r] = i
        def grow(i):
            if i not in remove:
                remove.add(i)
                for c in self.customers[i]:
                    if len(self.users[c]) < 120:
                        pool.update(self.users[c])
                for r in self.rows[i]:
                    pool.update(self.rowusers[r])
        grow(int(rng.choice(selected)))
        while len(remove) < min(goal, len(selected)):
            if not pool:
                break
            candidates = list(pool)
            rng.shuffle(candidates)
            for t in candidates:
                pool.discard(t)
                for r in self.rows[t]:
                    if r in owner:
                        grow(owner[r])
                if len(remove)>=goal:
                    break
        blocked = {r for i in selected if i not in remove for r in self.rows[i]}
        free = [j for j in range(self.n) if not blocked.intersection(self.rows[j])]
        if len(free)>450:
            essential = [j for j in free if union[j]]
            available = [j for j in free if not union[j]]
            free = essential+list(rng.choice(available,min(len(available),max(50,450-len(essential))),replace=False))
        return current,free

    def optimize_subset(self,end):
        rng = self.rng[1]
        current,free = self.neighborhood(rng)
        if not free:
            return
        fixed = current.copy()
        fixed[free] = False
        covered = {c for i in np.flatnonzero(fixed) for c in self.customers[i]}
        m = cp_model.CpModel()
        rows = defaultdict(list)
        customers = {}
        variables = []
        for i in free:
            x = m.new_bool_var('')
            variables.append(x)
            if self.best:
                m.add_hint(x,int(current[i]))
            for r in self.rows[i]:
                rows[r].append(x)
            for c in self.customers[i]:
                if c in covered:
                    continue
                if c not in customers:
                    customers[c] = m.new_bool_var('')
                m.add_implication(x,customers[c])
        for group in rows.values():
            if len(group)>1:
                m.add_at_most_one(group)
        objective = cp_model.LinearExpr.weighted_sum(variables+list(customers.values()),
                     [int(self.gross[j]) for j in free]+[-int(self.fees[c]) for c in customers])
        m.maximize(objective)
        s = cp_model.CpSolver()
        s.parameters.num_workers = 1
        s.parameters.random_seed = int(rng.integers(1,2**30))
        s.parameters.linearization_level = int(rng.choice([0,2,2]))
        budget = min(end-monotonic(),.38 if self.n>=350 and self.best else 1.4)
        if budget<=0:
            return
        s.parameters.max_time_in_seconds = budget
        status = s.solve(m)
        if status in (cp_model.OPTIMAL,cp_model.FEASIBLE):
            for i,x in zip(free,variables):
                if s.value(x):
                    fixed[i] = True
            self.record(self.score(fixed),fixed)

    def run(self,lane,end):
        rng = self.rng[lane]
        while monotonic()<end and not self.done():
            count = self.rounds[lane]
            self.rounds[lane] += 1
            if lane and (self.n<600 or count%3!=2):
                self.optimize_subset(end)
                continue
            init = self.start(lane)
            steps = min(max(600, self.records*3),max(250,int(.7*self.rate[lane]))) if self.rate[lane] else 500
            before = monotonic()
            value, sol = improve(self.params, init, self.goal, steps, lane, int(rng.integers(2**31)))
            self.rate[lane] = steps/max(1.e-6,monotonic()-before)
            self.record(value, sol)

    def solution(self):
        return np.flatnonzero(self.answer).tolist()
