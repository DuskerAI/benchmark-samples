"""Merlin geometry and the response of a bank of strokes."""
import re
import numpy as np


def centres():
    with open('/app/merlin.step') as fd:
        entities = dict(re.findall(r"^#(\d+)=(.*);", fd.read(), re.M))

    def link(i, which=0):
        return re.findall(r'#(\d+)', entities[i])[which]

    balls = np.empty((2, 6, 3))
    for i, definition in entities.items():
        m = re.match(r"MANIFOLD_SOLID_BREP\('Ball([AB])(\d)'", definition)
        if m:
            face = link(link(i))
            surface = link(face, -1)
            point = entities[link(link(surface))]
            xyz = re.search(r',\((.*?)\)', point)[1]
            balls[int(m[1] == 'B'), int(m[2])] = [float(x) for x in xyz.split(',')]
    balls[1, :, 2] -= 210.
    return balls


def dot(a, b):
    return np.einsum('...i,...i->...', a, b)


def rotate(q, vectors):
    # q has a final axis of length 4. vectors are row vectors here.
    q = q / np.sqrt(dot(q, q))[..., None]
    x, y, z, w = np.moveaxis(q, -1, 0)
    xx, yy, zz = x*x, y*y, z*z
    xy, xz, yz = x*y, x*z, y*z
    wx, wy, wz = w*x, w*y, w*z
    R = np.stack((1-2*(yy+zz), 2*(xy+wz), 2*(xz-wy),
                  2*(xy-wz), 1-2*(xx+zz), 2*(yz+wx),
                  2*(xz+wy), 2*(yz-wx), 1-2*(xx+yy)), -1)
    return vectors @ R.reshape(q.shape[:-1] + (3, 3))


def rate(r):
    return complex(-r[0], r[1])


