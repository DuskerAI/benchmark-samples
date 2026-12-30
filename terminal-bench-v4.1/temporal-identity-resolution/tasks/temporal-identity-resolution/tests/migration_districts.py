from itertools import product

from districts import _District


class _Machine(_District):
    # One row per office. An owner is a local transition (incoming state,
    # public bits, state for each child). Each edge has a comparison day of
    # its own, on which both endpoints project to the state on that edge.
    def __init__(self, size, seed, *, tree=False):
        super().__init__(size, seed)
        if not tree:
            self.parents = [None] + list(range(size - 1))
        self.children = [[] for _ in self.parents]
        for i, parent in enumerate(self.parents[1:], 1):
            self.children[parent].append(i)

    def stage(self, left, right=None):
        i = len(self.rows)
        if right is None:
            right = left
        keys = []
        for j, rule in enumerate(dict.fromkeys(left + right)):
            state, bits, *outputs = rule
            code = f'T{i}_{j}'
            key = 'K' + code
            keys.append(key)
            if rule in left:
                self.change('lease', key, code)
            if (rule in left) != (rule in right):
                self.change('lease', key, code if rule in right else None, at=20)
            if i:
                self.merge(code, f'S{state}', 2 + i)
            for child, out in zip(self.children[i], outputs):
                self.merge(code, f'S{out}', 2 + child)
            for k, bit in enumerate(bits):
                if bit == '1':
                    self.merge(code, 'On', 96 + k)
        row = self.row(i, keys=keys)
        if i:
            self.vote(row, self.rows[self.parents[i]]['id'], day=2 + i)
        ids = []
        for k in range(len(left[0][1])):
            self.ask(row, '@On', 1 + self.rng.index(7), day=96 + k)
            ids.append(self.public[-1]['id'])
        return ids

    def issue(self, select, index, limit, charges, tickets, fixed=()):
        self.rng.shuffle(charges)
        request = self.request(select, index)
        request['migration'] = dict(fixed=list(fixed), charges=charges, limit=limit,
                                    tickets=tickets)
        return request


def _counter():
    # Columns GG AB CD UVS. GG is fixed; UVS is free. In group 00 the
    # first old word ties between two new words. Only one reciprocates,
    # but approval has to wait until the other leaves with its zero-price
    # partner. A shared word would spoil this if allowed into either pool.
    common = '000000110'
    old = [common, '000000000', '000100000',
           '010000000', '010000010', '010000100',
           '100000000', '110000000']
    new = [common, '001000001', '000100001',
           '010000001', '010000111',
           '100010001', '110000001', '110001001']
    d = _Machine(3, 173)
    words = list(dict.fromkeys(old + new))
    g, h, a = d.stage([(0, w[:3], words.index(w)) for w in old],
                      [(0, w[:3], words.index(w)) for w in new])
    b, c, e = d.stage([(i, w[3:6], i) for i, w in enumerate(words)])
    d.stage([(i, w[6:]) for i, w in enumerate(words)])
    # Group 01 is K(3,2); 10 has no affordable link. The extra new
    # statement in 11 contributes a nomination-only band in round one.
    charges = [[1, [a]], [1, [a]], [1, [a, b]], [2, [b]], [4, [c]], [2, [e]]]
    return d.issue('keep', 0, 3, charges, [[1, 2], [0, 0], [0, 1], [7, 3]], [g, h])


