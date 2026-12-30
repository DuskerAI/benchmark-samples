"""Set packing with one-time customer fees."""
import time
from collections import namedtuple
import numpy as np
from numba import njit
from field import Search

Plans = namedtuple('Plans','values fees rows rp cust cp row_index ri cust_index ci')
State = namedtuple('State','chosen owners uses')


@njit
def free(data,state,i):
    for pos in range(data.rp[i],data.rp[i+1]):
        if state.owners[data.rows[pos]] >= 0:
            return False
    return True


@njit
def increment(data,state,i):
    val = data.values[i]
    for pos in range(data.cp[i],data.cp[i+1]):
        c = data.cust[pos]
        if state.uses[c] == 0:
            val -= data.fees[c]
    return val


@njit
def flip(data,state,i):
    # Reversing the change log restores both the packing and fee counts.
    val = data.values[i]
    if state.chosen[i]:
        for pos in range(data.rp[i],data.rp[i+1]):
            state.owners[data.rows[pos]] = -1
        for pos in range(data.cp[i],data.cp[i+1]):
            c = data.cust[pos]
            state.uses[c] -= 1
            if state.uses[c] == 0:
                val -= data.fees[c]
        state.chosen[i] = False
        return -val
    for pos in range(data.rp[i],data.rp[i+1]):
        state.owners[data.rows[pos]] = i
    for pos in range(data.cp[i],data.cp[i+1]):
        c = data.cust[pos]
        if state.uses[c] == 0:
            val -= data.fees[c]
        state.uses[c] += 1
    state.chosen[i] = True
    return val


@njit
def expand(data,state,changes,upto,start,queue,size,marked,turn):
    # Only newly freed records and newly paid customers can create an
    # additional profitable insertion after the old packing was saturated.
    for pos in range(start,upto):
        i = changes[pos]
        if not state.chosen[i]:
            for k in range(data.rp[i],data.rp[i+1]):
                r = data.rows[k]
                if state.owners[r] >= 0:
                    continue
                for z in range(data.ri[r],data.ri[r+1]):
                    j = data.row_index[z]
                    if marked[j] != turn:
                        marked[j] = turn
                        if free(data,state,j):
                            queue[size] = j
                            size += 1
        else:
            for k in range(data.cp[i],data.cp[i+1]):
                c = data.cust[k]
                if state.uses[c] != 1:
                    continue
                for z in range(data.ci[c],data.ci[c+1]):
                    j = data.cust_index[z]
                    if marked[j] != turn:
                        marked[j] = turn
                        if free(data,state,j):
                            queue[size] = j
                            size += 1
    return size


@njit(nogil=True)
def pack_run(data,initial,target,steps,temp,seed,bundle_probability):
    np.random.seed(seed)
    n = len(initial)
    state = State(np.zeros(n,np.bool_),np.full(len(data.ri)-1,-1,np.int32),np.zeros(len(data.fees),np.int32))
    changes = np.empty(3*n+1,np.int32)
    marked = np.zeros(n,np.int32)
    queue = np.empty(n,np.int32)
    used = np.zeros(n,np.int32)
    score = 0
    for i in range(n):
        if initial[i]:
            score += flip(data,state,i)
    order = np.arange(n)
    np.random.shuffle(order)
    for i in order:
        if free(data,state,i) and increment(data,state,i)>0:
            score += flip(data,state,i)
    best = score
    answer = state.chosen.copy()
    turbulence = .1+.65*np.random.random()
    heat = temp
    rate = .035**(1./steps)
    for turn in range(1,steps+1):
        if best >= target:
            break
        heat *= rate
        m = 0
        delta = 0
        i = np.random.randint(n)
        u = np.random.random()
        if u < .10 and data.cp[i+1] > data.cp[i]:
            # Try closing a fee entirely or replacing part of a customer bundle.
            c = data.cust[np.random.randint(data.cp[i],data.cp[i+1])]
            if state.uses[c] > 0 and state.uses[c] <= 12:
                for z in range(data.ci[c],data.ci[c+1]):
                    j = data.cust_index[z]
                    if state.chosen[j]:
                        changes[m] = j
                        m += 1
                        delta += flip(data,state,j)
        if m == 0:
            if state.chosen[i]:
                changes[0] = i
                m = 1
                delta += flip(data,state,i)
            else:
                # Choose a promising forced insertion from a random sample.
                if u > .33:
                    high = -1e20
                    for z in range(np.random.randint(2,11)):
                        j = np.random.randint(n)
                        if state.chosen[j]:
                            continue
                        rank = float(increment(data,state,j))
                        stamp = 12*turn+z+1
                        for t in range(data.rp[j],data.rp[j+1]):
                            b = state.owners[data.rows[t]]
                            if b != -1 and used[b] != stamp:
                                used[b] = stamp
                                rank -= data.values[b]*(.18+np.random.random()*.5)
                        if rank > high:
                            i,high = j,rank
                for z in range(data.rp[i],data.rp[i+1]):
                    j = state.owners[data.rows[z]]
                    if j != -1:
                        changes[m] = j
                        m += 1
                        delta += flip(data,state,j)
                if np.random.random() < .92:
                    changes[m] = i
                    m += 1
                    delta += flip(data,state,i)
                    # A simultaneous second insertion can amortize a fee
                    # neither plan could afford alone.
                    if u < bundle_probability and data.cp[i+1] > data.cp[i]:
                        c = data.cust[np.random.randint(data.cp[i],data.cp[i+1])]
                        high = -1e20
                        partner = -1
                        for _ in range(6):
                            j = data.cust_index[np.random.randint(data.ci[c],data.ci[c+1])]
                            if state.chosen[j]:
                                continue
                            merit = float(increment(data,state,j))
                            for pos in range(data.rp[j],data.rp[j+1]):
                                who = state.owners[data.rows[pos]]
                                if who == i:
                                    merit = -1e25
                                    break
                                if who != -1:
                                    merit -= (.1+.4*np.random.random())*data.values[who]
                            if merit > high:
                                high,partner = merit,j
                        if partner != -1:
                            for pos in range(data.rp[partner],data.rp[partner+1]):
                                j = state.owners[data.rows[pos]]
                                if j != -1:
                                    changes[m] = j
                                    m += 1
                                    delta += flip(data,state,j)
                            changes[m] = partner
                            m += 1
                            delta += flip(data,state,partner)
        if m == 0:
            continue
        size = expand(data,state,changes,m,0,queue,0,marked,turn)
        factor = np.random.random()
        # Restore a maximal profitable packing, re-evaluating the one-time
        # fees after every accepted insertion into the open records.
        while size:
            high = 0.
            pick = -1
            for q in range(size):
                j = queue[q]
                if not free(data,state,j):
                    continue
                val = increment(data,state,j)
                if val > 0:
                    rank = val * (1.+turbulence*np.random.random()) / (1.+factor*(data.rp[j+1]-data.rp[j]-1))
                    if rank > high:
                        pick,high = j,rank
            if pick == -1:
                break
            changes[m] = pick
            m += 1
            delta += flip(data,state,pick)
            size = expand(data,state,changes,m,m-1,queue,size,marked,turn)
        if delta >= 0 or np.random.random() < np.exp(delta/max(.001,heat)):
            score += delta
            if score > best:
                best = score
                answer[:] = state.chosen
        else:
            for z in range(m-1,-1,-1):
                flip(data,state,changes[z])
    return best,answer


