"""Count and unrank reciprocal links grouped by their shared answers."""
from functools import cache
from diagrams import word, pair_ranks


def same_class(base,old,new,req,d):
    prices = 0
    n = d.n
    oc,nc = base.total(old),base.total(new)
    a,b=base.ones(old),base.ones(new)
    different = {i for i in range(n) if (a[i]==oc and not b[i]) or (not a[i] and b[i]==nc)}
    key = {d.level[d.pos[name]] for name in req['fixed']}
    for price,names in req['charges']:
        members={d.level[d.pos[name]] for name in names}
        if different & members:
            prices += price
        else:
            key |= members
    return prices,key



def summed(dd, a,b,c,fn):
    """Sum a polynomial of three heading counts without building its diagram."""
    v,l,h=dd.v,dd.l,dd.h
    def descend(i,x,y,z):
        if not y or not z:
            return 0
        return rec(x,y,z) << (min(v[x],v[y],v[z])-i)
    @cache
    def rec(x,y,z):
        i=min(v[x],v[y],v[z])
        if i == dd.n:
            return fn(l[x],l[y],l[z])
        return (descend(i+1,l[x] if v[x]==i else x,l[y] if v[y]==i else y,l[z] if v[z]==i else z)
              + descend(i+1,h[x] if v[x]==i else x,h[y] if v[y]==i else y,h[z] if v[z]==i else z))
    out=descend(0,a,b,c)
    rec.cache_clear()
    return out


class Blocks:
    """Reciprocal links at the unavoidable charge form complete bipartite
    components, one for every pattern of answers that must still agree.
    """
    def __init__(self,d,dd,old,new,key):
        self.d,self.dd,self.old,self.new,self.key=d,dd,old,new,key
        self.free=set(range(d.n))-key
        self.count=dd.sum_out(old,self.free)
        count_new=dd.sum_out(new,self.free)
        self.pairs=dd.map(count_new,lambda x:x*(x-1)//2)
        self.rectangles=summed(dd,1,self.count,self.pairs,lambda _,x,y:x*(x-1)//2*y)>>len(self.free)
        self.forks=[summed(dd,1,self.count,count_new,fn)>>len(self.free)
                    for fn in (lambda _,x,y:x*y*(y-1)//2,lambda _,x,y:y*x*(x-1)//2)]

    def cursor(self):
        return Cursor(self)

    def finish(self,bits,rank):
        dd=self.dd
        assignment=dict(zip(self.d.level,bits))
        pairs=dd.eval(self.pairs,assignment)
        if not pairs or not dd.eval(self.old,assignment):
            return None
        fixed={k:assignment[k] for k in self.key}
        old=dd.fix(self.old,fixed)
        new=dd.fix(self.new,fixed)
        order=[j for j in self.d.level if j not in self.key]
        def pick(x,i):
            ans=fixed | dict(zip(order,dd.pick(x,order,i)[0]))
            return word(ans[j] for j in self.d.level)
        # b must have the same key as a and come after it.
        b,rem=divmod(rank,pairs)
        current=old
        for k,j in enumerate(order,1):
            if assignment[j]:
                b += dd.total(dd.fix(current,{j:0}))>>(len(self.key)+k)
            current=dd.fix(current,{j:assignment[j]})
        c,d=pair_ranks(dd.total(new)>>len(self.key),rem)
        return [word(bits),pick(old,b+1),pick(new,c),pick(new,d)]


class Cursor:
    def __init__(self,blocks):
        self.dd=blocks.dd
        self.subtract=self.dd.apply(lambda x,y:x-y)
        self.free=set(blocks.free)
        self.nkeys=len(blocks.key)
        self.old=blocks.old
        self.available=blocks.count
        self.pairs=blocks.pairs

    def zero_count(self,i):
        dd=self.dd
        self.low=dd.fix(self.old,{i:0})
        self.total=self.available
        self.mult=self.pairs
        self.is_key=i not in self.free
        if self.is_key:
            self.total=dd.fix(self.available,{i:0})
            self.mult=dd.fix(self.pairs,{i:0})
            self.nkeys-=1
        else:
            self.free.remove(i)
        if not self.mult or not self.low:
            self.zero=0
            return 0
        self.zero=dd.sum_out(self.low,self.free)
        # Of D old statements still at or above the current prefix, E have
        # that prefix followed by zero. C(D,2)-C(D-E,2) pairs start there.
        return summed(dd,self.total,self.zero,self.mult,
                      lambda d,e,g:e*(2*d-1-e)//2*g)>>(dd.n-self.nkeys)

    def take(self,i,b):
        if b:
            self.old=self.dd.fix(self.old,{i:1})
            if self.is_key:
                self.available=self.dd.fix(self.available,{i:1})
                self.pairs=self.dd.fix(self.pairs,{i:1})
            elif self.zero:
                self.available=self.subtract(self.available,self.zero)
        else:
            self.old=self.low
            self.available,self.pairs=self.total,self.mult
