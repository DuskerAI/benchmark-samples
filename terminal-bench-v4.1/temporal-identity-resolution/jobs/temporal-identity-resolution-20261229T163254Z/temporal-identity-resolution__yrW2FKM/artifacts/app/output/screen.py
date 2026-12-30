"""Robust threshold coverage. Maintain scenario-specific exchange gains."""
import random
import time
import numpy as np
from numba import njit


@njit
def indices(groups, quota, size, w, k, ptr, tests, alive):
    # Expand the scenarios once, removing satisfactions which are constant
    # under the quotas. Test lists have been grouped by instrument group.
    n, S = alive.shape
    m = len(w)
    total = len(tests)*S
    items = np.empty(total,np.int32)
    degree = np.zeros(n,np.int64)
    starts = np.empty(m*S+1,np.int64)
    starts[0] = 0
    need = np.empty(m*S,np.int32)
    weights = np.empty(m*S,np.int32)
    scen = np.empty(m*S,np.int32)
    base = np.zeros(S,np.int32)
    count = pos = 0
    for s in range(S):
        for a in range(m):
            begin = pos
            b = ptr[a]
            low = high = constant = 0
            while b<ptr[a+1]:
                g = groups[tests[b]]
                u = 0
                while b<ptr[a+1] and groups[tests[b]]==g:
                    j = tests[b]
                    if alive[j,s]:
                        u += 1
                        if 0<quota[g]<size[g]:
                            items[pos] = j
                            pos += 1
                    b += 1
                low += max(0,quota[g]+u-size[g])
                high += min(quota[g],u)
                if quota[g]==size[g]:
                    constant += u
            if low>=k[a]:
                base[s] += w[a]
                pos = begin
            elif high<k[a]:
                pos = begin
            else:
                for b in range(begin,pos):
                    degree[items[b]] += 1
                need[count] = k[a]-constant
                weights[count] = w[a]
                scen[count] = s
                count += 1
                starts[count] = pos
    inv = np.zeros(n+1,np.int64)
    for i in range(n):
        inv[i+1] = inv[i]+degree[i]
    hit = np.empty(pos,np.int32)
    cursor = inv.copy()
    for a in range(count):
        for b in range(starts[a],starts[a+1]):
            i = items[b]
            hit[cursor[i]] = a
            cursor[i] += 1
    return (groups,base,items[:pos],starts[:count+1],need[:count],weights[:count],
            scen[:count],inv,hit)


@njit(inline='always')
def update(a, old, new, n, groups, items, starts, weights, scen, scores, add, rem, corr, dense, x, changed):
    # old and new are counts relative to the row's threshold. Only rows
    # right at the threshold or one below it have nonzero marginal effects.
    s = scen[a]
    w = weights[a]
    scores[s] += w*(int(new>=0)-int(old>=0))
    da = w*(int(new==-1)-int(old==-1))
    dr = w*(int(new==0)-int(old==0))
    if da or dr:
        dc = dr-da
        end = starts[a+1]
        for b in range(starts[a],end):
            i = items[b]
            add[i,s] += da
            rem[i,s] += dr
            if dense:
                # For a long list, update only selected rows of the
                # correction matrix. At most k+1 members are selected
                # when the row is near its threshold. Newly selected
                # tests start with an empty matrix row.
                if x[i]:
                    value = dc if i!=changed else w*(int(new==0)-int(new==-1))
                    if value:
                        t = b-1
                        while t>=starts[a] and groups[items[t]]==groups[i]:
                            corr[i*n+items[t],s] += value
                            t -= 1
                        t = b+1
                        while t<end and groups[items[t]]==groups[i]:
                            corr[i*n+items[t],s] += value
                            t += 1
            else:
                t = b+1
                while t<end and groups[items[t]]==groups[i]:
                    j = items[t]
                    corr[i*n+j,s] += dc
                    t += 1


