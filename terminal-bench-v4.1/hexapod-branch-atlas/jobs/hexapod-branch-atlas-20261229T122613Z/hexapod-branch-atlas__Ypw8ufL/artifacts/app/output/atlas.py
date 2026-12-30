"""Compile one Merlin order from stdin.

Paths supplies a shortlist based on the probes, strokes and drive load.
Timers matches the two bank responses across the latch. Variants resolves
close ports, then the local fit uses all calibrations simultaneously.
Only the final physical checks decide when to return a program.
"""
import heapq
import json
import sys
import time

import numpy as np
from paths import Graph, Paths, joined
from refine import Fit, Motion
from station import Station
from sweep import sweep
from timers import Timers, magnitude_fit
from variants import variants, periods


def mechanical_path(D):
    """A complete, low-load route to keep even if no timing match is found."""
    penalty = 20.*np.minimum(D.cl, 0.)**2
    penalty += 10.*np.sum(np.minimum(D.sl, 0.)**2, axis=1)
    penalty += np.sum(D.H/np.maximum(1., D.heat), axis=1)/D.w
    route = []
    cost = np.zeros(1)
    next_edges = []
    for ids in reversed(D.index):
        total = penalty[ids] + cost
        cost = total.min(axis=1)
        next_edges.append(total.argmin(axis=1))
    port = 0
    for ids, choice in zip(D.index, reversed(next_edges)):
        route.append(ids[port, choice[port]])
        port = choice[port]
    return np.array(route, dtype=np.int16)


