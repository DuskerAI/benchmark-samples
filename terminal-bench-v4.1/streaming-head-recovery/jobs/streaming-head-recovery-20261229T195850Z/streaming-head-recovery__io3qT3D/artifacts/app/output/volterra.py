"""Recovery of spatial lines, followed by two-node moment inversion."""
import numpy as np
import scipy.linalg as la
from itertools import combinations
from math import comb
from algebra import (kernel, monomials, homogeneous, refine_points,
                     orthogonal_subset, normalize, points, rng)


def undrift(B):
    l, d, _ = B.shape
    # J(I+D) is a scalar multiple of I-D. Solve for that left map
    # by making all the recorded bilinear forms symmetric.
    Q = (np.eye(d*d).reshape(d*d,1,d,d) @ B)
    Z = Q - Q.swapaxes(2,3)
    J = kernel(Z.reshape(d*d,-1).T,1).reshape(d,d)
    J *= np.sign(np.trace(J)) * abs(np.linalg.det(J))**(-1/d)
    H = (np.eye(d)+J)*.5
    M = H @ B @ np.linalg.solve(J,H).T
    return (M+M.transpose(0,2,1))*.5


def sextics(d, V, pilot):
    # m_j are the sheet moments of a candidate line, divided by the
    # fourth-order coefficient on that line. Each is a quadratic form.
    i,j = np.triu_indices(d)
    V = np.vstack((V, pilot[i]*pilot[j]*np.where(i==j,1,2)))
    index = {m:s for s,m in enumerate(monomials(d,6))}
    pairs = monomials(d,2)
    mapping = np.array([index[tuple(sorted(a+b+c))]
                        for a in pairs for b in pairs for c in pairs])
    def prod(a,b,c):
        v = np.einsum('i,j,k->ijk',V[a],V[b],V[c])
        return np.bincount(mapping,v.ravel())
    def eq(a,b,c):
        # [m_a,m_b] adj(M) [m_a,m_b]^T = det(M) m_c
        return (prod(a,a,2)-2*prod(a,b,1)+prod(b,b,0)
                -prod(0,2,c)+prod(1,1,c))
    out = [eq(6,7,-1)]
    if len(V)==10:
        out.append(eq(3,4,8))
    return normalize(np.array(out))


def spatial(d,r,F,S,pilot,bridge):
    i,j = np.triu_indices(d)
    k = len(S)-7 if bridge else 0
    V = kernel(np.vstack((F,S)), len(i)-r).T
    Fp = la.pinvh(F,rtol=1e-11)
    for attempt in range(3):
        rules = {}
        n = d-1-k
        if n:
            rules[2] = V if n==len(V) else la.orth(rng.normal(size=(len(V),n))).T@V
        if bridge:
            rules[6] = sextics(d,S@Fp,pilot)
        xs = homogeneous(d,rules,2**n * 6**k)
        if not bridge:
            rules[2] = V
        # Analytic Newton correction for the real roots.
        polys = []
        for deg,A in rules.items():
            ids = np.array(monomials(d,deg))
            co = np.zeros((d,len(A),len(monomials(d,deg-1))))
            lookup = {m:t for t,m in enumerate(monomials(d,deg-1))}
            for t,mon in enumerate(monomials(d,deg)):
                for u,v in enumerate(mon):
                    co[v,:,lookup[mon[:u]+mon[u+1:]]] += A[:,t]
            polys.append((co,np.array(monomials(d,deg-1)),deg))
        def fun(x):
            jac, vals = [], []
            for co,idx,pow_ in polys:
                J = (co @ x[idx].prod(axis=1)).T
                vals.append((J@x)/pow_)
                jac.append(J)
            return np.concatenate(vals), np.vstack(jac)
        if n and len(V)>n:
            xs = xs[np.linalg.norm((xs[:,i]*xs[:,j])@V.T,axis=1)<2e-5]
        xs = refine_points(xs,fun)
        if len(xs)<r:
            continue
        if len(xs)==r:
            return xs
        Z = xs[:,i]*xs[:,j]
        null = kernel(F)
        if null.shape[1] == len(i)-r:
            sub = orthogonal_subset(Z,Fp,r)
            if len(sub)==r:
                G = Z[sub] @ Fp @ Z[sub].T
                if np.max(abs(G-np.diag(np.diag(G)))) < 1e-4:
                    return xs[sub]
        else:
            # Inactive lines appear in lower sheets only. For each
            # extension to a basis test the recovered fourth moments.
            live = np.where(np.linalg.norm(Z@null,axis=1)<1e-7)[0]
            solve = np.linalg.pinv(Z[live].T)
            weights = np.diag(solve@F@solve.T)
            rest = np.setdiff1d(np.arange(len(xs)),live)
            h = r-len(live)
            best = np.inf
            ans = None
            for subset in combinations(rest,h):
                sel = np.r_[live,subset].astype(int)
                M = np.linalg.lstsq(Z[sel].T,S.T,rcond=1e-10)[0]
                a,b,c = M[:,0],M[:,1],M[:,2]
                u,v = M[:,4],M[:,5]
                det = a*c-b*b
                hv = xs[sel]@pilot
                if (abs(hv)<.11999).any():
                    continue
                fourth = (c*u*u-2*b*u*v+a*v*v)/np.where(
                    abs(det)>1e-7,det,1)
                single = abs(det)<=1e-7
                fourth[single] = u[single]**2/(a[single]+1e-30)
                err = np.linalg.norm(fourth/hv**2-np.r_[weights,np.zeros(h)])
                if err<best:
                    best,ans = err,xs[sel]
                if err<1e-7:
                    return ans
            if best<1e-4:
                return ans
    raise ValueError("spatial decomposition failed")


