"""Moment decompositions for direct and rotor attention banks."""
import numpy as np
import scipy.linalg as la
from itertools import combinations, product
from math import gcd
from algebra import (kernel,basis,homogeneous,normalize,rng,rank_one_matrices,
                     orthogonal_subset,refine_points)


def unpack(n):
    i,j = np.triu_indices(n)
    a = np.zeros((n,n,len(i)))
    for t,(s,u) in enumerate(zip(i,j)):
        if s==u:
            a[s,s,t]=1.
    for t,(s,u) in enumerate(zip(i,j)):
        if s!=u:
            a[s,u,t]=1.
            a[s,u]=a[u,s]=.5*(a[s,u]-a[s,s]-a[u,u])
    return a


def pencil_groups(C,H):
    v,n,_ = C.shape
    U = basis(C.reshape(-1,n).T,H)
    if v==1:
        return [U],np.ones((1,1))
    T = U.T@C@U
    V = rng.normal(size=(2,v))
    A,B = (V @ T.reshape(v,-1)).reshape(2,H,H)
    vals,P = la.eig(A,B)
    order = vals.real.argsort()
    split = np.flatnonzero(np.diff(vals.real[order])>2e-7*(1+abs(vals.real[order[:-1]])))+1
    groups,cs = [], []
    for sub in np.split(order,split):
        # Images of one eigenspace span exactly one group.
        Z = T@kernel(A-vals[sub].real.mean()*B,len(sub))
        cs.append(basis(Z.reshape(v,-1),1).ravel())
        groups.append(U@basis(Z.transpose(1,0,2).reshape(H,-1),len(sub)))
    return groups,np.array(cs)


def gain_lines(C):
    # Minors of [C_1 x, ..., C_v x] vanish for x annihilating all
    # groups but one. Polarize the minors to linear constraints on xx^T.
    v,n,_ = C.shape
    i,j = np.triu_indices(n,1)
    a,b = np.triu_indices(n)
    rows = []
    for g,h in combinations(range(v),2):
        A,B = C[g],C[h]
        R = A[i,:,None]*B[j,None,:]-A[j,:,None]*B[i,None,:]
        rows.append(R[:,a,b]+R[:,b,a])
    K = kernel(np.vstack(rows),tol=2e-10)
    # Pass the kernel through the same linear maps to obtain the span
    # of the symmetric squares of the gain vectors.
    i,j = np.triu_indices(v)
    S = []
    for g,h in zip(i,j):
        R = C[g].T@C[h]
        S.append((R[a,b]+R[b,a])@K)
    F = basis(np.array(S),tol=5e-9)
    V = kernel(F.T).T
    d = v-1
    rules = la.orth(rng.normal(size=(len(V),d))).T@V
    x = homogeneous(v,{2:rules},2**d)
    E = np.eye(v)
    def eq(x):
        return V@(x[i]*x[j]),V@(x[i,None]*E[j]+x[j,None]*E[i])
    return refine_points(x[np.linalg.norm((x[:,i]*x[:,j])@V.T,axis=1)<1e-5],eq)


def overcomplete_groups(C,H):
    v,n,_ = C.shape
    c = gain_lines(C)
    # Killing v-1 gain directions gives the direct sum of all the
    # remaining spans. Intersect these sums to separate the groups.
    spaces = [[] for _ in c]
    for sub in combinations(range(len(c)),v-1):
        t = kernel(c[list(sub)],1).ravel()
        K = kernel(np.einsum('i,ijk->jk',t,C),tol=5e-9)
        for i in range(len(c)):
            if i not in sub:
                spaces[i].append(K.T)
    groups = [kernel(np.vstack(s),tol=5e-8) for s in spaces]
    return groups,c


