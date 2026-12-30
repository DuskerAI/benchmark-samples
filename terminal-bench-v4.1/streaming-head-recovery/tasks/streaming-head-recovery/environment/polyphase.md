# Polyphase head

The impulse captures come from several meters on the same scalar recurrent head. They are not interchangeable samples of the raw head. In particular the meter gain belongs to the instrument, not the state transition. The practice capture for this sheet (`/app/factory/polyphase.md`) is `/app/factory/polyphase.json`.

## Streaming queries

Each probe is a fresh, initially empty stream. `events` lists `[tick, value]` pairs in strictly increasing tick order, from tick 0 through `end` inclusive. All unlisted inputs are zero. Return the raw head output at `end`, including any input on that tick:

\[
  \sum_{(t,x)\in\mathrm{events}} x\,h(\mathrm{end}-t).
\]

`end` is an integer from 0 through 4095. Each probe has 1–32 events with integer ticks and real values in [-2, 2]. Return one finite real number per probe in order as a flat JSON list. The error limit per number is `0.000002 + 0.000002 * abs(expected)`.

## Head specification

For integer lag \(t\ge 0\) the erased head has impulse response

\[
 h(t)=\sum_{z\in S} z^t\big(a_z+b_z(t/256)+c_z(t/256)^2\big).
\]

There are 2–24 distinct poles, with \(0.992\le |z|\le 0.9995\). Each coefficient triple has maximum absolute entry between 0.01 and 1. The set and its coefficients are closed under complex conjugation: both poles in a nonreal pair contribute to the sum, and real poles have real coefficients. Either sign of real pole is possible. The three coefficients need not all be present; the polynomial can even vanish at zero. There is no additional direct term or initial transient.

There are two factory formats. In a `clocks` calibration, \(L\) is the least common multiple of the clock strides. In a `windows` calibration, \(L\) is the supplied `period`. The hardware groups poles by their **full-period multiplier** \(z^L\). There are 1–4 distinct such multipliers, counting conjugates separately. For each one, exactly `width` distinct poles belong to that group, counting both members of any conjugate pair in the same group. This is a count of poles, not of polynomial coefficients. Neither the multipliers nor the active poles within a group were saved.

`width` is 2–8 and \(L\le 60\). When any full-period multiplier is nonreal, `width` is at most 6 and \(L\le 24\). Real full-period multipliers can have either sign and can come from nonreal poles. Different groups may have the same radius.

All indices start at zero. Both formats use real measurements, no intentional noise or quantization beyond floating-point arithmetic, and signed real meter gains with \(0.4\le |g|\le 2\). A `null` gain was lost. Distinct full-period multipliers are separated by at least 0.04 in the complex plane. The **complete** calibration has a unique explanation under this specification and is well conditioned for binary64 recovery. Uniqueness does not depend on distinguishing roundoff from a physical signal.

## Clock format (`width`, `clocks`)

Each of the 2–4 clock records is a separate measurement of the response to a unit input at tick 0, with no other inputs. With `stride` \(d\), `first` \(f\), `aperture` \(w\) and `gain` \(g\), its array is

\[
 \mathrm{samples}[n] = g\sum_{j=0}^{|w|-1}w[j] h(f+nd+j),\qquad n=0,1,\ldots
\]

Only that many samples were captured. There is no wraparound, reversal, or implicit normalization. The leading ticks before `first` were not captured. Two different meters may have the same stride.

- `stride` is an integer from 2 to 20; `first` is an integer from 1 to 24.
- `aperture` contains 1–5 real numbers in [-1, 1]. No meter annihilates any individual pole: \(\sum_j w[j]z^j\ne0\) for every active \(z\).
- `gain` is constant across the entire capture, including all modes. At least one meter retained its gain.
- `samples` contains 32–208 real numbers.

### Clock guarantees

On a clock of stride \(d\), distinct poles can have identical \(z^d\). Their measured contributions combine; whole groups can disappear on a clock, or the degree of a surviving polynomial can drop. Do not assume generic amplitudes, distinct decay rates, or even one collision-free clock.

The following are acquisition guarantees:

- On each clock, distinct values of \(z^d\) are separated by at least 0.01. For each surviving exponential on that clock, count one plus the degree of its **combined** polynomial in sample index. The array length is at least five times the sum of these counts.
- With the actual poles and gains fixed, the joint captures distinguish all coefficient triples on those poles, even allowing degree two everywhere. No group is invisible across all meters. With unknown poles and gains, individual groups need not be identifiable, even up to scale.

