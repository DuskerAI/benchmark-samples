"""Compact compiled set operations for large monotone rejection diagrams."""
import numpy as np
from numba import njit


@njit(inline='always')
def make(i, a, b, nodes, buckets, count):
    if b == 0:
        return a
    mask = buckets.size-1
    slot = ((i*97531) ^ (a*357239) ^ (b*1298477)) & mask
    while True:
        z = buckets[slot]
        if z == 0:
            z = count[0]
            count[0] = z+1
            if z >= nodes.shape[0]:
                raise OverflowError
            buckets[slot] = z
            nodes[z,0] = i
            nodes[z,1] = a
            nodes[z,2] = b
            nodes[z,3] = max(nodes[a,3] if a > 0 else 0, nodes[b,3]+1 if b > 0 else 1)
            return z
        if nodes[z,0] == i and nodes[z,1] == a and nodes[z,2] == b:
            return z
        slot = (slot+1)&mask


@njit
def remove_supersets(u, f, dd, nodes, buckets, count, keys, values):
    if u == 0 or f < 0:
        return 0
    if f == 0 or u < 0:
        return u
    i = nodes[u,0]
    while f > 0 and dd[f,0] < i:
        f = dd[f,1]
    if f <= 0:
        return 0 if f else u
    if dd[f,3] == u:
        return 0
    if nodes[u,3] < dd[f,4]:
        return u
    key = (u << 32) | f
    slot = ((u*193513) ^ (f*123007)) & (keys.size-1)
    if keys[slot] == key:
        return values[slot]
    a, b = f, f
    if dd[f,0] == i:
        a,b = dd[f,1],dd[f,2]
    x = remove_supersets(nodes[u,1],a,dd,nodes,buckets,count,keys,values)
    y = remove_supersets(nodes[u,2],b,dd,nodes,buckets,count,keys,values)
    v = make(i,x,y,nodes,buckets,count)
    keys[slot] = key
    values[slot] = v
    return v


@njit
def generate(dd, nodes, buckets, count, keys, values):
    for f in range(1,dd.shape[0]):
        i, a, b = dd[f,0],dd[f,1],dd[f,2]
        low = dd[a,3] if a>0 else a
        high = dd[b,3] if b>0 else b
        dd[f,4] = min(dd[a,4] if a>0 else (0 if a else 500),
                       1+(dd[b,4] if b>0 else (0 if b else 500)))
        high = remove_supersets(high,a,dd,nodes,buckets,count,keys,values)
        dd[f,3] = make(i,low,high,nodes,buckets,count)


@njit
def reachable(z, nodes):
    uses = np.zeros(z+1,np.int32)
    uses[z] = 1
    for j in range(z,0,-1):
        if uses[j]:
            for i in range(1,3):
                a = nodes[j,i]
                if a > 0:
                    uses[a] += 1
    return uses


def build(d, root):
    dd = np.empty((root+1,5),np.int32)
    dd[:,0] = d.var[:root+1]
    dd[:,1] = d.low[:root+1]
    dd[:,2] = d.high[:root+1]
    # A direct-mapped product cache has a bounded footprint independent
    # of the number of pairs visited. Collisions only discard cached work.
    k = min(26,max(21,int(root).bit_length()+6))
    while True:
        nodes = np.empty((3 << (k-2),4),np.int32)
        count = np.array([1],np.int64)
        try:
            generate(dd,nodes,np.zeros(1<<k,np.int32),count,
                     np.zeros(1<<min(k,25),np.int64),np.empty(1<<min(k,25),np.int32))
            break
        except OverflowError:
            if k>=26:
                raise
            k+=1
    z = int(dd[root,3])
    uses = reachable(z,nodes)
    return z, nodes[:,0], nodes[:,1], nodes[:,2], uses
