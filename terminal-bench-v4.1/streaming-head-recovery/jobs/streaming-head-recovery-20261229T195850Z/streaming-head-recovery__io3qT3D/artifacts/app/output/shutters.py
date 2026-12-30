"""Order and undo the Duplex shutter measurements in state coordinates."""
import numpy as np
import scipy.linalg as la
from scipy.spatial import cKDTree
from itertools import product, permutations, combinations
from algebra import kernel,rng


def identify(A,polarities):
    # Resolve the remaining discrete ambiguity in the single clocks.
    n = len(A)
    options = []
    for i in range(n):
        cand = []
        for j,M in enumerate(A):
            for sign in (1,-1):
                if all((x@M@y)*sign*z>0 for u,x,y,z in polarities if u==i):
                    cand.append((j,sign))
        options.append(cand)
    for assignment in product(*options):
        if len({j for j,s in assignment})==n:
            return np.array([A[j]*s for j,s in assignment])


def unsquare(images,L,R):
    # A pivot set of rows fixes each entire column once the signs
    # there are known. Use the other rows to test the sign choices.
    width = L.shape[1]
    idx = la.qr(L.T,pivoting=True)[2][:width]
    jdx = la.qr(R,pivoting=True)[2][:width]
    P = L @ np.linalg.inv(L[idx])
    Q = np.linalg.solve(R[:,jdx],R)
    choices = np.array([(1,)+s for s in product([-1.,1.],repeat=width-1)])
    V = np.sqrt(np.maximum(images,0.))
    W = V[:,:,jdx]
    cand = P @ (W[:,None,idx,:]*choices[None,:,:,None])
    err = np.linalg.norm(abs(cand)-W[:,None],axis=2)
    cols = np.take_along_axis(cand,err.argmin(axis=1)[:,None,None,:],axis=1)[:,0]
    # Only the pivot columns need to be assigned a relative sign. This
    # discrete step still works when the real linear kernel is larger.
    T = (cols[:,None]*choices[None,:,None])@Q
    loss = np.linalg.norm(abs(T)-V[:,None],axis=(2,3))
    X = T[np.arange(len(V)),loss.argmin(axis=1)]
    for a in np.flatnonzero(loss.min(axis=1)>1e-9*np.linalg.norm(V,axis=(1,2))):
        # A column can have several candidates even if the entire
        # shutter is unambiguous. Match the row constraints as well.
        signs = np.vstack((choices,-choices))
        tests = np.abs((V[a,:,jdx].T[:,None,:]*signs)@Q)
        ok = np.linalg.norm(tests-V[a,:,None,:],axis=2)<1e-9*la.norm(V[a])
        poss = [np.flatnonzero(err[a,:,i]<1e-9*la.norm(V[a])) for i in range(width)]
        def search(i,valid,columns):
            if i==width:
                return np.column_stack(columns)@Q
            for c in poss[i]:
                for side in ([1] if i==0 else [1,-1]):
                    v = side*cand[a,c,:,i]
                    sub = valid&(abs(v[:,None]-W[a,:,i,None]*signs[:,i])<1e-9*la.norm(V[a]))
                    if sub.any(axis=1).all():
                        ans = search(i+1,sub,columns+[v])
                        if ans is not None:
                            return ans
        X[a] = search(0,ok,[])
    transfers = V*np.where(X<0,-1,1)
    return np.linalg.pinv(L)@transfers@np.linalg.pinv(R)


def real_roots(M,s):
    vals,U = np.linalg.eig(M)
    w = len(vals)
    options = []
    for i,v in enumerate(vals):
        if abs(v)<1e-11*max(abs(vals)):
            vals[i]=0.
        elif v.imag==0:
            vals[i] = np.sign(v.real)*abs(v)**(1/s)
        elif v.imag>0:
            j = abs(vals-v.conjugate()).argmin()
            roots = v**(1/s)*np.exp(2j*np.pi*np.arange(s)/s)
            options.append((i,j,roots))
    inv = np.linalg.inv(U)
    for choice in product(range(s),repeat=len(options)):
        z = vals.copy()
        for a,(i,j,roots) in zip(choice,options):
            z[i],z[j] = roots[a],roots[a].conj()
        yield ((U*z)@inv).real


def words(A,s):
    B = A
    for _ in range(s-1):
        B = (B[:,None]@A).reshape(-1,*A.shape[1:])
    return B


