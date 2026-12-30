"""Count projections by a tree automaton on the office hierarchy.

A message records, for each possible parent state, the least additional cost
of the public subword. Words with identical messages are interchangeable at
the next office. Transition counts and their reverse derivatives form an
unambiguous sum-product circuit, including when many histories tie.
"""


class LargeTable(Exception):
    pass


def fields(values):
    return sum(v << (5*i) for i,v in enumerate(values))


class Space:
    """Small saturated costs packed in 5-bit lanes. 8 denotes no release."""
    def __init__(self,snaps,i):
        self.bound = [s.slack-x for s in snaps for x in s.reach[i]]
        self.bits = [b for s in snaps for b in s.qbits[i]]
        self.full = fields([8]*len(self.bits))
        self.bias = fields([7-x for x in self.bound])
        self.low = self.full-(self.full>>3)
        tables = []
        start = 0
        for s in snaps:
            before = s.reach[s.d.parent[i]] if i else [0]
            for p,opts in enumerate(s.options[i]):
                tables.append((s.slack-before[p],[(5*(start+k),cost) for k,cost in opts]))
            start += len(s.states[i])
        self.tables = tables
        self.empty = fields([8]*len(tables))
        self.memo = {}

    def local(self,mask,value):
        return fields([8 if b < 0 or ((v^value)&mask) else 0
                       for b,v in zip(self.bound,self.bits)])

    def add(self,a,b):
        val = a+b
        marked = val+self.bias
        # No carry between lanes, even with two infinities and the bias.
        overflow = (marked | (marked>>1)) & self.full
        return (val & self.low & ~(overflow-(overflow>>3))) | overflow

    def edge(self,a):
        z = self.memo.get(a)
        if z is not None:
            return z
        result = 0
        for i,(budget,opts) in enumerate(self.tables):
            best = 8
            for shift,cost in opts:
                v = ((a>>shift)&15)+cost
                if v < best:
                    best = v
                    if v == 0:
                        break
            result |= (best if best <= budget else 8) << (5*i)
        self.memo[a] = result
        return result


class Layer:
    def __init__(self, states, transitions, children=None):
        self.states = states
        self.transitions = transitions
        self.children = children
        self.parent = None
        self.num = len(states)
        if children:
            for c in children:
                c.parent = self
            self.update()
        else:
            self.vals = [1]*len(transitions)
            self.update()

    def update(self):
        v = [0]*self.num
        if self.children:
            a,b = self.children
            x,y = a.vals_out,b.vals_out
            for i,j,k in self.transitions:
                if x[i] and y[j]:
                    v[k] += x[i]*y[j]
        else:
            for ix,(bits,k) in enumerate(self.transitions):
                v[k] += self.vals[ix]
        self.vals_out = v

    def outside(self, weights, ones):
        if self.children:
            a,b = self.children
            x,y = a.vals_out,b.vals_out
            wa,wb = [0]*a.num,[0]*b.num
            for i,j,k in self.transitions:
                if weights[k]:
                    wa[i] += weights[k]*y[j]
                    wb[j] += weights[k]*x[i]
            a.outside(wa,ones)
            b.outside(wb,ones)
        else:
            for bits,k in self.transitions:
                while bits:
                    mask = bits & -bits
                    ones[mask.bit_length()-1] += weights[k]
                    bits -= mask

    def restrict(self,j,b):
        for t,(bits,k) in enumerate(self.transitions):
            if bits>>j & 1 != b:
                self.vals[t] = 0
        current = self
        while current is not None:
            current.update()
            current = current.parent


def population(d,left,right):
    sub = [None]*d.m
    leaves = [None]*d.n
    size = 0
    for i in reversed(range(d.m)):
        space = Space((left,right),i)
        local = d.local_masks[i]
        children = d.children[i]
        layer = None
        for step in range(-1,len(children)):
            table, arcs = {}, []
            last = step == len(children)-1
            if step < 0:
                for bits in sorted(set(space.bits)):
                    z = space.local(local,bits)
                    if z == space.full:
                        continue
                    if last:
                        z = space.edge(z)
                    arcs.append((bits,table.setdefault(z,len(table))))
                layer = Layer(list(table),arcs)
                for j in d.questions[i]:
                    leaves[j] = layer
            else:
                child = sub[children[step]]
                size += child.num*layer.num
                if size>5000000:
                    raise LargeTable()
                add = space.add
                for u,a in enumerate(layer.states):
                    for v,b in enumerate(child.states):
                        z = add(a,b)
                        if z == space.full:
                            continue
                        if last:
                            z = space.edge(z)
                        arcs.append((u,v,table.setdefault(z,len(table))))
                layer.states = child.states = None
                layer = Layer(list(table),arcs,(layer,child))
        sub[i] = layer

    root = sub[0]
    selected = []
    spectrum = []
    for k,code in enumerate(root.states):
        x,y = code&15,code>>5
        if x == 8:
            x = -1
        if y == 8:
            y = -1
        spectrum.append([x,y,root.vals_out[k]])
        cls = 'gain' if x == -1 else 'loss' if y == -1 else 'keep'
        if cls == d.req['select']:
            selected.append(k)
    weights = [int(k in selected) for k in range(root.num)]
    ones = [0]*d.n
    root.outside(weights,ones)
    def count():
        return sum(root.vals_out[k] for k in selected)
    idx = d.req['index']
    word = None
    if idx < count():
        word = []
        for j,leaf in enumerate(leaves):
            before = leaf.vals.copy()
            leaf.restrict(j,0)
            low = count()
            if idx < low:
                word.append(0)
            else:
                idx -= low
                leaf.vals = before
                leaf.restrict(j,1)
                word.append(1)
    return sorted(spectrum), ones, word


