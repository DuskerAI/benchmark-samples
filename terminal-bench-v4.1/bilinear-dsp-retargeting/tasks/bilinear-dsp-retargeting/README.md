# Bilinear DSP Retargeting

## Task Metadata

- **Author:** dusker-ai (aditya.maurya@dusker.ai)
- **Category:** `Hardware`
- **Tags:** <code>dsp</code> <code>tensor-decomposition</code> <code>compilers</code> <code>synthesis</code>
- **Expert time:** 32 hours
- **Agent timeout:** 8 hours
- **CPUs:** 2
- **Memory:** 4 GB

See [instruction.md](instruction.md) for the full task instruction. Additional information on the task environment and verifier can be found in [task.toml](task.toml).

## Change Log

- [#11](task.toml) `1.2.1` Corrected the reference compiler’s handling of large integers and one- and two-product blends, including shared taps and alternative page choices. Clarified the submission and runtime limits. The graded boards and exact checks are unchanged.
- [#11](task.toml) `1.2.0` Separated the two branches of paired cascade inputs, balanced the three-bus mixers and reduced the widest stencil search. All multiplier counts, page budgets and exact arithmetic checks remain in force.
- [#11](task.toml) `1.1.0` Added 21 modes with shared channels, repeated taps and singular calibrations.
- [#11](task.toml) `1.0.0` Introduced exact compilation of calibrated kernels under multiplier and page limits.

## Difficulty explanation
The agent must compile several signal-processing kernels for a synthetic DSP with fixed tap tables and a shared page cache. Multiple programs can implement the same bilinear map. Minimizing the page count for each mode separately can exhaust the cache when the modes are loaded together. Repeated taps also make it possible for contributions to cancel, so removing an apparently unused coordinate can change the output.

## Solution explanation
The reference compiler works from the board request alone. For short blends it projects out one tap at a time to recover the other product, considering alternative page choices even when one product would suffice. For larger modes it removes common integer factors, identifies complementary pairs for product blocks, recovers common polynomial directions for stencils and uses rank tests on lifted matrices to find compatible mixer taps. It restores the scale in the rational gains and searches jointly for programs whose combined pages fit the board.

The synthetic workloads draw on [fast convolution](https://arxiv.org/abs/1910.13367), [Strassen’s family of algorithms](https://arxiv.org/abs/1610.08364) and [Derksen’s five-term identity](https://arxiv.org/html/2303.07845v1). The hardware contract does not require those methods.

## Verification explanation
Harbor transfers only `/app/output` to a separate offline Python 3.13 image with NumPy 2.3.5 and SciPy 1.16.3. The verifier checks each board's input digest and runs `compile_dsp.py` under a different unprivileged user with read-only source files and a 120-second limit per board.

For each of 105 modes, the grader checks the multiplier count, tap indices and gains, then clears denominators and compares every coefficient with the target. It checks the union of resident pages once per board. Any valid implementation is accepted. Reward is 1 only if all 236 checks across 26 boards pass.

## Relevant experience
Useful background includes digital signal processing, exact linear algebra, tensor decompositions and compiler resource allocation.
