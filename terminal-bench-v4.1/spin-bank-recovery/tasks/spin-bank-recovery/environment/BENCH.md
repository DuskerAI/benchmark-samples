# Spin bench · archive reader

The spectrometer runs a repeating bank of `s` shots, each `n` ticks long. The spin ensemble is reset before **each shot**. The amplifier never resets. These are synthetic calibration scans of an ideal instrument, not clinical settings.

## Replay

One request is a JSON object with six fields:

- `n`: ticks per shot (8–32). `longitudinal` is an array of `s` real scans, in firing order (2–4 shots).
- `overlap`: `s-1` real scans, one for each consecutive pair 0–1, 1–2, … . There is no last–first scan.
- `peak`, `window`, `budget`: the two drive limits below. `window` is an integer from 2 through `n`.

Every scan has `K = 8*(n-1)+1` entries. Entry `k` uses `z = exp(2πi k/K)`, starting at `k=0`.
For each shot and each `z`, start `(a,b)=(1,0)`. Apply the complex controls `u` in time order. Both right-hand sides use the old state:

```
a' = (a - conj(u) * z * b) / sqrt(1 + |u|²)
b' = (u * a + z * b)       / sqrt(1 + |u|²)
```

At the end of shot `j`, define `m[j] = 2 * conj(a) * b`. The archived readings are

```
longitudinal[j][k] = |a|² - |b|²
overlap[j][k]      = real(m[j] * conj(m[j+1]))
```

Match **every reading** to absolute error at most `2e-6`. Scans are noise-free apart from floating-point roundoff. Only the real overlap survived, not its quadrature or an absolute transverse phase. Do not assume minimum phase, distinct spectral zeros, or unrelated shots: profiles can repeat or be complementary, and transverse responses can be aligned. All requests admit a solution.

## Drive limits

For each tick let `theta = 2 * atan(|u|)` in radians. Require `theta <= peak + 1e-7`. Concatenate the shots in firing order and repeat cyclically. In **every** run of `window` consecutive ticks, including across shot boundaries and the last-to-first seam, require `sum(theta²) <= budget + 1e-6`. No other waveform preferences apply.

## Interface

Return a JSON array of `s` shots in input order. Each shot is an array of `n` controls, each `[real, imaginary]`, finite JSON numbers. No other stdout. See `*.json` and the corresponding `*.pulses.json` in `/app/practice/` for inputs and possible outputs. Common rotation of all controls in a bank is immaterial.

Use `/app/work` for development. Only `/app/output` travels. It must be a real directory containing `recover.py` and any helper modules: at most 32 regular `.py` files directly inside, 4 MiB total. No symbolic links, hard-linked files or subdirectories, except that a real `__pycache__` directory is ignored and made inaccessible. Source files and the submission directory are read-only during evaluation.

Each of at most 10 new banks runs separately via `python3 -E -s -B /app/output/recover.py` with one UTF-8 JSON request on stdin. Exit zero within 120 seconds per bank. Write at most 4 MiB of UTF-8 JSON to stdout. Each regular file, including scratch files and captured stderr, has a 64 MiB size limit. Core dumps are disabled.

Evaluation is offline with Python 3.13, NumPy 2.3.5, SciPy 1.16.3, 2 CPUs, 4 GiB RAM and 10 GiB storage. Each bank uses a different unprivileged user with no supplementary groups and a fresh writable working directory. Remaining processes are terminated after each request. There are no practice files. The environment sets `HOME` and `TMPDIR` to the working directory, `PATH=/usr/local/bin:/usr/bin:/bin`, `LC_ALL=C.UTF-8` and `OPENBLAS_NUM_THREADS=1`, `OMP_NUM_THREADS=1` (single-threaded OpenBLAS and OpenMP).
