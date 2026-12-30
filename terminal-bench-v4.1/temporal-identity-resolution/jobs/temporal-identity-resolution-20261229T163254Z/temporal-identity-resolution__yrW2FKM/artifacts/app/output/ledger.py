"""Rebuild a ledger, then eliminate the tree's private owner assignments."""
from collections import defaultdict
from functools import cache
from itertools import product
from math import inf

from diagram import DD, zdd_hist


class Lookup:
    def __init__(self, log, cutoff):
        slots = self.slots = defaultdict(list)
        cancel = self.cancel = defaultdict(list)
        for c in {c['id']: c for c in log if c['at'] <= cutoff}.values():
            if c['kind'] == 'cancel':
                cancel[c['key']].append(c)
            else:
                slots[c['kind'], c['key']].append(c)
        for changes in slots.values():
            changes.sort(key=lambda c: (c['at'], c['id']), reverse=True)
        self.ends = {}

    def live(self, change, day):
        # Use an explicit stack so even a full-length chain of cancellations
        # does not consume the interpreter stack. A live child stops the
        # search through the remaining siblings of that child.
        if change not in self.cancel:
            return True
        pending = [iter(self.cancel[change])]
        while pending:
            for c in pending[-1]:
                if c['lo']<=day<c['hi']:
                    pending.append(iter(self.cancel.get(c['id'],())))
                    break
            else:
                pending.pop()
                if not pending:
                    return True
                pending.pop()
        return False

    def get(self, kind, key, day):
        for c in self.slots.get((kind, key), ()):
            if c['lo'] <= day < c['hi'] and self.live(c['id'], day):
                return c
        return None

    def terminal(self, code, day):
        ends = self.ends.setdefault(day, {})
        path = []
        while code not in ends:
            path.append(code)
            c = self.get('merge', code, day)
            if not c or c['value'] is None:
                break
            code = c['value']
        result = ends.get(code, code)
        for x in path:
            ends[x] = result
        return result

    def domain(self, row):
        day = row['day']
        return sorted({self.terminal(c['value'], day) for k in row['keys']
                       if (c := self.get('lease', k, day)) and c['value'] is not None})


