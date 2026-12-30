"""Quadratic assignment by incremental swap search and population restarts."""
import time
import random
import numpy as np
from numba import njit


@njit(nogil=True)
def linear(cost):
    # Shortest augmenting paths for an initial linear assignment.
    n = len(cost)
    p = np.zeros(n+1,np.int64)
    u = np.zeros(n+1,np.float64)
    v = np.zeros(n+1,np.float64)
    prev = np.zeros(n+1,np.int64)
    for i in range(1,n+1):
        p[0] = i
        used = np.zeros(n+1,np.uint8)
        dist = np.full(n+1,1.e99)
        j = 0
        while p[j]:
            used[j] = 1
            a = p[j]
            delta = 1.e99
            k = 0
            for b in range(1,n+1):
                if not used[b]:
                    d = cost[a-1,b-1] - u[a] - v[b]
                    if d<dist[b]:
                        dist[b] = d
                        prev[b] = j
                    if dist[b]<delta:
                        delta = dist[b]
                        k = b
            for b in range(n+1):
                if used[b]:
                    u[p[b]] += delta
                    v[b] -= delta
                else:
                    dist[b] -= delta
            j = k
        while j:
            p[j] = p[prev[j]]
            j = prev[j]
    result = np.empty(n,np.int64)
    for j in range(1,n+1):
        result[p[j]-1] = j-1
    return result


@njit(inline='always')
def swap_cost(f,q,fees,p,i,j):
    # q is distance in current assignment order.
    a,b = p[i],p[j]
    change = fees[i,b]+fees[j,a]-fees[i,a]-fees[j,b]+2*f[i,j]*q[i,j]
    for k in range(len(f)):
        change += (f[i,k]-f[j,k])*(q[j,k]-q[i,k])
    return change