def direct(cal):
    q,k,v = cal['shape']
    H = cal['heads']
    n = q*k
    # A rank-one W makes the two separately polarized index pairs
    # fully determine the square of the flattened W.
    M = np.array(cal['curvature'])*(27/2)
    C = np.einsum('ijr,abs,rsc->ciajb',unpack(q),unpack(k),M,
                  optimize=True).reshape(v,n,n)
    L = np.array(cal['slope']).reshape(n,v)*4.5
    if H<=n:
        groups,c = pencil_groups(C,H)
    else:
        groups,c = overcomplete_groups(C,H)
    sizes = [u.shape[1] for u in groups]
    i,j = np.triu_indices(n)
    bases = []
    for u,line in zip(groups,c):
        T = ((u[i,:,None]*u[j,None,:]+u[j,:,None]*u[i,None,:])*.5).reshape(len(i),-1)
        bases.append((line[:,None,None]*T).reshape(v*len(i),-1))
    # The component forms can be separated even for dependent gains.
    weights = np.linalg.lstsq(np.column_stack(bases),C[:,i,j].ravel(),rcond=1e-11)[0]
    offset = 0
    ws = []
    for U,r in zip(groups,sizes):
        G = weights[offset:offset+r*r].reshape(r,r)
        offset += r*r
        for trial in range(5):
            R = rank_one_matrices(U,q,k,r)
            if len(R)>=r:
                break
        if len(R)>r:
            R = R[orthogonal_subset(R,U@np.linalg.inv(G)@U.T,r)]
        ws.extend(R)
    directions = np.array(ws)
    lines = np.repeat(c,sizes,axis=0)
    Z = (directions[:,:,None]*lines[:,None,:]).reshape(H,-1)
    al = np.linalg.lstsq(Z.T,L.ravel(),rcond=None)[0]
    B = (directions[:,i,None]*directions[:,j,None]*lines[:,None,:]).reshape(H,-1)
    be = np.linalg.lstsq(B.T,C[:,i,j].T.ravel(),rcond=None)[0]
    W = directions*(be/al)[:,None]
    gains = lines*(al**2/be)[:,None]
    W,gains = refine_direct(W.reshape(H,q,k),gains,C,L)
    return W,gains


def refine_direct(W,c,C,L):
    H,q,k = W.shape
    n,v = q*k,c.shape[1]
    i,j = np.triu_indices(n)
    a,s,b = np.linalg.svd(W,full_matrices=False)
    X = np.column_stack((a[:,:,0]*s[:,:1],b[:,0,:],c))
    def model(X):
        Z = (X[:,:q,None]*X[:,None,q:q+k]).reshape(H,n)
        T = np.column_stack((Z,Z[:,i]*Z[:,j]))
        return (T[:,:,None]*X[:,None,q+k:]).reshape(H,-1)
    target = np.vstack((L,C[:,i,j].T)).ravel()
    for _ in range(3):
        err = target-model(X).sum(axis=0)
        J = np.array([model(X+1e-25j*e).imag/1e-25 for e in np.eye(q+k+v)])
        J = J.transpose(2,1,0).reshape(len(target),-1)
        step = la.lstsq(J,err,cond=1e-11,lapack_driver='gelsy')[0]
        X += step.reshape(X.shape)
        if np.linalg.norm(step)<1e-12:
            break
    return X[:,:q,None]*X[:,None,q:q+k],X[:,q+k:]


def polish_panel(z,bridge,i,j):
    r,n = z.shape
    y = np.linalg.lstsq((z[:,i]*z[:,j]).T,bridge,rcond=None)[0]
    X = np.column_stack((z,y))
    def terms(X):
        return (X[:,i,None]*X[:,j,None]*X[:,None,n:]).reshape(r,-1)
    for _ in range(5):
        err = bridge.ravel()-terms(X).sum(axis=0)
        J = np.array([terms(X+1e-25j*e).imag/1e-25 for e in np.eye(n+3)])
        J = J.transpose(2,1,0).reshape(bridge.size,-1)
        dx = np.linalg.lstsq(J,err,rcond=1e-12)[0]
        X += dx.reshape(r,-1)
        if np.linalg.norm(dx)<2e-12:
            break
    return normalize(X[:,:n])


def panel_directions(panel,n):
    r = n+2+panel["pilot"]
    b = np.array(panel["bridge"])*(27/2)
    i,j = np.triu_indices(n)
    i,j = i[:len(b)],j[:len(b)]
    # Block (i,j) is the cross-product matrix for this three-vector.
    # Its sum over heads factors through 2 dimensions per head. The
    # complete block rows already have rank 2r, so suffice for the kernel.
    K = np.zeros((n,3,n,3))
    B = np.cross(b[:,None,:],np.eye(3))
    K[i,:,j,:] = K[j,:,i,:] = B
    t = 3*n-2*r
    L = kernel(K[:n-panel['loss']].reshape(-1,3*n),t)
    M = L.reshape(n,3*t).T
    for _ in range(4):
        R = rank_one_matrices(basis(M,n),3,t,r)
        if len(R)<r:
            continue
        z = normalize(np.linalg.lstsq(M,R.T,rcond=None)[0].T)
        if len(z)>r:
            coeff = np.linalg.lstsq((z[:,i]*z[:,j]).T,b,rcond=1e-11)[0]
            z = z[np.argsort(np.linalg.norm(coeff,axis=1))[-r:]]
        return polish_panel(z,b,i,j)
    raise ValueError("could not reconstruct panel")


