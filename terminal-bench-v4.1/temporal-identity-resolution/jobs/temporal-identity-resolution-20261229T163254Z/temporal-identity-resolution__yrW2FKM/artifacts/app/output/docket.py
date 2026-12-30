"""Fixed-charge set packing. Combine legal ejection moves with subproblem solves."""
import random
import time
import threading
import numpy as np
from numba import njit


def arrays(lists):
    return (np.cumsum([0]+[len(row) for row in lists]),
            np.array([i for row in lists for i in row],np.int32))


@njit(inline='always')
def insert(i, owner, used, active, data):
    gross,fees,ptr,items,cp,cust = data
    change = gross[i]
    for a in range(ptr[i],ptr[i+1]):
        owner[items[a]] = i
    for a in range(cp[i],cp[i+1]):
        c = cust[a]
        if used[c]==0:
            change -= fees[c]
        used[c] += 1
    active[i] = 1
    return change


@njit(inline='always')
def remove(i, owner, used, active, data):
    gross,fees,ptr,items,cp,cust = data
    change = -gross[i]
    for a in range(ptr[i],ptr[i+1]):
        owner[items[a]] = -1
    for a in range(cp[i],cp[i+1]):
        c = cust[a]
        used[c] -= 1
        if used[c]==0:
            change += fees[c]
    active[i] = 0
    return change


@njit(nogil=True)
def improve(data,records,start,target,steps,seed,style,tenure,prices):
    gross,fees,ptr,items,cp,cust = data
    np.random.seed(seed)
    n = len(gross)
    active = np.zeros(n,np.uint8)
    used = np.zeros(len(fees),np.int32)
    owner = np.full(records,-1,np.int32)
    value = 0
    tabu = np.zeros(n,np.int32)
    for i in start:
        value += insert(i,owner,used,active,data)
    best = value
    saved = active.copy()
    conflicts = np.empty(n,np.int32)
    seen = np.full(n,-1,np.int32)
    last = 0
    noise = np.random.random()*.24 if style else 0.
    level = 0.
    discount = 0.
    refill = 0.
    for step in range(1,steps+1):
        if best>=target:
            break
        best_move = -1.e50
        move = -1
        idle = step-last
        if step%17==1:
            level = np.random.random()*noise if idle>4 else 0.
            discount = 0.
            if style==2 and idle>10:
                discount = np.random.random()*.5
            if style>=3:
                refill = .3+.55*np.random.random()
        if step%100==0:
            seen[:] = -1
        tag = (step%100)*n
        for i in range(n):
            if active[i]:
                if tabu[i]>step:
                    continue
                gain = -gross[i]
                for a in range(cp[i],cp[i+1]):
                    c = cust[a]
                    if used[c]==1:
                        gain += fees[c]
                if gain>0 and gain>best_move:
                    best_move = gain
                    move = i
                continue
            if tabu[i]>step:
                continue
            # Evaluate inserting i and ejecting all plans that overlap
            # it. Temporarily debit their customer multiplicities so that
            # joint fee refunds and re-uses are exact.
            num = 0
            blocked = False
            for a in range(ptr[i],ptr[i+1]):
                j = owner[items[a]]
                if j>=0 and seen[j]!=tag+i:
                    if tabu[j]>step:
                        blocked = True
                        break
                    seen[j] = tag+i
                    conflicts[num] = j
                    num += 1
            if blocked or (num>2 and idle<25):
                continue
            gain = gross[i]
            freed = -prices[i]
            refunded = 0
            for jpos in range(num):
                j = conflicts[jpos]
                gain -= gross[j]
                freed += prices[j]
                for b in range(cp[j],cp[j+1]):
                    c = cust[b]
                    used[c] -= 1
                    if used[c]==0:
                        refunded += fees[c]
            setup = 0
            for b in range(cp[i],cp[i+1]):
                c = cust[b]
                if used[c]==0:
                    setup += fees[c]
            for jpos in range(num):
                j = conflicts[jpos]
                for b in range(cp[j],cp[j+1]):
                    used[cust[b]] += 1
            gain += refunded-setup
            merit = gain+discount*(setup-refunded)+freed*refill
            if gain>0 and style==1:
                merit /= .75+.25*(ptr[i+1]-ptr[i])
            if gain<=0 and level:
                merit += level*gross[i]*(np.random.random()-.5)
            if gain>0 and gain+value>best:
                merit += 1.e8
            if merit>best_move:
                best_move = merit
                move = i
        if move<0:
            tabu[:] = 0
            continue
        if active[move]:
            value += remove(move,owner,used,active,data)
            tabu[move] = step+2+np.random.randint(tenure)
        else:
            for a in range(ptr[move],ptr[move+1]):
                j = owner[items[a]]
                if j>=0:
                    value += remove(j,owner,used,active,data)
                    tabu[j] = step+2+np.random.randint(tenure*2)
            value += insert(move,owner,used,active,data)
            tabu[move] = step+2+np.random.randint(tenure)
        if value>best:
            best = value
            saved[:] = active
            last = step
        if step-last>max(120,tenure*18):
            break
    return best,np.flatnonzero(saved)



