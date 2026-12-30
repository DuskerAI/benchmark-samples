"""Books of contingent answers, with shared dispatch bits and owner pins."""
from collections import defaultdict
from functools import cache
from itertools import product

from diagram import DD, pair_ranks


def pareto(a, b):
    out = []
    for candidate in sorted(set(a).union(b)):
        if not any(all(x<=y for x,y in zip(other, candidate)) for other in out):
            out.append(candidate)
    return tuple(out)


def book_diagram(futures, req):
    d = futures[0].d
    W = len(futures)
    dispatch = {d.qindex[q] for q in req['dispatch']}
    pins = set(req['pins'])
    # Channel variables are shared by futures which even the complete
    # collection of signals couldn't distinguish. Other equalities will be
    # imposed conditionally on the dispatch bits.
    position = [[None]*len(d.order) for _ in futures]
    levels = [[] for _ in futures]
    labels = [[] for _ in futures]
    newlevel = []
    changes = []
    constraints = []
    for i, group in enumerate(d.q):
        pi = [j for j,r in enumerate(d.r[i]) if r in pins]
        possible = None
        for s in futures:
            observed = {tuple(st[j] for j in pi) for st in s.states[i]}
            possible = observed if possible is None else possible & observed
        code = {a:j for j,a in enumerate(sorted(possible))}
        pvars = list(range(len(newlevel),len(newlevel)+max(0,(len(code)-1).bit_length())))
        newlevel.extend([None]*len(pvars))
        head = [q for q in group if q in dispatch]
        other = [q for q in group if q not in dispatch]
        for q in head:
            for w in range(W):
                position[w][q] = len(newlevel)
            newlevel.append(len(changes))
            changes.append(0)
        for q in other:
            sigs = req['channels'][d.questions[q]]
            classes = {}
            for w in range(W):
                readings = tuple(s[2][w] for s in sigs)
                if readings not in classes:
                    classes[readings] = len(newlevel)
                    newlevel.append(len(changes))
                    changes.append(0)
                v = position[w][q] = classes[readings]
                changes[newlevel[v]] |= 1 << w
            if len(classes)>1 and any(g is not None for g,_,_ in sigs):
                constraints.append((q, sigs))
        permutation = [len(group)-1-group.index(q) for q in head+other]
        for w,s in enumerate(futures):
            levels[w].append(pvars + [position[w][q] for q in head+other])
            symbols = []
            for j,st in enumerate(s.states[i]):
                key = tuple(st[k] for k in pi)
                sym = code.get(key)
                if sym is not None:
                    for k in permutation:
                        sym = (sym << 1) | ((s.bits[i][j] >> k) & 1)
                symbols.append(sym)
            labels[w].append(symbols)

    src = DD(len(newlevel))
    both = src.both()
    lawful = 1
    for q, signals in reversed(constraints):
        gates = sorted({g for g,_,_ in signals if g is not None},
                       key=lambda g: position[0][d.qindex[g]])
        qvars = sorted({p[q] for p in position})

        def by_gate(fixed):
            if len(fixed) < len(gates):
                g = gates[len(fixed)]
                return src.node(position[0][d.qindex[g]],
                                by_gate({**fixed,g:0}), by_gate({**fixed,g:1}))
            groups = {}
            for w,p in enumerate(position):
                pattern = tuple(reads[w] for g,bit,reads in signals
                                if g is None or fixed[g] == bit)
                groups.setdefault(pattern,set()).add(p[q])
            eq = 1
            for vs in groups.values():
                if len(vs) < 2:
                    continue
                zero = one = 1
                for v in sorted(vs,reverse=True):
                    zero, one = src.node(v,zero,0), src.node(v,0,one)
                eq = both(eq, src.either()(zero,one))
            return eq

        lawful = both(lawful, by_gate({}))
    both.clear()
    roots = [s.compile(src,levels[w],labels[w]) for w,s in enumerate(futures)]
    mgr = DD(len(changes))
    merge = mgr.binary(pareto, neutral=0, idem=True)
    var,lo,hi = src.var,src.lo,src.hi

    @cache
    def join(state):
        if 0 in state:
            return 0
        v = min(map(var.__getitem__, state))
        if v == src.n:
            front = (tuple(lo[x]-1 for x in state[:-1]),)
            return mgr.terminal(front)
        l = join(tuple(lo[t] if var[t]==v else t for t in state))
        h = join(tuple(hi[t] if var[t]==v else t for t in state))
        if newlevel[v] is None:
            # Existentially eliminate a common pin only after all histories
            # use that same assignment.
            return merge(l,h)
        return mgr.node(newlevel[v],l,h)

    root = join((*roots,lawful))
    join.cache_clear()
    merge.clear()
    book_vars = [[newlevel[v] for v in p] for p in position]
    return mgr, root, changes, book_vars


