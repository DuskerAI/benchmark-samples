# Bracken B-series signal processor

This is a synthetic architecture. The input is `{ "budget": B, "modes": [...] }`. The modes are mutually exclusive at run time, so they can reuse multipliers. They must **all** be resident: the union of the page numbers used by all their instructions must have cardinality at most B. There is no reload between modes, no separate budget per table and no charge for an unused tap. Page numbers have board-wide meaning; tap indices are local to a table in one mode.

## Running the compiler

Read one UTF-8 JSON board request from stdin and write one UTF-8 JSON array to stdout, then exit zero. Include a program for every mode, even if you cannot fit the whole board, so individual modes can be evaluated independently. Passing requires a valid program for every mode on every board. Paired examples and legal responses are in `/app/practice/`.

Develop in `/app/work`. Submit `compile_dsp.py` and any helpers directly under `/app/output`: at most 32 regular `.py` files and 4 MiB combined. No symbolic or hard links, other files, subdirectories or precomputed answers. The only exception is a real `__pycache__` directory, which is ignored and inaccessible at runtime.

A fresh unprivileged process runs `python3 -E -s -B /app/output/compile_dsp.py` offline for each board. Only the submission is transferred. Its files and directory are read-only. The working directory starts empty and writable; `HOME` and `TMPDIR` point there. `PATH` is `/usr/local/bin:/usr/bin:/bin` and `LC_ALL` is `C.UTF-8`. Processes left behind are terminated after each board.

The runtime has Python 3.13, its standard library, NumPy 2.3.5 and SciPy 1.16.3. `OPENBLAS_NUM_THREADS` and `OMP_NUM_THREADS` are both set to `1`. Limits: two CPUs, 4 GiB RAM, 120 seconds per board and up to 26 boards. Core dumps are disabled. Each file written, including captured stderr, is limited to 64 MiB. Stdout must not exceed 4 MiB per board.

## Instruction set

Each mode contains `target`, `banks`, `limit` and `family`. A bank is a list of fixed taps `[page, vector]`. The three banks, in order, are left input, right input and output. A program is a list of 1 through `limit` instructions. One instruction is an array of five JSON **integers**:

    [i, j, k, numerator, denominator]

Indices start at zero. Select vector a at tap i in bank 0, b at tap j in bank 1 and c at tap k in bank 2. For input vectors x and y this instruction adds

    (numerator / denominator) * dot(a, x) * dot(b, y) * c

to the output vector. Its three tap pages must be resident. There is no other routing restriction. Taps may be reused, and instructions may be repeated or reordered. The gain is an exact rational with `1 <= abs(numerator) < 2^127` and `1 <= denominator < 2^127`; it needn't be reduced. Sums start at zero. Treat the hardware as exact arithmetic without wraparound, clipping or rounding. No floats, booleans, strings or nonfinite literals in the response.

`target` is a three-dimensional integer array in **left, right, output** order. For every coordinate triple (u,v,w), the sum over the program of `gain * a[u] * b[v] * c[w]` must equal `target[u][v][w]` exactly. Thus the program must work for all inputs, not just a calibration vector. The output for a one-mode board is still a list of programs, for instance `[[[0,1,0,-1,2],[3,0,2,1,1]]]` shows the nesting, not a particular solution. The only board-wide constraint is the union of pages. No specific factorization, gain convention, or minimum beyond the published limits is required.

## Workloads

One board has 1–10 modes. There are at most 64 pages numbered 0–63, 1–600 taps per bank, 2–20 coordinates per vector and 1–32 multipliers per mode. Each request is at most 8 MiB. Vectors are nonzero and no two taps within a bank are proportional. Each board admits a solution. Different requests do not share any settings.

The following provenance is provided to help with synthesis. For this description only, contract the target against a third vector z, so the trilinear form is `sum target[u][v][w] x[u] y[v] z[w]`. Unknown linear changes of coordinates are independent on each axis. They are part of the target; do not apply them to the tables again. The three axes may be permuted, including the output axis. The dimensions and the target as supplied are authoritative.

* **cascade**: a sum of one to three 2×2 matrix products in calibrated coordinates. Each contributes `trace(X Y Z)` where each of X,Y,Z is a linear reshaping of one axis. There are seven multipliers per product. For b products, an axis of length m has a joint 4b by m full-column-rank linear map into the block coordinates; at least one axis has m = 4b. The other maps can be dense rectangular embeddings. The tap tables include a feasible choice using a separate seven-product formula per block in suitable bases.
* **wedge**: one to three 3D cross products contracted with a third vector, five multipliers per block. Equivalently each contribution is `det[X Y Z]` for three column vectors. All joint coordinate maps are square and invertible. A blockwise implementation exists.
* **stencil**: all three dimensions are n, 4–8. In independent invertible bases the three vectors describe real polynomials X,Y,Z of degree below n. The form takes the coefficient of degree n−1 in `X Y Z` reduced modulo a fixed monic polynomial of degree n. The reduction polynomial need not be square-free or split into real roots. The tables support a `2n−1` product interpolation formula on two of the axes, in some order. Evaluation points are distinct rational projective points (infinity means leading coefficient), may include roots of the reduction polynomial, and may vary between formulas. The third table folds interpolation and reduction together. Distinct formulas may reuse taps.
* **blend**: an unstructured mixer, the sum of `limit` separable products of three linear forms. Two dimensions are equal to d, the other is p in {3,5,7}, with d > p. The number of products can exceed **every** dimension, up to `floor(2 p d / (p+1))` inclusive. The tables can contain many directions close to one another; the exact integer operator matters.

The tables are the result of pooling alternative designs and can include compatible subsets that don't extend to a full program. Examples illustrate formats and valid programs, not exhaustive configurations. Boards may require different choices for the same mode depending on the other resident modes. No physical constraint beyond the instruction set and the page budget applies.
