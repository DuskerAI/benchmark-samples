"""Switched linear heads, including the integrating shutter readouts."""
import itertools as it
import numpy as np
import scipy.linalg as la
from algebra import svd, kernel, solve, unit, orth


def factors(idle,n):
    u,s,v = svd(idle,full_matrices=False)
    return u[:,:n]*np.sqrt(s[:n]), np.sqrt(s[:n,None])*v[:n]


def tap(t,L,R,a):
    res = np.zeros((a,L.shape[1],L.shape[1]))
    res[t['word'][0]] = np.outer(t['launch']@L,R@t['pickup'])
    return res.ravel()


def unpack_polarity(c,L,R):
    return np.array([s*tap(t,L,R,c['alphabet']) for t,s in c['polarity']]).reshape(-1,c['alphabet']*c['width']**2)


def labeled(A,P):
    # Each shutter transition is signed only up to a global sign. Find
    # the bijection to the known polarity pins.
    a,n,_ = A.shape
    rows = unit(P,1).reshape(len(P),a,n*n)
    scores = rows @ A.reshape(a,-1).T
    for perm in it.permutations(range(a)):
        vals = scores[:,np.arange(a),perm]
        sg = np.where(vals.sum(axis=0)>=0,1.,-1.)
        if np.min(vals*sg)>=-2e-10*np.max(abs(vals)):
            return A[list(perm)]*sg[:,None,None]
    return None


def joint_unmask(image,L,R):
    """Resolve signs when some single wires have several valid choices."""
    n = L.shape[1]
    rows = la.qr(L.T,pivoting=True,mode='economic')[2][:n]
    cols = la.qr(R,pivoting=True,mode='economic')[2][:n]
    U,V = np.linalg.inv(L[rows]),np.linalg.inv(R[:,cols])
    block = image[rows][:,cols]
    signs = np.array(list(it.product([1,-1],repeat=n)))
    tol = 2e-9*np.max(image)
    def options(v,full,X):
        vals = signs*v
        mask = np.max(abs(abs(vals@X)-full),axis=1)<=tol
        return np.unique(vals[mask],axis=0)
    rr = [options(block[i],image[rows[i]],V@R) for i in range(n)]
    cc = [options(block[:,j],image[:,cols[j]],U.T@L.T) for j in range(n)]
    order = sorted(range(n),key=lambda i:len(rr[i]))
    X = np.empty((n,n))
    def search(t,columns):
        if t==n:
            A = U@X@V
            if np.max(abs(abs(L@A@R)-image))<=tol:
                return A
            return None
        i = order[t]
        for vals in rr[i]:
            left = [C[C[:,i]==v] for C,v in zip(columns,vals)]
            if all(map(len,left)):
                X[i] = vals
                result = search(t+1,left)
                if result is not None:
                    return result
        return None
    return search(0,cc)


def unmask(images,L,R):
    # Resolve signs within each wire by checking membership in the
    # appropriate known subspace. A pivoted subset of n entries suffices.
    def recover(values,frame):
        n = frame.shape[1]
        idx = la.qr(frame.T,pivoting=True,mode='economic')[2][:n]
        M = frame@np.linalg.inv(frame[idx])
        signs = np.array([[1,*s] for s in it.product([-1,1],repeat=n-1)])
        vals = values[...,idx,None]*signs.T
        candidates = M @ vals
        err = np.sum((abs(candidates)-values[...,None])**2,axis=-2)
        best = np.argmin(err,axis=-1)
        return np.take_along_axis(candidates,best[...,None,None],axis=-1)[...,0]
    U = recover(images.transpose(0,2,1),L).transpose(0,2,1)
    V = recover(images,R.T)
    # The two wire-wise choices differ by an outer product of signs.
    corr = U*V
    x,_,_ = svd(corr,full_matrices=False)
    signed = np.where(np.signbit(x[:,:,0,None]*V),-images,images)
    result = np.linalg.pinv(L) @ signed @ np.linalg.pinv(R)
    err = np.linalg.norm(abs(L @ result @ R)-images,axis=(1,2))
    for j in np.nonzero(err>1e-9*np.linalg.norm(images,axis=(1,2)))[0]:
        solved = joint_unmask(images[j],L,R)
        if solved is not None:
            result[j] = solved
    return result


