"""Competing repairs across branch, household and forwarding records."""
from random import Random


def _batch(seed, count, offices, rows, accounts, sizes, fee, mode):
    draw = Random(seed).random

    def pick(n):
        return int(draw() * n)

    def shuffle(items):
        for i in range(len(items) - 1, 0, -1):
            j = pick(i + 1)
            items[i], items[j] = items[j], items[i]
        return items

    records = offices * rows
    ids = shuffle(list(range(records)))
    clients = shuffle(list(range(offices * accounts)))
    fees = [0] * len(clients)
    for i, c in enumerate(clients):
        # Some require tracing through a representative; others have a
        # current address. Households normally share a contact channel.
        if i % accounts % 3 == 0:
            channel = 45 + pick(121)
        fees[c] = min(10000, fee * (channel + pick(41) - 20) // 100)
    stakes = [625 + pick(650) for _ in ids]
    anchors = shuffle(list(range(records)))
    plans = []
    for i in range(count):
        anchor = anchors[i] if i < records else pick(records)
        office, slot = divmod(anchor, rows)
        size = sizes[pick(len(sizes))]
        other = (office + 1 + pick(offices - 1)) % offices
        group = pick(accounts // 3) * 3
        party = group + pick(3)
        if mode == 'households' and draw() < .78:
            party = slot % accounts
            group = party // 3 * 3
        bundle = [anchor]
        while len(bundle) < size:
            # A plan starts from a disputed row. Other rows may represent
            # another file with the same key, a move, or a linked account.
            branch = office
            pos = pick(rows)
            if mode == 'intake':
                # Separate old and new files. Most plans straddle both.
                if len(bundle) == 1:
                    pos = (slot + 1) % 2 + 2 * pick(rows // 2)
                if draw() < .14:
                    branch = other
            elif mode == 'moves':
                if len(bundle) % 2:
                    branch = (office + 1) % offices if draw() < .68 else other
            elif mode == 'index':
                # Index rows are consulted by more proposals than history.
                if draw() < .3:
                    pos = pick(rows // 6)
                if draw() < .22:
                    branch = other
            elif mode == 'exchange':
                branch = pick(offices) if draw() < .48 else other
            else:
                if draw() < .12:
                    branch = other
                if mode == 'households' and draw() < .52:
                    pos = (group + pick(3) + accounts * pick(rows // accounts)) % rows
            row = branch * rows + pos
            if row not in bundle:
                bundle.append(row)

        contacts = [office * accounts + party]
        if draw() < (.85 if mode in ('escrow', 'archive') else .57):
            contacts.append(office * accounts + group + (party + 1 + pick(2)) % 3)
        if draw() < (.52 if mode in ('moves', 'exchange') else .22):
            contacts.append(other * accounts + pick(accounts))
        if mode == 'archive' and draw() < .55:
            contacts.append(office * accounts + (group + 3 + pick(3)) % accounts)

        # Independent evidence quality varies even on the same records;
        # longer chains cost more to document and have a wider upside.
        evidence = 65 + pick(71)
        benefit = sum(stakes[r] for r in bundle) * evidence // 100 + 80 - 25 * size
        plans.append([min(10000, benefit), [ids[r] for r in bundle],
                      [clients[c] for c in contacts]])
    return dict(records=records, fees=fees, plans=shuffle(plans))


def cases():
    yield 'docket_intake', _batch(48996, 2490, 12, 32, 12, (2, 2, 2, 3, 4), 740, 'intake')
    yield 'docket_households', _batch(92517, 3170, 11, 48, 15, (2, 3, 3, 4, 5, 6), 1390, 'households')
    yield 'docket_escrow', _batch(84613, 4060, 16, 46, 18, (2, 2, 3, 3, 4), 2820, 'escrow')
    yield 'docket_moves', _batch(70823, 4490, 10, 72, 24, (3, 3, 3, 4, 5), 1270, 'moves')
    yield 'docket_archive', _batch(51374, 4910, 19, 50, 21, (4, 5, 5, 6, 7), 2190, 'archive')
    yield 'docket_index', _batch(19152, 5590, 18, 48, 24, (2, 3, 3, 4, 5), 1890, 'index')
    yield 'docket_exchange', _batch(36322, 5980, 21, 53, 21, (2, 3, 4, 4, 5, 6), 1520, 'exchange')


def practice():
    return _batch(50881, 73, 3, 9, 6, (2, 2, 3, 4), 1860, 'escrow')
