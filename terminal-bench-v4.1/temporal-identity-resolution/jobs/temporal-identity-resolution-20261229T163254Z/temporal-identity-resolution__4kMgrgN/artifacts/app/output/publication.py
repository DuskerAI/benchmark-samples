"""Determinize the two cost computations directly on the office tree.

Each subtree word has exactly one pair of messages. A message gives its
minimum reduced cost for every boundary state. Group identical messages
before combining siblings, retaining an arithmetic circuit of disjoint sums
and Cartesian products for the subsequent marginal and ticket queries.
"""
from collections import defaultdict


class Circuit:
    def __init__(self):
        self.ops = [(), ()]
        self.val = [0, 1]
        self.scope = [0, 0]
        self.labels = {}
        self.cache = {}

    def gate(self, op, value, scope):
        i = len(self.ops)
        self.ops.append(op)
        self.val.append(value)
        self.scope.append(scope)
        return i

    def label(self, mask, bits):
        if not mask:
            return 1
        i = self.gate((), 1, mask)
        self.labels[i] = bits
        return i

    def plus(self, nodes):
        if not nodes:
            return 0
        if len(nodes) == 1:
            return nodes[0]
        op = tuple(nodes)
        u = self.cache.get(op)
        if u is None:
            u = self.cache[op] = self.gate(op, sum(map(self.val.__getitem__, nodes)),
                                           self.scope[nodes[0]])
        return u

    def times(self, a, b):
        if a <= 1 or b <= 1:
            return a*b
        op = (-a, b)
        u = self.cache.get(op)
        if u is None:
            u = self.cache[op] = self.gate(op, self.val[a]*self.val[b],
                                           self.scope[a] | self.scope[b])
        return u

    def extract(self, root, n, index):
        ops, val, scope, labels = self.ops, self.val, self.scope, self.labels
        count = val[root]
        ones = [0]*n
        reach = [0]*(root+1)
        reach[root] = 1
        for i in range(root, 1, -1):
            v = reach[i]
            if not v:
                continue
            args = ops[i]
            if not args:
                left = labels[i]
                while left:
                    ones[(left & -left).bit_length()-1] += v
                    left &= left-1
            elif args[0] < 0:
                a, b = -args[0], args[1]
                reach[a] += v*val[b]
                reach[b] += v*val[a]
            else:
                for a in args:
                    reach[a] += v
        if index >= count:
            return ones, None
        word = 0
        for j in range(n):
            bit = 1 << j
            if not ones[j]:
                continue
            if ones[j] == count:
                word |= bit
                continue
            old = {}
            def trial(i):
                if not val[i] or not scope[i] & bit or i in old:
                    return val[i]
                old[i] = val[i]
                args = ops[i]
                if not args:
                    z = int(not labels[i] & bit)
                elif args[0] < 0:
                    a = trial(-args[0])
                    z = a*trial(args[1]) if a else 0
                else:
                    z = sum(map(trial, args))
                val[i] = z
                return z
            zeros = trial(root)
            if index >= zeros:
                index -= zeros
                word |= bit
                # Every term of a gate with this variable in its scope
                # contains exactly one label assigning the variable.
                for u, v in old.items():
                    val[u] = v-val[u]
        return ones, word


def transition(s, i, label):
    # Costs seven or above can never be used. The largest slack is six.
    dead = bytes([7])*len(s.moves[i])
    relevant = sorted({a for p in s.avail[i] for a, v in s.moves[i][p]
                       if s.labels[i][a] == label})
    idx = {a:j for j,a in enumerate(relevant)}
    rules = [(p, budget, [(idx[a], v) for a,v in s.moves[i][p] if a in idx])
             for p, budget in s.avail[i].items()]
    caps = [-1]*len(relevant)
    for p,budget,options in rules:
        for a, v in options:
            caps[a] = max(caps[a], budget-v)
    # Add projected messages in parallel byte lanes. The high bit
    # in each lane is a guard for independent comparisons.
    k, width = len(caps), len(dead)
    unit = ((1 << (8*k))-1)//255
    guard = unit << 7
    sentinel = unit*7
    offset = guard - int.from_bytes(bytes(t+1 for t in caps),'little')
    outunit = ((1 << (8*width))-1)//255
    outguard = outunit << 7
    outinf = outunit*7
    budgets = bytearray(width)
    cols = [bytearray(dead) for _ in caps]
    for p,budget,options in rules:
        budgets[p] = budget+1
        for j, v in options:
            cols[j][p] = v
    cols = [int.from_bytes(x,'little') for x in cols]
    outoffset = outguard - int.from_bytes(budgets,'little')
    memo = {sentinel:dead}
    def combine(total):
        over = (total+offset) & guard
        x = total ^ ((total ^ sentinel) & (over-(over>>7)))
        known = memo.get(x)
        if known is not None:
            return known
        val = x
        m = outinf
        for v in cols:
            c = val & 255
            val >>= 8
            if c < 7:
                row = v + c*outunit
                less = (m+outguard-row) & outguard
                m ^= (m ^ row) & (less-(less>>7))
        over = (m+outoffset) & outguard
        m ^= (m ^ outinf) & (over-(over>>7))
        result = m.to_bytes(width,'little')
        memo[x] = result
        return result
    return relevant, dead, caps, combine


