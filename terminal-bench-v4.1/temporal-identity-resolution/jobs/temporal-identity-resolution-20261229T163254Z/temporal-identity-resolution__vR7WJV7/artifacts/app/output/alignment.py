"""Quadratic assignment with a linear fee term."""
import time
import numpy as np
from numba import njit
from field import Search


@njit(nogil=True)
def assignment(cost):
    # Shortest augmenting paths for a linear assignment starting point.
    n = len(cost)
    u = np.zeros(n+1,np.int64)
    v = np.zeros(n+1,np.int64)
    match = np.zeros(n+1,np.int64)
    previous = np.zeros(n+1,np.int64)
    for i in range(1,n+1):
        match[0] = i
        k = 0
        slack = np.full(n+1,1<<60,np.int64)
        seen = np.zeros(n+1,np.bool_)
        while match[k]:
            seen[k] = True
            x = match[k]
            step,j = 1<<60,0
            for y in range(1,n+1):
                if not seen[y]:
                    s = cost[x-1,y-1]-u[x]-v[y]
                    if s < slack[y]:
                        slack[y],previous[y] = s,k
                    if slack[y] < step:
                        step,j = slack[y],y
            for y in range(n+1):
                if seen[y]:
                    u[match[y]] += step
                    v[y] -= step
                else:
                    slack[y] -= step
            k = j
        while k:
            j = previous[k]
            match[k] = match[j]
            k = j
    answer = np.empty(n,np.int64)
    for k in range(1,n+1):
        answer[match[k]-1] = k-1
    return answer