def compounds(M,m):
    """Coefficient matrix of all size m minors of sum x_i M_i."""
    v,d,_ = M.shape
    C = np.ones((1,1,1))
    subsets = [()]
    for t in range(1,m+1):
        old = {s:i for i,s in enumerate(subsets)}
        subsets = list(combinations(range(d),t))
        n = len(subsets)
        lookup = {s:i for i,s in enumerate(monomials(v,t))}
        prod = np.array([[lookup[tuple(sorted(s+(a,)))]
                          for s in monomials(v,t-1)] for a in range(v)])
        R = np.zeros((n,n,len(lookup)))
        # Laplace expansion on the first row.
        rows = [old[s[1:]] for s in subsets]
        first = np.array(subsets)[:,0]
        for j in range(t):
            cols = [old[s[:j]+s[j+1:]] for s in subsets]
            last = np.array(subsets)[:,j]
            P = C[np.ix_(rows,cols)]
            for a in range(v):
                R[:,:,prod[a]] += P*((-1)**j*M[a][np.ix_(first,last)])[:,:,None]
        C = R
    return C[np.triu_indices(len(C))]


def dark_lines(M):
    # The rank-(d-4) contractions leave exactly d-4 of the d+3
    # directions. There is one such point for each seven killed lanes.
    v,d,_ = M.shape
    m = d-3
    r = d+3
    # Work in an orthonormal basis of the measured sheet space.
    Ms = la.orth(M.reshape(v,-1).T).T.reshape(v,d,d)
    C = compounds(Ms,m)
    npts = comb(r,7)
    N = kernel(C,npts)
    lookup = {s:i for i,s in enumerate(monomials(v,m))}
    T = np.array([N[[lookup[tuple(sorted(s+(a,)))] for s in monomials(v,m-1)]]
                  for a in range(v)])
    X = points(T)
    A = (X@Ms.reshape(v,-1)).reshape(-1,d,d)
    U,sv,_ = np.linalg.svd(A)
    good = sv[:,m-1]<1e-6*sv[:,m-2]
    spans = U[good,:,:m-1]
    perp = U[good,:,m-1:]
    # Intersect pairs whose supports have a single common line.
    out = []
    for s,P in enumerate(spans):
        u,h,_ = np.linalg.svd(P.T @ spans)
        match = np.where((h[:,0]>1-1e-9)&(h[:,1]<1-1e-8))[0]
        for x in (P@u[match,:,0,None])[:,:,0]:
            if any(abs(x@y)>1-1e-6 for y in out):
                continue
            group = np.linalg.norm(perp.transpose(0,2,1)@x,axis=1)<1e-5
            if group.sum()<2:
                continue
            line = kernel(perp[group].transpose(0,2,1).reshape(-1,d),1).ravel()
            out.append(line)
        if len(out)>=r:
            break
    return np.array(out[:r])


def polish_lines(U,S,F):
    r,d = U.shape
    i,j = np.triu_indices(d)
    E = np.eye(d)
    for _ in range(4):
        Z = U[:,i]*U[:,j]
        D = (U[:,i,None]*E[j]+U[:,j,None]*E[i]).transpose(1,0,2)
        M = np.linalg.pinv(Z)
        P = np.eye(len(i))-M@Z
        W = S@M
        err = [(S-W@Z).ravel()]
        J = [(W[:,None,:,None]*np.einsum('ij,jba->iba',P,D)[None]).reshape(-1,r*d)]
        if np.linalg.norm(F)>1e-8:
            Y = (Z[:,:,None]*Z[:,None,:]).reshape(r,-1)
            w = np.linalg.lstsq(Y.T,F.ravel(),rcond=None)[0]
            R = np.einsum('ird,rj,r->ijrd',D,Z,w)
            R = (R+R.transpose(1,0,2,3)).reshape(-1,r*d)
            J.append(R-Y.T@np.linalg.lstsq(Y.T,R,rcond=None)[0])
            err.append(F.ravel()-w@Y)
        delta = la.lstsq(np.vstack(J),np.concatenate(err),cond=1e-10,lapack_driver='gelsy')[0]
        U = normalize(U+delta.reshape(r,d))
        if np.linalg.norm(delta)<3e-14:
            break
    return U


