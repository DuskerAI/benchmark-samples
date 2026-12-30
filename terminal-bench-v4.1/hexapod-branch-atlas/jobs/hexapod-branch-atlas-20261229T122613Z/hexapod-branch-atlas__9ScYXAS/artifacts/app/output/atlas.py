"""Merlin double sweep motion compiler.

Each possible pair of consecutive ports is a graph edge. The two paths
can be scored separately until their heat totals and mode states meet
at the latch. The discrete and timer searches supply starting points
for constrained optimization. Only examine() accepts a final program.
"""

import json
import re
import signal
import sys
import time

import numpy as np
from choices import expand_choices, rank_times, real, vibration_fit
from refine import Route, check_motion, contacts, dot, norm, sample_geometry
from search import Geometry, candidates, make_groups, mode_scale
from timers import time_search


def get_joints():
    with open("/app/merlin.step") as f:
        entities = dict(re.findall(r"^#(\d+)=(.+);", f.read(), re.MULTILINE))

    def references(expr):
        return re.findall(r"#(\d+)", expr)

    balls = {}
    for node in entities.values():
        m = re.match(r"MANIFOLD_SOLID_BREP\('Ball([AB]\d)'", node)
        if m:
            shell = entities[references(node)[0]]
            for face in references(shell):
                surf = entities[references(entities[face])[-1]]
                if surf.startswith("SPHERICAL_SURFACE"):
                    frame = entities[references(surf)[0]]
                    point = entities[references(frame)[0]]
                    balls[m[1]] = list(map(float, point.split("(")[-1].split(")")[0].split(",")))
                    break
    return np.array([[balls[k + str(i)] for i in range(6)] for k in "AB"])


def rotate(q, b):
    v = q[..., :3]
    c = np.cross(v, b)
    return b + (2 / dot(q, q))[..., None] * (q[..., 3:] * c + np.cross(v, c))


class Order:
    """Per-edge kinematics before trim.

    The leg index runs through all six legs of each world in turn.
    I and J index the two stations of an edge, with n reserved for
    the untrimmed home. LE holds the start, midpoint and end vectors.
    """

    def __init__(self, d):
        a, b = get_joints()
        self.A = a + np.array([w["bed"] for w in d["worlds"]])
        self.B = b - [0, 0, 210] + np.array([w["crown"] for w in d["worlds"]])
        self.nw = len(self.A)
        self.nl = self.nw * 6
        self.A = self.A.reshape(-1, 3)
        self.B = self.B.reshape(-1, 3)
        self.stroke = np.tile(d["stroke"], (self.nw, 1))
        self.heat = np.tile(d["heat"], self.nw)
        self.smooth = d["smooth"]
        self.strain = d["strain"]
        self.windows = np.array(d["windows"], float)
        self.ns = list(map(len, d["banks"]))
        self.n = sum(self.ns)
        self.axes = np.array([x["axis"] for bank in d["banks"] for x in bank] + [[[0.0] * 3] * 2])
        self.first = self.ns[0] + 1
        self.edges = []
        P, Q, G, I, J = [], [], [], [], []
        for b, bank in enumerate(d["banks"]):
            blocks = []
            ports = [[d["home"]]] + [x["ports"] for x in bank] + [[d["home"]]]
            for i, g in enumerate(d["guards"][b]):
                p, q = ports[i : i + 2]
                e = np.arange(len(p) * len(q)).reshape(len(p), len(q)) + len(G)
                blocks.append(e)
                for start in p:
                    for end in q:
                        P.append(start)
                        Q.append(end)
                        G.append(g)
                        I.append(sum(self.ns[:b]) + i - 1 if i else self.n)
                        J.append(sum(self.ns[:b]) + i if i < len(bank) else self.n)
            self.edges.append(blocks)
        self.P, self.Q, self.G = (np.array(x, float) for x in (P, Q, G))
        self.I, self.J = np.array(I), np.array(J)
        for p in (self.P, self.Q):
            p[:, 3:7] /= norm(p[:, 3:7])[:, None]
        self.h = (self.P[:, 7] + self.Q[:, 7]) / 2
        self.r = self.G[:, 6] + 8
        self.e = np.arange(len(G))
        self.LE = np.stack([self.leg(self.e, u) for u in (0, 0.5, 1)], axis=1)
        length = norm(self.LE)
        self.delta = np.diff(length, axis=1)
        self.H = (self.delta**2).sum(1) * (2 / self.h[:, None])
        modes = [(i, m) for i, w in enumerate(d["worlds"]) for m in w["modes"]]
        self.nm = len(modes)
        self.weights = np.zeros((self.nl, self.nm))
        for a, (i, m) in enumerate(modes):
            self.weights[6 * i : 6 * i + 6, a] = m["weights"]
        self.limit = np.array([m["limit"] for i, m in modes])
        self.start = np.array([complex(*m["start"]) for i, m in modes])
        self.kick = np.array([complex(*m["kick"]) for i, m in modes])
        self.rate = np.array([complex(-r, omega) for i, m in modes for r, omega in [m["move"]]])
        self.hrate = np.array(
            [complex(-r, omega) for i, m in modes for r, omega in m["hold"]]
        ).reshape(-1, 2)
        self.f = np.exp(self.rate * (0.5 * self.h[:, None]))
        self.madd = self.f * (self.delta[:, 0] @ self.weights) + self.delta[:, 1] @ self.weights

    def leg(self, e, u):
        p, q = self.P[e, :7], self.Q[e, :7]
        x = p + (q - p) * u
        return x[..., None, :3] - self.A + rotate(x[..., None, 3:7], self.B)

    def ids(self, ports):
        return np.array(
            [
                a[i, j]
                for edges, bank in zip(self.edges, ports)
                for a, i, j in zip(edges, [0] + list(bank), list(bank) + [0])
            ]
        )

    def move(self, ids):
        z = self.start
        for i in ids[: self.first]:
            z = self.f[i] ** 2 * z + self.madd[i]
        z2 = 0
        trans = 1
        for i in ids[self.first :]:
            trans = self.f[i] ** 2 * trans
            z2 = self.f[i] ** 2 * z2 + self.madd[i]
        return z * trans, self.kick * trans, z2