def closure(plans,fees):
    """Largest benefit when record conflicts are relaxed, via a minimum cut.

    A source-side plan requires its customer vertices to be on the same
    side of the cut. If C is the resulting optimal bundle, restricting any
    feasible set S to S intersect C cannot make it worse: benefit is
    supermodular and benefit(S union C) is at most benefit(C).
    """
    from ortools.graph.python.max_flow import SimpleMaxFlow
    n = len(plans)
    graph = SimpleMaxFlow()
    source = n+len(fees)
    sink = source+1
    bound = sum(p[0] for p in plans)+1
    graph.add_arc_with_capacity(source,sink,0)
    for i,(gross,_,customers) in enumerate(plans):
        graph.add_arc_with_capacity(source,i,gross)
        for c in customers:
            if fees[c]:
                graph.add_arc_with_capacity(i,n+c,bound)
    for c,fee in enumerate(fees):
        if fee:
            graph.add_arc_with_capacity(n+c,sink,fee)
    if graph.solve(source,sink)!=graph.OPTIMAL:
        return list(range(n))
    return sorted(i for i in graph.get_source_side_min_cut() if i<n)


def record_prices(data,records,bound):
    """Estimate how much an ejected record can earn when reused.

    Relax disjointness with prices on the records. Each relaxed bundle is
    a maximum closure. Increase prices on overused records and lower them
    on unused records. This only orders moves. Candidate values remain exact.
    """
    from ortools.graph.python.max_flow import SimpleMaxFlow
    gross,fees,rp,rows,cp,cust = data
    n = len(gross)
    source,sink = n+len(fees),n+len(fees)+1
    graph = SimpleMaxFlow()
    plans = np.arange(n,dtype=np.int32)
    arcs = graph.add_arcs_with_capacity(np.full(n,source,np.int32),plans,gross)
    graph.add_arcs_with_capacity(np.repeat(plans,np.diff(cp)),cust+n,
                                 np.full(len(cust),int(gross.sum())+1,np.int64))
    graph.add_arcs_with_capacity(np.arange(n,source,dtype=np.int32),
                                 np.full(len(fees),sink,np.int32),fees)
    graph.add_arc_with_capacity(source,sink,0)
    row_plan = np.repeat(plans,np.diff(rp))
    p = np.zeros(records)
    estimate = p.copy()
    best = 1.e100
    for step in range(32):
        reduced = np.maximum(0,gross-np.add.reduceat(p[rows],rp[:-1])).astype(np.int64)
        graph.set_arcs_capacity(arcs,reduced)
        if graph.solve(source,sink)!=graph.OPTIMAL:
            break
        upper = reduced.sum()-graph.optimal_flow()+p.sum()
        cut = graph.get_source_side_min_cut()
        chosen = np.zeros(n,np.int32)
        chosen[[i for i in cut if i<n]] = 1
        counts = np.bincount(rows,chosen[row_plan],minlength=records)
        change = counts-1
        change[(change<0)&(p==0)] = 0
        if upper<best:
            best = upper
            estimate = .65*p+.35*estimate
        norm = change@change
        if norm==0 or upper<=bound:
            break
        p = np.maximum(0,p+change*(.85-.018*step)*(upper-bound)/norm)
    return np.add.reduceat(estimate[rows],rp[:-1])


