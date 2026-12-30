"""Corrections arrive independently; public order is shuffled after gate assignment."""
from math import comb

from districts import _District


def amend(key, value, *, kind='vote', at=40, lo=1, hi=20, name=None):
    return dict(id=name or f'A{key}', kind=kind, key=key, value=value, at=at, lo=lo, hi=hi)


def future(slack, *changes, through=40):
    return dict(through=through, slack=slack, log=list(changes))


def ticket(index=0, alternate=0, low=1, high=10**400):
    return dict(index=index, alternate=alternate, low=low, high=high)


def finish(d, futures, dispatch, channels, pins, tickets):
    request = d.request('keep', 0, (1, 1))
    request.update(futures=futures, reserve=dict(dispatch=dispatch, channels=channels,
                                               pins=pins, tickets=tickets))
    return request


def ask(d, *args, **kwargs):
    d.ask(*args, **kwargs)
    return d.public[-1]['id']


def depots(n):
    # One reader is always available, a second bit of information requires a
    # signed instruction. The multiplicity distribution has n+1 distinct bins.
    d = _District(n, 517, irregular=True)
    pins, dispatch, channels = [], [], {}
    for i in range(n):
        x = d.row(i, 'Red', 'Blue')
        y = d.row(i, 'Jet', 'Ink')
        g = ask(d, x, '@Red')
        dispatch.append(g)
        if i % 2:
            pins.append(x)
        first = [0, 1, 0, 1] if i % 3 else [1, 1, 0, 0]
        second = [9, 9, 4, 4] if i % 3 else [3, 6, 3, 6]
        channels[ask(d, y, '@Jet')] = [[None, 1, first], [g, i % 2, second], [g, i % 2, first]]
        if i % 3 == 2:
            # Complemented publication, not another free reading.
            channels[ask(d, y, '@Ink')] = [[None, 0, [4, 1, 0, 2]]]
    d.rng.shuffle(dispatch)
    k = n//2
    value = 1 << (2*n + 2*k)
    return finish(d, [future(0) for _ in range(4)], dispatch, channels, pins,
                  [ticket(3**41, 5**92), ticket(comb(n,k)-1, comb(value,2)-1, value, value),
                   ticket(0, comb(value,2), value, value), ticket(comb(n,k), 0, value, value),
                   ticket(2**n-1, 2**(4*n)+97)])


def anchors():
    # A and B publish the same answer but incur opposite penalties under two
    # rivals. Pinning commits before the corrected evidence is known.
    d = _District(6, 311)
    pins, dispatch, channels = [], [], {}
    votes = []
    for i in range(6):
        x = d.row(i, 'A', 'B', 'C')
        pins.append(x)
        q = ask(d, x, '@C')
        if i % 2:
            dispatch.append(q)
        else:
            channels[q] = [[None, 0, [1, 2, 3]]]
        votes.append((d.vote(x, '@A', 1, 1), d.vote(x, '@B', None), d.vote(x, '@C', None)))
    worlds = [future(6)]
    for i in [1, 2]:
        updates = []
        for k, row in enumerate(votes):
            updates.extend([amend(row[0], None), amend(row[i], [1, 1 + (i == 2 and k == 0)])])
        worlds.append(future(5 if i == 1 else 4, *updates))
    return finish(d, worlds, dispatch, channels, pins, [ticket(), ticket(2, 1), ticket(4, 3), ticket(7)])


def archive():
    d = _District(2, 429)
    x = d.row(0, 'A', 'B', 'C')
    y = d.row(1, 'A', 'B')
    a = ask(d, x, '@A', day=15)
    b = ask(d, y, '@B')
    q = ask(d, x, '@B', day=15)
    edge = d.vote(x, y, 0, 2)
    vote = d.vote(y, '@A', 1, 3)
    new = d.change('vote', vote, [0, None], at=30)
    # Revoke a revocation on only one day. An out-of-window amendment and a
    # duplicate never count; the same change ID can have a different scope in
    # a different hypothetical log.
    revoke = amend(new, None, kind='cancel', name='Withdraw')
    restore = amend('Withdraw', None, kind='cancel', at=41, lo=12, hi=13, name='Restore')
    merge = amend('C', 'A', kind='merge', lo=15, hi=16, name='Successor')
    worlds = [future(2, revoke, restore, merge, through=40),
              future(2, restore, revoke, amend(edge, [1,1]), through=41),
              future(3, revoke, revoke, amend('KC', 'B', kind='lease'), through=41)]
    r = finish(d, worlds, [], {a:[[None,0,[0,1,2]]], q:[[None,0,[0,1,2]]],
                                b:[[None,0,[1,0,1]]]}, [x], [ticket(),ticket(0,2),ticket(1)])
    r['migration'] = dict(fixed=[], charges=[[1,[a,b]], [2,[q]]], limit=3, tickets=[[0,0],[1,0]])
    r['review'] = dict(claims={b:0}, providers={'Office':[vote,edge], 'Backup':[vote], 'Other':[]})
    r['hearing'] = dict(weights=[10**21+13,10**21,1],errors=[1,0,1],stations={'front':1,'seal':2},
                        budget=2,depth=2,tickets=[0,1,99],probes=[
                            dict(id='Trace',station='seal',fee=0,claims={q:0},reads=[[0,1],[1,0],[0,2]]),
                            dict(id='Trace2',station='front',fee=0,claims={},reads=[[0,2],[1,0],[1,0]])],
                        settlements=[dict(id='Hold',losses=[2,2,2],claims={}),
                                     dict(id='Stitch',losses=[0,0,2],claims={b:0}),
                                     dict(id='Release',losses=[1,0,0],claims={b:1})])
    return r


