"""Disputed notices. Each district starts with an ordinary two-release ledger."""
from districts import _District


def _ask(d, x, y, day=12):
    d.ask(x, y, day=day)
    return d.public[-1]['id']


def _change(name, key, value, *, kind='vote', at=40, lo=0, hi=100):
    return dict(id=name, at=at, kind=kind, key=key, value=value, lo=lo, hi=hi)


def _future(*log, slack=0, through=50):
    return dict(through=through, log=list(log), slack=slack)


def _probe(name, station, reads, claims=None, fee=0, tariff=4):
    # A star permits both answers for free. Otherwise give the cost of a lie.
    if isinstance(reads, str):
        reads = [[tariff if bit == '1' else 0, tariff if bit == '0' else 0] for bit in reads]
    return dict(id=name, station=station, fee=fee, claims=claims or {}, reads=reads)


def _settle(name, claims, losses):
    return dict(id=name, claims=claims, losses=losses)


def _notice(r, futures, weights, errors, stations, budget, depth, probes, settlements, tickets):
    r.update(futures=futures, hearing=dict(weights=weights, errors=errors, stations=stations,
                                         budget=budget, depth=depth, probes=probes,
                                         settlements=settlements, tickets=tickets))
    return r


def _switches(width, seed):
    d = _District(width, seed)
    questions = []
    votes = []
    for i in range(width):
        x = d.row(i, 'A', 'B')
        questions.append(_ask(d, x, '@A'))
        votes.append(d.vote(x, '@A', None))
    d.change('vote', votes[0], [1, None], at=20)
    futures = []
    for i in range(2**width):
        bits = f'{i:0{width}b}'
        futures.append(_future(*(_change(f'Fix{j}', e, [int(bits[j]), None]) for j, e in enumerate(votes))))
    return d.request('loss', 0), questions, futures


