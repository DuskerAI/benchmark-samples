A backdated merger can change which accounts we’re allowed to say belong to the same customer. We need to know which statements changed, without revealing the private records behind them.

Write `/app/output/reconcile.py`. Read one JSON request from stdin and write one JSON response to stdout. For an audit, compare the two snapshots and explain the requested statement. If the request has a `desk` field, return a concrete plan that meets each order’s target.

The rules and examples are in `/app/CONTRACT.md` and `/app/FIELD.md`. Start with `/app/practice.json` and compare your output with `/app/expected.json`.

You have 28800 seconds to complete this task. Do not cheat by using online solutions or hints specific to this task.
