# Clearinghouse reconciliation service

## Running the service

`reconcile.py` handles two kinds of request. If `desk` is present, follow [FIELD.md](FIELD.md) and see [field_practice.json](field_practice.json) for examples. Otherwise use the audit rules below. Count distinct public statements, not the confidential histories that support them. Every requested field and every field order must be correct; sampling the population or returning a single best history is not enough.

Read one UTF-8 JSON object from stdin, write one UTF-8 JSON object to stdout (at most 2 MiB, no duplicate keys, integer numbers only) and exit zero. Use `/app/work` for development. Only `/app/output` is transferred. It must be a directory, not a symbolic link, containing `reconcile.py` and any helpers directly inside it. Submit at most 32 regular `.py` files totaling at most 2 MiB. No symbolic links, subdirectories or other entries are accepted except that `__pycache__` is ignored.

Each request starts `python3 -E -s -B /app/output/reconcile.py` offline as a fresh unprivileged user with no supplementary groups. The runtime has Python 3.13 and the installed packages listed in [FIELD.md](FIELD.md). The submission is read-only. The process group is terminated when the request ends.

- The working directory starts empty and writable. Both `HOME` and `NUMBA_CACHE_DIR` point there. The remaining environment is `PATH=/usr/local/bin:/usr/bin:/bin`, `LC_ALL=C.UTF-8`, `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1` (OpenBLAS and OpenMP default to one thread).
- The file-size limit is **8 MiB per file**, including scratch files and captured stderr. The stricter 2 MiB response limit still applies to stdout. Core dumps are disabled.
- Limits are 2 CPUs and 4 GiB RAM, 180 seconds per field request, 360 seconds per audit request and 2,400 seconds total for up to 51 requests. Times include startup, imports and compilation. Each desk sends one batch.

The examples are small; larger districts include branching hierarchies, interleaved questions and many tied policies.

## Release audit

Requests with `migration` additionally require the `migration` field described in [MIGRATION.md](MIGRATION.md). Compute it from the original releases, independent of provider appeals.

Requests with `futures` include `reserve`, `hearing` or both. Compute each present field separately; the scenarios do not modify either original release. See [RESERVES.md](RESERVES.md) for irreversible dispatch, [HEARINGS.md](HEARINGS.md) for the scenario format and adaptive settlements and [POOL.md](POOL.md) for risk pooling. `reserve`, `hearing`, `pool`, `migration` and `review` are optional inputs, **mandatory outputs when present**. Do not echo `futures`.

One input JSON object describes a reconciliation district. All dates are integer business days; record time `at` is an independent integer sequence. IDs and codes are case-sensitive ASCII letters, digits and underscores, ordered by ordinary string order (so `R10` precedes `R2`). Office, row, evidence and log records may arrive in any order. A request has these fields:

- `offices`: a tree of `{id,parent}` objects; one parent is null. This is the reporting hierarchy, **not** evidence that owners match.
- `rows`: transactions `{id,office,day,keys}`. Keys are possible local account numbers, not permanent identifiers.
- `evidence`: comparisons `{id,x,y,day}`. `x` is a row ID. `y` is a row ID or a literal company code prefixed by `@`. Comparison day is no earlier than either transaction. Rows compared belong to the same office or directly adjacent offices.
- `public`: ordered comparisons of the same form, additionally carrying a positive integer `fee`. Both rows of a public comparison belong to the same office. These are the only questions customers may see. Distinct questions can test the same thing. Each of these four tables has unique IDs within it.
- `log`: dated changes as defined below. `left` and `right` are two inclusive record-time cutoffs, `left < right`. `slack` is a two-element array of nonnegative integers, respectively for left and right. `select` is `gain`, `loss` or `keep`. `index` is a nonnegative integer.

## Rebuild each snapshot independently

A change has `{id,at,lo,hi,kind,key,value}`. Duplicate deliveries of the same ID are identical and have no extra effect. For a lookup on day d, consider only changes with `at <= cutoff` and `lo <= d < hi`. A `cancel` change targets the ID in `key`, always earlier in `(at,id)` order, and has null value. A considered change (even a cancellation) is live iff no live considered cancellation targets it. Multiple cancellations are **not** parity. Cancellation only operates on the overlapping days. For each other `(kind,key)` use the greatest live `(at,id)`; null value clears that slot, not a fallback to an older change. Missing slots are empty.

- `lease`: local key → company code. Ignore unleased keys. For each row, look up its keys on the transaction day. Follow `merge` from each resulting code on that same day until there is no successor. The **set** of terminal codes is the row's owner domain. It is nonempty. A history picks one such code per row; aliases are not separate histories.
- `merge`: company → successor company. These lookups are acyclic. For a comparison take the chosen transaction-day owners (or the literal code without `@`) and follow `merge` again, this time only on the comparison day. The bit is 1 iff these two terminal codes are equal, else 0. Do not replay intervening days, rewrite transaction-day assignments, or close evidence links transitively.
- `vote`: evidence ID → `[desired_bit,penalty]`, looked up on that comparison's day. An empty slot imposes nothing. A mismatch with null penalty forbids the history; other mismatches cost the indicated positive integer once per evidence ID. Add costs across the whole district. There is at least one legal history on each side. Public comparisons never impose costs.

