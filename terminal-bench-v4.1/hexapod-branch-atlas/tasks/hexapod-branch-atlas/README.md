# Hexapod Branch Atlas

## Task Metadata

- **Author:** dusker-ai (aditya.maurya@dusker.ai)
- **Category:** `Hardware`
- **Tags:** <code>kinematics</code> <code>cad</code> <code>trajectory-optimization</code> <code>vibration</code> <code>robotics</code>
- **Expert time:** 24 hours
- **Agent timeout:** 8 hours
- **CPUs:** 2
- **Memory:** 4 GB

See [instruction.md](instruction.md) for the full task instruction. Additional information on the task environment and verifier can be found in [task.toml](task.toml).

## Change Log

- [#09](task.toml) `3.0.1` Documented the compiler sandbox and file restrictions in the operating sheet. Geometry, orders and acceptance limits are unchanged.
- [#09](task.toml) `3.0.0` Introduced a two-bank motion compiler and continuous replay across 14 orders.

## Difficulty explanation
Port selection is discrete, but the trim and timing choices are continuous. The closest approach to a moving probe can fall between the two drive updates on a stroke. Both banks share one trim budget, and the vibration left by the first bank survives the two holds. A locally safe route may therefore admit no timing that works in every calibration.

## Solution explanation
The [reference compiler](solution/atlas.py) reads the joint centres from the [STEP model](environment/merlin.step). It bounds the trim needed to traverse candidate edges, builds feasible partial routes for each bank and matches their vibration responses across the two timer windows. It tries nearby port substitutions, then uses SLSQP to minimize strain by adjusting the trims and hold times together. The fit adds constraints at newly discovered close contacts before accepting a complete program.

## Verification explanation
Harbor transfers only `/app/output`. The [offline verifier](tests/Dockerfile) installs Python 3.13, NumPy 2.3.5 and SciPy 1.16.3 and provides an identical, readable `/app/merlin.step`. For each of 14 fixed orders, [grade.py](tests/grade.py) checks the request digest and runs `atlas.py` as a fresh unprivileged user with read-only source files. The limits are 120 seconds per order and 900 seconds overall.

[Replay](tests/replay.py) checks the command schema, shared strain and every calibration. [Continuous extrema](tests/sweep_extrema.py) determine leg stroke and clearance, including transitions between a shaft and an end cap. Heat and residual vibration use the specified half-stroke updates. Any legal program passes; the reference route is not a grading key. All 2,634 checks must pass for reward 1. The verifier records CTRF results and each parsed plan for replay.

## Relevant experience
Rigid-body kinematics, continuous collision detection and constrained optimization are useful. The supplied file uses explicit spherical STEP surfaces, so the compiler can recover joint centres without a CAD installation.