def mroot(x,k):
    return np.sign(x)*abs(x)**(1/k)


def contact(c,L,R):
    # Trace is unchanged by a cyclic rotation of the word. Stride is
    # prime, so the constant words stand out as singleton classes.
    s = c['stride']
    a,n = c['alphabet'],c['width']
    B = unmask(np.sqrt(np.maximum(np.array(c['shutters']),0)),L,R)
    B *= np.where(np.trace(B,axis1=1,axis2=2)<0,-1.,1.)[:,None,None]
    traces = np.trace(B,axis1=1,axis2=2)
    order = np.argsort(traces)
    groups = np.split(order,np.where(np.diff(traces[order])>1e-10*np.max(traces))[0]+1)
    singles = [g[0] for g in groups if len(g)==1]
    orbits = [g for g in groups if len(g)==s]
    # For C = A_i A_w and D = A_w A_i, C X = X D has a solution
    # commuting with A_i^s. This avoids choosing matrix root branches.
    eye = np.eye(n)
    def sylvester(U,V):
        return np.kron(U,eye)-np.kron(eye,V.T)
    A = []
    rng = np.random.default_rng(13)
    rng.shuffle(orbits)
    equations = [(i,j,sylvester(B[i],B[j])/np.linalg.norm(B[i]))
                 for g in orbits[:32] for i,j in it.permutations(g,2)]
    for h in singles:
        P = B[h]
        commute = sylvester(P,P)/np.linalg.norm(P)
        best = np.inf
        for i,j,eq in equations:
            _,sv,z = svd(np.vstack((commute,eq)),full_matrices=False)
            if sv[-1]>2e-6:
                continue
            X = z[-1].reshape(n,n)
            Y = np.linalg.matrix_power(X,s)
            ratio = np.vdot(P,Y)/np.vdot(Y,Y)
            err = np.linalg.norm(Y*ratio-P)/np.linalg.norm(P)
            # Some rotations isolate a poorly determined direction,
            # particularly when a token has a small eigenvalue. Prefer
            # a separated singular vector and use multiple witnesses.
            score = err + (sv[-1]+2e-15)/max(sv[-2],1e-16)
            if score<best:
                best = score
                candidate = X*mroot(ratio,s)
                if score < 2e-12:
                    break
        if best>1e-6:
            return contact_roots(B,singles,s,n)
        consistent = [eq for _,_,eq in equations
                      if np.linalg.norm(eq@candidate.ravel()) < 1e-8*np.linalg.norm(candidate)]
        if consistent:
            X = kernel(np.vstack([commute,*consistent]),1).reshape(n,n)
            Y = np.linalg.matrix_power(X,s)
            X *= mroot(np.vdot(P,Y)/np.vdot(Y,Y),s)
            if np.linalg.norm(X-candidate)<1e-4*np.linalg.norm(X):
                candidate = X
        A.append(candidate)
    return np.array(A)


def contact_roots(B,singles,s,n):
    # Alternate reconstruction for poorly conditioned cyclic intertwiners.
    from scipy.spatial import cKDTree
    tree = cKDTree(np.vstack((B,-B)).reshape(-1,n*n))
    pools = []
    for i in singles:
        eig,Z = np.linalg.eig(B[i].astype(complex))
        R = np.linalg.inv(Z)
        pairs = [k for k,t in enumerate(eig) if t.imag>1e-9]
        options = []
        for phases in it.product(range(s),repeat=len(pairs)):
            roots = mroot(eig.real,s).astype(complex)
            roots[abs(eig)<1e-12*max(abs(eig))] = 0.
            for k,y in zip(pairs,phases):
                roots[k] = np.exp((np.log(eig[k])+2j*np.pi*y)/s)
                roots[np.argmin(abs(eig-eig[k].conjugate()))] = roots[k].conjugate()
            options.append(((Z*roots)@R).real)
        pools.append(np.array(options))
    result = []
    for i,pool in enumerate(pools):
        cost = np.zeros(len(pool))
        for j,other in enumerate(pools):
            if i!=j:
                V = np.linalg.matrix_power(pool,s-1)[:,None] @ other
                cost += tree.query(V.reshape(len(pool),len(other),-1))[0].min(axis=1)
        result.append(pool[cost.argmin()])
    return np.asarray(result)


