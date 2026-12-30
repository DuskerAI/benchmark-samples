"""Time sharing between independent field orders."""
from concurrent.futures import ThreadPoolExecutor
from time import monotonic


def field(data):
    start = monotonic()
    deadline = start + 173.0
    if data['desk'] == 'align':
        from align import Align as Solver
    elif data['desk'] == 'screen':
        from screen import Screen as Solver
    else:
        from docket import Docket as Solver
    solvers = [Solver(o, 14121 + 701*i) for i, o in enumerate(data['orders'])]
    # Give every order a first search, then redistribute time from those
    # already at target. Native kernels release the GIL during search.
    with ThreadPoolExecutor(max_workers=2) as pool:
        duration = 0.35
        while monotonic() < deadline:
            active = [s for s in solvers if not s.done()]
            if not active:
                break
            for i, s in enumerate(active):
                now = monotonic()
                if now >= deadline:
                    break
                end = min(now+duration, now+(deadline-now)/(len(active)-i))
                jobs = [pool.submit(s.run, lane, end) for lane in range(2)]
                for job in jobs:
                    job.result()
            duration = min(12, duration*4)
    return {'decisions': [s.solution() for s in solvers]}
