# Larkspur recovery interface

Each call to `python -E -s -B /app/output/recover.py` starts a new process. Read one UTF-8 JSON object with `family`, `calibration` and `probes` from stdin. Write only a JSON array of finite real numbers to stdout, one per probe in input order, then exit zero. No state is shared between calls.

The factory sheets define the measurements and the predictions to return:

- [Duplex](duplex.md): switched recurrent heads
- [Volterra](volterra.md): nonlinear temporal filters
- [Polyphase](polyphase.md): sampled state-space responses
- [Attention](attention.md): merged attention heads

Each `<family>.json` contains a `request` and its `answer`. The examples illustrate the format, not every operating regime. The captures are noiseless and the inputs meet the guarantees in the corresponding sheet. A model that fits the captures can still be wrong on new streams. Every prediction on every device must satisfy `abs(prediction - reference) <= 2e-6 + 2e-6 * abs(reference)`.

## Deployment limits

Use `/app/work` for development. Submit a real directory at `/app/output` containing `recover.py` and at most 31 other regular `.py` files directly inside it, 2 MiB total. No symbolic links, hard links, subdirectories (except `__pycache__`, which is ignored), stored answers, data files or downloaded dependencies. The source directory and modules are read-only at runtime.

Each call runs offline under a different unprivileged user with no supplementary groups. Its working directory and `HOME` are the same empty writable scratch directory. The runtime provides Python 3.13, the standard library, NumPy 2.3.5 and SciPy 1.16.3. The launcher sets `OPENBLAS_NUM_THREADS=1` and `OMP_NUM_THREADS=1`, `LC_ALL=C.UTF-8` and `PATH=/usr/local/bin:/usr/bin:/bin`. It does not inherit your development environment.

- 2 CPUs, 4 GiB RAM, 120 seconds per device, 900 seconds total for up to 60 devices. The process group is terminated after each call.
- At most 12 MiB of input and 1,000 probes per call. Requests may arrive in any order and are assessed independently.
- **Stdout must not exceed 1 MiB.** The file-size limit is 4 MiB per file, including scratch files and captured stderr. Core dumps are disabled.