def contact(c,L,R,pol):
    s,n = c['stride'],c['alphabet']
    M = unsquare(np.asarray(c['shutters']),L,R)
    # All nonconstant words occur in cyclic orbits of prime length s.
    # Members of an orbit have the same characteristic polynomial, up
    # to the overall sign. The singletons are exactly the pure powers.
    desc = np.array([np.abs(np.trace(np.linalg.matrix_power(M,i),axis1=1,axis2=2))
                     for i in range(1,4)]).T
    desc /= np.maximum(desc.max(axis=0),1e-24)
    dist = cKDTree(desc).query(desc,k=2)[0][:,1]
    pure = M[dist.argsort()[-n:]]
    candidates = [np.array(list(real_roots(T,s))) for T in pure]
    B = np.concatenate((M,-M))
    tree = cKDTree(B.reshape(len(B),-1))
    def err(T):
        flat = T.reshape(-1,T.shape[-1]**2)
        return tree.query(flat)[0]/np.maximum(1e-9,np.linalg.norm(flat,axis=1))
    # Any compatible pair of roots also makes both mixed products
    # with a single letter different from its neighbors.
    checks = {}
    for i,j in combinations(range(n),2):
        A,C = candidates[i],candidates[j]
        checks[i,j] = (err(np.linalg.matrix_power(A,s-1)[:,None]@C)
                       +err(A[:,None]@np.linalg.matrix_power(C,s-1))).reshape(len(A),len(C))
    score = np.zeros(tuple(map(len,candidates)))
    for (i,j),values in checks.items():
        dims = [1]*n
        dims[i],dims[j] = values.shape
        score += values.reshape(dims)
    best = np.inf
    ans = None
    for flat in np.argsort(score.ravel())[:12]:
        choice = np.unravel_index(flat,score.shape)
        A = np.array([X[j] for X,j in zip(candidates,choice)])
        # Refit to the signed, matched products to avoid amplifying
        # roundoff in a small eigenvalue of a pure power. Test polarity
        # after this correction so that small readings have reliable signs.
        for _ in range(6):
            C = words(A,s)
            ix = tree.query(C.reshape(len(C),-1))[1]
            residual = (B[ix]-C).ravel()
            if la.norm(residual)<1e-13*la.norm(C):
                break
            J = word_jacobian(A,s)
            dx = la.lstsq(J,residual,lapack_driver='gelsy')[0]
            A += dx.reshape(A.shape)
            if la.norm(dx)<1e-12:
                break
        fit = la.norm(residual)/la.norm(C)
        if fit<best:
            signed = identify(A,pol)
            if signed is not None:
                best,ans = fit,signed
                if best<1e-10:
                    break
    return ans


def word_jacobian(A,s):
    n,w,_ = A.shape
    idx = np.indices((n,)*s).reshape(s,-1)
    J = np.zeros((n**s,w,w,n,w,w))
    P = np.broadcast_to(np.eye(w),(n**s,w,w))
    for i,a in enumerate(idx):
        T = np.eye(w)
        for b in idx[i+1:]:
            T = T@A[b]
        J[np.arange(len(a)),:,:,a] += P[:,:,None,:,None]*np.broadcast_to(T,P.shape).transpose(0,2,1)[:,None,:,None,:]
        P = P@A[a]
    return J.reshape(-1,A.size)


def lift(A,area):
    # Exterior or symmetric square in orthonormal pair coordinates.
    a,b = np.triu_indices(A.shape[-2],int(area))
    i,j = np.triu_indices(A.shape[-1],int(area))
    X = A[...,a[:,None],i]*A[...,b[:,None],j]
    Y = A[...,b[:,None],i]*A[...,a[:,None],j]
    if area:
        return X-Y
    return (X+Y)*np.where(a==b,2**-.5,1.)[:,None]*np.where(i==j,2**-.5,1.)


def undo_lift(M,w,area):
    # In exterior coordinates, each column pair gives a decomposable
    # bivector. Intersect its planes to find individual column lines.
    i,j = np.triu_indices(w,int(area))
    def one(T):
        if area:
            a,b,c = np.array(list(combinations(range(w),3))).T
            F = np.zeros((len(i),w,w))
            F[:,i,j] = T.T
            F[:,j,i] = -T.T
            E = np.eye(w)
            planes = (F[:,a,b,None]*E[c]+F[:,b,c,None]*E[a]+F[:,c,a,None]*E[b])
            V = np.array([kernel(planes[(i==t)|(j==t)].reshape(-1,w),1).ravel()
                          for t in range(w)]).T
        else:
            X = np.zeros((w,w,w))
            X[:,i,j] = X[:,j,i] = T[:,i==j].T*np.where(i==j,1.,2**-.5)
            V = np.linalg.eigh(X)[1][:,:,-1].T
        # Fit all pair products of the unknown scales. Discrete sign
        # enumeration is tiny here and allows rank-deficient tokens.
        B = lift(V,area)
        norm = np.sum(B**2,axis=0)
        val = np.sum(B*T,axis=0)/np.maximum(1e-30,norm)
        A = np.eye(w)[i]+np.eye(w)[j]
        wt = np.sqrt(norm)*abs(val)
        log = np.linalg.lstsq(wt[:,None]*A,wt*np.log(np.maximum(1e-30,abs(val))),rcond=None)[0]
        sign = np.array([(1,)+s for s in product([1,-1],repeat=w-1)])
        cost = ((sign[:,i]*sign[:,j])@(norm*val))
        return V*(sign[cost.argmax()]*np.exp(np.clip(log,-20,20)))
    U = one(M)
    err = la.norm(lift(U,area)-M)
    if err>1e-8*la.norm(M):
        Q = la.qr(rng.normal(size=(w,w)))[0]
        V = one(M@lift(Q,area))@Q.T
        if la.norm(lift(V,area)-M)<err:
            U = V
    return U