def overlap(a, b):
    """Decide whether two releases intersect before determinizing jointly.
    Bit (x*stride+y) represents a pair of attainable subtree excesses.
    """
    d = a.d
    stride = b.slack*2+1
    keep = sum(((2 << b.slack)-1) << (j*stride) for j in range(a.slack+1))
    tables = []
    for i, children in enumerate(d.children):
        scores = [[0]*len(b.states[i]) for _ in a.states[i]]
        for x,left_label in enumerate(a.labels[i]):
            for y,right_label in enumerate(b.labels[i]):
                if left_label != right_label:
                    continue
                z = 1
                for c in children:
                    q = tables[c][x][y]
                    if not q:
                        z = 0
                        break
                    if z == 1:
                        z = q
                    elif q != 1:
                        t = 0
                        while q:
                            t |= z << ((q & -q).bit_length()-1)
                            q &= q-1
                        z = t & keep
                scores[x][y] = z
        if not any(map(any,scores)):
            return False
        out = [[0]*len(b.moves[i]) for _ in a.moves[i]]
        for p in a.avail[i]:
            for q in b.avail[i]:
                z = 0
                for x, v in a.moves[i][p]:
                    row = scores[x]
                    m = v*stride
                    for y, u in b.moves[i][q]:
                        if row[y]:
                            z |= row[y] << (m+u)
                    if z & 1:
                        z = 1
                        break
                out[p][q] = z & keep
        if not any(map(any,out)):
            return False
        tables.append(out)
    return bool(tables[-1][0][0])


def tabulate(left, right, select, index):
    if not overlap(left,right):
        l, lo, lc = compute(left, left, 'keep' if select=='loss' else 'loss', index)
        r, ro, rc = compute(right, right, 'keep' if select=='gain' else 'gain', index)
        spectrum = [[-1, b, n] for a,b,n in r]+[[a, -1, n] for a,b,n in l]
        if select=='gain':
            return spectrum, ro, rc
        return spectrum, lo, lc
    return compute(left,right,select,index)


def compute(left, right, select, index):
    d = left.d
    graph = Circuit()
    tables = []
    for i, children in enumerate(d.children):
        graph.cache.clear()
        result = defaultdict(list)
        mask = sum(1 << q for q in d.questions[i])
        for label in set(left.labels[i]) | set(right.labels[i]):
            aa, dead_l, caps_l, lfun = transition(left, i, label)
            if right is left:
                bb, dead_r, caps_r, rfun = [], dead_l, [], None
            else:
                bb, dead_r, caps_r, rfun = transition(right, i, label)
            caps = caps_l+caps_r
            if not caps:
                continue
            def project(c):
                if c is None:
                    return [(bytes(len(aa)),bytes(len(bb)),1)]
                dest = defaultdict(list)
                for (x,y), gate in tables[c].items():
                    a = bytes(x[j] for j in aa)
                    b = bytes(y[j] for j in bb) if bb else b'' 
                    if any(v <= t for v,t in zip(a+b,caps)):
                        dest[a,b].append(gate)
                return [(a,b,graph.plus(nodes)) for (a,b),nodes in dest.items()]
            lhs = project(children[0] if children else None)
            rhs = project(children[1] if len(children)>1 else None)
            if not lhs or not rhs:
                continue
            if len(lhs) > len(rhs):
                lhs,rhs = rhs,lhs
            # For each state, bit sets mark affordable partners in the
            # other child. Ignore pairs that fail on both sides.
            valid = (1 << len(rhs))-1
            masks = []
            if len(lhs)*len(rhs)>250:
                masks = [[0]*8 for _ in caps]
                for j, (a,b,_) in enumerate(rhs):
                    for k,cost in enumerate(a+b):
                        masks[k][cost] |= 1 << j
                for row in masks:
                    for k in range(1,7):
                        row[k] |= row[k-1]
            rhs = [(int.from_bytes(a,'little'),int.from_bytes(b,'little'),u) for a,b,u in rhs]
            by_pair = defaultdict(list)
            for x,y,g in lhs:
                todo = valid
                if masks:
                    todo = 0
                    for k,cost in enumerate(x+y):
                        if cost <= caps[k]:
                            todo |= masks[k][caps[k]-cost]
                sums = defaultdict(list)
                ix, iy = int.from_bytes(x,'little'), int.from_bytes(y,'little')
                while todo:
                    j = (todo & -todo).bit_length()-1
                    todo &= todo-1
                    a,b,t = rhs[j]
                    l = lfun(ix+a)
                    r = l if rfun is None else rfun(iy+b)
                    if l != dead_l or r != dead_r:
                        sums[l,r].append(t)
                for pair, nodes in sums.items():
                    by_pair[pair].append(graph.times(g, graph.plus(nodes)))
            tag = graph.label(mask, label)
            for pair, parts in by_pair.items():
                result[pair].append(graph.times(graph.plus(parts), tag))
        tables.append({k:graph.plus(v) for k,v in result.items()})
        for c in children:
            tables[c] = None
    spectrum, nodes = [], []
    for (x,y),u in tables[-1].items():
        a = x[0] if x[0] < 7 else -1
        b = y[0] if y[0] < 7 else -1
        spectrum.append([a,b,graph.val[u]])
        if ('gain' if a < 0 else 'loss' if b < 0 else 'keep') == select:
            nodes.append(u)
    root = graph.plus(nodes)
    graph.cache.clear()
    ones, code = graph.extract(root, len(d.public), index)
    return sorted(spectrum), ones, code
