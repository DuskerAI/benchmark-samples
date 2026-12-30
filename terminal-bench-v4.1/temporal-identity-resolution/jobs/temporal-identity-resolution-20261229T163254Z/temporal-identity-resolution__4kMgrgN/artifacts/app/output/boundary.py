"""Boundary equivalence for minimality tests on larger branching trees.

An outside message gives the remaining cost contributed by the rest of
the tree, for each parent assignment. For a set of questions in a subtree,
two bit sets over all possible outside messages suffice.

* On which outside messages does this set admit a released history?
* On which does it reject, with every single deletion admitting a history?

Matching first sets allow substitution as a sibling. Matching both sets
allow substitution when checking minimality, including deletions outside
the subtree. Store one representative and add the counts of its class.
"""
from reject import Overflow

def vec(a):
    return sum(v << (5*i) for i,v in enumerate(a))

def clipper(cap):
    unit=((1 << (5*len(cap)))-1)//31
    inf=unit*7
    off=unit*16-vec(cap)
    guard=unit*16
    def clip(v):
        z=(v+off)&guard
        return v ^ ((v ^ inf) & (z-(z>>4)))
    return clip

def transformer(rules,cap):
    size=len(rules)
    fill=7*((1 << (5*size))-1)//31
    test=[(5*i,cap[i],[(5*k,v) for k,v in row]) for i,row in enumerate(rules) if row and cap[i]]
    def calc(x):
        r=fill
        for j,b,opts in test:
            m=7
            for a,c in opts:
                v=((x>>a)&7)+c
                if v<m:m=v
            if m<b:
                r^=(7-m)<<j
        return r
    return calc

def contexts(s, word):
    d=s.d
    masks, inside, down = [], [], []
    outside = [None]*d.n
    work = 0
    # Clip after each sum, as some states can only be reached with part
    # of the slack remaining. The same convention applies on both passes.
    for i,ch in enumerate(d.children):
        acap=[0]*len(s.states[i])
        pcap=[0]*len(s.moves[i])
        arules=[[] for _ in acap]
        prules=[[] for _ in pcap]
        for p, b in s.avail[i].items():
            pcap[p]=b+1
            for a,c in s.moves[i][p]:
                acap[a]=max(acap[a],b-c+1)
                arules[a].append((p,c))
                prules[p].append((a,c))
        up = transformer(prules,pcap)
        down.append(transformer(arules,[s.slack+1]*len(acap)))
        clip = clipper(acap)
        maskvals=set()
        qs=d.questions[i]
        for code in range(1<<len(qs)):
            mask=sum(1<<q for j,q in enumerate(qs) if code>>j&1)
            maskvals.add(vec([7 if (label^word)&mask else 0 for label in s.labels[i]]))
        masks.append(maskvals)
        x=maskvals
        sub=sorted(ch,key=lambda c:len(inside[c]))
        for c in sub:
            ys=inside[c]
            work += len(x)*len(ys)
            if work > 50000000:
                raise Overflow
            x={clip(a+b) for a in x for b in ys}
            if len(x) > 500000:
                raise Overflow
        inside.append(set(map(up,x)))

    outside[d.root]={0}
    for i in d.order:
        children=d.children[i]
        if children:
            base=set(map(down[i],outside[i]))
            base={x|y for x in base for y in masks[i]}
            for c in children:
                rem=[j for j in children if j!=c]
                other=inside[rem[0]] if rem else [0]
                P=clipper([s.slack+1]*len(s.states[i]))
                work += len(base)*len(other)
                if work > 65000000:
                    raise Overflow
                outside[c]={P(x+y) for x in base for y in other}
                if len(outside[c]) > 100000:
                    raise Overflow
    return outside


