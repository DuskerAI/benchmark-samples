"""A disjoint union/product circuit over public words, not private histories."""
import json
import sys
from collections import Counter
from itertools import product
from math import prod

from audit import certificates
from ledger import compile_tree, explain
from review import review


class Gate:
    def __init__(self):
        self.terms = []
        self.count = 0
        self.outside = 0

    def refresh(self):
        self.count = sum(prod(child.count for child in children) for _, children in self.terms)


def compile_words(order, caps):
    for node in order:
        node.groups = {}
        full = sum(1 << i for i in node.public)
        labels = set(node.views[0].labels + node.views[1].labels)
        # Each public string induces exactly one pair of conditional minima.
        # The two sides need not have the same state space or use the same proof.
        for signatures in product(*(c.groups for c in node.children)):
            children = tuple(c.groups[s] for c, s in zip(node.children, signatures))
            for label in labels:
                key = tuple(v.project(full, label, [s[k] for s in signatures], caps[k])
                            for k, v in enumerate(node.views))
                if all(min(a) == cap for a, cap in zip(key, caps)):
                    continue
                if key not in node.groups:
                    node.groups[key] = Gate()
                node.groups[key].terms.append((label, children))
        for group in node.groups.values():
            group.refresh()


def distribution(root, caps, select):
    bins, selected = Counter(), []
    for key, gate in root.groups.items():
        a, b = (v[0] if v[0] < cap else -1 for v, cap in zip(key, caps))
        bins[a, b] += gate.count
        kind = 'gain' if a < 0 else 'loss' if b < 0 else 'keep'
        if kind == select:
            gate.outside = 1
            selected.append(gate)
    return [[a, b, n] for (a, b), n in sorted(bins.items())], selected


def marginals(order, size):
    ones = [0] * size
    for node in reversed(order):
        for group in node.groups.values():
            if not group.outside:
                continue
            for label, children in group.terms:
                mass = group.outside * prod(child.count for child in children)
                for i in node.public:
                    if label & (1 << i):
                        ones[i] += mass
                for child in children:
                    child.outside += mass // child.count
    return ones


def unrank(order, selected, index):
    def size():
        return sum(g.count for g in selected)

    if index >= size():
        return None
    locations = {i: node for node in order for i in node.public}
    bits = 0
    for i in range(len(locations)):
        node = locations[i]
        previous = [(g, g.terms) for g in node.groups.values()]
        for bit in (0, 1):
            for g, terms in previous:
                g.terms = [(label, kids) for label, kids in terms if (label >> i) & 1 == bit]
            # Changing one answer invalidates only its ancestors' counts.
            current = node
            while current:
                for g in current.groups.values():
                    g.refresh()
                current = current.parent
            n = size()
            if index < n:
                bits |= bit << i
                break
            index -= n
    return bits


def solve(request):
    if 'desk' in request:
        if request['desk'] == 'align':
            from align import solve as decide
        elif request['desk'] == 'screen':
            from screen import solve as decide
        else:
            from docket import solve as decide
        return dict(decisions=[decide(order) for order in request['orders']])
    order = compile_tree(request)
    caps = [n + 1 for n in request['slack']]
    kind = request['select']
    optima = []
    for side in (0, 1):
        best = explain(order, side)
        optima.append([best['cost'], best['ways']])
    compile_words(order, caps)
    spectrum, selected = distribution(order[-1], caps, kind)
    ones = marginals(order, len(request['public']))
    answer = dict(optima=optima, spectrum=spectrum, ones=ones, word=None,
                  proofs=[None, None], audit=None)
    if 'migration' in request:
        from migration import migrate
        # Unranking destructively filters the circuit, so migrate first.
        answer['migration'] = migrate(order, request, caps)
    bits = unrank(order, selected, request['index'])
    if bits is not None:
        answer['word'] = ''.join(str((bits >> i) & 1) for i in range(len(ones)))
        for side, missing in enumerate(('gain', 'loss')):
            if kind == missing:
                answer['audit'] = certificates(order, bits, side, caps[side])
            else:
                answer['proofs'][side] = explain(order, side, bits)
    if 'review' in request:
        answer['review'] = review(request, order)
    if 'reserve' in request:
        from reserve import evaluate
        answer['reserve'] = evaluate(request)
    if 'hearing' in request:
        from hearing import evaluate
        answer['hearing'] = evaluate(request)
    if 'pool' in request:
        from pool import evaluate
        answer['pool'] = evaluate(request)
    return answer


if __name__ == '__main__':
    json.dump(solve(json.load(sys.stdin)), sys.stdout)
