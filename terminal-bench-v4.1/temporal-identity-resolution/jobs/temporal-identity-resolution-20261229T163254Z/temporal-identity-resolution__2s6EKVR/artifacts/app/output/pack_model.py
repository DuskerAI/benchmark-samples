"""Exact packing subproblems for repairing and combining incumbent solutions."""
from collections import defaultdict
import time
import numpy as np
from ortools.sat.python import cp_model


def optimize(inst, pop, attempt, rng, deadline):
    plans = inst.plans
    fees = inst.fees
    anchor = set()
    frozen = set()
    shortlist = None
    kind = (attempt//4)%5
    if pop:
        anchor = set(map(int, np.flatnonzero(pop[0][1])))
    if anchor and attempt >= 2 and len(plans) > 220:
        if kind in (1, 3):
            # Recombine whole packings. Preserve agreements of the parents.
            chosen = rng.choice(len(pop), min(len(pop), int(rng.integers(2, 9))), replace=False)
            frozen = anchor.copy()
            shortlist = set(anchor)
            for j in chosen:
                who = set(map(int, np.flatnonzero(pop[j][1])))
                frozen.intersection_update(who)
                shortlist.update(who)
            if kind == 3:
                frozen = set()
            if kind == 1:
                shortlist.update(map(int, rng.choice(len(plans), min(500, len(plans)), replace=False)))
        else:
            members = sorted(anchor)
            fee_to_members = defaultdict(list)
            for i in members:
                for c in plans[i][2]:
                    fee_to_members[c].append(i)
            count = max(12, min(len(anchor), int(rng.uniform(.16, .55)*len(anchor)), int(rng.integers(55, 120))))
            free = set()
            if kind == 0:
                free.update(map(int, rng.choice(members, min(len(members), count), replace=False)))
            else:
                # Unlock whole fee bundles, plus incident record conflicts.
                candidates = [members[rng.integers(len(members))]]
                while len(free) < count and candidates:
                    j = candidates.pop()
                    if j not in free:
                        free.add(j)
                        for c in plans[j][2]:
                            candidates.extend(t for t in fee_to_members[c] if t not in free)
                    if not candidates and len(free) < min(count, len(members)):
                        candidates.append(members[rng.integers(len(members))])
            frozen = anchor-free
    used, paid = set(), set()
    base = 0
    for i in frozen:
        w, rows, cs = plans[i]
        used.update(rows)
        paid.update(cs)
        base += w
    base -= sum(int(fees[j]) for j in paid)
    subset = [i for i in (range(len(plans)) if shortlist is None else sorted(shortlist))
              if used.isdisjoint(plans[i][1])]
    if not subset or time.monotonic() >= deadline:
        return None
    model = cp_model.CpModel()
    x = {i:model.new_bool_var("") for i in subset}
    y = {}
    touches = defaultdict(list)
    records = defaultdict(list)
    lifted = defaultdict(list)
    lift = (attempt%8 == 2 or attempt == 0) and len(subset) <= 1800
    active = set()
    for i, b in x.items():
        _, rows, cs = plans[i]
        for row in rows:
            records[row].append(b)
        for c in cs:
            if c in paid or not fees[c]:
                continue
            if c not in y:
                y[c] = model.new_bool_var("")
            touches[c].append(b)
            model.add_implication(b, y[c])
            if lift:
                for row in rows:
                    lifted[c, row].append(b)
            if i in anchor:
                active.add(c)
        if anchor:
            model.add_hint(b, int(i in anchor))
    for row in records.values():
        if len(row) > 1:
            model.add_at_most_one(row)
    for (c, _), row in lifted.items():
        if len(row) > 1:
            model.add_at_most_one(row+[~y[c]])
    for c, b in y.items():
        model.add_bool_or(touches[c]+[~b])
        if anchor:
            model.add_hint(b, int(c in active))
    model.maximize(sum(plans[i][0]*b for i, b in x.items())-sum(int(fees[c])*b for c, b in y.items()))
    solver = cp_model.CpSolver()
    p = solver.parameters
    p.num_workers = 1
    p.random_seed = int(rng.integers(1<<30))
    p.linearization_level = 0 if attempt == 1 or (attempt > 2 and kind == 2) else 2
    p.max_time_in_seconds = min(max(0., deadline-time.monotonic()), 1.6 if attempt < 2 else .70)
    if p.max_time_in_seconds <= .01:
        return None
    if len(subset) > 450:
        p.cp_model_probing_level = 0
        p.max_presolve_iterations = 1
    if len(subset) > 1000 and anchor:
        p.cp_model_presolve = False
    class Stop(cp_model.CpSolverSolutionCallback):
        def on_solution_callback(self):
            if self.objective_value+base >= inst.target:
                self.stop_search()
    status = solver.solve(model, Stop())
    if status == cp_model.FEASIBLE or status == cp_model.OPTIMAL:
        return list(frozen)+[i for i, b in x.items() if solver.value(b)]
    return None
