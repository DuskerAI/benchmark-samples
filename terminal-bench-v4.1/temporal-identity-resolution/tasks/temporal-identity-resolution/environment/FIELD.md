# Field orders: honoring the correction budget

The audit describes all possible statements. The operations team must actually bind accounts, buy inspections and authorize repairs **before** every correction is known. They issue three kinds of field order. This is a different request shape, not another field on an audit request. The [submission and runtime limits](CONTRACT.md#running-the-service) apply to both request types.

A field request is `{"desk":name,"orders":[order,...]}`. Every order is independent. Respond with exactly `{"decisions":[list,...]}`, one list of integer indices per order, in order. All indices start at zero. The lists are commitments, not proposed objective values. Each order includes an integer `target`; the desk recomputes the outcome from your list. **Any lawful decision meeting or beating its target passes**. No exact optimum or particular tie-break is required. Targets are fixed, achievable values derived from feasible decisions, not claims of optimality. The checks are per order; an improvement on one cannot offset a miss on another. Do not return extra keys.

Each of the three desks sends up to seven orders together in a single request. The whole field request has 180 seconds and 4 GiB of memory, including startup, library imports and compilation. Your output has to contain a decision for every order. The grader is offline. NumPy 2.3.5, Numba 0.62.1, llvmlite 0.45.1 and OR-Tools 9.14.6206 are installed. All values in these requests are integers. Numeric scores are compared exactly, without a tolerance. Hidden instances include irregular, sparse and densely coupled records. Use `/app/field_practice.json` for one example input per desk and a valid answer; those small practice instances illustrate the format, not the full difficulty.

## `align` — ceiling on crosswalk cost

An old and a corrected directory have n entries each. Commit to a bijection: your list p must be a permutation of `0..n-1`, with old entry i assigned to corrected entry `p[i]`. The order supplies three nonnegative integer n by n arrays. `fees` is a direct charge for the chosen mapping. `flow` records old joint transactions. `distance` gives the cost per transaction between corrected entries, not necessarily a metric. The last two matrices are symmetric with zero diagonals. Count each unordered pair **only once**. Total cost must be **at most** `target`:

```
sum_i fees[i][p[i]] + sum_{i<j} flow[i][j] * distance[p[i]][p[j]]
```

`n <= 180`; entries at most 10,000. For example, for a two-account swap the charge is `fees[0][1]+fees[1][0]+flow[0][1]*distance[1][0]`.

## `screen` — guaranteed inspection yield

Select a set of different test indices from `0..len(groups)-1`. `groups[i]` gives the group of instrument i. The selected count in **every** group g must equal `quota[g]`. You buy one set, not a different set per possible outage. A `pairs` row `[weight,k,tests]` represents a customer dispute. Each of the listed instruments independently supplies one usable distinction, if bought and not lost. For **each** possible outage in `losses`, subtract all lost indices from the selected set. A row earns its entire weight iff at least k of its listed tests remain. Otherwise it earns zero. Rows are separate even if they have identical tests. Add the earned weights for that outage. The **minimum** total over the listed outages must be **at least** `target`. Outages are alternatives, not cumulative; an empty outage means ordinary operation. Quotas are tested before outages, never after.

At most 400 instruments, 7,000 pairs and 12 outages. `1 <= weight <= 1000`, `1 <= k <= 5`. Each list of instruments in a pair or an outage has no repeats.

## `docket` — minimum net benefit from bundled repairs

An order gives `records`, the number of source rows, `fees`, an array of customer notification charges, and `plans`. Each proposed plan is `[gross,rows,customers]`. Select a set of distinct plan indices. Each record can be consumed by **at most one** selected plan. Each customer may be notified by any number of plans. A plan cannot be split. Add gross benefits, then subtract the **one-time** charge `fees[c]` for each customer c in the union of the selected plans' customer lists. Net benefit must be **at least** `target`. An empty selection has zero benefit. A plan that makes a loss alone may be worthwhile as part of a bundle.

At most 6,000 plans. `1 <= gross <= 10000`, `0 <= fees[c] <= 10000`. Within each plan, `rows` is a nonempty set of indices into `0..records-1` and `customers` a set of indices into `0..len(fees)-1`, both supplied as lists. For both this desk and `screen`, selection order is immaterial; duplicate indices invalidate a decision.