def matrix_power_pair(X,T,s):
    # Scale X, known up to a real scalar, so X^s = T.
    Y = np.linalg.matrix_power(X,s)
    a = np.sum(Y*T)/np.sum(Y*Y)
    return X*(np.sign(a)*abs(a)**(1/s))


def integrated(c,L,R,pol):
    area = c['mode']=='area'
    w,s,n = L.shape[1],c['stride'],c['alphabet']
    left,right = lift(L,area),lift(R,area)
    if not area:
        left = left[np.triu_indices(len(L))[0]==np.triu_indices(len(L))[1]]
        right = right[:,np.triu_indices(R.shape[1])[0]==np.triu_indices(R.shape[1])[1]]
    data = np.asarray(c['shutters'])
    A,B = np.linalg.pinv(left)@data@np.linalg.pinv(right)
    # Both totals are the same power of the sum S of lifted tokens.
    # The fixed first gain sets the scale of this dependence.
    coeff = kernel(np.vstack((A,-B)).reshape(2*n,-1).T,1).ravel()
    coeff /= coeff[0]
    A *= coeff[:n,None,None]
    B *= coeff[n:,None,None]
    T = (A.sum(axis=0)+B.sum(axis=0))*.5
    # Match the two banks by conjugacy invariants.
    def signature(Y):
        return np.stack([np.trace(Y,axis1=1,axis2=2),
                         np.trace(Y@Y,axis1=1,axis2=2),
                         np.trace(Y@T,axis1=1,axis2=2)],axis=1)
    u,v = signature(A),signature(B)
    perm = min(permutations(range(n)),key=lambda p: la.norm(u-v[list(p)]))
    B = B[list(perm)]
    target = np.array([A,B])
    # B_i X = X A_i with X proportional to S^(q-p).
    b = len(T)
    E = np.eye(b)
    eq = (B[:,:,:,None,None]*E[None,None,None,:,:]).transpose(0,1,4,2,3)
    eq = eq-E[None,:,None,:,None]*A.transpose(0,2,1)[:,None,:,None,:]
    X = kernel(eq.reshape(-1,b*b),1).reshape(b,b)
    X /= la.norm(X,2)
    t_norm = la.norm(T,2)
    trials = []
    for gap in range(1,s):
        Z = matrix_power_pair(X,np.linalg.matrix_power(T,gap),s)
        # S^s and S^gap commute. Since gcd(s,gap)=1 the eigenvalue
        # of S on each simultaneous eigenspace is determined uniquely.
        vals,U = np.linalg.eig(Z+.37*T*t_norm**(gap/s-1))
        V = np.linalg.inv(U)
        a = np.diag(V@T@U).astype(complex)
        bval = np.diag(V@Z@U).astype(complex)
        r = a[:,None]**(1/s)*np.exp(2j*np.pi*np.arange(s)/s)
        value = r[np.arange(len(T)),abs(r**gap-bval[:,None]).argmin(axis=1)]
        if gap==1:
            value = bval
        if gap>1:
            value = abs(bval)**(1/gap)*np.exp(1j*(np.angle(value)+np.angle(bval/value**gap)/gap))
        S = ((U*value)@V).real
        inv = np.linalg.pinv(S,rcond=1e-11)
        neg = [np.linalg.matrix_power(inv,i) for i in range(s)]
        for p in range(s-gap):
            q = p+gap
            M = (neg[p]@A@neg[s-1-p]+neg[q]@B@neg[s-1-q])*.5
            U0 = np.array([undo_lift(Z0,w,area) for Z0 in M])
            score = la.norm(lift(U0,area)-M)/max(1e-15,la.norm(M))
            trials.append((score,p,q,U0))
    best = np.inf
    for score,p,q,A0 in sorted(trials,key=lambda t:t[0]):
        if best<1e-11:
            break
        def predict(tokens):
            M = lift(tokens,area)
            S = M.sum(axis=0)
            powers = [np.linalg.matrix_power(S,i) for i in range(s)]
            return np.stack([powers[i]@M@powers[s-i-1] for i in (p,q)])
        for _ in range(12):
            err = target-predict(A0)
            if la.norm(err) < 1e-14*la.norm(target):
                break
            J = np.array([predict(A0+1e-25j*e).imag.ravel()/1e-25
                          for e in np.eye(A0.size).reshape(-1,*A0.shape)])
            dx = la.lstsq(J.T,err.ravel(),cond=1e-12,lapack_driver='gelsy')[0]
            if la.norm(dx)>2*la.norm(A0):
                break
            A0 += dx.reshape(A0.shape)
            if la.norm(dx)<1e-12:
                break
        score = la.norm(predict(A0)-target)/la.norm(target)
        if score<best:
            A1 = identify(A0,pol)
            if A1 is not None:
                ans = A1
                best = score
    return ans
