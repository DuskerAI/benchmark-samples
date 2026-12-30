# Pooling settlement risk

For a request with top-level `pool` (always accompanied by a `hearing`), return one additional top-level object `pool`. This is a separate procurement decision using the **same set of all lawful hearing trees** and the same vector of worst transcript losses `v` for each tree. Keep the deterministic `hearing` result unchanged. Do not restrict procurement to trees optimal in that exercise.

## Order of commitments

The clearinghouse can secretly draw a settlement policy. It first installs stations and publishes a probability distribution over trees. The opposing party chooses one correction scenario knowing the distribution **but not the draw**. Then one whole tree is drawn; the opposing party can see the draw when deciding how to spend that scenario's read-error allowance. The installation is the union of the stations of **all positive-probability trees**, charged once per station. Its price must be within the hearing budget. Unused installations are forbidden.

For probabilities p on the lawful trees, the exposure in scenario w is `sum(p[T] * v[T][w] for T in trees)`. First **minimize the largest exposure**, then **minimize the installation price**. There is no weighted-loss tie breaker here. Probabilities are unrestricted nonnegative reals summing to one. Pure policies are allowed. The input `pool` has one field, `tickets`, an array of nonnegative zero-based ranks.

## Count extreme winning distributions

Report only **extreme** distributions attaining both objectives. For installation S, take all distributions on trees using only stations in S and whose exposure in every scenario is at most the optimal largest exposure. A point is extreme if it is not the midpoint of two different points in this convex set. Use this test separately for each winning installation. Count a distribution once, not once per choice of binding scenarios, optimality proof, ordering of its support, or station superset. Distinct trees are distinct probability coordinates even if they give identical losses and use identical stations. In particular, a point splitting mass between two equal loss vectors cannot be extreme (mass can shift either way). Multiple trees with that same vector can instead give multiple extreme points. Do not merge points having the same expected losses.

Output exactly:

- `value`: `[largest_exposure,installation_price]` for the optimum, or null if no lawful tree exists. **All rational output quantities**, including zero and integral probabilities or exposures, are `[numerator,denominator]` in lowest terms, positive denominator. Installation prices, losses of individual trees and counts remain ordinary exact integers.
- `ways`: number of extreme winning distributions, zero if impossible.
- `spectrum`: sorted rows `[support_size,tight_mask,count]` for the extreme winners, in numeric order by the first two columns. The support size counts positive trees. Bit `1 << w` is set iff scenario w's exposure equals the optimal largest exposure **exactly**. Include every tight scenario. Omit zero counts.
- `mass`: map of every probe and settlement ID to the **sum** over extreme winners of the probability of drawing a tree starting with that ID. Use rational pairs, including `[0,1]` for unused actions. Do not divide by `ways`.
- `picks`: one result per ticket in input order. Null if out of range. Otherwise `{stations,exposure,draw}` with sorted installed station IDs, vector of rational exposures in input scenario order, and the list of positive draws. Each draw entry is `{tree,losses,stations,chance}` in the hearing ticket format with that tree's own station list and its additional rational probability `chance`.

Within one distribution list entries by **increasing loss vector** (distinct in an extreme point). Rank the distributions by the following keys in priority order: (1) the whole sorted installation ID list, (2) the whole sequence of `[losses,stations]` profiles in draw order, (3) the whole sequence of probabilities compared as **numbers**, (4) the whole sequence of trees in the recursive hearing order. Compare all sequences lexicographically; a proper prefix comes first. The ticket order does not depend on tight masks.

Pooled requests have 2–5 scenarios, at most 32 distinct `[losses,stations]` profiles among lawful trees and at most 6 tickets. A profile can describe more than 10^30 trees. Values can be closer than double precision can resolve. If there are no lawful trees, `spectrum` is empty, every mass is zero and all picks are null.

## Example

Use the two practice futures from HEARINGS.md. Use `"pool":{"tickets":[0]}` and this hearing instead:

```json
"hearing":{"depth":0,"stations":{},"budget":0,"weights":[2,7],"errors":[0,0],"probes":[],"settlements":[{"id":"A","claims":{},"losses":[0,4]},{"id":"B","claims":{},"losses":[2,0]}],"tickets":[]}
```

The guaranteed largest exposure is 4/3. A pure choice costs at least 2 in one future. The additional field is:

```json
"pool":{"value":[[4,3],0],"ways":1,"spectrum":[[2,3,1]],"mass":{"A":[1,3],"B":[2,3]},"picks":[{"stations":[],"exposure":[[4,3],[4,3]],"draw":[{"tree":["A"],"losses":[0,4],"stations":[],"chance":[1,3]},{"tree":["B"],"losses":[2,0],"stations":[],"chance":[2,3]}]}]}
```