class Compiler:
    def __init__(self, order):
        # Stay inside the aggregate limit even for a full set of orders.
        self.deadline = time.monotonic() + 51.
        self.D = D = Station(order)
        self.seed = mechanical_path(D)
        self.answer = D.program(self.seed, np.zeros(D.dim), D.windows.mean(1))
        self.frequency = np.array([np.max(abs(r), initial=1.) for r in (D.r, D.t)])
        self.best = np.inf
        self.tried = set()
        self.pending = []
        self.serial = 0

    def assess(self, fit, x, h):
        """Check the actual program and keep a complete incumbent at all times."""
        D = self.D
        if not (np.isfinite(x).all() and np.isfinite(h).all()):
            return False, []
        x = np.clip(x, -6., 6.)
        cost = x @ D.M @ x
        over = cost > D.budget+6.e-8
        if over:
            x = x*np.sqrt(D.budget/cost)
        z, _, heat, _ = fit.motion.values(x, h)
        edges = fit.motion.edges
        modes = np.maximum(abs(z)-D.limit-6.e-8, 0.)
        hot = np.maximum(heat-D.heat-7.e-6, 0.)
        risk = np.sum(modes**2) + np.sum((hot/fit.hscale)**2)
        if over and risk >= self.best:
            return False, []
        cuts = sweep(D, edges, x, -6.e-7)
        if cuts:
            fit.motion.add_cuts(cuts)
            bad = np.minimum(fit.motion.geometry(x)[0], 0.)
            risk += 5.*np.sum(bad*bad)
        if risk < self.best:
            self.best = risk
            self.answer = D.program(edges, x, h)
        return risk == 0. and not cuts, [] if over else cuts

    def fit(self, score, edges, hold):
        D = self.D
        tag = (edges.tobytes(), *np.rint(self.frequency*hold*32))
        if tag in self.tried:
            return False
        self.tried.add(tag)
        m = Motion(D, edges)
        f = Fit(m, hold)
        m.add_cuts(sweep(D, edges, f.zero, .45))
        if not np.isfinite(self.best) and self.assess(f, f.zero, hold)[0]:
            return True
        for mode in (0, 1):
            start = None
            if mode and score > max(D.budget*2.5, .25):
                break
            exact = not mode and 2*(D.limit < .001).sum() <= D.dim+2
            for repeat in range(6):
                if time.monotonic() > self.deadline:
                    return False
                x, times, _ = f.solve(start, exact=exact, safety=1.-mode,
                                      maxiter=70 if not mode else 180)
                ok, cuts = self.assess(f, x, times)
                if ok:
                    return True
                if not cuts:
                    if exact and x @ D.M @ x > 1.15*D.budget+1.e-6:
                        # If the tight equalities were attainable but required
                        # far too much strain, try other port choices first.
                        z = m.values(x, times)[0]
                        if (abs(z) <= D.limit+1.e-7).all():
                            return False
                    break
                start = x, times
        return False

    def queue(self, candidates):
        for score, edges, hold in candidates:
            self.serial += 1
            heapq.heappush(self.pending, (score, self.serial, edges.copy(), hold.copy()))
        if len(self.pending) > 4096:
            self.pending = heapq.nsmallest(2048, self.pending)

    def optimize(self, count, threshold, stop):
        while self.pending and count and self.pending[0][0] <= threshold:
            if time.monotonic() > stop:
                break
            score, _, edges, hold = heapq.heappop(self.pending)
            if self.fit(score, edges, hold):
                return True
            count -= 1
        return False

    def search(self, G, allowance, width, duration, thorough=False):
        D = self.D
        stop = min(self.deadline, time.monotonic()+duration)
        if time.monotonic() > stop:
            return False
        join_deadline = min(stop-1., time.monotonic()+duration*.38)
        P, Q = [Paths(D, bank, G, allowance, 130000) for bank in range(2)]
        cost, ii, jj = joined(D, P, Q, width, stop=lambda: time.monotonic() > join_deadline)
        if not len(cost):
            return False
        T = Timers(D, step=.15 if thorough else .25)
        drift = periods(D)
        periods_used = drift[0] > 0.
        expected = max(.1, D.budget)
        scale = (expected + (4*G.spread)**2)*max(1, D.nm/5) + np.sum(D.limit**2)
        # Work in batches, trying low-cost matches before scanning the tail.
        first = 0
        batch = 100
        while first < len(cost) and time.monotonic() < stop:
            end = min(len(cost), first+batch)
            mag = magnitude_fit(D, P, Q, ii[first:end], jj[first:end])
            ranking = first + np.argsort(cost[first:end] + 2.*mag)
            for pos, k in enumerate(ranking):
                if time.monotonic() > stop:
                    break
                i, j = ii[k], jj[k]
                times, distances = T.match(P.z[i], Q.z[j], Q.time[j],
                                          count=25 if thorough else 10,
                                          thorough=thorough and first == 0 and pos < 10)
                phases = []
                for hold, dist in zip(times, distances):
                    if time.monotonic() > stop:
                        break
                    if dist > scale*(30 if thorough else 9) and self.serial:
                        break
                    if phases and periods_used.any():
                        # The variant search itself adjusts winding counts.
                        delta = hold - np.array(phases)
                        per = drift[0][periods_used]
                        delta[:, periods_used] -= np.rint(delta[:, periods_used]/per)*per
                        if (np.max(abs(delta)*self.frequency, axis=1) < .1).any():
                            continue
                    phases.append(hold)
                    self.queue(variants(D, G, P.edges[i], Q.edges[j], hold, 128 if thorough else 48, drift))
                    if self.optimize(1, expected*.92, stop):
                        return True
                if not self.tried:
                    if self.optimize(1, np.inf, stop):
                        return True
                elif pos % 6 == 5 and self.optimize(2, expected*1.45, stop):
                    return True
            if self.optimize(8, expected*3.5, stop):
                return True
            if first == 0 and self.optimize(1, np.inf, stop):
                return True
            first, batch = end, min(batch*4, 1000)
        return self.optimize(40, np.inf, stop)

    def compile(self):
        G = Graph(self.D)
        if self.search(G, 23., .225, 12.):
            return self.answer
        if self.search(G, 80., .32, 22., True):
            return self.answer
        if time.monotonic() < self.deadline:
            # Relax the ranking priors if the inferred clearances or heat
            # margins were atypical.
            D = self.D
            G = Graph(D, group=False)
            G.cost = (np.minimum(D.cl, 0.)**2+np.minimum(D.sl.min(1), 0.)**2)*10.
            if self.search(G, max(3., 10.*D.budget), .78, 14.):
                return self.answer
        if not self.tried and time.monotonic() < self.deadline:
            D = self.D
            a, b = self.seed[:D.n0+1], self.seed[D.n0+1:]
            left = D.response(a[None, :], 0)[0]
            right = D.response(b[None, :], 1)[0]
            times, _ = Timers(D).match(left, right, D.h[b].sum(), thorough=True)
            for hold in times:
                if self.fit(0., self.seed, hold):
                    return self.answer
        self.optimize(1000, np.inf, self.deadline)
        return self.answer


def main():
    order = json.load(sys.stdin)
    compiler = Compiler(order)
    try:
        answer = compiler.compile()
    except (ArithmeticError, np.linalg.LinAlgError, MemoryError):
        answer = compiler.answer
    print(json.dumps(answer, allow_nan=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