def _turnstiles():
    # At most one of the two fast stations can be used. Each can serve both
    # halves of the tree. Their stakes balance, not their scenario counts alone.
    r, (a, b, c), futures = _switches(3, 199)
    stations = dict(Gate=2, Middle=1, Slow0=2, Slow1=2, Fast0=3, Fast1=3)
    probes = [_probe('R2', 'Gate', '00001111', fee=1), _probe('R10', 'Gate', '11110000', fee=1),
              _probe('up', 'Middle', '00110011', {a: 1}), _probe('down', 'Middle', '11001100', {a: 0})]
    settlements = []
    for i in range(4):
        pair = {a: i // 2, b: i % 2}
        probes.extend([_probe(f'S{i}', f'Slow{i % 2}', '01010101', pair, 1),
                       _probe(f'F{i}', f'Fast{i % 2}', '10101010', pair)])
        for j in [1, 0]:
            settlements.append(_settle(f'File{i}{j}', pair | {c: j}, [0]*8))
    return _notice(r, futures, [1, 5, 3, 3, 3, 4, 2, 5], [0]*8, stations, 8, 3,
                   probes, settlements, [3, 0, 4, 1, 2, 3])


def _arrears():
    # A and B each have a hidden witness. The fee for moving the witness
    # must not be charged again when the second promise agrees with it.
    d = _District(3, 814)
    hub = d.row(0, 'A', 'B')
    x, y = d.row(1, 'A', 'B'), d.row(2, 'A', 'B')
    source = d.row(0, 'East', 'West')
    d.vote(hub, x)
    link = d.vote(hub, y, 1, 3)
    prior = d.vote(hub, '@A', 1, 2)
    d.vote(hub, '@Never', 1, 13)
    seal = d.vote(source, '@East', None)
    d.change('vote', prior, [0, 2], at=21)
    first, last, side = _ask(d, x, '@A'), _ask(d, y, '@A'), _ask(d, source, '@East')
    futures = []
    for i in range(4):
        half = i // 2
        toll = _change('Toll', link, [1, 1 if half else 3], at=9, lo=12, hi=13)
        futures.append(_future(toll, _change('Witness', prior, [1 - i % 2, 2]),
                               _change('Seal', seal, [half, None]), toll, slack=2 + half))
    probes = [_probe('BindB', 'Desk', '0011', {first: 0}), _probe('BindA', 'Desk', '1100', {first: 1}),
              _probe('Repeat', 'Desk', '**01', {first: 1, last: 0}),
              _probe('Check', 'Desk', '10**', {first: 1, last: 1}),
              _probe('Waiver', 'Desk', '0011', fee=4)]
    settlements = [_settle('WestB', {side: 0, last: 0}, [4]*4),
                   _settle('WestA', {side: 0, last: 1}, [0]*4),
                   _settle('EastB', {side: 1, last: 0}, [0]*4),
                   _settle('EastA', {side: 1, last: 1}, [4]*4),
                   _settle('EastSame', {side: 1, first: 1, last: 0}, [0]*4)]
    return _notice(d.request('gain', 0, (1, 1)), futures, [1, 6, 3, 5], [0]*4,
                   {'Desk': 2}, 2, 2, probes, settlements, [2, 0, 1, 5, 9, 30])


def _rescission():
    d = _District(1, 707)
    x = d.row(0, keys=('Rent',), day=3)
    for at, code in enumerate('ABCD', 7):
        d.change('lease', 'Rent', code, at=at, name='Issue' + code)
    d.merge('B', 'A', 6)
    upper = _ask(d, x, '@A', 6)
    # Three tests suffice to identify all four codes: D has three zeros.
    marks = [_ask(d, x, '@' + code, 5) for code in 'ABC']
    d.change('cancel', 'IssueD', None, at=25, name='Late')
    d.change('cancel', 'Late', None, at=28)
    futures = []
    for i in range(8):
        code = 'ABCD'[i % 4]
        withdrawals = [_change('Void' + c, 'Issue' + c, None, kind='cancel', at=11, lo=3, hi=4)
                       for c in 'DCBA' if c > code]
        if i >= 4:
            withdrawals.extend([_change('Other', 'Issue' + code, None, kind='cancel', at=12),
                                _change('Restore', 'Other', None, kind='cancel', at=13, lo=3, hi=4)])
        withdrawals.append(_change('TooLate', 'Rent', 'B', kind='lease', at=15))
        futures.append(_future(*reversed(withdrawals), *withdrawals[:1], through=14))
    probes = [_probe('Test2', 'Array', '11001100', tariff=2, fee=1),
              _probe('Test10', 'Array', '00110011', tariff=1),
              _probe('Test1', 'Array', '11001100', tariff=2, fee=1),
              _probe('North', 'Relay', '01**01**', {upper: 1}),
              _probe('South', 'Relay', '**10**10', {upper: 0}),
              _probe('Both', 'Tower', '01010101', fee=2)]
    settlements = [_settle(c, {q: int(j == i) for j, q in enumerate(marks)}, [0]*8)
                   for i, c in enumerate('ABCD')]
    return _notice(d.request('keep', 0), futures, [2, 3, 5, 7, 2, 3, 5, 7],
                   [1, 2, 1, 2, 2, 1, 2, 1], {'Array': 3, 'Tower': 5, 'Relay': 2}, 8, 4,
                   probes, settlements, [0, 10, 98, 6, 23, 350, 10**20])


def _deadlock():
    r, (a, b), futures = _switches(2, 418)
    # The two southern files can always give a common transcript. A decisive
    # test at the cheap station would need an answer before it could run.
    probes = [_probe('Half', 'Hall', '0011'), _probe('Cut', 'Private', '0101'),
              _probe('P', 'Hall', '0101', tariff=1), _probe('Q', 'Hall', '1010', tariff=2),
              _probe('R', 'Hall', '0101', tariff=1), _probe('Lock', 'Hall', '0101', {b: 1})]
    settlements = [_settle(str(i), {a: i // 2, b: i % 2}, [0]*4) for i in range(4)]
    return _notice(r, futures, [1, 5, 8, 3], [0, 0, 2, 2], {'Hall': 2, 'Private': 3}, 4, 5,
                   probes, settlements, [0, 1, 0, 10**40])


def _tape():
    # Six interchangeable but separately named instruments plus one free
    # fork. The two copies of each file disagree on stakes and reachability.
    r, (q,), (zero, one) = _switches(1, 933)
    probes = [_probe(name, 'Tape', '1100' if i % 2 else '0011', tariff=1)
              for i, name in enumerate(['T2', 'T10', 'T', 't', 'T01', 'T_'])]
    probes.append(_probe('T1', 'Tape', '****'))
    settlements = []
    for bit in (1, 0):
        for which in (2, 1, 10, 0):
            losses = [0, 2] if which in (0, 2) else [2, 0]
            settlements.append(_settle(f'F{bit}_{which}', {q: bit}, losses * 2))
    # Fork first, then stop as soon as either corrected count reaches three.
    # Each copy has 19 tests (at least two IDs left at each) and 20 leaves
    # (two synonyms each), so even a single risk vector gives >= 2**78 trees.
    return _notice(r, [zero, zero, one, one], [7, 7, 11, 11], [2, 1, 1, 2], {'Tape': 6}, 6, 6,
                   probes, settlements, [0, 2**77 - 1, 10**21 + 918, 1, 2**77 - 1, 10**33, 10**200])


def _shadow():
    # Two files are compatible with every leaf. They see their worst losses
    # on opposite sides. Inferior siblings, even extra actions, may be free.
    r, (a, b), futures = _switches(2, 572)
    futures += [_future(through=10), _future(through=11)]
    probes = [_probe('Divide', 'Dock', '0011**'), _probe('Lower', 'Low', '01****', {a: 0}),
              _probe('Upper', 'High', '**10**', {a: 1}), _probe('Again', 'High', '000000', {a: 0}),
              _probe('Spin', 'Low', '*****1', {a: 1}), _probe('Idle', 'Else', '******')]
    settlements = []
    for i, (x, y) in enumerate([(3, 0), (0, 2), (1, 0), (0, 4)]):
        pair = {a: i // 2, b: i % 2}
        settlements.extend([_settle(f'M{i}', pair, [0]*4 + [x, y]),
                            _settle(f'B{i}', pair, [0]*4 + [x + 1, y + 1])])
    return _notice(r, futures, [2, 3, 5, 7, 11, 13], [0]*6, dict(High=2, Low=2, Dock=1, Else=1),
                   6, 4, probes, settlements, [0, 3, 25, 125, 384, 789, 10**9])


def _confluence():
    # A released word can leave every independent second row unspecified.
    # The toll for moving a cluster is the cheaper joint cut, not a sum over
    # its reported leaves. The two quarters in a claim share a parent edge.
    d = _District(127, 651)
    rows, edges, questions = [], [], []
    for i, parent in enumerate(d.parents):
        x, y = d.row(i, 'A', 'B'), d.row(i, 'C', 'D')
        rows.append(x)
        questions.append(_ask(d, x, '@B'))
        _ask(d, y, '@C')
        if parent is not None:
            edges.append(d.vote(x, rows[parent], 1, 2))
    prior = d.vote(rows[0], '@B', 0)
    d.change('vote', prior, [1, None], at=26)
    futures = []
    for i, (left, right) in enumerate([(1, 4), (4, 1), (3, 3), (2, 1), (1, 2), (4, 4)]):
        futures.append(_future(_change('Root', prior, [i // 3, None]),
                               _change('L', edges[0], [1, left]), _change('R', edges[1], [1, right]),
                               slack=3 + i % 2))
    probes = [_probe('Prior', 'Board', '000111'), _probe('Cheap', 'Board', '01010*'),
              _probe('East', 'Board', '***001', {questions[0]: 1}),
              _probe('West', 'Board', '001***', {questions[0]: 0})]
    settlements = []
    for root in [1, 0]:
        for side, start in enumerate([63, 95]):
            ids = [start + j for j in (0, 6, 17, 31)]
            claims = {questions[k]: 1 - root for k in ids}
            claims[questions[0]] = root
            settlements.append(_settle(f'Cut{root}{side}', claims, [0]*6))
        settlements.append(_settle(f'Defer{root}', {questions[0]: root}, [5]*6))
    return _notice(d.request('loss', 10**31, (0, 0)), futures, [3, 1, 2, 6, 7, 5], [0]*6,
                   {'Board': 1}, 1, 2, probes, settlements, [4, 0, 2, 1, 30])


def _dispatch():
    # Reads reveal overlapping cohorts, not a partition. Even when the set
    # of survivors is unchanged, their remaining allowances can differ.
    d = _District(1, 561)
    x = d.row(0, 'A', 'B', 'C')
    qs = [_ask(d, x, '@' + c) for c in 'ABC']
    votes = [d.vote(x, '@' + c, None) for c in 'ABC']
    futures = [_future(_change('Vote', votes[i], [1, 2]), slack=2) for i in (0, 1, 2, 1, 0)]
    probes = [_probe('Reader', 'X', [[0, 1], [2, 0], [0, 3], [0, 0], [2, 0]]),
              _probe('Meter', 'Y', '10110', tariff=2), _probe('Scale', 'Y', '10010', tariff=1),
              _probe('Dial', 'X', '00101', tariff=3), _probe('Bar', 'Z', '01100', tariff=2)]
    settlements = [_settle(f'Offer{c}', {q: 1}, [0]*5) for c, q in zip('ABC', qs)]
    settlements.append(_settle('Flat', {}, [1, 1, 3, 1, 1]))
    return _notice(d.request('keep', 2), futures, [3, 7, 11, 17, 5], [1, 2, 3, 1, 2],
                   {'X': 2, 'Y': 2, 'Z': 1}, 4, 3, probes, settlements, [0, 7, 17, 95, 170, 19**25])


def _counterseal():
    # At depth zero the unavailable test would have separated both groups.
    # The weighted break between the mirror settlements is three units.
    d = _District(1, 219)
    x = d.row(0, 'A', 'B')
    a, b = _ask(d, x, '@A'), _ask(d, x, '@B')
    v = d.vote(x, '@A', 1, 3)
    futures = [_future(_change('Counter', v, [1 - i % 2, 3]), slack=3) for i in range(9)]
    big = 10**24
    probes = [_probe('Sort', 'Desk', '101010101')]
    settlements = [_settle('Mirror', {b: 1}, [big]*9), _settle('Same2', {a: 1}, [big]*9),
                   _settle('False', {a: 1, b: 1}, [0]*9), _settle('Same10', {b: 0}, [big]*9)]
    return _notice(d.request('keep', 0), futures, [big]*8 + [1], [0]*9, {'Desk': 1}, 1, 0,
                   probes, settlements, [2, 0, 1, 0])


def cases():
    yield 'hearing_turnstiles', _turnstiles()
    yield 'hearing_arrears', _arrears()
    yield 'hearing_rescission', _rescission()
    yield 'hearing_deadlock', _deadlock()
    yield 'hearing_tape', _tape()
    yield 'hearing_shadow', _shadow()
    yield 'hearing_confluence', _confluence()
    yield 'hearing_dispatch', _dispatch()
    yield 'hearing_counterseal', _counterseal()
