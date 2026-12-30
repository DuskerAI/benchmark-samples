"""Run each district separately; diagnose independent answers even after a failure."""
import hashlib
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile
import time

from districts import cases
from field import batches, grade_batch


class Rejection(Exception):
    pass


def prepare(source):
    if source.is_symlink() or not source.is_dir():
        raise Rejection('missing output directory')
    files = [p for p in source.iterdir() if p.name != '__pycache__']
    if source / 'reconcile.py' not in files:
        raise Rejection('missing reconcile.py')
    if len(files) > 32 or any(p.is_symlink() or not p.is_file() or p.suffix != '.py' for p in files):
        raise Rejection('expected at most 32 regular Python files')
    if sum(p.stat().st_size for p in files) > 2**21:
        raise Rejection('submission exceeds 2 MiB')
    for p in files:
        p.chmod(0o444)
    source.chmod(0o555)


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate JSON key')
    return obj


def invalid(value):
    raise ValueError('expected integer')


def limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (8 << 20, 8 << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def invoke(source, payload, uid, deadline, allowance):
    seconds = min(deadline - time.monotonic(), allowance)
    if seconds <= 0:
        raise Rejection('batch time exhausted')
    with tempfile.TemporaryDirectory() as work, tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        os.chown(work, uid, uid)
        proc = subprocess.Popen(
            [sys.executable, '-E', '-s', '-B', source / 'reconcile.py'],
            cwd=work, user=uid, group=uid, extra_groups=(), start_new_session=True,
            env={'HOME': work, 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LC_ALL': 'C.UTF-8',
                 'OPENBLAS_NUM_THREADS': '1', 'OMP_NUM_THREADS': '1', 'NUMBA_CACHE_DIR': work},
            stdin=subprocess.PIPE, stdout=out, stderr=err, preexec_fn=limits)
        try:
            proc.communicate(payload, timeout=seconds)
        except subprocess.TimeoutExpired:
            raise Rejection('request timed out') from None
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        if proc.returncode:
            err.seek(max(0, err.tell() - 350))
            raise Rejection(f'exit {proc.returncode}: {err.read(350).decode(errors="replace")}')
        out.seek(0)
        raw = out.read(2**21 + 1)
    if len(raw) > 2**21:
        raise Rejection('response exceeds 2 MiB')
    try:
        answer = json.loads(raw.decode(), object_pairs_hook=unique, parse_float=invalid, parse_constant=invalid)
    except (ValueError, RecursionError) as exc:
        raise Rejection(f'invalid response: {exc}') from None
    if not isinstance(answer, dict):
        raise Rejection('expected JSON object')
    return answer


def equal(actual, expected):
    if type(actual) is not type(expected):
        return False
    if isinstance(expected, list):
        return len(actual) == len(expected) and all(map(equal, actual, expected))
    if isinstance(expected, dict):
        return actual.keys() == expected.keys() and all(equal(actual[k], v) for k, v in expected.items())
    return actual == expected


def checks(expected, answer):
    missing = object()
    yield 'fields', answer.keys() == expected.keys()
    for key in ('spectrum', 'ones', 'word'):
        yield key, equal(answer.get(key, missing), expected[key])
    for key in ('optima', 'proofs'):
        pair = answer.get(key)
        valid = isinstance(pair, list) and len(pair) == 2
        for i, side in enumerate(('left', 'right')):
            yield from compare(key + '.' + side, expected[key][i], pair[i] if valid else missing)
    yield from compare('audit', expected['audit'], answer.get('audit', missing))
    if 'migration' in expected:
        target = expected['migration']
        rounds = answer.get('migration')
        if not isinstance(rounds, list):
            rounds = []
        yield 'migration.rounds', len(rounds) == len(target)
        for i, row in enumerate(target):
            actual = rounds[i] if i < len(rounds) else missing
            yield from compare(f'migration.round_{i+1}', row, actual)
    if 'review' in expected:
        target = expected['review']
        data = answer.get('review')
        data = data if isinstance(data, dict) else {}
        yield 'review.fields', data.keys() == target.keys()
        for key in ('accepted', 'minimal'):
            yield 'review.' + key, equal(data.get(key), target[key])
        swings = data.get('swings')
        swings = swings if isinstance(swings, dict) else {}
        yield 'review.providers', swings.keys() == target['swings'].keys()
        for i, key in enumerate(('opens', 'closes')):
            yield 'review.' + key, all(isinstance(swings.get(p), list) and len(swings[p]) == 2
                                       and equal(swings[p][i], pair[i]) for p, pair in target['swings'].items())

    for section in ('reserve', 'hearing', 'pool'):
        if section not in expected:
            continue
        target = expected[section]
        data = answer.get(section)
        data = data if isinstance(data, dict) else {}
        yield section + '.fields', data.keys() == target.keys()
        for key in sorted(target.keys() - {'picks'}):
            yield section + '.' + key, key in data and equal(data[key], target[key])
        picks = data.get('picks')
        valid = isinstance(picks, list)
        yield section + '.tickets', valid and len(picks) == len(target['picks'])
        if not valid:
            picks = []
        for i, pick in enumerate(target['picks']):
            actual = picks[i] if i < len(picks) else missing
            yield from compare(f'{section}.pick_{i+1}', pick, actual)


def compare(name, target, actual):
    if not isinstance(target, dict):
        yield name, equal(actual, target)
        return
    data = actual if isinstance(actual, dict) else {}
    yield name + '.fields', data.keys() == target.keys()
    for k, v in target.items():
        yield name + '.' + k, k in data and equal(data[k], v)


def encode(request):
    return (json.dumps(request, sort_keys=True, separators=(',', ':')) + '\n').encode()


def main():
    logs, source = Path('/logs/verifier'), Path('/app/output')
    gold = json.loads(Path(__file__).with_name('certified.json').read_text())
    tests = []
    start = time.time_ns() // 1_000_000
    deadline = time.monotonic() + 2400
    try:
        prepare(source)
        blocked = None
    except (Rejection, OSError) as exc:
        blocked = str(exc)

    def run(payload, uid, allowance):
        if blocked:
            return {}, blocked
        try:
            return invoke(source, payload, uid, deadline, allowance), None
        except Rejection as exc:
            return {}, str(exc)

    audit = {}
    for i, (names, request) in enumerate(batches(encode)):
        answer, reason = run(encode(request), 33000+i, 180)
        for key, error in grade_batch(names, request, answer, reason, audit):
            tests.append(dict(name=key, status='failed' if error else 'passed', duration=0,
                              message=error or ''))
    (logs / 'field.json').write_text(json.dumps(audit, sort_keys=True) + '\n')
    for i, (name, request) in enumerate(cases()):
        payload = encode(request)
        entry = gold.pop(name)
        if hashlib.sha256(payload).hexdigest() != entry['sha256']:
            raise RuntimeError(f'uncertified request: {name}')
        answer, reason = run(payload, 32000+i, 360)
        for field, ok in checks(entry['answer'], answer):
            tests.append(dict(name=f'{name}.{field}', status='passed' if ok else 'failed', duration=0,
                              message='' if ok else f'blocked: {reason}' if reason else f'incorrect {field}'))
    if gold or not tests:
        raise RuntimeError('certified case list mismatch')
    passed = sum(t['status'] == 'passed' for t in tests)
    summary = dict(tests=len(tests), passed=passed, failed=len(tests)-passed, skipped=0,
                   pending=0, other=0, start=start, stop=time.time_ns() // 1_000_000)
    report = {'results': {'tool': {'name': 'clearinghouse'}, 'summary': summary, 'tests': tests}}
    (logs / 'ctrf.json').write_text(json.dumps(report, indent=2) + '\n')
    (logs / 'reward.txt').write_text('1\n' if passed == len(tests) else '0\n')


if __name__ == '__main__':
    main()