@njit(nogil=True)
def align_run(flow, distance, fees, perm, target, iterations, mode, seed):
    # impact[i,j] is the directed cost of assigning i to the current
    # destination of j while holding all neighbours at their destinations.
    np.random.seed(seed)
    n = len(perm)
    p = perm.copy()
    first = p.copy()
    impact = np.empty_like(flow)
    dist = np.empty_like(flow)
    forbid = np.zeros_like(flow)
    val = 0
    for i in range(n):
        for j in range(n):
            dist[i,j] = distance[p[i],p[j]]
            impact[i,j] = fees[i,p[j]]
        val += impact[i,i]
    for i in range(n):
        for k in range(n):
            f = flow[i,k]
            if f:
                for j in range(n):
                    impact[i,j] += f*dist[k,j]
                if k < i:
                    val += f*dist[k,i]
    best = val
    diff = np.empty(n,np.int64)
    diag = np.empty(n,np.int64)
    previous = -1
    depth = 0
    stagnation = 0
    perturb = 0
    strict = mode == 1 or mode == 3
    tenure = 0.28 if strict else 1.0
    if mode == 4:
        tenure = 0.56
    for it in range(1,iterations+1):
        if best <= target:
            break
        for i in range(n):
            diag[i] = impact[i,i]
        minimum = 1 << 60
        a,b = -1,-1
        for i in range(n-1):
            x = p[i]
            for j in range(i+1,n):
                # The two displaced entries still interact with each other.
                delta = (impact[i,j]+impact[j,i]-diag[i]-diag[j]+2*flow[i,j]*dist[i,j])
                if delta < minimum:
                    y = p[j]
                    if delta+val >= best:
                        f1, f2 = forbid[i,y] > it, forbid[j,x] > it
                        if (f1 or f2) if strict else (f1 and f2):
                            continue
                    minimum,a,b = delta,i,j
        if a < 0:
            a = np.random.randint(n)
            b = (a+np.random.randint(1,n))%n
            minimum = impact[a,b]+impact[b,a]-diag[a]-diag[b]+2*flow[a,b]*dist[a,b]
        # A second search alternates steep descent with short directed or
        # random perturbations. Increase the break-out length on returning
        # to a local minimum.
        if mode >= 2:
            if minimum >= 0 and depth == 0:
                stagnation += 1
                if val == previous:
                    perturb += 1
                else:
                    perturb = max(2,n//14)
                previous = val
                depth = min(n,perturb)
                if stagnation > 30 or np.random.random() < 0.2:
                    depth = -np.random.randint(2,max(4,perturb+3))
                    stagnation = 0
            if depth < 0:
                a = np.random.randint(n)
                b = (a+np.random.randint(1,n))%n
                minimum = impact[a,b]+impact[b,a]-diag[a]-diag[b]+2*flow[a,b]*dist[a,b]
                depth += 1
            elif depth > 0:
                depth -= 1
        x,y = p[a],p[b]
        length = max(2,int(tenure*n*(0.45+np.random.random())))
        forbid[a,x] = it+length
        forbid[b,y] = it+length
        val += minimum
        p[a],p[b] = y,x
        if val < best:
            best = val
            first[:] = p
            stagnation = 0
        # Swapping a and b changes the neighbour contribution by an outer
        # product. Update it before relabelling the destination columns.
        for j in range(n):
            diff[j] = dist[b,j]-dist[a,j]
        for i in range(n):
            mul = flow[i,a]-flow[i,b]
            if mul:
                for j in range(n):
                    impact[i,j] += mul*diff[j]
            impact[i,a],impact[i,b] = impact[i,b],impact[i,a]
            dist[i,a],dist[i,b] = dist[i,b],dist[i,a]
        for j in range(n):
            dist[a,j],dist[b,j] = dist[b,j],dist[a,j]
    return best,first


@njit(nogil=True)
def cycles(flow, distance, fees, perm, rounds):
    """Greedily improve a good incumbent by rotating three assignments."""
    n = len(perm)
    p = perm.copy()
    dist = np.empty_like(flow)
    diff = np.empty_like(flow)
    for step in range(rounds):
        for i in range(n):
            for j in range(n):
                dist[i,j] = distance[p[i],p[j]]
                diff[i,j] = fees[i,p[j]]
        for i in range(n):
            for k in range(n):
                f = flow[i,k]
                if f:
                    for j in range(n):
                        diff[i,j] += f*dist[k,j]
            base = diff[i,i]
            for j in range(n):
                diff[i,j] -= base
        best = 0
        a,b,c = -1,-1,-1
        for i in range(n-1):
            for j in range(i+1,n):
                fij,dij = flow[i,j],dist[i,j]
                two = diff[i,j]+diff[j,i]+2*fij*dij
                if two < best:
                    best,a,b,c = two,i,j,-1
                for k in range(j+1,n):
                    dik,djk = dist[i,k],dist[j,k]
                    fik,fjk = flow[i,k],flow[j,k]
                    fwd = (diff[i,j]+diff[j,k]+diff[k,i]+fij*(dij+djk-dik)
                           +fjk*(djk+dik-dij)+fik*(dik+dij-djk))
                    rev = (diff[i,k]+diff[k,j]+diff[j,i]+fij*(dij+dik-djk)
                           +fik*(dik+djk-dij)+fjk*(djk+dij-dik))
                    if fwd < best:
                        best,a,b,c = fwd,i,j,k
                    if rev < best:
                        best,a,b,c = rev,i,k,j
        if not best:
            break
        if c == -1:
            p[a],p[b] = p[b],p[a]
        else:
            p[a],p[b],p[c] = p[b],p[c],p[a]
    return p


class Alignment(Search):
    def __init__(self,order,idx):
        super().__init__(order,idx)
        self.target = -self.target
        self.f,self.d,self.c = [np.array(order[k],dtype=np.int64) for k in ('flow','distance','fees')]
        self.n = n = len(self.f)
        p = np.arange(n)
        self.indices = lambda x:x.copy()
        self.report(-self.score(p),p)
        if n < 2:
            return
        # Rowwise rearrangement lower bounds and mean-field interactions.
        a = np.sort(self.f,axis=1)[:,1:]
        b = np.sort(self.d,axis=1)[:,1:][:,::-1]
        glb = a @ b.T + self.c*2
        mean = np.outer(self.f.sum(axis=1),self.d.sum(axis=1))//(n-1) + 2*self.c
        self.linear = [self.c,glb,mean]
        self.max_steps = min(32000, max(800, 152000000//(n*n)))

    def score(self,p):
        if not self.n:
            return 0
        return int(self.c[np.arange(self.n),p].sum() + (self.f*self.d[np.ix_(p,p)]).sum()//2)

    def start(self,worker,t,rng):
        n = self.n
        if t == 0:
            return assignment(self.linear[worker])
        if t == 1:
            return assignment(self.linear[2]) if worker == 0 else np.arange(n)
        elite = self.elites()
        if rng.random() < .16 or not elite:
            return rng.permutation(n)
        p = elite[int(rng.random()**2*len(elite))][1].copy()
        if rng.random() < .52 and len(elite)>1:
            q = elite[rng.integers(len(elite))][1]
            # Cycle crossover always preserves the bijection.
            inv = np.argsort(p)
            used = np.zeros(n,bool)
            for i in range(n):
                if used[i]:
                    continue
                j = i
                take = rng.random() < .5
                while not used[j]:
                    used[j] = True
                    if take:
                        p[j] = q[j]
                    j = inv[q[j]]
        k = min(n,int(2+(rng.random()**2*.42+.016)*n))
        ix = rng.choice(n,k,replace=False)
        p[ix] = p[rng.permutation(ix)]
        return p

    def search(self,worker,end):
        rng = self.seeds[worker]
        while not self.done and time.monotonic()<end:
            t = self.rounds[worker]
            self.rounds[worker] += 1
            p = self.start(worker,t,rng)
            if self.done:
                break
            mode = [0,1,0,4,0][t%5] if not worker else [4,0,2,1,0][t%5]
            factor = (5,14,28,9,60,7,18)[t%7]
            steps = min(self.max_steps,max(150,self.n*factor))
            cost,p = align_run(self.f,self.d,self.c,p,-self.target,steps,mode,int(rng.integers(1<<30)))
            if (t > 2 and cost > -self.target and not self.done
                    and (cost < -self.value or t%4 == 2) and time.monotonic() < end):
                p = cycles(self.f,self.d,self.c,p,7)
            self.report(-self.score(p),p)
