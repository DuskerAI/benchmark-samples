"""Tree automata for districts with broad decision diagrams.

Each state is a vector of least excesses conditional on the choice outside
a subtree. Multiplying independent child counts then grouping by this vector
is deterministic on the public letters, even though the history is hidden.
"""
from collections import defaultdict


def plus(x, y, caps):
    return tuple(min(a + b, c) for a, b, c in zip(x, y, caps))


def forward(vec, arcs, caps):
    result = []
    for row, cap in zip(arcs, caps):
        best = cap
        for j, offset in row:
            value = vec[j] + offset
            if value < best:
                best = value
                if best == 0:
                    break
        result.append(best)
    return tuple(result)


def backward(vec, arcs, caps):
    result = list(caps)
    for source, row in zip(vec, arcs):
        for j, offset in row:
            v = source + offset
            if v < result[j]:
                result[j] = v
    return tuple(result)


class Step:
    def __init__(self, tables, u, sides, project, word=None):
        d = sides[0].d
        self.u = u
        self.parent = None
        self.tables = tables
        self.letters = []
        self.states = []
        self.sums = []
        self.pairs = []
        self.blocks = None
        self.arcs = None
        self.pre = [tuple(s.slack + 1 - min(s.slack + 1, x) for x in s.bounds[u]) for s in sides]
        self.post = self.pre
        if project:
            self.arcs = [s.arcs[u] for s in sides]
            self.post = [tuple(s.slack + 1 - min(s.slack + 1, x) for x in s.bounds[d.parent[u]])
                         if u else (s.slack + 1,) for s in sides]
        self.indices = {}
        self.inputs = []
        self.memo = {}
        self.cache = [{} for _ in sides]
        if not tables:
            for mask in range(1 << len(d.bits[u])):
                b = sum(1 << j for k, j in enumerate(d.bits[u]) if mask >> k & 1)
                letters = []
                for s, caps in zip(sides, self.pre):
                    if word is not None:
                        cond, value = b, word
                    else:
                        cond, value = s.localmask[u], b
                    v = tuple(c if ((x ^ value) & cond) else 0
                              for c, x in zip(caps, s.labels[u]))
                    letters.append(v)
                k = self.register(tuple(letters), None, 1, word is not None)
                self.letters.append((b, k))
                self.inputs.append(letters[0])
        else:
            a, b = tables
            a.parent = b.parent = self
            if word is None and len(a.states) * len(b.states) > 75000:
                self.bulk()
                del self.cache, self.indices
                return
            for i, x in enumerate(a.states):
                for j, y in enumerate(b.states):
                    t = self.register(x, y, a.sums[i] * b.sums[j], word is not None)
                    if t >= 0:
                        self.pairs.append((i, j, t))
        del self.cache, self.indices

    def register(self, a, b, value, rejection):
        out = []
        possible = True
        for side, x in enumerate(a):
            y = b[side] if b is not None else None
            cap = self.pre[side]
            if x == cap or y == cap:
                z = self.post[side]
            else:
                table = self.cache[side]
                key = x, y
                z = table.get(key)
                if z is None:
                    z = plus(x, y, cap) if y is not None else x
                    if self.arcs:
                        z = forward(z, self.arcs[side], self.post[side])
                    table[key] = z
            out.append(z)
            possible &= z != self.post[side]
        if not possible and not rejection:
            return -1
        key = tuple(out)
        index = self.indices.get(key)
        if index is None:
            index = self.indices[key] = len(self.states)
            self.states.append(key)
            self.sums.append(0)
        self.sums[index] += value
        return index

    def bulk(self):
        """Join the two deterministic machines through compact single-side
        transition tables. Unreleased pairs are discarded in blocks.
        """
        import numpy as np
        left, right = self.tables

        def encode(step, side):
            ids = {}
            a = [ids.setdefault(x[side], len(ids)) for x in step.states]
            return np.array(a, np.int32), np.array(list(ids), np.uint8)

        transitions = []
        for side in range(len(self.pre)):
            ai, a = encode(left, side)
            bi, b = encode(right, side)
            cap = self.pre[side]
            outcap = self.post[side]
            states = [outcap]
            codes = {bytes(outcap): 0}
            mat = np.empty((len(a), len(b)), np.int32)
            stride = max(1, 1200000 // len(b))
            for start in range(0, len(a), stride):
                temp = np.minimum(a[start:start+stride, None, :] + b,
                                  np.array(cap, np.uint8))
                if self.arcs:
                    shape = temp.shape[:2] + (len(outcap),)
                    out = np.empty(shape, np.uint8)
                    out[:] = outcap
                    for i, row in enumerate(self.arcs[side]):
                        dst = out[:, :, i]
                        for j, cost in row:
                            np.minimum(dst, temp[:, :, j] + cost, out=dst)
                else:
                    out = temp
                packed = out.view('V%d' % len(outcap)).reshape(-1)
                keys, indices = np.unique(packed, return_inverse=True)
                lab = []
                for v in keys:
                    key = bytes(v)
                    index = codes.setdefault(key, len(codes))
                    if index == len(states):
                        states.append(tuple(key))
                    lab.append(index)
                mat[start:start+stride] = np.array(lab, np.int32)[indices].reshape(out.shape[:2])
            transitions.append((ai, bi, mat, states))

        indices = []
        stride = max(1, 1200000 // len(right.states))
        mapping = {}
        for start in range(0, len(left.states), stride):
            a, b, mat, av = transitions[0]
            r = mat[a[start:start+stride, None], b]
            if len(transitions) == 2:
                c, e, mat, bv = transitions[1]
                s = mat[c[start:start+stride, None], e]
                i, j = np.nonzero((r != 0) & (s != 0))
                z = r[i, j].astype(np.int64) * len(bv) + s[i, j]
            else:
                i, j = np.nonzero(r)
                z = r[i, j]
            if not len(i):
                continue
            unique, inv = np.unique(z, return_inverse=True)
            remap = []
            for key in unique.tolist():
                idx = mapping.setdefault(key, len(mapping))
                if idx == len(self.states):
                    if len(transitions) == 2:
                        self.states.append((av[key // len(bv)], bv[key % len(bv)]))
                    else:
                        self.states.append((av[key],))
                remap.append(idx)
            indices.append([(i + start).astype(np.int32), j.astype(np.int32),
                            np.array(remap, np.int32)[inv]])
        self.blocks = indices
        self.sums = self.recount(left.sums, right.sums)

    def recount(self, x, y):
        if self.blocks is not None:
            import numpy as np
            # Uint64 is exact when the product of the two populations fits.
            # Larger blocks use arrays of Python integers.
            total = sum(x) * sum(y)
            if not total:
                return [0] * len(self.states)
            dtype = np.uint64 if total.bit_length() <= 64 else object
            result = np.zeros(len(self.states), dtype=dtype)
            a, b = np.array(x, dtype=dtype), np.array(y, dtype=dtype)
            for i, j, t in self.blocks:
                z = a[i] * b[j]
                np.add.at(result, t, z)
            return result.tolist()
        result = [0] * len(self.states)
        for i, j, t in self.pairs:
            if x[i] and y[j]:
                result[t] += x[i] * y[j]
        return result

    def prune(self):
        if self.blocks is None:
            return
        import numpy as np
        a, b = self.tables
        ok = np.array(a.sums, bool)
        good = np.array(b.sums, bool)
        new = []
        for i, j, k in self.blocks:
            keep = ok[i] & good[j]
            n = np.count_nonzero(keep)
            if n and n * 10 < 9 * len(keep):
                new.append([i[keep], j[keep], k[keep]])
            elif n:
                new.append([i, j, k])
        self.blocks = new

    def outside(self, weights, ones, d):
        if self.tables:
            a, b = self.tables
            if self.blocks is not None:
                import numpy as np
                x = np.array(a.sums, object)
                y = np.array(b.sums, object)
                w = np.array(weights, object)
                aw, bw = np.zeros(len(x), object), np.zeros(len(y), object)
                for i, j, k in self.blocks:
                    z = w[k]
                    np.add.at(aw, i, z * y[j])
                    np.add.at(bw, j, z * x[i])
                aw, bw = aw.tolist(), bw.tolist()
            else:
                aw, bw = [0] * len(a.states), [0] * len(b.states)
                for i, j, k in self.pairs:
                    if (z := weights[k]):
                        aw[i] += z * b.sums[j]
                        bw[j] += z * a.sums[i]
            a.outside(aw, ones, d)
            b.outside(bw, ones, d)
        else:
            for j in d.bits[self.u]:
                ones[j] += sum(weights[t] for v, t in self.letters if t >= 0 and v >> j & 1)

    def test_zero(self, j):
        path = []
        arr = [0] * len(self.states)
        for bits, index in self.letters:
            if index >= 0 and not bits >> j & 1:
                arr[index] += 1
        u = self
        while True:
            path.append((u, arr))
            if u.parent is None:
                return sum(arr), path
            p = u.parent
            a, b = p.tables
            x, y = (arr, b.sums) if a is u else (a.sums, arr)
            arr = p.recount(x, y)
            u = p

    def commit(self, j, bit, path):
        self.letters = [(x, i) for x, i in self.letters if (x >> j & 1) == bit]
        for step, counts in path:
            step.sums = [x - y for x, y in zip(step.sums, counts)] if bit else counts
            step.prune()


def machine(d, sides, word=None):
    steps = [None] * d.m
    leaves = [None] * d.n
    for u in d.bottom:
        children = sorted((steps[c] for c in d.children[u]), key=lambda t: len(t.states))
        current = Step(None, u, sides, not children, word)
        for j in d.bits[u]:
            leaves[j] = current
        for k, child in enumerate(children):
            current = Step((current, child), u, sides, k + 1 == len(children), word)
        steps[u] = current
    return steps[0], leaves


def certificate(d, s, word):
    """Fix a subtree's ordinary message and its outside minimum-cost vector.

    Minimality can then be tested independently in each child. Each required
    question must admit an in-budget completion when released on its own.
    """
    root, leaves = machine(d, [s], sum(1 << j for j, c in enumerate(word) if c == '1'))
    ids = sorted(d.qidx)
    bits = {q: 1 << (d.n - i - 1) for i, q in enumerate(ids)}
    fail = s.slack + 1
    unit = (1, 0, 1, 0)
    stride = d.n + 1

    def valid(x, y):
        return any(a + b < fail for a, b in zip(x, y))

    def combine(x, y):
        if not x:
            return y
        if x[1] > y[1]:
            x, y = y, x
        if x[1] == y[1]:
            return x[0] + y[0], x[1], x[2] + y[2], max(x[3], y[3])
        return x[0] + y[0], *x[1:]

    def solve(step, k, ctx):
        # State zero is the message for the empty subset. Any other subset
        # with that state would contain redundant questions.
        if k == 0:
            return unit
        if not valid(step.states[0][0], ctx):
            return None
        key = k, ctx
        if key in step.memo:
            return step.memo[key]
        if step.arcs:
            ctx = backward(ctx, step.arcs[0], (fail,) * len(step.pre[0]))
        answer = None
        if step.tables:
            a, b = step.tables
            if not hasattr(step, 'by_output'):
                step.by_output = defaultdict(list)
                for i, j, t in step.pairs:
                    step.by_output[t].append((i, j))
            caps = (fail,) * len(ctx)
            for i, j in step.by_output[k]:
                x = solve(a, i, plus(ctx, b.states[j][0], caps))
                if not x:
                    continue
                y = solve(b, j, plus(ctx, a.states[i][0], caps))
                if y:
                    answer = combine(answer, (x[0]*y[0], x[1]+y[1], x[2]*y[2], x[3] | y[3]))
        else:
            for mask, (chosen, index) in enumerate(step.letters):
                if index != k:
                    continue
                fee = flags = 0
                for p, j in enumerate(d.bits[step.u]):
                    if mask >> p & 1:
                        if not valid(step.inputs[mask ^ (1 << p)], ctx):
                            break
                        fee += d.public[j]['fee']
                        flags |= bits[d.public[j]['id']]
                else:
                    answer = combine(answer, (1 << (stride * mask.bit_count()), fee, 1, flags))
        step.memo[key] = answer
        return answer

    k = root.states.index(((fail,),))
    poly, fee, ways, mask = solve(root, k, (0,))
    sizes = []
    while poly:
        low = (poly & -poly).bit_length() - 1
        j = low // stride
        count = (poly >> (stride * j)) & ((1 << stride) - 1)
        sizes.append([j, count])
        poly -= count << (stride * j)
    return dict(sizes=sizes, fee=fee, ways=ways, ids=[q for q in ids if mask & bits[q]])


def tree_audit(d, sides):
    selected = d.req['select']
    ones = [0] * d.n
    bins = defaultdict(int)
    terms = []
    for i, machines in enumerate(([sides[0]], [sides[1]], sides)):
        root, leaves = machine(d, machines)
        if i == 2:
            sign = 1 if selected == 'keep' else -1
            for (a, b), n in zip(root.states, root.sums):
                bins[a[0], b[0]] += n
                bins[a[0], -1] -= n
                bins[-1, b[0]] -= n
        else:
            sign = int(selected == ('loss', 'gain')[i])
            for (a,), n in zip(root.states, root.sums):
                bins[(a[0], -1) if i == 0 else (-1, a[0])] += n
        if sign and root.states:
            root.outside([sign] * len(root.states), ones, d)
            terms.append((sign, leaves, sum(root.sums)))
    spec = sorted([a, b, n] for (a, b), n in bins.items() if n)
    rank = d.req['index']
    word = reason = None
    proofs = [None, None]
    if rank < sum(sign * total for sign, _, total in terms):
        chars = []
        for j in range(d.n):
            tests = [(sign, leaves[j], *leaves[j].test_zero(j)) for sign, leaves, _ in terms]
            zeros = sum(sign * n for sign, _, n, _ in tests)
            bit = int(rank >= zeros)
            if bit:
                rank -= zeros
            chars.append(str(bit))
            for _, leaf, _, path in tests:
                leaf.commit(j, bit, path)
        word = ''.join(chars)
        proofs = [s.proof(word) for s in sides]
        if selected != 'keep':
            reason = certificate(d, sides[selected == 'loss'], word)
    return dict(optima=[[s.optimum, s.ways] for s in sides], spectrum=spec,
                ones=ones, word=word, proofs=proofs, audit=reason)
