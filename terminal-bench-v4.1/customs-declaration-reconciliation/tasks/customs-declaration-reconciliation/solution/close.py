"""South Quay: reconstruct each filing, retaining only issued claims and the treasury ledger."""

import json
import sys
from collections import Counter, defaultdict
from functools import cache


LABELS = "KR-"


def nearest(x, d):
    q, r = divmod(x, d)
    return q + (2 * r > d or (2 * r == d and q % 2))


def split(amount, weights, facts):
    total = sum(weights.values())
    if not total:
        weights = dict.fromkeys(weights, 1)
        total = len(weights)
    parts = {i: divmod(amount * w, total) for i, w in weights.items()}
    order = sorted(parts, key=lambda i: (-parts[i][1], facts[i][0], i))
    left = amount - sum(q for q, r in parts.values())
    return {i: parts[i][0] + (p < left) for p, i in enumerate(order)}


def instruments(book, day):
    heads = {}
    for note in book["notices"]:
        if note["posted"] > day or note["status"] in ("draft", "rejected"):
            continue
        key = note["key"]
        if key not in heads or note["rev"] > heads[key]["rev"]:
            heads[key] = note
    by_type = defaultdict(list)
    for note in heads.values():
        if note["status"] == "accepted":
            by_type[note["type"]].append(note)
    return by_type


def select(notes, day, **scope):
    candidates = (
        x for x in notes if x["from"] <= day <= x["to"] and all(x[k] in vs for k, vs in scope.items())
    )
    return max(candidates, key=lambda x: (x["rank"], x["posted"], x["key"]), default=None)


def assess(b, day, notes):
    facts = b["facts"]
    rows, groups = {}, Counter()
    voyages = defaultdict(list)
    for i, line in b["lines"].items():
        v = i.split("/")[0]
        voyages[v].append(i)
        _, n, when, condition, _ = facts[i]
        if condition != "X":
            groups[v, line["family"], line["origin"]] += n
        override = select(notes["price"], when, line=(i,))
        p = override["value"] if override else line["price"]
        value = 0 if line["kind"] == "warranty" else n * p
        if line["kind"] in ("warranty", "exchange"):
            prev = 0
            for stop, price in line["runs"]:
                value += (min(n, stop) - prev) * price
                if stop >= n:
                    break
                prev = stop
        for r in notes["rebate"]:
            if r["line"] == i:
                value -= r["each"] * max(0, min(n, r["hi"]) - r["lo"] + 1)
        rows[i] = {"merch": max(0, value)}

    rates, grants, returns = {}, {}, {}
    for v, cargo in voyages.items():
        trip = b["sailings"][v]
        mass = {i: b["lines"][i]["mass"] * facts[i][1] for i in cargo}
        freight = split(trip["freight"], mass, facts)
        insurance = split(trip["insurance"], {i: rows[i]["merch"] for i in cargo}, facts)
        for i in cargo:
            line, row = b["lines"][i], rows[i]
            _, n, when, condition, seal = facts[i]
            fam, origin = line["family"], line["origin"]
            fx = select(notes["fx"], when, currency=(trip["currency"],))
            border = nearest((row["merch"] + freight[i] + insurance[i]) * fx["num"], fx["den"])
            base = {"X": 0, "W": nearest(3 * border, 5), "C": border}[condition]
            tariff = select(notes["tariff"], when, family=(fam,))
            band = "large" if groups[v, fam, origin] >= tariff["threshold"] else "small"
            code, rates[i] = tariff[band]
            proof = select(notes["proof"], when, family=(fam, "*"), origin=(origin,))
            grants[i] = proof["allows"] if proof else ""
            back = set()
            for x in notes["return"]:
                if (
                    x["line"] == i
                    and condition != "X"
                    and when <= x["out"] <= min(day, when + 14)
                    and (x["mode"] == "recall" or (seal and x["mode"] == "export"))
                ):
                    back.update(range(x["lo"], min(n, x["hi"]) + 1))
            returns[i] = back
            row.update(
                freight=freight[i],
                insurance=insurance[i],
                border=border,
                taxable=base,
                code=code,
                proof=proof["key"] if proof else None,
                returns=len(back),
            )
    return rows, rates, grants, returns


