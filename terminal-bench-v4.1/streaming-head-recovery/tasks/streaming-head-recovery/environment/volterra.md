# Volterra rack

Calibration sheet: `/app/factory/volterra.md`. Example: `/app/factory/volterra.json`.

## Running a head

A head has `r` different unoriented spatial lines in dimension `d`. Choose a real unit column `u` along each line. One or two lanes use each line. A lane has its own signed input gain `g`, signed output weight `b`, real pole `p` and real delay tap `f`. Negating `u` and all its gains is just a change of convention. Distinct lines need not be orthogonal; poles and gains can repeat across lines.

Each probe is a list of 1–64 successive frames `x`, each a list of `d` real numbers in [-2, 2]. Reset every lane state `z` to zero **before each probe**. For each frame, including any all-zero frame, update each lane independently:

```
z = p*z + g*((u dot x) + f*(u dot previous_frame))
```

The frame preceding the first is zero. Return one scalar per probe in order: after the **last** update sum `b*(tanh(0.5 + z) - tanh(0.5))` over all lanes. Do not sum over frames.

## Common calibration fields

`d` and `r` are integers. `pilot` is a real unit vector `h` of length `d`. The readings are normalized derivatives about the zero stream. The factory divided out the matching derivative of the shifted tanh. Every sum below is over **lanes**, including both lanes on a shared line. `^` means exponentiation, including `0^0 = 1`.

```
quartic[i,j,k,l] = sum b*g^4 * u[i]*u[j]*u[k]*u[l]
```

This is a flat list containing just the nondecreasing index tuples in ordinary lexicographic order, zero-based, without multiplicity factors. Put `N = d*(d+1)/2`. We also refer to the same tensor as an N-by-N matrix `F` indexed by pairs `i <= j` and `k <= l`. A symmetric d-by-d matrix can likewise be regarded as a column of length N. Write `L` for the span of the `r` independent matrices `u u^T`. The spatial lines themselves span the input space.

Both generations satisfy `0.5 <= |g| <= 2`, `0.25 <= |b| <= 3`, `|p| <= 0.9`, `|h dot u| >= 0.12`. Two lanes on one line have poles at least 0.2 apart. The full readings identify a unique head up to permutations and the sign convention above. Regularity conditions concern exact data before ordinary binary64 rounding. Nonzero ranks, distinct points and the choice of physical head are numerically well separated; no statistical noise or recovery of rounding artifacts is intended.

## Direct racks (no `bridge` field)

Here `f = 0`, `3 <= d <= 7`, `d <= r <= 1 + d*(d-1)/2`. The other fields are:

```
curvature[t][i,j] = sum b*g^2 * p^t * u[i]*u[j]               t = 0,1,2,3
skew[t][i,j]      = sum b*g^3 * p^t * (h dot u) * u[i]*u[j]   t = 0,1
```

`curvature` and `skew` are lists of four and two flat lists, respectively, in increasing lag order. Each matrix is packed like `quartic` using pairs instead of quadruples.

* A line's total `sum b*g^4` can vanish (at most three lines); otherwise its magnitude is at least 0.08. Lower-order readings may also cancel. The number and locations of pairs and cancellations are not recorded.
* Taken together the six measured matrices and all columns of `F` span `L`. If at least one line has zero fourth-order total, the span of the remaining lines' matrices contains no other real rank-one direction.
* Consider the complex lines `[v]` for which `v v^T` is in the complex span of `L` (transpose, not conjugate transpose). These form a finite set of simple points: at each such `v`, `v w^T + w v^T` lies in that span only for `w` proportional to `v`. Below full density (`r < 1 + d*(d-1)/2`) the set consists of just the actual `r` lines. At full density it can include extra points, even real ones.

## Bridge racks (`bridge` present instead of `curvature` and `skew`)

Every line carries **two** lanes. For a lane let `a = p + f`; `0.25 <= |a| <= 1.75` and the two values on a line differ by at least 0.3. Define its unit impulse factors by `q[0] = 1`, `q[t] = a*p^(t-1)` for `t >= 1`. Define symmetric physical sheets

```
C(t,s) = sum b*g^2 * q[t]*q[s] * u u^T
T(t)   = sum b*g^3 * (h dot u) * q[t] * u u^T
```

The sheet order is `C(0,0), C(0,1), C(1,1), C(0,2), C(1,2), C(0,3), T(0), T(1)` and, **only** if there is a ninth sheet, `C(2,2)` last.

`bridge` is a list of eight or nine **full** d-by-d matrices, each given as a list of rows. For each physical sheet `M` the recorded matrix is

```
(I + D) M (I - D)^T .
```

The unknown real drift matrix `D` is shared by all sheets, has spectral norm at most 0.45, and `det(I+D) = det(I-D)`. It need not be symmetric. The pilot and the quartic do **not** undergo this drift. The only matrices `J` for which `J M` is symmetric for every physical sheet are scalar multiples of the identity.

### Populations and regularity

There are two possibilities:

* **Active quartic.** With `8` sheets let `k = 1`, `3 <= d <= 6`; with `9` let `k = 2`, `3 <= d <= 5`. Then `r = N - d + 1 + k`. Every line's fourth-order total has magnitude at least 0.08. Here `L` contains a continuum of rank-one directions, not a finite list.
* **Dark quartic.** All fourth-order totals vanish. There are eight sheets, `6 <= d <= 8` and `r = d + 3`. Even the joint span of the physical sheets is strictly smaller than `L`.

For active racks the following describes the degree and uniqueness of the calibration, not extra measurements. Consider a single hypothetical line with a pair of lanes. Subtract their contributions from `F` and from every physical sheet. Call the line admissible for subtraction if some such pair leaves a matrix of rank `r-1` and all residual sheets in its column space. This **does not** require that those residuals come from a physical rack. Over the complex numbers, ignoring parameter bounds and using any nonzero representative of the line (ordinary transposes, not conjugations), there are exactly `2^(d-1-k) * 6^k` such directions, isolated and simple. Among their real directions only one set of `r` allows the given quartic to be written as a weighted sum of their fourth powers.

For dark racks let `w` on a line be the vector of eight scalar coefficients of `u u^T` contributed by its pair to the physical sheets. Any eight `w` are independent and any `d` spatial directions are independent. There is also the following spatial general-position condition. Put `m = r - 6`. For each subset of `m` lines, form the d-by-m matrix of their unit columns in any order. Collect its determinants on all choices of `m` rows in a vector `z`, using the same row order for every subset. The matrices `z z^T`, one per subset, are linearly independent.
