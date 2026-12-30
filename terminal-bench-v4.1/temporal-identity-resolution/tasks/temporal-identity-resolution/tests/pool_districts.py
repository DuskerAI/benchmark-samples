"""Settlement pools over backdated district ledgers."""
from districts import _District
from hearing_districts import _ask, _change, _future, _notice, _probe, _settle, _switches


def _pool(request, *tickets):
    request['pool'] = dict(tickets=list(tickets))
    return request


def _syndicate():
    # Each surviving owner is charged in just one future. After this toll
    # every competitive column sums to 50. Risk ten forces all five caps to
    # bind; several different simplices contain the same exposure vector.
    d = _District(1, 928)
    x = d.row(0, *'ABCDE')
    qs = [_ask(d, x, '@' + c) for c in 'ABCD']
    prior = d.vote(x, '@A')
    d.change('vote', prior, [0, None], at=20)
    futures = []
    for i, code in enumerate('ABCDE'):
        evidence = d.vote(x, '@' + code, None)
        toll = _change('Toll', evidence, [0, i + 1], at=24, lo=12, hi=13)
        futures.append(_future(toll, _change('Clear', prior, None, at=22), toll,
                               through=30, slack=i + 1))
    terms = [('A2', 0, [37, 2, 4, 6, 1]), ('A10', 0, [37, 2, 4, 6, 1]),
             ('B', 1, [4, 31, 8, 1, 6]), ('C', 2, [1, 8, 32, 4, 5]),
             ('D', 3, [8, 2, 7, 32, 1]), ('E', 4, [6, 5, 3, 1, 35]),
             ('Reserve', 0, [17, 16, 8, 1, 8]), ('Exchange', 2, [9, 8, 14, 7, 12]),
             ('Line', 3, [9, 1, 6, 19, 15]), ('Flat', 1, [12]*5)]
    offers = [_settle('Rush', {qs[0]: 1, qs[2]: 1}, [0]*5)]
    for name, owner, vector in terms:
        vector[owner] -= owner + 1
        offers.append(_settle(name, {q: int(i == owner) for i, q in enumerate(qs)}, vector))
    r = _notice(d.request('gain', 1), futures, [2, 7, 6, 3, 11], [0]*5, {}, 0, 0, [], offers, [0, 1])
    return _pool(r, 15, 1, 2, 7, 1, 16)


def _underwriters():
    # The probe promises a single underwriter before either file is opened.
    # All four policies are needed to equalize losses: the shadow prices of
    # the scenarios are proportional to 1:2:3:4, not the hearing stakes.
    d = _District(2, 162)
    x, y = d.row(0, 'Open', 'Held'), d.row(1, *'ABCD')
    file = _ask(d, x, '@Open')
    policy = [_ask(d, y, '@' + c) for c in 'ABCD']
    prior = d.vote(x, '@Open', 0)
    d.change('vote', prior, [1, None], at=20)
    futures = []
    for i, code in enumerate('ABCD'):
        toll = d.vote(y, '@' + code, None)
        futures.append(_future(_change('File', prior, [i % 2, None]),
                               _change('Toll', toll, [0, i + 2], at=8, lo=12, hi=13), slack=i + 2))
    stations = dict(A2=2, A10=2, B=1, T=3, T_=4)
    # Both installations can share B. The C tree can use either B or the
    # particular branch office already installed for A. T_ costs too much
    # to win the price tie, but its trees do fit in the budget.
    routes = [('a2', 'A2', 0), ('a10', 'A10', 0), ('a', 'A10', 0), ('b', 'B', 1),
              ('c2', 'A2', 2), ('c10', 'A10', 2), ('c', 'B', 2),
              ('d2', 'T', 3), ('d10', 'T', 3), ('d', 'T_', 3)]
    probes = [_probe(name, station, '1010' if i % 2 else '0101', {policy[j]: 1}, fee=1)
              for i, (name, station, j) in enumerate(routes)]
    offers = []
    for i, vector in enumerate(([73, 5, 7, 4], [4, 43, 6, 3], [4, 3, 30, 5], [7, 5, 1, 25])):
        vector[i] -= i + 2
        for bit in (1, 0):
            losses = [v - 1 if w % 2 == bit else 0 for w, v in enumerate(vector)]
            offers.append(_settle(f'File{i}_{bit}', {file: bit, policy[i]: 1}, losses))
    r = _notice(d.request('loss', 2), futures, [5, 3, 10, 1], [0]*4, stations, 7, 1,
                probes, offers, [0, 2, 1, 3])
    return _pool(r, 8, 7, 0, 4, 11, 12)


def _hairline():
    # Without a screen A and B attain m/(m+1). With C, weights 2:3m-1:1
    # improve this by just 1/((m+1)(3m+2)). Using A in both rare draws on
    # file four would breach the optimum by exactly 1/(3m+2).
    m = 10**34 + 9
    d = _District(1, 253)
    x, y = d.row(0, 'East', 'West'), d.row(0, 'New', 'Old')
    side, stamp = _ask(d, x, '@East'), _ask(d, y, '@New')
    prior, charge = d.vote(x, '@East', 1), d.vote(y, '@New', None)
    d.change('vote', prior, [0, None], at=22, name='Shift')
    futures = []
    for t in (0, 1, 3):
        change = _change('Void', 'Shift', None, kind='cancel', at=24, lo=12, hi=13)
        futures.append(_future(change, _change('Stamp', charge, [0, t] if t else None, at=9), slack=t))
    futures.append(_future(through=30))
    probes = [_probe('Screen', 'Desk', '0001')]
    offers = [_settle('B', {}, [1, 0, 0, 0]), _settle('A', {}, [0, m, m - 1, m]),
              _settle('C', {side: 1, stamp: 1}, [0, m - 2, m - 2, 0])]
    r = _notice(d.request('gain', 0), futures, [7, 11, 13, 3], [0]*4, {'Desk': 9}, 9, 1,
                probes, offers, [1, 0, 2])
    return _pool(r, 23, 4, 5, 0, 16, 24)


