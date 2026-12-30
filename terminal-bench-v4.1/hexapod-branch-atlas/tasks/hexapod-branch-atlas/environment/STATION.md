# Merlin 6 · double-sweep inspection controller

This is a synthetic commissioning problem. All geometry, clocks and controller laws below are part of the simulation. Do not add collision pairs, mechanical constraints or vibration physics not specified here. Use **mm, seconds and radians**. All lists are indexed from zero.

## Compiler runtime

Work in `/app/work`. Submit `/app/output/atlas.py` and any helpers as at most 32 regular `.py` files directly in `/app/output`, at most 4 MiB combined. No symbolic or hard links. `__pycache__` is ignored. Only this submission transfers; the verifier supplies the identical `/app/merlin.step`.

For each order, `python3 -E -s -B /app/output/atlas.py` runs unprivileged and offline with read-only sources and a fresh, empty writable working directory. Read one UTF-8 JSON object from stdin, write one UTF-8 JSON object to stdout and exit zero. No extra fields, repeated keys or nonfinite numbers.

Python 3.13, NumPy 2.3.5 and SciPy 1.16.3 are installed. Each order runs as a different user without supplementary groups. `HOME` is the working directory, `PATH=/usr/local/bin:/usr/bin:/bin`, `LC_ALL=C.UTF-8` and `OPENBLAS_NUM_THREADS=OMP_NUM_THREADS=1`. Remaining processes in the order's process group are stopped on exit. Limits: 2 CPUs, 4 GiB RAM, up to 16 invocations, 120 seconds per order and 900 seconds total. Each scratch file and stderr are limited to 64 MiB; stdout is limited to 4 MiB per order. Core dumps are disabled.

## What to return

One request is one JSON object. It has two ordered `banks` of stations, one `home` pose, `guards`, `worlds`, `windows`, `smooth`, `strain`, `stroke` and `heat`. Each station has a nonempty `ports` list and two trim vectors in `axis`. You must visit **every station in the given order**, using exactly one of its ports. Return exactly these three keys:

```
{
  "ports": [[1,0], [0,2,1]],
  "trim": [[[0.04,0.02],[0,-0.3]], [[-0.1,0],[0,0],[0.11,0.05]]],
  "hold": [1.71,0.52]
}
```

This shape example is for two stations then three. `ports[b][j]` is a JSON integer indexing `banks[b][j].ports`. `trim[b][j]` is a pair of real JSON numbers `(a,b')`, each in **[-6,6]**. `hold` is two real JSON numbers `(s,t)` in the two respective closed `[lo,hi]` intervals in `windows`. These bounds are exact. Booleans are not numbers. All corrections, port selections and times are shared by the whole order: **no world-specific recourse**.

Use the request and one accepted program in each `/app/practice/NAME.json` and `/app/practice/NAME.plan.json` pair as worked examples. Neither a particular solution nor a particular merit function is required. Each order admits a passing program.

## Commands and geometry

`home` and each candidate port are arrays `[x,y,z,qx,qy,qz,qw,clock]`. Add `a * axis[0] + b' * axis[1]` to the chosen port's translation `(x,y,z)`, in world coordinates. Leave orientation and clock as supplied. `home` is always untrimmed. For **each** bank form a sequence starting at home, visiting that bank's corrected stations in order and returning home. A bank of N stations has N+1 strokes. Execute bank 0, hold at home for the two intervals `s` then `t`, then execute bank 1.

Take the sum over both banks of

```
sum over stations j of ||trim[j]||²  +  smooth * sum over strokes (i,j) of ||trim[j] - trim[i]||².
```

Use `(0,0)` for both home stops in each bank. This sum must be at most `strain + 1e-7`. The penalty is on **command pairs**, not on XYZ displacements.

