"""Choose decision diagram variable orders with small live separators."""
import math
import random


def arrange(initial, interactions):
    """Minimize bundles split by a prefix. Neither the public rank order nor
    the output keys depend on this internal ordering."""
    n = len(initial)
    if n<5:
        return initial
    vertex = {name:j for j,name in enumerate(initial)}
    links = [0]*n
    pos = 0
    for group in interactions:
        if len(group)>1:
            for x in group:
                links[vertex[x]] |= 1<<pos
            pos += 1
    if pos<2:
        return initial

    def assess(seq):
        live = [0]*(n+1)
        for i in range(n-1,-1,-1):
            live[i] = live[i+1] | links[seq[i]]
        used = peak = cost = 0
        for i,x in enumerate(seq):
            used |= links[x]
            cut = (used & live[i+1]).bit_count()
            peak = max(peak,cut)
            cost += 1<<cut
        return peak,cost

    order = list(range(n))
    score = assess(order)
    if score[0] <= 2:
        return initial
    rng = random.Random(8146)
    best,answer = score[1],order
    for restart in range(9 if n<=100 else 4):
        if restart==0:
            seq = order.copy()
        elif restart%3==0:
            seq = answer.copy()
        else:
            # Greedily close active hyperedges, starting from several ends.
            remaining = list(range(n))
            rng.shuffle(remaining)
            active = 0
            seq = []
            while remaining:
                if not active and not seq:
                    x = remaining[0]
                else:
                    x = min(remaining,key=lambda u:(
                        (links[u] & ~active).bit_count()-(links[u]&active).bit_count(),
                        -links[u].bit_count()))
                seq.append(x)
                active |= links[x]
                remaining.remove(x)
        val = assess(seq)[1]
        iters = 1800 if n<=110 else 600
        for step in range(iters):
            a,b = rng.randrange(n),rng.randrange(n)
            if a==b:
                continue
            alt = seq.copy()
            if rng.random()<.5:
                alt.insert(b,alt.pop(a))
            else:
                a,b = min(a,b),max(a,b)+1
                alt[a:b] = reversed(alt[a:b])
            cand = assess(alt)[1]
            temp = .18*(1-step/iters)**3
            if cand<=val or (cand<32*val and cand/val < 1-temp*math.log(rng.random()+1.e-30)):
                val,seq = cand,alt
                if val<best:
                    best,answer = val,seq
    if best*9 >= score[1]*5:
        return initial
    return [initial[i] for i in answer]