## Window format (`width`, `period`, `taps`, `gains`, `windows`, `ports`)

The integrating fixture no longer saves a time trace. Each port has a direct arm (`aperture` \(a\)) and a second arm (`echo` \(b\)) picking up **later** responses to the same unit impulse. All ports share one lost, real FIR vector \(p_1,\dots,p_K\) with \(K=\)`taps` and \(\sum_r |p_r|\le 1.5\). It acts only on the second arm. There is no normalization of the taps. With port-specific `first` \(f\), the pre-gain signal on this port is

\[
 u[n]=\sum_{j=0}^{|a|-1} a[j]h(f+nL+j)
       +\sum_{j=0}^{|b|-1} b[j]\sum_{r=1}^{K}p_r h(f+(n+r)L+j).
\]

For that port, `meter` is an index \(i\) into the `gains` array. All ports with the same index have the same gain \(g_i\). With `windows` \(W\) of shape \(m\times N\), this port's `samples` array contains exactly

\[
 \mathrm{samples}[\ell]=g_i\sum_{n=0}^{N-1}W[\ell,n]u[n],
 \qquad 0\le\ell<m .
\]

The windows are common to all ports. They can leave entire periods unread. Neither a gate boundary nor the last column truncates any aperture or echo. No port need isolate a pole, group or arm. In particular the second arm can lose its highest-order response to a group without losing the lower orders.

- \(6\le L\le16\), \(2\le\)`width`\(\le6\); \(L\le12\) if any multiplier is nonreal. \(1\le K\le6\). All sizes and time offsets are integers.
- Each port's `first` is 1–20; `aperture` and `echo` each have 3–9 entries. Both filters and \(W\) have real entries in \([-1,1]\), \(12\le N\le64\).
- \(G=\)`len(gains)` is 2–4. Exactly one gain is retained. Every index occurs. The standard fixture has `width` \(+G\) through 12 ports. The compact fixture has \(G=3\), exactly `width` \(+2\) ports and exactly **two** full-period multipliers (either two reals or a conjugate pair).

### Window guarantees

For each multiplier \(\lambda\), let \(d_\lambda\) be one plus the highest polynomial degree among its poles. Put \(R=\sum_\lambda d_\lambda\). Then \(K\le R\le\)`len(ports)`, \(m=R+1\), and the real matrix whose rows are the ports' `samples` has rank \(R\), with smallest nonzero singular value at least \(10^{-7}\) times the largest.

For any nonzero linear combination of window rows yielding zero on every port, let \(q_n\) be its weights on periods \(n\), and \(Q(X)=\sum_n q_n X^n\). In the closed annulus \(0.992^L\le |X|\le 0.9995^L\), \(Q\) has at most 16 distinct roots, separated by at least 0.01, with multiplicities at most three. Each true \(\lambda\) has multiplicity exactly \(d_\lambda\); other roots can be present, including repeated ones. No root lies within 0.0001 of either boundary circle.

The following regularity specifications concern only the actual groups and active poles. For one group, write \(x\) for the vector of coefficients of degree \(d_\lambda-1\) on its poles (zero if absent). Define the port-by-pole matrices
\[
 A_{iz}=\sum_j a_i[j]z^{f_i+j},\qquad B_{iz}=\sum_j b_i[j]z^{f_i+j},
 \qquad D(v)=A+v B,\quad v_*=\sum_{r=1}^{K} p_r\lambda^r ,
\]
where here \(i\) indexes **ports**. Let \(Y\) have one column per meter: its column is \(D(v_*)x\) on the ports of that meter and zero elsewhere. Let \(U\) omit the known meter's column from \(Y\). All the following ranks are over the complex numbers. Brackets concatenate columns.

- \([D(v_*),U]\) and \([D(v_*),Bx]\) have full column rank.
- On the standard fixture, so do \([D(2),Y]\) and \([D(v_*),U,Bx]\).
- On the compact fixture, for each group \([D(v),D(v_*)x]\) has full column rank at every complex \(v\ne v_*\), and also with \(B\) in place of \(D(v)\). Take the last two coordinates of \([D(v_*),U]^{-1}Bx\), using the same meter ordering for each group. The two resulting vectors are linearly independent, including when the groups are conjugates.

These full-column-rank tests at the physical setting and the standard fixture's \(v=2\) test have smallest singular value at least \(10^{-6}\), as does the two-vector independence test. No uniform lower bound is intended for \(v\) approaching \(v_*\). No claim of uniqueness is made for any individual group, for leading coefficients alone, or without the common real FIR constraint.