def tensor_basis(d,sym):
    i,j = np.triu_indices(d,k=0 if sym else 1)
    E = np.zeros((d,d,len(i)))
    E[i,j,np.arange(len(i))] = np.where(i==j,1.,2**-0.5)
    E[j,i,np.arange(len(i))] = np.where(i==j,1.,(1 if sym else -1)*2**-0.5)
    return E


def lift(X,E):
    return np.einsum('ikp,...ij,...kl,jlq->...pq',E,X,X,E,optimize=True)


def ports(X,sym,E):
    if sym:
        return np.einsum('ij,ik,jkp->ip',X,X,E)
    return np.einsum('ikp,ij,kl,jlq->pq',tensor_basis(len(X),False),X,X,E,optimize=True)


def unlift(Y,E,sym):
    n,m = E.shape[0],E.shape[-1]
    if sym:
        # Symmetric square has entries A_ij A_kl averaged over the
        # symmetries. Its images of e_j^2 give whole columns up to sign.
        X = np.empty((n,n))
        for j in range(n):
            col = (E.reshape(n*n,m) @ Y @ E[j,j]).reshape(n,n)
            vals,U = np.linalg.eigh(col)
            X[:,j] = U[:,-1]*np.sqrt(abs(vals[-1]))
    else:
        # On the exterior square, all planes A_j wedge A_k with fixed j
        # meet in the line A_j. Find it as the kernel of exterior products.
        X = np.empty((n,n))
        a,b,c = np.array(list(it.combinations(range(n),3))).T
        for j in range(n):
            columns = (E[j]@Y.T@E.reshape(n*n,m).T).reshape(n,n,n)
            K = np.zeros((n,len(a),n))
            k = np.arange(len(a))
            K[:,k,a] = columns[:,b,c]
            K[:,k,b] = columns[:,c,a]
            K[:,k,c] = columns[:,a,b]
            X[:,j] = kernel(K.reshape(-1,n),1)[:,0]
        # Recover magnitudes from pairwise products.
        B = lift(X,E)
        prod = np.sum(Y*B,axis=0)/np.sum(B**2,axis=0)
        i,j = np.triu_indices(n,k=1)
        X *= np.exp(solve(np.eye(n)[i]+np.eye(n)[j],np.log(np.maximum(abs(prod),1e-30))))
    signs = np.array([[1,*s] for s in it.product([1,-1],repeat=n-1)])
    choices = X*signs[:,None,:]
    cand = lift(choices,E)
    return choices[np.argmin(np.linalg.norm(cand-Y,axis=(1,2)))]


def exposure(A,E,s,p,q,deriv=False):
    B = lift(A,E)
    T = B.sum(axis=0)
    m = len(T)
    powers = [np.eye(m)]
    for _ in range(s):
        powers.append(powers[-1]@T)
    out = np.stack([powers[i] @ B @ powers[s-1-i] for i in (p,q)])
    if not deriv:
        return out
    # Differential of Sym^2 or wedge^2 in each transition entry.
    a,n,_ = A.shape
    dB = 2*np.einsum('ikp,akl,jlq->aijpq',E,A,E,optimize=True).reshape(-1,m,m)
    dP = [np.zeros_like(dB)]
    for i in range(s):
        dP.append(dP[-1]@T + powers[i]@dB)
    diff = []
    for i in (p,q):
        j = s-1-i
        J = dP[i][:,None] @ B @ powers[j] + powers[i] @ B @ dP[j][:,None]
        J[np.arange(A.size),np.repeat(np.arange(a),n*n)] += powers[i] @ dB @ powers[j]
        diff.append(J)
    return out,np.stack(diff,axis=1).reshape(A.size,-1).T


def refine_exposure(A,E,s,p,q,images):
    norm = np.linalg.norm(images)
    for _ in range(12):
        pred,J = exposure(A,E,s,p,q,True)
        resid = (images-pred).ravel()
        err = np.linalg.norm(resid)
        if err<1e-14*norm:
            break
        step = solve(J,resid,tol=1e-12).reshape(A.shape)
        for d in [1.,0.5,0.2,0.05]:
            B = A+d*step
            if np.linalg.norm(exposure(B,E,s,p,q)-images)<err:
                A = B
                break
        else:
            break
    return A,np.linalg.norm(exposure(A,E,s,p,q)-images)/norm