def solve(s, word):
    outside = contexts(s, word)
    d=s.d
    n = len(d.public)
    shift = n+1
    names = sorted(d.qindex)
    marks = {q:1 << (n-1-j) for j,q in enumerate(names)}
    # The fifth entry is a bit offset into the size polynomial, so
    # multiplying two monomials never requires a large multiplication.
    identity = (1, 0, 1, 0, 0)

    def plus(v,t):
        count, price, w, mask, lo = v
        a, b, c, e, r = t
        if lo < r:
            a <<= r-lo
        elif lo > r:
            count <<= lo-r
            lo=r
        if b < price:
            price, w, mask = b, c, e
        elif b == price:
            w += c
            mask = max(mask, e)
        return count+a,price,w,mask,lo

    def mul(a,b):
        if a is identity:
            return b
        if b is identity:
            return a
        return a[0]*b[0], a[1]+b[1], a[2]*b[2], a[3]|b[3],a[4]+b[4]
    tables=[]
    trivial={0:[((),identity)]}
    for i, children in enumerate(d.children):
        A = len(s.states[i])
        P = len(s.moves[i])
        cap = [0]*A
        pcap=[0]*P
        rules=[[] for _ in range(P)]
        for p,budget in s.avail[i].items():
            pcap[p]=budget+1
            for a,cost in s.moves[i][p]:
                cap[a] = max(cap[a],budget-cost+1)
                rules[p].append((a,cost))
        clip=clipper(cap)
        move=transformer(rules,pcap)
        fits = [[0]*8 for _ in range(P)]
        full = (1 << len(outside[i]))-1
        for j, ext in enumerate(outside[i]):
            bit = 1<<j
            for p in range(P):
                q = s.slack - ((ext >> (5*p)) & 7)
                if q>=0:
                    fits[p][q] |= bit
        for row in fits:
            for j in range(5,-1,-1):
                row[j] |= row[j+1]
        cache, classes, rep = {}, {}, {}

        # Map each inside cost message to its accepting outside conditions
        # and one representative numerical message with that behavior.
        def message(t):
            x=clip(t)
            if x not in cache:
                y=move(x)
                if y not in classes:
                    z=0
                    for p,col in enumerate(fits):
                        z |= col[(y >> (5*p))&7]
                    classes[y]=rep.setdefault(z,(z,y))
                cache[x]=classes[y]
            return cache[x]
        qs = d.questions[i]
        local = {}
        for code in range(1 << len(qs)):
            forced = [q for j,q in enumerate(qs) if code>>j & 1]
            mask = sum(1 << q for q in forced)
            main = 0
            changes = {}
            for a, label in enumerate(s.labels[i]):
                diff = (label ^ word) & mask
                if diff:
                    main |= 7 << (5*a)
                    if not (diff & (diff-1)):
                        changes[diff] = changes.get(diff,0) | (7 << (5*a))
            if len(changes) != len(forced):
                continue
            key = (main,tuple(sorted(main^v for v in changes.values())))
            value = identity
            if forced:
                fee = sum(d.public[q]['fee'] for q in forced)
                ids = sum(marks[d.public[q]['id']] for q in forced)
                value = (1, fee, 1, ids, len(forced)*shift)
            local[key] = plus(local[key],value) if key in local else value
        lhs=tables[children[0]] if children else trivial
        rhs=tables[children[1]] if len(children)>1 else trivial
        if len(lhs)>len(rhs):
            lhs,rhs=rhs,lhs
        # Fix the opposite child's contribution. Reclassify the deletion
        # messages using only the outside conditions still possible here.
        def restrict(entries,other,need,gate,memo):
            if entries is trivial[0]:
                return {need:((),identity)}
            ans={}
            for edits,value in entries:
                active=need
                changed=[]
                for v in edits:
                    info=memo.get(v)
                    if info is None:
                        info=memo[v]=message((v+other)|gate)
                    active &= info[0]
                    if not active:
                        break
                    changed.append(info[1])
                else:
                    if active in ans:
                        v0,v1=ans[active]
                        ans[active]=(v0,plus(value,v1))
                    else:
                        ans[active]=(tuple(changed),value)
            return ans
        if len(lhs)*len(rhs) > 8000000:
            raise Overflow
        out={}
        costs={}
        for (gate,dels),base in local.items():
            memo_left={y:{} for y in rhs}
            for x,left in lhs.items():
                memo_right={}
                for y,right in rhs.items():
                    z=x+y
                    g,u=message(z|gate)
                    # Reject the unmodified set and accept each deletion.
                    need=full^g
                    if not need:
                        continue
                    localchanges=[]
                    for delgate in dels:
                        cov,edit=message(z|delgate)
                        need &= cov
                        if not need:
                            break
                        localchanges.append(edit)
                    if not need:
                        continue
                    l=restrict(left,y,need,gate,memo_left[y])
                    if not l:
                        continue
                    r=restrict(right,x,need,gate,memo_right)
                    if not r:
                        continue
                    grouped=out.setdefault(u,{})
                    for a,(ad,va) in l.items():
                        for b,(bd,vb) in r.items():
                            mask=a&b
                            if mask:
                                w=mul(base,mul(va,vb))
                                if mask in grouped:
                                    old=grouped[mask]
                                    old[1]=plus(old[1],w)
                                else:
                                    # A deletion which does not shrink the
                                    # mask cannot affect any later check.
                                    edits = set(ad+bd+tuple(localchanges))
                                    for e in edits:
                                        if e not in costs:
                                            costs[e]=classes[e][0].bit_count()
                                    edits = sorted(edits,key=costs.get)
                                    retained=[]
                                    valid=full^g
                                    for e in edits:
                                        v=valid & classes[e][0]
                                        if v!=valid:
                                            valid=v
                                            retained.append(e)
                                    grouped[mask]=[tuple(retained),w]
        tables.append({k:list(v.values()) for k,v in out.items() if v})
        outside[i] = None
        for c in children:tables[c]=None
    last=tables[-1]
    poly,price,ways,ids,offset=next(iter(last.values()))[0][1]
    poly <<= offset
    sizes = [[j,k] for j in range(n+1) if (k := (poly >> (j*shift)) & ((1<<shift)-1))]
    return dict(sizes=sizes, fee=price, ways=ways, ids=[q for q in names if ids & marks[q]])
