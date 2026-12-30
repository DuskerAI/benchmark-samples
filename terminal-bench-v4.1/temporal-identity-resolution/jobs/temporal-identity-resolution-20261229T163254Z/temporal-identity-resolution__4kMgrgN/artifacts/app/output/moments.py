"""Second moments of projections without materializing every multiplicity."""
from math import gcd
from functools import lru_cache


def squares(d, root, keep):
    """Count ordered pairs of assignments agreeing on the retained variables.

    The projected count function has integer edge weights. Factoring out
    the common divisor on every pair of edges shares proportional suffixes.
    Only its sum of squares is needed, so each node also stores this sum.
    """
    n = len(keep)
    var = [n]
    arcs = [None]
    moment = [1]
    unique = [{} for _ in keep]
    empty = (0,0)
    pos = {v:i for i,v in enumerate(keep)}
    omitted = [0]
    for i in range(d.n):
        omitted.append(omitted[-1]+int(i not in pos))

    def node(i, a, b):
        if a == b:
            return a
        x, m = a
        y, v = b
        g = gcd(m, v)
        if g > 1:
            m //= g
            v //= g
        table = unique[i]
        key = (x,m,y,v)
        t = table.get(key)
        if t is None:
            t = table[key] = len(var)
            var.append(i)
            arcs.append(key)
            moment.append(((moment[x]*m*m) << (var[x]-i-1)) +
                          ((moment[y]*v*v) << (var[y]-i-1)))
        return t,g

    def plus(x, m, y, v):
        if not m:
            return y,v
        if not v:
            return x,m
        if x == y:
            return x,m+v
        g = gcd(m,v)
        if x > y:
            x,m,y,v = y,v,x,m
        t,w = add(x,m//g,y,v//g)
        return t,w*g

    @lru_cache(500000)
    def add(x, m, y, v):
        i = min(var[x],var[y])
        if var[x] == i:
            a, u, b, w = arcs[x]
            u *= m
            w *= m
        else:
            a,u,b,w = x,m,x,m
        if var[y] == i:
            c, p, e, q = arcs[y]
            p *= v
            q *= v
        else:
            c,p,e,q = y,v,y,v
        return node(i,plus(a,u,c,p),plus(b,w,e,q))

    memo = {}
    def rec(u, i):
        if not u:
            return empty
        if u < 0:
            return 0,1 << (omitted[-1]-omitted[i])
        j = d.var[u]
        if u not in memo:
            a = rec(d.low[u], j+1)
            b = rec(d.high[u], j+1)
            memo[u] = node(pos[j],a,b) if j in pos else plus(*a,*b)
        x, m = memo[u]
        return x,m << (omitted[j]-omitted[i])
    t,v = rec(root,0)
    ans = (moment[t]*v*v) << var[t]
    add.cache_clear()
    unique.clear()
    memo.clear()
    arcs.clear()
    moment.clear()
    var.clear()
    return ans
