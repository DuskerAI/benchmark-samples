"""Inside costs and outside budgets for inclusion-minimal disputes."""
from collections import Counter, defaultdict
from functools import cache
from itertools import product


def certificates(order, bits, side, cap):
    # For every possible subset of disclosures summarize its constraints by
    # the least attainable regret conditional on the parent's assignment.
    groups, empty = {}, {}
    for node in order:
        view = node.views[side]
        masks = [0]
        for i in node.public:
            masks += [m | (1 << i) for m in masks]
        table = groups[node] = defaultdict(list)
        blank = tuple(empty[c] for c in node.children)
        empty[node] = view.project(0, bits, blank, cap)
        # A minimal set cannot have the same effect as one with a whole
        # nonempty branch deleted, or with any one local question deleted.
        # Product order visits each of those relaxations first.
        relaxed = {}
        for children in product(*(groups[c] for c in node.children)):
            profiles = {}
            if any(x == y for x, y in zip(children, blank)):
                relaxed[children] = profiles
            others = [relaxed[children[:j]+(v,)+children[j+1:]]
                      for j, v in enumerate(blank) if children[j] != v]
            for mask in masks:
                key = profiles[mask] = view.project(mask, bits, children, cap)
                if any(other[mask] == key for other in others):
                    continue
                if any(profiles[mask ^ (1 << i)] == key for i in node.public if mask & (1 << i)):
                    continue
                table[key].append((mask, children))

    @cache
    def visit(node, signature, budgets):
        # Invariant: no parent can pay this signature within its budget.
        # A constraint is essential iff some assignment fits after dropping
        # just that constraint. Pass all feasible outside contexts to children
        # together, so alternative witnesses never multiply the subset count.
        if signature == empty[node]:
            return {0: 1}, 0, 1, []
        if max(budgets) < 0:
            return {}, None, 0, None
        view = node.views[side]
        remaining = [-1] * len(view.states)
        for allowance, edges in zip(budgets, view.edges):
            for i, regret, _ in edges:
                remaining[i] = max(remaining[i], allowance - regret)
        sizes, cheapest, ways, winner = Counter(), None, 0, None
        for mask, children in groups[node][signature]:
            essential = 0
            outside = [[-1] * len(remaining) for _ in children]
            for i, limit in enumerate(remaining):
                if limit < 0:
                    continue
                wrong = (bits ^ view.labels[i]) & mask
                if wrong:
                    if wrong.bit_count() == 1 and sum(costs[i] for costs in children) <= limit:
                        essential |= wrong
                elif len(children) == 2:
                    a, b = children
                    if b[i] <= limit:
                        outside[0][i] = limit - b[i]
                    if a[i] <= limit:
                        outside[1][i] = limit - a[i]
                elif children:
                    outside[0][i] = limit
            if essential != mask:
                continue
            local = [q for i, q in node.public.items() if mask & (1 << i)]
            price = sum(q['fee'] for q in local)
            ids = [q['id'] for q in local]
            counts, number = {len(local): 1}, 1
            for child, key, allowed in zip(node.children, children, outside):
                if key == empty[child]:
                    continue
                hist, fee, count, names = visit(child, key, tuple(allowed))
                if not count:
                    break
                price += fee
                number *= count
                ids.extend(names)
                combined = Counter()
                for a, m in counts.items():
                    for b, n in hist.items():
                        combined[a+b] += m*n
                counts = combined
            else:
                sizes.update(counts)
                if cheapest is None or price < cheapest:
                    cheapest, ways, winner = price, 0, sorted(ids)
                if price == cheapest:
                    ways += number
                    winner = min(winner, sorted(ids))
        return sizes, cheapest, ways, winner

    sizes, fee, ways, ids = visit(order[-1], (cap,), (cap-1,))
    return dict(sizes=[[s, sizes[s]] for s in sorted(sizes)], fee=fee, ways=ways, ids=ids)
