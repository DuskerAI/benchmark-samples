"""Switched linear systems and their quadratic and exterior powers."""
from functools import lru_cache
from itertools import permutations,product
from time import monotonic
import numpy as np
import scipy.linalg as la
from numpy.linalg import matrix_power as mp
from scipy.optimize import least_squares
from algebra import normalize


def all_products(a, stride):
    x = a
    for _ in range(1,stride):
        x = (x[:,None,:,:] @ a).reshape(-1,*a.shape[1:])
    return x


def assign(a,c,l,r):
    # Each recovered transition is still free up to a global sign.
    cost = np.zeros((len(a),len(a)))
    sign = np.ones_like(cost)
    for i in range(len(a)):
        obs = [(t,s) for t,s in c['polarity'] if t['word'][0]==i]
        if obs:
            x = np.array([s*np.asarray(t['launch']) for t,s in obs]) @ l
            y = r @ np.array([t['pickup'] for t,s in obs]).T
            values = np.einsum('nij,ji->ni',x @ a,y)
            sign[i] = np.where(values.sum(axis=1)>=0,1.,-1.)
            cost[i] = np.linalg.norm(np.minimum(0.,values*sign[i,:,None]),axis=1)
    ix = np.arange(len(a))
    perm = min(permutations(ix),key=lambda p:cost[ix,p].sum())
    return a[list(perm)]*sign[ix,perm,None,None]


@lru_cache(None)
def embed(d,wedge):
    i,j = np.triu_indices(d,int(wedge))
    e = np.eye(d*d).reshape(d,d,d*d)
    return normalize(e[i,j]+(-1 if wedge else 1)*e[j,i]).T


def lift(x,wedge):
    return embed(x.shape[0],wedge).T @ np.kron(x,x) @ embed(x.shape[1],wedge)


def batch_lift(x,e):
    d = x.shape[-1]
    return e.T @ (x[:,:,None,:,None]*x[:,None,:,None,:]).reshape(-1,d*d,d*d) @ e


def differential(x,e):
    d = x.shape[-1]
    # For symmetric and exterior squares the two derivative terms agree
    # after projection into the corresponding space.
    return (2*e.T @ (np.eye(d*d).reshape(-1,d,1,d,1)*
              x[None,None,:,None,:]).reshape(d*d,d*d,d*d)) @ e


def unlift(j,d,wedge):
    e = embed(d,wedge)
    i,k = np.triu_indices(d,int(wedge))
    # Each exterior column gives the plane of a pair of columns of A.
    # Intersect the planes containing the same column. For a symmetric
    # square a diagonal column directly gives the required line.
    images = (j.T @ e.T).reshape(-1,d,d)
    if wedge:
        u = np.linalg.svd(images)[0][:,:,:2]
        proj = u @ u.transpose(0,2,1)
        v = np.stack([np.linalg.eigh(proj[(i==m)|(k==m)].sum(axis=0))[1][:,-1]
                      for m in range(d)],axis=1)
    else:
        v = np.linalg.eigh(images[i==k])[1][:,:,-1].T
    basis = lift(v,wedge)
    w = (basis*j).sum(axis=0)/np.maximum(1.e-30,(basis*basis).sum(axis=0))
    mag = np.exp(np.linalg.lstsq(np.eye(d)[i]+np.eye(d)[k],
                        np.log(abs(w)+1.e-30),rcond=None)[0])
    signs = np.array([[1,*s] for s in product([1,-1],repeat=d-1)])
    scales = signs*mag
    errs = np.linalg.norm(basis*(scales[:,i]*scales[:,k])[:,None,:]-j,axis=(1,2))
    x = v*scales[np.argmin(errs)]
    for iteration in range(6):
        delta = (lift(x,wedge)-j).ravel()
        dx = np.linalg.lstsq(differential(x,e).reshape(d*d,-1).T,delta,rcond=None)[0]
        x -= dx.reshape(d,d)
        if np.linalg.norm(dx)<1.e-12:
            break
    return x


def exposures(j,s,p,q):
    m = j.sum(axis=0)
    return np.array([mp(m,k) @ j @ mp(m,s-k-1) for k in (p,q)])


