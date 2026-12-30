"""Group-quota robust threshold coverage."""
import threading
import time
import numpy as np
from numba import njit


@njit(nogil=True)
def overlaps(pairs, ptr, ind, present, limit):
    # Intersections for exact simultaneous swaps within each quota group.
    start = np.zeros(len(pairs)+1, np.int32)
    if limit < 0:
        return start, np.empty(0, np.int32)
    arr = np.empty(limit, np.int32)
    k = 0
    for b in range(len(pairs)):
        i, j = pairs[b, 0], pairs[b, 1]
        if ptr[i+1]-ptr[i] > ptr[j+1]-ptr[j]:
            i, j = j, i
        for p in range(ptr[i], ptr[i+1]):
            h = ind[p]
            if present[j, h]:
                arr[k] = h
                k += 1
        start[b+1] = k
    return start, arr[:k]


@njit
def toggle(i, sign, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix):
    # z = number of remaining distinctions minus the row threshold.
    pg = np.empty(16, np.int32)
    pl = np.empty(16, np.int32)
    for k in range(ptr[i], ptr[i+1]):
        h = ind[k]
        w = weight[h]
        change = 0
        for s in range(16):
            a = z[h, s]
            b = a+sign*live[i, s]
            z[h, s] = b
            ng = w*int(b == -1)
            nl = w*int(b == 0)
            pg[s] = ng-w*int(a == -1)
            pl[s] = nl-w*int(a == 0)
            fix[h, s] = nl-ng
            score[s] += w*(int(b >= 0)-int(a >= 0))
            change |= (pg[s]|pl[s])
        if change:
            for u in range(row[h], row[h+1]):
                j = tests[u]
                for s in range(16):
                    gain[j, s] += pg[s]
                    loss[j, s] += pl[s]


