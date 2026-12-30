# Streaming Head Recovery

## Task Metadata

- **Author:** dusker-ai (aditya.maurya@dusker.ai)
- **Category:** `ML`
- **Tags:** <code>system-identification</code> <code>streaming-inference</code> <code>model-recovery</code> <code>numerical-linear-algebra</code>
- **Expert time:** 48 hours
- **Agent timeout:** 8 hours
- **CPUs:** 2
- **Memory:** 4 GB

See [instruction.md](instruction.md) for the full task instruction. Additional information on the task environment and verifier can be found in [task.toml](task.toml).

## Change Log

- [#03](task.toml) `3.5.0` Adjusted gain magnitudes on one direct Attention bank to remove exact cancellation in its calibration. The 26 heads, gain directions, probe streams, other 55 devices and scoring rules are unchanged.
- [#03](task.toml) `3.4.0` Rebalanced the gain groups on one Attention bank, varied the lane weights on a Volterra rack and adjusted a Polyphase meter to distinguish competing signals. The other 53 devices, prediction tolerances and time limits are unchanged.
- [#03](task.toml) `3.3.0` Recalibrated two overcomplete direct Attention banks so that generic combinations of the curvature channels have full rank. One bank still loses rank when only its first two channels are used. The other 54 devices and all scoring rules are unchanged.
- [#03](task.toml) `3.2.1` Fixed Duplex recovery when calibrations include extra readings and clarified deployment limits. All captures and scoring rules are unchanged.
- [#03](task.toml) `3.2.0` Moved two burst captures before the delay lines empty and added cross-feed to three integrating shutters and one echo meter. All 56 devices retain the same prediction tolerances and time limits.
- [#03](task.toml) `3.1.0` Revised 23 of 56 private devices to exercise symmetry, rank loss and interference without changing the public factory sheets or scoring rule.

## Difficulty explanation
Two models can reproduce a calibration trace and disagree on a new input. For example, sampling a response every few clocks can merge distinct frequencies or cancel them entirely. Other instruments lose the order or sign of an exposure. A solver must combine independent constraints to resolve the ambiguity that matters for prediction, without assuming the original internal coordinates are unique.

## Solution explanation
[recover.py](solution/recover.py) dispatches each request by instrument family:

- [Duplex](solution/duplex.py) recovers one-clock transfers by reconciling overlapping words, using additional exposures to resolve root and sign choices. For complete [intensity measurements](solution/coincidence.py), it selects independent taps by pivoted QR and checks the possible signs against the full calibration.
- [Volterra](solution/volterra.py) finds the spatial filter directions and separates the temporal lanes sharing them.
- [Polyphase](solution/polyphase.py) estimates folded modes in each decimated trace and matches candidates across sampling schedules before fitting their coefficients.
- [Attention](solution/attention.py) separates the merged softmax derivatives into compatible head contributions.

Each branch evaluates the requested probes in order. No learned state passes between calls.

## Verification explanation
[Harbor](task.toml) transfers only `/app/output` to the [offline verifier](tests/Dockerfile). Python 3.13, NumPy 2.3.5 and SciPy 1.16.3 are available with single-threaded BLAS. The [grader](tests/grade.py) makes the submitted Python files read-only and starts `recover.py` as a different unprivileged user for each of 56 devices. It allows 120 seconds per request and 900 seconds total.

The grader checks 1,650 predictions against frozen responses. Each must be finite and within `2e-6 + 2e-6 * abs(reference)`. It records one CTRF result per device and awards 1 only if every device passes. It never compares model parameters or imports the submission.

## Relevant experience
Useful background includes system identification, numerical rank estimation, polynomial interpolation and interpreting aliased signals. The [factory sheets](environment/) define the instruments; the task needs no external training data.
