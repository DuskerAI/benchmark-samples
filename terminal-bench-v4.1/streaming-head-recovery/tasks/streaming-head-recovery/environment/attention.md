# Attention bank

`/app/factory/attention.json` is a worked request and answer for a **direct** bank. A calibration with `panels` instead uses the **rotor** electronics described below. Neither version has per-head test points.

## Normal operation

Calibration gives `shape = [q,k,v]` and `heads = H`. Each head h has a fixed nonzero real q-by-k matrix W_h and a nonzero real gain vector c_h of length v. Both can have either sign. There is no gain normalization or additional temperature. The Frobenius norms of W_h and Euclidean norms of c_h lie in [0.1, 3]. On both versions all measurements are noiseless apart from floating-point rounding. Rank, incidence and uniqueness conditions below are well separated; no near coincidences have to be resolved.

A probe contains `window` and a nonempty `steps` array. Each step is `[tick, keep, query, key, value]` with vector lengths q−1, k−1, v. Ticks are strictly increasing integers. Start every probe with empty history and scalar output y = 0. At each step i:

* Append tanh(y) to the current query to form Q. Use the preceding output even if the preceding row was not retained or has expired.
* Attend to the current row **always**, and to exactly the earlier rows j with `keep` = 1 and tick difference d = tick_i − tick_j ≤ `window`. For each visible row form K_j by appending d/(1+d) to its key, using d = 0 for self.
* Head h takes a softmax over those rows with logits Qᵀ W_h K_j. Its scalar output is the weighted average of c_hᵀ value_j under those probabilities. Replace y by the sum of the H head outputs. Only a row with `keep` = 1 remains available to later steps.

Return the **last y** of each probe in order. Ticks and windows are integers in [0, 10000], keep is 0 or 1, vector entries are in [−40, 40], and a probe has 1–24 steps. Logits need not be small.

## Direct banks

Here each W_h has **rank one**.

In test mode feedback, positions, and masking are disconnected. Q and K are driven on **all** pins. The softmax sees one active row with key tK and arbitrary value z, plus **two** rivals with zero keys and zero values. Write F(t;Q,K) for the v-vector such that the bank output is F(t;Q,K)ᵀ z. Thus

    F(t;Q,K) = sum_h c_h exp(t Qᵀ W_h K) / (2 + exp(t Qᵀ W_h K)).

The calibration arrays are ordinary derivatives at t = 0, not Taylor coefficients. Indices start at 0.

* `slope[i][j]` is the v-vector F′ for Q = e_i, K = e_j. Its shape is q × k × v.
* For n pins, list pairs (i,j), 0 ≤ i ≤ j < n, in lexicographic order. The drive for (i,i) is e_i; for (i,j) with i < j it is e_i + e_j. `curvature[u][w]` is the v-vector F″ for query drive u from the q-pin list and key drive w from the k-pin list. Shape: q(q+1)/2 × k(k+1)/2 × v.

### Direct population guarantees

3 ≤ q ≤ 4, q ≤ k ≤ 6, 1 ≤ v ≤ 4, 1 ≤ H ≤ 28.

Group heads by the **line** of c_h (nonzero proportionality, including opposite signs). Group count g, sizes and lines are not logged. Treat the W_h as vectors of length N = qk when referring to linear independence.

* If H ≤ N the W_h are independent. Gain lines need not be independent, and heads from different groups can share a query or key factor.
* If H > N the W_h span the full space. Removing **any** one group leaves fewer than N independent matrices. Here 3 ≤ v ≤ g ≤ 2v−2, and any v gain lines are independent.
* For each group let S be the span of its r matrices, r ≤ (q−1)(k−1)+1. Over the complex numbers S contains only finitely many rank-one directions (matrices up to nonzero scale), all simple: at any such abᵀ the only matrices of the form axᵀ + ybᵀ in S are multiples of abᵀ. There can be **more** than r real rank-one directions.
* For a group write c_h = γ_h c for any fixed representative c of its line. Among bases of S consisting of real rank-one matrices, only the true directions allow the group's array `sum_h γ_h W_h ⊗ W_h` to be written as a sum of scalar multiples of basis elements squared (B ⊗ B). Order and rescaling are immaterial. Here ⊗ denotes the outer product after flattening matrices. This is a uniqueness guarantee, not an extra trace.

