"""Reciprocal nominations and ranked, unoriented four-cycles."""
from collections import defaultdict
from functools import cache
from math import comb
import gc

from diagram import DD, pair_ranks


class Pairs:
    """A level consumes one bit on each side, in 00,01,10,11 order.

    Nonzero paths have full length. Terminal -w has weight w. This also
    represents integer matrices such as the common-neighbor counts.
    """
    def __init__(self):
        self.edges = [(0,0,0,0)]
        self.unique = {self.edges[0]:0}
        self.sums = {}
        self.totals = {}

    def node(self, edges):
        t = self.unique.get(edges)
        if t is None:
            t = len(self.edges)
            self.unique[edges] = t
            self.edges.append(edges)
        return t

    def plus(self, a, b):
        if a <= 0 or b <= 0:
            return a+b
        if a > b:
            a,b = b,a
        key = (a,b)
        u = self.sums.get(key)
        if u is None:
            u = self.node(tuple(self.plus(x,y) for x,y in zip(self.edges[a],self.edges[b])))
            self.sums[key] = u
        return u

    def totals_pair(self, t):
        """Sum of entries and sum along the diagonal."""
        if t <= 0:
            return -t,-t
        val = self.totals.get(t)
        if val is None:
            a,b,c,d = self.edges[t]
            x,l = self.totals_pair(a)
            y,h = self.totals_pair(d)
            val = (x+y+self.totals_pair(b)[0]+self.totals_pair(c)[0],l+h)
            self.totals[t] = val
        return val

    def hist(self, t, n):
        mass = {t:1} if t else {}
        for _ in range(n):
            nxt = defaultdict(int)
            for x,c in mass.items():
                for y in self.edges[x]:
                    if y:
                        nxt[y] += c
            mass = nxt
        return {-k:v for k,v in mass.items()}

    def row(self, t, fixed, dd):
        @cache
        def rec(u, v):
            if u<=0:
                return dd.terminal(-u)
            j = fixed[v]*2
            edges = self.edges[u]
            return dd.node(v,rec(edges[j],v+1),rec(edges[j+1],v+1))
        r = rec(t, 0)
        rec.cache_clear()
        return r

    def projection(self, t, dd):
        either = dd.either()

        @cache
        def rec(u, v):
            if u <= 0:
                return (-u,-u)
            (a,e),(b,f),(c,g),(d,h) = [rec(x,v+1) for x in self.edges[u]]
            return (dd.node(v,either(a,b),either(c,d)),
                    dd.node(v,either(e,g),either(f,h)))
        res = rec(t,0)
        either.clear()
        rec.cache_clear()
        return res

    def flip_counts(self, t, n):
        out = []
        mass = {t:1} if t else {}
        for _ in range(n):
            total = 0
            nxt = defaultdict(int)
            for u,c in mass.items():
                a,b,x,y = self.edges[u]
                total += c*(self.totals_pair(b)[0]+self.totals_pair(x)[0])
                for v in (a,b,x,y):
                    if v:
                        nxt[v] += c
            out.append(total)
            mass = nxt
        return out


def charge_model(d, request):
    n = len(d.order)
    limit = request['limit']
    fixed = {d.lev[d.qindex[q]] for q in request['fixed']}
    bundles = defaultdict(int)
    for price,ids in request['charges']:
        levels = frozenset(d.lev[d.qindex[q]] for q in ids) - fixed
        if levels:
            bundles[levels] += price
    weights = [0]*n
    for vs,fee in bundles.items():
        for v in vs:
            weights[v] += fee
    fixed |= {v for v in range(n) if weights[v]>limit}
    use = [0]*n
    fees = []
    for vs,fee in bundles.items():
        if vs-fixed:
            for v in vs-fixed:
                use[v] |= 1<<len(fees)
            fees.append(fee)
    future = [0]*(n+1)
    for v in reversed(range(n)):
        future[v] = future[v+1] | use[v]

    @cache
    def bill(mask):
        cost = 0
        while mask:
            u = mask & -mask
            cost += fees[u.bit_length()-1]
            mask ^= u
        return cost
    return limit, fixed, use, future, bill


