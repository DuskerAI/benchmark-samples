"""Refine isolated solutions when several zeros are nearly indistinguishable."""
from itertools import combinations, product, islice
from time import monotonic

import numpy as np


def balanced_inverse(a,b):
    """Use both extreme coefficients to estimate the last rotation.

    Its two directions are (a[0],b[0]) and (-conj(b[-1]),conj(a[-1])).
    Find their principal axis before discarding the two vanishing entries.
    """
    u = np.empty_like(a)
    for k in range(len(a)-1,0,-1):
        p = abs(a[0])**2 + abs(b[-1])**2
        q = abs(b[0])**2 + abs(a[-1])**2
        off = a[0].conjugate()*b[0]-a[-1].conjugate()*b[-1]
        if p>=q:
            den = np.hypot(p-q,2*abs(off))+p-q
            v = 2*off/den if den else 0.
        elif off:
            v = (np.hypot(p-q,2*abs(off))+q-p)/(2*off.conjugate())
        else:
            v = 1.e10
        u[k] = v
        a,b = a[:-1]+np.conj(v)*b[:-1], b[1:]-v*a[1:]
    u[0] = b[0]/a[0]
    return u


def choices(B,j,values,radius,deadline):
    D = B.data
    z = D.z
    roots = []
    inside = []
    for k in range(2):
        for i in np.flatnonzero(B.counts[j,k]):
            for num in range(B.counts[j,k,i]):
                roots.append(B.x[i])
                inside.append(num<B.inside[j,k,i])
    x = np.array(roots)
    internal = np.array(inside)
    # Swapping the orientations of two nearby roots perturbs the phase
    # of m very little. It can change individual angles substantially.
    orientation = internal.copy()
    orientation[:D.d] = ~orientation[:D.d]
    distance = abs(x[:,None]-x)
    i,k = np.where((distance<radius)&(~orientation[:,None])&orientation)
    pairs = list(zip(i,k))
    pairs.sort(key=lambda pair:distance[pair])
    pairs = pairs[:14]
    den = 1-x[:,None].conj()*z
    flip = (z-x[:,None])/den
    flip[internal] = flip[internal].conj()
    target = 2*values[0].conj()*values[1]
    records = []
    seen = set()
    for count in range(min(5,len(pairs))+1):
        for swaps in combinations(pairs,count):
            if len(seen)>=384 or monotonic()>=deadline:
                break
            which = tuple(sorted(sum(swaps,())))
            if len(set(which))!=len(which) or which in seen:
                continue
            seen.add(which)
            y = values.copy()
            for index in which:
                y[int(index>=D.d)] *= flip[index]
            p = np.fft.fft(y)[:,:D.n]/D.K
            u = balanced_inverse(*p)
            if not np.isfinite(u).all():
                continue
            t = 2*np.arctan(abs(u))
            budget = np.convolve(t*t,np.ones(D.window),'valid').max()-D.budget
            L,M = D.replay(u[None,:])
            err = abs(M[0]-target*np.exp(1j*np.angle(np.vdot(target,M[0])))).max()
            score = max(0.,t.max()-D.peak,.25*budget)+err+abs(L[0]-D.long[j]).max()
            records.append((score,u))
    records.sort(key=lambda pair:pair[0])
    return records[:5]


def neighbors(B,deadline,radius=2e-4):
    D = B.data
    base = B.factors(D.z)
    options = [choices(B,j,v,radius,deadline) for j,v in enumerate(base)]
    if not all(options):
        return
    # The per-shot test does not see boundary windows. Replay the top
    # combinations in ascending order of their individual penalties.
    combos = sorted(product(*options),key=lambda seq:sum(v[0] for v in seq))
    for sel in islice(combos,12):
        U = np.stack([item[1] for item in sel])
        B.align(U)
        yield U
