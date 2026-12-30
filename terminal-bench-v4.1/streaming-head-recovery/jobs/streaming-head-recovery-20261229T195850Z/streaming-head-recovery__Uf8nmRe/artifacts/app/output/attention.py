"""Recovery of merged direct or rotor attention heads."""
import itertools
import numpy as np
import scipy.linalg as la
from algebra import svd, kernel, orth, rank_one, unit, solve, square_cols, orthogonal_basis


SLOPE = 2/9
CURVE = 2/27


def polarization(d):
    i,j = np.triu_indices(d)
    P = np.zeros((d,d,len(i)))
    diag = np.flatnonzero(i==j)
    for k,(a,b) in enumerate(zip(i,j)):
        if a == b:
            P[a,b,k] = 1.
        else:
            P[a,b,k] = 0.5
            P[a,b,diag[[a,b]]] = -0.5
            P[b,a] = P[a,b]
    return P


def separate(T,H):
    # In the independent case two generic slices have eigenspaces exactly
    # dual to the spans of heads with proportional output vectors.
    v,N,_ = T.shape
    if v == 1:
        return [(np.ones(1), T[0], H)]
    U = orth(T.transpose(1,0,2).reshape(N,-1),H)
    M = U.T @ T @ U
    rng = np.random.default_rng(256)
    a,b = (rng.normal(size=(2,v)) @ M.reshape(v,-1)).reshape((2,H,H))
    eig,X = la.eig(a,b)
    ids = np.argsort(eig.real)
    X = X[:,ids]
    # Real generalized eigenspaces can be returned as conjugate pairs.
    sub = np.split(np.arange(H),np.where(abs(np.diff(eig[ids])) >
                   1e-7*(1+abs(eig[ids[:-1]])))[0]+1)
    Y = np.column_stack([orth(np.column_stack((X[:,g].real,X[:,g].imag)),len(g)) for g in sub])
    W = U @ np.linalg.inv(Y.T)
    out = []
    for g in sub:
        r = len(g)
        B = Y[:,g].T @ M @ Y[:,g]
        c = orth(B.reshape(v,-1),1)[:,0]
        F = W[:,g] @ (c @ B.reshape(v,-1)).reshape(r,r) @ W[:,g].T
        out.append((c,F,r))
    return out


def extra_gains(T):
    """Gain lines for an overcomplete array.

    A rank-one image [T_i x]_i has x orthogonal to all but one
    group. The same reasoning applies after lifting xx^T: for two
    slices annihilating a third group, all remaining W's are
    independent, forcing every off-group block to vanish.
    """
    v,n,_ = T.shape
    a,b = np.triu_indices(n)
    i,j = np.triu_indices(n,k=1)
    rows = []
    for u,w in itertools.combinations(T,2):
        c = u[i,:,None]*w[j,None,:] - u[j,:,None]*w[i,None,:]
        rows.append((c+c.transpose(0,2,1))[:,a,b])
    K = kernel(np.vstack(rows),tol=1e-10)
    X = np.zeros((K.shape[1],n,n))
    X[:,a,b] = X[:,b,a] = K.T
    X[:,np.arange(n),np.arange(n)] *= 2
    # The gain-mode image of this kernel is the span of c_g c_g^T.
    P = (T @ X[:,None]).reshape(len(X),v,n,n)
    Q = P.reshape(-1,n) @ T.reshape(-1,n).T
    Q = Q.reshape(len(X),v,n,v,n).transpose(1,3,0,2,4).reshape(v*v,-1)
    span = orth(Q,tol=1e-8)
    points = rank_one(span,v,v)
    return svd(points.T.reshape(-1,v,v))[0][:,:,0].T


