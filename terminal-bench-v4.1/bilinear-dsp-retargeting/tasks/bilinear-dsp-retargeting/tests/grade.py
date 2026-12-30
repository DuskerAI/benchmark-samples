"""Execute one unprivileged compiler per board, then inspect its arithmetic offline."""

import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time

from replay import checks

LIMIT = 4 << 20


class Rejected(Exception):
    pass


def encode(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def reject_literal(_):
    raise ValueError("only arrays and integers are valid")


def parse(raw):
    if len(raw) > LIMIT:
        raise Rejected("response exceeds 4 MiB")
    try:
        obj = json.loads(raw.decode("utf8"), parse_constant=reject_literal)
    except (ValueError, RecursionError) as exc:
        raise Rejected(f"invalid JSON: {exc}") from None
    if not isinstance(obj, list):
        raise Rejected("response must be a list of programs")
    return obj


def prepare(root):
    if root.is_symlink() or not root.is_dir():
        raise Rejected("missing submission")
    # -B prevents writes but not reads. Keep stale bytecode out of imports.
    cache = root / "__pycache__"
    if cache.is_symlink() or (cache.exists() and not cache.is_dir()):
        raise Rejected("invalid cache directory")
    if cache.is_dir():
        cache.chmod(0o700)
    files = [p for p in root.iterdir() if p.name != "__pycache__"]
    if root / "compile_dsp.py" not in files or len(files) > 32:
        raise Rejected("missing compile_dsp.py or too many files")
    size = 0
    for path in files:
        info = path.lstat()
        if path.suffix != ".py" or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Rejected("expected regular Python source files")
        size += info.st_size
    if size > LIMIT:
        raise Rejected("source exceeds 4 MiB")
    for path in files:
        path.chmod(0o444)
    root.chmod(0o555)


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 << 20, 64 << 20))


def invoke(root, data, uid):
    with (
        tempfile.TemporaryDirectory() as wd,
        tempfile.TemporaryFile() as stdout,
        tempfile.TemporaryFile() as stderr,
    ):
        os.chown(wd, uid, uid)
        proc = subprocess.Popen(
            [sys.executable, "-E", "-s", "-B", root / "compile_dsp.py"],
            cwd=wd,
            user=uid,
            group=uid,
            extra_groups=(),
            start_new_session=True,
            preexec_fn=limits,
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=stderr,
            env={
                "HOME": wd,
                "TMPDIR": wd,
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "LC_ALL": "C.UTF-8",
                "OPENBLAS_NUM_THREADS": "1",
                "OMP_NUM_THREADS": "1",
            },
        )
        try:
            proc.communicate(data, timeout=120)
        except subprocess.TimeoutExpired:
            raise Rejected("request timed out") from None
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            # A worker can create its own session. The per-board UID is never reused.
            for entry in Path("/proc").iterdir():
                if entry.name.isdecimal():
                    try:
                        if entry.stat().st_uid == uid:
                            os.kill(int(entry.name), signal.SIGKILL)
                    except (FileNotFoundError, ProcessLookupError):
                        pass
        if proc.returncode:
            stderr.seek(max(0, stderr.tell() - 300))
            raise Rejected(f"exit {proc.returncode}: {stderr.read(300).decode(errors='replace')}")
        stdout.seek(0)
        return stdout.read(LIMIT + 1)


def grade(root, logs):
    start = time.time_ns() // 1000000
    release = json.loads(Path(__file__).with_name("boards.json").read_bytes())
    if not 1 <= len(release) <= 26:
        raise RuntimeError("invalid run inventory")
    try:
        prepare(root)
        blocked = ""
    except (OSError, Rejected) as exc:
        blocked = str(exc)
    tests = []
    for idx, (name, case) in enumerate(release.items()):
        data = encode(case["run"])
        if hashlib.sha256(data).hexdigest() != case["sha256"]:
            raise RuntimeError(f"uncertified input {name}")
        problem, actual = blocked, None
        if not problem:
            try:
                raw = invoke(root, data, 32000 + idx)
                actual = parse(raw)
                # Keep the submitted program for independent post-run replay.
                # No grading context or earlier result is visible to the solver.
                (logs / f"{name}.programs.json").write_bytes(raw)
            except Rejected as exc:
                problem = str(exc)
        for key, detail in checks(case["run"], actual):
            reason = "blocked: " + problem if problem else detail
            tests.append(
                dict(
                    name=f"{name}.{key}", status="failed" if reason else "passed", message=reason, duration=0
                )
            )
    passed = sum(t["status"] == "passed" for t in tests)
    summary = dict(
        tests=len(tests),
        passed=passed,
        failed=len(tests) - passed,
        skipped=0,
        pending=0,
        other=0,
        start=start,
        stop=time.time_ns() // 1000000,
    )
    report = dict(results=dict(tool={"name": "bracken-dsp"}, summary=summary, tests=tests))
    (logs / "ctrf.json").write_bytes(encode(report))
    (logs / "reward.txt").write_text("1\n" if passed == len(tests) else "0\n")


if __name__ == "__main__":
    grade(Path("/app/output"), Path("/logs/verifier"))