def flatten(lists):
    items = np.array([x for a in lists for x in a],dtype=np.int32)
    offsets = np.zeros(len(lists)+1,dtype=np.int32)
    offsets[1:] = np.cumsum([len(a) for a in lists])
    return items,offsets


class Docket(Search):
    def __init__(self,order,idx):
        super().__init__(order,idx)
        self.plans = plans = order['plans']
        self.n = n = len(plans)
        self.fees = order['fees']
        # Compress unused record indices.
        ids = {x:i for i,x in enumerate(sorted(set(r for v,rs,c in plans for r in rs)))}
        rows = [[ids[r] for r in rs] for v,rs,cs in plans]
        customers = [cs for v,rs,cs in plans]
        self.byrow = [[] for _ in ids]
        self.bycustomer = [[] for _ in self.fees]
        for i in range(n):
            for r in rows[i]:
                self.byrow[r].append(i)
            for c in customers[i]:
                self.bycustomer[c].append(i)
        self.rows,self.customers = rows,customers
        values = np.array([v for v,rs,cs in plans],dtype=np.int64)
        self.data = Plans(values,np.array(self.fees,dtype=np.int64),*flatten(rows),*flatten(customers),
                          *flatten(self.byrow),*flatten(self.bycustomer))
        self.indices = np.flatnonzero
        self.report(0,np.zeros(n,bool))
        if not n:
            return
        self.unit = float(np.median(values))
        self.standalone = np.array([sum(self.fees[c] for c in cs) for cs in customers])
        self.lengths = np.array(list(map(len,rows)))
        self.shared = np.array([sum(self.fees[c]/len(self.bycustomer[c]) for c in cs) for cs in customers])
        self.cp = None
        links = sum(len(a)**2 for a in self.byrow+self.bycustomer)
        self.steps = int(max(1500,min(320000, 11000000*n/max(1,links))))

    def score(self,sol):
        customers = set()
        used = set()
        score = 0
        for j in np.flatnonzero(sol):
            value,rows,cs = self.plans[j]
            if not used.isdisjoint(rows):
                raise ValueError('record overlap')
            score += value
            used.update(rows)
            customers.update(cs)
        return score - sum(self.fees[c] for c in customers)

    def start(self,worker,t):
        rng = self.seeds[worker]
        pool = self.elites()
        fresh = t < 2 or rng.random()<.15
        rank = self.data.values-(rng.uniform(.08,.8)*self.standalone if t%5 else self.shared)
        rank = rank * rng.uniform(.6,1.4,self.n) / self.lengths**rng.uniform(.25,1.2)
        if not fresh:
            x = pool[int(rng.random()**3*len(pool))][1]
            y = pool[rng.integers(len(pool))][1]
            rank += 2*self.unit*(x*rng.uniform(.6,1.4,self.n)+y*rng.random(self.n))
        sel = np.zeros(self.n,bool)
        occupied = set()
        for i in np.argsort(-rank):
            if rank[i] <= 0:
                break
            if occupied.isdisjoint(self.rows[i]):
                sel[i] = True
                occupied.update(self.rows[i])
        return sel

    def search(self,worker,end):
        rng = self.seeds[worker]
        while not self.done and time.monotonic()<end:
            t = self.rounds[worker]
            self.rounds[worker] += 1
            if worker and (self.n <= 260 or t%4 in (1,2)):
                self.repair(rng,t,end)
                continue
            steps = min(15000,self.steps) if not t else self.steps
            if t > 1 and (worker or t%3 == 2):
                pool = self.elites()
                initial = pool[0 if t%2 else int(rng.random()**3*len(pool))][1]
                heat = self.unit*rng.uniform(.024,.124)
            else:
                initial = self.start(worker,t)
                heat = self.unit*rng.uniform(.10,.28)
            chance = .31 if worker or t%3 == 2 else 0.
            value,sol = pack_run(self.data,initial,self.target,steps,heat,int(rng.integers(1<<30)),chance)
            if value >= self.target:
                value = self.score(sol)
            self.report(value,sol)

    def repair(self,rng,t,end):
        # Reoptimize an interacting subset exactly or until the solver slice
        # expires, locking in all unaffected plans and prepaid notifications.
        if self.cp is None:
            from ortools.sat.python import cp_model
            self.cp = cp_model
        cp = self.cp
        base = self.elites()[0][1]
        chosen = set(np.flatnonzero(base).tolist())
        fixed = set()
        n = self.n
        if n > 260 and len(chosen) > 15:
            removed = set()
            seed = int(rng.integers(n))
            queue = [seed]
            amount = int(min(len(chosen)*rng.uniform(.1,.5),rng.integers(18,70)))
            if t%4 == 0:
                pool = self.elites()
                other = pool[rng.integers(len(pool))][1]
                removed = set(i for i in chosen if not other[i])
            attempts = 0
            while len(removed)<amount:
                attempts += 1
                if attempts > 3*amount+10:
                    removed.update(rng.choice(sorted(chosen-removed),amount-len(removed),replace=False).tolist())
                    break
                if not queue:
                    queue.append(int(rng.integers(n)))
                i = queue[int(rng.integers(len(queue)))]
                if i in chosen:
                    removed.add(i)
                for r in self.rows[i]:
                    for x in self.byrow[r]:
                        if x in chosen and x not in removed:
                            removed.add(x)
                        if rng.random()<.16:
                            queue.append(x)
                for c in self.customers[i]:
                    if rng.random()<.48:
                        queue.extend(self.bycustomer[c])
                if rng.random()<.2 or len(queue)>n:
                    queue = [int(rng.integers(n))]
                if time.monotonic()>end:
                    return
            fixed = chosen-removed
        blocked = set()
        paid = set()
        for i in fixed:
            paid.update(self.customers[i])
            for r in self.rows[i]:
                blocked.update(self.byrow[r])
        candidates = set(range(n))-blocked
        if len(candidates)>650:
            keep = chosen-fixed
            pool = self.elites()
            for _,x in pool[1:4]:
                keep.update(candidates.intersection(np.flatnonzero(x)))
            others = sorted(candidates-keep)
            candidates = keep | set(rng.choice(others,min(300,len(others)),replace=False).tolist())
        model = cp.CpModel()
        var = {i:model.new_bool_var('') for i in candidates}
        objective = []
        touch = {}
        customers = {}
        for i,x in var.items():
            objective.append(self.plans[i][0]*x)
            model.add_hint(x,int(base[i]))
            for r in self.rows[i]:
                touch.setdefault(r,[]).append(x)
            for c in self.customers[i]:
                if c not in paid and self.fees[c]:
                    customers.setdefault(c,[]).append(i)
        for options in touch.values():
            if len(options)>1:
                model.add_at_most_one(options)
        for c,opts in customers.items():
            if len(opts) == 1:
                objective.append(-self.fees[c]*var[opts[0]])
            else:
                paid_var = model.new_bool_var('')
                objective.append(-self.fees[c]*paid_var)
                for i in opts:
                    model.add_implication(var[i],paid_var)
                model.add_hint(paid_var,int(any(base[i] for i in opts)))
        model.maximize(sum(objective))
        solver = cp.CpSolver()
        solver.parameters.num_workers = 1
        solver.parameters.random_seed = int(rng.integers(1<<30))
        solver.parameters.max_time_in_seconds = max(.003,min(end-time.monotonic(),1.8 if n<=260 else .32))
        if self.done or time.monotonic()>=end:
            return
        status = solver.solve(model)
        if status in (cp.FEASIBLE,cp.OPTIMAL):
            sol = np.zeros(n,bool)
            if fixed:
                sol[list(fixed)] = True
            for i,x in var.items():
                sol[i] = solver.value(x)
            self.report(self.score(sol),sol)
