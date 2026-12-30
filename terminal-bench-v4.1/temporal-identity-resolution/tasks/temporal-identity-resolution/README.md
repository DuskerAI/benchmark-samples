# Temporal Identity Resolution

## Task Metadata

- **Author:** dusker-ai (aditya.maurya@dusker.ai)
- **Category:** `Software`
- **Tags:** <code>entity-resolution</code> <code>bitemporal-data</code> <code>provenance</code> <code>data-quality</code>
- **Expert time:** 48 hours
- **Agent timeout:** 8 hours
- **CPUs:** 2
- **Memory:** 4 GB

See [instruction.md](instruction.md) for the full task instruction. Additional information on the task environment and verifier can be found in [task.toml](task.toml).

## Change Log

- [#02](task.toml) `4.4.0` Tightened the guaranteed yield on the three largest inspection orders. Their targets now allow 0.15% below a feasible panel's worst outage yield instead of 0.20%. All other targets, audits and resource limits are unchanged.
- [#02](task.toml) `4.3.1` Fixed the reference planner for inspection orders with no disputes, no instruments, a zero target or a forced panel. Documented the submission and runtime limits. Scored orders, targets and audits are unchanged.
- [#02](task.toml) `4.3.0` Eased the coverage targets for the three largest inspection orders. Two appeals now cover fewer offices, and the largest unpriced reissue groups questions into local blocks. The same memory and time limits apply.
- [#02](task.toml) `4.2.0` Raised the minimum coverage required for the three largest inspection orders. The other 18 field orders, audit requests and time limits are unchanged.
- [#02](task.toml) `4.1.0` Added planning margins to the tightest inspection and repair orders. All 21 orders still require legal decisions and each must meet its own published target. The release audits and crosswalk ceilings are unchanged.
- [#02](task.toml) `4.0.0` Added field orders for crosswalks, inspection coverage and compatible repairs.

## Difficulty explanation
One program must handle exact release audits and three kinds of field orders. The audits count distinct public statements and contingent policies. Field orders require concrete decisions: moving one account changes costs for its trading partners, an inspection panel must work through every listed outage, and two repairs can share a notification fee but not a source record. Every order must meet its own target within the desk's shared time budget.

## Solution explanation
For audits, the oracle groups public answers by conditional costs on the office tree, counts compatible future statements, and ranks hearing policies and extreme lotteries. For requests with a `desk` key it uses three seeded searches with Numba-compiled inner loops:

- `align`: Cache the cost of swapping assignments, use tabu search from multiple permutations, then improve the best crosswalk with swaps and three-cycles.
- `screen`: Fill each quota directly when any legal panel suffices or only one exists. Otherwise exchange instruments within a quota group and update the coverage gained or lost in each outage, keeping the panel with the best worst-case yield.
- `docket`: Remove conflicting repairs and refill the freed records. Simulated annealing accepts or rejects the whole change, accounting for each customer's fee only once.

## Verification explanation
Harbor transfers only `/app/output` to a separate offline verifier: up to 32 regular Python files totaling at most 2 MiB, including `reconcile.py`. The grader makes them read-only and runs each request under a fresh unprivileged user in an empty working directory. The program must read one UTF-8 JSON object from stdin, write one to stdout (at most 2 MiB, no duplicate keys) and exit zero.

The verifier uses the same digest-pinned Python 3.13 slim Bookworm image and locked package versions as the agent, including OR-Tools 9.14.6206, NumPy 2.3.5, Numba 0.62.1 and llvmlite 0.45.1. Each field batch has 180 seconds including compilation. Each audit request has 360 seconds. The combined limit is 2,400 seconds.

Audits must match `certified.json` exactly. For field orders, the grader checks the submitted indices and recomputes cost, minimum outage yield or net benefit against the targets in `commitments.json`. Any legal plan meeting its target passes; no particular optimum is required. Reward is 1 only if all orders and audit checks pass.

## Relevant experience
Tree dynamic programming, quadratic assignment, robust coverage, weighted set packing and incremental scoring in NumPy or Numba are useful here.
