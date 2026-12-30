"""Search the three field desks with a shared wall clock per batch."""
import time
import threading
from concurrent.futures import ThreadPoolExecutor
import numpy as np


def field(req, start):
    desk = req['desk']
    if desk == 'align':
        from alignment import Alignment as Solver
    elif desk == 'screen':
        from screening import Screening as Solver
    else:
        from docket import Docket as Solver
    jobs = [Solver(order, i) for i,order in enumerate(req['orders'])]
    deadline = start + 174
    # First try every order, then redistribute the unused time of solved orders.
    with ThreadPoolExecutor(max_workers=2) as workers:
        for length in (0.65, 3.2, 9., 25., 1000.):
            remaining = [job for job in jobs if not job.done]
            for j,job in enumerate(remaining):
                now = time.monotonic()
                end = min(now+length, now+(deadline-now)/(len(remaining)-j))
                if now >= end:
                    break
                tasks = [workers.submit(job.search, worker, end) for worker in range(2)]
                for task in tasks:
                    task.result()
    return {'decisions':[list(map(int, j.answer)) for j in jobs]}


class Search:
    def __init__(self, order, idx):
        self.order = order
        self.target = order['target']
        self.seeds = [np.random.default_rng(731+420*idx+j) for j in range(2)]
        self.lock = threading.Lock()
        self.done = False
        self.answer = []
        self.value = None
        self.rounds = [0,0]
        self.pool = []

    def report(self, score, solution):
        # Internally all desks maximize (alignment uses negative cost).
        with self.lock:
            if self.value is None or score > self.value:
                self.value = score
                self.answer = self.indices(solution)
                if score >= self.target:
                    self.done = True
            if not any(old == score for old,_ in self.pool):
                self.pool.append((score,solution.copy()))
                self.pool.sort(key=lambda x:-x[0])
                del self.pool[14:]

    def elites(self):
        with self.lock:
            return list(self.pool)
