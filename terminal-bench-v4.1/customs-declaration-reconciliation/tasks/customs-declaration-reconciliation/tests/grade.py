"""Isolate each entry. Do not propagate a transcription error into the accounting controls."""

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

LIMIT = 4 << 20
GROUPS = {
    "valuation": ("merch",),
    "apportionment": ("freight", "insurance"),
    "conversion": ("border", "taxable"),
    "tariff": ("code",),
    "proof": ("proof",),
    "reexport": ("returns",),
    "strip": ("permit", "strip"),
    "charge": ("duty",),
    "drawback": ("refund",),
    "principal": ("net", "change"),
    "remedies": ("exposure",),
}
SUMMARY = ("ways", "advice", "churn", "used", "totals", "open", "deposit", "late")
FACTS = ("receipt", "units", "landing_day", "condition", "seal")


class Invalid(Exception):
    pass


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj


def bad_number(_):
    raise ValueError("non-integer")


def parse(data):
    if len(data) > LIMIT:
        raise Invalid("exceeds 4 MiB")
    try:
        result = json.loads(
            data.decode("utf8"), object_pairs_hook=unique, parse_float=bad_number, parse_constant=bad_number
        )
    except (ValueError, RecursionError) as ex:
        raise Invalid(f"invalid JSON: {ex}") from None
    if type(result) is not dict:
        raise Invalid("expected an object")
    return result