def offers(b, i, row, rate, grant, back, permits, previous):
    _, n, _, quality, seal = b["facts"][i]
    old, length = previous.get("permit", "-"), previous.get("strip", 0)
    for label in LABELS:
        size = cut = 0
        if label != "-":
            if label not in permits or label not in grant or quality == "X":
                continue
            if (label == "K" and not seal) or (label == "R" and quality != "C"):
                continue
            p = permits[label]
            size = min(n, b["lines"][i]["lot"], p["limit"])
            cut = p["cut"]
        common = min(length, size) if old == label else 0
        churn = max(length, size) - common
        first = nearest(row["taxable"] * size, n)
        duty = credit = 0
        for start, count, value, bp in (
            (0, size, first, max(0, rate - cut)),
            (size, n - size, row["taxable"] - first, rate),
        ):
            d = nearest(value * bp, 10000)
            duty += d
            for j in back:
                if start < j <= start + count:
                    credit += nearest(d * (j - start), count) - nearest(d * (j - 1 - start), count)
        yield (
            LABELS.index(label),
            size if label == "K" else 0,
            size if label == "R" else 0,
            duty - credit,
            churn,
            duty,
            credit,
        )


def coverage(lines, cards):
    rights = {i: [0, 0] for i, line in lines.items() if line.get("bonded")}
    for bit, card in enumerate(cards):
        for i, labels in card["covers"].items():
            for label in labels:
                rights[i][LABELS.index(label)] |= 1 << bit
    return rights