def lanes(M,hu,bridge):
    a,b,c,t = M[:4]
    V = np.array([[a,b],[b,c]])
    if bridge:
        # On two distinct nodes the function ap is affine in a.
        # C(0,3) = sum w (ap)^2/a supplies the missing inverse moment.
        s,l = np.linalg.solve(V,M[3:5])
        neg = (M[5]-2*s*l*a-l*l*b)/(s*s)
        prod,tot = np.linalg.solve([[neg,a],[a,b]],[b,c])
        g0,g1 = np.linalg.solve(V,M[6:8]/hu)
    else:
        if abs(a*c-b*b) < 1e-7:
            g = M[4]/(hu*a)
            return [(b/a,0.,g,a/g**2)]
        prod,tot = np.linalg.solve(V,[c,t])
        g0,g1 = np.linalg.solve(V,M[4:6]/hu)
    diff = np.sqrt(max(0.,tot*tot+4*prod))
    roots = np.array([tot+diff,tot-diff])/2
    weights = np.linalg.solve([np.ones(2),roots],[a,b])
    g = g0+g1*roots
    p = l+s/roots if bridge else roots
    return list(zip(p,roots-p,g,weights/g**2))


def correct_pairs(U,ls,S,F,h):
    # One small joint fit can improve accuracy when extracting inverse
    # moments amplified errors. Differentiate the per-line contributions
    # by complex steps, all lines at once.
    r,d = U.shape
    A = np.column_stack((U,np.array(ls).reshape(r,-1)))
    i,j = np.triu_indices(d)
    target = np.r_[S.ravel(),F.ravel()]
    def model(X):
        u = X[:,:d]
        p,f,g,b = X[:,d:].reshape(r,2,4).transpose(2,0,1)
        a = p+f
        w = b*g*g
        T = g*(u@h)[:,None]
        terms = (1,a,a*a,a*p,a*a*p,a*p*p,T,T*a,a*a*p*p)
        W = np.column_stack([(w*t).sum(axis=1) for t in terms[:len(S)]])
        Z = u[:,i]*u[:,j]
        Y = Z*(w*g*g).sum(axis=1)[:,None]
        return (np.column_stack((W,Y))[:,:,None]*Z[:,None,:]).reshape(r,-1)
    for _ in range(4):
        J = np.array([model(A+1e-25j*e).imag/1e-25 for e in np.eye(d+8)])
        J = J.transpose(2,1,0).reshape(len(target),-1)
        step = np.linalg.lstsq(J,target-model(A).sum(axis=0),rcond=1e-12)[0]
        A += step.reshape(A.shape)
        if np.linalg.norm(step)<1e-12:
            break
    return np.repeat(A[:,:d],2,axis=0),A[:,d:].reshape(-1,4)


def solve(cal,probes):
    d,r = cal['d'],cal['r']
    h = np.array(cal['pilot'])
    i,j = np.triu_indices(d)
    q = dict(zip(monomials(d,4),cal['quartic']))
    pairs = monomials(d,2)
    F = np.array([[q[tuple(sorted(a+b))] for a in pairs] for b in pairs])
    bridge = 'bridge' in cal
    if bridge:
        M = undrift(np.array(cal['bridge']))
        S = M[:,i,j]
    else:
        S = np.array(cal['curvature']+cal['skew'])
    if bridge and np.linalg.norm(F)<1e-8:
        U = dark_lines(M)
    else:
        U = spatial(d,r,F,S,h,bridge)
    U = polish_lines(U,S,F)
    W = np.linalg.lstsq((U[:,i]*U[:,j]).T,S.T,rcond=None)[0]
    ls, us = [], []
    for u,w in zip(U,W):
        for lane in lanes(w,h@u,bridge):
            us.append(u)
            ls.append(lane)
    if bridge:
        us,ls = correct_pairs(U,ls,S,F,h)
    p,f,g,b = np.array(ls).T
    # Precompute each lane's linear filter at every possible lag.
    impulse = np.ones((64,len(p)))
    impulse[1:] = (p+f)*p**np.arange(63)[:,None]
    filt = np.einsum('ij,j,jk->ijk',impulse,g,np.array(us))
    ans = []
    for x in probes:
        z = np.einsum('ijk,ik->j',filt[:len(x)],np.asarray(x)[::-1])
        ans.append((np.tanh(.5+z)-np.tanh(.5))@b)
    return ans