def overcomplete(T,H):
    v,n,_ = T.shape
    C = extra_gains(T)
    g = C.shape[1]
    sizes = []
    # The kernel of all slices perpendicular to one gain line loses
    # exactly H-N dimensions relative to its group size.
    for c in C.T:
        P = kernel(c[None]).T
        U = kernel((P @ T.reshape(v,-1)).reshape(-1,n),tol=1e-8)
        sizes.append(U.shape[1]+H-n)
    out = []
    for i,c in enumerate(C.T):
        # Contract away v-1 groups. Intersect the resulting ranges
        # to isolate S_i without having to know the rank-one basis yet.
        pieces = []
        for drop in itertools.combinations([j for j in range(g) if j!=i],v-1):
            x = kernel(C[:,drop].T)[:,0]
            M = (x @ T.reshape(v,-1)).reshape(n,n)
            dim = H - sum(sizes[j] for j in drop)
            pieces.append(kernel(M,n-dim))
        out.append(kernel(np.column_stack(pieces).T,sizes[i]))
    # Linear decomposition into the known gain and matrix spaces.
    design = np.column_stack([np.kron(c[:,None],np.kron(S,S)) for c,S in zip(C.T,out)])
    z = solve(design,T.ravel())
    result = []
    for c,S,r in zip(C.T,out,sizes):
        F = S @ z[:r*r].reshape(r,r) @ S.T
        z = z[r*r:]
        result.append((c,(F+F.T)*0.5,r))
    return result


def direct(c):
    q,k,v = c['shape']
    H = c['heads']
    n = q*k
    # Rank one in query and key lets us unpolarize both modes.
    T = np.einsum('iju,klw,uwv->vikjl',polarization(q),polarization(k),
                  np.asarray(c['curvature'])/CURVE,optimize=True).reshape(v,n,n)
    slope = np.array(c['slope']).reshape(n,v)/SLOPE
    groups = separate(T,H) if H<=n else overcomplete(T,H)
    cols, lines = [],[]
    for direction,F,r in groups:
        candidates = rank_one(orth(F,r),q,k)
        D = orthogonal_basis(candidates,F,r)
        cols.append(D)
        lines.extend([direction]*r)
    W = np.column_stack(cols)
    C = np.asarray(lines).T
    # Solve first and second derivatives on these directions. Their ratio
    # gives the signed scale of W, including for negative output weights.
    lin = (W[:,None,:]*C).reshape(-1,H)
    quad = (square_cols(W)[None,:,:]*C[:,None,:]).reshape(-1,H)
    alpha = solve(lin,slope.ravel())
    beta = solve(quad,T.ravel())
    W = (W*(beta/alpha)).T.reshape(-1,q,k)
    C = (C*(alpha**2/beta)).T
    return refine_direct(W,C,T,slope)


def refine_direct(W,C,T,slope):
    # Correct any loss of precision from the subspace intersections
    # against both measured derivatives, with rank one enforced.
    H,q,k = W.shape
    v = C.shape[1]
    a,s,b = svd(W,full_matrices=False)
    a = a[:,:,0]*s[:,0,None]
    b = b[:,0,:]
    i,j = np.triu_indices(q*k)
    data = np.vstack((slope,T[:,i,j].T))
    for _ in range(3):
        X = (a[:,:,None]*b[:,None,:]).reshape(H,-1).T
        basis = np.vstack((X,X[i]*X[j]))
        res = data-basis@C
        if np.linalg.norm(res)<1e-15*np.linalg.norm(data):
            break
        deriv = np.concatenate((np.einsum('it,hj->ijht',np.eye(q),b),
                                np.einsum('hi,jt->ijht',a,np.eye(k))),axis=3).reshape(q*k,H,-1)
        deriv = np.concatenate((deriv,deriv[i]*X[j,:,None]+deriv[j]*X[i,:,None]))
        J = np.concatenate((np.einsum('iht,hv->ivht',deriv,C),
                            np.einsum('ih,vt->ivht',basis,np.eye(v))),axis=3)
        update = solve(J.reshape(res.size,-1), res.ravel(),tol=1e-10).reshape(H,-1)
        a += update[:,:q]
        b += update[:,q:q+k]
        C += update[:,q+k:]
    return a[:,:,None]*b[:,None,:],C