class District:
    def __init__(self, data):
        self.data = data
        self.rows = {r['id']: r for r in data['rows']}
        self.row_ids = sorted(self.rows)
        self.questions = [q['id'] for q in data['public']]
        self.qindex = {q: i for i, q in enumerate(self.questions)}
        self._groups()

    def _groups(self):
        """Refine offices into a forest of smaller owner-choice factors.

        Only public comparisons and their signal gates require co-location.
        Evidence can instead use tree edges. A cycle in this finer graph
        must be contracted back onto the original office tree.
        """
        data = self.data
        public = data['public']
        parent = {r:r for r in self.rows}

        def find(r):
            while r != parent[r]:
                parent[r] = parent[parent[r]]
                r = parent[r]
            return r

        def join(a,b):
            a,b = find(a),find(b)
            parent[max(a,b)] = min(a,b)

        for q in public:
            if not q['y'].startswith('@'):
                join(q['x'],q['y'])
        for q, signals in data.get('reserve',{}).get('channels',{}).items():
            for gate,_,_ in signals:
                if gate is not None:
                    join(public[self.qindex[q]]['x'],public[self.qindex[gate]]['x'])

        edges = [(e['x'],e['y']) for e in data['evidence'] if not e['y'].startswith('@')]
        while True:
            graph = {find(r):set() for r in self.row_ids}
            for a,b in edges:
                a,b = find(a),find(b)
                if a!=b:
                    graph[a].add(b)
                    graph[b].add(a)
            # Merge vertices of the same office along each fundamental cycle.
            pred = {}
            depth = {}
            changed = False

            def dfs(u, p):
                nonlocal changed
                pred[u] = p
                depth[u] = 0 if p is None else depth[p]+1
                for v in graph[u]:
                    if v not in pred:
                        dfs(v,u)
                    elif v != p and depth[v]<depth[u]:
                        byoffice = {}
                        x = u
                        while True:
                            office = self.rows[x]['office']
                            if office in byoffice:
                                join(x,byoffice[office])
                                changed = True
                            byoffice[office] = x
                            if x==v:
                                break
                            x = pred[x]

            for r in graph:
                if r not in pred:
                    dfs(r,None)
            if not changed:
                break
        rows = defaultdict(list)
        qs = defaultdict(list)
        for r in self.row_ids:
            rows[find(r)].append(r)
        for i,q in enumerate(public):
            qs[find(q['x'])].append(i)

        # A child processed last needs no pending state for its parent.
        # Minimize the estimated maximum number of simultaneously live rows.
        @cache
        def width(u,p):
            children = [width(v,u) for v in graph[u] if v!=p]
            children.sort(reverse=True)
            size = len(qs[u])+sum(s for _,s in children)
            peak = min(len(rows[u]),len(qs[u]))
            if children:
                peak = max(peak,children[0][0])
            if len(children)>=2:
                peak = max(peak,len(rows[u])+children[1][0])
            return peak,size

        roots = []
        component = {}
        seen = set()
        for r in sorted(graph):
            if r in seen:
                continue
            comp = [r]
            seen.add(r)
            for u in comp:
                for v in graph[u]:
                    if v not in seen:
                        seen.add(v)
                        comp.append(v)
            roots.append(min(comp,key=lambda u:(width(u,None),len(graph[u]),u)))
            for u in comp:
                component[u] = roots[-1]

        if 'migration' in data and len(roots)>2:
            from ordering import arrange
            side = {q['id']:component[find(q['x'])] for q in public}
            groups = [{side[q] for q in ids} for _,ids in data['migration']['charges']]
            roots = arrange(roots,groups)
        self.children = [[]]
        self.parent = [-1]
        self.r = [[]]
        self.q = [[]]

        def visit(u,p,i):
            index = len(self.r)
            self.children[i].append(index)
            self.children.append([])
            self.parent.append(i)
            self.r.append(rows[u])
            self.q.append(qs[u])
            neighbors = sorted(graph[u]-{p},key=lambda v:(width(v,u),v))
            for v in neighbors:
                visit(v,u,index)

        for r in roots:
            visit(r,None,0)
        self.n = len(self.r)
        self.ri = {r: (i, j) for i, rows in enumerate(self.r) for j, r in enumerate(rows)}
        self.order = [q for group in self.q for q in group]
        self.lev = [0] * len(self.order)
        for i, q in enumerate(self.order):
            self.lev[q] = i

    def snapshot(self, through, slack, extra=()):
        return Snapshot(self, Lookup([*self.data['log'], *extra], through), slack)


