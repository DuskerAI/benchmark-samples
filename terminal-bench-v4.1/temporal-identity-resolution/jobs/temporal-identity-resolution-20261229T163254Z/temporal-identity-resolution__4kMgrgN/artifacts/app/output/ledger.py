"""Day-specific snapshot reconstruction and optimization on the office tree."""
from collections import defaultdict
from functools import lru_cache
from itertools import product


class Directory:
    def __init__(self, data):
        tree = {x['id']: [] for x in data['offices']}
        for item in data['offices']:
            par = item['parent']
            if par is None:
                root = item['id']
            else:
                tree[par].append(item['id'])
        self.public = data['public']
        self.qindex = {q['id']: i for i, q in enumerate(self.public)}
        self.rows = {x['id']: x for x in data['rows']}
        self.row_names = sorted(self.rows)
        self.row_shifts = {r: 5*(len(self.row_names)-i-1) for i, r in enumerate(self.row_names)}
        names = []
        def post(i):
            for j in sorted(tree[i]):
                post(j)
            names.append(i)
        post(root)
        idx = {x: i for i, x in enumerate(names)}
        self.n = len(names)
        self.root = len(names)-1
        self.children = [[idx[j] for j in tree[x]] for x in names]
        self.parent = [None]*self.n
        self.office_rows = [[] for _ in names]
        self.questions = [[] for _ in names]
        self.evidence = [[] for _ in names]
        self.office = {}
        self.rindex = {}
        for r in self.row_names:
            i = self.office[r] = idx[self.rows[r]['office']]
            self.rindex[r] = len(self.office_rows[i])
            self.office_rows[i].append(r)
        for i, children in enumerate(self.children):
            for c in children:
                self.parent[c] = i
        for i, q in enumerate(self.public):
            self.questions[self.office[q['x']]].append(i)
        for e in data['evidence']:
            i = self.office[e['x']]
            j = self.office.get(e['y'], i)
            self.evidence[min(i, j)].append(e)
        self.submask = []
        self.size = []
        for i, ch in enumerate(self.children):
            self.submask.append(sum(1 << q for q in self.questions[i]) +
                                sum(self.submask[c] for c in ch))
            self.size.append(len(self.questions[i]) + sum(self.size[c] for c in ch))
            ch.sort(key=lambda c: (self.size[c], c))
        self.order = []
        def visit(i):
            self.order.append(i)
            for j in self.children[i]:
                visit(j)
        visit(self.root)
        self.log = data['log']


class Slots:
    def __init__(self, changes, through):
        unique = {c['id']: c for c in changes if c['at'] <= through}
        slots = defaultdict(list)
        cancels = defaultdict(list)
        for c in sorted(unique.values(), key=lambda c: (c['at'], c['id']), reverse=True):
            if c['kind'] == 'cancel':
                cancels[c['key']].append((c['lo'], c['hi'], c['id']))
            else:
                slots[c['kind'], c['key']].append((c['lo'], c['hi'], c['id'], c['value']))

        # Each cancellation has just one target. Traversal for one lookup
        # visits each cancellation at most once, even on long chains.
        def dead(name, day):
            for lo, hi, c in cancels.get(name, ()):
                if lo <= day < hi and not dead(c, day):
                    return True
            return False

        @lru_cache(None)
        def lookup(kind, key, day):
            for lo, hi, c, val in slots.get((kind, key), ()):
                if lo <= day < hi and not dead(c, day):
                    return val, c
            return None, None

        terminals = {}
        def merge(code, day):
            path = []
            while (t := terminals.get((code, day))) is None:
                path.append(code)
                nxt = lookup('merge', code, day)[0]
                if nxt is None:
                    t = code
                    break
                code = nxt
            for x in path:
                terminals[x, day] = t
            return t
        self.lookup = lookup
        self.merge = merge


