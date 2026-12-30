"""South Quay valuation circular 41 and adjustment account."""
import json
import sys
from collections import Counter, defaultdict

LABELS = 'KR-'
TOTALS = ('border', 'taxable', 'duty', 'refund', 'net', 'change')
# Each unit can change at most once per filing. This packs an ordered pair
# (net, churn) into one integer without any carry between its fields.
BASE = 10000


def rounded(n, d):
    q, r = divmod(n, d)
    return q + (2 * r > d or (2 * r == d and q % 2 == 1))


def as_of(deliveries, day):
    current = {}
    for item in deliveries:
        if item['posted'] > day or item['status'] in ('draft', 'rejected'):
            continue
        key = item['key']
        if key not in current or item['rev'] > current[key]['rev']:
            current[key] = item
    by_type = defaultdict(list)
    for item in current.values():
        if item['status'] == 'accepted':
            by_type[item['type']].append(item)
    return by_type


def winner(instruments, day, **scope):
    return max((v for v in instruments
                if v['from'] <= day <= v['to']
                and all(v[k] in allowed for k, allowed in scope.items())),
               key=lambda v: (v['rank'], v['posted'], v['key']), default=None)


def apportion(amount, weights, facts):
    total = sum(weights.values())
    if not total:
        weights = dict.fromkeys(weights, 1)
        total = len(weights)
    shares = {}
    order = []
    for k, w in weights.items():
        shares[k], r = divmod(amount * w, total)
        order.append((-r, facts[k][0], k))
    for _, _, k in sorted(order)[:amount - sum(shares.values())]:
        shares[k] += 1
    return shares


def merchandise(k, line, units, day, notices):
    change = winner(notices['price'], day, line=(k,))
    price = change['value'] if change else line['price']
    value = 0 if line['kind'] == 'warranty' else price * units
    if line['kind'] in ('warranty', 'exchange'):
        first = 1
        for last, original in line['runs']:
            value += (min(last, units) - first + 1) * original
            if last >= units:
                break
            first = last + 1
    for discount in notices['rebate']:
        if discount['line'] == k:
            count = max(0, min(units, discount['hi']) - discount['lo'] + 1)
            value -= count * discount['each']
    return max(0, value)


def returned_units(k, fact, day, returns):
    _, n, landed, condition, seal = fact
    credited = set()
    if condition != 'X':
        for v in returns:
            if (v['line'] == k and landed <= v['out'] <= min(day, landed + 14)
                    and (v['mode'] == 'recall' or (seal and v['mode'] == 'export'))):
                credited.update(range(v['lo'], min(v['hi'], n) + 1))
    return credited


def assess(n, taxable, rate, strip, cut, returns):
    part = rounded(taxable * strip, n)
    a = rounded(part * max(0, rate - cut), 10000)
    b = rounded((taxable - part) * rate, 10000)
    refund = 0
    for j in returns:
        if j <= strip:
            m, d = strip, a
        else:
            m, d = n - strip, b
            j -= strip
        refund += rounded(d * j, m) - rounded(d * (j - 1), m)
    return a + b, refund