def integrated(c,L,R,pol):
    # In either square representation the products are ordinary matrix
    # products. A trigger at p records T^p B_i T^(s-p-1), T=sum B_i.
    a,n,s = c['alphabet'],c['width'],c['stride']
    sym = c['mode']=='flux'
    E = tensor_basis(n,sym)
    I = np.linalg.pinv(ports(L,sym,E)) @ np.array(c['shutters']) @ np.linalg.pinv(ports(R.T,sym,E)).T
    m = I.shape[-1]
    # The two totals agree. One known exposure fixes the global scale.
    g = kernel(I.reshape(2*a,-1).T,1).reshape(2,a)
    I *= abs(g/g[0,0])[:,:,None,None]
    M = I[0].sum(axis=0)
    # Paired exposures have the same trace. Use higher trace moments too.
    tr = lambda Y: np.trace(Y,axis1=-2,axis2=-1)
    sig = np.stack((tr(I),tr(I@I),tr(I@I@I),tr(I@M)),axis=2)
    sig /= np.maximum(np.max(abs(sig),axis=(0,1)),1e-30)
    perm = min(it.permutations(range(a)),key=lambda k:np.linalg.norm(sig[0]-sig[1,list(k)]))
    I[1] = I[1,list(perm)]
    # The simultaneous intertwiner is proportional to T^(q-p).
    G = np.vstack([np.kron(Y,np.eye(m))-np.kron(np.eye(m),X.T) for X,Y in zip(*I)])
    raw = kernel(G,1).reshape(m,m)
    Ps = np.linalg.matrix_power(raw,s)
    candidates = []
    for delta in range(1,s):
        Md = np.linalg.matrix_power(M,delta)
        S = raw*mroot(np.vdot(Ps,Md)/np.vdot(Ps,Ps),s)
        # gcd(delta,s)=1. Take the branch matching the full power M.
        if delta==1:
            T = S
        else:
            z,V = np.linalg.eig(S.astype(complex))
            U = np.linalg.inv(V)
            roots = np.exp((np.log(z)[:,None]+2j*np.pi*np.arange(delta))/delta)
            mu = np.diag(U@M@V)
            eig = roots[np.arange(m),np.argmin(abs(roots**s-mu[:,None]),axis=1)]
            T = ((V*eig)@U).real
        powers = [np.linalg.matrix_power(T,i) for i in range(s+1)]
        terr = np.linalg.norm(powers[s]-M)/np.linalg.norm(M)
        for p in range(s-delta):
            q = p+delta
            # Simultaneously invert both banks for the individual lifts.
            H = np.vstack([np.kron(powers[i],powers[s-i-1].T) for i in (p,q)])
            B = solve(H,I.transpose(0,2,3,1).reshape(-1,a),tol=1e-10).T.reshape(a,m,m)
            X = np.array([unlift(Y,E,sym) for Y in B])
            err = np.linalg.norm(exposure(X,E,s,p,q)-I)/np.linalg.norm(I)
            candidates.append((err+terr,p,q,X))
    best = np.inf
    result = None
    for _,p,q,X in sorted(candidates,key=lambda t:t[0]):
        A,err = refine_exposure(X,E,s,p,q,I)
        if err < best:
            ordered = labeled(A,pol)
            if ordered is not None:
                best,result = err,ordered
                if err<1e-9:
                    break
    return result


