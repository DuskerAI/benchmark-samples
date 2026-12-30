"""Choose the remaining common factors under both cyclic drive limits."""

import math
import time

import numpy as np

from pulses import Shot, errors, passes, set_phases


class Found(Exception):
    def __init__(self, U):
        self.U = U


def window_sums(t2, width, wrap):
    if wrap:
        t2 = np.concatenate([t2, t2[:, : width - 1]], axis=1)
    c = np.empty((len(t2), t2.shape[1] + 1))
    c[:, 0] = 0.0
    np.cumsum(t2, axis=1, out=c[:, 1:])
    return c[:, width:] - c[:, :-width]


def max_log_cost(count, width, p2, budget):
    # -log |a[0]| = sum -log cos(theta/2). This summand is convex
    # as a function of theta^2, so concentrating the available power
    # at the peak gives an upper bound on every block.
    def cost(v):
        return -np.log(max(1e-60, math.cos(min(math.pi, math.sqrt(max(0.0, v))) * 0.5)))

    def block(k):
        nfull = min(k, int(budget / p2))
        return nfull * cost(p2) + (cost(budget - nfull * p2) if nfull < k else 0.0)

    q, r = divmod(count, width)
    return q * block(width) + block(r)


class Problem:
    def __init__(self, factors, family, rng):
        self.bank = b = factors.bank
        self.family = family
        self.rng = rng
        self.shots = [Shot(factors, family, j) for j in range(b.s)]
        self.upper = family.upper
        self.dim = len(self.upper)
        self.size = math.prod(int(x) + 1 for x in self.upper)
        self.limit_t = (b.peak + 9.8e-8) ** 2
        self.limit_w = b.budget + 9.8e-7
        self.order = np.arange(b.s)
        self.best = np.inf
        self.best_x = None
        self.exhausted = False
        self.bad_scan = False
        self.seen = set()
        self.elites = None
        self.n_eval = 0
        self._bounds()

    def _bounds(self):
        """Cheap necessary tests. The last and first nonzero controls
        have magnitudes |b_low/a0| and |b_high/a0|. Logs of all three
        coefficients are additive in the discrete choices.
        """
        b = self.bank
        logpeak = (
            math.log(math.tan(math.sqrt(self.limit_t) * 0.5)) if b.peak + 1e-7 < math.pi else 1000
        )
        weights = np.array([[-1.0, -1.0, -1.0, -1.0], [1.0, 0.0, 0.5, 0.0], [0.0, 1.0, 0.5, 0.0]])
        base = np.zeros((b.s, 4))
        terms = [np.zeros((n + 1, b.s, 4)) for n in self.upper]
        # Cost of reflecting a zero of a, used only to bias random starts.
        self.price = np.zeros(self.dim)
        for j, sh in enumerate(self.shots):
            cap = max_log_cost(sh.deg + 1, b.window, self.limit_t, self.limit_w)
            base[j] = sh.logs @ weights - np.array([logpeak] * 3 + [cap])
            for v, L in sh.logdiff:
                terms[v][:, j] = L @ weights
                self.price[v] += L[-1, 0] / self.upper[v]
        self.const = base.ravel()
        self.terms = [a.reshape(len(a), -1) for a in terms]
        self.lower = self.const.copy()
        self.incs = []
        for a in self.terms:
            mn = a.min(axis=0)
            self.lower += mn
            self.incs.append(a - mn)
        self.infeasible = self.lower.max() > 1.0e-5
        self.rank = self.lower.max() + 0.15 * np.mean(self.lower[2::4])

    def make(self, x):
        U = np.vstack([sh.pulses(x[None, :]) for sh in self.shots])
        return set_phases(self.bank, self.family, U)

    def consider(self, x):
        U = self.make(x)
        e = errors(self.bank, U)
        if passes(e):
            raise Found(U)
        if e[:2].max() >= 2e-6:
            self.bad_scan = True

    def record(self, x, ratios):
        j = np.argmin(ratios)
        if ratios[j] < self.best:
            self.best = ratios[j]
            self.best_x = x[j].copy()
            if self.best <= 1.000000001:
                self.consider(self.best_x)

    def scores(self, x):
        b = self.bank
        self.n_eval += len(x)
        t = np.hstack([2 * np.arctan(abs(sh.pulses(x))) for sh in self.shots])
        t *= t
        W = window_sums(t, b.window, True)
        t /= self.limit_t
        W /= self.limit_w
        r = np.maximum(t.max(axis=1), W.max(axis=1))
        r[~np.isfinite(r)] = 1e8
        self.record(x, r)
        peak = t.reshape(len(x), b.s, b.n).max(axis=2)
        heat = W.reshape(len(x), b.s, b.n)[:, :, : b.n - b.window + 1].max(axis=2)
        self.order = np.argsort(-np.mean(np.maximum(peak, heat) > 1.0, axis=0))
        # Use both the worst violation and the number and magnitude of
        # other close calls, so improving one of several active limits
        # still improves the score.
        np.maximum(t - 0.95, 0.0, out=t)
        np.maximum(W - 0.95, 0.0, out=W)
        pen = np.sqrt(np.sum(t * t, axis=1) + 0.45 * np.sum(W * W, axis=1))
        return np.nan_to_num(r + 0.32 * pen, nan=1e9)

    def exact_batch(self, x, partial, tailcost):
        """Check the most selective shot first, and keep only survivors."""
        b = self.bank
        if partial is not None and np.any(partial + tailcost.max(axis=0) > 1e-5):
            mask = (partial + tailcost <= 1e-5).all(axis=1)
            if not mask.any():
                return
            x = x[mask]
        self.n_eval += len(x)
        done = []
        values = {}
        for j in self.order:
            if not len(x):
                return
            t = 2 * np.arctan(abs(self.shots[j].pulses(x)))
            t *= t
            ok = t.max(axis=1) <= self.limit_t
            if not ok.any():
                return
            x = x[ok]
            t = t[ok]
            for i in done:
                values[i] = values[i][ok]
            if len(done) < b.s - 1:
                ok = window_sums(t, b.window, False).max(axis=1) <= self.limit_w
                if not ok.any():
                    return
                x = x[ok]
                t = t[ok]
                for i in done:
                    values[i] = values[i][ok]
            values[j] = t
            done.append(j)
        all_t = np.hstack([values[i] for i in range(b.s)])
        ratios = window_sums(all_t, b.window, True).max(axis=1) / self.limit_w
        if ratios.min() <= 1.0:
            self.record(x, np.maximum(ratios, all_t.max(axis=1) / self.limit_t))

    def enumerate(self, deadline):
        # Split the choices into a prefix searched by branch and bound
        # and a short suffix evaluated in vectorized batches.
        order = sorted(range(self.dim), key=lambda v: -np.max(self.incs[v]))
        size = 1
        tail = []
        while order and size * (self.upper[order[-1]] + 1) <= 1024:
            v = order.pop()
            tail.append(v)
            size *= self.upper[v] + 1
        x = np.zeros((size, self.dim), int)
        rest = np.arange(size)
        tailcost = np.zeros((size, len(self.const)))
        for v in tail:
            rest, x[:, v] = np.divmod(rest, self.upper[v] + 1)
            tailcost += self.incs[v][x[:, v]]

        def visit(k, partial):
            if time.monotonic() >= deadline:
                raise TimeoutError
            if k == len(order):
                self.exact_batch(x, partial, tailcost)
                return
            v = order[k]
            for val in reversed(range(self.upper[v] + 1)):
                w = partial + self.incs[v][val]
                if w.max() <= 1.0e-5:
                    x[:, v] = val
                    visit(k + 1, w)

        try:
            visit(0, self.lower)
            self.exhausted = True
        except TimeoutError:
            pass

    def random(self, num):
        rng = self.rng
        x = rng.integers(0, self.upper + 1, size=(num, self.dim))
        if np.any(self.price):
            # Favor large |a[0]|, but cover intermediate powers as well.
            k = rng.choice([0.0, 2.0, 6.0, 15.0, 50.0, 1.0e5], size=(num, 1))
            mask = rng.random(x.shape) > np.exp(-self.price * k)
            x = np.where(mask, self.upper, x)
        return x

    def improve(self, x, fresh=False):
        # Filter duplicate assignments before running the pulse recurrence.
        x = np.ascontiguousarray(x)
        take = []
        for i, row in enumerate(x.astype(np.uint8)):
            key = row.tobytes()
            if key not in self.seen:
                self.seen.add(key)
                take.append(i)
        if not take:
            return
        x = x[take]
        cost = self.scores(x)
        if not fresh and self.elites is not None:
            x = np.vstack((x, self.elites[0]))
            cost = np.r_[cost, self.elites[1]]
        keep = np.argsort(cost)[:96]
        self.elites = x[keep], cost[keep]

    def evolve(self, steps, deadline, restart=False):
        """Search large families with mutations and recombination, with
        deterministic restarts. Exact enumeration covers smaller families.
        """
        d, rng = self.dim, self.rng
        if self.elites is None or restart:
            self.seen.clear()
            x = self.random(1024)
            x[0] = self.upper
            x[1] = 0
            if self.best_x is not None and rng.random() < 0.5:
                x[2] = self.best_x
            self.improve(x, True)
        for g in range(steps):
            if time.monotonic() > deadline:
                break
            elite, _ = self.elites
            m = 512
            ranks = (len(elite) * rng.random((2, m)) ** 2.2).astype(int)
            parents, alt = elite[ranks]
            p = rng.random((m, 1)) * 0.5
            children = np.where(rng.random((m, d)) < p, alt, parents)
            prob = rng.uniform(0.6, 3.5, (m, 1)) / d
            new = self.random(m)
            children = np.where(rng.random((m, d)) < prob, new, children)
            count = min(max(4, 384 // d), len(elite))
            local = np.repeat(elite[:count], d, axis=0)
            which = np.tile(np.arange(d), count)
            idx = np.arange(len(local))
            local[idx, which] = (local[idx, which] + rng.integers(1, 1 + self.upper[which])) % (
                1 + self.upper[which]
            )
            if g % 3 == 2:
                other = rng.integers(0, d, len(local))
                local[idx, other] = (local[idx, other] + 1) % (1 + self.upper[other])
            self.improve(np.vstack((local, children, self.random(96))))
            if g % 5 == 2:
                i, j = np.triu_indices(d, 1)
                if len(i) > 1024:
                    use = rng.choice(len(i), 1024, replace=False)
                    i, j = i[use], j[use]
                pairs = np.repeat(self.elites[0][:1], len(i), axis=0)
                idx = np.arange(len(i))
                for cols in (i, j):
                    pairs[idx, cols] = (pairs[idx, cols] + 1) % (1 + self.upper[cols])
                self.improve(pairs)
