from random import Random


class _Draw:
    # Only random() has a cross-version stream guarantee. Keep the shuffle
    # and index selection fixed too, since the input JSON is fingerprinted.
    def __init__(self, seed):
        self.draw = Random(seed).random

    def index(self, n):
        return int(self.draw() * n)

    def shuffle(self, items):
        for end in range(len(items) - 1, 0, -1):
            other = self.index(end + 1)
            items[end], items[other] = items[other], items[end]

    def permutation(self, n):
        items = list(range(n))
        self.shuffle(items)
        return items


class _District:
    def __init__(self, size, seed, *, irregular=False):
        self.rng = _Draw(seed)
        self.parents = [None]
        if irregular:
            slots = [0, 0]
            for i in range(1, size):
                self.parents.append(slots.pop(self.rng.index(len(slots))))
                slots.extend([i, i])
        else:
            self.parents.extend((i - 1) // 2 for i in range(1, size))
        self.names = [f'O{i}' for i in self.rng.permutation(size)]
        self.row_ids = self.rng.permutation(4 * size)
        self.question_ids = self.rng.permutation(4 * size)
        self.rows = []
        self.leased = set()
        self.evidence = []
        self.public = []
        self.log = []

    def change(self, kind, key, value, *, at=1, lo=0, hi=100, name=None):
        cid = name or f'C{len(self.log)}'
        self.log.append(dict(id=cid, kind=kind, key=key, value=value, at=at, lo=lo, hi=hi))
        return cid

    def merge(self, source, dest, day, *, at=1):
        self.change('merge', source, dest, lo=day, hi=day + 1, at=at)

    def row(self, office, *codes, day=1, keys=(), name=None):
        rid = name or f'R{self.row_ids.pop()}'
        for code in codes:
            if code not in self.leased:
                self.change('lease', 'K' + code, code)
                self.leased.add(code)
        accounts = ['K' + code for code in codes] + list(keys)
        self.rng.shuffle(accounts)
        self.rows.append(dict(id=rid, office=self.names[office], day=day, keys=accounts))
        return rid

    def vote(self, x, y, bit=1, penalty=None, *, day=12, at=2):
        eid = f'E{len(self.evidence)}'
        self.evidence.append(dict(id=eid, x=x, y=y, day=day))
        if bit is not None:
            self.change('vote', eid, [bit, penalty], at=at)
        return eid

    def ask(self, x, y, fee=1, *, day=12):
        self.public.append(dict(id=f'Q{self.question_ids.pop()}', x=x, y=y, day=day, fee=fee))

    def request(self, select, index, slack=(0, 0)):
        offices = [dict(id=self.names[i], parent=None if p is None else self.names[p])
                   for i, p in enumerate(self.parents)]
        log = self.log + self.log[::11]
        for table in (offices, self.rows, self.evidence, self.public, log):
            self.rng.shuffle(table)
        return dict(offices=offices, rows=self.rows, evidence=self.evidence,
                    public=self.public, log=log, left=10, right=30,
                    slack=list(slack), select=select, index=index)


def _archives(select, index):
    d = _District(3, 720)
    # Two aliases on the transaction day; neither is a synonym on day seven.
    a = d.row(0, 'Old1', 'Old2', keys=('Lapsed', 'Unknown'))
    b = d.row(0, 'B', day=2)
    c = d.row(0, 'C', day=3)
    d.change('lease', 'Lapsed', 'Mistake')
    d.change('lease', 'Lapsed', None, at=7)
    for old in ('Old1', 'Old2'):
        d.merge(old, 'Bridge', 1)
    d.merge('Bridge', 'A', 1)
    d.merge('B', 'A', 4)
    d.merge('A', 'Z', 4)
    d.merge('B', 'C', 5)
    d.merge('A', 'Z', 7, at=31)
    for x, y, day, bit in ((a, b, 4, 1), (b, c, 5, 1), (a, c, 6, 0)):
        d.vote(x, y, bit, day=day)
        d.ask(x, y, day=day)
    d.ask(a, '@Old1', day=7)
    d.vote(a, '@Z', 0, 7, day=7)
    dispute = d.vote(a, '@B', None, day=4)
    d.change('vote', dispute, [1, None], at=10, name='Tie10')
    d.change('vote', dispute, [0, 9], at=10, name='Tie2')

    # Only one branch of the double cancellation covers day two. The second
    # branch still blocks day one on the left, despite the first reinstatement.
    d.change('lease', 'Extra', 'X10')
    grant = d.change('lease', 'Extra', 'W', at=3)
    wide = d.change('cancel', grant, None, at=6, lo=1, hi=3)
    narrow = d.change('cancel', grant, None, at=6, lo=1, hi=2)
    d.change('cancel', wide, None, at=10, lo=1, hi=3)
    d.change('cancel', narrow, None, at=30, lo=1, hi=2)
    x = d.row(1, 'X10', 'X2', keys=('Extra',))
    beacon = d.row(1, day=2, keys=('Extra',))
    d.ask(beacon, '@W')
    d.ask(x, '@X2')
    d.ask(x, '@W', 3)
    d.vote(x, '@X10', 1, 3)
    d.vote(x, '@X10', 0, 3)

    # The earliest varying row in proof order is in the child, not the root.
    y = d.row(0, 'X2', 'X10', name='Pair2')
    z = d.row(2, 'X2', 'X10', name='Pair10')
    d.vote(y, z, 0)
    d.vote(y, '@X10', 1, 4)
    d.vote(z, '@X10', 1, 4)
    r = d.row(2, 'P', 'Q', 'S')
    restriction = d.vote(r, '@P', 0)
    clear = d.change('vote', restriction, None, at=6)
    d.change('cancel', clear, None, at=30, lo=12, hi=13)
    d.vote(r, '@Q', 1, 2)
    d.ask(r, '@P', 5)
    d.ask(r, '@Q')
    return d.request(select, index, (2, 2))


def _silent():
    d = _District(1, 31)
    d.row(0, 'A', 'B', 'C', 'D')
    d.row(0, 'A', 'B', 'C')
    d.row(0, 'A', 'B')
    d.row(0, 'D')
    d.merge('B', 'A', 1, at=30)
    return d.request('keep', 0)


def _prism(n, seed, select, index):
    # A proper three-colouring with just one colour visible per vertex. On
    # the right the visible colour varies, so even hidden choices can propagate
    # constraints across many vertices with identical bits on both sides.
    d = _District(n, seed)
    for j, shade in enumerate('ABC'):
        d.merge('Visible', 'A', 20 + j)
        d.merge('Visible', shade, 20 + j, at=30)
    paint = []
    for i, parent in enumerate(d.parents):
        x = d.row(i, 'A', 'B', 'C')
        paint.append(x)
        day = 20 + (i * 7 + i // 5) % 3
        d.ask(x, '@Visible', 1 + i % 4, day=day)
        if i % 3 != 2:
            d.ask(x, '@Visible', 1 + i % 5, day=day)
        if parent is not None:
            cost = 1 + i % 2 if i in (4, 8, 11, 14, 21) else None
            edge = d.vote(x, paint[parent], 0, cost)
            if i in (8, 14):
                d.change('vote', edge, [1, 2], at=30)
        if i in (3, 5, 8, 22, 35):
            tint = d.vote(x, '@C', 0, 1)
            if i in (3, 22):
                d.change('vote', tint, [1, 1], at=30)
    return d.request(select, index, (2, 3))


def _routing(tokens):
    # A state specifies how many units flow to each child. Different comparison
    # days project a parent to its appropriate outlet and a child to its sum.
    # With two units the leaves enforce distinct destinations, and at most one
    # expensive destination can be used within the rejecting side's slack.
    d = _District(127, 440 + tokens)
    splits = [(a, b) for a in range(tokens + 1) for b in range(tokens + 1 - a)]

    def code(parity, a, b):
        return f'Pipe{parity}_{a}{b}'

    for parity in (0, 1):
        for a, b in splits:
            name = code(parity, a, b)
            d.merge(name, f'Total{a + b}', 8)
            for outlet, amount in enumerate((a, b)):
                d.merge(name, f'Total{amount}', 4 + 2 * parity + outlet)
                d.merge(name, f'Total{a + b}', 4 + 2 * (1 - parity) + outlet)
    pipes = []
    for i, parent in enumerate(d.parents):
        parity = ((i + 1).bit_length() - 1) % 2
        states = splits if i < 63 else [(0, 0), (1, 0)]
        x = d.row(i, *(code(parity, *pair) for pair in states))
        pipes.append(x)
        if parent is not None:
            d.vote(pipes[parent], x, day=4 + 2 * (1 - parity) + (i - 1) % 2)
        if tokens == 2 and i >= 63 and i % 3 == 0:
            d.vote(x, '@Total0', 1, 1, day=8)
        # These interspersed independent bits change rank and proof counts,
        # but no inclusion-minimal explanation can include one of them.
        noise = d.row(i, 'Shown', 'Hidden1', 'Hidden2')
        d.ask(noise, '@Shown', 1 + i % 7)

    before, after = (tokens, 0) if tokens == 1 else (0, tokens)
    lock = d.vote(pipes[0], f'@Total{before}', day=8)
    d.change('vote', lock, None, at=30)
    d.vote(pipes[0], f'@Total{after}', day=8, at=30)

    # At a leaf two questions can block the same outlet. At higher levels a
    # block can replace several lower ones, sometimes at exactly the same fee.
    price = {}
    for i in range(126, 14, -1):
        x = pipes[i]
        if i >= 63:
            price[i] = 1 + i % 3
            d.ask(x, '@Total0', price[i], day=8)
            d.ask(x, '@Total1', price[i] + (i % 4 == 0), day=8)
        else:
            children = price[2 * i + 1] + price[2 * i + 2]
            fee = children + (0, 0, -1, 1, 0)[i % 5]
            price[i] = min(fee, children)
            if tokens == 2 and i >= 31 and i % 4 == 1:
                d.ask(x, '@' + code(1, 1, 1), 1)
            else:
                d.ask(x, '@Total0', fee, day=8)
            if i < 31:
                alt = '@Total0' if tokens == 1 else '@Total1'
                d.ask(x, alt, fee + i % 2, day=8)
    if tokens == 1:
        return d.request('gain', 10**38 + 17**26)
    return d.request('loss', 7**44 + 10**23 + 1, (0, 1))


def _cover():
    # The rejecting snapshot must pick one common mode. A fixed zero in a
    # published position incurs its toll in some modes and is free in others.
    # To certify rejection, every mode must exceed its own remaining allowance.
    d = _District(63, 919)
    groups = ('AB', 'BC', 'AC', 'A', 'B', 'C', 'ABC')
    for j, group in enumerate(groups):
        for mode in 'ABC':
            d.merge(mode, 'Yes' if mode in group else 'No', 20 + j)
    modes = []
    for i, parent in enumerate(d.parents):
        m = d.row(i, 'A', 'B', 'C')
        modes.append(m)
        if parent is not None:
            d.vote(m, modes[parent])
        else:
            d.vote(m, '@B', 0, 1)
        switch = d.row(i, 'Yes', 'No')
        hold = d.vote(switch, '@No')
        d.change('vote', hold, None, at=30)
        day = 20 + (i * 5 + i // 7) % len(groups)
        d.vote(m, switch, 1, 2 if i % 8 == 0 else 1, day=day, at=30)
        toll = 1 + (i * 11) % 4
        d.ask(switch, '@Yes', toll)
        d.ask(switch, '@No', toll + i % 2)
        d.ask(d.row(i, 'Dry', 'Wet', 'Fog'), '@Dry')
    return d.request('loss', 3**39 + 182, (0, 3))


def _braid(n, seed, select, index, slack):
    # Mixed local and edge votes use different partitions of the same owner
    # sets. All-A is jointly possible; a few independent tolls give both
    # directions of change even when other choices spend the entire budget.
    d = _District(n, seed, irregular=True)
    for day, source, target in ((7, 'C', 'D'), (8, 'B', 'A'), (8, 'D', 'C'),
                                (9, 'C', 'A'), (9, 'D', 'B'), (10, 'X', 'A'),
                                (10, 'Y', 'C')):
        d.merge(source, target, day)
    d.merge('C', 'B', 9, at=30)
    d.change('lease', 'Moving', 'D')
    d.change('lease', 'Moving', 'A', at=30, lo=2, hi=4)
    first, second = [], []
    for i, parent in enumerate(d.parents):
        a = d.row(i, 'A', 'B', 'C', keys=('Moving',), day=1 + i % 4)
        b = d.row(i, 'A', 'B', 'C')
        c = d.row(i, 'X', 'Y')
        first.append(a)
        second.append(b)
        link = d.vote(a, b, 1, None if i % 3 else 1, day=9)
        if i % 5 == 1:
            d.change('vote', link, None, at=30)
        if parent is not None:
            cost = (1, 2, None, None)[d.rng.index(4)]
            edge = d.vote(second[parent], a, 1, cost, day=7 + i % 2)
            if i % 4 == 1:
                d.change('vote', edge, [1, 1 if cost is None else None], at=30)
            if i % 3 == 2:
                d.vote(first[parent], a, 1, 1)
        if i % 2:
            d.vote(b, '@B', 0, 1 + i % 3)
        if i % 3:
            d.vote(a, '@C', 0, 1)
        if i < 4:
            toll = 2 if i < 2 else 1
            ticket = d.vote(c, '@X', 1, toll)
            d.change('vote', ticket, [1, 3 - toll], at=30)
        elif i % 3 == 0:
            d.vote(c, b, 1, 1, day=10)
        if i % 7 == 0:
            for bit in (0, 1):
                d.vote(a, '@B', bit, 10**18 + 37 * i + 5)
        d.ask(a, '@A', 1 + d.rng.index(6), day=7 + i % 3)
        d.ask(a, b, 1 + d.rng.index(6))
        if i % 4:
            d.ask(b, '@B', 1 + d.rng.index(6))
        d.ask(c, '@X', 1 + d.rng.index(6))
    return d.request(select, index, slack)


def _appeal(chain, size, seed):
    d = _District(size, seed)
    if chain:
        d.parents = [None] + list(range(size - 1))
    ids = [f'B{i}' for i in d.rng.permutation(size + 2)]
    providers = {p: [] for p in sorted(ids)}
    claims, rows = {}, []
    for i, parent in enumerate(d.parents):
        x = d.row(i, 'A', 'B')
        rows.append(x)
        # Rebasing can make a locally favourable withdrawal hurt the claim.
        bit = d.rng.index(2)
        local = d.vote(x, '@A', bit, 1 + d.rng.index(2))
        providers[ids[i]].append(local)
        if parent is not None:
            edge = d.vote(x, rows[parent], 1, 2 + d.rng.index(3))
            if i % 5 == 2:
                providers[ids[parent]].append(local)
            if i % 4 == 3:
                providers[ids[i]].append(edge)
            if chain and i % 6 == 0:
                providers[ids[i-2]].append(edge)
        if i % 8 == 3:
            contrary = d.vote(x, '@A', 1-bit, 1)
            providers[ids[-2]].append(contrary)
        if i == 0 or (chain and i in (size//2, size-1)):
            d.ask(x, '@A')
            claims[d.public[-1]['id']] = 1 if i == 0 else 0
        elif i % 9 == 1:
            d.ask(x, '@B')
        if i % 11 == 4:
            d.change('vote', local, [1-bit, 2], at=30)
    # Unanimous attestation required on a hard vote. One dormant provider
    # appears only on a claim whose winning vote has been cleared.
    veto = d.vote(rows[0], '@A', 0, None)
    providers[ids[0]].append(veto)
    providers[ids[1]].append(veto)
    stale = d.vote(rows[-1], '@B', 0, 4)
    providers[ids[-1]].append(stale)
    d.change('vote', stale, None, at=30)
    r = d.request('keep', 0, (1, 2))
    r['review'] = dict(providers=providers, claims=claims)
    return r


def _contested_reissue():
    # The appeal tests a partial claim under suspensions. Reissue must instead
    # use both original ledgers, even if the contested claim becomes possible.
    r = _appeal(True, 37, 629)
    row = next(q['x'] for q in r['public'] if q['id'] in r['review']['claims']
               and r['review']['claims'][q['id']] == 0)
    r['evidence'].append(dict(id='amend', x=row, y='@A', day=12))
    for at, desired in ((9, 1), (29, 0)):
        r['log'].append(dict(id=f'Amend{at}', at=at, lo=12, hi=13, kind='vote',
                             key='amend', value=[desired, None]))
    # The contested vote has two co-attestors, both also on other evidence.
    for key in sorted(k for k, ids in r['review']['providers'].items() if ids)[:2]:
        r['review']['providers'][key].append('amend')
    ids = [q['id'] for q in r['public'] if q['x'] != row]
    r['migration'] = dict(fixed=[], charges=[[1,ids[:2]], [2,ids[1:3]], [1,ids[-2:]]],
                          limit=3, tickets=[[0,0],[1,1],[0,0],[99,99]])
    return r


def cases():
    yield 'archives', _archives('gain', 1)
    replay = _archives('gain', 1)
    deliveries = replay['log']
    deliveries.extend(deliveries[1::2] + deliveries[::3])
    _Draw(446).shuffle(deliveries)
    yield 'redelivery', replay
    yield 'restored', _archives('loss', 1)
    yield 'shared', _archives('keep', 2)
    yield 'past_end', _archives('loss', 2)
    yield 'silent', _silent()
    yield 'prism', _prism(149, 445, 'gain', 10**18 + 12**10)
    yield 'refraction', _prism(63, 713, 'keep', 75319)
    yield 'outlets', _routing(1)
    yield 'confluence', _routing(2)
    yield 'cover', _cover()
    yield 'braid_gain', _braid(19, 195, 'gain', 289, (2, 2))
    yield 'braid_loss', _braid(17, 931, 'loss', 157, (2, 2))
    yield 'braid_keep', _braid(25, 699, 'keep', 19512, (1, 3))
    yield 'appeal_line', _appeal(True, 32, 738)
    yield 'appeal_tree', _appeal(False, 31, 387)
    from migration_districts import cases as migration_cases
    yield from migration_cases()
    yield 'contested_reissue', _contested_reissue()
    from reserve_districts import cases as reserves
    from hearing_districts import cases as hearings
    yield from reserves()
    yield from hearings()
    from pool_districts import cases as pools
    yield from pools()
