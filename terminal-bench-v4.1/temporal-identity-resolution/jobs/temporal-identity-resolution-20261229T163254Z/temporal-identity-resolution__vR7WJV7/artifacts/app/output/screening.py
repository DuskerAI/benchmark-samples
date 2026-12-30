"""Quota-preserving robust coverage search."""
import time
import numpy as np
from numba import njit
from field import Search


@njit(nogil=True)
def adjust(row, scenario, base, change, data, counts, scores, add, remove, correction):
    # A marginal gain can only occur one short of the threshold. A removal
    # can only hurt exactly at threshold. If both tests of a swap participate,
    # their combined effect is zero, so cancel these marginal changes.
    members, ptr, group, alive, weights, threshold = data
    weight = weights[row]
    k = threshold[row]
    current = base+change
    counts[row,scenario] = current
    if current == k and base < k:
        scores[scenario] += weight
    elif base == k and current < k:
        scores[scenario] -= weight
    ga = ((1 if current == k-1 else 0)-(1 if base == k-1 else 0))*weight
    rm = ((1 if current == k else 0)-(1 if base == k else 0))*weight
    if not (ga or rm):
        return
    for i in range(ptr[row],ptr[row+1]):
        x = members[i]
        if not alive[x,scenario]:
            continue
        add[x,scenario] += ga
        remove[x,scenario] += rm
        for j in range(i+1,ptr[row+1]):
            y = members[j]
            if group[y] != group[x]:
                break
            if alive[y,scenario]:
                correction[x,y,scenario] += rm-ga


@njit(nogil=True)
def screen_run(data, adj, ap, ends, initial, target, steps, tenure, smooth, seed):
    np.random.seed(seed)
    members, ptr, group, alive, weights, threshold = data
    n,S = alive.shape
    sel = initial.copy()
    nrow = len(weights)
    add = np.zeros((n,S),np.int32)
    remove = np.zeros((n,S),np.int32)
    correction = np.zeros((n,n,S),np.int32)
    scores = np.zeros(S,np.int64)
    counts = np.empty((nrow,S),np.int32)
    for row in range(nrow):
        for s in range(S):
            hits = 0
            for j in range(ptr[row],ptr[row+1]):
                x = members[j]
                if sel[x] and alive[x,s]:
                    hits += 1
            adjust(row,s,-2,hits+2,data,counts,scores,add,remove,correction)
            if hits > threshold[row]:
                scores[s] += weights[row]
    best = scores.min()
    solution = sel.copy()
    tabu = np.zeros(n,np.int64)
    noises = np.empty(n,np.float64)
    last = 0
    span = max(1.,smooth)
    inv = 0.25/span
    for step in range(1,steps+1):
        if best >= target:
            break
        # Periodically change how sharply we focus on the worst outage.
        if step % 30 == 1:
            span = max(1.,smooth*(0.3+1.5*np.random.random()))
            inv = 0.25/span
            magnitude = (np.random.random()**4)*smooth*0.12 if step-last > 20 else 0.
            for i in range(n):
                noises[i] = np.random.random()*magnitude
        best_move = -1e30
        fallback = -1e30
        x,y = -1,-1
        f,g = -1,-1
        for i in range(n):
            if not sel[i]:
                continue
            for j in range(ends[i,0],ends[i,1]):
                if sel[j]:
                    continue
                u,v = min(i,j),max(i,j)
                low = 1 << 40
                combined = 1.e15
                total = 0
                for s in range(S):
                    score = scores[s]-remove[i,s]+add[j,s]+correction[u,v,s]
                    low = min(low,score)
                    total += score
                    gap = max(0.,span-abs(combined-score))
                    combined = min(combined,float(score))-gap*gap*inv
                aspiration = low > best
                if aspiration:
                    best = low
                    solution[:] = sel
                    solution[i] = False
                    solution[j] = True
                    last = step
                    if best >= target:
                        return best,solution
                merit = combined + .000001*total + noises[i]+noises[j]
                if aspiration or tabu[i] <= step and tabu[j] <= step:
                    if merit > best_move:
                        best_move = merit
                        x,y = i,j
                elif merit > fallback:
                    fallback = merit
                    f,g = i,j
        if x < 0:
            x,y = f,g
        if x < 0:
            break
        sel[x],sel[y] = False,True
        tabu[x] = step + int(tenure*(.55+np.random.random()))+1
        tabu[y] = step + int(tenure*(.35+np.random.random()))+1
        # The sorted occurrence lists let a swap touch each dispute at most once.
        ix,jy = ap[x],ap[y]
        ex,ey = ap[x+1],ap[y+1]
        while ix < ex or jy < ey:
            rx = adj[ix] if ix < ex else nrow
            ry = adj[jy] if jy < ey else nrow
            row = min(rx,ry)
            for s in range(S):
                diff = int(ry == row and alive[y,s])-int(rx == row and alive[x,s])
                if diff:
                    adjust(row,s,counts[row,s],diff,data,counts,scores,add,remove,correction)
            ix += int(rx==row)
            jy += int(ry==row)
    return best,solution



