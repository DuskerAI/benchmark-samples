# Duplex · switched recurrent head

A burst sampler recorded transfers across the launch and pickup banks, not the state in the middle of a burst. A low-rate side channel on the board recorded some single-clock coincidences and polarities. Restore signed scores for arbitrary streams, including those that end between sampler ticks.

## Transfer law

There are `alphabet` real transition matrices A[0], …, A[alphabet-1], each `width` by `width`. State is a **row**. All launches start from rest, injecting `launch @ L` once. For a word w, let A[w] mean the ordered product of its token matrices, first token on the left. There is no activation, decay, residual or bias other than what's encoded in these matrices. A length-zero word gives the identity. The unknown, real launch and pickup maps L and R have full column and row rank respectively. They need not be transposes or square. All records in the same calibration share the same maps and transitions.

The physical transfer is H(w) = L A[w] R. A probe `{launch, word, pickup}` asks for `launch @ H(word) @ pickup`, treating the last vector as a column. Return the scalar, not a probability or its magnitude. Inputs, taps and scores may be negative.

## Calibration

* `idle` is H([]). Its shape specifies the number of launch and pickup wires, in that order.
* `stride` is the fixed burst length. On a direct sampler (no `mode` field), `bursts` gives H(word) for **all** words of exactly that length, in lexicographic token order (last token varies fastest). Other samplers supply `shutters` instead, as described below. There are no resets inside a word.
* A side tap is an object in exactly the probe format with a one-token word. `pairs` consists of triples `[tap1,tap2,value]`. Each value is the **product** of the two signed tap scores, measured on separate resets. `levels` consists of `[tap,value]` recording the signed score directly. Either list may be empty.
* `polarity` consists of `[tap,sign]` with sign +1 for a positive score and -1 for a negative score. No value was clipped or rounded to zero in these comparisons. A polarity does **not** imply unit magnitude.

These are synthetic noiseless calibrations, serialized at binary64 precision. Each uniquely determines the entire transfer law (not the internal state coordinates). For a direct sampler in a fixed full-rank factorization of `idle`, there are only finitely many possible transition tuples even over the complex numbers before polarity filtering; only one real tuple satisfies the whole record. Distinct internal channels are not guaranteed to have distinct spectra, and individual tokens and their linear combinations need not be invertible. The state can have repeated channels, alternating routing, or coupled real and imaginary coordinates. Do not assume a positive or principal root. Bounds: 2–4 tokens, direct stride 2–4, width 2–16, at most 20 wires per bank, up to 48 pairs, 12 levels and 160 polarities. Probe words have 0–128 tokens. Token indices start at zero.

## Integrating shutters

On other nodes the burst logger was replaced with a detector. `idle` is still a **signed** direct transfer. `pairs` and `levels` are empty. The polarity channel is unchanged. A run uses every word of length `stride` exactly once. Neither the order of collection nor any token labels on the detectors survived.

* `mode: "contact"`: `shutters` is the unordered list of images, one per word. Each image is H(word) **squared element by element**, without any gain.
* `mode: "flux"`: the image is again H(word) squared element by element, but the detector reports only the integrated exposures described below.
* `mode: "area"`: the image records **signed** two-port readings. List the strictly increasing row pairs `(i,j)` in lexicographic order, and similarly the column pairs `(u,v)`. The image is a matrix indexed by those two lists. Its entry is `H[i,u]*H[j,v] - H[i,v]*H[j,u]` using the same word throughout. No further squaring. Only integrated exposures are available.

For integrated exposures, `shutters` is a list of two banks. Bank 0 was triggered by a position p and bank 1 by a later position q, fixed across the run, `0 <= p < q < stride`. The positions are unknown. For each bank the factory partitioned all words by the token at its trigger position. The bank stores `alphabet` images in an unknown permutation, **independent** of the other bank's permutation. Each stored image is the elementwise **sum** (not average) of images in one part, multiplied by one unknown positive gain in [0.4, 2]. Each gain is independent; only the first image in bank 0 is guaranteed to have gain 1. Example: with binary words of length 3 and second position as trigger, the part for token 1 adds images for `010,011,110,111`.

Shutter records have stride 3 or 5, 3–4 tokens, width 4–5. They use ordinary well-separated real channels: all token matrices are full rank, or all have rank `width-1` with mutually distinct column spaces and mutually distinct row spaces. All burst products retain this common rank. No special basis, diagonal form or shared spectrum is assumed. On contact nodes each image determines its signed transfer up to a **single overall sign** when constrained to the row and column spaces of `idle`. On flux nodes the launch and pickup banks each distinguish arbitrary quadratic forms on state space: a symmetric form vanishing on all the rows of L (respectively columns of R) is zero. The side channel distinguishes the assignments of signed individual transitions. Uniqueness and separation refer to the original noiseless measurements, not rounding artifacts.
