# Spin Bank Recovery

## Task Metadata

- **Author:** dusker-ai (aditya.maurya@dusker.ai)
- **Category:** `Science`
- **Tags:** <code>magnetic-resonance</code> <code>phase-retrieval</code> <code>spectral-factorization</code> <code>pulse-design</code>
- **Expert time:** 12 hours
- **Agent timeout:** 8 hours
- **CPUs:** 2
- **Memory:** 4 GB

See [instruction.md](instruction.md) for the full task instruction. Additional information on the task environment and verifier can be found in [task.toml](task.toml).

## Change Log

- `1.3.0` Shortened the repeated-stage bank from 14 to 9 ticks per shot and rescaled the excitation for the same amplifier. The other nine banks, replay tolerances and time limits are unchanged.
- `1.2.1` Fixed reference recovery for inactive shots, constant scans and delayed pulses, including heat windows across the bank seam. Clarified submission and runtime limits.
- `1.2.0` Added a narrow excitation band built from repeated two-tap stages, under the same instrument contract.
- `1.1.0` Added a flat suppression band where a pulse has a fourth-order zero between sample frequencies. No change to the measurements, tolerances or resource limits.
- `1.0.0` Introduced recovery from longitudinal scans and single-quadrature overlaps with a cyclic amplifier limit.

## Difficulty explanation

The spectrometer lost absolute transverse phase, and the remaining overlap readings give only one component of each relative signal. Choosing the missing sign independently at every frequency generally produces no realizable pulse. Even exact reconstruction of the measured spectra can overload the amplifier: changing a common spectral factor can shift energy between ticks without changing any scan. Heat carries across shot boundaries, including the end of the repeating bank.

This synthetic instrument draws on [Cayley–Klein pulse design](https://cds.ismrm.org/protected/21MProceedings/PDFfiles/0784.html) and [root flipping for lower peak power](https://pubmed.ncbi.nlm.nih.gov/25704154/). The archive, scan geometry and limits are specific to this task.

## Solution explanation

The blind solver recovers each missing quadrature up to a global sign. Its square is known from the longitudinal scans and the real overlap. Differentiating the square gives a linear equation in the Fourier coefficients of the missing signal. The solver factors the two complementary powers of each shot, then uses relative phase slopes to count how many copies of each reciprocal root belong inside the unit disk. Neighboring shots constrain differences of these counts, not necessarily their absolute values.

At a true spectral null the reciprocal roots coincide. Numerical root finding can split a repeated zero into a ring of apparent choices. The solver accepts a common center on the unit circle only when substituting it reproduces the power polynomial. These roots contribute no orientation choice.

If a power is a single sinusoid raised to the pulse degree, its repeated stages can be recovered without finding roots of a high-degree polynomial. The solver fits the sinusoid on the strong samples and checks its power against every frequency. It tries the low-drive factor of the complementary power and enumerates the possible counts of reflected stages, not their permutations.

A shot with no excitation separates two independent phase problems. The solver leaves its drive at zero and reconstructs each active run separately. Even a constant nonzero power can come from a pulse at different ticks. The solver keeps those delay choices and pairs the first and last runs by their heat profiles when they meet across the seam.

For each candidate it undoes the rotations one tick at a time and evaluates peak drive and sliding energy on the full cycle. Constant phase offsets between shots do not affect heat. The solver fits them to the measured real overlaps and checks the fit before accepting a waveform. It uses only the request on stdin.

## Verification explanation

A separate offline verifier runs each of ten unseen banks under a different unprivileged user. It receives only `/app/output`, runs `recover.py` with a fresh scratch directory and allows 120 seconds per bank. The image contains immutable measurement requests, not target waveforms.

The grader rotates three-component Bloch vectors directly rather than using the solver’s polynomial factorization. It compares every frequency sample, checks every flip angle and sums every cyclic heat window. The binary reward requires every check to pass. Waveforms are recorded for replay, not compared to a particular solution. Missing or malformed work is marked as blocked separately from physical mismatches.

## Relevant experience

Relevant skills include magnetic resonance, numerical Fourier analysis, phase retrieval and constrained waveform design.
