"""Rank complete paths through each layered port graph and join the banks."""
import numpy as np
from scipy.spatial import cKDTree


def features(D):
    # The examples have both grazing and widely separated probes. Prefer
    # paths consistent with one of these populations. This is only a search
    # prior, and plays no part in deciding success.
    sd = np.sqrt(D.budget / max(1, D.dim))
    scale = np.hypot(1.30 * sd * D.cscale, .015)
    tight = (D.cl-.013)/scale
    broad = (D.cl-D.cl.clip(1.5, 9.0))/scale
    clipped = D.guards[D.step, -1] <= 1.00001
    broad[clipped] = np.minimum(D.cl[clipped]-.2, 0.) / scale[clipped]
    narrow = abs(tight) < abs(broad)
    cost = np.minimum(tight**2, broad**2)
    # Include a one-sided estimate of the effort needed for the stroke.
    slscale = np.hypot(np.sqrt(D.invcost[D.ends[D.step], D.ends[D.step]].max(1))*sd, 0.015)
    cost += .45*(np.minimum(D.sl.min(1), 0)/slscale)**2
    return cost, narrow


def best_indices(v, n):
    if len(v) > n:
        return np.argpartition(v, n)[:n]
    return np.arange(len(v))


class Graph:
    """Group nearly identical ports for the initial two-bank search."""
    def __init__(self, D, group=True):
        self.options = []
        self.index = []
        self.local = []
        spread = 0.
        for st in D.ports:
            orientation = st[:, 3:7]/np.linalg.norm(st[:, 3:7], axis=1)[:, None]
            groups = []
            for i, q in enumerate(st):
                for g in groups:
                    p = st[g[0]]
                    dist = (np.linalg.norm(q[:3]-p[:3]) +
                            160*np.linalg.norm(orientation[i]-orientation[g[0]]) + 550*abs(q[7]-p[7]))
                    if group and dist < 2.3 and abs(q[7]-p[7]) < .0015:
                        g.append(i)
                        spread += (dist*.5)**2
                        break
                else:
                    groups.append([i])
            self.options.append(groups)
        self.spread = np.sqrt(spread/(max(1, D.n)*2.5))
        self.cost, self.narrow = features(D)
        self.sl, self.H, self.E, self.Z, self.h = [getattr(D, name).copy() for name in ('sl','H','E','Z','h')]
        for (i, k), ids in zip(D.ends, D.index):
            prev, nxt = self.options[i], self.options[k]
            idx = np.empty((len(prev), len(nxt)), int)
            for a, u in enumerate(prev):
                for b, v in enumerate(nxt):
                    e = ids[u[0], v[0]]
                    idx[a, b] = e
                    if len(u)*len(v) == 1:
                        continue
                    choices = ids[np.ix_(u, v)].ravel()
                    costs = self.cost[choices]
                    best = choices[costs.argmin()]
                    self.cost[e] = costs.min() + .2*np.minimum(costs-costs.min(), 4).mean()
                    self.narrow[e] = self.narrow[best]
                    for table in self.sl, self.H, self.E, self.Z, self.h:
                        table[e] = table[choices].mean(axis=0)
            self.index.append(idx)
            self.local.append({int(e): nxt[j] for row in idx for j, e in enumerate(row)})

    def expand(self, D, edges, bank):
        ab = 0 if bank == 0 else D.n0+1
        idx = D.index[ab:ab+len(edges)]
        lists = [self.local[ab+i][int(e)] for i, e in enumerate(edges)]
        p = np.zeros((1, 0), np.int16)
        prev = np.zeros(1, int)
        for options, ix in zip(lists, idx):
            new = np.tile(options, len(prev))
            p = np.column_stack((np.repeat(p, len(options), axis=0),
                                 ix[np.repeat(prev, len(options)), new].astype(np.int16)))
            prev = new
        return p


class Paths:
    def __init__(self, D, bank, G, allowance=20., cap=250000):
        cost, narrow = G.cost, G.narrow
        self.spread = G.spread
        layers = G.index[:D.n0+1] if bank == 0 else G.index[D.n0+1:]
        # Suffix shortest-path costs permit pruning without a greedy choice
        # of the next port.
        suffix = [np.zeros(1)]
        for ids in layers[::-1]:
            suffix.append(np.min(cost[ids] + suffix[-1], axis=1))
        threshold = suffix.pop()[0] + allowance
        loss = np.zeros(1)
        prev = np.zeros(1, int)
        edges = np.empty((1, 0), np.int16)
        for ids in layers:
            opt = ids[prev]
            raw = cost[opt] + loss[:, None]
            val = raw + suffix.pop()
            ii, jj = np.nonzero(val <= threshold)
            if len(ii) > cap:
                k = best_indices(val[ii, jj], cap)
                ii, jj = ii[k], jj[k]
            loss, prev = raw[ii, jj], jj
            edges = np.column_stack((edges[ii], opt[ii, jj].astype(np.int16)))
        self.edges = edges
        self.loss = loss
        self.tight = narrow[edges].sum(axis=1)
        self.sl = np.full((len(edges), 12), np.inf)
        self.H = np.zeros((len(edges), D.nleg))
        for e in edges.T:
            np.minimum(self.sl, G.sl[e], out=self.sl)
            self.H += G.H[e]
        self.H /= np.maximum(D.heat, 1.e-4)
        self.temp = self.H.reshape(len(edges), -1, 6).max(axis=1)
        self.time = G.h[edges].sum(1)
        self.z = np.zeros((len(edges), D.nm), complex)
        if bank == 0:
            self.z[:] = D.start
            for i in edges.T:
                self.z = self.z*G.E[i]**2 + G.Z[i]
        else:
            for i in edges.T[::-1]:
                self.z = (self.z-G.Z[i]) / G.E[i]**2
        self.amp = abs(self.z)


