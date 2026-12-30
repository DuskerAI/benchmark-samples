"""Motion compiler: STEP geometry, modal transfer and fixed-route derivatives."""
import numpy as np
from rig import datums


def dot(x, y):
    return (x*y).sum(axis=-1)


def normalize(x):
    return x/np.linalg.norm(x, axis=-1, keepdims=True)


def rotate(q, b):
    v = q[..., :3]
    return b+2*np.cross(v, np.cross(v, b)+q[..., 3:4]*b)


def rates(pairs):
    d, w = np.moveaxis(np.asarray(pairs), -1, 0)
    return -d+1j*w


def phasors(pairs):
    return np.asarray([complex(*p) for p in pairs])


def stops(rows):
    a = np.array(rows, float)
    a[:, 3:7] = normalize(a[:, 3:7])
    return a


class Machine:
    def __init__(self, run, step):
        a, b = datums(step)
        self.run = run
        worlds = run['worlds']
        self.a = a + np.array([w['bed'] for w in worlds])
        self.b = b + np.array([w['crown'] for w in worlds])
        modes = [(i, m) for i, w in enumerate(worlds) for m in w['modes']]
        self.weights = np.zeros((len(modes), len(worlds)*6))
        for row, (i, m) in zip(self.weights, modes):
            row[6*i:6*i+6] = m['weights']
        self.start = phasors([m['start'] for _, m in modes])
        self.kick = phasors([m['kick'] for _, m in modes])
        self.move = rates([m['move'] for _, m in modes])
        self.hold = rates([m['hold'] for _, m in modes])
        self.limit = np.array([m['limit'] for _, m in modes])
        self.heat = np.array(run['heat'])
        self.low, self.high = np.array(run['stroke']).T
        self.windows = np.array(run['windows'])
        self.guards = np.vstack(run['guards'])
        home = stops([run['home']])
        self.nodes = [[home, *(stops(st['ports']) for st in bank), home] for bank in run['banks']]
        self.sizes = [len(bank)-2 for bank in self.nodes]
        self.dim = 2*sum(self.sizes)+2
        # Linear map from the common trim variables to the ends of each stroke.
        self.adjust = []
        self.cost = np.diag([1.]*(self.dim-2)+[0., 0.])
        index = 0
        for bank in run['banks']:
            d = np.zeros((len(bank)+2, 3, self.dim))
            cmds = np.zeros((len(bank)+2, 2, self.dim))
            for j, st in enumerate(bank, 1):
                d[j, :, index:index+2] = np.array(st['axis']).T
                cmds[j, :, index:index+2] = np.eye(2)
                index += 2
            slope = np.diff(cmds, axis=0).reshape(-1, self.dim)
            self.cost += run['smooth'] * (slope.T @ slope)
            self.adjust.extend(zip(d[:-1], d[1:]))
        self.adjust = np.array(self.adjust)

    def legs(self, p, q, u):
        # p,q: [E,8], u: [samples]. Shape is [E,samples,world,leg,xyz].
        sample = p[:, None, :7]+(q-p)[:, None, :7]*u[:, None]
        orient = normalize(sample[..., 3:7])[:, :, None, None, :]
        return sample[:, :, None, None, :3]+rotate(orient, self.b)-self.a

    def edge_maps(self, bank):
        for a, b in zip(bank, bank[1:]):
            p = np.repeat(a, len(b), 0)
            q = np.tile(b, (len(a), 1))
            u = self.legs(p, q, np.array([0., .5, 1.]))
            length = np.linalg.norm(u, axis=-1).reshape(len(p), 3, -1)
            impulse = np.diff(length, axis=1) @ self.weights.T
            gain = np.exp((p[:, 7:]+q[:, 7:])*.25*self.move)
            shape = (len(a), len(b), -1)
            yield (gain**2).reshape(shape), (gain*impulse[:, 0]+impulse[:, 1]).reshape(shape)

    def program(self, ports, x):
        split = 2*self.sizes[0]
        return dict(ports=[list(map(int, side)) for side in ports],
                    trim=[v.reshape(-1, 2).tolist() for v in (x[:split], x[split:-2])],
                    hold=x[-2:].tolist())


class Route:
    """Both motion banks are fixed. Only the trim sliders and two clocks remain."""
    def __init__(self, machine, ports):
        self.m = m = machine
        self.ports = ports
        positions = [np.array([node[i] for node, i in zip(bank, [0, *path, 0])])
                     for bank, path in zip(m.nodes, ports)]
        self.p = np.vstack([p[:-1] for p in positions])
        self.q = np.vstack([p[1:] for p in positions])
        sample = np.array([0., .5, 1.])
        self.u = m.legs(self.p, self.q, sample)
        self.du = np.einsum('ij,ejkd->eikd', np.array([1-sample, sample]).T, m.adjust)
        self.dt = (self.p[:, 7]+self.q[:, 7])/4
        self.parts = []
        for dt in np.split(self.dt.repeat(2), [2*(m.sizes[0]+1)]):
            remaining = dt.sum()-np.cumsum(dt)
            gain = np.exp(dt.sum()*m.move)
            coeff = (np.exp(m.move[:, None, None]*remaining[:, None])*m.weights[:, None]).reshape(len(gain), -1)
            self.parts.append((gain, coeff))
        self.cut = self.parts[0][1].shape[1]

    def calc(self, x):
        m = self.m
        u = self.u+(self.du@x)[:, :, None, None, :]
        length = np.linalg.norm(u, axis=-1)
        dl = np.einsum('eswli,esij->eswlj', u/length[..., None], self.du)
        delta = np.diff(length, axis=1)
        dd = np.diff(dl, axis=1)
        speed = delta/self.dt[:, None, None, None]
        heat = (delta*speed).sum((0, 1))
        dh = 2*np.einsum('eswl,eswlj->wlj', speed, dd)
        v, dv = delta.ravel(), dd.reshape(-1, m.dim)
        (g, a), (h, b) = self.parts
        left = g*m.start+a@v[:self.cut]
        right = b@v[self.cut:]
        e, f = np.exp(m.hold*x[-2:]).T
        z = h*f*(e*left+m.kick)+right
        dz = ((h*f*e)[:, None]*(a@dv[:self.cut])+b@dv[self.cut:])
        dz[:, -2] = h*f*e*left*m.hold[:, 0]
        dz[:, -1] = (z-right)*m.hold[:, 1]
        return z, dz, heat, dh
