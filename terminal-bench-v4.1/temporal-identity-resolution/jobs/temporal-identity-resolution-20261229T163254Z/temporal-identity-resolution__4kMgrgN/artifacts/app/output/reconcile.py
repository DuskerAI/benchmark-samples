"""Clearinghouse reconciliation. Handle one request in a fresh process."""
import json
import sys
import gc

sys.setrecursionlimit(100000)
sys.set_int_max_str_digits(0)


def audit(data):
    from ledger import Directory, Snapshot
    from diagram import Diagram, certificates
    d = Directory(data)
    left, right = (Snapshot(d, data[side], slack) for side, slack in zip(('left', 'right'), data['slack']))
    result = dict(optima=[[s.optimum, s.ways] for s in (left, right)])
    select = data['select']
    migration = data.get('migration')
    if migration is not None and not migration['tickets']:
        result['migration'] = []
        migration = None
    order = [q for i in d.order for q in d.questions[i]]
    if migration:
        from migration import plan_order
        order = plan_order(order, migration, left, right)
    pos = {q: i for i, q in enumerate(order)}
    public_order = [pos[i] for i in range(len(order))]
    if migration:
        dd = Diagram(len(order))
        l = left.release(dd, pos)
        r = right.release(dd, pos)
        result['spectrum'], sets, roots = dd.compare(l, r, {select, 'gain', 'loss'})
        root = roots[select]
        count, ones = sets.ones(root)
        result['ones'] = [ones[i] for i in public_order]
        code = None
        if data['index'] < count:
            bits = sets.unrank(root, data['index'], public_order)
            code = sum(bits[i] << q for q, i in enumerate(public_order))
    else:
        from publication import tabulate
        result['spectrum'], result['ones'], code = tabulate(left, right, select, data['index'])
        gc.collect()
    word = None
    proofs = [None, None]
    cert = None
    if code is not None:
        word = ''.join(str((code >> q) & 1) for q in range(len(order)))
        if select != 'gain':
            proofs[0] = left.optimize(code)
        if select != 'loss':
            proofs[1] = right.optimize(code)
        if select != 'keep':
            items = [d.public[q] for q in order]
            if migration:
                cert = certificates(dd, l if select == 'gain' else r, items, bits)
            else:
                from diagram import minimal
                other = left if select == 'gain' else right
                import reject
                try:
                    cert = reject.solve(other, code)
                except reject.Overflow:
                    # Many deletion messages can be indistinguishable under
                    # every possible combination of the exterior constraints.
                    from boundary import solve
                    try:
                        cert = solve(other, code)
                    except reject.Overflow:
                        # High boundary diversity favors a decision diagram.
                        pass
                if cert is None:
                    dd = Diagram(len(order))
                    feasible = other.release(dd, pos, subset=code)
                    failed = Diagram(len(order))
                    z = dd.map(feasible, lambda t: 0 if t else -1, failed)
                    del dd
                    gc.collect()
                    cert = minimal(failed, z, items, monotone=True)
                    del failed
    result.update(word=word, proofs=proofs, audit=cert)

    if migration:
        del dd
        gc.collect()
        from migration import migrate
        result['migration'] = migrate(migration, d, sets, roots, public_order)
        del sets
    gc.collect()
    if 'review' in data:
        from review import review
        result['review'] = review(data['review'], right)
    del left, right
    gc.collect()
    if 'futures' in data:
        futures = [Snapshot(d, f['through'], f['slack'], f['log']) for f in data['futures']]
        if 'reserve' in data:
            from reserve import reserve
            result['reserve'] = reserve(data['reserve'], futures)
            gc.collect()
        if 'hearing' in data:
            from hearing import hearings
            result.update(hearings(data, futures))
    return result


def main():
    data = json.load(sys.stdin)
    if 'desk' in data:
        from field import field
        result = field(data)
    else:
        result = audit(data)
    json.dump(result, sys.stdout, separators=(',', ':'))
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