def predict(c,probes):
    W,C = rotor(c) if 'panels' in c else direct(c)
    q,k,v = c['shape']
    out = []
    for probe in probes:
        rows = probe['steps']
        ticks = np.array([r[0] for r in rows])
        keep = np.array([r[1] for r in rows],bool)
        K = np.array([r[3]+[0.] for r in rows])
        values = np.array([r[4] for r in rows]) @ C.T
        y = 0.
        for i,row in enumerate(rows):
            idx = np.where((keep & (ticks<ticks[i]) & (ticks>=ticks[i]-probe['window'])) |
                           (ticks==ticks[i]))[0]
            if len(idx) == 1:
                y = values[i].sum()
                continue
            query = np.array(row[2]+[np.tanh(y)])
            diff = ticks[i]-ticks[idx]
            K[idx,-1] = diff/(1.+diff)
            logits = (query @ W) @ K[idx].T
            prob = np.exp(logits - np.max(logits,axis=1,keepdims=True))
            y = np.sum((prob/prob.sum(axis=1,keepdims=True)) * values[idx].T)
        out.append(y)
    return out


def refine_panel(Z,i,j,sheets):
    """Small variable-projection corrections on the logged triangle."""
    n,r = Z.shape
    for _ in range(4):
        A = Z[i]*Z[j]
        pinv = np.linalg.pinv(A)
        B = pinv @ sheets
        resid = sheets - A @ B
        if np.linalg.norm(resid) < 2e-15*np.linalg.norm(sheets):
            break
        D = np.eye(n)
        J = Z[i,:,None]*D[j,None,:]+Z[j,:,None]*D[i,None,:]
        J = J.reshape(len(i),-1)
        J -= A @ (pinv @ J)
        J = np.einsum('ihk,hl->ilhk',J.reshape(len(i),r,n),B)
        step = solve(J.reshape(sheets.size,-1),resid.ravel(),tol=1e-10)
        Z = unit(Z+step.reshape(r,n).T)
    return Z


def panel_space(panel,n):
    r = n+2+panel['pilot']
    i,j = np.triu_indices(n)
    valid = i<n-panel['loss']
    i,j = i[valid],j[valid]
    values = np.asarray(panel['bridge'])
    # Koszul flattening. Each pickup contributes [b]_cross tensor zz^T
    # of rank two. Just the fully recorded rows already have rank 2r.
    a,b,c = values.T
    O = np.zeros_like(a)
    entries = np.array([[O,-c,b],[c,O,-a],[-b,a,O]])
    K = np.zeros((3,n,3,n))
    K[:,i,:,j] = K[:,j,:,i] = entries.transpose(2,0,1)
    K = K[:,:n-panel['loss']].reshape(-1,3*n)
    s = 3*n-2*r
    L = kernel(K,s).reshape(3,n,s).transpose(0,2,1).reshape(3*s,n)
    candidates = rank_one(L,3,s)
    V = unit(solve(L,candidates))
    coeff = solve(V[i]*V[j],values)
    idx = np.argsort(np.linalg.norm(coeff,axis=1))[-r:]
    return refine_panel(V[:,idx],i,j,values)


def encoder_order(Z,angles,uniform):
    # Rows of a basis for ker Z are a projective copy of the angle
    # configuration, so only rotations and reversals of circular order
    # need testing. A pilot is excluded before computing this kernel.
    H = len(angles)
    cs,sn = np.cos(angles),np.sin(angles)
    best = np.inf
    for ids in itertools.combinations(range(Z.shape[1]),H):
        V = Z[:,ids]
        null = kernel(V,2)
        order = np.argsort(np.arctan2(null[:,1],null[:,0])%np.pi)
        for sign,offset in ([(1,0)] if uniform else itertools.product((1,-1),range(H))):
            W = V[:,order[(sign*np.arange(H)+offset)%H]]
            _,s,Y = svd(np.vstack((cs*W,sn*W)),full_matrices=False)
            if s[-1]<best:
                best = s[-1]
                result = W*Y[-1]
    return result