def _floor():
    # Both first scenarios are always tight. Even the two walk-away offers
    # dominate every other column. With X and Y alone the entire interval
    # 1/3 <= p(X) <= 1/2 wins; order the two endpoints before tree names.
    d = _District(1, 624)
    x = d.row(0, 'A', 'B')
    mark = _ask(d, x, '@A')
    prior = d.vote(x, '@A', 0)
    d.change('vote', prior, [1, None], at=18)
    futures = [_future(_change('Tariff', prior, [bit, cost], lo=12, hi=13), slack=cost)
               for bit, cost in [(1, 2), (0, 1), (0, 3), (1, 4)]]
    offers = [_settle(name, {}, [6, 6, 0, 0]) for name in ['Waive', 'Free']]
    for suffix in ('2', '10'):
        offers.extend([_settle('X' + suffix, {mark: 0}, [4, 6, 0, 8]),
                       _settle('Y' + suffix, {mark: 1}, [6, 5, 6, 0])])
    offers.extend([_settle('Cut', {mark: 0}, [4, 6, 2, 0]),
                   _settle('Flat', {mark: 1}, [6, 5, 3, 6]),
                   _settle('Over', {mark: 1}, [6, 5, 5, 8])])
    r = _notice(d.request('loss', 0), futures, [1, 1, 2, 10**25], [0]*4, {}, 0, 0, [], offers, [1, 2, 0])
    return _pool(r, 22, 21, 1, 16, 32, 33)


def _network():
    # The two halves have no-test minimax losses 6 and 8. A secret lottery
    # buying Lift in some draws and a Seal in others could beat 6. But the
    # installation precedes the lottery, so the right half needs the Seal.
    d = _District(3, 407)
    lane, suffix, mode = [_ask(d, d.row(i, 'A', 'B'), '@A') for i in range(3)]
    votes = [d.vote(d.rows[i]['id'], '@A', None) for i in (0, 1)]
    d.change('vote', votes[0], [1, None], at=20)
    futures = [_future(_change('Lane', votes[0], [i // 2, None]),
                       _change('Suffix', votes[1], [i % 2, None])) for i in range(4)]
    stations = dict(Bank=1, Lift=3, Seal2=3, Seal10=3)
    probes = [_probe('Gate', 'Bank', '0011'), _probe('Left', 'Lift', '0101', {lane: 0, mode: 1}),
              _probe('Right', 'Seal2', '0101', {lane: 1, mode: 1}),
              _probe('Rush', 'Seal2', '1010', {lane: 1, mode: 1}, fee=5),
              _probe('Relay', 'Seal10', '1010', {lane: 1, mode: 1}, fee=1)]
    offers = [_settle(f'Clear{i}', {lane: i // 2, suffix: i % 2}, [0]*4) for i in range(4)]
    for i, losses in enumerate(([0, 10, 0, 0], [15, 0, 0, 0], [0, 0, 0, 16], [0, 0, 16, 0])):
        offers.append(_settle(f'Bond{i}', {lane: i // 2, mode: 0}, losses))
    r = _notice(d.request('loss', 1), futures, [2, 1, 4, 5], [0]*4, stations, 4, 2,
                probes, offers, [2, 0, 1, 3])
    return _pool(r, 15, 14, 41, 40, 55, 56)


def _reels():
    # One lie per transcript, not per probe. On file zero the 5 and 7
    # offers must be mixed in ratio 7:5. On file one a tree may realize
    # either loss vector or their max. Trees realizing the max interleave
    # with both other profiles all the way down to the last fork.
    r, (q,), (zero, one) = _switches(1, 968)
    probes = [_probe(name, 'Tape', '1100' if i % 2 else '0011', tariff=1)
              for i, name in enumerate(['T2', 'T10', 'T', 't', 'T01', 'T_'])]
    probes.extend([_probe('Fork', 'Tape', '****'), _probe('z', 'Tape', '1111')])
    offers = [_settle(name, {q: 0}, [0, 5, 0, 0]) for name in ['A2', 'A10']]
    offers.append(_settle('B', {q: 0}, [7, 0, 0, 0]))
    offers.extend(_settle(name, {q: 1}, [0, 0, 0, 2]) for name in ['P', 'r'])
    offers.append(_settle('Q', {q: 1}, [0, 0, 3, 0]))
    r = _notice(r, [zero, zero, one, one], [2, 7, 11, 5], [1]*4, {'Tape': 3}, 3, 6,
                probes, offers, [2**78, 0, 10**27 - 1, 10**50])
    # Boundary between a two-draw block and the three-draw block having
    # exactly those two profiles as its prefix.
    edge = 701439650972924698943283867557025106588953136837167043775473532328759795687757866314433461714608699229847552000000
    return _pool(r, edge - 1, 0, 10**113 + 2**180, edge, 7016 * 10**110 + 2**149, 10**114)


def cases():
    yield 'pool_syndicate', _syndicate()
    yield 'pool_underwriters', _underwriters()
    yield 'pool_hairline', _hairline()
    yield 'pool_floor', _floor()
    yield 'pool_network', _network()
    yield 'pool_reels', _reels()