def shift_space(B,a,n,s):
    """Enforce X_i B_(w,j) = B_(i,w) X_j for all middle words w."""
    rng = np.random.default_rng(492)
    BV = B.reshape(a,-1,n,n).transpose(0,2,1,3).reshape(a*n,-1)
    F = orth(BV)
    if F.shape[1] == n:
        # The vertical concatenation of all X_i has the same column
        # space as BV. Parametrize X_i=F_i Z and intertwine in n dimensions.
        G = (F.T @ BV).reshape(n,-1,n).transpose(1,0,2)
        F = F.reshape(a,n,n)
        C = (G[:,None] @ F).reshape(-1,n,n)
        v = np.eye(n)
        coeff = rng.normal(size=(min(6,len(B)),len(B)))
        left = (coeff @ B.reshape(len(B),-1)).reshape(-1,n,n)
        right = (coeff @ C.reshape(len(C),-1)).reshape(-1,n,n)
        system = np.vstack([np.kron(v,L.T)-np.kron(R,v) for L,R in zip(left,right)])
        base = kernel(system,tol=1e-10).T.reshape(-1,n,n)
        return (F @ base[:,None]).reshape(len(base),-1).T
    # If even a whole bank is deficient, keep both end indices free.
    d = a*n*n
    left = B.reshape(-1,a,n,n)
    right = B.reshape(a,-1,n,n).transpose(1,0,2,3)
    V = np.eye(d)
    for step in range(3):
        coeff = rng.normal(size=(2,len(left)))
        A = (coeff@left.reshape(len(left),-1)).reshape(2,a,n,n)
        C = (coeff@right.reshape(len(left),-1)).reshape(2,a,n,n)
        X = V.T.reshape(-1,a,n,n)
        system = []
        for w in range(2):
            diff = X[:,:,None] @ A[w] - C[w,:,None] @ X[:,None,:]
            system.append(diff.reshape(len(X),-1).T)
        mat = np.vstack(system)
        if np.linalg.norm(mat)<1e-10*np.linalg.norm(B):
            break
        V = V @ kernel(mat,tol=1e-10)
    return V


def product_map(B,U,a,n,s):
    """Compress burst polynomials using the measured prefix spaces.

    At cut l the true stacked prefixes have n columns, and these lie
    in the range of the l-th burst unfolding whenever its rank is n.
    Store the remaining dependence on the transition coordinates as
    successive small bilinear maps.
    """
    k = U.shape[1]
    V = U.T.reshape(k,a,n,n)
    F = np.eye(n)
    Z = np.eye(n)[None]
    cores = []
    for l in range(1,s+1):
        M = B.reshape(a**l,-1,n,n).transpose(0,2,1,3).reshape(a**l*n,-1)
        G = orth(M)
        if G.shape[1]!=n:
            return None
        blocks = G.reshape(-1,a,n,n).transpose(1,0,2,3).reshape(a,-1,n)
        left = blocks.transpose(0,2,1) @ F
        vals = sum((left[t] @ Z)[:,None] @ V[:,t] for t in range(a))
        new = orth(vals.reshape(-1,n*n).T,tol=1e-10)
        cores.append((vals.reshape(-1,n*n) @ new).reshape(len(Z),k,-1))
        Z = new.T.reshape(-1,n,n)
        F = G
    target = new.T @ (G.T @ M).ravel()

    def apply(x):
        z = x @ cores[0][0]
        J = cores[0][0]
        for core in cores[1:]:
            r = core.shape[2]
            left = (z @ core.reshape(len(z),-1)).reshape(k,r)
            right = np.einsum('ijk,j->ik',core,x)
            J = left + J @ right
            z = x @ left
        return z-target,J.T
    return apply


def random_bursts(B,U,a,n,s):
    rng = np.random.default_rng(635)
    sel = unit(rng.normal(size=(s,3,a)),2)
    coeff = np.ones((3,1))
    for p in sel:
        coeff = (coeff[:,:,None]*p[:,None,:]).reshape(3,-1)
    target = (coeff @ B.reshape(-1,n*n)).reshape(3,n,n)
    W = np.einsum('tsa,kaji->tksji',sel,U.T.reshape(-1,a,n,n))
    def apply(x):
        A = np.einsum('tkaji,k->taji',W,x)
        X,J = A[0],W[0]
        for j in range(1,s):
            X,J = X@A[j],J@A[j]+X@W[j]
        return (X-target).ravel(),J.reshape(len(x),-1).T
    return apply