class Docket:
    def __init__(self,order,seed):
        self.order = order
        self.target = order['target']
        self.fees = order['fees']
        # Only records which actually occur can constrain a bundle.
        numbers = {}
        self.original = closure(order['plans'],self.fees)
        self.plans = [(g,[numbers.setdefault(r,len(numbers)) for r in rows],customers)
                      for i in self.original for g,rows,customers in [order['plans'][i]]]
        self.n = len(self.plans)
        self.records = len(numbers)
        rp,items = arrays([p[1] for p in self.plans])
        cp,cust = arrays([p[2] for p in self.plans])
        self.data = (np.array([p[0] for p in self.plans],np.int64),
                     np.array(self.fees,np.int64),rp,items,cp,cust)
        self.customers = [[] for _ in self.fees]
        self.rowusers = [[] for _ in range(self.records)]
        for i,(_,rs,cs) in enumerate(self.plans):
            for r in rs:
                self.rowusers[r].append(i)
            for c in cs:
                self.customers[c].append(i)
        self.rng = [random.Random(seed+2357*i) for i in range(2)]
        self.lock = threading.Lock()
        self.done = self.target<=0
        self.arch = [(0,[])]
        self.tries = 0
        self.cp_runs = 0
        self.volume = len(items)+len(cust)
        self.prices = np.zeros(self.n)
        if all(len(alternatives)<=1 for alternatives in self.rowusers):
            self.update(list(range(self.n)))

    def update(self,selection):
        active = set()
        value = 0
        for i in selection:
            g,rs,cs = self.plans[i]
            active.update(cs)
            value += g
        value -= sum(self.fees[k] for k in active)
        with self.lock:
            if all(value!=x for x,_ in self.arch):
                self.arch.append((value,selection))
                self.arch.sort(key=lambda t:-t[0])
                del self.arch[14:]
            if value>=self.target:
                self.done = True

    def search(self,side,deadline):
        rng = self.rng[side]
        if (self.n<=550 and self.cp_runs==0) or (self.n<=140 and side==1):
            self.cp_runs += 1
            self.exact([],self.arch[0][1],deadline,rng)
        while time.monotonic()<deadline and not self.done:
            with self.lock:
                trial = self.tries
                self.tries += 1
                pool = self.arch.copy()
            base = pool[0][1] if rng.random()<.56 else rng.choice(pool)[1]
            size = len(base)
            if trial==2 and self.volume<150000:
                self.prices = record_prices(self.data,self.records,pool[0][0])
            if trial>2 and not size and trial%5==0 and time.monotonic()+.1<deadline:
                self.exact([],base,min(deadline,time.monotonic()+.75),rng)
                continue
            if trial>2 and size and (side or trial%4==3) and time.monotonic()+.09<deadline:
                self.neighborhood(rng,base,deadline)
                continue
            if trial:
                drop = rng.uniform(0.01,.27)
                start = [j for j in base if rng.random()>drop]
            else:
                start = []
            steps = min(max(400,min(4000,self.records*2)), max(5,40000000//self.volume))
            if time.monotonic()+.35>deadline:
                steps = min(steps,320)
            tenure = max(3,int(rng.uniform(.04,.24)*max(25,size)))
            score,active = improve(self.data,self.records,np.asarray(start,np.int64),
                                   self.target,steps,rng.randrange(2**31),trial%5,tenure,self.prices)
            self.update(active.tolist())

    def answer(self):
        return sorted(self.original[i] for i in self.arch[0][1])

    def exact(self,keep,incumbent,deadline,rng,candidates=None):
        from ortools.sat.python import cp_model
        if self.done:
            return
        fixed = set()
        customers = set()
        overhead = 0
        for i in keep:
            w,r,c = self.plans[i]
            fixed.update(r)
            customers.update(c)
            overhead += w
        overhead -= sum(self.fees[c] for c in customers)
        mod = cp_model.CpModel()
        free = {}
        byrow = {}
        paid = {}
        obj = []
        coef = []
        chosen = set(incumbent)
        installed = {c for i in chosen for c in self.plans[i][2]}
        for i in candidates if candidates is not None else range(self.n):
            g,rs,cs = self.plans[i]
            if not fixed.isdisjoint(rs):
                continue
            x = free[i] = mod.new_bool_var('')
            mod.add_hint(x,int(i in chosen))
            obj.append(x)
            coef.append(g)
            for r in rs:
                byrow.setdefault(r,[]).append(x)
            for c in cs:
                if c not in customers and self.fees[c]:
                    if c not in paid:
                        y = paid[c] = mod.new_bool_var('')
                        obj.append(y)
                        coef.append(-self.fees[c])
                        mod.add_hint(y,int(c in installed))
                    mod.add_implication(x,paid[c])
        for vars in byrow.values():
            if len(vars)>1:
                mod.add_at_most_one(vars)
        if not free or time.monotonic()>=deadline:
            return
        mod.maximize(cp_model.LinearExpr.weighted_sum(obj,coef))
        solver = cp_model.CpSolver()
        solver.parameters.num_workers = 1
        solver.parameters.max_time_in_seconds = max(.005,deadline-time.monotonic())
        solver.parameters.random_seed = rng.randrange(2**30)
        solver.parameters.linearization_level = 2
        solver.parameters.symmetry_level = 0
        if self.cp_runs>1:
            solver.parameters.cp_model_presolve = rng.random()<.7
        else:
            self.cp_runs += 1
        stop = self.target-overhead
        outer = self
        class Stop(cp_model.CpSolverSolutionCallback):
            def on_solution_callback(self):
                if self.objective_value>=stop or outer.done:
                    self.stop_search()
        status = solver.solve(mod,Stop())
        if status in (cp_model.OPTIMAL,cp_model.FEASIBLE):
            self.update(keep+[i for i,v in free.items() if solver.value(v)])

    def neighborhood(self,rng,base,deadline):
        # Keep most incumbent plans fixed. Grow the part to reconsider
        # through common customers, record conflicts, or a second incumbent.
        owner = {r:i for i in base for r in self.plans[i][1]}
        locked = set(base)
        release = set()
        goal = min(len(base),rng.randint(14,60))
        pool = {i for _,s in self.arch for i in s}
        size = rng.randint(110,250)
        front = [rng.randrange(self.n)]
        visited = set()
        strategy = rng.randrange(4)
        if strategy==0:
            release = set(rng.sample(base,goal))
        elif strategy==1 and len(self.arch)>1:
            other = set(rng.choice(self.arch)[1])
            diff = list(locked-other)
            release.update(rng.sample(diff,min(goal,len(diff))))
            front.extend(other-locked)
        while len(release)<goal and len(visited)<size:
            if not front:
                front = [rng.choice(base)]
                if front[0] in visited:
                    break
            k = rng.randrange(len(front))
            i = front[k]
            front[k] = front[-1]
            front.pop()
            if i in visited:
                continue
            visited.add(i)
            _,rs,cs = self.plans[i]
            release.update(owner[r] for r in rs if r in owner)
            if strategy==3 or not cs or rng.random()<.35:
                neighbors = self.rowusers[rng.choice(rs)]
            else:
                neighbors = self.customers[rng.choice(cs)]
            front.extend(rng.sample(neighbors,min(12,len(neighbors))))
        keep = list(locked-release)
        busy = {r for i in keep for r in self.plans[i][1]}
        possible = [i for i,p in enumerate(self.plans) if busy.isdisjoint(p[1])]
        if len(possible)>size:
            active = {c for i in base for c in self.plans[i][2]}
            def priority(i):
                w,rs,cs = self.plans[i]
                cost = sum(self.fees[c] for c in cs if c not in active)
                return (i in locked,i in visited or i in pool,
                        (w-rng.uniform(.35,1.1)*cost-.5*self.prices[i])/len(rs)*rng.random())
            possible.sort(key=priority,reverse=True)
            possible = possible[:size]
        self.exact(keep,base,min(deadline,time.monotonic()+rng.uniform(.1,.45)),rng,possible)