class Station:
    def __init__(self, order):
        self.order = order
        self.windows = np.array(order['windows'], float)
        self.n0, self.n1 = [len(b) for b in order['banks']]
        self.n = self.n0 + self.n1
        self.dim = 2*self.n
        self.w = len(order['worlds'])
        self.nleg = 6*self.w
        a, b = centres()
        self.A = (a + np.array([w['bed'] for w in order['worlds']])).reshape(-1, 3)
        self.B = (b + np.array([w['crown'] for w in order['worlds']])).reshape(-1, 3)
        self.stroke = np.tile(np.array(order['stroke'], float), (self.w, 1))
        self.heat = np.tile(np.array(order['heat'], float), self.w)
        self.budget = order['strain']
        modes = [m for w in order['worlds'] for m in w['modes']]
        self.nm = len(modes)
        self.mw = np.repeat(np.arange(self.w), [len(w['modes']) for w in order['worlds']])
        self.weights = np.zeros((self.nm, self.nleg))
        if self.nm:
            self.weights[np.arange(self.nm)[:, None], 6*self.mw[:, None] + np.arange(6)] = [
                m['weights'] for m in modes]
        self.move = np.array([rate(m['move']) for m in modes], complex)
        self.start = np.array([complex(*m['start']) for m in modes], complex)
        self.kick = np.array([complex(*m['kick']) for m in modes], complex)
        self.r, self.t = [np.array([rate(m['hold'][i]) for m in modes], complex) for i in range(2)]
        self.limit = np.array([m['limit'] for m in modes])
        self.stations = order['banks'][0] + order['banks'][1]
        self.axes = np.array([st['axis'] for st in self.stations] + [np.zeros((2, 3))])
        self.from_ = np.r_[self.n, :self.n0, self.n, self.n0:self.n]
        self.to = np.r_[:self.n0, self.n, self.n0:self.n, self.n]
        self.guards = np.array(order['guards'][0] + order['guards'][1], float)
        self.ends = np.stack((self.from_, self.to), axis=1)
        diff = np.diff(np.eye(self.n+1)[self.ends, :self.n], axis=1).squeeze(axis=1)
        cost = np.eye(self.n) + order['smooth'] * (diff.T @ diff)
        self.M = np.kron(cost, np.eye(2))
        self.invcost = np.zeros((self.n+1, self.n+1))
        self.invcost[:self.n, :self.n] = np.linalg.inv(cost)

        # Assign an index to every possible edge, including those to and from home.
        self.index = []
        ports = [np.asarray(st['ports'], float) for st in self.stations] + [np.array([order['home']], float)]
        self.ports = ports
        src, dst, steps = [], [], []
        for j, (i, k) in enumerate(self.ends):
            q1, q2 = ports[i], ports[k]
            size = len(q1)*len(q2)
            self.index.append(np.arange(len(src), len(src)+size).reshape(len(q1), len(q2)))
            steps.extend([j]*size)
            src.extend(np.repeat(q1, len(q2), axis=0))
            dst.extend(np.tile(q2, (len(q1), 1)))
        poses = np.stack((src, dst), axis=1)
        self.X = poses[:, :, :3].copy()
        self.Q = poses[:, :, 3:7].copy()
        self.Q /= np.linalg.norm(self.Q, axis=2, keepdims=True)
        self.h = poses[:, :, 7].mean(axis=1)
        self.step = np.array(steps)
        self.edge_data()

    def leg_vectors(self, e, u):
        x, q = self.X[e], self.Q[e]
        u = np.asarray(u)[..., None]
        return ((1-u)*x[..., 0, :] + u*x[..., 1, :])[..., None, :] + rotate(
            (1-u)*q[..., 0, :] + u*q[..., 1, :], self.B) - self.A

    def edge_data(self):
        # Sample only to construct search features. Final feasibility uses
        # polynomial extremum checks, including between these samples.
        N = 40
        u = np.linspace(0., 1., N+1)
        e = np.arange(len(self.step))
        V = self.leg_vectors(e[:, None], u)
        L2 = dot(V, V)
        L = np.sqrt(L2)
        self.lvec = V[:, ::N//2].copy()
        dl = np.diff(L[:, ::N//2], axis=1)
        self.H = (2 / self.h[:, None]) * (dl[:, 0]**2 + dl[:, 1]**2)
        self.E = np.exp(self.h[:, None]*self.move*0.5)
        self.Z = (dl[:, 0] @ self.weights.T)*self.E + dl[:, 1] @ self.weights.T
        lo = (L-self.stroke[:, 0]).reshape(len(e), -1, 6).min(1)
        hi = (self.stroke[:, 1]-L).reshape(len(e), -1, 6).min(1)
        self.sl = np.concatenate((lo, hi), axis=-1)

        # Estimate the active probe/leg pair and refine u around its minimum.
        g = self.guards[self.step]
        P = (g[:, None, :3] + u[None, :, None]*(g[:, None, 3:6]-g[:, None, :3]))[:, :, None, :] - self.A
        y = (dot(P, V) / L2).clip(0., 1.)
        R = P - y[..., None]*V
        f = dot(R, R)
        k, i = np.divmod(f.reshape(len(e), -1).argmin(1), self.nleg)
        ip = k.clip(1, N-1)
        fp, fc, fn = f[e, ip-1, i], f[e, ip, i], f[e, ip+1, i]
        curvature = fp+fn-2*fc
        offset = (fp-fn)*.5/np.maximum(curvature, 1.e-13)
        u0 = np.where(curvature <= 0, k/N, (ip+offset.clip(-1, 1))/N)
        p0 = g[:, :3]-self.A[i]
        dp = g[:, 3:6]-g[:, :3]
        vv = self.leg_vectors(e, u0)[e, i]
        pp = p0 + u0[:, None]*dp
        y = (dot(pp, vv)/dot(vv, vv)).clip(0., 1.)
        R = pp - y[:, None]*vv
        D = np.sqrt(dot(R, R))
        self.cl = D-g[:, 6]-8.
        # Project the local normal into command space and the strain metric.
        ij = self.ends[self.step]
        grad = np.einsum('ei,ejki->ejk', -R*(y/np.maximum(D, 1.e-12))[:, None], self.axes[ij])
        grad *= np.stack((1-u0, u0), axis=1)[:, :, None]
        self.cgrad = grad
        inv = self.invcost[ij[:, :, None], ij[:, None, :]]
        self.cscale = np.sqrt(np.maximum(0., np.einsum('eik,eij,ejk->e', grad, inv, grad)))

    def response(self, edges, bank):
        """End of bank 0 or the state required just before bank 1."""
        z = np.broadcast_to(self.start, (len(edges), self.nm))
        if bank == 0:
            for i in edges.T:
                z = z*self.E[i]**2 + self.Z[i]
        else:
            z = np.zeros_like(z)
            for i in edges.T[::-1]:
                z = (z-self.Z[i]) / self.E[i]**2
        return z

    def program(self, edges, x, hold):
        p = [int(e-idx[0, 0]) % idx.shape[1]
             for idx, e in zip(self.index, edges)]
        trim = np.clip(x, -6., 6.).reshape(self.n, 2).tolist()
        return {'ports': [p[:self.n0], p[self.n0+1:-1]],
                'trim': [trim[:self.n0], trim[self.n0:]],
                'hold': np.clip(hold, *self.windows.T).tolist()}