def refine_integrated(a,images,s,p,q,wedge):
    d = a.shape[-1]
    e = embed(d,wedge)
    for _ in range(10):
        j = batch_lift(a,e)
        m = j.sum(axis=0)
        diff = exposures(j,s,p,q)-images
        if np.linalg.norm(diff)<np.linalg.norm(images)*2.e-14:
            break
        # Differentiate M^p J_i M^(s-1-p), including M=sum J_i.
        dm = np.concatenate([differential(x,e) for x in a])
        power = [np.eye(len(m))]
        d_power = [np.zeros_like(dm)]
        for t in range(1,s):
            d_power.append(d_power[-1] @ m+power[-1] @ dm)
            power.append(power[-1] @ m)
        columns = []
        for t in (p,q):
            b = s-1-t
            tmp = ((d_power[t][:,None] @ j) @ power[b] +
                  (power[t] @ j) @ d_power[b][:,None])
            tmp[np.arange(a.size),np.arange(a.size)//(d*d)] += power[t] @ dm @ power[b]
            columns.append(tmp.reshape(a.size,-1))
        dx = la.lstsq(np.hstack(columns).T,diff.ravel(),lapack_driver='gelsy')[0]
        a -= dx.reshape(a.shape)
        if np.linalg.norm(dx)<1.e-13:
            break
    return a


def integrated(c,l,r):
    d,s,t = c['width'],c['stride'],c['alphabet']
    wedge = c['mode']=='area'
    if wedge:
        left,right = lift(l,True),lift(r,True)
    else:
        e = embed(d,False)
        def samples(x):
            return (x[:,:,None]*x[:,None,:]).reshape(len(x),-1) @ e
        left,right = samples(l),samples(r.T).T
    measures = np.linalg.pinv(left) @ np.array(c['shutters']) @ np.linalg.pinv(right)
    n = measures.shape[-1]
    # Both banks, after undoing gains, add to the same full exposure.
    coef = np.linalg.svd(measures.reshape(2*t,-1),full_matrices=False)[0][:,-1]
    x,y = measures*abs(coef/coef[0]).reshape(2,t,1,1)
    tr = np.trace(x,axis1=1,axis2=2)
    order = min(permutations(range(t)),key=lambda a:
                np.linalg.norm(tr-np.trace(y[list(a)],axis1=1,axis2=2)))
    y = y[list(order)]
    full = (x+y).sum(axis=0)*.5
    # In lift coordinates Y_i = T X_i T^-1, T = M^(q-p).
    system = np.vstack([np.kron(np.eye(n),a.T)-np.kron(b,np.eye(n))
                        for a,b in zip(x,y)])
    mat = np.linalg.svd(system,full_matrices=False)[2][-1].reshape(n,n)
    # Determine the gap and the common scale by T^s = (M^s)^(q-p).
    def gap_score(delta):
        u,v = mp(mat,s).ravel(),mp(full,delta).ravel()
        return np.linalg.norm(normalize(u)-np.sign(u @ v)*normalize(v))
    delta = min(range(1,s),key=gap_score)
    u,v = mp(mat,s).ravel(),mp(full,delta).ravel()
    ratio = (u @ v)/(u @ u)
    T = mat * (np.sign(ratio)*abs(ratio)**(1/s))
    if delta==1:
        m = T
    else:
        # Use eigenvalues of the smaller power for magnitude. The other
        # measured power selects the phase since gcd(delta,s)=1.
        vals,V = np.linalg.eig(T)
        targets = np.linalg.solve(V,full @ V).diagonal()
        candidates = (abs(vals)[:,None]**(1/delta)*
              np.exp(1j*(np.angle(vals)[:,None]+2*np.pi*np.arange(delta))/delta))
        lam = candidates[np.arange(n),abs(candidates**s-targets[:,None]).argmin(axis=1)]
        m = ((V*lam) @ np.linalg.inv(V)).real
    # Undo the summation before and after each token. Try each absolute
    # trigger time and use the defining compound identities to select it.
    images = np.stack([x,y])
    best = np.inf
    for p in range(s-delta):
        q = p+delta
        op = np.vstack([np.kron(mp(m,k),mp(m,s-1-k).T) for k in (p,q)])
        j = np.linalg.lstsq(op,images.transpose(0,2,3,1).reshape(-1,t),
                            rcond=1.e-13)[0].T.reshape(t,n,n)
        a = np.stack([unlift(v,d,wedge) for v in j])
        err = np.linalg.norm(exposures(batch_lift(a,embed(d,wedge)),s,p,q)-images)
        if err<best:
            best,sol,first = err,a,p
    sol = refine_integrated(sol,images,s,first,first+delta,wedge)
    return assign(sol,c,l,r)


def signs_on_span(values,basis):
    # Only d pivot readings need a sign search. The complete vector
    # must then be consistent with the prescribed measurement space.
    d = basis.shape[1]
    piv = la.qr(basis.T,mode='economic',pivoting=True)[2][:d]
    extend = basis @ np.linalg.inv(basis[piv])
    signs = np.array([[1,*t] for t in product([1,-1],repeat=d-1)])
    cand = (values[...,None,piv]*signs) @ extend.T
    residual = np.linalg.norm(abs(cand)-values[...,None,:],axis=-1)
    ok = residual < np.linalg.norm(values,axis=-1)[...,None]*1.e-9+1.e-13
    return piv,extend,cand,ok


def restore_contact(images,l,r):
    d = l.shape[1]
    rows = la.qr(l.T,pivoting=True,mode='economic')[2][:d]
    extend = l @ np.linalg.inv(l[rows])
    mags = np.sqrt(np.maximum(images,0))
    _,_,cand,ok = signs_on_span(mags[:,rows,:],r.T)
    if ok.sum(axis=-1).max()>1:
        # Prefer the less ambiguous bank.
        cols = la.qr(r,pivoting=True,mode='economic')[2][:d]
        _,_,ca,oa = signs_on_span(mags.transpose(0,2,1)[:,cols,:],l)
        if oa.sum() < ok.sum():
            return restore_contact(images.transpose(0,2,1),r.T,l.T).transpose(0,2,1)
    first = np.take_along_axis(cand,ok.argmax(axis=2)[:,:,None,None],axis=2)[:,:,0,:]
    signs = np.array([[1,*t] for t in product([1,-1],repeat=d-1)])
    options = extend @ (first[:,None,:,:]*signs[None,:,:,None])
    residual = np.linalg.norm(abs(options)-mags[:,None],axis=(2,3))
    best = residual.argmin(axis=1)
    result = options[np.arange(len(mags)),best]
    for a in np.where(residual.min(axis=1)>1.e-9*np.linalg.norm(mags,axis=(1,2)))[0]:
        # Multiple row choices. Restrict pivot sign assignments by the
        # feasible column sign patterns before forming a full transfer.
        piv,_,cc,co = signs_on_span(mags[a].T,l)
        allowed = [np.sign(col[mask][:,piv]) for col,mask in zip(cc,co)]
        allowed = [np.vstack([x,-x]) for x in allowed]
        def search(depth,choices):
            for row in cand[a,depth,ok[a,depth]]:
                for s in ([1] if depth==0 else [1,-1]):
                    block = np.stack([*choices,s*row])
                    if all(np.any(np.all((sign[:,:depth+1]*z>=0),axis=1))
                           for z,sign in zip(block.T,allowed)):
                        if depth==d-1:
                            return extend @ block
                        ans = search(depth+1,[*choices,s*row])
                        if ans is not None:
                            return ans
        result[a] = search(0,[])
    return np.linalg.pinv(l) @ result @ np.linalg.pinv(r)


def odd_roots(x,s,rank):
    eig,vec = np.linalg.eig(x)
    active = np.argsort(-abs(eig))[:rank]
    real = np.asarray([i for i in active if abs(eig[i].imag)<1.e-13],dtype=int)
    pos = np.asarray([i for i in active if eig[i].imag>=1.e-13],dtype=int)
    inv = np.linalg.inv(vec)
    fixed = ((vec[:,real]*(np.sign(eig[real].real)*abs(eig[real])**(1/s))) @ inv[real]).real
    roots = []
    for choice in product(range(s),repeat=len(pos)):
        lam = abs(eig[pos])**(1/s)*np.exp(1j*(np.angle(eig[pos])+2*np.pi*np.array(choice))/s)
        roots.append(fixed+2*((vec[:,pos]*lam) @ inv[pos]).real)
    return np.array(roots)


def refine_products(a,target,s,steps=6):
    t,d,_ = a.shape
    for _ in range(steps):
        values = all_products(a,s)
        diff = values-target
        if np.linalg.norm(diff)<1.e-14*np.linalg.norm(target):
            break
        # Differentiate just a balanced subset on long runs.
        ix = np.arange(len(values))
        if len(ix)>100:
            ix = np.random.default_rng(42).choice(ix,100,replace=False)
        der = np.eye(a.size).reshape(-1,t,d,d)
        val = np.tile(np.eye(d),(len(ix),1,1))
        jac = np.zeros((a.size,len(ix),d,d))
        for i in range(s):
            idx = ix//(t**(s-1-i))%t
            jac = jac @ a[idx]+val @ der[:,idx]
            val = val @ a[idx]
        step = la.lstsq(jac.reshape(a.size,-1).T,diff[ix].ravel(),lapack_driver='gelsy')[0]
        a -= step.reshape(a.shape)
        if np.linalg.norm(step)<1.e-13:
            break
    return a


def contact(c,l,r):
    from scipy.spatial import cKDTree
    t,d,s = c['alphabet'],c['width'],c['stride']
    data = restore_contact(np.array(c['shutters']),l,r)
    # Trace is invariant under a cyclic rotation. With prime length
    # the singleton rotation classes are exactly the constant words.
    traces = abs(np.trace(data,axis1=1,axis2=2))
    distances = abs(traces[:,None]-traces)
    np.fill_diagonal(distances,np.inf)
    const = np.argsort(distances.min(axis=1))[-t:]
    rank = int(np.median(np.linalg.matrix_rank(data,rtol=1.e-10)))
    roots = [odd_roots(data[i],s,rank) for i in const]
    tree = cKDTree(np.vstack([data,-data]).reshape(2*len(data),-1))
    # Test the remaining phases against words with one exceptional token.
    edge = {}
    for i in range(t):
        for j in range(t):
            if i!=j:
                trial = mp(roots[i],s-1)[:,None] @ roots[j]
                edge[i,j] = tree.query(trial.reshape(-1,d*d))[0].reshape(trial.shape[:2])
    # A good first root determines the other choices independently.
    base = min(range(t),key=lambda i:len(roots[i]))
    best = np.inf
    for k in range(len(roots[base])):
        selection = [k if j==base else np.argmin(edge[base,j][k]+edge[j,base][:,k])
                     for j in range(t)]
        err = sum(e[selection[i],selection[j]] for (i,j),e in edge.items())
        if err<best:
            best = err
            sol = np.stack([v[i] for v,i in zip(roots,selection)])
    for _ in range(3):
        val = all_products(sol,s)
        residual,ix = tree.query(val.reshape(len(val),-1))
        target = np.vstack([data,-data])[ix]
        sol = refine_products(sol,target,s)
        if residual.max()<1.e-9:
            break
    return assign(sol,c,l,r)


def shift_space(b,t,d,rng):
    # For every internal word u one has X_i B_uj = B_iu X_j. No token,
    # or even combination of tokens, needs to be invertible.
    from algebra import kernel
    num = len(b)//t
    comb = np.linalg.qr(rng.normal(size=(num,num)))[0]
    left = np.einsum('ab,ibjk->aijk',comb,b.reshape(t,num,d,d),optimize=True)
    right = (comb @ b.reshape(num,-1)).reshape(num,t,d,d)
    z = None
    for prefix,suffix in zip(left,right):
        if z is None:
            mat = np.zeros((t,t,d*d,t,d*d))
            for i in range(t):
                for j in range(t):
                    mat[i,j,:,i] += np.kron(np.eye(d),suffix[j].T)
                    mat[i,j,:,j] -= np.kron(prefix[i],np.eye(d))
            z = kernel(mat.reshape(-1,t*d*d),tol=5.e-11).T.reshape(-1,t,d,d)
        else:
            residual = (z[:,:,None] @ suffix[None,None]-
                        prefix[None,:,None] @ z[:,None]).reshape(len(z),-1)
            u,s,_ = la.svd(residual,full_matrices=False,check_finite=False)
            z = (u[:,s<np.linalg.norm(prefix)*1.e-9].T @ z.reshape(len(z),-1)).reshape(-1,t,d,d)
        if len(z)<=1:
            break
    return z


def separate_roots(basis,b,s,pol,levels,pairs,tap,rng):
    """Solve disjoint channels by simultaneous diagonalization.

    When the ambiguity is one scale per channel, two generic quadratic
    products on the shift space are diagonal in the same coordinates.
    This test also works for realifications of conjugate channels.
    """
    n,t,d,_ = basis.shape
    if n>d:
        return None
    forms = []
    for _ in range(2):
        u,v = rng.normal(size=(2,t,d))
        a = np.einsum('ij,kijl->kl',u,basis)
        y = np.einsum('il,kijl->kj',v,basis)
        h = a @ y.T
        forms.append(h+h.T)
    roots,V = la.eig(*forms)
    if not np.isfinite(roots).all() or np.linalg.cond(V)>1.e7:
        return None
    if np.min(abs(roots[:,None]-roots+np.eye(n)))<1.e-8:
        return None
    iq = np.where(roots.imag>=0)[0]
    terms = (V.T @ basis.reshape(n,-1)).reshape(n,t,d,d)
    powers = np.column_stack([all_products(z,s).ravel() for z in terms])
    coeff = np.linalg.lstsq(powers,b.ravel(),rcond=1.e-11)[0]
    if np.linalg.norm(powers @ coeff-b.ravel())>1.e-8*np.linalg.norm(b):
        return None
    vec = np.zeros((1,n))
    for i in iq:
        if roots[i].imag==0:
            if s%2==0:
                if coeff[i].real<0:
                    return None
                choices = np.array([1.,-1.])[:,None]*V[:,i].real*abs(coeff[i])**(1/s)
            else:
                choices = (V[:,i].real*np.sign(coeff[i].real)*abs(coeff[i])**(1/s))[None]
        else:
            scalar = abs(coeff[i])**(1/s)*np.exp((1j/s)*(np.angle(coeff[i])+2*np.pi*np.arange(s)))
            choices = 2*(scalar[:,None]*V[:,i]).real
        vec = (vec[:,None,:]+choices).reshape(-1,n)
    for x,w in levels:
        if len(vec):
            vec = vec[abs(vec @ tap(x)-w)<1.e-7*(1+abs(w))]
    for x,y,w in pairs:
        if len(vec):
            vec = vec[abs((vec @ tap(x))*(vec @ tap(y))-w)<1.e-7*(1+abs(w))]
    for side in pol:
        if len(vec):
            vec = vec[vec @ side>=-1.e-10]
    if len(vec)==1:
        ans = (vec[0] @ basis.reshape(n,-1)).reshape(t,d,d)
        if np.linalg.norm(all_products(ans,s)-b)<1.e-8*np.linalg.norm(b):
            return ans
    return None


def quadratic_model(basis,words,a0,b0,weight,desired,left,right,targets,base,free,pol,mag):
    # For stride two, precompute the symmetric coefficient matrices of
    # all burst equations. In repeated channels most are dependent.
    n = len(basis)
    lhs = np.einsum('nbij,bj->bni',basis[:,words[:,1]],b0)
    rhs = np.einsum('bi,nbij->bnj',a0,basis[:,words[:,0]])
    q = (rhs @ lhs.transpose(0,2,1))*weight
    q = (q+q.transpose(0,2,1))*.5
    mat = q.reshape(len(q),-1)
    u,s,_ = la.svd(mat,full_matrices=False,check_finite=False)
    proj = u[:,s>s[0]*1.e-11].T
    p = left[:,:,None]*right[:,None,:]
    matrices = np.concatenate([(proj @ mat).reshape(-1,n,n),
                               (p+p.transpose(0,2,1))*.5])
    y = np.r_[proj @ desired*weight,targets]
    flat = matrices.reshape(-1,n)
    pen = pol*mag
    def equations(u,jac=True):
        x = base+free @ u
        bilinear = (flat @ x).reshape(-1,n)
        signs = pen @ x
        if jac:
            return np.vstack([2*bilinear,pen*(signs[:,None]<0)]) @ free
        return np.r_[bilinear @ x-y,np.minimum(signs,0.)]
    # The largest positive component of the least-norm lifted fit
    # supplies one data-dependent initial direction.
    seed = la.lstsq(matrices.reshape(len(y),-1),y,lapack_driver='gelsy')[0]
    w,v = np.linalg.eigh(seed.reshape(n,n))
    return equations,v[:,-1]*np.sqrt(max(w[-1],0.))


def direct(c,l,r):
    d,s,t = c['width'],c['stride'],c['alphabet']
    b = np.linalg.pinv(l) @ np.array(c['bursts']) @ np.linalg.pinv(r)
    rng = np.random.default_rng(78236)
    basis = shift_space(b,t,d,rng)
    n = len(basis)
    def tap(tap):
        return (tap['launch'] @ l) @ basis[:,tap['word'][0]] @ (r @ tap['pickup'])
    pol = normalize(np.array([sg*tap(x) for x,sg in c['polarity']]).reshape(-1,n))
    length = np.sqrt(t*d)*(np.linalg.norm(b)/np.sqrt(len(b)*d))**(1/s)
    if not length:
        length = np.sqrt(t*d)
    if n==1:
        a = basis[0]
        bs = all_products(a,s)
        lam = (np.sum(bs*b)/np.sum(bs*bs))
        if s%2:
            sign = np.sign(lam)
        elif len(c['levels']):
            sign = np.sign(sum(tap(x)[0]*v for x,v in c['levels']))
        else:
            sign = np.sign(pol.sum())
        return a*(sign*abs(lam)**(1/s))
    levels = c['levels']
    answer = separate_roots(basis,b,s,pol,levels,c['pairs'],tap,rng)
    if answer is not None:
        return answer
    if levels:
        lin = np.stack([tap(x) for x,_ in levels])
        y = np.array([v for _,v in levels])
        base = np.linalg.lstsq(lin,y,rcond=1.e-10)[0]
        free = la.null_space(lin,rcond=1.e-10)
        if free.shape[1]==0:
            return np.einsum('i,ijkl->jkl',base,basis)
    else:
        base,free = np.zeros(n),np.eye(n)
    m = free.shape[1]
    pairs = c['pairs']
    left = np.array([tap(x) for x,_,_ in pairs]).reshape(-1,n)
    right = np.array([tap(y) for _,y,_ in pairs]).reshape(-1,n)
    targets = np.array([v for _,_,v in pairs])
    scale = (np.linalg.norm(left,axis=1)*np.linalg.norm(right,axis=1)*length**2/n)
    den = abs(targets)+scale*.2+1.e-14
    left,right,targets = left/np.sqrt(den[:,None]),right/np.sqrt(den[:,None]),targets/den
    # Use a fixed collection of contractions of the polynomial burst
    # equations. Recheck the complete tensor when selecting a solution.
    num = max(40,4*m)
    words = rng.integers(t,size=(num,s))
    # Include representatives of a basis of the observed matrices, so
    # that rare, nonzero transfers also appear in the contractions.
    ids = words @ t**np.arange(s-1,-1,-1)
    flat = b.reshape(len(b),-1)
    observed_rank = np.linalg.matrix_rank(flat[ids],rtol=1.e-10)
    if observed_rank<min(flat.shape):
        _,R,piv = la.qr(flat.T,mode='economic',pivoting=True)
        rank = int((abs(R.diagonal())>np.linalg.norm(flat)*1.e-10).sum())
        if rank>observed_rank:
            take = min(rank,num)
            words[:take] = np.array(np.unravel_index(piv[:take],(t,)*s)).T
    a0,b0 = (normalize(rng.normal(size=(num,d))) for _ in range(2))
    idx = words @ t**np.arange(s-1,-1,-1)
    desired = np.einsum('bi,bij,bj->b',a0,b[idx],b0)
    weight = np.sqrt(num)/max(np.linalg.norm(desired),1.e-14)
    weight *= np.sqrt(m/num)
    mag = np.sqrt(n)/length
    def equations(u,jac=True):
        x = base+free @ u
        trans = (x @ basis.reshape(n,-1)).reshape(t,d,d)
        vals = trans[words]
        pre = [a0]
        for j in range(s):
            pre.append(np.einsum('bi,bij->bj',pre[-1],vals[:,j]))
        err = (np.sum(pre[-1]*b0,axis=1)-desired)*weight
        p = pol @ x
        a,bv = left @ x,right @ x
        if not jac:
            return np.r_[err,a*bv-targets,np.minimum(p,0.)*mag]
        suffix = b0
        deriv = np.zeros((num,n))
        for j in reversed(range(s)):
            for k in range(t):
                pick = np.where(words[:,j]==k)[0]
                outer = pre[j][pick,:,None]*suffix[pick,None,:]
                deriv[pick] += outer.reshape(len(pick),d*d) @ basis[:,k].reshape(n,-1).T
            suffix = np.einsum('bij,bj->bi',vals[:,j],suffix)
        return np.vstack([weight*deriv,left*bv[:,None]+right*a[:,None],pol*(p[:,None]<0)*mag]) @ free

    seed = None
    if s==2 and n<=84:
        equations,seed = quadratic_model(basis,words,a0,b0,weight,desired,left,right,
                                        targets,base,free,pol,mag)
    initial = pol.sum(axis=0)
    if len(pol):
        # Approximate the centre of the observed sign cone before
        # solving for the magnitudes and enforcing all coincidences.
        init = np.linalg.lstsq(pol @ free,np.ones(len(pol))/mag-pol @ base,rcond=1.e-8)[0]
        if np.linalg.norm(init)>3*length:
            init = (free.T @ normalize(initial))*length
        margin = .15/mag
        for _ in range(30):
            x = pol @ (base+free @ init)
            if x.min()>0:
                break
            init += (pol @ free).T @ np.maximum(0,margin-x)*(.8*n/(len(pol)+n))
    else:
        init = rng.normal(size=m)*length/np.sqrt(n)
    best = np.inf
    start_time = monotonic()
    for i in range(1500):
        if i and monotonic()-start_time>55:
            break
        if i==0:
            start = init
        elif i in (1,2) and seed is not None:
            start = free.T @ ((1 if i==1 else -1)*seed-base)
        elif i%4==1 and len(pol) and len(pol)>=m//2:
            start = free.T @ (length*normalize(pol.T @ rng.exponential(size=len(pol))))
        else:
            start = rng.normal(size=m)*(length/np.sqrt(n))*rng.uniform(.3,1.8)
            if len(pol) and i%4!=0:
                start += init
            if i>25 and i%5<=1 and best<np.inf:
                start = best_free+start*rng.uniform(.08,.8)
        result = least_squares(lambda u:equations(u,False),start,jac=equations,
                               method='lm',max_nfev=75,ftol=1.e-13,xtol=1.e-14,gtol=1.e-13)
        err = np.linalg.norm(result.fun)
        if err<best:
            x = base+free @ result.x
            trial = (x @ basis.reshape(n,-1)).reshape(t,d,d)
            err += np.linalg.norm(all_products(trial,s)-b)/max(np.linalg.norm(b),1.e-12)
            if err<best:
                best,best_free,sol = err,result.x,trial
            if err<1.e-9:
                break
    return sol


def solve(c,probes):
    d = c['width']
    u,sv,v = np.linalg.svd(c['idle'],full_matrices=False)
    l = u[:,:d]*np.sqrt(sv[:d])
    r = np.sqrt(sv[:d,None])*v[:d]
    if 'mode' not in c:
        a = direct(c,l,r)
    elif c['mode']=='contact':
        a = contact(c,l,r)
    else:
        a = integrated(c,l,r)
    scores = []
    for p in probes:
        x = p['launch'] @ l
        for token in p['word']:
            x = x @ a[token]
        scores.append(float(x @ (r @ p['pickup'])))
    return scores
