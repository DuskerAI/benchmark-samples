"""Synthetic panels of instruments shared by several record offices."""

from random import Random


def _panel(seed, sites, labs, copies, by_site, seats, disputes, outages, scope, ranks):
    rand = Random(seed).random

    def pick(n):
        return int(n * rand())

    def shuffle(seq):
        for end in range(len(seq) - 1, 0, -1):
            other = pick(end + 1)
            seq[end], seq[other] = seq[other], seq[end]

    # Each site commissions several tests from each lab. The two axes are
    # different ways to account for the budget and for correlated failures.
    tests = [(s, l, c) for s in range(sites) for l in range(labs) for c in range(copies)]
    shuffle(tests)
    n = len(tests)
    groups = [s if by_site else l for s, l, _ in tests]
    quota = [seats + i % 3 - 1 for i in range(sites if by_site else labs)]
    shuffle(quota)
    local = [[] for _ in range(sites)]
    common = [[] for _ in range(labs)]
    for i, (s, l, _) in enumerate(tests):
        local[s].append(i)
        common[l].append(i)

    # Overlapping failure domains: regional communications, lab service
    # contracts, and sometimes equipment batches. A fraction of instruments
    # are routed to a different hub. On longer routes an outage also affects
    # part of the downstream hub, including at the wraparound.
    losses = [[]]
    for axis, count in enumerate(outages):
        order = sorted(range(n), key=lambda i: tests[i][axis])
        for _ in range(n // 8):
            a, b = pick(n), pick(n)
            order[a], order[b] = order[b], order[a]
        for h in range(count):
            left = h * n // count
            right = (h + 1) * n // count if count <= 4 else left + n // 4
            losses.append(sorted(order[j % n] for j in range(left, right)))

    pairs = []
    capacity = sum(quota)
    network = range(n)
    for _ in range(disputes):
        # A disputed pair usually has local evidence, a second office on the
        # same route, and records indexed by a common lab. Some districts
        # rely more on portable tests that can be used across the network.
        site, lab = pick(sites), pick(labs)
        other = (site + (1 if rand() < .6 else 1 + pick(sites - 1))) % sites
        k = ranks[pick(len(ranks))]
        # Vary redundancy around the number needed for a quorum at the
        # prevailing sampling rate, including some scarce evidence.
        size = max(k, int((.85 + .95 * rand()) * k * n / capacity))
        chosen = set()
        support = []
        while len(support) < size:
            roll = pick(100)
            if roll < scope[0]:
                pool = local[site]
            elif roll < scope[1]:
                pool = local[other]
            elif roll < scope[2]:
                pool = common[lab]
            else:
                pool = network
            i = pool[pick(len(pool))]
            if i not in chosen:
                chosen.add(i)
                support.append(i)
        shuffle(support)
        weight = 20 + pick(981)
        pairs.append([weight, k, support])
    return dict(groups=groups, quota=quota, pairs=pairs, losses=losses)


def practice():
    return _panel(633, 4, 4, 2, True, 3, 85, (3, 3), (50, 65, 85), (1, 2, 3, 4))


def cases():
    # Site and lab counts, tests per contract, budget axis and mean quota,
    # dispute count, hub counts, cumulative scope mix and quorum distribution.
    specs = [
        ("screen_quays", 2503, 8, 6, 2, False, 6, 860, (3, 4), (65, 85, 94), (1, 1, 2, 3, 4)),
        ("screen_branches", 4079, 9, 8, 2, True, 5, 1210, (4, 4), (20, 35, 90), (2, 3, 4, 5, 5)),
        ("screen_counties", 5059, 12, 5, 3, False, 10, 1680, (3, 3, 3), (79, 87, 95), (1, 2, 2, 3)),
        ("screen_ferries", 6827, 11, 10, 2, True, 8, 2270, (6, 5), (44, 83, 90), (1, 2, 3, 4, 5)),
        ("screen_cardfile", 8087, 12, 11, 2, False, 8, 2950, (4, 5), (15, 27, 45), (1, 1, 2, 2, 3, 5)),
        ("screen_depots", 9403, 14, 8, 3, True, 7, 3500, (4, 4), (25, 40, 94), (2, 3, 3, 4, 5)),
        ("screen_circuit", 10567, 16, 12, 2, False, 12, 4400, (4, 4), (68, 78, 85), (1, 2, 3, 4, 4, 5)),
    ]
    for name, *spec in specs:
        yield name, _panel(*spec)
