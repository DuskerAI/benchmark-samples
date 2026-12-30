"""Read one reconciliation request and emit the requested public result."""
import json
import sys
import time
import gc

sys.setrecursionlimit(50000)
sys.set_int_max_str_digits(0)


def audit(request):
    from ledger import District, Snapshot
    from release import publications
    d = District(request)
    sides = [Snapshot(d, request[key], request["slack"][i], review=request.get("review") if i else None)
             for i, key in enumerate(("left", "right"))]
    answer = publications(d, sides)
    gc.collect()
    if "review" in request:
        from appeals import review
        answer["review"] = review(sides[1], request["review"])
        gc.collect()
    if "migration" in request:
        from migration import migrate
        answer["migration"] = migrate(d, sides, request["migration"])
        gc.collect()
    if "futures" in request:
        futures = [Snapshot(d, f["through"], f["slack"], f["log"]) for f in request["futures"]]
        if "reserve" in request:
            from reserve import reserve
            answer["reserve"] = reserve(d, futures, request["reserve"])
            gc.collect()
        if "hearing" in request:
            from hearing import hearings
            answer.update(hearings(d, futures, request["hearing"], request.get("pool")))
    return answer


def main():
    start = time.monotonic()
    request = json.load(sys.stdin)
    if "desk" in request:
        from field import decisions
        answer = dict(decisions=decisions(request["desk"], request["orders"], start+171.0))
    else:
        answer = audit(request)
    print(json.dumps(answer, separators=(",", ":")))


if __name__ == "__main__":
    main()