def encoder_order(Z,angles,uniform):
    # The 2-D nullspace provides projective coordinates on a circle.
    # Any real projective change of coordinates preserves or reverses
    # cyclic order, so only 2H permutations need testing.
    H = len(angles)
    E = np.array([np.cos(angles),np.sin(angles)])
    best = np.inf
    for subset in combinations(range(len(Z)),H):
        P = Z[list(subset)].T
        T = kernel(P,2)
        sort = np.argsort(np.arctan2(T[:,1],T[:,0])%np.pi)
        for s in range(1 if uniform else H):
            for way in ([1] if uniform else [1,-1]):
                U = P[:,np.roll(sort[::way],s)]
                M = (E[:,None,:]*U).reshape(-1,H)
                _,sing,vt = np.linalg.svd(M,full_matrices=False)
                if sing[-1]<best:
                    best=sing[-1]
                    ans=U*vt[-1]
    return ans


def align(P,D,uniform):
    p,n,H = P.shape
    DD = np.vstack(D)
    K = kernel(DD.T,p-1).T.reshape(p-1,p,n).transpose(1,0,2)
    Y = K@P
    if uniform:
        # Extend each row antiperiodically. At a primitive, non-encoder
        # frequency a shift becomes a phase and reversal conjugates.
        # For each reversal pattern, the p-1 overlap equations determine
        # the p complex factors up to one scalar.
        f = next(j for j in range(3,H) if gcd(j,2*H)==1)
        phi = np.exp(1j*np.pi*f*np.arange(H)/H)
        V = Y@phi
        dirs = np.array([(1,)+o for o in product([1,-1],repeat=p-1)])
        mat = np.where(dirs[:,:,None]>0,V,V.conj()).transpose(0,2,1)
        scales = np.linalg.svd(mat)[2][:,-1,:].conj()
        scales *= scales[:,:1].conj()
        shift = abs((scales[:,:,None]*np.where(dirs[:,:,None]>0,
                            phi,phi.conj())).imag).argmin(axis=2)
        index = shift[:,:,None]+dirs[:,:,None]*np.arange(H)
        # Check all harmonics together using real arithmetic.
        Yord = Y[np.arange(p)[None,:,None],:,index%H]*np.where(index[:,:, :,None]//H%2,-1.,1.)
        score = np.linalg.svd(Yord.reshape(len(dirs),p,-1),compute_uv=False)[:,-1]
        idx = index[np.argmin(score)]
        P = (P[np.arange(p)[:,None],:,idx%H]*np.where(idx[:,:,None]//H%2,-1.,1.)).transpose(0,2,1)
        Y = K@P
    factors = kernel(Y.reshape(p,-1).T,1)
    rhs = (P*factors[:,:,None]).reshape(-1,H)
    return np.linalg.lstsq(DD,rhs,rcond=None)[0]


def refine_projection(X,D,panels,angles,pilots):
    # Fit the logged pairs after alignment. In the encoder basis each
    # panel has an n by n coordinate matrix. Eliminate local pickups and
    # pilots, then impose the few common projection equations jointly.
    G = kernel(np.array([np.cos(angles),np.sin(angles)])).T
    p,n = len(D),G.shape[0]
    DD = np.vstack(D)
    K = kernel(DD.T,p-1).T.reshape(p-1,p,n).transpose(1,0,2)
    E = np.eye(n)
    A = X@G.T
    P = (DD@A).reshape(p,n,n)
    mods,scales,shifts,steps = [],[],[],[]
    for Q,keys,pan,extra in zip(P,K,panels,pilots):
        T = np.array(pan['bridge'])
        i,j = np.triu_indices(n)
        i,j = i[:len(T)],j[:len(T)]
        z = Q@G
        if extra is not None:
            z = np.column_stack((z,extra))
        F = z[i]*z[j]
        b = np.linalg.lstsq(F,T,rcond=None)[0]
        res = (T-F@b).ravel()
        C = np.kron(F,np.eye(3))
        if extra is not None:
            H = E[i]*extra[j,None]+E[j]*extra[i,None]
            C = np.column_stack((C,np.kron(H,b[-1,:,None])))
            z,b = z[:,:-1],b[:-1]
        J = np.einsum('lh,hc,mh->lcm',z,b,G,optimize=True)
        J = (J[i,:,None,:]*E[j,None,:,None]+J[j,:,None,:]*E[i,None,:,None])
        M = J.reshape(len(res),-1)
        U = basis(normalize(C,axis=0))
        M -= U@(U.T@M)
        res -= U@(U.T@res)
        u,s,v = la.svd(M,full_matrices=False)
        V = v[:-1].T/s[:-1]
        step = V@(u[:,:-1].T@res)
        R = np.kron(keys,E)
        mods.append(V)
        scales.append(R@Q.ravel())
        shifts.append(R@V)
        steps.append(step)
    Z = np.column_stack(shifts)
    W = np.column_stack(scales)
    y = -sum((keys@step.reshape(n,n)).ravel() for keys,step in zip(K,steps))
    U = kernel(W.T,W.shape[0]-p+1)
    dx = np.linalg.lstsq(U.T@Z,U.T@y,rcond=1e-12)[0]
    a = np.linalg.lstsq(W,y-Z@dx,rcond=1e-10)[0]
    correction = np.vstack([(step+V@v).reshape(n,n)+q*w for step,V,v,q,w
                 in zip(steps,mods,np.split(dx,p),P,a)])
    A += np.linalg.lstsq(DD,correction,rcond=None)[0]
    return normalize((A@G).T)


def rotor(cal):
    H = cal['heads']
    q,k,_ = cal['shape']
    uniform = cal['encoder']=='uniform'
    angles = np.pi*np.arange(H)/H if uniform else np.array(cal['encoder'])
    P = []
    D = []
    pilots = []
    for panel in cal['panels']:
        Z = panel_directions(panel,H-2)
        P.append(encoder_order(Z,angles,uniform))
        extra = None
        if panel['pilot']:
            extra = Z[np.argmax(1-abs(Z@normalize(P[-1],axis=0)).max(axis=1))]
        pilots.append(extra)
        D.append(np.array(panel['drives']))
    X0 = align(np.array(P),D,uniform)
    U = refine_projection(X0,D,cal["panels"],angles,pilots)
    def take(name,order,factor):
        X = np.array(cal[name])
        return (X[:,:-1]@U.T)**order, X[:,-1]*factor
    A,a = take('rise',1,4.5)
    B,b = take('bend',2,13.5)
    C,c = take('spread',2,4.5**2)
    x = np.linalg.lstsq(A,a,rcond=None)[0]
    y,z = kernel(A,2).T
    eq = np.stack([2*x*y,2*x*z,y*y,2*y*z,z*z],axis=1)
    u,v = np.linalg.solve(C@eq,c-C@(x*x))[:2]
    alpha = x+u*y+v*z
    for _ in range(3):
        J = np.vstack((A,2*C*alpha))
        alpha += np.linalg.lstsq(J,np.r_[a-A@alpha,c-C@(alpha**2)],rcond=None)[0]
    beta = np.linalg.solve(B,b)
    return (U*(beta/alpha)[:,None]).reshape(H,q,k),(alpha**2/beta)[:,None]


def solve(cal,probes):
    if 'panels' in cal:
        W,c = rotor(cal)
    else:
        W,c = direct(cal)
    ans = []
    for probe in probes:
        ticks,keep,Q,K,V = map(np.asarray,zip(*probe['steps']))
        Q = np.column_stack((Q,np.zeros(len(Q))))
        K = np.column_stack((K,np.zeros(len(K))))
        values = V@c.T
        y = 0.
        for i,t in enumerate(ticks):
            delta = t-ticks[:i+1]
            idx = (keep[:i+1].astype(bool)&(delta<=probe['window']))
            idx[i] = True
            Q[i,-1] = np.tanh(y)
            keys = K[:i+1][idx]
            dt = delta[idx]
            keys[:,-1] = dt/(1.+dt)
            logits = (Q[i]@W)@keys.T
            e = np.exp(logits-logits.max(axis=1,keepdims=True))
            y = np.sum((e*values[:i+1][idx].T).sum(axis=1)/e.sum(axis=1))
        ans.append(y)
    return ans