def identical(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(b, list):
        return len(a) == len(b) and all(map(identical, a, b))
    if isinstance(b, dict):
        return a.keys() == b.keys() and all(identical(a[k], v) for k, v in b.items())
    return a == b


def landings(expected, actual):
    yield "desk.inventory", "" if actual.keys() == expected.keys() else "missing or extra pallet IDs"
    for i, target in sorted(expected.items()):
        got = actual.get(i)
        if type(got) is not list or len(got) != len(FACTS):
            reason = "missing or malformed attestation"
        else:
            reason = ", ".join(k for k, a, b in zip(FACTS, got, target) if not identical(a, b))
        yield "desk." + i, reason


def transit_checks(expected, actual):
    shape = actual.keys() == expected.keys() and all(
        type(actual[i]) is dict and actual[i].keys() == row.keys() for i, row in expected.items()
    )
    yield "transit.inventory", "" if shape else "missing or extra transit records or fields"
    for i, row in sorted(expected.items()):
        seen = actual.get(i)
        for field, target in row.items():
            correct = type(seen) is dict and field in seen and identical(seen[field], target)
            yield f"transit.{field}.{i}", "" if correct else f"incorrect {field}"


def accounting(expected, actual):
    filings = actual.get("filings")
    if type(filings) is not list:
        filings = []
    valid = actual.keys() == expected.keys() and len(filings) == len(expected["filings"])
    yield "envelope", "" if valid else "wrong envelope or filing count"
    for index, filing in enumerate(expected["filings"]):
        key = f"d{filing['day']}."
        f = filings[index] if index < len(filings) and type(filings[index]) is dict else {}
        shape = f.keys() == filing.keys() and identical(f.get("day"), filing["day"])
        yield key + "as_of", "" if shape else "wrong day or filing fields"
        rows = f.get("rows") if type(f.get("rows")) is dict else {}
        target = filing["rows"]
        ok = rows.keys() == target.keys() and all(
            type(rows[i]) is dict and rows[i].keys() == t.keys() for i, t in target.items()
        )
        yield key + "inventory", "" if ok else "wrong line IDs or fields"
        for concept, fields in GROUPS.items():
            wrong = [
                i
                for i, t in target.items()
                if type(rows.get(i)) is not dict
                or any(field not in rows[i] or not identical(rows[i][field], t[field]) for field in fields)
            ]
            yield key + concept, (f"{len(wrong)} lines: " + ", ".join(sorted(wrong)[:6])) if wrong else ""
        for name in SUMMARY:
            yield key + name, "" if identical(f.get(name), filing[name]) else "incorrect " + name


def prepare(root):
    if root.is_symlink() or not root.is_dir():
        raise Invalid("missing output directory")
    files = [f for f in root.iterdir() if f.name != "__pycache__"]
    if sum(f.suffix == ".py" for f in files) > 32 or any(
        f.is_symlink()
        or not f.is_file()
        or (f.name not in {"landings.json", "transit.json"} and f.suffix != ".py")
        for f in files
    ):
        raise Invalid("unexpected artifact type or count")
    if sum(f.stat().st_size for f in files) > LIMIT:
        raise Invalid("submission exceeds 4 MiB")
    for f in files:
        f.chmod(0o444)
    root.chmod(0o555)


def limits():
    resource.setrlimit(resource.RLIMIT_FSIZE, (LIMIT + 1, LIMIT + 1))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run(root, data, uid, deadline):
    seconds = min(deadline - time.monotonic(), 60)
    if seconds <= 0:
        raise Invalid("batch time exhausted")
    with (
        tempfile.TemporaryDirectory() as tmp,
        tempfile.TemporaryFile() as out,
        tempfile.TemporaryFile() as err,
    ):
        os.chown(tmp, uid, uid)
        proc = subprocess.Popen(
            [sys.executable, "-E", "-s", "-B", root / "close.py"],
            cwd=tmp,
            user=uid,
            group=uid,
            extra_groups=(),
            start_new_session=True,
            preexec_fn=limits,
            env={
                "HOME": tmp,
                "LC_ALL": "C.UTF-8",
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
            },
            stdin=subprocess.PIPE,
            stdout=out,
            stderr=err,
        )
        try:
            proc.communicate(data, timeout=seconds)
        except subprocess.TimeoutExpired:
            raise Invalid("request timed out") from None
        finally:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        if proc.returncode:
            err.seek(max(0, err.tell() - 300))
            raise Invalid(f"exit {proc.returncode}: " + err.read(300).decode(errors="replace"))
        out.seek(0)
        return parse(out.read(LIMIT + 1))


def encode(obj):
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def main():
    start = time.time_ns() // 1000000
    deadline = time.monotonic() + 900
    root, logs = Path("/app/output"), Path("/logs/verifier")
    release = json.loads(Path(__file__).with_name("release.json").read_bytes())
    tests = []

    def record(prefix, checks, block):
        for key, problem in checks:
            message = "blocked: " + block if block else problem
            tests.append(
                dict(name=prefix + key, status="failed" if message else "passed", duration=0, message=message)
            )

    try:
        prepare(root)
        invalid = ""
    except (OSError, Invalid) as exc:
        invalid = str(exc)

    def ledger(filename, truth, check):
        actual = {}
        problem = invalid
        if not problem:
            try:
                actual = parse((root / filename).read_bytes())
            except (OSError, Invalid) as exc:
                problem = str(exc)
        record("", check(truth, actual), problem)
        return actual

    ledger("transit.json", release["transit"], transit_checks)
    facts = release["facts"]
    reported = ledger("landings.json", facts, landings)
    # Replace disputed observations at the control desk before any broker calls.
    verified = {i: reported[i] if identical(reported.get(i), v) else v for i, v in facts.items()}
    if not invalid and not (root / "close.py").is_file():
        invalid = "missing close.py"
    books = json.loads(Path("/app/desk/books.json").read_bytes())
    requests = [(b["id"], dict(b, facts={i: verified[i] for i in b["lines"]})) for b in books]
    requests.extend(release["probes"].items())
    for idx, (name, request) in enumerate(requests):
        key = release["answers"].pop(name)
        data = encode(request)
        if hashlib.sha256(data).hexdigest() != key["sha256"]:
            raise RuntimeError("uncertified book: " + name)
        problem, actual = invalid, {}
        if not problem:
            try:
                actual = run(root, data, 33000 + idx, deadline)
            except Invalid as exc:
                problem = str(exc)
        record(name + ".", accounting(key["answer"], actual), problem)
    if release["answers"] or not 1 <= len(requests) <= 48:
        raise RuntimeError("invalid case inventory")
    count = len(tests)
    passed = sum(t["status"] == "passed" for t in tests)
    summary = dict(
        tests=count,
        passed=passed,
        failed=count - passed,
        skipped=0,
        pending=0,
        other=0,
        start=start,
        stop=time.time_ns() // 1000000,
    )
    report = dict(results=dict(tool={"name": "south-quay"}, summary=summary, tests=tests))
    (logs / "ctrf.json").write_bytes(encode(report))
    (logs / "reward.txt").write_text("1\n" if passed == count else "0\n")


if __name__ == "__main__":
    main()
