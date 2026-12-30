# Clearing disputed notices under uncertain corrections

When `hearing` is present, return an additional object `hearing`. This exercise is independent of the ordinary audit, provider appeal, migration and reserves. The desk must settle a disputed notice without knowing which backdated correction will survive. It can promise some answers to obtain information. Promises are irreversible. A policy, not a separate plan chosen with hindsight for each correction, is required.

## Futures

The shared top-level `futures` array is in scenario order. An entry `{through, log, slack}` describes a fresh snapshot of the **original** ledger with this entry's extra log deliveries appended, at inclusive cutoff `through`, with its own slack. Apply the full CONTRACT rules, including cancellations and duplicate deliveries. Never inherit deliveries from another future. All futures have legal histories and satisfy the original operating limits, including `slack` in 0..6. Even two identical snapshots at different indices are different scenarios. No future changes the two original releases.

For claims (a map of public IDs to bits), a scenario's excess is the least cost of a legal history matching every claim minus the unrestricted optimum for that scenario. The claims are admissible there iff this excess exists and is at most that future's slack. Omitted questions are free. Histories need not agree across scenarios or across transcripts. Claims must be *jointly* admissible: never add separately computed excesses. Claims do not change the optimum.

## Input and policies

The `hearing` object contains:

- `weights`, `errors`: arrays in scenario order of positive integer stakes and nonnegative error allowances. The scenario is fixed for a hearing, not redrawn at each step.
- `stations`: a map of station ID to positive integer installation cost. `budget` is a limit on installation cost across the **entire policy tree**. Buy each station used anywhere in the tree once; count even stations used only on mutually exclusive transcripts. There is no other installation charge. Do not buy anything not used.
- `depth`: maximum number of probes per root-to-leaf path. A probe ID can occur at most once **per path**, but in multiple separate branches. Probes sharing a station can be used separately.
- `probes`: list of `{id, station, fee, claims, reads}`. Using the probe first commits to its claims, then incurs its nonnegative integer fee and receives a bit. `reads[w]` is a pair of nonnegative integers: error units consumed in scenario w to return 0 or 1 respectively. At least one entry is zero. All affordable returns are possible, not just the cheapest. Error units accumulate along one transcript; station budget and fees never affect the error allowance.
- `settlements`: list of `{id, claims, losses}`. A settlement ends the hearing, adding its claims and a nonnegative integer loss `losses[w]` in scenario w. It requires no station. Probes and settlements have distinct IDs across both lists, following the CONTRACT alphabet. Distinct IDs denote distinct actions even when otherwise identical.
- `tickets`: list of nonnegative zero-based indices, possibly repeated.

At the root all scenarios are possible with their full allowances and no promises. At **each** node choose one action for all scenarios still possible there. The accumulated claims including this action cannot conflict and must be admissible in **every** currently possible scenario, before seeing the read. A probe has exactly one subtree for each possible bit. In a subtree retain precisely those scenarios able to produce its bit and debit the respective error units. Allowances in a sibling are unaffected. Keep all promises from the path. A probe with just one possible return or one conveying no information is still allowed. Stop only by choosing a settlement; this can be done even at depth zero and before spending the full budget. Never include decisions or count choices on unreachable branches.

## Global score and tickets

At a reachable settlement, the total loss in scenario w is the sum of probe fees on the path, this settlement's `losses[w]` and the **one** excess for all the path's combined claims in w. Let `v[w]` be the maximum of these totals over transcripts reachable in scenario w, using the same policy. The worst transcript need not be the same for two scenarios.

Minimize this tuple lexicographically:

1. `max(v)`;
2. `sum(weights[w] * v[w])`;
3. total installation cost of the used station union.

This is one global objective. Do not impose local optimality or minimum depth on branches. Even a locally inferior choice can belong to a tied best policy if another transcript dominates its cost or a different branch already needs its station. Count distinct **trees**, not distinct scores, scenario loss vectors, readings or hidden histories.

Represent a settlement as `[id]` and a probe as `[id, child0, child1]` with null for an impossible child. Order trees by ordinary ASCII string order of their root IDs (not input order), then recursively by the 0 child, then the 1 child; null sorts first. Return `hearing` with exactly:

- `score`: the best three-integer tuple as an array, or null if no policy is lawful.
- `ways`: number of trees attaining the best score, zero if none.
- `roots`: map of **all** probe and settlement IDs to the number of best trees starting with that action, including zeros.
- `risk`: for each scenario w in order, the sorted list of `[loss,count]` for distinct `v[w]` among best trees, omitting zero counts.
- `picks`: for each ticket in input order the object `{tree, losses, stations}` for that best tree, or null if out of range. `losses` is its vector v, `stations` the sorted list of installed IDs. Do not sort trees by either of these.

There are 2–9 futures for a hearing, at most 12 probes, 12 settlements, 10 stations, depth at most 6, allowances at most 3 and at most 8 tickets. Counts and ranks can exceed 64 bits. Costs and stakes use exact integer arithmetic.

## Example

On `practice.json`, add `"futures":[{"through":3,"log":[],"slack":0},{"through":4,"log":[],"slack":0}]`. For the following extra field the only common choice before reading is the test. The terminal promises can differ after it.

```json
"hearing":{"weights":[1,2],"errors":[0,0],"stations":{"desk":3},"budget":3,"depth":1,"probes":[{"id":"read","station":"desk","fee":1,"claims":{},"reads":[[0,1],[1,0]]}],"settlements":[{"id":"join","claims":{"Q0":1},"losses":[0,0]},{"id":"split","claims":{"Q0":0},"losses":[0,0]}],"tickets":[0,1]}
```

```json
"hearing":{"score":[1,3,3],"ways":1,"roots":{"read":1,"join":0,"split":0},"risk":[[[1,1]],[[1,1]]],"picks":[{"tree":["read",["join"],["split"]],"losses":[1,1],"stations":["desk"]},null]}
```