def pair_score(D, P, Q, ii, jj, general=False):
    x = np.minimum(P.sl[ii], Q.sl[jj])
    y = (P.H[ii] + Q.H[jj]).reshape(-1, D.w, 6).max(axis=1)
    sdev = np.sqrt(D.budget/max(1, D.dim)/(1+1.55*D.order['smooth']))
    sdev = np.hypot(sdev, P.spread)
    sig = np.hypot(sdev*1.16, .036)
    # Relative heat sensitivity falls with the square root of total heat.
    heat_sig = np.hypot(sdev * 4.6/np.sqrt(np.maximum(D.heat[:6], 1.e-4)), .005)
    if general:
        return (P.loss[ii] + Q.loss[jj] + np.sum((np.minimum(x, 0.)/sig)**2, axis=1)
                + np.sum((np.maximum(y-1., 0.)/heat_sig)**2, axis=1))
    near = ((x-.014)/sig)**2
    far = ((x-x.clip(4., 16.))/sig)**2
    nc = (near < far).sum(1)
    cost_l = np.minimum(near, far).sum(1) + 7*abs(nc-2)
    near = ((y-1.)/heat_sig)**2
    far = ((y-y.clip(.685, .93))/heat_sig)**2
    nh = (near < far).sum(1)
    cost_h = np.minimum(near, far).sum(1) + 5*abs(nh-2)
    ng = P.tight[ii]+Q.tight[jj]
    cost_g = P.loss[ii] + Q.loss[jj] + 4*abs(ng-(D.n+2)//4)
    return cost_g + cost_l + cost_h

def pair_indices(D, P, Q, width=.235, chunk=50000, stop=None):
    # Find paths for which the six heat totals are mutually compatible.
    # The broad initial box uses bank maxima. Recompute maximum over worlds
    # after adding the heat vectors in pair_score.
    n, m = len(P.edges), len(Q.edges)
    center = .858 if width < .5 else .70
    if n*m > 25000000 and width <= .33:
        # On large graphs make the first pass over pairs with the typical
        # number of close probe passes. Expand that range on a later pass.
        target = (D.n+2)//4
        delta = 0 if width < .3 else 2
        allowance = 14. if width < .3 else 50.
        buckets = []
        for k in np.unique(P.tight):
            u = np.flatnonzero((P.tight == k) & (P.loss < P.loss.min()+allowance))
            v = np.flatnonzero((abs(Q.tight+k-target) <= delta) & (Q.loss < Q.loss.min()+allowance))
            if len(u) and len(v):
                buckets.append((u, v))
        buckets.sort(key=lambda uv: len(uv[0])*len(uv[1]))
    else:
        buckets = [(np.arange(n), np.arange(m))]
    for u, v in buckets:
        if stop is not None and stop():
            return
        # Query the smaller set, starting with the most promising paths.
        reverse = len(u)>len(v)
        if reverse:
            u, v = v, u
            A, B = Q, P
        else:
            A, B = P, Q
        u = u[A.loss[u].argsort()]
        tree = cKDTree(B.temp[v])
        batch = min(1024, max(4, 700000//len(v)))
        for first in range(0, len(u), batch):
            if stop is not None and stop():
                return
            rows = u[first:first+batch]
            neighbors = tree.query_ball_point(center-A.temp[rows], width, p=np.inf, return_sorted=False)
            lengths = np.fromiter(map(len, neighbors), int, count=len(neighbors))
            if lengths.sum() == 0:
                continue
            ii = np.repeat(rows, lengths)
            jj = v[np.concatenate(neighbors, dtype=np.intp, casting='unsafe')]
            if reverse:
                ii, jj = jj, ii
            for k in range(0, len(ii), chunk):
                yield ii[k:k+chunk], jj[k:k+chunk]


def triangle_score(D, P, Q, i, j):
    # The hold equation is A exp(r s) + K = B exp(-t v).
    # Even with arbitrary phases its three magnitudes must form a triangle.
    a, b = P.amp[i], Q.amp[j]
    ak, bk = np.exp(D.r.real[:, None] * D.windows[0]), np.exp(-D.t.real[:, None] * D.windows[1])
    c = abs(D.kick)
    a0, a1 = a*ak.min(1), a*ak.max(1)
    b0, b1 = b*bk.min(1), b*bk.max(1)
    gap = np.maximum.reduce([a0-b1-c, b0-a1-c, c-a1-b1])
    late = np.maximum(1, bk.max(1))
    uncertainty = (.5 + D.limit * 1.5 + .32*np.sqrt(D.budget) + P.spread*2.5) * late
    return np.sum((np.maximum(gap, 0.)/uncertainty)**2, axis=1)


def joined(D, P, Q, width=.235, maxpairs=60000, stop=None):
    top = np.empty((3, 0))
    for a, b in pair_indices(D, P, Q, width, stop=stop):
        cost = pair_score(D, P, Q, a, b, general=width >= .5)
        # Reserve the more expensive tests for broadly compatible strokes.
        keep = np.flatnonzero(cost <= max(70., cost.min()+40.))
        u, v = a[keep], b[keep]
        score = cost[keep] + triangle_score(D, P, Q, u, v)
        top = np.concatenate([top, np.stack((score, u, v))], axis=1)
        if top.shape[1] > 2*maxpairs:
            top = top[:, best_indices(top[0], maxpairs)]
        if stop is not None and stop():
            break
    score, u, v = top[:, top[0].argsort()[:maxpairs]]
    return score, u.astype(int), v.astype(int)
