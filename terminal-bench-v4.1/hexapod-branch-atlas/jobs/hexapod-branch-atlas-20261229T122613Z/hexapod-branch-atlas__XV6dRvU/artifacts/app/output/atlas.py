"""Merlin inspection program compiler."""

import time

START = time.monotonic()

import heapq
import json
import signal
import sys

import numpy as np

from cycles import select_cycle
from group import group_ports
from merlin import Model
from refine import Route
from routes import Bank, edge_stats, pair_search
from timing import Timer, amplitude_score, envelopes
from variants import estimate, rank_variants, response_metric


class Deadline(Exception):
    pass


def expire(*args):
    raise Deadline


def seconds():
    return time.monotonic() - START


def program(m, path, x, h):
    trim = np.clip(x.reshape(-1, 2), -6.0, 6.0)
    return {
        "ports": m.path_ports(path),
        "trim": [trim[: m.n0].tolist(), trim[m.n0 :].tolist()],
        "hold": np.clip(h, *m.windows.T).tolist(),
    }


class Compiler:
    def __init__(self, m):
        self.m = m
        self.score = float("inf")
        self.best = program(
            m, m.indices([[0] * m.n0, [0] * m.n1]), np.zeros(2 * m.n), m.windows.mean(1)
        )
        self.tried = set()
        self.jobs = []
        self.seen_jobs = set()
        self.serial = 0
        self.timed = set()
        self.banks = {}

    def remember(self, route, x, h, worst=None):
        m = self.m
        if not np.all(np.isfinite(x)) or not np.all(np.isfinite(h)):
            return
        s = route.samples(x)
        z = abs(route.modes(s, h)[0])
        heat = np.max(s[0] / m.heat_scale)
        ratio = (x @ route.q @ x) / max(m.strain, 1e-12)
        ringing = np.max(z / (m.limit + 1.0e-7), initial=0.0)
        if worst is None:
            worst = route.choose_cuts(x, False)
        # Keep a complete, physically evaluated incumbent even during
        # pruning, or if the continuous problem proves infeasible.
        score = (
            sum((heat > 1, ratio > 1, worst < 0, ringing > 1))
            + np.log1p(max(0.0, ratio - 1.0))
            + 3 * np.log1p(max(0.0, heat - 1.0))
            + np.log1p(max(0.0, -worst))
            + 0.14 * np.log1p(max(0.0, ringing - 1.0))
        )
        if score < self.score:
            self.score = score
            self.best = program(m, route.e, x, h)

    def try_one(self, e, h):
        route = Route(self.m, e)
        original_hold = h
        h = select_cycle(route, h, response_metric)
        key = (tuple(e), tuple(h.round(6)))
        if key in self.tried:
            return False
        self.tried.add(key)
        first = self.score == float("inf")
        if first:
            self.remember(route, np.zeros(route.nv), h)
        # A poor fit to the inner polygons does not exclude a solution
        # in the full disks. In particular, disks may barely overlap.
        attempts = [(h, True), (h, False)]
        if np.max(abs(h - original_hold)) > 1.0e-5:
            attempts.append((original_hold, False))
        for seed, reserve in attempts:
            try:
                result = route.optimize(seed, reserve=reserve)
            except (np.linalg.LinAlgError, FloatingPointError):
                continue
            if result is None:
                continue
            ok, x, hold, _, worst = result
            if ok:
                self.best = program(self.m, e, x, hold)
                return True
            self.remember(route, x, hold, worst)
        if first or (self.score > 3.5 and len(self.tried) < 6):
            # If the timing fit is out of reach, retain a low-strain
            # solution of all the mechanical constraints as a fallback.
            result = route.optimize(h, reserve=False, mechanical=True)
            if result is not None:
                ok, x, hold, _, worst = result
                if ok:
                    self.best = program(self.m, e, x, hold)
                    return True
                self.remember(route, x, hold, worst)
        return False

    def add_job(self, ep, h, priority):
        key = (tuple(ep), tuple(h.round(5)))
        if key not in self.seen_jobs:
            self.seen_jobs.add(key)
            self.serial += 1
            heapq.heappush(self.jobs, (priority, self.serial, ep, h, 0))

    def run_jobs(self, until, count, limit):
        for _ in range(count):
            if not self.jobs or seconds() > until or self.jobs[0][0] > limit:
                return False
            priority, no, ep, h, level = heapq.heappop(self.jobs)
            paths = rank_variants(self.m, self.stats, self.coarse, self.groups, ep, h)
            if not level and self.try_one(paths[0], h):
                return True
            n0 = (1, 20, 160)[level]
            n1 = min(len(paths), (20, 160, 1500)[level])
            ranked = []
            for e in paths[n0:n1]:
                if seconds() > until:
                    break
                ranked.append((estimate(Route(self.m, e), h), len(ranked), e))
            ranked.sort()
            for cost, _, e in ranked[: (3, 8, 20)[level]]:
                if seconds() > until:
                    break
                if self.try_one(e, h):
                    return True
            if len(paths) > n1:
                heapq.heappush(self.jobs, (priority + 2 + level * 3, no, ep, h, level + 1))
        return False

    def scan(self, left, right, candidates, until, cap, step, deep=False):
        ii, jj, cost = candidates
        if not len(ii):
            return False
        coarse = self.coarse
        timer = Timer(coarse, step=step)
        iv = self.intervals
        total = min(cap, len(ii))
        first = 0
        for end in [48, 384, 2400, 10000, total]:
            end = min(end, total)
            if end <= first or seconds() > until:
                break
            ranked = []
            for k in range(first, end):
                i, j = ii[k], jj[k]
                if seconds() > until:
                    break
                radial = amplitude_score(coarse, iv, left.z[i], right.z[j])
                pref = radial + (0.055 if not deep else 0.005) * (cost[k] - cost[0])
                ranked.append((pref, k))
            first = end
            ranked.sort()
            for pos, (pref, k) in enumerate(ranked):
                if seconds() > until:
                    break
                if pos >= (4 if deep else 2) and pref > max(
                    (22.0 if deep else 9.0) + 2.0 * coarse.strain, ranked[0][0] + 1.0
                ):
                    break
                if pos >= (60 if deep else 18):
                    break
                i, j = ii[k], jj[k]
                key = (tuple(left.paths[i]), tuple(right.paths[j]), step)
                if key in self.timed:
                    continue
                self.timed.add(key)
                ep = np.concatenate((left.paths[i], right.paths[j]))
                hh, ds = timer.candidates(left.z[i], right.z[j], 128 if deep else 64)
                for q, (h, dist) in enumerate(zip(hh, ds)):
                    if (
                        q >= (18 if deep else 5)
                        or q
                        and dist > max(80 * coarse.strain, ds[0] * 2.0)
                    ):
                        break
                    if dist > max(0.1, 100 * coarse.strain) and self.tried and q > 0:
                        break
                    val = estimate(Route(coarse, ep), h) / max(coarse.strain, 1.0e-8)
                    self.add_job(ep, h, val + 0.01 * dist / max(0.01, coarse.strain))
                promising = pos == 0 or (self.jobs and self.jobs[0][0] < 2.0)
                if promising and self.run_jobs(until, 1, 3.0 if self.tried else float("inf")):
                    return True
            if self.run_jobs(until, 3, 4.0):
                return True
        return False

    def search(self, profile, budget, max_side, join_time, scan_time, cap, step, deep):
        coarse = self.coarse
        if profile not in self.banks:
            self.banks[profile] = [
                Bank(coarse, b, self.coarse_stats, profile=profile) for b in range(2)
            ]
        l, r = self.banks[profile]
        na, nb = min(max_side, l.count(budget)), min(max_side, r.count(budget))
        join_end = min(47.0, seconds() + join_time)
        candidates = pair_search(coarse, l, r, na, nb, lambda: seconds() > join_end, profile)
        until = min(50.0, seconds() + scan_time)
        if self.scan(l, r, candidates, until, cap, step, deep):
            return True
        if not self.tried:
            # Even if no pair met all the screening bounds, form a
            # complete candidate from the leading single-bank paths.
            ep = np.concatenate([l.paths[0], r.paths[0]])
            hh, _ = Timer(coarse).candidates(l.z[0], r.z[0])
            self.add_job(ep, hh[0], 1.0e8)
            if self.run_jobs(until, 1, float("inf")):
                return True
        return self.run_jobs(until, 6, 8.0)

    def compile(self):
        self.coarse, self.groups = group_ports(self.m)
        self.stats = edge_stats(self.m)
        self.coarse_stats = self.stats if self.m is self.coarse else edge_stats(self.coarse)
        self.intervals = envelopes(self.coarse)
        # Progressively enlarge the join and refine the clock grid. Try
        # both the margin distribution seen in the examples and broader
        # distributions, ending with just the physical inequalities.
        for args in [
            (0, 7, 16000, 2.0, 2.0, 1800, 0.56, False),
            (0, 26, 70000, 4.0, 3.0, 6500, 0.44, False),
            (1, 7, 13000, 3.0, 3.0, 4000, 0.56, False),
            (0, 36, 70000, 4.0, 6.0, 16000, 0.27, True),
            (1, 20, 70000, 6.0, 5.0, 12000, 0.33, True),
            (2, 10, 70000, 6.0, 5.0, 19000, 0.42, True),
        ]:
            if seconds() > 49.0:
                break
            if self.search(*args):
                return
        self.run_jobs(51.0, 2000, float("inf"))


def main():
    order = json.load(sys.stdin)
    model = Model(order)
    compiler = Compiler(model)
    signal.signal(signal.SIGALRM, expire)
    signal.setitimer(signal.ITIMER_REAL, max(0.1, 53.0 - seconds()))
    try:
        compiler.compile()
    except (Deadline, ArithmeticError, np.linalg.LinAlgError):
        pass
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(compiler.best, separators=(",", ":"), allow_nan=False))


if __name__ == "__main__":
    main()