class Snapshot:
    def __init__(self, d, look, slack):
        self.d = d
        self.slack = slack
        self.domains = domains = {r: look.domain(rec) for r, rec in d.rows.items()}
        self.states = states = [list(product(*(domains[r] for r in rows))) for rows in d.r]
        self.bits = bits = [[0] * len(st) for st in states]
        for i, group in enumerate(d.q):
            for pos in group:
                q = d.data['public'][pos]
                day = q['day']
                x = d.ri[q['x']][1]
                y = q['y']
                for j, st in enumerate(states[i]):
                    b = y[1:] if y.startswith('@') else st[d.ri[y][1]]
                    eq = look.terminal(st[x], day) == look.terminal(b, day)
                    bits[i][j] = (bits[i][j] << 1) | eq

        # One factor per office, indexed by parent state and current state.
        self.factors = factors = [
            [[0] * len(st) for _ in range(len(states[d.parent[i]]) if i else 1)]
            for i, st in enumerate(states)]
        self.terms = terms = [[] for _ in states]
        for e in d.data['evidence']:
            day, name = e['day'], e['id']
            c = look.get('vote', name, day)
            if not c or c['value'] is None:
                continue
            want, penalty = c['value']
            if penalty is None:
                penalty = inf
            ix, ux = d.ri[e['x']]
            y = e['y']
            literal = y.startswith('@')
            iy, uy = (ix, -1) if literal else d.ri[y]
            if not literal and ix < iy:   # make x be the lower endpoint
                ix, ux, iy, uy = iy, uy, ix, ux
            vx = [look.terminal(st[ux], day) for st in states[ix]]
            if literal:
                vy = [look.terminal(y[1:], day)] * len(vx)
            else:
                vy = [look.terminal(st[uy], day) for st in states[iy]]
            if ix == iy:
                masks = [sum(1 << k for k, (a,b) in enumerate(zip(vx, vy))
                             if (a == b) != want)] * len(factors[ix])
            else:
                masks = [sum(1 << k for k, a in enumerate(vx) if (a == b) != want) for b in vy]
            if any(masks):
                terms[ix].append((name, c['id'], penalty, masks))
                for layer, mask in zip(factors[ix], masks):
                    while mask:
                        b = mask & -mask
                        k = b.bit_length() - 1
                        if penalty == inf or layer[k] == inf:
                            layer[k] = inf
                        else:
                            layer[k] += penalty
                        mask ^= b

        # Subtract an optimum conditional on the parent from each message.
        # These nonnegative differences telescope to the exact global excess.
        messages = [None] * d.n
        self.trans = trans = [None] * d.n
        for i in reversed(range(d.n)):
            subcost = [0] * len(states[i])
            subways = [1] * len(states[i])
            for j in d.children[i]:
                for k, (v, count) in enumerate(messages[j]):
                    subcost[k] = inf if v==inf or subcost[k]==inf else subcost[k]+v
                    subways[k] *= count
            result = []
            edges = []
            for row in factors[i]:
                full = [inf if a==inf or b==inf else a+b for a,b in zip(row, subcost)]
                best = min(full)
                if best == inf:
                    result.append((inf, 0))
                    edges.append(())
                else:
                    result.append((best, sum(w for w,v in zip(subways,full) if v == best)))
                    edges.append(tuple((k, v-best) for k,v in enumerate(full) if v <= best+slack))
            messages[i] = result
            trans[i] = edges
        self.opt, self.ways = messages[0][0]
        # Discard choices which no released history could ever visit.
        outside = [[inf] * len(st) for st in states]
        for i, edges in enumerate(trans):
            costs = outside[d.parent[i]] if i else [0]
            for j, base in enumerate(costs):
                if base:
                    edges[j] = tuple((k,v) for k,v in edges[j] if base+v <= slack)
                for k,v in edges[j]:
                    outside[i][k] = min(outside[i][k], base+v)
        self.outside = outside

    def proof(self, word):
        """Track lexicographic tie-breaking with one packed owner tuple."""
        d = self.d
        rank = {r: 5*i for i,r in enumerate(reversed(d.row_ids))}
        msg = [None] * d.n
        for i in reversed(range(d.n)):
            w = int(''.join(word[q] for q in d.q[i]) or '0', 2)
            local = []
            for k, st in enumerate(self.states[i]):
                if w != self.bits[i][k] or self.outside[i][k] == inf:
                    local.append((inf,0,0))
                    continue
                seq = sum(self.domains[r].index(v) << rank[r] for r,v in zip(d.r[i],st))
                cost, count = 0, 1
                for j in d.children[i]:
                    val, mult, lex = msg[j][k]
                    cost += val
                    count *= mult
                    seq |= lex
                local.append((cost, count, seq))
            res = []
            for row in self.trans[i]:
                best, ways, first = inf, 0, 0
                for k, extra in row:
                    v, count, lex = local[k]
                    v += extra
                    if v < best:
                        best, ways, first = v, count, lex
                    elif v == best:
                        ways += count
                        first = min(first, lex)
                res.append((best, ways, first))
            msg[i] = res
        cost, ways, seq = msg[0][0]
        if cost > self.slack:
            return None
        owners = {r: self.domains[r][(seq >> rank[r]) & 31] for r in d.row_ids}
        idx = [self.states[i].index(tuple(owners[r] for r in rows)) for i,rows in enumerate(d.r)]
        misses = {}
        for i, terms in enumerate(self.terms):
            p = idx[d.parent[i]] if i else 0
            for name, change, _, masks in terms:
                if masks[p] & (1 << idx[i]):
                    misses[name] = change
        return dict(cost=cost+self.opt, ways=ways, owners=owners, misses=misses)

    def compile(self, dd, levels=None, labels=None):
        """Cost function of the visible symbols, encoded as 1+excess, 0 absent.

        Variables of each office form one block, preceding the child blocks.
        Other symbols may be exposed locally, e.g. a pinned owner for reserves.
        """
        d = self.d
        if levels is None:
            levels = [[d.lev[q] for q in group] for group in d.q]
        if labels is None:
            labels = self.bits
        cap = self.slack+1
        cheapest = dd.binary(min, neutral=0, idem=True)
        combine = dd.binary(lambda a,b: a+b-1 if a+b-1 <= cap else 0, zero=True, neutral=1)
        shift = [dd.mapper(lambda x,j=j: x+j if x and x+j <= cap else 0) for j in range(cap)]
        msg = [None] * d.n
        for i in reversed(range(d.n)):
            base = [0] * len(self.states[i])
            for k in range(len(base)):
                if self.outside[i][k] <= self.slack and labels[i][k] is not None:
                    t = 1
                    for j in reversed(d.children[i]):
                        t = combine(t, msg[j][k])
                    base[k] = t
            lut = {}
            result = []
            for edges in self.trans[i]:
                if edges not in lut:
                    layer = {}
                    for k, cost in edges:
                        if base[k]:
                            sym = labels[i][k]
                            term = shift[cost](base[k]) if cost else base[k]
                            if term:
                                layer[sym] = cheapest(layer.get(sym, 0), term)
                    for v in reversed(levels[i]):
                        layer = {a: dd.node(v, layer.get(a*2, 0), layer.get(a*2+1, 0))
                                 for a in {b >> 1 for b in layer}}
                    lut[edges] = layer.get(0, 0)
                result.append(lut[edges])
            msg[i] = result
        for m in shift:
            m.cache_clear()
        combine.clear()
        cheapest.clear()
        return msg[0][0]


