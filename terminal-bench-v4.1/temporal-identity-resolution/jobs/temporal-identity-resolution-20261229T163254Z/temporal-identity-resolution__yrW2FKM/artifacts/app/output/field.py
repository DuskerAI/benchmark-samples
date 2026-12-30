"""Allocate the two worker slots and the per-request wall clock across orders."""
import time
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED


def field(data, start):
    desk = data['desk']
    if desk == 'align':
        from align import Align as Solver
    elif desk == 'docket':
        from docket import Docket as Solver
    else:
        from screen import Screen as Solver
    deadline = start + 174
    solvers = [Solver(o,75253+813*i) for i,o in enumerate(data['orders'])]

    # A target, once met, needs no more time. Revisit unsolved orders in
    # rounds so a difficult instance cannot exhaust its batch's allowance.
    used = [0.0]*len(solvers)
    running = set()
    pending = {}
    with ThreadPoolExecutor(max_workers=2) as workers:
        while True:
            now = time.monotonic()
            if now<deadline:
                while len(pending)<2:
                    choices = [(int(any(i==k for k,s in running)),used[i],i)
                               for i,solver in enumerate(solvers)
                               if not solver.done and ((i,0) not in running or (i,1) not in running)]
                    if not choices:
                        break
                    _,cost,i = min(choices)
                    side = int((i,0) in running)
                    running.add((i,side))
                    interval = 0.35 if cost<0.3 else 1.5 if cost<2 else 3.5
                    fut = workers.submit(solvers[i].search,side,min(now+interval,deadline))
                    pending[fut] = (i,side,time.monotonic())
            if not pending:
                break
            complete,_ = wait(pending,return_when=FIRST_COMPLETED)
            for fut in complete:
                fut.result()
                i,side,began = pending.pop(fut)
                running.remove((i,side))
                used[i] += time.monotonic()-began
    return {'decisions':[solver.answer() for solver in solvers]}