def split(n, chain):
    # Each edge belongs to a different current settlement office in different
    # futures. Heading continuations meet across branches through a common slack.
    d = _District(n, 221 + chain)
    if chain:
        d.parents = [None] + list(range(n-1))
    dispatch, channels, pinned, rows, logs = [], {}, [], [], [[], []]
    for i, parent in enumerate(d.parents):
        x = d.row(i, 'A', 'B')
        rows.append(x)
        q = ask(d, x, '@A')
        if i % 4 == 0:
            dispatch.append(q)
        else:
            channels[q] = [[None, 0, [2, 4]]] if i % 5 else []
        if i % 7 == 1:
            pinned.append(x)
        if parent is not None:
            e = d.vote(rows[parent], x, 1, 1)
            for w in range(2):
                if i % 5 == 2 + w:
                    logs[w].append(amend(e, None))
                elif i % 7 == 5 + w:
                    logs[w].append(amend(e, [0,1]))
    return finish(d, [future(2, *log) for log in logs], dispatch, channels, pinned,
                  [ticket(), ticket(2, 5), ticket(17, 202), ticket(3, 35, 10), ticket(1,0,1,1)])


def splice():
    # Locally invisible C/B choices propagate down two branches. Repeated
    # signals are not independent sources; a gated partition may refine another.
    d = _District(8, 921)
    pins, dispatch, channels, rows, changes = [], [], {}, [], []
    for i, p in enumerate(d.parents):
        x = d.row(i, 'A', 'B', 'C')
        rows.append(x)
        if i % 3 == 0:
            pins.append(x)
        if p is not None:
            edge = d.vote(x, rows[p], 1, 1)
            if i % 2:
                changes.append(amend(edge, [0, 1]))
        if i % 2:
            g = ask(d, x, '@C')
            dispatch.append(g)
            channels[ask(d, x, '@B')] = [[g,0,[0,0,1]], [None,0,[1,2,1]]]
        else:
            channels[ask(d, x, '@A')] = [[None,0,[0,0,1]]]
    return finish(d, [future(1),future(1,*changes),future(1)], dispatch, channels, pins,
                  [ticket(),ticket(1,1),ticket(3,2),ticket(0,3,4)])


def deadlock():
    d = _District(1, 922)
    x = d.row(0, 'A', 'B', 'C')
    q = ask(d, x, '@A')
    # Pairwise owner agreement is possible, joint agreement is not. All three
    # owners look identical on the publication day.
    d.merge('B', 'A', 12)
    d.merge('C', 'A', 12)
    worlds = [future(0, amend('K'+c, None, kind='lease')) for c in 'ABC']
    return finish(d, worlds, [q], {}, [x], [ticket(), ticket(0, 0, 0, 0)])


def rebate(n):
    # Multiplicity depends on the mix of dispatch classes, not on the size
    # of the heading. Counting histories instead of their images changes it.
    d = _District(n, 701)
    dispatch, channels, updates = [], {}, []
    for i in range(n):
        x = d.row(i, 'A', 'B', 'C')
        g = ask(d, x, '@A')
        dispatch.append(g)
        channels[ask(d, x, '@B')] = [[g,0,[0,1]]] if i % 3 else []
        if i % 6 == 4:
            # An unrestricted hidden witness with no published answer.
            d.row(i, 'M', 'N')
        if i % 2:
            updates.append(amend(d.vote(x, '@C', None), [0,1]))
        else:
            d.vote(x, '@B', 0, 1)
    return finish(d, [future(2),future(2,*updates)], dispatch, channels, [],
                  [ticket(), ticket(37,37), ticket(5,4000,50,2000000), ticket(0,0,1,1)])


def escrow():
    # Six private approvals form a chain across both futures. Their newly
    # published comparisons disagree even though the transaction owner cannot
    # change. The remaining offices can fill a reserve book independently.
    n = 52
    d = _District(n, 917)
    d.parents = [None] + list(range(n-1))
    pins, dispatch, channels, corrections = [], [], {}, []
    for i in range(n):
        if i < 6:
            x = d.row(i, 'A', 'B', 'C')
            if pins:
                d.vote(x, pins[-1], 1, 1)
            pins.append(x)
            corrections.append(amend(d.vote(x, '@A', 1, 1), None))
            corrections.append(amend(d.vote(x, '@B', None), [1,1]))
            # Transaction-day pins ignore day 7's new merger.
            channels[ask(d, x, '@C', day=7 if i % 2 else 8)] = [[None,0,[1,0]]]
        else:
            row = d.row(i, 'X', 'Y')
            if i % 3 == 1:
                dispatch.append(ask(d, row, '@X'))
            else:
                channels[ask(d, row, '@Y')] = [[None,0,[0,1]]]
    corrections.append(amend('A', 'C', kind='merge', lo=7, hi=8))
    return finish(d, [future(6),future(6,*corrections)], dispatch, channels, pins,
                  [ticket(97, 2**90+307),ticket(2**12, 2**65+9),ticket(0, 2**95, 2**62)])


def cases():
    yield 'reserve_triad', deadlock()
    yield 'reserve_restoration', archive()
    yield 'reserve_anchors', anchors()
    yield 'reserve_splice', splice()
    yield 'reserve_branches', split(15, False)
    yield 'reserve_chain', split(28, True)
    yield 'reserve_rebate', rebate(14)
    yield 'reserve_depots', depots(96)
    yield 'reserve_escrow', escrow()