def certificate(d, dd, released, word):
    # An unselected question can take either value, a selected one is
    # constrained to the proposed publication. Compute rejection directly.
    either_fail = dd.both()
    var, lo, hi = dd.var, dd.lo, dd.hi

    @cache
    def reject(t):
        if t < 2:
            return 1-t
        v = var[t]
        a, b = reject(lo[t]), reject(hi[t])
        fixed = b if word[d.order[v]] == '1' else a
        return dd.node(v, either_fail(a,b), fixed)

    root = reject(released)
    reject.cache_clear()
    either_fail.clear()
    z, top = dd.minimum_sets(root, monotone=True)
    sizes = zdd_hist(z, top, dd.n)
    best = [(inf, 0, ()), (0, 1, ())]
    for v, a, b in z[2:]:
        q = d.data['public'][d.order[v]]
        f0, w0, l0 = best[a]
        f1, w1, l1 = best[b]
        f1 += q['fee']
        if f0 < f1:
            best.append(best[a])
        else:
            seq = tuple(sorted((*l1,q['id'])))
            if f0 == f1:
                best.append((f0, w0+w1, min(l0,seq)))
            else:
                best.append((f1, w1, seq))
    fee, ways, ids = best[top]
    return dict(sizes=[[k,c] for k,c in enumerate(sizes) if c], fee=fee, ways=ways, ids=ids)


def publications(d, snapshots):
    data = d.data
    dd = DD(len(d.order))
    left, right = [s.compile(dd) for s in snapshots]
    joint = dd.binary(lambda a,b: (a-1,b-1), sym=False)(left,right)
    spectrum = [[a,b,m] for (a,b),m in sorted(dd.histogram(joint).items()) if a>=0 or b>=0]
    present = dd.mapper(lambda v: int(bool(v)))
    l, r = present(left), present(right)
    diff = dd.minus()
    mode = data['select']
    selected = {'loss': lambda: diff(l,r), 'gain': lambda: diff(r,l),
                'keep': lambda: dd.both()(l,r)}[mode]()
    marg = dd.marginals(selected)
    ones = [marg[v] for v in d.lev]
    result = dd.unrank(selected, data['index'], d.lev)
    word, audit = None, None
    proofs = [None,None]
    if result is not None:
        word = ''.join(str(result[0][v]) for v in d.lev)
        proofs = [s.proof(word) for s in snapshots]
        if mode != 'keep':
            audit = certificate(d, dd, l if mode=='gain' else r, word)
    response = dict(optima=[[s.opt,s.ways] for s in snapshots], spectrum=spectrum,
                    ones=ones, word=word, proofs=proofs, audit=audit)
    if 'migration' in data:
        from migration import migration
        mgr, pools = dd.compact([diff(l,r),diff(r,l)])
        response['migration'] = migration(d, mgr, *pools)
    return response