def messages(ids, initial, masks, places, best, edges):
    # Several optimal claims and several remaining balances can emit one advice prefix.
    # Keep their multiplicities (not just reachability), and the best continuation
    # *per underlying state*. Reduced lexicographic costs use the separate filing order.
    @cache
    def choices(j, state):
        k, r, occupied = state
        target = best(j, *state)[:2]
        offers = []
        for (label, a, b, net, moves, _, _), nxt in edges(j, occupied):
            if a > k or b > r:
                continue
            tail = k - a, r - b, nxt
            due, changes = best(j + 1, *tail)[:2]
            if (net + due, moves + changes) == target:
                offers.append((label, tail))
        return offers

    @cache
    def walk(j, profile):
        if j == len(ids):
            n = sum(amount for state, amount in profile)
            return (1, int(n == 1), n, 1, n * (n - 1) // 2), dict.fromkeys((s for s, _ in profile), 0)
        key = ids[j]
        grouped = defaultdict(Counter)
        routes = defaultdict(list)
        for state, count in profile:
            for label, nxt in choices(j, state):
                ch = masks[key][label]
                grouped[ch][nxt] += count
                routes[ch].append((state, label, nxt))
        distinct = single = largest = leaders = pairs = 0
        winners = {}
        for char, counts in grouped.items():
            (d, s, big, c, p), tails = walk(j + 1, frozenset(counts.items()))
            distinct += d
            single += s
            pairs += p
            if big < largest:
                continue
            if big > largest:
                largest, leaders = big, 0
                winners.clear()
            leaders += c
            for state, label, nxt in routes[char]:
                if nxt in tails:
                    rank = label * places[key] + tails[nxt]
                    if state not in winners or winners[state] > rank:
                        winners[state] = rank
        return (distinct, single, largest, leaders, pairs), winners

    stats, words = walk(0, frozenset(((initial, 1),)))
    choices.cache_clear()
    walk.cache_clear()
    return list(stats), words[initial]


def optimize(order, options, capacity, rows, prior, rights, masks):
    # Process the short bond spans in register order, but rank the resulting declaration
    # in settlement order. Each deterministic state represents ALL possible card bookings
    # for the same choice vector. Counting individual bookings would overstate ways.
    places = {i: 3**j for j, i in enumerate(reversed(order))}
    by_id = dict(zip(order, options))
    ids = sorted(order)
    live = [0] * (len(ids) + 1)
    for j in reversed(range(len(ids))):
        a, b = rights.get(ids[j], (0, 0))
        live[j] = live[j + 1] | a | b

    @cache
    def edges(j, bookings):
        i = ids[j]
        ans = []
        for choice in by_id[i]:
            tag = choice[0]
            occupied = set()
            for used in bookings:
                if i not in rights or tag == 2:
                    occupied.add(used & live[j + 1])
                    continue
                available = rights[i][tag] & ~used
                while available:
                    one = available & -available
                    occupied.add((used | one) & live[j + 1])
                    available -= one
            if occupied:
                # A strict superset can never enable an extra continuation.
                states = frozenset(s for s in occupied if not any(t != s and (t & s) == t for t in occupied))
                ans.append((choice, states))
        return ans

    @cache
    def best(j, k, r, bookings):
        if j == len(ids):
            return 0, 0, 1, 0
        cost = None
        for (label, a, b, net, moves, _, _), nxt in edges(j, bookings):
            if a <= k and b <= r:
                tail, changed, count, after = best(j + 1, k - a, r - b, nxt)
                pair = net + tail, moves + changed
                rank = places[ids[j]] * label + after
                if cost is None or pair < cost:
                    cost, ways, word = pair, count, rank
                elif pair == cost:
                    ways += count
                    word = min(word, rank)
        return *cost, ways, word

    initial = (*capacity, frozenset({0}))
    optimum, churn, count, word = best(0, *initial)
    if count == 1 or all(len(set(s)) == 3 for s in masks.values()):
        advice = [count, count, 1, count, 0]
    else:
        advice, word = messages(ids, initial, masks, places, best, edges)
    prefixes = {initial: 0}
    used = [0, 0]
    for j, i in enumerate(ids):
        margins, following = [None] * 3, {}
        for (x, y, bookings), before in prefixes.items():
            for (idx, a, b, net, *_), nxt in edges(j, bookings):
                if a > x or b > y:
                    continue
                state = x - a, y - b, nxt
                spent = before + net
                if state not in following or following[state] > spent:
                    following[state] = spent
                delta = spent + best(j + 1, *state)[0] - optimum
                if margins[idx] is None or margins[idx] > delta:
                    margins[idx] = delta
        prefixes = following
        label = word // places[i] % 3
        _, a, b, net, _, duty, refund = next(o for o in by_id[i] if o[0] == label)
        rows[i].update(
            permit=LABELS[label],
            strip=a + b,
            net=net,
            duty=duty,
            refund=refund,
            exposure=margins,
            change=net - prior.get(i, {}).get("net", 0),
        )
        used[0] += a
        used[1] += b
    best.cache_clear()
    edges.cache_clear()
    return dict(used=used, churn=churn, ways=count, advice=advice)


def close(b):
    f = b["facts"]
    order = sorted(f, key=lambda i: (f[i][2], i.split("/")[0], f[i][0], i))
    cash = Counter()
    for date, amount in b["cash"]:
        cash[date] += amount
    prior, debits, filings = {}, [], []
    masks = {i: line.get("print", LABELS) for i, line in b["lines"].items()}
    last = deposit = late = 0
    for day in b["filings"]:
        notes = instruments(b, day)
        rows, rates, grants, returns = assess(b, day, notes)
        permits = {p["name"]: p for p in notes["permit"]}
        capacity = tuple(permits.get(p, {}).get("cap", 0) for p in "KR")
        options = [
            list(offers(b, i, rows[i], rates[i], grants[i], returns[i], permits, prior.get(i, {})))
            for i in order
        ]
        award = optimize(order, options, capacity, rows, prior, coverage(b["lines"], notes["bond"]), masks)
        for date in range(last + 1, day + 1):
            deposit += cash[date]
            if date == day:
                for i in order:
                    delta = rows[i]["change"]
                    if delta < 0:
                        credit = -delta
                        for lot in reversed(debits):
                            if lot[0] == i:
                                pay = min(credit, lot[2])
                                lot[2] -= pay
                                credit -= pay
                                if not credit:
                                    break
                        deposit += credit
                debits.extend([i, day, rows[i]["change"]] for i in order if rows[i]["change"] > 0)
            for lot in debits:
                if not deposit:
                    break
                pay = min(deposit, lot[2])
                deposit -= pay
                lot[2] -= pay
            debits = [lot for lot in debits if lot[2]]
            late += nearest(7 * sum(amount for _, raised, amount in debits if date - raised >= 3), 10000)
        totals = [
            sum(r[k] for r in rows.values()) for k in ("border", "taxable", "duty", "refund", "net", "change")
        ]
        filings.append(
            dict(
                day=day,
                rows=rows,
                **award,
                totals=totals,
                open=[debt[:] for debt in debits],
                deposit=deposit,
                late=late,
            )
        )
        prior, last = rows, day
    return {"filings": filings}


if __name__ == "__main__":
    json.dump(close(json.load(sys.stdin)), sys.stdout, separators=(",", ":"))