@njit(nogil=True)
def run(f,d,fees,start,target,steps,seed,tenure,style,diversify):
    n = len(start)
    p = start.copy()
    np.random.seed(seed)
    q = np.empty_like(d)
    current = 0
    for i in range(n):
        current += fees[i,p[i]]
        for j in range(n):
            q[i,j] = d[p[i],p[j]]
            if j<i:
                current += f[i,j]*q[i,j]
    best = current
    saved = p.copy()
    tabu = np.full_like(f,-1)
    delta = np.empty_like(f)
    for i in range(n):
        for j in range(i+1,n):
            delta[i,j] = swap_cost(f,q,fees,p,i,j)
    u = np.empty(n,np.int64)
    v = np.empty(n,np.int64)
    age = np.zeros_like(f)
    for i in range(n):
        age[i,p[i]] = 1
    jump = 0
    length = 2
    local = -1
    plateau = 0
    for it in range(1,steps+1):
        if best<=target or n<2:
            break
        gain = 1<<60
        r,s = -1,-1
        aspired = False
        if style<2:
            # Randomized tabu tenure and long-term aspiration for locations
            # that have gone unused. Consider an improving record regardless.
            stale = it-diversify
            limit = best-current
            for i in range(n):
                a = p[i]
                for j in range(i+1,n):
                    b = p[j]
                    change = delta[i,j]
                    free1 = tabu[i,b]<it
                    free2 = tabu[j,a]<it
                    ok = (free1 or free2) if style==0 else (free1 and free2)
                    asp = change<limit or (stale>0 and (age[i,b]<stale or age[j,a]<stale))
                    if asp:
                        if not aspired or change<gain:
                            aspired = True
                            gain,r,s = change,i,j
                    elif not aspired and ok and change<gain:
                        gain,r,s = change,i,j
        else:
            # Descend to a local optimum, then perturb it with a short
            # sequence of admissible moves, increasing its length on cycles.
            if jump<=0:
                for i in range(n):
                    for j in range(i+1,n):
                        if delta[i,j]<gain:
                            gain,r,s = delta[i,j],i,j
                if gain>=0:
                    if current==local:
                        length = min(length+1,n//2+2)
                    else:
                        length = max(2,int(0.08*n))
                    local = current
                    jump = length
                    plateau += 1
            if jump>0:
                jump -= 1
                gain = 1<<60
                if np.random.random()>max(0.70,0.97-plateau*.004):
                    r,s = -1,-1
                else:
                    for i in range(n):
                        a = p[i]
                        for j in range(i+1,n):
                            change = delta[i,j]
                            if change<gain and (tabu[i,p[j]]<it and tabu[j,a]<it
                                                or current+change<best):
                                gain,r,s = change,i,j
        if r<0:
            r = np.random.randint(n)
            s = (r+1+np.random.randint(n-1))%n
            if r>s:
                r,s = s,r
            gain = delta[r,s]
        a,b = p[r],p[s]
        t1,t2 = np.random.random(),np.random.random()
        if style==0:
            t1,t2 = t1**3,t2**3
        tabu[r,a] = it+1+int(tenure*t1)
        tabu[s,b] = it+1+int(tenure*t2)
        age[r,b] = it
        age[s,a] = it
        p[r],p[s] = b,a
        current += gain
        if current < best:
            saved[:] = p
            best = current
            plateau = 0

        # O(n^2) update of all swap deltas. For a third index i, the
        # two swaps involving i and r or s satisfy
        # new_ir+new_is = old_ir+old_is-old_rs for symmetric matrices.
        for i in range(n):
            u[i] = f[r,i]-f[s,i]
            v[i] = q[s,i]-q[r,i]
            q[i,r],q[i,s] = q[i,s],q[i,r]
        for i in range(n):
            q[r,i],q[s,i] = q[s,i],q[r,i]
        for i in range(n):
            if i==r or i==s:
                continue
            x,y = min(i,r),max(i,r)
            z,w = min(i,s),max(i,s)
            new_r = swap_cost(f,q,fees,p,i,r)
            delta[z,w] += delta[x,y] - gain-new_r
            delta[x,y] = new_r
            ui,vi = u[i],v[i]
            for j in range(i+1,n):
                if j!=r and j!=s:
                    delta[i,j] += (ui-u[j])*(v[j]-vi)
        delta[r,s] = -gain
    return best,saved


class Align:
    def __init__(self, order, seed):
        self.f = np.asarray(order['flow'],np.int64)
        self.d = np.asarray(order['distance'],np.int64)
        self.fees = np.asarray(order['fees'],np.int64)
        self.n = n = len(self.fees)
        self.target = min(1<<60,order['target'])
        self.random = [random.Random(seed+499*j) for j in range(2)]
        self.arch = []
        self.trials = 0
        self.done = not n
        if n:
            self.add(np.arange(n,dtype=np.int64))

    def add(self, p):
        # Always score the actual assignment, including the linear fees.
        cost = int(self.fees[np.arange(self.n),p].sum() + (self.f*self.d[p,:][:,p]).sum()//2)
        if all(c!=cost for c,x in self.arch):
            self.arch.append((cost,p))
            self.arch.sort(key=lambda item:item[0])
            del self.arch[16:]
        if cost<=self.target:
            self.done = True

    def initial(self,trial,rng):
        n = self.n
        if trial == 0:
            return linear(self.fees.astype(np.float64))
        if trial == 1:
            weights = np.outer(self.f.sum(axis=1),self.d.sum(axis=1))/(max(1,n-1))
            return linear(weights+self.fees)
        if trial == 2:
            weights = np.sort(self.f,axis=1)[:,1:] @ np.sort(self.d,axis=1)[:,:0:-1].T
            return linear(weights.astype(np.float64)+self.fees)
        if trial == 3:
            return np.arange(n,dtype=np.int64)
        if rng.random()<.16 or trial==4:
            p = np.arange(n,dtype=np.int64)
            rng.shuffle(p)
            return p
        # Preserve common assignments when recombining two elite maps.
        archive = self.arch.copy()
        p = archive[int(len(archive)*rng.random()**3)][1].copy()
        if rng.random()<.56 and len(archive)>2:
            other = rng.choice(archive)[1]
            inv = np.argsort(p)
            for i in rng.sample(range(n),rng.randint(n//5,3*n//4)):
                a = p[i]
                b = other[i]
                j = inv[b]
                p[i],p[j] = b,a
                inv[a],inv[b] = j,i
        swaps = max(1,int(n*rng.uniform(.025,.30)))
        idx = rng.sample(range(n),min(n,swaps+1))
        p[idx] = np.roll(p[idx],1)
        return p

    def search(self,side,deadline):
        rng = self.random[side]
        n = self.n
        while not self.done and time.monotonic()<deadline:
            trial = self.trials
            self.trials += 1
            p = self.initial(trial,rng)
            self.add(p)
            if self.done:
                break
            style = rng.choice([0,0,0,1,2]) if trial>=3 else trial
            tenure = int(n*(rng.uniform(2.4,6) if style==0 else rng.uniform(.35,1.25)))
            steps = max(120,int(n*rng.choice([6,10,16,25,45])))
            if trial<3:
                steps = max(150,6*n)
            if n>=95:
                steps = min(steps,5000)
            if time.monotonic()>deadline-.25:
                steps = min(steps,600)
            div = int(n*n*rng.uniform(.15,.8))
            _,p = run(self.f,self.d,self.fees,p,self.target,steps,rng.randrange(2**31),tenure,style,div)
            self.add(p)

    def answer(self):
        return self.arch[0][1].tolist() if self.n else []