def discrete_branches(poly,k,s,D,levels,A,E,values,P):
    """Enumerate the branches of a product of independent scalar channels.

    For f(x) = C (H x)**s, two generic Jacobians have generalized
    eigenvectors H^-1. Use a third evaluation to verify this structure
    before enumerating the real roots, including conjugate pairs.
    """
    if k>16:
        return None
    rng = np.random.default_rng(5876)
    zero = np.zeros(k)
    target = -poly(zero)[0]
    if len(target)<k:
        return None
    for _ in range(4):
        u,v,t = unit(rng.normal(size=(3,k)),1)
        J,K = poly(u)[1],poly(v)[1]
        D1 = svd(K,compute_uv=False)
        if D1[-1]<1e-10*D1[0]:
            continue
        eig,V = np.linalg.eig(solve(K,J))
        if np.linalg.cond(V)>1e6:
            continue
        basis = V*np.linalg.solve(V,u)
        if np.linalg.cond(basis)>1e5:
            continue
        powers = J @ basis / s
        if np.linalg.norm(powers@np.linalg.solve(basis,t)**s-target-poly(t)[0])>1e-7*np.linalg.norm(target):
            continue
        rhs = solve(powers,target)
        x = np.zeros((1,k))
        for j,r in enumerate(eig):
            if r.imag<0:
                continue
            if not r.imag:
                amp = mroot(rhs[j].real,s)
                opts = amp*basis[:,j].real[None,:]
                if s%2==0:
                    opts = np.vstack((opts,-opts))
            else:
                roots = np.exp((np.log(complex(rhs[j]))+2j*np.pi*np.arange(s))/s)
                opts = 2*(roots[:,None]*basis[:,j]).real
            x = (x[:,None]+opts[None]).reshape(-1,k)
        cost = np.sum((x@D.T-levels)**2,axis=1)
        cost += np.sum(((x@A.T)*(x@E.T)-values)**2,axis=1)
        for i in range(0,len(P),16):
            cost += np.sum(np.minimum(x@P[i:i+16].T,0.)**2,axis=1)
        return x[cost.argmin()]
    return None