def valuation(book, day, notices, previous):
    facts = book['facts']
    lines = book['lines']
    rows = {}
    groups = Counter()
    shipments = defaultdict(list)
    for k, line in lines.items():
        voyage = k.split('/')[0]
        shipments[voyage].append(k)
        _, n, landed, condition, seal = facts[k]
        if condition != 'X':
            groups[voyage, line['family'], line['origin']] += n
        rows[k] = {'merch': merchandise(k, line, n, landed, notices)}

    for voyage, keys in shipments.items():
        ship = book['sailings'][voyage]
        freight = apportion(ship['freight'],
                            {k: facts[k][1] * lines[k]['mass'] for k in keys}, facts)
        insurance = apportion(ship['insurance'], {k: rows[k]['merch'] for k in keys}, facts)
        for k in keys:
            _, _, landed, condition, _ = facts[k]
            rate = winner(notices['fx'], landed, currency=(ship['currency'],))
            value = rows[k]['merch'] + freight[k] + insurance[k]
            border = rounded(value * rate['num'], rate['den'])
            taxable = (0 if condition == 'X' else rounded(3 * border, 5)
                       if condition == 'W' else border)
            rows[k].update(freight=freight[k], insurance=insurance[k],
                           border=border, taxable=taxable)

    permits = {v['name']: v for v in notices['permit']}
    caps = [permits[p]['cap'] if p in permits else 0 for p in 'KR']
    options = {}
    for k, line in lines.items():
        voyage = k.split('/')[0]
        _, n, landed, condition, seal = facts[k]
        family, origin = line['family'], line['origin']
        tariff = winner(notices['tariff'], landed, family=(family,))
        large = groups[voyage, family, origin] >= tariff['threshold']
        code, rate = tariff['large' if large else 'small']
        proof = winner(notices['proof'], landed, origin=(origin,), family=(family, '*'))
        returns = returned_units(k, facts[k], day, notices['return'])
        rows[k].update(code=code, proof=proof and proof['key'], returns=len(returns))
        prior = previous.get(k)
        old_label = prior['permit'] if prior else '-'
        old_size = prior['strip'] if prior else 0
        choices = {}
        for c, label in enumerate(LABELS):
            strip = cut = 0
            if label != '-':
                if (label not in permits or not proof or label not in proof['allows']
                        or condition == 'X' or (c == 0 and not seal)
                        or (c == 1 and condition != 'C')):
                    continue
                permit = permits[label]
                strip = min(n, line['lot'], permit['limit'])
                if strip > caps[c]:
                    continue
                cut = permit['cut']
            duty, refund = assess(n, rows[k]['taxable'], rate, strip, cut, returns)
            churn = (abs(strip - old_size) if label == old_label else max(strip, old_size))
            choices[c] = (strip, duty, refund, BASE * (duty - refund) + churn)
        options[k] = choices
    return rows, options, caps


def register(lines, options, cards):
    """Group independent guarantee components without widening a cut.

    Cards supporting no available choice at a line need no edge there.
    Sorting disconnected components puts the more revealing messages first.
    Inside a component, keep register order or its reverse.
    """
    parent = {k: k for k in lines}
    supports = {}
    for k in lines:
        supports[k] = [[], []]

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for j, card in enumerate(cards):
        first = None
        for k, labels in card['covers'].items():
            for c in (0, 1):
                if c in options[k] and LABELS[c] in labels:
                    supports[k][c].append(1 << j)
                    if first is None:
                        first = k
                    else:
                        parent[root(k)] = root(first)
    components = defaultdict(list)
    for k in sorted(lines):
        components[root(k)].append(k)

    def signature(k):
        printout = lines[k].get('print', LABELS)
        available = [c for c in options[k]
                     if c == 2 or not lines[k].get('bonded') or supports[k][c]]
        symbols = [printout[c] for c in available]
        distinct = len(set(symbols))
        shape = tuple(symbols.index(x) for x in symbols)
        sizes = tuple(options[k][c][0] for c in available)
        return (len(symbols) - distinct, -distinct, shape, sizes)

    parts = []
    for keys in components.values():
        sig = list(map(signature, keys))
        if sig[::-1] < sig:
            keys.reverse()
            sig.reverse()
        parts.append((sig, keys))
    order = [k for sig, keys in sorted(parts) for k in keys]
    return order, supports