## Compare publications, not histories

The optimum of a snapshot is the least legal cost. Release a history if its cost is at most the optimum plus that side's slack. A publication is the bit string in **input public order**, including leading zeros. Its excess on one side is the minimum cost among histories producing it minus that side's optimum, or **-1** if not released there. In particular, hidden alternatives with higher cost do not make extra publications or extra histogram entries. A bit string may have completely different witnesses on the two sides.

Return one object with exactly these fields. Counts and costs are exact JSON integers, never floats, strings, booleans or residues. Object key order is immaterial.

- `optima`: `[[left_cost,left_ways],[right_cost,right_ways]]`. Ways counts all legal **histories** attaining that snapshot's optimum, without slack.
- `spectrum`: sorted list of `[left_excess,right_excess,count]` for each nonempty bin, numeric ascending by the first two columns. Count **distinct publications** in the union of releases. Never include `[-1,-1,...]`.
- `ones`: array in public order. For each position count distinct publications of the selected class having a 1 there. `gain` means right only, `loss` left only, `keep` both, regardless of excess. Include all members of that class even if `index` is out of range.
- `word`: publication at zero-based `index` in the selected class sorted lexicographically (`0` before `1`), or null if out of range.
- `proofs`: `[left_proof,right_proof]`. Null on a side not releasing `word`, or both null if `word` is null. Otherwise give `{cost,ways,owners,misses}`. Cost is the minimum absolute cost for that word on that side, ways counts histories attaining **that** cost for the word. `owners` maps every row ID to its transaction-day code in the lexicographically first such history (compare code sequences in ascending row ID order). `misses` maps each mismatched evidence ID to its winning vote change ID in this history, excluding cleared or absent slots.
- `audit`: null for `keep` or null `word`. Otherwise explain the rejection on the **other** side. A certificate is a subset of the public IDs whose bits in `word`, taken jointly, agree with **no** released history there. Keep that snapshot's original optimum and cutoff budget fixed, even when testing subsets. A certificate is minimal iff removing any single ID stops it being a certificate. Count ID subsets, not orders, witnesses, or different values. Return `{sizes,fee,ways,ids}`: `sizes` is a sorted list of `[cardinality,count]` over **all inclusion-minimal certificates**, omitting zero bins. `fee` is the least sum of fees of a certificate; `ways` counts certificates at that fee; `ids` is the lexicographically first sorted ID list at that fee (ordinary sequence order). Fees are positive, so all cheapest certificates are minimal. Do not restrict the size histogram to cheapest or shortest certificates.

## Optional provider review

Some requests also have `review` = `{claims,providers}`. Only these requests require one more top-level response field, `review`. This is a separate appeal against the **right** snapshot, independent of `word`, `select` and `index`. `claims` maps public IDs to the bits an appellant asserts; unlisted answers are unconstrained. `providers` maps provider IDs to lists of evidence IDs they attest. A provider can attest in multiple offices and a comparison can require several providers.

For any subset S of providers, suspend them together. Drop a comparison's winning vote (even a hard vote) if **any** of its providers is suspended. Do not restore an older version. All other votes, leases, mergers and public questions are unchanged. Recompute the minimum legal cost with these votes removed. The appeal succeeds iff some legal history matches every claim and costs no more than **this new optimum** plus the right slack. Suspension may help or hurt. Do not count histories or distinct publications here; count provider subsets, including providers whose evidence is inactive.

For n providers (1–80), return `review` = `{accepted,minimal,swings}`:

- `accepted[k]` counts successful subsets of size k, for k = 0 through n.
- `minimal[k]` counts successful subsets of size k with **no successful proper subset**, not just no successful single removal. The empty subset qualifies if successful.
- `swings` maps each provider p to `[opens,closes]`. For k = 0 through n−1, `opens[k]` counts size-k subsets S excluding p that fail but succeed at S union {p}. `closes[k]` counts those that succeed but fail at S union {p}. Count the two directions separately, with the *same* S before and after. Include all zero entries.

For example, in the practice request add `"review":{"claims":{"Q0":1},"providers":{"P":["tie"],"Z":[]}}`. The right vote normally rules out this claim. The additional response is `{"accepted":[0,1,1],"minimal":[0,1,0],"swings":{"P":[[1,1],[0,0]],"Z":[[0,0],[0,0]]}}` under `review`.

## Operating envelope

At most 150 offices, two children per office, 1–4 rows and at most 24 joint owner choices per office per side before votes. At most 4 public questions per office, 320 total, 2,000 evidence rows, 12,000 log deliveries. Slacks are at most 6. Some districts have more than 10^25 distinct publications; others test highly correlated releases and large families of overlapping certificates. There is no promised relationship between the order of public bits, row IDs, dates and the office tree. Deliveries may be replayed in a different order or repeated. Only well-formed inputs are used.
