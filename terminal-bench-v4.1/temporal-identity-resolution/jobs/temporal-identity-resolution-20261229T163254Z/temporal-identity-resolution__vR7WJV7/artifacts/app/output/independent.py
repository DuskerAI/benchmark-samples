"""Reserve products when dispatch is the only coupling between futures."""
from diagrams import DD, pair_ranks, word


def independent(d,futures,req):
    W = len(futures)
    pinned = {}
    for r in req['pins']:
        common = set.intersection(*(set(f.domains[r]) for f in futures))
        if not common:
            return dict(fronts=[],capacity=[],changes=[0]*(1<<W),picks=[None]*len(req['tickets']))
        if len(common)>1:
            return None
        pinned[r] = common.pop()
    for signals in req['channels'].values():
        observations = {tuple(readings[w] for g,b,readings in signals if g is None) for w in range(W)}
        if len(observations) < W:
            return None
    heads = {d.pos[name] for name in req['dispatch']}
    headings = [j for j in d.level if d.order[j] in heads]
    tail = [j for j in d.level if d.order[j] not in heads]
    remove = set(tail)
    dd = DD(d.n)
    cost_tables, dimensions = [],[]
    for f in futures:
        items = f.public_items(d.level)
        for r,owner in pinned.items():
            i,k = d.row_info[r]
            for s,st in enumerate(f.states[i]):
                if st[k] != owner:
                    items[i][s] = None
        levels = f.release(dd,items)
        cost_tables.append(levels)
        prior = 0
        distribution = []
        for k,cur in enumerate(levels):
            if cur != prior:
                distribution.append((k,dd.sum_out(dd.diff(cur,prior),remove)))
                prior = cur
        dimensions.append((dd.sum_out(prior,remove),distribution))
    times = dd.apply(lambda a,b:a*b, sym=True, zero=0, one=1)
    fronts = []
    def walk(w,x,vec):
        if x:
            if w == W:
                fronts.append(((vec,),dd.total(x)>>len(tail)))
            else:
                for k,root in dimensions[w][1]:
                    walk(w+1,times(x,root),vec+(k,))
    walk(0,1,())
    multipliers = [1]
    for count,dist in dimensions:
        diff = dd.map(count,lambda c:c*(c-1))
        multipliers = [times(x,r) for r in (count,diff) for x in multipliers]
    cap = multipliers[0]
    changes = [0]+[dd.total(x)>>(len(tail)+1) for x in multipliers[1:]]
    capacity = sorted((x,c>>len(tail)) for x,c in dd.hist(cap).items() if x)
    def ticket(q):
        candidates = dd.map(cap,lambda x:int(x>0 and q['low'] <= x <= q['high']))
        sel = dd.pick(candidates,headings,q['index'])
        if sel is None:
            return None
        fixed = dict(zip(headings,sel[0]))
        count = dd.eval(cap,fixed)
        ranks = pair_ranks(count,q['alternate'])
        backup = None
        if ranks is not None:
            backup = []
            parts = [(dd.eval(dim[0],fixed),dd.fix(table[-1],fixed))
                     for dim,table in zip(dimensions,cost_tables)]
            for rank in ranks:
                book,vec = [],[]
                for w in reversed(range(W)):
                    size, choices = parts[w]
                    rank,i = divmod(rank,size)
                    bits = dd.pick(choices,tail,i)[0]
                    vals = fixed | dict(zip(tail,bits))
                    book.append(word(vals[j] for j in d.level))
                    vec.append(next(k for k,z in enumerate(cost_tables[w]) if dd.eval(z,vals)))
                backup.append(dict(book=book[::-1],front=[vec[::-1]]))
        return dict(heading=word(sel[0]),count=count,backup=backup)
    return dict(fronts=fronts,capacity=capacity,changes=changes,picks=[ticket(q) for q in req['tickets']])