def difference_counts(mgr, support, masks, W, capacity):
    # First count all ordered pairs whose changes are confined to each
    # subset. Invert this subset sum and remove orientation and the diagonal.
    n = len(masks)
    size = 1 << W
    result = [0] * size
    result[0] = sum(c*m for c,m in capacity)
    result[-1] = sum(c*c*m for c,m in capacity)
    if result[0] == result[-1]:
        return [0]*size
    var,lo,hi = mgr.var,mgr.lo,mgr.hi
    memo = {}
    for mask in range(1,size-1):
        flags = tuple(bool(m) and (m & mask)==m for m in masks)
        if flags in memo:
            result[mask] = memo[flags]
            continue
        if not any(flags):
            result[mask] = result[0]
            continue
        # Sweep pairs of residual languages. Order them canonically as the
        # continuations have a symmetric contribution to the total.
        mass = {(support,support):1}
        for v in range(n):
            out = defaultdict(int)
            indep = flags[v]
            for (a,b),count in mass.items():
                al,ah = (lo[a],hi[a]) if var[a]==v else (a,a)
                bl,bh = (lo[b],hi[b]) if var[b]==v else (b,b)
                if al and bl:
                    out[(al,bl) if al<=bl else (bl,al)] += count
                if ah and bh:
                    out[(ah,bh) if ah<=bh else (bh,ah)] += count
                if indep:
                    if al and bh:
                        out[(al,bh) if al<=bh else (bh,al)] += count
                    if ah and bl:
                        out[(ah,bl) if ah<=bl else (bl,ah)] += count
            mass = out
        result[mask] = memo[flags] = sum(mass.values())
    for w in range(W):
        for i in range(size):
            if i & (1<<w):
                result[i] -= result[i^(1<<w)]
    result[0] = 0
    return [x//2 for x in result]


def reserve(futures, req):
    factored = independent(futures,req)
    if factored is not None:
        return factored
    mgr, root, masks, book_vars = book_diagram(futures, req)
    W = len(futures)
    if not root:
        return dict(fronts=[],capacity=[],changes=[0]*(1<<W),picks=[None]*len(req['tickets']))
    fronts = sorted((a,n) for a,n in mgr.histogram(root).items() if a)
    support = mgr.mapper(lambda f: int(bool(f)))(root)
    nonhead = {v for v,m in enumerate(masks) if m}
    head_order = [v for v in book_vars[0] if v not in nonhead]
    book_order = list(dict.fromkeys(v for levels in book_vars for v in levels if v in nonhead))
    sizes = mgr.abstract_sum(support, nonhead)
    capacity = sorted((m,n) for m,n in mgr.histogram(sizes,set(head_order)).items() if m)
    changes = difference_counts(mgr,support,masks,W,capacity)

    @cache
    def pick(low,high,idx,alternate):
        good = mgr.mapper(lambda n: int(n > 0 and low<=n<=high))(sizes)
        selection = mgr.unrank(good, idx, head_order)
        if selection is None:
            return None
        vals = selection[0]
        heading = ''.join(str(vals[v]) for v in head_order)
        count = mgr.value(sizes,vals)
        ranks = pair_ranks(count,alternate)
        backup = None
        if ranks:
            fixed = {v: vals[v] for v in head_order}
            books = mgr.restrict(support,fixed)
            backup = []
            for rank in ranks:
                bits = mgr.unrank(books,rank,book_order)[0]
                for v,bit in fixed.items():
                    bits[v] = bit
                book = [''.join(str(bits[v]) for v in levels) for levels in book_vars]
                backup.append(dict(book=book,front=mgr.value(root,bits)))
        return dict(heading=heading,count=count,backup=backup)

    picks = [pick(t['low'],t['high'],t['index'],t['alternate']) for t in req['tickets']]
    return dict(fronts=fronts,capacity=capacity,changes=changes,picks=picks)


def independent(futures, req):
    """Factor a book into independent scenario choices given shared answers.

    This case includes questions whose signals never distinguish any
    scenarios. They are shared but do not appear in the dispatch heading.
    """
    from math import prod
    from collections import Counter
    d = futures[0].d
    W = len(futures)
    fixed = {}
    for r in req['pins']:
        choices = set.intersection(*(set(s.domains[r]) for s in futures))
        if not choices:
            return dict(fronts=[],capacity=[],changes=[0]*(1<<W),picks=[None]*len(req['tickets']))
        if len(choices)>1:
            return None
        fixed[r] = choices.pop()
    heading = {d.lev[d.qindex[q]] for q in req['dispatch']}
    shared = set(heading)
    for q, signals in req['channels'].items():
        if all(len(set(readings))<=1 for _,_,readings in signals):
            shared.add(d.lev[d.qindex[q]])
            continue
        gates = list({g for g,_,_ in signals if g is not None})
        for vals in product((0,1),repeat=len(gates)):
            bits = dict(zip(gates,vals))
            seen = {tuple(reads[w] for g,b,reads in signals if g is None or bits[g]==b)
                    for w in range(W)}
            if len(seen)!=W:
                return None
    head_order = [v for v in d.lev if v in heading]
    hidden = shared-heading
    free = set(d.lev)-shared
    free_order = [v for v in d.lev if v in free]
    first_order = [v for v in d.lev if v not in heading]
    dd = DD(len(d.order))
    support = []
    roots = []
    cells = 1
    multiply = dd.binary(lambda a,b:a*b,zero=True,neutral=1)
    for s in futures:
        labels = []
        for i,rows in enumerate(d.r):
            labels.append([s.bits[i][k] if all(r not in fixed or fixed[r]==x
                           for r,x in zip(rows,st)) else None
                           for k,st in enumerate(s.states[i])])
        root = s.compile(dd,labels=labels)
        roots.append(root)
        support.append(dd.mapper(lambda a:int(bool(a)))(root))
        # Exact counts by excess for each assignment of shared bits.
        dist = 0
        for k in range(s.slack+1):
            yes = dd.mapper(lambda a:int(a==k+1))(root)
            if yes:
                count = dd.abstract_sum(yes,free)
                def extend(a,b):
                    return (a or ())+((k,b),) if b else a
                dist = dd.binary(extend,sym=False)(dist,count)
        def append(a,b):
            return (() if a==1 else a)+(b,)
        cells = dd.binary(append,zero=True,sym=False)(cells,dist)
    fronts = Counter()
    changes = [0]*(1<<W)
    pairs_same = 0
    for group,nh in dd.histogram(cells,shared).items():
        if not group:
            continue
        for combo in product(*group):
            vector = tuple(a for a,_ in combo)
            fronts[vector] += nh*prod(c for _,c in combo)
        counts = [sum(c for _,c in col) for col in group]
        total = prod(counts)
        pairs_same += nh*total*(total-1)//2
        for mask in range(1,1<<W):
            changes[mask] += nh*total*prod(counts[w]-1 for w in range(W) if mask>>w&1)//2
    later = dd.mapper(lambda a:prod(sum(n for _,n in col) for col in a[1:]) if a else 0)(cells)
    size = dd.mapper(lambda a:prod(sum(n for _,n in col) for col in a) if a else 0)(cells)
    sizes = dd.abstract_sum(size,hidden) if hidden else size
    capacity = sorted((c,n) for c,n in dd.histogram(sizes,heading).items() if c)
    changes[-1] += sum(n*c*(c-1)//2 for c,n in capacity)-pairs_same
    weighted = multiply(support[0],later)

    def book(first,rank,dispatch):
        bits,rank = dd.unrank(first,rank,first_order)
        for v,b in dispatch.items():
            bits[v] = b
        out = [''.join(str(bits[v]) for v in d.lev)]
        front = [dd.value(roots[0],bits)-1]
        same = {v:bits[v] for v in shared}
        group = dd.value(cells,bits)
        stride = dd.value(later,bits)
        for w in range(1,W):
            stride //= sum(c for _,c in group[w])
            j,rank = divmod(rank,stride)
            bits = dd.unrank(dd.restrict(support[w],same),j,free_order)[0]
            for v,b in same.items():
                bits[v] = b
            out.append(''.join(str(bits[v]) for v in d.lev))
            front.append(dd.value(roots[w],bits)-1)
        return dict(book=out,front=(tuple(front),))

    def pick(ticket):
        good = dd.mapper(lambda x: int(x and ticket['low']<=x<=ticket['high']))(sizes)
        ans = dd.unrank(good,ticket['index'],head_order)
        if ans is None:
            return None
        bits = ans[0]
        count = dd.value(sizes,bits)
        text = ''.join(str(bits[v]) for v in head_order)
        ranks = pair_ranks(count,ticket['alternate'])
        backup = None
        if ranks:
            dispatch = {v:bits[v] for v in head_order}
            first = dd.restrict(weighted,dispatch)
            backup = [book(first,k,dispatch) for k in ranks]
        return dict(heading=text,count=count,backup=backup)

    return dict(fronts=[((v,),n) for v,n in sorted(fronts.items())],capacity=capacity,
                changes=changes,picks=list(map(pick,req['tickets'])))
