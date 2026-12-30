"""Inland return, including a manual reading of the published depositions."""

import json
from pathlib import Path
import sys

from PIL import Image

import roads
import seals
import tally


READERS = {"roads": roads.read, "seals": seals.read, "tally": tally.read}


def commercial(evidence, skip=None):
    # The witness abstracts describe the stand itself (never an invoice line).
    frame, conveyance = evidence.split("/")
    act, _, term = frame.partition("+")
    transport, _, journey = conveyance.partition("+")
    border = {"sea": 1, "rail": 2, "road": 3, "air": 4, "river": 8}[transport]
    if journey == "through" and skip != "accompanied":
        border = 3
    elif journey and skip == "trailer":
        border = 3

    if act == "rescission":
        business = 21
    elif act == "replacement":
        taken = term in {"received", "agent"}
        if skip == "promise" and term in {"late", "courier"}:
            taken = True
        business = 22 if taken else 23
    elif act == "work":
        business = 41 if term == "out" else 42
    elif act in {"purchase", "trade", "option"}:
        business = 11
    elif act == "approval":
        business = 12
    elif act == "pool" and not (term == "fee" and skip == "hire"):
        business = 31
    elif act in {"loan", "pool"}:
        business = 33 if term == "fee" else 32
    else:
        assert act == "gift"
        business = 91
    return business, border


def abstracts():
    # Human factual annotations of the four regions. No register IDs or decisions.
    root = Path(__file__).resolve().parent
    for area in ("gulf", "sound", "reach", "estuary"):
        for line in (root / f"movement_{area}.txt").read_text().splitlines():
            if line.strip():
                name, *evidence = line.split()
                assert len(evidence) == 24, name
                yield name, evidence


def exhibits(desk, name, readers=READERS):
    for field, interpret in readers.items():
        with Image.open(desk / "paper" / f"{name}-{field.upper()}.png") as page:
            page.load()
            yield field, interpret(page)


def return_book(desk):
    roster = {}
    for b in json.loads((desk / "books.json").read_bytes()):
        for key in sorted(b["lines"]):
            roster.setdefault(key.split("/")[0], []).append(key)
    statements = dict(abstracts())
    assert statements.keys() == roster.keys()
    result = {}
    for name, keys in roster.items():
        pictured = dict(exhibits(desk, name))
        for j, (key, testimony) in enumerate(zip(keys, statements[name], strict=True)):
            nature, mode = commercial(testimony)
            result[key] = {field: results[j] for field, results in pictured.items()}
            result[key].update(business=nature, border=mode)
    return result


if __name__ == "__main__":
    json.dump(return_book(Path(sys.argv[1])), sys.stdout, sort_keys=True)