## Rotor banks

Here v = 1 (write gains as scalars), 4 ≤ q ≤ k ≤ 15, 11 ≤ H ≤ 16. **No individual matrix rank restriction** applies. Write w_h for W_h flattened in row-major order, N = qk and n = H−2. There are p = 3–10 panels, with N = pn−(p−1).

The encoder rejects two modes. The H columns w_h span dimension n. There exists an ordering h = 0,…,H−1 and nonzero real scales s_h such that

    sum_h cos(θ_h) w_h/s_h = sum_h sin(θ_h) w_h/s_h = 0.

`encoder` is either the increasing array of angles θ_h in [0,π) in radians, or `"uniform"` for θ_h = πh/H. The scales and head identities are **not** recorded.

Rotor test mode disconnects masking, feedback and positional inputs. It can accumulate several query-key products before firing the softmax, so a test drive X is an arbitrary length-N row, not necessarily a flattened outer product. Presented with X, the head gives active probability

    P_h(X) = exp(X w_h) / (2 + exp(X w_h))

against two zero rivals. All derivatives below are ordinary derivatives evaluated at zero.

### Pickup panels

Each object in `panels` has `drives` D of shape n × N. For amplitudes a of length n the active drive is aᵀD. A panel bypasses the normal gains. It sums into three channels with unknown, nonzero real pickup vectors b_h of length 3, **unrelated across panels** and unrelated to the gains. A `pilot` of 1 introduces one extra test-only component, a `pilot` of 0 none. Thus for r = H + `pilot` the panel signal is

    G(a) = sum_i b_i exp(aᵀ z_i) / (2 + exp(aᵀ z_i)).

Here i runs over the H heads with z_h = D w_h, plus any pilot with its own unknown nonzero real z and pickup. Pilots are local and never run in normal operation.

`bridge` is a list of three-vectors ∂²G/∂a_j∂a_l at zero, for 0 ≤ j ≤ l < n in lexicographic order **omitting** pairs with j ≥ n−`loss`. The integer `loss` is 0–2. Cross terms with just the second index in the lost range are present.

### Output monitor

The remaining arrays use the normal gains, with no pilots. Every row is `[X_0, …, X_(N−1), reading]` for one test drive X. Write f_h(t) = c_h P_h(tX).

* `rise` (n rows): sum_h f′_h(0).
* `bend` (H rows): sum_h f″_h(0).
* `spread` (5 rows): sum_h (f′_h(0))², **not** the square of a sum.

### Rotor population guarantees

The following are properties of the hardware, not additional measurements. Directions disregard nonzero real scale unless otherwise stated.

* On each panel, the 2r linear conditions “L z_i is proportional to b_i” on a 3 × n matrix L (zero image allowed) are independent even if the last `loss` columns of L are fixed to zero. For the full space of solutions L with all columns free, no nonzero x is killed by every L. Over the complex numbers there are only finitely many simple directions x for which the images Lx span just one dimension. Their symmetric squares x_j x_l restricted to the logged pairs are linearly independent. The number of such directions may exceed r.
* Each D is injective on the span of the w_h. On a panel exactly one size-H subset of its r directions satisfies the encoder law for some ordering and scales. For an explicit angle array this order is unique. For uniform encoding every cyclic shift and reversal is possible and there are no other orders. In any such order the rescaled columns satisfying the law are unique up to one common multiplier.
* The vertically stacked D have column rank N. The H projected directions on **each** panel are unordered. Across **all** panels there is only one set of H ambient directions obeying the encoder law and yielding those sets under projection. Projection geometry is otherwise generic subject to these conditions; there are no accidental dependencies or symmetries. Uniformity applies to the encoder, not to any physical scanner coordinate or gain.
* For any choice of unit representatives u_h of the ambient directions, put R_X = (X u_h)_h. The rows R_X on `rise` have rank n and the rows (R_X)² on `bend` have rank H (entrywise squares). Write w_h = t_h u_h. On the affine plane of α satisfying the `rise` readings in place of (c_h t_h)_h, the five `spread` readings as functions of α are independent modulo constants: no nontrivial linear combination is constant on that plane.