class Compiler:
    def __init__(self, o):
        self.o = o
        self.best = None
        self.score = np.inf
        self.tested = set()
        self.tried = set()
        self.queue = []
        make_groups(o)
        self.g = Geometry(o)
        ids = o.ids([[0] * n for n in o.ns])
        self.best = self.program(ids, np.r_[np.zeros(2 * o.n), o.windows.mean(1)])

    def program(self, ids, x):
        o = self.o
        ports = o.port[ids].tolist()
        trim = x[:-2].reshape(-1, 2).tolist()
        n = o.ns[0]
        return {
            "ports": [ports[:n], ports[n + 1 : -1]],
            "trim": [trim[:n], trim[n:]],
            "hold": x[-2:].tolist(),
        }

    def examine(self, r, x):
        """Check all limits, maintaining a complete in-bounds incumbent."""
        o = self.o
        if not np.isfinite(x).all():
            return False, False
        x = x.copy()
        x[-2:] = np.clip(x[-2:], *o.windows.T)
        x[:-2] = x[:-2].clip(-6, 6)
        strain = x[:-2] @ r.cost @ x[:-2]
        over = strain > o.strain + 8.0e-8
        if over:
            x[:-2] *= np.sqrt(o.strain / strain)
        h, _, z, _ = r.response(x)
        hot = np.maximum(h - o.heat - 8e-6, 0.0)
        vib = np.maximum(abs(z) - o.limit - 8e-8, 0.0)
        shifts = r.B @ x[:-2]
        if not (hot.any() or vib.any()):
            cuts = check_motion(o, r.ids, shifts)
            if cuts is None:
                self.best = self.program(r.ids, x)
                self.score = 0.0
                return True, False
            if not over:
                r.update_contacts(cuts)
                r.update_contacts(contacts(o, r.ids, shifts, 0.06))
                if self.score < np.inf:
                    return False, True
        d, l, _ = sample_geometry(o, r.ids, shifts, 44)
        lower = np.maximum(o.stroke[:, 0] - np.sqrt(l.min(0)), 0)
        upper = np.maximum(np.sqrt(l.max(0)) - o.stroke[:, 1], 0)
        probe = np.maximum(o.r[r.ids, None] - np.sqrt(np.maximum(0, d.min(0))), 0)
        errors = [hot / np.sqrt(np.maximum(1, o.heat)), vib, lower + upper, probe]
        score = sum(float(y.any()) + 0.12 * np.log1p(np.sum(y * y)) for y in errors)
        if score < self.score:
            self.best = self.program(r.ids, x)
            self.score = score
        return False, not (over or hot.any() or vib.any())

    def polish(self, ids, hold, relax=False):
        o = self.o
        r = Route(o, ids)
        guess = np.r_[np.zeros(2 * o.n), hold]
        if (self.score == np.inf or o.strain == 0) and self.examine(r, guess)[0]:
            return True
        for _ in range(6):
            x, _result = r.solve(guess, slack=0.0 if relax else 1.0, maxiter=180 if relax else 95)
            passed, more = self.examine(r, x)
            if passed:
                return True
            if not more:
                break
            guess = x
        return False

    def trial(self, ids, hold, threshold):
        o = self.o
        key = (ids.tobytes(), tuple(hold.round(6)))
        if key in self.tried:
            return False
        self.tried.add(key)
        route = Route(o, ids)
        W, M, V, h, jh, z = vibration_fit(route, hold)
        diff = W @ real(z)
        trim = -diff @ M
        hot = np.maximum(0, (h - o.heat) + jh @ trim)
        penalty = (hot * hot / (np.sum((jh @ V) * jh, axis=1) + 1)).reshape(-1, 6).max(0).sum()
        cost = (diff @ diff + 0.3 * penalty) / max(1.0e-7, o.strain)
        done = cost <= threshold or not self.queue
        if done and self.polish(ids, hold):
            return True
        self.queue.append((cost, ids, hold, done))
        return False

    def run(self, deadline):
        o = self.o
        scale = 0.15 + np.sum(mode_scale(self.g) ** 2)
        start = time.monotonic()
        for stage, budget in enumerate((4.0, 13.0, 29.0, 43.0)):
            end = min(start + budget, deadline)
            if time.monotonic() >= end:
                continue
            pairs = candidates(self.g, stage, end - 1.0)
            if not pairs:
                continue
            ranked = []
            for ids in pairs:
                if time.monotonic() > end and ranked:
                    break
                key = (ids.tobytes(), stage // 2)
                if key in self.tested:
                    continue
                self.tested.add(key)
                opts = time_search(o, *o.move(ids), step=0.26 if stage < 2 else 0.115)
                # Many wrapped phases can have virtually identical raw
                # errors. Rank them jointly with the fine port alternatives.
                loss0 = opts[0][0]
                if self.score == np.inf:
                    # Retain an untrimmed complete program even when a
                    # search pass uses the rest of its time on pairing.
                    x = np.r_[np.zeros(2 * o.n), opts[0][1]]
                    if self.examine(Route(o, ids), x)[0]:
                        return self.best
                plausible = loss0 < 9 * scale
                if plausible and len(opts) > 1 and opts[1][0] < max(5 * scale, loss0 * 3):
                    weighted = rank_times(self.g, ids, opts)
                    trial_times = [h for c, h in weighted if c < max(85.0, weighted[0][0] + 32)]
                    trial_times = trial_times[:10]
                    trial_times += [opts[0][1]]
                else:
                    trial_times = [opts[0][1]]
                if plausible:
                    for hold in trial_times:
                        if time.monotonic() > end and self.score < np.inf:
                            break
                        choices = expand_choices(self.g, ids, hold, 80)
                        for _, v in choices[:2]:
                            if self.trial(v, hold, 1.45):
                                return self.best
                        ranked.append((loss0, ids, hold))
                for loss, hold in opts:
                    if loss > max(loss0 * 1.8, 8 * scale):
                        break
                    ranked.append((loss, ids, hold))
            ranked.sort(key=lambda t: t[0])
            for loss, ids, hold in ranked[:25]:
                if time.monotonic() > end:
                    break
                for _, v in expand_choices(self.g, ids, hold, 16):
                    if time.monotonic() > end:
                        break
                    if self.trial(v, hold, 1.16):
                        return self.best
            self.queue.sort(key=lambda t: t[0])
            for cost, ids, hold, done in self.queue[:4]:
                if time.monotonic() > end:
                    break
                if self.polish(ids, hold, relax=done):
                    return self.best
        self.queue.sort(key=lambda t: t[0])
        for _, ids, hold, _ in self.queue:
            if time.monotonic() > deadline:
                break
            if self.polish(ids, hold, relax=True):
                return self.best
        return self.best


def main():
    start = time.monotonic()
    order = Order(json.load(sys.stdin))
    compiler = Compiler(order)

    def timeout(*args):
        raise TimeoutError()

    signal.signal(signal.SIGALRM, timeout)
    # Leave room for startup and JSON across sixteen independent runs,
    # and still return the incumbent if a final numerical solve runs long.
    signal.setitimer(signal.ITIMER_REAL, 53.0)
    try:
        compiler.run(start + 51.0)
    except (TimeoutError, np.linalg.LinAlgError, FloatingPointError):
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
    print(json.dumps(compiler.best, allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
