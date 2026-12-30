"""Search the remaining discrete factor choices for a safe cyclic drive."""

import time

import numpy as np

from pulses import indices


class Search:
    def __init__(self, family, data, rng):
        self.f = family
        self.radix = family.radix
        self.stride = np.r_[1, np.cumprod(self.radix)[:-1]]
        if family.total >= 2**63:
            self.stride = rng.integers(1, 2**61, size=len(self.radix))
        self.rng = rng
        self.w = data["window"]
        self.pk = (max(data["peak"] + 6.0e-8, 1.0e-9)) ** 2
        self.budget = max(data["budget"] + 6.0e-7, 1.0e-9)
        self.best = np.inf
        self.x = None
        self.order = None
        self.exhausted = False
        self.gen = 0
        self.position = 0
        self.pop = self.fit = None
        self.uniform = len(self.radix) and np.all(self.radix == 2)
        self.lower_bound = self.bound()

    def bound(self):
        # -log A(0)=sum -log cos(theta/2). On the allowed interval
        # each summand is bounded above by rho * theta^2.
        f = self.f
        max_theta = np.sqrt(min(self.pk, self.budget))
        if max_theta >= np.pi:
            return 0.0
        rho = -np.log(np.cos(max_theta / 2)) / max_theta**2 if max_theta > 1e-5 else 0.12500000001
        quot, rem = divmod(f.n, self.w)
        shot = (quot * self.budget + min(rem * self.pk, self.budget)) * rho
        total = (f.n * f.spec.s * self.budget / self.w) * rho
        return max(f.min_energy.max() / shot, f.min_energy.sum() / total)

    def sample(self, num):
        k = len(self.radix)
        rng = self.rng
        a = rng.integers(0, self.radix, (num, k))
        influence = -self.f.cost
        if np.any(influence > 0):
            # Larger inside counts for the transverse factors associated
            # with A increase |A(0)|, reducing the required RF energy.
            frac = rng.random((num, 1))
            prob = np.clip(frac * 1.45 - 0.13, 0.0, 1.0)
            bias = (rng.random((num, k)) < prob) & (influence > 0)
            a = np.where(bias, self.radix - 1, a)
        if num >= 3:
            a[0] = self.radix - 1
            a[1] = 0
            a[2] = np.where(influence > 0, self.radix - 1, 0)
        return a

    def score(self, x):
        t = self.f.drives(x)
        t *= t
        if self.order is None:
            self.order = np.argsort(np.sum(np.max(t, axis=1) <= self.pk, axis=1))
        t = t.reshape(-1, len(x))
        s = np.cumsum(np.concatenate((t, t[: self.w])), axis=0)
        a = t / self.pk
        b = (s[self.w :] - s[: -self.w]) / self.budget
        worst = np.maximum(a.max(axis=0), b.max(axis=0))
        np.maximum(a - 1, 0, out=a)
        np.maximum(b - 1, 0, out=b)
        norm = np.sqrt((a * a).sum(axis=0) + (b * b).sum(axis=0) / np.sqrt(self.w))
        score = worst + 0.25 * norm
        score[~np.isfinite(score)] = 1.0e10
        i = score.argmin()
        if score[i] < self.best:
            self.best = score[i]
            self.x = x[i].copy()
        return score

    def initial(self):
        count = self.f.total
        if count <= 4096:
            self.exhausted = True
            x = indices(np.arange(count), self.radix)
        else:
            x = self.sample(1280)
        fit = self.score(x)
        self.parents(x, fit)

    def parents(self, x, fitness):
        # Keep the fittest distinct assignments, including ties.
        if len(self.radix) == 0:
            return
        ii = np.argsort(fitness)[:256]
        x = x[ii]
        key = x @ self.stride
        keep = np.sort(np.unique(key, return_index=True)[1])[:64]
        self.pop = x[keep]
        self.fit = fitness[ii[keep]]

    def evolve(self):
        rng = self.rng
        k = len(self.radix)
        self.gen += 1
        if self.gen % 22 == 0:
            x = self.sample(1792)
            self.parents(x, self.score(x))
            return
        pop = self.pop
        nb = 700

        def pick(count):
            r = rng.random(count) ** 2 * len(pop)
            return pop[r.astype(int)]

        # Explore the neighborhoods of several elites, plus mutations and
        # recombinations of surviving choices at a variety of distances.
        take = min(len(pop), max(4, 280 // k))
        ii = np.r_[0, rng.choice(len(pop), size=take - 1, replace=False)]
        around = np.repeat(pop[ii], k, axis=0)
        cols = np.tile(np.arange(k), take)
        rows = np.arange(len(cols))
        if self.uniform:
            around[rows, cols] ^= 1
        else:
            around[rows, cols] = (
                around[rows, cols] + rng.integers(1, self.radix[cols])
            ) % self.radix[cols]
        children = pick(nb)
        n = nb // 2
        mates = pick(n)
        cross = rng.random((n, k)) < rng.uniform(0.12, 0.55, (n, 1))
        children[:n] = np.where(cross, mates, children[:n])
        mutation = rng.random((nb, k)) < (1 + rng.random((nb, 1)) ** 2 * max(k / 4, 3)) / k
        if self.uniform:
            children ^= mutation
        else:
            children = (
                children + mutation * rng.integers(1, self.radix, size=(nb, k))
            ) % self.radix
        x = np.concatenate([around, children, self.sample(64)])
        x = x[np.unique(x @ self.stride, return_index=True)[1]]
        fit = self.score(x)
        self.parents(np.concatenate([pop, x]), np.r_[self.fit, fit])

    def enumerate_chunk(self, deadline, max_count=32768):
        # Entire chunks can be rejected after a single shot, since that
        # shot alone must satisfy both peak and all its internal windows.
        end = min(self.position + max_count, self.f.total)
        while self.position < end and time.monotonic() < deadline:
            offset = self.position
            self.position = min(offset + 1536, end)
            x = indices(np.arange(offset, self.position), self.radix)
            keep = np.arange(len(x))
            full = np.empty((self.f.spec.s, self.f.n, len(x)))
            for j in self.order:
                t = 2 * np.arctan(abs(self.f.controls(x[keep], j)))
                t *= t
                cs = np.cumsum(t, axis=0)
                win = np.maximum(
                    cs[self.w - 1], np.max(cs[self.w :] - cs[: -self.w], axis=0, initial=0)
                )
                ok = (np.max(t, axis=0) <= self.pk) & (win <= self.budget)
                keep = keep[ok]
                if not len(keep):
                    break
                full[j][:, keep] = t[:, ok]
            if not len(keep):
                continue
            power = full[:, :, keep].reshape(-1, len(keep))
            cs = np.cumsum(np.concatenate([power, power[: self.w]]), axis=0)
            good = np.flatnonzero(np.max(cs[self.w :] - cs[: -self.w], axis=0) <= self.budget)
            if len(good):
                self.score(x[keep[good]])
                if self.best <= 1:
                    return
        self.exhausted = self.position >= self.f.total


def drive_search(families, data, deadline, rng):
    jobs = [Search(f, data, rng) for f in families]
    jobs.sort(key=lambda job: (job.lower_bound, job.f.min_cost))
    for job in jobs:
        job.initial()
        if job.best <= 1:
            return job
    if not jobs:
        return None
    active = [j for j in jobs if not j.exhausted and j.lower_bound <= 1.00001]
    active.sort(key=lambda job: job.best)
    while active and time.monotonic() < deadline:
        for j in active:
            if time.monotonic() >= deadline:
                break
            if j.f.total <= 65536 or (j.gen >= 40 and j.f.total <= 16_777_216):
                j.enumerate_chunk(deadline)
            else:
                for _ in range(5):
                    if time.monotonic() >= deadline:
                        break
                    j.evolve()
                    if j.best <= 1:
                        break
            if j.best <= 1:
                return j
        active = [j for j in active if not j.exhausted]
    return min(jobs, key=lambda job: job.best)