def guarantee_graph(order, lines, options, supports):
    """Determinize the card assignments, then merge equal suffix languages.

    Each state is the family of possible masks of spent cards still relevant
    to later beneficiaries. Subsets dominate supersets. Thus any permit
    vector has exactly one path even when its matching is far from unique.
    """
    future = [0] * (len(order) + 1)
    for i in reversed(range(len(order))):
        ks, rs = supports[order[i]]
        future[i] = future[i+1] | sum(ks) | sum(rs)
    states = [(0,)]
    layers = []
    for i, k in enumerate(order):
        keep = future[i+1]
        next_states = {}
        layer = []
        for masks in states:
            edges = [-1] * 3
            for c in options[k]:
                if c == 2 or not lines[k].get('bonded'):
                    targets = {m & keep for m in masks}
                else:
                    targets = {(m | b) & keep for b in supports[k][c]
                               for m in masks if not m & b}
                if targets:
                    reduced = tuple(m for m in sorted(targets)
                                    if not any((m & t) == t and m != t for t in targets))
                    edges[c] = next_states.setdefault(reduced, len(next_states))
            layer.append(edges)
        layers.append(layer)
        states = list(next_states)

    mapping = [0] * len(states)
    for i in reversed(range(len(order))):
        unique = {}
        mapping = [unique.setdefault(tuple(mapping[j] if j >= 0 else -1 for j in edges),
                                     len(unique)) for edges in layers[i]]
        layers[i] = list(unique)
    return layers


def optimal_graph(order, caps, options, cards, rows):
    """Find the two-priority optimum, exposures, and all tied declarations.

    The product graph tracks the guarantee state and both capacities used.
    Compute prefix and suffix distances once. The best cost with a specified
    choice is the minimum distance through any matching edge at that level.
    """
    inf = 10**40
    cap_k, cap_r = caps
    # Pack the two counters in an integer, six bits per permit.
    steps = []
    prefixes = [[{0: 0}]]
    for i, k in enumerate(order):
        layer = []
        count = len(cards[i+1]) if i+1 < len(order) else 1
        after = [{} for _ in range(count)]
        for state, transitions in enumerate(cards[i]):
            start = prefixes[-1][state]
            arcs = []
            for c, target in enumerate(transitions):
                if target == -1:
                    continue
                size, _, _, cost = options[k][c]
                if c == 0:
                    offset, limit, mask = size << 6, (cap_k - size) << 6, 63 << 6
                else:
                    offset, limit, mask = size, cap_r - size, 63
                arcs.append((c, target, offset, limit, mask, cost))
                dst = after[target]
                for stock, value in start.items():
                    if stock & mask <= limit:
                        new = stock + offset
                        score = value + cost
                        if score < dst.get(new, inf):
                            dst[new] = score
            layer.append(arcs)
        prefixes.append(after)
        steps.append(layer)

    optimum = min(prefixes[-1][0].values())
    suffix = [{stock: (0, 0) for stock in prefixes.pop()[0]}]
    graph = [None] * len(order)
    for i in reversed(range(len(order))):
        before = prefixes.pop()
        forced = [inf] * 3
        nodes = {}
        prev = []
        for start, arcs in zip(before, steps[i]):
            back = {}
            for stock, value in start.items():
                best = inf
                tied = None
                for c, target, offset, limit, mask, cost in arcs:
                    if stock & mask > limit:
                        continue
                    tail, node = suffix[target][stock + offset]
                    remaining = cost + tail
                    total = value + remaining
                    if total < forced[c]:
                        forced[c] = total
                    if remaining < best:
                        best = remaining
                    if total == optimum:
                        if tied is None:
                            tied = [-1, -1, -1]
                        tied[c] = node
                node = -1 if tied is None else nodes.setdefault(tuple(tied), len(nodes))
                back[stock] = (best, node)
            prev.append(back)
        suffix = prev
        graph[i] = list(nodes)
        rows[order[i]]['exposure'] = [
            None if score == inf else score // BASE - optimum // BASE for score in forced
        ]
    return optimum, graph


def extend(layer, edges, shift):
    """Append one printed symbol, grouping messages with identical path counts.

    Keys are sparse vectors of counts indexed by nodes at the current cut.
    Values give the number of different partial messages with that vector
    and the least choice word at each of its nodes.
    """
    result = {}
    for weights, (count, words) in layer.items():
        branches = [{}, {}, {}]
        for (node, weight), word in zip(weights, words):
            for symbol, target, choice in edges[node]:
                branch = branches[symbol]
                candidate = word | (choice << shift)
                if target in branch:
                    w, b = branch[target]
                    branch[target] = (w + weight, min(b, candidate))
                else:
                    branch[target] = (weight, candidate)
        for branch in branches:
            if not branch:
                continue
            items = sorted(branch.items())
            key = tuple((j, w) for j, (w, _) in items)
            lex = [b for j, (_, b) in items]
            if key in result:
                prior, other = result[key]
                count_here = prior + count
                lex = list(map(min, lex, other))
            else:
                count_here = count
            result[key] = count_here, lex
    return result


