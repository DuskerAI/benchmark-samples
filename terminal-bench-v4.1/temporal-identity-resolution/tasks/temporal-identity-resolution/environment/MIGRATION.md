# Reissuing customer statements

When `migration` is present, also return `migration` as described here. All other fields in the release audit stay unchanged. The company needs to know which old statements can be replaced automatically, and where reciprocal ties could lead to conflicting replacements. Measure the whole released population, not a sample of histories. The hierarchy describes evidence, not the order in which reissues are processed.

The initial old pool is **loss** (released on the left only); the new pool is **gain** (released on the right only). A publication present on both sides retains its existing account and must not compete. Pools are sets of distinct full public strings. The ordinary `select`, `index`, and optional provider review have no effect on this exercise.

`migration` contains:

- `fixed`: public IDs whose answers must agree across a replacement.
- `charges`: a list of `[price, ids]` for notification bundles. A bundle costs its positive integer price **once** if at least one listed answer changes. Add all triggered charges. Bundles may overlap, be identical, or leave some changes free. These prices replace the certificate fees for this exercise.
- `limit`: maximum affordable total price, inclusive. A pair is eligible only if it agrees on the fixed IDs and is affordable.
- `tickets`: a list of `[pair_index, rectangle_index]` giving two nonnegative, zero-based ranks per round. There are as many rounds as entries. No wrap-around.

In each round use the pools at the **start** of that round. Each old statement nominates **all** of its cheapest eligible new statements, and each new statement independently nominates all of its cheapest eligible old statements. If none is eligible it nominates nobody. A link is reciprocal when each endpoint nominates the other. Approve a reciprocal link only when **each endpoint made exactly one nomination**, before filtering for reciprocity. Remove both endpoints of every approved link simultaneously. Recompute nominations from scratch on the remaining pools next round, even for statements that previously nominated someone. Never break ties, use global matching, or delete a tied or unconnected statement. Continue reporting rounds even after the pools stop changing.

Return `migration` as an array of round objects in ticket order, each with exactly these fields, all measured **before** that round's removals:

- `pool`: `[old_count,new_count]`.
- `bands`: sorted rows `[price,old_count,new_count,links,approved]` for every distinct nomination price. Count each statement with that cheapest price once on its side, including ones with only unreciprocated nominations. `links` and `approved` count reciprocal and approved pairs at that price respectively, not endpoints. Omit empty bands and statements without nominations. Price zero is a normal band.
- `forks`: `[old_forks,new_forks]`. An old fork consists of one old statement and an unordered pair of different new statements, both linked reciprocally to it. A new fork reverses the sides. Count all forks, including those in larger ties.
- `rectangles`: number of ways to choose two **different** old statements and two **different** new ones such that all four cross-links are reciprocal. Each choice counts once, not once per orientation or possible matching.
- `flips`: for each public position in input order, how many **approved** links change it.
- `pair`: the approved pair `[old,new]` at `pair_index` or null if out of range. Sort pairs lexicographically by old string, then new string.
- `rectangle`: the rectangle at `rectangle_index` or null if out of range. Represent a rectangle as `[a,b,c,d]` with old strings `a < b` and new strings `c < d`. Sort these four-string tuples lexicographically, first by **all of a**, then b, c, d. All strings use the original public order, with 0 before 1. Do not sort either list by price.

The operating limits in `CONTRACT.md` apply. At most 12 rounds, 400 bundles, `0 <= limit <= 12`. Counts and ranks can exceed 64 bits. Large districts can have exponentially many distinct statements, reciprocal links and rectangles.

## Practice

Add `"migration":{"fixed":[],"charges":[[1,["Q1"]],[1,["Q2"]]],"limit":1,"tickets":[[0,0]]}` to `practice.json`. The old statements are 100 and 111, the new ones 001 and 010. All four links cost one, each statement has two choices, and none is approved. The additional response field is:

```json
"migration":[{"pool":[2,2],"bands":[[1,2,2,4,0]],"forks":[2,2],"rectangles":1,"flips":[0,0,0],"pair":null,"rectangle":["100","111","001","010"]}]
```