def _vault():
    # No adjacent ones vs no adjacent zeroes starting with a one. Only
    # the alternating word survives on both sides. Nothing is charged:
    # even the last two coordinates of a rectangle have enormous ranks.
    d = _Machine(93, 916)
    for i in range(len(d.parents)):
        left = [(a, str(b), b) for a, b in product(range(2), repeat=2) if not a * b]
        right = [(a, str(b), b) for a, b in product(range(2), repeat=2) if a or b]
        if not i:
            left = [(0, '0', 0), (0, '1', 1)]
            right = [(0, '1', 1)]
        d.stage(left, right)
    # Keep the shuffle within eight-office blocks. Ranking still follows
    # public order, but a prefix only cuts one block of the chain at a time.
    block = {q['id']: i // 8 for i, q in enumerate(d.public)}
    request = d.issue('loss', 2**64 + 109, 0, [],
                      [[0, 2**255 + 7**82], [1, 3**149 + 11**55], [0, 10**80]])
    request['public'].sort(key=lambda q: block[q['id']])
    return request


def _terraces():
    # The two headers pay independently (0..4); neither header is fixed.
    # Identical paid tails with a unique realization on both sides can
    # climb one level per round. Tied tails stay at level zero and compete
    # across levels: changing a guard may be cheaper than climbing again.
    d = _Machine(46, 241)
    levels = range(5)
    head = d.stage([(0, f'0{k:03b}', k) for k in levels],
                   [(0, '1000', k) for k in levels])
    other = d.stage([(k, '000', 0) for k in levels],
                    [(k, f'{k:03b}', 0) for k in levels])
    charges = [[price, [q]] for block in (head[1:], other)
               for price, q in zip((4, 2, 1), block)]

    # State is the trailing run of ones in the 88 paid bits. At four
    # offices a local pattern permits a second, unpriced realization.
    def rules(trigger):
        result = []
        for run, pair in product(range(3), ('00', '01', '10', '11')):
            text = '1' * run + pair
            if '111' not in text:
                out = len(text) - len(text.rstrip('1'))
                suffixes = ('0', '1') if pair == trigger else (('0',) if trigger else ('',))
                result.extend((run, pair + suffix, out) for suffix in suffixes)
        return result

    plain = rules(None)
    for i in range(44):
        if i % 11 == 6:
            a, b, free = d.stage(rules('00'), rules('10' if i % 2 else '00'))
            charges.extend([[1 + i // 11, [a]], [4, [b]], [1, [a, b]]])
        else:
            a, b = d.stage(plain)
            charges.extend([[2, [a]], [3, [b]]])
    tickets = [[2**(68 - k) + 13**15 + k, 5**31 + 2**(51 + k)] for k in levels]
    tickets.append([0, 3**44 + 5])
    return d.issue('gain', 17**18 + 81, 8, charges, tickets)


def _ribbons():
    # A left mark covers a prefix of the ones, a right mark a prefix of
    # the zeroes. The entirely unmarked releases are shared. A matching
    # base string with k marks on each side costs 2k. Changing a base bit
    # can save two mark fees, tying different strings in later rounds.
    d = _Machine(39, 326)
    charges = []

    def rules(i, target):
        transitions = []
        for live, bit in product((1,) if not i else (0, 1), '01'):
            can_mark = live and bit == target
            for mark in ('01' if can_mark else '0'):
                out = int(mark) if can_mark else live
                for bonus in (('0', '1') if bit == '0' else ('0',)) if i >= 37 else ('',):
                    transitions.append((live, bit + mark + bonus, out))
        return transitions

    for i in range(39):
        base, mark, *_ = d.stage(rules(i, '1'), rules(i, '0'))
        toll = 7 if i >= 37 else (3 if i < 6 or i % 5 == 0 else 2)
        charges.extend([[toll, [base]], [1, [mark]]])
    tickets = [[2**(34 - k) + 7**8, 3**23 + 5**k] for k in range(5)]
    tickets.append([0, 0])
    return d.issue('keep', 9**11 + 1, 10, charges, tickets)


def _canopy():
    # Independent sets of the tree, split by total parity. The incoming
    # state gives the parent's bit and this subtree's parity. At limit two
    # a cross-link must flip just one bit, but which cheap flips are legal
    # depends on the neighbours, including both children of a branch.
    d = _Machine(79, 865, tree=True)
    charges = []
    for i, children in enumerate(d.children):
        rules = []
        for parent, here in ((0, 0), (0, 1), (1, 0)):
            for parts in product(range(2), repeat=len(children)):
                state = 2 * parent + (here + sum(parts)) % 2
                rules.append((state, str(here), *(2 * here + p for p in parts)))
        if i:
            q, = d.stage(rules)
        else:
            q, = d.stage([r for r in rules if r[0] == 0], [r for r in rules if r[0] == 1])
        price = 1 if i in (4, 10) or i in range(40, 79, 6) else 2
        charges.append([price, [q]])
    return d.issue('loss', 7**17 + 17, 2, charges,
                   [[5**14 + 13, 3**34 + 91], [0, 2**49 + 97], [2, 10**40]])


def _turnstile():
    # On the left the second track must avoid 11, on the right the first
    # must. After removing the intersection, each direction must repair
    # one track AND introduce a violation on the other. Prices alternate
    # out of phase, so not all minimum repairs are mutual.
    d = _Machine(30, 827)
    charges = []
    for i in range(30):
        choices = [(prev, a + b) for prev in ((0, 1) if i else (0,))
                   for a, b in product('01', repeat=2)]
        x, y = d.stage([(p, w, int(w[1])) for p, w in choices if not p or w[1] == '0'],
                       [(p, w, int(w[0])) for p, w in choices if not p or w[0] == '0'])
        charges.extend([[1 if i % 3 == 1 else 2, [x]], [1 if i % 3 == 2 else 2, [y]]])
    return d.issue('gain', 11**12 + 43, 3, charges,
                   [[3**15 + 251, 3**26 + 89], [7, 2**33 + 7], [0, 5**18 + 1]])


def _staircase():
    # An account suffix fixes the first level at which replacement is
    # contested. Each round uncovers new ties behind unique cheaper choices.
    # Most suffix bits are protected; a few paid changes allow competition
    # across different stopping levels.
    d = _Machine(52, 1120)
    left, right = [], []
    for stop in range(4):
        for k in range(stop + 1):
            for flag in range(2 if k == stop else 1):
                left.append((0, f'0{k:02b}{flag}', stop))
            for flag in range(3 if k == stop else 1):
                right.append((stop, f'{k:02b}{flag:02b}', stop))
    old = d.stage(left, [(0, '1000', t) for t in range(4)])
    new = d.stage([(t, '0000', t) for t in range(4)], right)
    charges = [[p, [q]] for block in (old[1:3], new[:2]) for p, q in zip((2,1), block)]
    fixed, paid = [], []
    for i in range(2, 52):
        rules = []
        for state, bit in product(range(4), range(2)):
            tail = (state - bit*(1+i%3)) % 4
            if i < 51 or not tail:
                rules.append((state, str(bit), tail))
        q, = d.stage(rules)
        if i in (9, 10, 33):
            paid.append(q)
        else:
            fixed.append(q)
    charges.extend([[1, paid[:2]], [1, paid[1:]], [2, [paid[2]]]])
    return d.issue('loss', 10**13, 6, charges,
                   [[2**42+7, 2**45+13], [2**40, 2**48], [0, 2**50+1], [0, 0], [0, 10**35]], fixed)


def cases():
    yield 'counter', _counter()
    yield 'vault', _vault()
    yield 'terraces', _terraces()
    yield 'ribbons', _ribbons()
    yield 'canopy', _canopy()
    yield 'turnstile', _turnstile()
    yield 'staircase', _staircase()
