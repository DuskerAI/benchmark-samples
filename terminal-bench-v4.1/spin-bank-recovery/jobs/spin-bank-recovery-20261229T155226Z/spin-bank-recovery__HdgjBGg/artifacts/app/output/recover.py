"""Read a bank of calibration scans and recover a cyclically safe set of pulses."""

import json
import os
import sys
import time

os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"

import numpy as np

from pulses import errors, passes
from refine import polish
from search import Found, Problem
from spectra import Bank, Factors


def enumerate_large(problems, deadline, pipe):
    """Use the other CPU to cover the discrete search space systematically."""
    try:
        for i, p in enumerate(problems):
            p.enumerate(deadline)
            if p.exhausted:
                pipe.send(i)
            if time.monotonic() >= deadline:
                break
    except Found as sol:
        pipe.send(sol.U)
    finally:
        pipe.close()


def search_large(problems, deadline):
    # First spend a small amount of time on every viable sign combination.
    for p in problems:
        p.evolve(18, deadline)
    problems.sort(key=lambda p: (p.best, p.rank))
    for p in problems:
        if p.size <= 2**19:
            p.enumerate(deadline)
    tasks = [p for p in problems if not p.exhausted]
    if not tasks or time.monotonic() >= deadline:
        return

    import multiprocessing

    ctx = multiprocessing.get_context("fork")
    reader, writer = ctx.Pipe(False)
    worker = ctx.Process(target=enumerate_large, args=(tasks, deadline, writer))
    worker.start()
    writer.close()
    try:
        while time.monotonic() < deadline:
            while reader.poll():
                try:
                    result = reader.recv()
                except EOFError:
                    return
                if isinstance(result, int):
                    tasks[result].exhausted = True
                else:
                    raise Found(result)
            remaining = [p for p in tasks if not p.exhausted]
            if not remaining:
                return
            # Bias the restarts towards assignments close to the limits,
            # without discarding any viable orientation.
            p = min(remaining, key=lambda t: t.best + t.rng.exponential(0.045))
            p.evolve(22, deadline, restart=True)
    finally:
        if worker.is_alive():
            worker.terminate()
        worker.join()
        reader.close()


class Solver:
    def __init__(self, b, deadline):
        self.b = b
        self.deadline = deadline
        self.rng = np.random.default_rng(928391)
        self.pool = []
        self.tried = set()
        self.fresh = []

    def remember(self, U, fresh=True):
        e = errors(self.b, U)
        if passes(e):
            raise Found(U)
        score = max(e[0], e[1], e[2] * 2, e[3] * 0.35)
        if np.isfinite(score):
            if fresh:
                self.fresh.append((score, U))
            self.pool.append((score, U))
            self.pool.sort(key=lambda v: v[0])
            del self.pool[40:]
        return max(e[:2])

    def correct(self, limit, steps, threshold, revisit=False):
        if revisit:
            candidates = self.pool.copy()
        else:
            candidates = sorted(self.fresh, key=lambda v: v[0])
            self.fresh.clear()
        tried = 0
        for score, U in candidates:
            if tried >= limit or time.monotonic() >= self.deadline or score > threshold:
                break
            key = (revisit, np.round(U, 6).tobytes())
            if key in self.tried:
                continue
            self.tried.add(key)
            V = polish(self.b, U, self.deadline, steps)
            self.remember(V, False)
            tried += 1

    def try_families(self, f, source, deep):
        tasks = []
        for family in source:
            if time.monotonic() >= self.deadline:
                return
            tasks.append(Problem(f, family, self.rng))
        tasks.sort(key=lambda p: (p.infeasible, p.rank))
        pending = []
        for p in tasks:
            if time.monotonic() >= self.deadline:
                return
            if p.infeasible:
                # Keep a starting point for numerical correction if the
                # estimated roots put the pulse just outside the limits.
                self.remember(p.make(p.upper))
                continue
            if p.size <= 4096:
                x = np.empty((p.size, p.dim), int)
                ids = np.arange(p.size)
                for v, top in enumerate(p.upper):
                    ids, x[:, v] = np.divmod(ids, top + 1)
                p.scores(x)
                p.exhausted = True
            else:
                p.evolve(3 if deep else 1, self.deadline)
                if p.size <= 65536 and not p.bad_scan:
                    p.enumerate(self.deadline)
            if p.best_x is not None:
                scan_err = self.remember(p.make(p.best_x))
                if not p.exhausted and not p.bad_scan and scan_err < 1.0e-5:
                    pending.append(p)
        self.correct(2, 45, 0.001 if deep else 0.45)
        if pending and deep:
            search_large(pending, self.deadline - 3)
            for p in pending:
                self.remember(p.make(p.best_x))

    def solve(self):
        b = self.b
        f = Factors(b)
        self.try_families(f, f.families(), True)
        # Tight and loose clustering handle, respectively, distinct zeros
        # very close together and multiple zeros split by roundoff.
        for tol in (4.0e-8, 3.0e-6, 2.0e-9):
            g = Factors(b, tol)
            self.try_families(g, g.families(), True)
            if time.monotonic() >= self.deadline:
                break
        if np.min(b.R) < 1.0e-8:
            self.try_families(f, f.joint_families(1.0e-4), False)
        self.correct(2, 100, 0.03, True)
        # For extremely small leading coefficients, use all adjacent
        # overlaps in a single fit instead of solving each separately.
        for tol, cut in [
            (4e-7, 5e-15),
            (0.0001, 5e-15),
            (2e-5, 5e-15),
            (0.0002, 5e-15),
            (0.001, 5e-15),
            (3e-6, 5e-16),
            (0.004, 5e-15),
            (0.0005, 1.0e-11),
            (0.002, 1.0e-9),
        ]:
            if time.monotonic() >= self.deadline:
                break
            g = Factors(b, tol, cut)
            self.try_families(g, g.families(), False)
            self.try_families(g, g.joint_families(), False)
        for ridge in (1.0e-4, 1.0e-6, 1.0e-3):
            if time.monotonic() >= self.deadline:
                break
            self.try_families(f, f.joint_families(ridge), False)
        self.correct(12, 450, 2.0, True)
        if not self.pool:
            return np.zeros((b.s, b.n), complex)
        # Retain the closest fit if the numerical search hits the time
        # limit. Keep both drive bounds hard even in that case.
        best = None
        best_err = np.inf
        for _, U in self.pool:
            theta = np.minimum(2 * np.arctan(abs(U)), b.peak)
            t2 = theta.ravel() ** 2
            worst = max(sum(np.roll(t2, i) for i in range(b.window)))
            if worst > b.budget:
                theta *= np.sqrt(b.budget / worst)
            V = np.tan(0.5 * theta) * np.exp(1j * np.angle(U))
            err = errors(b, V)[:2].max()
            if err < best_err:
                best, best_err = V, err
        return best


def recover(data, seconds=114):
    deadline = time.monotonic() + seconds
    bank = Bank(data)
    try:
        return Solver(bank, deadline).solve()
    except Found as solution:
        return solution.U


if __name__ == "__main__":
    U = recover(json.load(sys.stdin))
    json.dump(np.stack((U.real, U.imag), axis=-1).tolist(), sys.stdout, allow_nan=False)
    sys.stdout.write("\n")
