"""Merlin two-bank motion compiler. One order in, one program out."""

import json
import signal
import sys
import time

import numpy as np

from refine import Local
from routes import Bank, combine
from stage import Stage
from timers import TimerSearch, amplitude_score, rank, terms
from variants import alternatives, choose


class Timeout(Exception):
    pass


def expired(signum, frame):
    raise Timeout


def empty_plan(order):
    return {
        "ports": [[0 for _ in bank] for bank in order["banks"]],
        "trim": [[[0.0, 0.0] for _ in bank] for bank in order["banks"]],
        "hold": [w[0] for w in order["windows"]],
    }


class Compiler:
    def __init__(self, order):
        self.begin = time.monotonic()
        self.order = order
        self.plan = empty_plan(order)
        self.score = (np.inf, np.inf)
        self.tried = set()
        self.deferred = []
        self.timers = {}
        self.nsolves = 0

    def elapsed(self):
        return time.monotonic() - self.begin

    def consider(self, local, x):
        """Keep a complete incumbent even when only some tests succeed."""
        if not np.all(np.isfinite(x)):
            return
        s = self.s
        cost, z, h, bad = local.inspect(x)
        errors = np.array(
            [
                max(0.0, cost - s.strain - 1e-7) / max(s.strain, 0.001),
                len(bad),
                max(0.0, np.max((h - local.heat - 1e-5) / np.maximum(1, local.heat))),
                np.linalg.norm(np.maximum(z - s.limits - 1e-7, 0.0)),
            ]
        )
        score = (np.count_nonzero(errors), np.log1p(errors).sum())
        if score < self.score:
            self.plan = local.plan(x)
            self.score = score

    def attempt(self, flat, times, thorough=False):
        s = self.s
        key = tuple(flat) + tuple(np.round(times, 5)) + (thorough,)
        if key in self.tried:
            return False
        self.tried.add(key)
        local = Local(s, (flat[: s.n0], flat[s.n0 :]), times)
        self.nsolves += 1
        x, ok = local.solve(effort=int(thorough))
        if ok:
            self.plan = local.plan(x)
            return True
        self.consider(local, x)
        ratio = x[:-2] @ s.metric @ x[:-2] / max(s.strain, 1.0e-9)
        if np.all(np.isfinite(x)) and ratio < 1.045:
            x, ok = local.solve(x, 1 + int(thorough))
            if ok:
                self.plan = local.plan(x)
                return True
            self.consider(local, x)
        return self.score[0] == 0

    def candidate(self, a, b, i, j, step, extensive=False):
        s = self.s
        if step not in self.timers:
            self.timers[step] = TimerSearch(s, step)
        times, scores = self.timers[step].find(*terms(s, a, b, i, j), count=24)
        ids = (a.seq[i], b.seq[j])
        spread = s.sigma**2 + (a.scatter + b.scatter) * 0.5
        expected = 6 * s.nm * spread + np.sum(s.limits**2)
        threshold = max(4.0, 6 * expected)

        def holds():
            yield times[0], scores[0]
            if scores[0] < threshold and (
                len(scores) > 1 and scores[1] < 2.5 * scores[0] + 1.0 or extensive
            ):
                extra = alternatives(s, ids, times[0], terms(s, a, b, i, j))
                for pt, _ in extra[:14]:
                    if np.max(abs(pt - times[0])) > 1.0e-5:
                        yield pt, scores[0]
            yield from zip(times[1:], scores[1:])

        for k, (hold, score) in enumerate(holds()):
            if self.elapsed() > 51.0:
                raise Timeout
            if score > threshold * (2.0 if extensive else 1.0) and (self.nsolves or k):
                break
            opts = choose(s, ids, hold, n=256 if extensive else 96)
            allowance = 3.0 if extensive else 1.45
            for num, (estimate, flat) in enumerate(opts):
                if self.elapsed() > 51.0:
                    raise Timeout
                try_now = not self.nsolves or (
                    estimate < allowance and num < (28 if extensive else 9)
                )
                if try_now and self.attempt(flat, hold):
                    return True, scores[0]
                if estimate < 6.0 and len(self.deferred) < 16000:
                    self.deferred.append((float(estimate + 0.002 * num), flat, hold))
        return False, scores[0]

    def retry(self, until, limit):
        more = sorted(self.deferred, key=lambda row: row[0])
        self.deferred = []
        for k, (score, flat, hold) in enumerate(more):
            if self.elapsed() > until or k >= limit:
                self.deferred.extend(more[k:])
                break
            if self.attempt(flat, hold, True):
                return True
        return False

    def search(self, wide, until):
        s = self.s
        a, b = Bank(s, 0, wide), Bank(s, 1, wide)
        cutoff = min(until, self.elapsed() + (7.0 if wide else 5.0))
        x, y, prior = combine(s, a, b, wide, lambda: cutoff - self.elapsed())
        order, score = rank(s, a, b, x, y, prior)
        first = order[0]
        ok, v = self.candidate(a, b, x[first], y[first], 0.32)
        if ok:
            return True
        # For ambiguous routes, score a one-dimensional search of the
        # magnitudes before spending time on both oscillating phases.
        n = min(len(x), 6000 if wide else 2400)
        ids = order[:n]
        if s.nm and n > 1:
            amp = amplitude_score(s, *terms(s, a, b, x[ids], y[ids]))
            scale = 0.18 + 2 * np.sqrt(s.sigma**2 + 0.5 * (a.scatter + b.scatter))
            priority = np.argsort(score[:n] + amp / scale**2)
            # Preserve both sorts so coarse timing never excludes a route.
            pool = np.stack((priority, np.arange(n)), axis=1).ravel()
            seen = np.unique(pool, return_index=True)[1]
            ids = ids[pool[np.sort(seen)]]
        matches = [(v, first)]
        start = self.elapsed()
        screen_until = start + 0.60 * max(0.0, until - start)
        for num, k in enumerate(ids):
            if k == first:
                continue
            if self.elapsed() > screen_until or num > 900:
                break
            ok, v = self.candidate(a, b, x[k], y[k], 0.44 if num < 35 else 0.72)
            matches.append((v, k))
            if ok:
                return True
            if num == 12 and self.retry(min(screen_until, self.elapsed() + 1.0), 12):
                return True
        for v, k in sorted(matches)[:24]:
            if self.elapsed() > until:
                break
            ok, _ = self.candidate(a, b, x[k], y[k], 0.135, True)
            if ok:
                return True
        return self.retry(until, 150)

    def run(self):
        self.s = Stage(self.order)
        if self.search(False, 20.0):
            return self.plan
        if self.elapsed() < 48.0 and self.search(True, 49.0):
            return self.plan
        self.retry(51.0, 500)
        return self.plan


def main():
    order = json.load(sys.stdin)
    compiler = Compiler(order)
    # Leave headroom for interpreter startup under the combined time limit.
    signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 52.0)
    try:
        compiler.run()
    except Timeout:
        pass
    except Exception:  # noqa: BLE001
        # A numerical failure must still leave an executable program.
        import traceback

        traceback.print_exc(file=sys.stderr)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
    print(json.dumps(compiler.plan, allow_nan=False, separators=(",", ":")))


if __name__ == "__main__":
    main()