def critical(alternatives,full):
    # All single deletions must become feasible. If one has the same message
    # as the full set, no context above this node could make it critical.
    a = set(alternatives)
    if full in a:
        return None
    if len(a) < 2:
        return tuple(a)
    # If x <= y in all lanes it suffices to check the harder deletion y.
    mask = fields([16]*((full.bit_length()+4)//5))
    result = []
    for x in sorted(a,reverse=True):
        if not any(((mask+y-x)&mask)==mask for y in result):
            result.append(x)
    return tuple(result)


def cert_result(summary,names,shift):
    poly,fee,ways,bits = summary
    sizes = []
    while poly:
        k = ((poly & -poly).bit_length()-1)//shift
        w = (poly >> (k*shift)) & ((1<<shift)-1)
        sizes.append([k,w])
        poly -= w << (k*shift)
    return dict(sizes=sizes,fee=fee,ways=ways,ids=[name for i,name in enumerate(names) if bits>>i&1][::-1])


def accumulate(prev,value):
    if prev is None:
        return value
    a,b,c,d = prev
    x,y,z,t = value
    if b == y:
        return a+x,b,c+z,max(d,t)
    return (a+x,b,c,d) if b < y else (a+x,y,z,t)


def certificates(d,snap,bits):
    # Singletons can be counted immediately. They cannot occur in any other
    # minimal certificate.
    names = sorted(d.pos,reverse=True)
    index = {name:i for i,name in enumerate(names)}
    shift = d.n+1
    fullmask = (1 << d.n)-1
    summary = None
    for j,q in enumerate(d.public):
        m = 1<<j
        if snap.excess(m,bits&m) > snap.slack:
            fullmask ^= m
            summary = accumulate(summary,(1<<shift,q['fee'],1,1<<index[q['id']]))
    if snap.excess(fullmask,bits&fullmask) <= snap.slack:
        return cert_result(summary,names,shift)
    sub = [None]*d.m
    effort = 0
    for i in reversed(range(d.m)):
        space = Space((snap,),i)
        qs = [j for j in d.questions[i] if fullmask>>j&1]
        local = {}
        for num in range(1<<len(qs)):
            subset = [j for u,j in enumerate(qs) if num>>u&1]
            m = sum(1<<j for j in subset)
            z = space.local(m,bits)
            deletions = critical((space.local(m^(1<<j),bits) for j in subset),z)
            if deletions is None:
                continue
            value = (1 << (len(subset)*shift),sum(d.public[j]['fee'] for j in subset),
                     1,sum(1<<index[d.public[j]['id']] for j in subset))
            local[z,deletions] = accumulate(local.get((z,deletions)),value)
        for child in d.children[i]:
            right = sub[child]
            sub[child] = None
            effort += len(local)*len(right)
            if effort > 550000:
                raise LargeTable()
            combined = {}
            for (x,xs),a in local.items():
                for (y,ys),b in right.items():
                    z = space.add(x,y)
                    if (xs and z == y) or (ys and z == x):
                        continue
                    variants = [space.add(u,y) for u in xs]
                    variants.extend(space.add(x,v) for v in ys)
                    deletions = critical(variants,z)
                    if deletions is None:
                        continue
                    value = (a[0]*b[0],a[1]+b[1],a[2]*b[2],a[3]|b[3])
                    key = z,deletions
                    combined[key] = accumulate(combined.get(key),value)
            local = combined
        result = {}
        for (x,xs),value in local.items():
            z = space.edge(x)
            deletions = critical((space.edge(u) for u in xs),z)
            if deletions is None:
                continue
            if z == space.empty:
                # Every remaining deletion is feasible with the cheapest
                # outside history. Extra IDs outside would be redundant.
                summary = accumulate(summary,value)
            else:
                key = z,deletions
                result[key] = accumulate(result.get(key),value)
        sub[i] = result
    return cert_result(summary,names,shift)
