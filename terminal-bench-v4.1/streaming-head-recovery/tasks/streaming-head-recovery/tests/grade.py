"""Grade frozen plant responses without importing model submissions or oracle modules."""
import json
import math
import os
from pathlib import Path
import resource
import signal
import stat
import subprocess
import sys
import tempfile
import time

SOURCE = Path('/app/output')


class Rejection(Exception):
    pass


def prepare(source):
    if source.is_symlink() or not source.is_dir():
        raise Rejection('missing deployment')
    files = [p for p in source.iterdir() if p.name != '__pycache__']
    if source / 'recover.py' not in files or len(files) > 32:
        raise Rejection('expected recover.py and at most 31 additional modules')
    size = 0
    for p in files:
        info = p.lstat()
        if p.suffix != '.py' or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Rejection('expected regular Python modules only')
        size += info.st_size
        p.chmod(0o444)
    if size > 2**21:
        raise Rejection('deployment exceeds 2 MiB')
    source.chmod(0o555)


def limits():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (4 << 20, 4 << 20))


def run(payload, uid, deadline):
    budget = min(120, deadline - time.monotonic())
    if budget <= 0:
        raise Rejection('total replay time exceeded')
    with (tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as out,
          tempfile.TemporaryFile() as err):
        os.chown(work, uid, uid)
        proc = subprocess.Popen(
            [sys.executable, '-E', '-s', '-B', SOURCE/'recover.py'], stdin=subprocess.PIPE,
            stdout=out, stderr=err, cwd=work, user=uid, group=uid, extra_groups=(),
            start_new_session=True, preexec_fn=limits,
            env=dict(PATH='/usr/local/bin:/usr/bin:/bin', LC_ALL='C.UTF-8', HOME=work,
                     OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1'))
        try:
            proc.communicate(payload, timeout=budget)
        except subprocess.TimeoutExpired as e:
            raise Rejection('request timed out') from e
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        if proc.returncode:
            err.seek(max(0, err.tell()-350))
            raise Rejection(f'exit {proc.returncode}: {err.read(350).decode(errors="replace")}')
        out.seek(0)
        raw = out.read(2**20 + 1)
        if len(raw) > 2**20:
            raise Rejection('response exceeds 1 MiB')
        return raw


def compare(raw, expected):
    values = json.loads(raw.decode('utf-8'))
    if type(values) is not list or len(values) != len(expected):
        raise Rejection(f'expected an array of {len(expected)} scores')
    errors = []
    for i, (got, want) in enumerate(zip(values, expected)):
        if type(got) not in (float, int) or not math.isfinite(got):
            raise Rejection(f'nonfinite or nonnumeric probe {i}')
        if abs(got-want) > 2e-6 + 2e-6*abs(want):
            errors.append(i)
    if errors:
        i = errors[0]
        raise Rejection(f'{len(errors)}/{len(expected)} wrong; first probe {i}: '
                        f'got {values[i]:.10g}, expected {expected[i]:.10g}')


def main():
    started = time.time_ns() // 1_000_000
    plants = json.loads(Path(__file__).with_name('plants.json').read_bytes())
    try:
        prepare(SOURCE)
        blocked = ''
    except (Rejection, OSError) as exc:
        blocked = str(exc)
    deadline = time.monotonic() + 900
    tests = []
    for i, (name, plant) in enumerate(plants.items()):
        reason = blocked
        if not reason:
            payload = json.dumps(plant['request'], separators=(',', ':')).encode()
            try:
                compare(run(payload, 33000+i, deadline), plant['answer'])
            except (Rejection, ValueError, OverflowError, RecursionError, OSError) as exc:
                reason = f'{type(exc).__name__}: {exc}'
        tests.append(dict(name=name, status='failed' if reason else 'passed',
                          duration=0, message=reason[:500] if reason else 'OK'))
    passed = sum(t['status'] == 'passed' for t in tests)
    summary = dict(tests=len(tests), passed=passed, failed=len(tests)-passed, skipped=0,
                   pending=0, other=0, start=started, stop=time.time_ns()//1_000_000)
    logs = Path('/logs/verifier')
    report = dict(results=dict(tool=dict(name='larkspur-recovery'), summary=summary, tests=tests))
    (logs/'ctrf.json').write_text(json.dumps(report, indent=2) + '\n')
    (logs/'reward.txt').write_text('1\n' if tests and passed == len(tests) else '0\n')


if __name__ == '__main__':
    main()