def nominations(dd, old, new, model):
    limit, fixed, use, future, bill = model
    n = dd.n
    tab = Pairs()
    var, lo, hi = dd.var,dd.lo,dd.hi
    # Each endpoint stores 2*price+1 if unique, 2*price+2 in a tie.
    def tie(x,y):
        if (x-1)//2 == (y-1)//2:
            return ((x-1) | 1)+1
        return min(x,y)
    cheapest = dd.binary(tie,neutral=0)

    @cache
    def visit(v, a, b, paid, price):
        if not a or not b:
            return 0,0,0
        if v == n:
            code = dd.terminal(2*price+1)
            return -price-1,code,code
        al,ah = (lo[a],hi[a]) if var[a]==v else (a,a)
        bl,bh = (lo[b],hi[b]) if var[b]==v else (b,b)
        rest = paid & future[v+1]
        aa,x0,y0 = visit(v+1,al,bl,rest,price)
        bb,x3,y3 = visit(v+1,ah,bh,rest,price)
        p = price+bill(use[v] & ~paid)
        if v not in fixed and p <= limit:
            paid2 = (paid | use[v]) & future[v+1]
            ab,x1,y1 = visit(v+1,al,bh,paid2,p)
            ba,x2,y2 = visit(v+1,ah,bl,paid2,p)
        else:
            ab = ba = x1 = x2 = y1 = y2 = 0
        rel = tab.node((aa,ab,ba,bb))
        x = dd.node(v,cheapest(x0,x1),cheapest(x2,x3))
        y = dd.node(v,cheapest(y0,y2),cheapest(y1,y3))
        return rel,x,y

    root, x, y = visit(0,old,new,0,0)
    visit.cache_clear()
    cheapest.clear()
    rows = [[p,0,0,0,0] for p in range(limit+1)]
    for j,t in enumerate((x,y),1):
        for code,m in dd.histogram(t).items():
            if code:
                rows[(code-1)//2][j] += m

    @cache
    def filter_edges(t, a, b, v):
        if not t or not a or not b:
            return 0
        if t<0:
            chosen = -2*t-1
            if (lo[a]-1)//2 != -t-1 or (lo[b]-1)//2 != -t-1:
                return 0
            return -chosen - int(lo[a] == chosen == lo[b])
        al,ah = (lo[a],hi[a]) if var[a]==v else (a,a)
        bl,bh = (lo[b],hi[b]) if var[b]==v else (b,b)
        i,j,k,l = tab.edges[t]
        return tab.node((filter_edges(i,al,bl,v+1),filter_edges(j,al,bh,v+1),
                         filter_edges(k,ah,bl,v+1),filter_edges(l,ah,bh,v+1)))

    chosen = filter_edges(root,x,y,0)
    filter_edges.cache_clear()
    for code,count in tab.hist(chosen,n).items():
        row = rows[(code-1)//2]
        row[3] += count
        if not code%2:
            row[4] += count
    # Isolate the two Boolean relations from the temporary cost functions.
    rel = Pairs()

    @cache
    def copy(t):
        if t<=0:
            return (-1 if t else 0), (-1 if t and t%2==0 else 0)
        children = [copy(x) for x in tab.edges[t]]
        return tuple(rel.node(c) for c in zip(*children))

    links, approved = copy(chosen)
    copy.cache_clear()
    return rel,links,approved,[row for row in rows if row[1] or row[2]]


def squares(rel, links):
    """Form G = R R^T, then D[a,b] = choose(G[a,b],2)."""
    products = Pairs()
    plus = products.plus

    @cache
    def common(a,b):
        if not a or not b:
            return 0
        if a<0:
            return -1
        al,ah,bl,bh = rel.edges[a]
        cl,ch,dl,dh = rel.edges[b]
        return products.node((plus(common(al,cl),common(ah,ch)),
                              plus(common(al,dl),common(ah,dh)),
                              plus(common(bl,cl),common(bh,ch)),
                              plus(common(bl,dl),common(bh,dh))))

    g = common(links,links)
    common.cache_clear()
    products.sums.clear()
    all_paths, diagonal = products.totals_pair(g)
    pair = Pairs()

    @cache
    def transform(t):
        if t<=0:
            return -comb(-t,2)
        return pair.node(tuple(transform(c) for c in products.edges[t]))

    root = transform(g)
    transform.cache_clear()
    total, old_forks = pair.totals_pair(root)
    return pair, root, [old_forks,(all_paths-diagonal)//2], (total-old_forks)//2


def old_pair(matrix, root, order, rank):
    """Unrank a<b with weight D[a,b], independent of internal level order.

    q contains both strings still sharing a prefix. h is diagonal and
    stores, per first string, the mass with an already larger second prefix.
    """
    q, h = root, 0
    remaining = list(range(len(order)))
    first = [0]*len(order)
    # Temporary nodes only depend on levels still to be decided.
    tmp = Pairs()
    # Work on a copy as the matrix itself can serve several tickets.
    tmp.edges = matrix.edges.copy()
    tmp.unique = matrix.unique.copy()
    tmp.totals = matrix.totals.copy()

    @cache
    def row_sums(t):
        if t <= 0:
            return t
        a,b,c,d = tmp.edges[t]
        return tmp.node((tmp.plus(row_sums(a),row_sums(b)),0,0,
                         tmp.plus(row_sums(c),row_sums(d))))

    for v in order:
        k = remaining.index(v)
        remaining.pop(k)

        @cache
        def fix(u, depth, bitpair):
            if not u:
                return 0
            if depth==0:
                return tmp.edges[u][bitpair]
            return tmp.node(tuple(fix(x,depth-1,bitpair) for x in tmp.edges[u]))

        high = fix(q,k,3)
        hh = fix(h,k,3)
        allq, diag = tmp.totals_pair(q)
        allh, dh = tmp.totals_pair(high)
        low_count = ((allq-diag-allh+dh)//2 + tmp.totals_pair(h)[0]
                     - tmp.totals_pair(hh)[0])
        if rank < low_count:
            h = tmp.plus(fix(h,k,0),row_sums(fix(q,k,1)))
            q = fix(q,k,0)
        else:
            q, h = high, hh
            first[v] = 1
            rank -= low_count
        fix.cache_clear()
    row_sums.cache_clear()
    # The larger second strings are a suffix of the full row.
    mgr = DD(len(order))
    row = matrix.row(root, first, mgr)
    rank += mgr.counter()(row) - tmp.totals_pair(h)[0]
    second, rank = mgr.unrank(row,rank,order)
    return first,second,rank


def cheapest_links(dd,old,new,model,count):
    limit,fixed,use,_,_ = model
    if fixed:
        # Forget the changeable bits before comparing fixed signatures.
        either = dd.either()
        @cache
        def project(t):
            if t<=1:
                return t
            v = dd.var[t]
            a,b = project(dd.lo[t]),project(dd.hi[t])
            return dd.node(v,a,b) if v in fixed else either(a,b)
        both = dd.both()
        old,new = both(old,project(new)),both(new,project(old))
        both.clear()
        either.clear()
        project.cache_clear()
    if not old or not new:
        return Pairs(),0,0,[]
    # Increasing the price limit cannot change an existing nomination
    # when the entire cheapest band has already been processed.
    if limit>2 and dd.n>20:
        bounds = [1,2,4,8]
        if any(not m and i not in fixed for i,m in enumerate(use)):
            bounds.insert(0,0)
        totals = [count(old),count(new)]
        for cap in bounds:
            if cap>=limit:
                break
            result = nominations(dd,old,new,(cap,*model[1:]))
            if all(sum(row[i] for row in result[-1])==totals[i-1] for i in (1,2)):
                return result
            del result
    return nominations(dd,old,new,model)


def migration(d, dd, old, new):
    req = d.data['migration']
    model = charge_model(d,req)
    order = d.lev
    n = len(order)

    def word(bits):
        return ''.join(str(bits[v]) for v in order)

    result = []
    repeat = False
    for pair_rank,rect_rank in req['tickets']:
        if not repeat:
            count = dd.counter()
            pool = [count(old),count(new)]
            rel,links,approved,bands = cheapest_links(dd,old,new,model,count)
            oldgone,newgone = rel.projection(approved, dd)
            gone = count(oldgone)
            repeat = not gone
            change = rel.flip_counts(approved,n)
            flips = [change[v] for v in order]
            if not links or links==approved:
                forks,rects = [0,0],0
            else:
                mat,root,forks,rects = squares(rel,links)
        pair = rect = None
        if pair_rank<gone:
            first = dd.unrank(oldgone,pair_rank,order)[0]
            last = rel.row(approved,first,dd)
            second = dd.unrank(last,0,order)[0]
            pair = [word(first),word(second)]
        if rect_rank<rects:
            a,b,idx = old_pair(mat,root,order,rect_rank)
            common = dd.both()(rel.row(links,a,dd),rel.row(links,b,dd))
            ranks = pair_ranks(count(common),idx)
            rect = [word(a),word(b)] + [word(dd.unrank(common,j,order)[0]) for j in ranks]
        result.append(dict(pool=pool,bands=bands,forks=forks,rectangles=rects,
                           pair=pair,rectangle=rect,flips=flips))
        if not repeat:
            diff = dd.minus()
            dd, (old,new) = dd.compact([diff(old,oldgone),diff(new,newgone)])
            diff.cache_clear()
            gc.collect()
    return result