def direct(c,L,R,pol,B=None):
    """Solve the small system left by shift identities and signed levels."""
    import scipy.optimize as opt
    import time
    start = time.monotonic()
    s,a,n = c['stride'],c['alphabet'],c['width']
    if B is None:
        B = np.linalg.pinv(L) @ np.array(c['bursts']) @ np.linalg.pinv(R)
    U = shift_space(B,a,n,s)
    k = U.shape[1]
    scale = (np.linalg.norm(B)/np.sqrt(n))**(1./s)*np.sqrt(n)
    if scale==0:
        scale = np.sqrt(a*n)
    U *= scale
    def rows(items):
        if not items:
            return np.empty((0,k))
        W = np.stack([tap(t,L,R,a) for t in items])
        basis = W @ U
        # Some side taps can vanish identically in the shift space.
        basis[np.linalg.norm(basis,axis=1)<1e-12*scale*np.linalg.norm(W,axis=1)] = 0
        return basis
    D = rows([t for t,y in c['levels']])
    levels = np.array([y for t,y in c['levels']])
    A = rows([t for t,w,y in c['pairs']])
    E = rows([w for t,w,y in c['pairs']])
    values = np.array([y for t,w,y in c['pairs']])
    P = pol@U
    if len(D):
        norm = np.linalg.norm(D,axis=1)
        norm = np.where(norm==0,1.,norm)
        D,levels = D/norm[:,None],levels/norm
    if len(P):
        P = unit(P,1)
    if len(A):
        u,v = np.linalg.norm(A,axis=1),np.linalg.norm(E,axis=1)
        u,v = np.where(u==0,1.,u),np.where(v==0,1.,v)
        A,E,values = A/u[:,None],E/v[:,None],values/(u*v)
    center = solve(D,levels,tol=1e-10) if len(D) else np.zeros(k)
    free = kernel(D,tol=1e-10)
    matrices = lambda x:(U@x).reshape(a,n,n)
    if free.shape[1]==0:
        return matrices(center)
    if k==1:
        T = matrices(np.ones(1))
        Z = T
        for _ in range(1,s):
            Z = (Z[:,None]@T).reshape(-1,n,n)
        alpha = mroot(np.vdot(B,Z)/np.vdot(Z,Z),s)
        if s%2==0 and np.sum(P)*alpha<0:
            alpha = -alpha
        return alpha*T
    poly = product_map(B,U,a,n,s)
    if poly is None:
        poly = random_bursts(B,U,a,n,s)
    norm_poly = np.linalg.norm(poly(np.zeros(k))[0])
    if norm_poly==0:
        norm_poly = np.sqrt(n)
    rng = np.random.default_rng(7634)
    roots = []
    branch = discrete_branches(poly,k,s,D,levels,A,E,values,P)
    if branch is not None:
        roots.append(branch)
    if len(P):
        # Fit a signed separator to initialize inside the polarity cone.
        startP = solve(P,np.ones(len(P))/np.sqrt(k),tol=1e-7)
        roots.extend([startP,P.mean(0)])
    if np.linalg.norm(center)>1e-7:
        roots.append(center)
    if len(A):
        # A linear relaxation in xx^T supplies an additional signed start.
        rowsQ = (A[:,:,None]*E[:,None,:]+E[:,:,None]*A[:,None,:])*0.5
        mat = solve(rowsQ.reshape(len(A),k*k),values).reshape(k,k)
        _,Q = np.linalg.eigh(mat)
        v = Q[:,-1]
        if P.sum(axis=0)@v+levels@(D@v)<0:
            v = -v
        roots.extend([v,-v])
    best = np.inf
    bestx = center
    def check(x):
        Z = T = matrices(x)
        for _ in range(1,s):
            Z = (Z[:,None]@T).reshape(-1,n,n)
        return np.linalg.norm(Z-B)/(np.linalg.norm(B) or 1.)
    # The true branch has zero cost including all side measurements.
    # Vary the relative weights on restarts to escape isolated false fits.
    for rep in range(2800):
        if rep>2 and time.monotonic()-start>55:
            break
        if rep<len(roots):
            x = roots[rep]
        elif rep%5==4:
            x = bestx + rng.normal(size=k)*rng.uniform(.15,1.15)/np.sqrt(k)
        else:
            x = rng.normal(size=k)
            if len(P) and x@P.sum(0)<0:
                x *= -1
        if x is not branch and rep%5!=4 and np.linalg.norm(x)>1e-12:
            x = unit(x) * (1 if rep<len(roots) else rng.uniform(.5,1.6))
        if rep<len(roots):
            w1 = w2 = 1.
        else:
            w1,w2 = 10**rng.uniform(-1.1,1.3,size=2)
        qs = w1*k/np.sqrt(max(1,len(A)))
        ps = w2*np.sqrt(k/max(1,len(P)))
        def both(z):
            x = center+free@z
            res,J = poly(x)
            l,r = A@x,E@x
            yp = P@x
            values0 = np.concatenate((res/norm_poly,qs*(l*r-values),ps*np.minimum(yp,0)))
            jac = np.vstack((J/norm_poly,qs*(l[:,None]*E+r[:,None]*A),ps*(yp<0)[:,None]*P))
            return values0,jac@free
        memo = [None,None]
        def fn(z):
            if memo[0] is None or np.any(z!=memo[0]):
                memo[:] = z.copy(),both(z)
            return memo[1]
        z = opt.least_squares(lambda z:fn(z)[0],free.T@(x-center),
                              jac=lambda z:fn(z)[1],method='lm',max_nfev=100,
                              xtol=1e-13,ftol=1e-12,gtol=1e-13).x
        x = center+free@z
        err = (np.linalg.norm(poly(x)[0])/norm_poly + np.linalg.norm((A@x)*(E@x)-values)
               +np.linalg.norm(np.minimum(P@x,0)))
        if err<best:
            if err<1e-7:
                err += check(x)
            if err<best:
                best,bestx = err,x
                if err < 2e-10:
                    break
    return matrices(bestx)


def predict(c,probes):
    n = c['width']
    L,R = factors(np.array(c['idle']),n)
    pol = unpack_polarity(c,L,R)
    mode = c.get('mode')
    stride = c['stride']
    bursts = None
    if mode=='contact':
        T = labeled(contact(c,L,R),pol)
    elif mode in ('flux','area'):
        T = integrated(c,L,R,pol)
    else:
        bursts = np.linalg.pinv(L) @ np.asarray(c['bursts']) @ np.linalg.pinv(R)
        T = direct(c,L,R,pol,bursts)
    result = []
    for probe in probes:
        x = probe['launch'] @ L
        word = probe['word']
        i = 0
        # Use measured products for complete bursts on direct samplers.
        if bursts is not None:
            while i+stride<=len(word):
                index = 0
                for token in word[i:i+stride]:
                    index = index*c['alphabet']+token
                x = x @ bursts[index]
                i += stride
        for token in word[i:]:
            x = x @ T[token]
        result.append(x @ R @ probe['pickup'])
    return result
