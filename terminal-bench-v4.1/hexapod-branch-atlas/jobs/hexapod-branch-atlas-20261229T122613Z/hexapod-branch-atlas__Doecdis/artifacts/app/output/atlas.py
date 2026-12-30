"""Merlin inspection order compiler. One order and one program per run."""

import json
import signal
import sys
from time import monotonic

import numpy as np

from aliases import cycle_fit, periods
from model import Stage, sweep
from refine import Trajectory
from routes import Bank, merge
from timing import TimerGrid
from variants import alternate_pairs, estimate, time_basis


class OutOfTime(Exception):
    pass


def stop(*_):
    raise OutOfTime()


class Compiler:
    def __init__(self, order):
        self.s = s = Stage(order)
        s.period = periods(s)
        self.best = None
        self.merit = np.inf
        self.tried = set()
        self.revisit = []
        self.done = False
        self.grids = {}
        self.deadline = monotonic() + 49.0
        self.base_route()

    def base_route(self):
        # Dynamic program for a complete initial incumbent. Prefer clear
        # movements and small heat contributions on all legs.
        s = self.s
        c = np.minimum(s.gap - 0.025, 0) ** 2 + (np.minimum(s.slack - 0.025, 0) ** 2).sum(axis=1)
        c += 0.03 * (s.energy.max(axis=1) / s.heat).sum(axis=1)
        path = []
        for tables in s.ids:
            cost, back = np.array([0.0]), []
            for table in tables:
                d = c[table] + cost[:, None]
                back.append(d.argmin(axis=0))
                cost = d.min(axis=0)
            j = 0
            route = []
            for table, v in zip(reversed(tables), reversed(back)):
                i = v[j]
                route.append(table[i, j])
                j = i
            path.extend(route[::-1])
        self.consider(Trajectory(s, path), np.r_[np.zeros(2 * s.n), s.windows.mean(axis=1)])

    def consider(self, tr, v, passed=False):
        if v is None or not np.isfinite(v).all():
            return
        s = self.s
        if not passed:
            strain, z, h = tr.assess(v)
            bad = sweep(s, tr.edges, v[:-2], -4.0e-7)
            diff = np.maximum(z - s.limit - 8.0e-8, 0)
            dh = np.maximum(-h - 8.0e-6, 0)
            ds = max(0.0, strain - s.r2 - 8.0e-8)
            passed = not (bad or ds or diff.any() or dh.any())
            if not passed:
                # Keep a useful complete result even when no feasible
                # candidate has been located by the runtime cutoff.
                quality = (
                    8 * bool(ds)
                    + 4 * bool(bad)
                    + 4 * bool(dh.any())
                    + 4 * bool(diff.any())
                    + 0.4 * len(bad)
                    + 0.25 * np.count_nonzero(dh)
                    + 0.1 * np.count_nonzero(diff)
                    + np.log1p(diff.sum())
                    + 0.5 * np.log1p(dh.sum())
                    + np.log1p(ds)
                )
                if quality >= self.merit:
                    return
                self.merit = quality
        self.best = s.plan(tr.edges, v[:-2], v[-2:])
        self.done = passed

    def attempt(self, edges, h, full=False):
        s = self.s
        key = (tuple(edges), tuple(np.round(h, 8)), full)
        if key in self.tried:
            return
        self.tried.add(key)
        tr = Trajectory(s, edges)
        if not full and s.m:
            rank, _, _ = estimate(tr, h)
            if rank > max(95, 5 * s.n):
                if rank < 500:
                    self.revisit.append((rank, edges.copy(), h.copy()))
                return
        v, ok = tr.solve(
            h, exact=not full, maxiter=115 if full else 48, guard=-2e-7 if full else 1.2e-5
        )
        if ok or v is None:
            self.consider(tr, v, ok)
            return
        strain = v[:-2] @ s.penalty @ v[:-2]
        if strain > s.r2:
            vs = v.copy()
            vs[:-2] *= s.radius / np.sqrt(strain)
            self.consider(tr, vs)
        else:
            self.consider(tr, v)
        if not full:
            self.revisit.append((strain / max(s.r2, 1.0e-8), edges.copy(), h.copy()))

    def grid(self, step):
        if step not in self.grids:
            self.grids[step] = TimerGrid(self.s, step)
        return self.grids[step]

    def search(self, a, b, pairs, start, end, step, deep=False):
        s = self.s
        grid = self.grid(step)
        for rank in range(start, min(end, len(pairs))):
            if self.done or monotonic() > self.until:
                return
            _, i, j, _geom = pairs[rank]
            i, j = int(i), int(j)
            sig = 0.06 + 2.4 * s.sigma + a.zerr[i] + b.zerr[j] + s.limit
            h, c = grid.search(
                a.zbar[i],
                b.zbar[j],
                sig,
                k=12 if deep else 4,
                top=360 if deep else 120,
                nout=18 if deep else 5,
                range_scale=1.55 if deep else 1.0,
            )
            for hold, err in zip(h, c):
                if err > (24 if deep else 10) * (s.m + 2):
                    continue
                choices = alternate_pairs(s, a, b, i, j, hold, keep=120 if deep else 24)
                if s.period.any():
                    # The grid may have picked one of many apparently
                    # equivalent cycles. Resolve the slow drift locally.
                    revised = []
                    for cost, ed, _ in choices[:48]:
                        vals, hs = cycle_fit(Trajectory(s, ed), hold, time_basis(s, 0.3))
                        revised.extend((val, ed, hh) for val, hh in zip(vals[:4], hs))
                    choices = sorted(revised, key=lambda x: x[0])[:24] + choices
                for num, (score, ed, hh) in enumerate(choices):
                    if monotonic() > self.until:
                        return
                    if num > 0 and score > max(115, 6 * s.n) and not deep:
                        break
                    self.attempt(ed, hh)
                    if self.done:
                        return
                    if num < 2 and self.revisit and self.revisit[-1][0] < 1.35:
                        self.attempt(ed, hh, full=True)
                        if self.done:
                            return

    def retry(self, n):
        self.revisit.sort(key=lambda x: x[0])
        for _ in range(min(n, len(self.revisit))):
            if self.done or monotonic() > self.until:
                return
            _, ed, h = self.revisit.pop(0)
            self.attempt(ed, h, full=True)

    def run(self):
        s = self.s
        for wide in range(3):
            if self.done or monotonic() > self.deadline:
                break
            self.until = min(self.deadline, monotonic() + [13, 16, 49][wide])
            a = Bank(s, 0, wide)
            b = Bank(s, 1, wide)
            pairs = merge(s, a, b, wide, until=self.until - 3.0)
            self.until = min(self.deadline, max(self.until, monotonic() + 2.5))
            if not len(pairs):
                continue
            self.search(a, b, pairs, 0, 6, 0.21)
            self.retry(4)
            if self.done:
                break
            # When many pairs pass the triangle tests, compare magnitudes
            # along the first timer curve before doing a full curve join.
            if (
                monotonic() < self.until - 2.0
                and len(pairs) > 26
                and np.count_nonzero(abs(s.kick) > 1.0) >= 3
            ):
                grid = self.grid(0.37)
                costs = pairs[:, 0].copy()
                nr = 0
                for rank in range(min(len(pairs), 2200)):
                    if monotonic() > self.until - 1.5:
                        break
                    _, i, j, _ = pairs[rank]
                    i, j = int(i), int(j)
                    sig = 0.08 + 2.6 * s.sigma + a.zerr[i] + b.zerr[j] + s.limit
                    nr = rank + 1
                    costs[rank] += 4 * grid.radial_score(a.zbar[i], b.zbar[j], sig)
                pairs[:nr] = pairs[np.argsort(costs[:nr])]
            self.search(a, b, pairs, 0, 24, 0.13, deep=True)
            self.retry(10)
            self.search(a, b, pairs, 24, 2400, 0.33)
            self.retry(30)
            if not self.done:
                self.search(a, b, pairs, 0, 6, 0.055, deep=True)
                self.retry(100)
        return self.best


def main():
    order = json.load(sys.stdin)
    compiler = Compiler(order)
    signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, 52.0)
    try:
        compiler.run()
    except (OutOfTime, np.linalg.LinAlgError):
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0.0)
    json.dump(compiler.best, sys.stdout, allow_nan=False, separators=(",", ":"))
    print()


if __name__ == "__main__":
    main()