@njit(nogil=True)
def improve(index, group_ptr, instruments, init, target, seed, iterations, tenure, style, dense):
    groups,base,items,starts,need,weights,scen,inv,hit = index
    n = len(init)
    S = len(base)
    np.random.seed(seed)
    scores = base.copy()
    x = init.copy()
    add = np.zeros((n,S),np.int32)
    rem = np.zeros((n,S),np.int32)
    corr = np.zeros((n*n,S),np.int32)
    counts = np.empty(len(need),np.int32)
    for a in range(len(need)):
        c = -need[a]
        for b in range(starts[a],starts[a+1]):
            c += x[items[b]]
        counts[a] = c
        update(a,-10,c,n,groups,items,starts,weights,scen,scores,add,rem,corr,dense,x,-1)
    best = scores.min()
    saved = x.copy()
    tabu = np.zeros(n,np.int32)
    selected = np.empty(n,np.int32)
    free = np.empty(n,np.int32)
    # Prices are optional, smoothed weights for persistent weak scenarios.
    prices = np.ones(S,np.float64)
    mix = 0.0
    smooth = 1.0
    stagnation = 0
    period = max(12,n//6)
    scale = 1.0
    for it in range(1,iterations+1):
        if best>=target:
            break
        floor = scores.min()
        if (it-1)%period == 0:
            loss = 0
            num = 0
            for i in range(n):
                if x[i]:
                    for s in range(S):
                        loss += rem[i,s]
                        num += int(rem[i,s]>0)
            scale = max(1.0,loss/max(1,num))
            mix = 0.05+np.random.random()**1.7*0.94
            smooth = scale*(.15+np.random.random()**2*1.6)
        ceiling = floor+smooth
        if style==2:
            ceiling = min(floor+smooth*2,target)
        elif style==3:
            ceiling = max(floor+smooth,target)
        sumprice = 0.
        for s in range(S):
            if style==1 or style==3:
                prices[s] = prices[s]*.94+.02+max(0.,1.-(scores[s]-floor)/scale*2.)
            sumprice += prices[s]
        ratio = mix/sumprice
        max_merit = -1.e100
        take,drop = -1,-1
        # Evaluate all legal exchanges. If both tests occur in a dispute
        # its coverage is unchanged. corr exactly cancels its two marginals.
        for g in range(len(group_ptr)-1):
            nsel = nfree = 0
            for pos in range(group_ptr[g],group_ptr[g+1]):
                i = instruments[pos]
                if x[i]:
                    selected[nsel] = i
                    nsel += 1
                else:
                    free[nfree] = i
                    nfree += 1
            for u in range(nsel):
                i = selected[u]
                for v in range(nfree):
                    j = free[v]
                    loc = (i*n+j) if dense else (min(i,j)*n+max(i,j))
                    lowest = 1<<30
                    secondary = 0.
                    for s in range(S):
                        outcome = scores[s]-rem[i,s]+add[j,s]+corr[loc,s]
                        lowest = min(lowest,outcome)
                        secondary += prices[s]*min(0.,outcome-ceiling)
                    if (tabu[i]>it or tabu[j]>it) and lowest<=best:
                        continue
                    merit = lowest*(1.-mix)+secondary*ratio
                    if lowest>best:
                        merit += 1.e9 + lowest
                    if merit>max_merit or (merit==max_merit and np.random.random()<.1):
                        max_merit = merit
                        drop,take = i,j
        if take<0:
            tabu[:] = 0
            continue
        for j in (drop,take):
            step = 1-2*x[j]
            x[j] = 1-x[j]
            if dense and x[j]:
                corr[j*n:(j+1)*n,:] = 0
            tabu[j] = it+2+np.random.randint(tenure)
            for pos in range(inv[j],inv[j+1]):
                a = hit[pos]
                c = counts[a]
                counts[a] = c+step
                if -2<=c<=1:
                    update(a,c,c+step,n,groups,items,starts,weights,scen,scores,add,rem,corr,dense,x,j)
        value = scores.min()
        if value>best:
            best = value
            saved[:] = x
            stagnation = 0
        else:
            stagnation += 1
        if stagnation>max(80,2*n):
            break
    return best,saved


class Screen:
    def __init__(self,order,seed):
        self.order = order
        self.groups = groups = np.array(order['groups'],np.int32)
        self.quota = quota = np.array(order['quota'],np.int32)
        self.size = size = np.bincount(groups,minlength=len(quota))
        self.bygroup = [np.flatnonzero(groups==g).tolist() for g in range(len(quota))]
        self.instruments = np.array([i for row in self.bygroup for i in row],np.int32)
        self.group_ptr = np.cumsum([0]+size.tolist())
        self.n = len(groups)
        self.movable = sum(min(k,len(row)-k) for k,row in zip(order['quota'],self.bygroup))
        self.target = order['target']
        # Any outage contained in another is redundant for a minimum.
        outages = set(map(frozenset,order['losses']))
        outages = [x for x in outages if not any(x<y for y in outages)]
        alive = np.ones((self.n,len(outages)),np.uint8)
        for s,lost in enumerate(outages):
            alive[list(lost),s] = 0
        weights = []
        thresholds = []
        tests = []
        ptr = [0]
        work = 0
        for w,k,row in order['pairs']:
            weights.append(w)
            thresholds.append(k)
            tests.extend(sorted(row,key=lambda i:(order['groups'][i],i)))
            ptr.append(len(tests))
            work += len(row)**2
        self.index = indices(groups,quota,size,np.array(weights,np.int32),np.array(thresholds,np.int32),
                             np.array(ptr,np.int64),np.array(tests,np.int32),alive)
        self.work = work*len(outages)/max(1,len(self.bygroup))
        self.rng = [random.Random(seed+4151*i) for i in range(2)]
        self.x0 = np.zeros(self.n,np.int32)
        for row,k in zip(self.bygroup,quota):
            self.x0[row[:k]] = 1
        self.done = self.movable==0 or self.target<=0
        self.trials = 0
        self.arch = []

    def start(self,rng):
        if not self.arch or rng.random()<.28:
            x = self.x0.copy()
            for row,k in zip(self.bygroup,self.quota):
                x[row] = 0
                x[rng.sample(row,int(k))] = 1
            return x
        archive = self.arch.copy()
        x = archive[int(len(archive)*rng.random()**3)][1].copy()
        other = rng.choice(archive)[1] if rng.random()<.4 else np.zeros_like(x)
        amount = rng.uniform(.04,.32)
        for row in self.bygroup:
            out = [i for i in row if x[i] and not other[i]]
            add = [i for i in row if not x[i] and other[i]]
            if not add:
                add = [i for i in row if not x[i]]
            m = min(len(out),len(add))
            k = int(m*amount+rng.random())
            if k:
                x[rng.sample(out,k)] = 0
                x[rng.sample(add,k)] = 1
        return x

    def search(self,side,deadline):
        rng = self.rng[side]
        while not self.done and time.monotonic()<deadline:
            trial = self.trials
            self.trials += 1
            x = self.start(rng)
            steps = max(150,int(3.5*self.n))
            tenure = max(2,int(self.movable*rng.uniform(.04,.32)))
            dense = self.work>8000000 or trial%8==5
            if self.work>15000000:
                steps = min(steps,max(2,int(4.e9/self.work)))
            best,x = improve(self.index,self.group_ptr,self.instruments,x,self.target,
                             rng.randrange(2**31),steps,tenure,trial%4,dense)
            if all(c!=best for c,_ in self.arch):
                self.arch.append((best,x))
                self.arch.sort(key=lambda e:-e[0])
                del self.arch[12:]
            if best>=self.target:
                self.done = True

    def answer(self):
        return np.flatnonzero(self.arch[0][1] if self.arch else self.x0).tolist()
