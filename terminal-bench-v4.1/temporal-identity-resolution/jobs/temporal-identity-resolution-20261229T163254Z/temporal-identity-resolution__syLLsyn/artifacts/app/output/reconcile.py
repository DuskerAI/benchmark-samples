"""Clearinghouse request entry point."""
import gc
import json
import sys


def reconcile(req):
    if 'desk' in req:
        from field import decisions
        return {'decisions': decisions(req)}
    from ledger import District, Snapshot
    from audit import audit
    d = District(req)
    sides = [Snapshot(d, req[k], req['slack'][i], review=(i == 1 and 'review' in req))
             for i, k in enumerate(('left', 'right'))]
    response = audit(d, sides)
    if 'review' in req:
        gc.collect()
        from review import review
        response['review'] = review(sides[1], req['review'])
    del sides
    if 'futures' in req:
        gc.collect()
        futures = [Snapshot(d, f['through'], f['slack'], f['log']) for f in req['futures']]
        if 'reserve' in req:
            from reserve import reserve
            response['reserve'] = reserve(d, futures, req['reserve'])
        if 'hearing' in req:
            from hearing import hearing
            gc.collect()
            response.update(hearing(d, futures, req['hearing'], req.get('pool')))
    return response


if __name__ == '__main__':
    sys.setrecursionlimit(100000)
    sys.set_int_max_str_digits(0)
    result = reconcile(json.load(sys.stdin))
    json.dump(result, sys.stdout, separators=(',', ':'))
    print()