@njit(nogil=True)
def tabu(pairs, commonpos, common, ptr, ind, row, tests, live, weight, threshold,
         start, worlds, steps, seed, mode, tenure, target):
    np.random.seed(seed)
    n = len(start)
    on = start.copy()
    m = len(weight)
    score = np.zeros(16, np.int32)
    gain = np.zeros((n, 16), np.int32)
    loss = np.zeros((n, 16), np.int32)
    fix = np.zeros((m, 16), np.int32)
    z = np.empty((m, 16), np.int32)
    for h in range(m):
        w = weight[h]
        z[h, :] = -threshold[h]
        for u in range(row[h], row[h+1]):
            i = tests[u]
            if on[i]:
                for s in range(16):
                    z[h, s] += live[i, s]
        for s in range(16):
            score[s] += w*int(z[h, s] >= 0)
            fix[h, s] = w*(int(z[h, s] == 0)-int(z[h, s] == -1))
        for u in range(row[h], row[h+1]):
            i = tests[u]
            for s in range(16):
                gain[i, s] += w*int(z[h, s] == -1)
                loss[i, s] += w*int(z[h, s] == 0)
    best = score[:worlds].min()
    sol = on.copy()
    until = np.zeros(n, np.int32)
    corr = np.empty(16, np.int32)
    priority = np.zeros(16, np.float64)
    lengths = len(pairs)
    # Estimate the natural scale of marginal changes in this instance.
    scale = max(1., (gain.sum()+loss.sum())/(16.*n))
    patience = 0
    temperature = scale*(.22+.84*np.random.random())
    # Mode 4 tries two exchanges together near an elite solution. Rank
    # promising first moves, then measure every second move exactly in
    # the temporary selection, even when the first one was a loss.
    probing = mode == 4
    merit_list = np.empty(lengths, np.float64)
    trial = np.empty(lengths, np.int64)
    ntrial = 0
    pulled, added = -1, -1
    for it in range(1, steps+1):
        if best >= target or not lengths:
            break
        if probing and ntrial and pulled < 0:
            ntrial -= 1
            h = trial[ntrial]
            i, j = pairs[h, 0], pairs[h, 1]
            if on[j]:
                i, j = j, i
            pulled, added = i, j
            toggle(i, -1, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix)
            toggle(j, 1, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix)
            on[i], on[j] = False, True
        if probing and pulled < 0:
            merit_list[:] = -1.e50
        worst = score[:worlds].min()
        patience += 1
        for s in range(worlds):
            priority[s] = .966*priority[s]+.034*(score[s] == worst)
        # Mix exact max-min ascent with a smoothed minimum to escape
        # plateaus and find moves which balance two or more tight outages.
        tau = 0.
        mix = 1.e-7
        bias = 0.
        if mode:
            tau = scale*(.055+np.random.random()*.27)
            mix = .5
            if mode == 5:
                # Cool a log-sum-exp approximation to the guaranteed yield.
                tau = max(.01, temperature*(.045+(1.-it/steps)**2))
            elif mode == 6:
                bias = .64+np.random.random()*.38
                mix = .07
            elif mode == 2:
                bias = np.random.random()*.48
                mix = .15
            elif mode == 3:
                mix = .25+np.random.random()*1.5
                tau = scale*.45
        if mode and (it%13 == 0 or it > steps-18):
            mix, bias = 1.e-7, 0.
        high, asp = -1.e80, -1.e80
        bi, bj, ai, aj = -1, -1, -1, -1
        begin = 0
        scan = lengths
        if lengths > 18000:
            begin = np.random.randint(lengths)
            scan = 10000
        for a in range(begin, begin+scan):
            k = a if a < lengths else a-lengths
            i, j = pairs[k, 0], pairs[k, 1]
            if on[i] == on[j]:
                continue
            if not on[i]:
                i, j = j, i
            for s in range(16):
                corr[s] = 0
            for u in range(commonpos[k], commonpos[k+1]):
                h = common[u]
                for s in range(16):
                    corr[s] += fix[h, s]
            mn = 1<<30
            for s in range(16):
                # A shared row cannot change if both tests survive.
                v = score[s]-loss[i, s]*live[i, s]+gain[j, s]*live[j, s]+corr[s]*live[i, s]*live[j, s]
                corr[s] = v
            for s in range(worlds):
                mn = min(mn, corr[s])
            blocked = until[i] > it or until[j] > it
            if blocked and mn <= best and bi >= 0:
                continue
            extra = 0.
            if mode == 5 and it <= steps-12:
                for s in range(worlds):
                    extra += np.exp((mn-corr[s])/tau)
                val = mn-tau*np.log(extra)
                extra = 1./extra
            else:
                for s in range(worlds):
                    delta = corr[s]-mn
                    if tau > 0:
                        extra += mix*min(tau, delta)/worlds
                    else:
                        extra += mix*delta
                    extra += bias*priority[s]*delta
                val = mn+extra
            if probing and pulled < 0:
                merit_list[k] = val
            if mn > best:
                merit = mn + min(.99999, extra*1.e-5)
                if merit > asp:
                    asp, ai, aj = merit, i, j
            if blocked:
                val -= 1.e10
            if val > high:
                high, bi, bj = val, i, j
        if ai >= 0:
            bi, bj = ai, aj
        if bi < 0:
            continue
        if probing:
            if ai < 0:
                if pulled >= 0:
                    toggle(added, -1, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix)
                    toggle(pulled, 1, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix)
                    on[added], on[pulled] = False, True
                    pulled, added = -1, -1
                    if not ntrial:
                        break
                else:
                    ranked = np.argsort(merit_list)
                    ntrial = 0
                    for ix in range(lengths):
                        h = ranked[ix]
                        if merit_list[h] > -1.e40:
                            trial[ntrial] = h
                            ntrial += 1
                    if not ntrial:
                        break
                continue
            pulled, added, ntrial = -1, -1, 0
        if mode < 4 and patience > max(30, tenure*8) and np.random.random() < .25:
            k = np.random.randint(lengths)
            i, j = pairs[k, 0], pairs[k, 1]
            if on[i] != on[j]:
                bi, bj = (i, j) if on[i] else (j, i)
        toggle(bi, -1, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix)
        toggle(bj, 1, ptr, ind, row, tests, live, weight, z, score, gain, loss, fix)
        on[bi], on[bj] = False, True
        if not probing:
            until[bi] = it+2+np.random.randint(tenure)
            until[bj] = it+2+np.random.randint(max(1, tenure//2))
        now = score[:worlds].min()
        if now > best:
            best = now
            sol[:] = on
            patience = 0
    return best, sol


def csr(rows):
    ptr = np.zeros(len(rows)+1, dtype=np.int32)
    ptr[1:] = np.cumsum([len(r) for r in rows])
    return ptr, np.asarray([x for r in rows for x in r], dtype=np.int32)


class Solver:
    def __init__(self, o, seed):
        self.lock = threading.Lock()
        self.rng = [np.random.default_rng(seed+i) for i in range(2)]
        self.archive = []
        self.target = o["target"]
        n = self.n = len(o["groups"])
        groups = np.asarray(o["groups"])
        self.groups = [(np.flatnonzero(groups == g), k) for g, k in enumerate(o["quota"])]
        losses = set(map(frozenset, o["losses"]))
        lost = [s for s in losses if not any(s < t for t in losses)]
        self.worlds = len(lost)
        live = np.ones((n, 16), dtype=np.int32)
        for i, s in enumerate(lost):
            live[list(s), i] = 0
        for i in range(len(lost), 16):
            live[:, i] = live[:, i%len(lost)]
        m = len(o["pairs"])
        weight = np.array([p[0] for p in o["pairs"]], np.int32)
        threshold = np.array([p[1] for p in o["pairs"]], np.int32)
        row, tests = csr([a[2] for a in o["pairs"]])
        membership = np.zeros((n, m), np.bool_)
        membership[tests, np.repeat(np.arange(m), np.diff(row))] = True
        ptr, ind = csr([np.flatnonzero(a) for a in membership])
        pairs = []
        length = 0
        self.size = 0
        for g, k in self.groups:
            if 0 < k < len(g):
                self.size += min(k, len(g)-k)
                pairs.extend((i, j) for b, i in enumerate(g) for j in g[:b])
                a = membership[g].sum(axis=0)
                length += int((a*(a-1)).sum()//2)
        pairs = np.asarray(pairs, np.int32).reshape((-1, 2))
        if len(pairs):
            self.rng[0].shuffle(pairs)
        commonpos, common = overlaps(pairs, ptr, ind, membership, length if length <= 12000000 else -1)
        self.data = pairs, commonpos, common, ptr, ind, row, tests, live, weight, threshold
        prob = max(.001, sum(o["quota"])/max(n, 1))*live[:, :len(lost)].mean(1)
        mu = membership.T@prob
        # Prefer tests likely to be pivotal, with some outage diversification.
        merit = membership@(weight*np.exp(-.5*(mu-threshold+.5)**2/np.maximum(1., mu*.8)))
        self.merit = merit*live[:, :len(lost)].mean(1)
        self.initial = [int(i) for g, k in self.groups for i in g[np.argsort(-self.merit[g])[:k]]]
        self.steps = [max(80, min(2000, 7500000//max(1, len(pairs)+length//4+len(ind)//5)))]*2

    def step(self, slot, attempt, deadline):
        rng = self.rng[slot]
        with self.lock:
            archive = self.archive[:]
        if attempt == 0:
            p = np.zeros(self.n, np.bool_)
            p[self.initial] = True
        else:
            z = rng.random(self.n)
            if archive and rng.random() < .82:
                a = archive[int(rng.random()**2*len(archive))][1]
                b = archive[int(rng.integers(len(archive)))][1]
                z += (.42+rng.random()*.6)*a+(.2+rng.random()*.34)*b
            elif attempt%2:
                z += self.merit/max(1., self.merit.mean())*rng.random()
            p = np.zeros(self.n, np.bool_)
            for g, k in self.groups:
                p[g[np.argsort(-z[g])[:k]]] = True
        steps = self.steps[slot]
        mode = [1, 0, 2, 3, 4, 5, 6, 2, 4, 5, 3, 6][attempt%12]
        if mode == 4:
            if archive and self.size > 3 and len(self.data[2]):
                p = archive[0 if attempt%12 == 4 else int(rng.random()**2*len(archive))][1]
                steps = max(20, int(steps*.66))
            else:
                mode = 2
        if mode == 5:
            steps = max(30, int(steps*.64))
        tenure = max(1, int((.5+rng.random()*2.4)*self.size**.5))
        t = time.monotonic()
        result, sol = tabu(*self.data, p, self.worlds, steps, int(rng.integers(1<<30)), mode, tenure, self.target)
        elapsed = time.monotonic()-t
        if result < self.target and elapsed < 2. and mode not in (4, 5):
            self.steps[slot] = max(20, min(30000, int(steps*min(4., .42/max(.0001, elapsed)))))
        with self.lock:
            if not any(v == result and np.array_equal(q, sol) for v, q in self.archive):
                self.archive.append((result, sol))
                self.archive.sort(key=lambda x:-x[0])
                del self.archive[25:]
        return np.flatnonzero(sol) if not archive or result > archive[0][0] or result >= self.target else None