def intersections(left, right):
    """For each prefix, emit dot products with compatible suffixes."""
    columns = defaultdict(list)
    max_weight = 0
    for col, weights in enumerate(right):
        for node, weight in weights:
            columns[node].append((col, weight))
            max_weight = max(max_weight, weight)
    terms = sum(len(columns[j]) for vector in left for j, _ in vector)
    width = len(right)
    if terms <= max(200000, width * len(left)) or width * len(columns) > 30000000:
        for vector in left:
            row = {}
            for j, a in vector:
                for col, b in columns[j]:
                    row[col] = row.get(col, 0) + a * b
            yield row.items()
        return

    # For a dense join, pack columns into digits of a large integer. A digit
    # fits the largest possible dot product, so there are no carries.
    bound = max_weight * max(sum(w for _, w in vec) for vec in left)
    size = next(n for n in (1, 2, 4, 8, 16) if bound < 1 << (8*n))
    packed = {}
    for j, values in columns.items():
        block = bytearray(size * width)
        for col, b in values:
            block[size*col:size*(col+1)] = b.to_bytes(size, 'little')
        packed[j] = int.from_bytes(block, 'little')
    for vector in left:
        number = sum(a * packed[j] for j, a in vector)
        block = number.to_bytes(size * width, 'little')
        if size <= 8 and sys.byteorder == 'little':
            row = memoryview(block).cast({1: 'B', 2: 'H', 4: 'I', 8: 'Q'}[size])
        else:
            row = (int.from_bytes(block[j:j+size], 'little')
                   for j in range(0, len(block), size))
        yield enumerate(row)