The original SolidCraft AP242 `merlin.step` gives the nominal joint coordinates, in mm. Use the centres of the spherical surfaces on the solids `BallA0`…`BallA5` (fixed bed) and `BallB0`…`BallB5` (moving crown); the digit pairs the joints. These are single-frame world coordinates, no subassembly transforms. The file uses one STEP entity per line. `MANIFOLD_SOLID_BREP` names each solid. A ball's `SPHERICAL_SURFACE` points to an `AXIS2_PLACEMENT_3D` whose location is a `CARTESIAN_POINT`. No CAD application is needed at runtime.

Each element of `worlds` is a separate possible calibration, with 6×3 arrays `bed` and `crown` and a list `modes`. For world W and leg i define

```
A_i = centre(BallAi) + W.bed[i]
B_i = centre(BallBi) - (0,0,210) + W.crown[i]
C_i(u) = X(u) + R(u) B_i
L_i(u) = ||C_i(u) - A_i||.
```

A stroke from stop P to stop Q takes `h = (P.clock + Q.clock)/2` seconds. For stroke fraction `u` in `[0,1]` interpolate the corrected translations linearly to obtain `X(u)`. Normalize each stop quaternion first. Linearly interpolate **those unit quaternions** at the same fraction u, then normalize again. All adjacent dot products are positive. The active right-handed rotation R uses vector part v=(qx,qy,qz), scalar part w=qw and column vectors: `R b = b + 2 w (v × b) + 2 v × (v × b)`. This is not constant angular velocity interpolation.

## Acceptance in every world

1. **Stroke.** Throughout every closed stroke the length of leg i must lie between `stroke[i][0]` and `stroke[i][1]`, allowing 0.000001 mm on either bound.
2. **Clearance.** `guards[b][j]` is `[x0,y0,z0,x1,y1,z1,r]` for stroke j of bank b. That stroke's spherical probe moves linearly from the first XYZ to the second at fraction u. At every u, for every leg, the Euclidean distance from the probe centre to the **closed line segment** from `A_i` to `C_i(u)` must be at least `r + 8 - 0.000001` mm. This includes both end caps. The 8 mm radius is a conservative actuator envelope. Each stroke has its own probe; it is retracted outside that stroke. The two holds at home have no active probes.
3. **Drive heat.** Each stroke has two clocked updates, `u=0 → 1/2` then `1/2 → 1`. For each update let `delta` be the six-vector of lengths **at the new sample minus the previous sample**. For each leg i sum `2 * delta[i]² / h` over every update in both banks. The sum must not exceed `heat[i] + 0.00001`. This drive proxy is sampled, unlike stroke and clearance. Holds contribute no heat.
4. **Residual vibration.** For each mode in the world track one complex state z, initialized at its `start`. Complex constants (`start`, `kick`) are `[real,imaginary]`. A rate `r=[damping,omega]` defines `E(r,time) = exp((-damping + i omega) * time)`, with i here the imaginary unit. A mode has a six-vector of real `weights`. For **each** half-stroke update in chronological order do

   ```
   z = E(mode.move, h/2) * z + dot(mode.weights, delta).
   ```

   Exactly once, **between the banks**, replace the state as follows. The fixture changes at the end of the first interval and imparts a known impulse, possibly zero. The two hold rates are specific to this mode.

   ```
   z = (E(mode.hold[0], s) * z + mode.kick) * E(mode.hold[1], t).
   ```

   Continue with bank 1 **without resetting z**. After its final return to home, the complex modulus `abs(z)` must be at most `mode.limit + 1e-7`. There is no extra decay after the last update.

The orders are fixed. There are 2 or 3 worlds and at most 11 stations per bank, 4 ports per station and 16 modes summed over worlds. Port counts, clock rates and probe locations can vary. Ports can be very close. Angular rates are **signed**; responses can coincide or nearly coincide, have proportional frequencies, or run for many cycles within the timer windows. There is no promise of independence, of an unaffected mode at the latch, or of a program giving exact zero vibration. The limits, not an ideal null or a predicted diagnostic, determine acceptance. A partial plan, or one that works only at the motion samples, does not qualify.