class Snapshot:
    def __init__(self, directory, through, slack, log=()):
        self.d = d = directory
        self.slack = slack
        slots = Slots([*d.log, *log], through)
        self.domains = {}
        for r, row in d.rows.items():
            day = row['day']
            owners = {slots.merge(code, day) for k in row['keys']
                      if (code := slots.lookup('lease', k, day)[0]) is not None}
            self.domains[r] = sorted(owners)
        self.states = [list(product(*(self.domains[r] for r in rows))) for rows in d.office_rows]
        # A bit of a label uses its original public index, independent of DD order.
        self.labels = []
        self.votes = []
        self.cost = []
        for i in range(d.n):
            n = len(self.states[i])
            parent = d.parent[i]
            np = len(self.states[parent]) if parent is not None else 1

            def bits(q):
                day = q['day']
                x, y = q['x'], q['y']
                if d.office[x] != i:
                    x, y = y, x
                xi = d.rindex[x]
                xx = [slots.merge(s[xi], day) for s in self.states[i]]
                if y.startswith('@'):
                    literal = slots.merge(y[1:], day)
                    m = sum(1 << k for k, a in enumerate(xx) if a == literal)
                    return (m,)*np
                yi = d.rindex[y]
                if d.office[y] == i:
                    m = sum(1 << k for k, a in enumerate(xx)
                            if a == slots.merge(self.states[i][k][yi], day))
                    return (m,)*np
                masks = defaultdict(int)
                for k, a in enumerate(xx):
                    masks[a] |= 1 << k
                return tuple(masks[slots.merge(s[yi], day)] for s in self.states[parent])

            labels = [0]*n
            for j in d.questions[i]:
                m = bits(d.public[j])[0]
                for a in range(n):
                    if m & (1 << a):
                        labels[a] |= 1 << j
            votes = []
            matrix = [[0]*n for _ in range(np)]
            for e in d.evidence[i]:
                vote, c = slots.lookup('vote', e['id'], e['day'])
                if vote is None:
                    continue
                want, penalty = vote
                bad = bits(e)
                if want:
                    bad = tuple(((1 << n)-1) ^ m for m in bad)
                if not any(bad):
                    continue
                votes.append((e['id'], c, penalty, bad))
                for m, line in zip(bad, matrix):
                    while m:
                        k = (m & -m).bit_length()-1
                        if penalty is None:
                            line[k] = None
                        elif line[k] is not None:
                            line[k] += penalty
                        m &= m-1
            self.votes.append(votes)
            self.labels.append(labels)
            self.cost.append(matrix)
        self.optimum, self.ways = self.optimize()

    def optimize(self, word=None):
        """Min-sum messages. Count ties and optionally retain their first witness."""
        d = self.d
        dp = []
        transitions = []
        for i, children in enumerate(d.children):
            labels = self.labels[i]
            local = []
            qmask = sum(1 << q for q in d.questions[i])
            for a, state in enumerate(self.states[i]):
                if word is not None and ((word ^ labels[a]) & qmask):
                    continue
                val, count, code = 0, 1, 0
                for c in children:
                    cost, w, seq = dp[c][a]
                    if w == 0:
                        break
                    val += cost
                    count *= w
                    code |= seq
                else:
                    if word is not None:
                        for r, owner in zip(d.office_rows[i], state):
                            code |= self.domains[r].index(owner) << d.row_shifts[r]
                    local.append((a, val, count, code))
            msgs, moves = [], []
            for line in self.cost[i]:
                best, total, first = 0, 0, 0
                options = []
                for a, cost, count, code in local:
                    if line[a] is None:
                        continue
                    cur = line[a]+cost
                    if word is None:
                        options.append((a, cur))
                    if not total or cur < best:
                        best, total, first = cur, count, code
                    elif cur == best:
                        total += count
                        first = min(code, first)
                msgs.append((best, total, first))
                # Reduced transition costs telescope to cost - unrestricted optimum.
                moves.append(tuple((a, v-best) for a, v in options if v <= best+self.slack))
            dp.append(msgs)
            transitions.append(moves)
        cost, count, code = dp[d.root][0]
        if word is None:
            self.moves = transitions
            # Remove states that no released whole history can visit.
            avail = [{} for _ in d.children]
            avail[d.root][0] = self.slack
            for i in d.order:
                left = {}
                for p, budget in avail[i].items():
                    moves = transitions[i][p]
                    if budget < self.slack:
                        moves = tuple((a, v) for a, v in moves if v <= budget)
                        transitions[i][p] = moves
                    for a, v in moves:
                        left[a] = max(left.get(a, -1), budget-v)
                for c in d.children[i]:
                    avail[c] = left
            self.avail = avail
            return cost, count
        if count == 0 or cost > self.optimum+self.slack:
            return None
        owners = {r: self.domains[r][(code >> d.row_shifts[r]) & 31] for r in d.row_names}
        chosen = [self.states[i].index(tuple(owners[r] for r in rows))
                  for i, rows in enumerate(d.office_rows)]
        misses = {}
        for i, votes in enumerate(self.votes):
            a = 1 << chosen[i]
            p = chosen[d.parent[i]] if d.parent[i] is not None else 0
            for e, c, _, bad in votes:
                if a & bad[p]:
                    misses[e] = c
        return dict(cost=cost, ways=count, owners=owners, misses=misses)

    def release(self, dd, position, pins=None, subset=None, required=None):
        """Project histories onto exactly the requested bits, minimizing excess."""
        d = self.d
        plus = dd.operation('plus', self.slack, cache_size=900000)
        minimum = dd.operation('min', cache_size=1800000)
        tables = []
        for i, rows in enumerate(d.office_rows):
            public = [(q, position[q]) for q in d.questions[i] if q in position]
            children = d.children[i]
            sub, shifted, msgs = {}, {}, {}
            for p in self.avail[i]:
                moves = self.moves[i][p]
                if moves in msgs:
                    continue
                ans = 0
                for a, v in moves:
                    if a not in sub and required and any(
                            r in required and required[r] != owner
                            for r, owner in zip(rows, self.states[i][a])):
                        sub[a] = 0
                    if a not in sub:
                        label = self.labels[i][a]
                        assignments = [(pos, (label >> q) & 1) for q, pos in public]
                        if subset is not None:
                            # A forced answer is incompatible exactly at the
                            # positions where this local label differs.
                            assignments = [(pos, 0) for q, pos in public
                                           if ((label ^ subset) >> q) & 1]
                        if pins:
                            for r, owner in zip(rows, self.states[i][a]):
                                if r in pins:
                                    assignments.extend(pins[r][owner])
                        val = -1
                        for c in reversed(children):
                            val = plus(tables[c][a], val)
                        if assignments:
                            val = plus(dd.cube(assignments), val)
                        sub[a] = val
                    k = sub[a], v
                    if k not in shifted:
                        shifted[k] = plus(sub[a], -1-v)
                    ans = minimum(ans, shifted[k])
                msgs[moves] = ans
            tables.append({p: msgs[self.moves[i][p]] for p in self.avail[i]})
            for c in children:
                tables[c] = None
        plus.cache_clear()
        minimum.cache_clear()
        return tables[d.root][0]

    def claims_query(self):
        """Cache only the promises local to a subtree in a partial query."""
        d, slack = self.d, self.slack
        local = [sum(1 << q for q in qs) for qs in d.questions]
        free = [(0,)*len(m) for m in self.moves]
        @lru_cache(150000)
        def rec(i, mask, bits):
            if not mask:
                return free[i]
            costs = [0 if (label ^ bits) & mask & local[i] == 0 else slack+1
                     for label in self.labels[i]]
            for c in d.children[i]:
                m = mask & d.submask[c]
                if m:
                    cc = rec(c, m, bits & m)
                    costs = [a+b for a, b in zip(costs, cc)]
            out = [slack+1]*len(self.moves[i])
            for p in self.avail[i]:
                for a, v in self.moves[i][p]:
                    x = costs[a]+v
                    if x < out[p]:
                        out[p] = x
            return tuple(out)

        def query(mask, bits):
            return rec(d.root, mask, bits)[0]
        return query