def align_uniform(mats):
    # For the uniform encoder a circular shift has an extra minus sign
    # on wrapped columns. Odd Fourier modes therefore transform by phases,
    # with conjugation for reversal. Fix the first panel as a reference.
    p,m,H = mats.shape
    reflections = np.array(list(itertools.product((False,True),repeat=p-1)))
    freq = np.array([3,5])
    phase = np.exp(1j*np.pi*freq[:,None]*np.arange(H)/H)
    a = (mats @ phase.T).transpose(2,1,0)
    columns = np.where(reflections[:,None,None,:],a[None,:,: ,1:].conj(),a[None,:,:,1:])
    # One null vector for each mode and choice of reflection; its entries
    # include both panel scales and the phases of the unknown shifts.
    ratios = np.linalg.solve(columns,-a[None,:,:,:1])[...,0]
    sign = 1-2*reflections
    candidates = np.where(reflections[:,None,:,None],phase[None,:,None,:],
                          phase[None,:,None,:].conj())
    values = ratios[:,:,:,None]*candidates.conj()
    error = np.sum(abs(values-values.real.mean(axis=1,keepdims=True))**2,axis=1)
    error /= np.sum(abs(values)**2,axis=1)
    j = np.argmin(np.sum(np.min(error,axis=-1),axis=-1))
    offsets = np.r_[0,np.argmin(error[j],axis=-1)]
    signs = np.r_[1,sign[j]]
    return offsets[:,None]+signs[:,None]*np.arange(H)


def rotor(c):
    H = c['heads']
    n = H-2
    uniform = c['encoder']=='uniform'
    angles = np.arange(H)*np.pi/H if uniform else np.asarray(c['encoder'])
    Ds,Zs = [],[]
    for panel in c['panels']:
        Ds.append(np.asarray(panel['drives']))
        points = panel_space(panel,n)
        Zs.append(encoder_order(points,angles,uniform))
    p = len(Ds)
    D = np.vstack(Ds)
    relations = kernel(D.T,p-1).T.reshape(p-1,p,n).transpose(1,0,2)
    Z = np.array(Zs)
    if uniform:
        perm = align_uniform(relations @ Z)
        Z = np.take_along_axis(Z,(perm%H)[:,None,:],axis=2)*(1-2*((perm//H)%2))[:,None,:]
    # Remove roundoff in the two encoder relations before lifting.
    reject = orth(np.column_stack((np.cos(angles),np.sin(angles))),2)
    Z -= (Z@reject)@reject.T
    stack = (relations @ Z).reshape(p,-1)
    multipliers = kernel(stack.T,1)
    U = unit(solve(D,(Z*multipliers[:,:,None]).reshape(-1,H)))
    # Recover signed scale and normal gain from the output monitor.
    def monitor(name,scale):
        a = np.asarray(c[name])
        return a[:,:-1] @ U,a[:,-1]/scale
    A,b = monitor('rise',SLOPE)
    R,y = monitor('spread',SLOPE**2)
    B,z = monitor('bend',CURVE)
    alpha = solve(A,b)
    pivot = kernel(A,2)
    x,t = pivot.T
    J = np.column_stack((2*alpha*x,2*alpha*t,x*x,2*x*t,t*t))
    param = solve(R**2 @ J,y-R**2 @ (alpha**2))[:2]
    for _ in range(4):
        vec = alpha+pivot@param
        param += solve(R**2 @ (2*vec[:,None]*pivot),y-R**2 @ (vec**2))
    alpha += pivot@param
    beta = solve(B**2,z)
    q,k,_ = c['shape']
    return (U*(beta/alpha)).T.reshape(-1,q,k),(alpha**2/beta)[:,None]