@njit(nogil=True)
def multi_run(data, ends, initial, target, tries, unit, seed):
    """Explore many disjoint exchanges jointly via a subset sum transform."""
    np.random.seed(seed)
    members, ptr, group, alive, weights, threshold = data
    n,S = alive.shape
    nr = len(weights)
    sel = initial.copy()
    scores = np.zeros(S,np.int64)
    counts = np.zeros((nr,S),np.int32)
    add = np.zeros((n,S),np.int32)
    remove = np.zeros((n,S),np.int32)
    correction = np.zeros((n,n,S),np.int32)
    for row in range(nr):
        for s in range(S):
            hits = 0
            for j in range(ptr[row],ptr[row+1]):
                x = members[j]
                if sel[x] and alive[x,s]:
                    hits += 1
            adjust(row,s,-2,hits+2,data,counts,scores,add,remove,correction)
            if hits > threshold[row]:
                scores[s] += weights[row]
    best = scores.min()
    limit = 14
    size = 1<<limit
    bits = np.zeros(size,np.int32)
    for i in range(1,size):
        bits[i] = bits[i//2]+(i&1)
    # Finite differences of the threshold step function. The effect of
    # flipping a subset with a positive and b negative incidences is the
    # corresponding coefficient of a multilinear polynomial.
    center = 2*limit+1
    coef = np.zeros((limit+1,limit+1,2*center+1),np.int64)
    coef[0,0,:center+1] = 1
    for a in range(limit+1):
        for b in range(limit-a+1):
            for u in range(1,2*center):
                if a:
                    coef[a,b,u] = coef[a-1,b,u-1]-coef[a-1,b,u]
                elif b:
                    coef[0,b,u] = coef[0,b-1,u+1]-coef[0,b-1,u]
    worst = np.empty(size,np.int64)
    val = np.empty(size,np.int64)
    moves = np.empty(n*n,np.int64)
    quality = np.empty(n*n,np.float64)
    xmask = np.empty(n,np.int32)
    chosen = np.empty(limit,np.int64)
    work = 0
    for trial in range(tries):
        if work > 6000000:
            break
        count = 0
        # Draw disjoint candidate pairs, favouring high minimum and high
        # average yield in the outages closest to the current minimum.
        smooth = max(1.,unit*np.random.uniform(.15,4.))
        noise = unit*np.random.uniform(.06,.74)
        focus = np.random.uniform(.03,.94)
        for i in range(n):
            if not sel[i]:
                continue
            for j in range(ends[i,0],ends[i,1]):
                if sel[j]:
                    continue
                u,v = min(i,j),max(i,j)
                lo = 1<<40
                total = 0.
                weight = 0.
                for s in range(S):
                    change = add[j,s]-remove[i,s]+correction[u,v,s]
                    lo = min(lo,scores[s]+change)
                    coef_s = smooth/(smooth+scores[s]-best)
                    total += change*coef_s
                    weight += coef_s
                quality[count] = (focus*(lo-best)+(1.-focus)*total/weight
                                  +noise*np.random.normal())
                moves[count] = i*n+j
                count += 1
        order = np.argsort(quality[:count])
        k = 0
        xmask[:] = 0
        for pos in range(count-1,-1,-1):
            move = moves[order[pos]]
            i,j = move//n,move%n
            if not xmask[i] and not xmask[j]:
                chosen[k] = move
                xmask[i] = xmask[j] = 1<<k
                k += 1
                if k == limit:
                    break
        if k == 0:
            break
        length = 1<<k
        worst[:length] = 1<<40
        for s in range(S):
            val[:length] = 0
            val[0] = scores[s]
            for row in range(nr):
                diff = threshold[row]-counts[row,s]
                if diff > k or diff <= -k:
                    continue
                pos,neg = 0,0
                for t in range(ptr[row],ptr[row+1]):
                    i = members[t]
                    if xmask[i] and alive[i,s]:
                        if sel[i]:
                            neg |= xmask[i]
                        else:
                            pos |= xmask[i]
                # Two members in the same row cancel when both are usable.
                common = pos & neg
                pos ^= common
                neg ^= common
                if diff > bits[pos] or diff <= -bits[neg]:
                    continue
                full = pos | neg
                work += 1<<bits[full]
                if work > 10000000:
                    return best,sel
                mask = full
                while mask:
                    val[mask] += weights[row]*coef[bits[pos&mask],bits[neg&mask],center+diff]
                    mask = (mask-1)&full
            for b in range(k):
                stride = 1<<b
                for start in range(0,length,2*stride):
                    for u in range(start,start+stride):
                        val[u+stride] += val[u]
            for u in range(length):
                worst[u] = min(worst[u],val[u])
        winner = np.argmax(worst[:length])
        if worst[winner] > best:
            for b in range(k):
                if winner >> b & 1:
                    move = chosen[b]
                    sel[move//n],sel[move%n] = False,True
            return worst[winner],sel
    return best,sel


class Screening(Search):
    def __init__(self,order,idx):
        super().__init__(order,idx)
        group = np.array(order['groups'],dtype=np.int32)
        n = self.n = len(group)
        losses = set(frozenset(v) for v in order['losses'])
        losses = [s for s in losses if not any(s<t for t in losses)]
        alive = np.ones((n,len(losses)),bool)
        for s,loss in enumerate(losses):
            alive[list(loss),s] = False
        self.alive = alive
        self.by_group = [(np.flatnonzero(group==g), k) for g,k in enumerate(order['quota'])]
        rows, ptr, weights, threshold = [], [0], [], []
        active = [[] for _ in range(n)]
        wsum = 0.
        for w,k,tests in order['pairs']:
            if len(tests) >= k:
                for x in sorted(tests,key=lambda i:(group[i],i)):
                    active[x].append(len(weights))
                    rows.append(x)
                ptr.append(len(rows))
                weights.append(w)
                threshold.append(k)
                wsum += w*w*len(tests)
        cast = lambda a:np.array(a,np.int32)
        # Index candidate replacements by group, without assuming contiguous
        # group IDs in the supplied test numbering.
        self.perm = np.argsort(group,kind='stable')
        self.inv = np.argsort(self.perm)
        self.indices = lambda sol: self.perm[np.flatnonzero(sol)]
        self.grouped = [(self.inv[allx],k) for allx,k in self.by_group]
        pos = self.inv[np.array(rows,dtype=np.int32)]
        self.data = (cast(pos),cast(ptr),group[self.perm],alive[self.perm],cast(weights),cast(threshold))
        self.ap = cast([0]+list(np.cumsum([len(active[x]) for x in self.perm])))
        self.adj = cast([j for x in self.perm for j in active[x]])
        self.ends = np.zeros((n,2),np.int32)
        init = np.zeros(n,bool)
        choices = 0
        for loc,k in self.grouped:
            init[loc[:k]] = True
            if len(loc):
                self.ends[loc] = [min(loc),max(loc)+1]
            choices += k*(len(loc)-k)
        self.report(self.score(init),init)
        self.unit = max(1.,(wsum/max(n,1))**.5 * .55)
        self.size = min(init.sum(),n-init.sum())
        self.work = max(1,(choices+len(rows)/max(n,1)*24)*len(losses))

    def score(self,sol):
        selected = sol[self.inv]
        return min(sum(w for w,k,t in self.order['pairs'] if sum(selected[i] and self.alive[i,s] for i in t)>=k)
                   for s in range(self.alive.shape[1]))

    def initial(self,worker,t):
        rng = self.seeds[worker]
        sel = np.zeros(self.n,bool)
        pool = self.elites()
        rank = rng.random(self.n)
        if t > 0 and rng.random() < .82:
            x = pool[int(rng.random()**2*len(pool))][1]
            y = pool[rng.integers(len(pool))][1]
            rank += rng.uniform(.5,1.1)*x
            if rng.random() < .66:
                rank += rng.uniform(.2,1.)*y
            replace = rng.random(self.n)<rng.uniform(0,.35)
            rank[replace] = rng.random(np.count_nonzero(replace))*1.85
        for ids,k in self.grouped:
            if k:
                sel[ids[np.argsort(-rank[ids])[:k]]] = True
        return sel

    def search(self,worker,end):
        rng = self.seeds[worker]
        while not self.done and time.monotonic()<end:
            t = self.rounds[worker]
            self.rounds[worker] += 1
            if worker and self.n >= 40 and t>=3 and t%4 != 2 and time.monotonic()<end-.02:
                pool = self.elites()
                x = pool[0 if t%4 != 3 else int(rng.random()**2*len(pool))][1]
                if self.done:
                    break
                score,sol = multi_run(self.data,self.ends,x,self.target,14,self.unit,int(rng.integers(1<<30)))
                if score >= self.target:
                    score = self.score(sol)
                self.report(score,sol)
                continue
            sel = self.initial(worker,t)
            base = min((self.size+2)**.65,max(2,self.n//12))
            tenure = max(1.,base*rng.uniform(.18,.72 if not worker else 1.2))
            scale = self.unit * ([.001,.38,1.2,2.4,.12,4.][(3*worker+t)%6])
            steps = int(max(130,min(500 if t < 2 else 2500, 36000000/self.work)))
            score,sol = screen_run(self.data,self.adj,self.ap,self.ends,sel,self.target,steps,
                                   float(tenure),float(scale),int(rng.integers(1<<30)))
            if score >= self.target:
                score = self.score(sol)
            self.report(score,sol)
