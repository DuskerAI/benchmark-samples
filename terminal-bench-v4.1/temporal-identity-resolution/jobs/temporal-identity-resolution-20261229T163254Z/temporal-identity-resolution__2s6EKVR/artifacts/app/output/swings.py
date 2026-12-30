"""Wide review diagrams. Propagate paired cofactors one variable at a time."""
import numpy as np
from numba import njit

# 80 providers fit in two limbs. For products use residues modulo 2**64
# and 65521. Their product exceeds every coefficient in the output.
P = np.uint64(65521)
R = np.uint64((1<<64)%65521)


@njit(inline='always')
def intern(a, b, lookup, pairs, count, size):
    if a > b:
        a, b = b, a
    if a == b or a == 0:
        return a, count
    if a == 1:
        return b, count
    mask = len(lookup)-1
    i = ((a*317126171)^(b*1376019119))&mask
    while lookup[i]:
        j = lookup[i]-1
        if pairs[j, 0] == a and pairs[j, 1] == b:
            return size+j, count
        i = (i+1)&mask
    pairs[count, 0] = a
    pairs[count, 1] = b
    lookup[i] = count+1
    return size+count, count+1


@njit
def extend(single, prior, size):
    # State (a,b) means both suffix functions must return true.
    top = 2*len(prior)+len(single)
    slots = 16
    while slots*2 < top*3:
        slots *= 2
    lookup = np.zeros(slots, np.int32)
    pairs = np.empty((top, 2), np.int32)
    arcs = np.empty((len(single)+len(prior), 2), np.int32)
    arcs[:len(single), :] = single
    common = np.empty(len(single), np.int32)
    used = 0
    for i in range(len(single)):
        common[i], used = intern(single[i, 0], single[i, 1], lookup, pairs, used, size)
    for i in range(len(prior)):
        a, b = prior[i, 0], prior[i, 1]
        for p in range(2):
            arcs[len(single)+i, p], used = intern(single[a, p], single[b, p], lookup, pairs, used, size)
    return arcs, common, pairs[:used].copy()


@njit
def prefix(arcs, size, lo, mod):
    k = lo.shape[1]
    x = np.zeros((size, k+1), np.uint64)
    y = np.zeros((size, k+1), np.uint16)
    for i in range(len(lo)):
        for v in range(2):
            j = arcs[i, v]
            for t in range(k):
                x[j, t+v] += lo[i, t]
                y[j, t+v] = (np.uint64(y[j, t+v])+np.uint64(mod[i, t]))%P
    return x, y


@njit
def suffix(arcs, lo, hi):
    k = lo.shape[1]
    x = np.empty((len(arcs), k+1), np.uint64)
    y = np.zeros((len(arcs) if k >= 68 else 0, k+1), np.uint16)
    for i in range(len(arcs)):
        a, b = arcs[i, 0], arcs[i, 1]
        x[i, 0] = lo[a, 0]
        x[i, k] = lo[b, k-1]
        for j in range(1, k):
            x[i, j] = lo[a, j]+lo[b, j-1]
        if k >= 68:
            for j in range(1, k):
                y[i, j] = int(x[i, j] < lo[a, j])
                if k > 68:
                    y[i, j] += hi[a, j]+hi[b, j-1]
    return x, y


@njit
def aggregate(arcs, common, left, lmod, right, high):
    n, m = left.shape[1], right.shape[1]
    total = np.zeros((2, n+m-1), np.uint64)
    small = np.zeros((2, n+m-1), np.uint64)
    diff = np.empty(m, np.uint64)
    mod = np.empty(m, np.uint64)
    for u in range(2, len(left)):
        b = common[u]
        for v in range(2):
            a = arcs[u, 1-v]
            if a == b:
                continue
            for k in range(m):
                diff[k] = right[a, k]-right[b, k]
                h = 0
                if len(high):
                    h = int(high[a, k])-int(high[b, k])-int(right[a, k] < right[b, k])
                mod[k] = (diff[k]%P+np.uint64(h)*R)%P
            for j in range(n):
                x = left[u, j]
                y = np.uint64(lmod[u, j])
                if x != 0 or y != 0:
                    for k in range(m):
                        total[v, k+j] += x*diff[k]
                        small[v, k+j] += y*mod[k]
    return total, small


def counts(var, branches, root, names):
    n = len(names)
    active = [0, 1, root]
    pairs = np.empty((0, 2), np.int32)
    tables = []
    lo = np.asarray([[0], [0], [1]], np.uint64)
    mod = lo.astype(np.uint16)
    for i in range(n):
        tab = {0:0, 1:1}
        single = []
        for u in active:
            x, y = branches[u] if var[u] == i else (u, u)
            single.append((tab.setdefault(x, len(tab)), tab.setdefault(y, len(tab))))
        active = list(tab)
        arcs, common, pairs = extend(np.asarray(single, np.int32), pairs, len(tab))
        tables.append((arcs, common, lo, mod))
        lo, mod = prefix(arcs, len(tab), lo, mod)
    inv = pow(1<<64, -1, int(P))
    def recover(a, b):
        return [int(x)+((((int(y)-int(x))*inv)%int(P))<<64) for x, y in zip(a, b)]
    accepted = recover(lo[1], mod[1])
    swings = {}
    right = np.array([[0], [1]], np.uint64)
    high = np.empty((0, 1), np.uint16)
    for i in range(n-1, -1, -1):
        arcs, common, lo, mod = tables.pop()
        total, small = aggregate(arcs, common, lo, mod, right, high)
        swings[names[i]] = [recover(x, y) for x, y in zip(total, small)]
        right, high = suffix(arcs, right, high)
    return accepted, swings