def wide_join(left, right):
    """Blockwise join for many densely overlapping advice classes.

    Integer bounds are tested before using the matrix product. All factors,
    products and partial sums must fit in the exact integer range of binary64.
    Larger cases fall through to the arbitrary-precision join. For moments
    split each size into digits small enough for unsigned integer dot products.
    """
    if len(left) < len(right):
        left, right = right, left
    n = len(right)
    counts = [count for count, lex in right.values()]
    safe_bits = (64 - sum(counts).bit_length()) // 2
    if safe_bits < 11:
        return None
    width = 1 + max(j for side in (left, right) for v in side for j, _ in v)
    if n * width > 24000000:
        return None
    peak = max(w for v in right for j, w in v)
    bound = peak * max(sum(w for j, w in v) for v in left)
    if bound >= 2**53:
        return None

    import numpy as np
    matrix = np.zeros((width, n), dtype=np.float64)
    for col, weights in enumerate(right):
        for j, a in weights:
            matrix[j, col] = a
    multiplicities = np.array(counts, dtype=np.uint64)
    block = min(256, max(1, 1500000 // n))
    ordered = sorted(left, key=lambda v: v[len(v)//2][0])
    right_keys = list(right)
    right_words = list(right.values())
    ways = messages = singles = biggest = winners = squares = 0
    best = None
    for start in range(0, len(ordered), block):
        batch = ordered[start:start + block]
        relevant = {j for v in batch for j, w in v}
        indices = {j: k for k, j in enumerate(sorted(relevant))}
        x = np.zeros((len(batch), len(indices)), dtype=np.float64)
        for ix, v in enumerate(batch):
            for j, a in v:
                x[ix, indices[j]] = a
        sizes = (x @ matrix[list(indices)]).astype(np.uint64)
        nonzero = ((sizes != 0) @ multiplicities).tolist()
        unique = ((sizes == 1) @ multiplicities).tolist()
        high = int(sizes.max())
        # Exact first and second moments per row, accumulating digits in Python.
        mask = (1 << safe_bits) - 1
        digits = []
        sums = [0] * len(batch)
        sq = [0] * len(batch)
        for pos in range(0, high.bit_length(), safe_bits):
            part = (sizes >> pos) & mask
            weighted = part * multiplicities
            for i, p in enumerate(weighted.sum(axis=1).tolist()):
                sums[i] += p << pos
            for offset, other in digits + [(pos, part)]:
                vals = np.einsum('ij,ij->i', weighted, other)
                shift = pos + offset + (pos != offset)
                for i, p in enumerate(vals.tolist()):
                    sq[i] += p << shift
            digits.append((pos, part))
        for i, v in enumerate(batch):
            mult = left[v][0]
            ways += mult * sums[i]
            messages += mult * nonzero[i]
            singles += mult * unique[i]
            squares += mult * sq[i]
        if high < biggest:
            continue
        if high > biggest:
            biggest, winners, best = high, 0, None
        for ix, col in zip(*np.where(sizes == high)):
            v = batch[ix]
            mult, lex = left[v]
            ct, codes = right_words[col]
            winners += ct * mult
            after = {j: code for (j, w), code in zip(right_keys[col], codes)}
            for (j, w), word in zip(v, lex):
                if j in after:
                    candidate = word | after[j]
                    if best is None or candidate < best:
                        best = candidate
    return ways, messages, singles, biggest, winners, squares, best


def combine(left, right):
    if len(left) * len(right) > 2000000 and min(map(len, (left, right))) > 100:
        result = wide_join(left, right)
        if result is not None:
            return result
    if len(left) > len(right):
        left, right = right, left
    right_words = list(right.values())
    right_keys = list(right)
    ways = messages = singles = biggest = winners = squares = 0
    best = None
    for (weights, (count, lex)), products in zip(left.items(), intersections(left, right)):
        top = 0
        top_cols = []
        for col, size in products:
            if not size:
                continue
            multiplicity = count * right_words[col][0]
            ways += multiplicity * size
            messages += multiplicity
            if size == 1:
                singles += multiplicity
            squares += multiplicity * size * size
            if size > top:
                top = size
                top_cols = [col]
            elif size == top:
                top_cols.append(col)
        if not top or top < biggest:
            continue
        if top > biggest:
            biggest, winners, best = top, 0, None
        prefix = {j: code for (j, _), code in zip(weights, lex)}
        for col in top_cols:
            n, codes = right_words[col]
            winners += count * n
            for (j, _), code in zip(right_keys[col], codes):
                if j in prefix:
                    candidate = prefix[j] | code
                    if best is None or candidate < best:
                        best = candidate
    return ways, messages, singles, biggest, winners, squares, best


def advice(order, lines, priority, graph):
    """Meet the partial messages in the middle of the optimal graph.

    A full message has one split into prefix and suffix. Its class size is
    the sum, over all nodes at the cut, of the number of ways to reach that
    node times the number of completions from it. The same split works for
    lexicographic selection, even though claim priority differs from the
    computation order. Two bits per line encode each declaration.
    """
    shifts = {k: 2 * i for i, k in enumerate(reversed(priority))}
    labels = []
    for k in order:
        s = lines[k].get('print', LABELS)
        labels.append(tuple(s.index(c) for c in s))

    def part(lo, hi):
        # If every choice is visible from its node, each message identifies
        # exactly one path. If the entire part has fixed print, all paths
        # send the same message. Both cases need just a path count.
        visible = fixed = True
        for i in range(lo, hi):
            emitted = set()
            for edges in graph[i]:
                tags = [labels[i][c] for c, j in enumerate(edges) if j >= 0]
                visible &= len(tags) == len(set(tags))
                emitted.update(tags)
            fixed &= len(emitted) == 1
            if not (visible or fixed):
                break
        if visible or fixed:
            tails = [(1, 0)]
            for i in range(hi - 1, lo - 1, -1):
                shift = shifts[order[i]]
                current = []
                for edges in graph[i]:
                    count = sum(tails[j][0] for j in edges if j >= 0)
                    word = min((c << shift) | tails[j][1]
                               for c, j in enumerate(edges) if j >= 0)
                    current.append((count, word))
                tails = current
            (count, word), = tails
            if visible:
                return count, count, count, 1, count, count, word
            return count, 1, int(count == 1), count, 1, count * count, word

        layers = [{((0, 1),): (1, [0])}, {((0, 1),): (1, [0])}]
        costs = [1, 1]
        while lo < hi:
            back = int(costs[0] > costs[1])
            i = hi - 1 if back else lo
            level = i + back
            n = len(graph[level]) if level < len(order) else 1
            edges = [[] for _ in range(n)]
            for node, choices in enumerate(graph[i]):
                for c, target in enumerate(choices):
                    if target >= 0:
                        a, b = (target, node) if back else (node, target)
                        edges[a].append((labels[i][c], b, c))
            layer = extend(layers[back], edges, shifts[order[i]])
            layers[back] = layer
            costs[back] = 3 * len(layer) + sum(map(len, layer))
            if back:
                hi -= 1
            else:
                lo += 1
        return combine(*layers)

    # A one-node cut makes the two parts completely independent.
    start = 0
    ways = messages = singles = biggest = winners = squares = 1
    vector = 0
    for end in range(1, len(order)+1):
        if end == len(order) or len(graph[end]) == 1:
            w, m, one, size, many, sq, word = part(start, end)
            ways *= w
            messages *= m
            singles *= one
            biggest *= size
            winners *= many
            squares *= sq
            vector |= word
            start = end
    chosen = {k: (vector >> shifts[k]) & 3 for k in order}
    return ways, [messages, singles, biggest, winners, (squares - ways) // 2], chosen


def filing(book, day, priority, previous):
    lines = book['lines']
    notices = as_of(book['notices'], day)
    rows, options, caps = valuation(book, day, notices, previous)
    order, supports = register(lines, options, notices['bond'])
    cards = guarantee_graph(order, lines, options, supports)
    optimum, graph = optimal_graph(order, caps, options, cards, rows)
    ways, stats, selected = advice(order, lines, priority, graph)
    used = [0, 0]
    for k, row in rows.items():
        c = selected[k]
        strip, duty, refund, _ = options[k][c]
        if c < 2:
            used[c] += strip
        net = duty - refund
        row.update(permit=LABELS[c], strip=strip, duty=duty, refund=refund,
                   net=net, change=net - previous.get(k, {}).get('net', 0))
    totals = [sum(row[field] for row in rows.values()) for field in TOTALS]
    return dict(day=day, rows=rows, churn=optimum % BASE, ways=ways,
                advice=stats, used=used, totals=totals)


def close(book):
    facts = book['facts']
    priority = sorted(book['lines'], key=lambda k: (facts[k][2], k.split('/')[0],
                                                    facts[k][0], k))
    receipts = Counter()
    for day, amount in book['cash']:
        receipts[day] += amount
    late = deposit = 0
    lots = []
    previous = {}
    reports = []
    days = set(book['filings'])
    for day in range(1, book['filings'][-1] + 1):
        deposit += receipts[day]
        if day in days:
            report = filing(book, day, priority, previous)
            previous = report['rows']
            for k, row in previous.items():
                credit = -row['change']
                if credit <= 0:
                    continue
                for lot in reversed(lots):
                    if lot[0] == k:
                        offset = min(lot[2], credit)
                        lot[2] -= offset
                        credit -= offset
                        if not credit:
                            break
                deposit += credit
            for k in priority:
                debit = previous[k]['change']
                if debit > 0:
                    lots.append([k, day, debit])
        for lot in lots:
            if not deposit:
                break
            paid = min(lot[2], deposit)
            deposit -= paid
            lot[2] -= paid
        lots = [lot for lot in lots if lot[2]]
        overdue = sum(amount for _, raised, amount in lots if day - raised >= 3)
        late += rounded(7 * overdue, 10000)
        if day in days:
            report.update(open=[lot.copy() for lot in lots], deposit=deposit, late=late)
            reports.append(report)
    return {'filings': reports}


if __name__ == '__main__':
    json.dump(close(json.load(sys.stdin)), sys.stdout, separators=(',', ':'))
