"""Stage geometry and drive model."""

import re

import numpy as np


def joints(path="/app/merlin.step"):
    with open(path) as f:
        entities = dict(re.findall(r"^#(\d+)=(.+);", f.read(), re.MULTILINE))

    def refs(key):
        return re.findall(r"#(\d+)", entities[key])

    result = np.zeros((2, 6, 3))
    for k, entity in entities.items():
        name = re.match(r"MANIFOLD_SOLID_BREP\('Ball([AB])(\d)'", entity)
        if name:
            (shell,) = refs(k)
            sphere = next(
                i
                for face in refs(shell)
                for i in refs(face)
                if entities[i].startswith("SPHERICAL_SURFACE")
            )
            position = refs(refs(sphere)[0])[0]
            result["AB".index(name[1]), int(name[2])] = np.fromstring(
                entities[position].split("(")[-1].split(")")[0], sep=","
            )
    result[1, :, 2] -= 210.0
    return result


def dot(x, y):
    return np.einsum("...i,...i->...", x, y)


def normalized(x):
    return x / np.sqrt(dot(x, x))[..., None]


def rotation(q):
    x, y, z, w = np.moveaxis(normalized(q), -1, 0)
    r = np.stack(
        [
            1 - 2 * (y * y + z * z),
            2 * (x * y - w * z),
            2 * (x * z + w * y),
            2 * (x * y + w * z),
            1 - 2 * (x * x + z * z),
            2 * (y * z - w * x),
            2 * (x * z - w * y),
            2 * (y * z + w * x),
            1 - 2 * (x * x + y * y),
        ],
        axis=-1,
    )
    return r.reshape(q.shape[:-1] + (3, 3))


class Model:
    """Flatten all world/leg pairs onto one axis.

    Each edge is one possible stroke, indexed by the two port choices.
    The artificial home station has index -1 and zero trim directions.
    """

    def __init__(self, d):
        self.d = d
        a, b = joints()
        ww = d["worlds"]
        self.nw = len(ww)
        self.A = (a + np.array([w["bed"] for w in ww])).reshape(-1, 3)
        self.B = (b + np.array([w["crown"] for w in ww])).reshape(-1, 3)
        self.lmin, self.lmax = np.tile(d["stroke"], (self.nw, 1)).T
        self.heat = np.tile(d["heat"], self.nw).astype(float)
        self.heat_scale = np.maximum(1.0e-5, self.heat)
        self.n0, self.n1 = map(len, d["banks"])
        self.n = self.n0 + self.n1
        self.axis = np.array([s["axis"] for bank in d["banks"] for s in bank] + [np.zeros((2, 3))])
        pp, qq, gg, ij = [], [], [], []
        self.edges = [[], []]
        offset = 0
        for k, bank in enumerate(d["banks"]):
            stops = [[d["home"]]] + [s["ports"] for s in bank] + [[d["home"]]]
            ids = [-1] + list(range(offset, offset + len(bank))) + [-1]
            offset += len(bank)
            for j, guard in enumerate(d["guards"][k]):
                nn, mm = len(stops[j]), len(stops[j + 1])
                e = np.arange(len(pp), len(pp) + nn * mm).reshape(nn, mm)
                self.edges[k].append(e)
                for p in stops[j]:
                    for q in stops[j + 1]:
                        pp.append(p)
                        qq.append(q)
                        gg.append(guard)
                        ij.append(ids[j : j + 2])
        self.p = np.array(pp, dtype=float)
        self.q = np.array(qq, dtype=float)
        self.p[:, 3:7] = normalized(self.p[:, 3:7])
        self.q[:, 3:7] = normalized(self.q[:, 3:7])
        self.g = np.array(gg, float)
        self.ij = np.array(ij)
        self.h = (self.p[:, 7] + self.q[:, 7]) / 2
        self.r = self.g[:, 6] + 8
        self.smooth = d["smooth"]
        self.strain = d["strain"]
        self.windows = np.array(d["windows"], float)
        modes = [m for w in ww for m in w["modes"]]
        world = [i for i, w in enumerate(ww) for m in w["modes"]]
        self.move = np.array([complex(-m["move"][0], m["move"][1]) for m in modes])
        self.rates = np.array([[complex(-a, b) for a, b in m["hold"]] for m in modes]).reshape(
            -1, 2
        )
        self.kick = np.array([complex(*m["kick"]) for m in modes])
        self.start = np.array([complex(*m["start"]) for m in modes])
        self.limit = np.array([m["limit"] for m in modes])
        self.weights = np.zeros((len(modes), len(self.A)))
        for i, (w, m) in enumerate(zip(world, modes)):
            self.weights[i, w * 6 : w * 6 + 6] = m["weights"]

    def indices(self, ports):
        return np.array(
            [
                edge[i, j]
                for bank, row in zip(self.edges, ports)
                for edge, i, j in zip(bank, [0] + row, row + [0])
            ]
        )

    def vectors(self, e, u, trim=None):
        p = self.p[e]
        q = self.q[e]
        x = p[:, :3]
        y = q[:, :3]
        if trim is not None:
            add = np.einsum("ij,ijk->ik", trim, self.axis[:-1])
            dxy = np.vstack((add, np.zeros(3)))[self.ij[e]]
            x = x + dxy[:, 0]
            y = y + dxy[:, 1]
        v = u[..., None]
        X = x[:, None, :] + (y - x)[:, None, :] * v
        R = rotation(p[:, None, 3:7] + (q - p)[:, None, 3:7] * v)
        L = self.B @ R.swapaxes(-1, -2) + X[..., None, :] - self.A
        return L

    def samples(self, e, u, trim=None):
        g = self.g[e]
        L = self.vectors(e, u, trim)
        H = g[:, None, :3] + (g[:, 3:6] - g[:, :3])[:, None, :] * u[..., None]
        H = H[..., None, :] - self.A
        length2 = dot(L, L)
        a = np.clip(dot(H, L) / length2, 0, 1)
        c = H - a[..., None] * L
        return np.sqrt(length2), np.sqrt(dot(c, c)) - self.r[e, None, None]

    def updates(self, e, trim=None):
        l = self.vectors(e, np.array([0.0, 0.5, 1.0]), trim)
        diff = np.diff(np.sqrt(dot(l, l)), axis=1)
        heat = (diff * diff).sum(axis=1) * (2 / self.h[e, None])
        kick = diff @ self.weights.T
        gain = np.exp(self.h[e, None] * (self.move[None, :] * 0.5))
        return heat, gain**2, gain * kick[:, 0] + kick[:, 1]

    def path_ports(self, path):
        k = 0
        result = []
        for edges in self.edges:
            row = []
            for table in edges[:-1]:
                row.append(int((path[k] - table[0, 0]) % table.shape[1]))
                k += 1
            k += 1
            result.append(row)
        return result

    def strain_matrix(self):
        q = np.eye(self.n) * (1.0 + 2 * self.smooth)
        i = np.arange(self.n - 1)
        i = i[i != self.n0 - 1]
        q[i, i + 1] = q[i + 1, i] = -self.smooth
        return np.kron(q, np.eye(2))
