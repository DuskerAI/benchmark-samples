"""Realizations of switched recurrent heads from burst transfers."""
from itertools import product, permutations, combinations
import numpy as np
import scipy.linalg as la
from scipy.optimize import linear_sum_assignment, least_squares
from scipy.spatial import cKDTree
from algebra import kernel, solve, unit, norm


def factor(idle, n):
    u,s,v = la.svd(idle,full_matrices=False)
    return u[:,:n]*np.sqrt(s[:n]), np.sqrt(s[:n,None])*v[:n]


def all_products(a, length):
    seq = np.eye(a.shape[-1])[None,:,:]
    for _ in range(length):
        seq = (seq[:,None]@a).reshape(-1,*a.shape[1:])
    return seq


def signed_labels(tokens, cal, left, right):
    n = len(tokens)
    match = np.ones((n,n,2),bool)
    for tap,sign in cal['polarity']:
        i = tap['word'][0]
        scores = (tap['launch']@left) @ tokens @ (right@tap['pickup'])
        match[i,:,0] &= sign*scores>0
        match[i,:,1] &= sign*scores<0
    for perm in permutations(range(n)):
        ok = match[np.arange(n),perm]
        if ok.any(axis=1).all():
            return tokens[list(perm)] * (1-2*ok.argmax(axis=1))[:,None,None]
    return None


def phase_images(shutters,left,right):
    """Undo elementwise squares using the two signed bank subspaces.

    Enumerate signs on a basis of rows and then a basis of columns.
    In a generic capture each one-dimensional slice already determines
    all relative signs. Handle additional choices by testing the full grid.
    """
    n = left.shape[1]
    rows = la.qr(left.T,pivoting=True)[2][:n]
    cols = la.qr(right,pivoting=True)[2][:n]
    lp = left @ np.linalg.inv(left[rows])
    rp = np.linalg.inv(right[:,cols]) @ right
    mag = np.sqrt(np.maximum(shutters,0.))
    core = mag[:,rows][:,:,cols]
    signs = np.array([(1,)+s for s in product([1,-1],repeat=n-1)])
    lifts = lp @ (core[:,None]*signs[None,:,:,None])
    err = norm(abs(lifts)-mag[:,None,:,cols],axis=2)
    taken = err.argmin(axis=1)
    data = core*signs[taken].transpose(0,2,1)
    options = (lp@data)[:,None]*signs[None,:,None,:] @ rp
    cost = norm(abs(options)-mag[:,None],axis=(2,3))
    solution = options[np.arange(len(mag)),cost.argmin(axis=1)]
    for k in np.where(cost.min(axis=1)>1.e-8*norm(mag,axis=(1,2)))[0]:
        choices = [np.where(err[k,:,j]<1.e-8*norm(mag[k]))[0] for j in range(n)]
        for ids in product(*choices):
            trial = lp@(core[k]*signs[list(ids)].T)
            h = (trial*signs[:,None,:])@rp
            e = norm(abs(h)-mag[k],axis=(1,2))
            if e.min()<1.e-8*norm(mag[k]):
                solution[k] = h[e.argmin()]
                break
    signed = mag*np.sign(solution)
    return np.linalg.pinv(left) @ signed @ np.linalg.pinv(right)


def odd_roots(mat, length, singular):
    """Real power roots for a simple real spectrum, including conjugate blocks."""
    s,v = la.eig(mat)
    inv = np.linalg.inv(v)
    pieces = []
    skip = set()
    if singular:
        skip.add(np.argmin(abs(s)))
    for i,z in enumerate(s):
        if i in skip:
            continue
        proj = np.outer(v[:,i],inv[i])
        if abs(z.imag)<1.e-10*max(abs(s)):
            pieces.append([proj.real*(np.sign(z.real)*abs(z.real)**(1/length))])
        elif z.imag>0:
            scales = abs(z)**(1/length)*np.exp(1j*(np.angle(z)+2*np.pi*np.arange(length))/length)
            pieces.append(2*(scales[:,None,None]*proj).real)
    return np.array([sum(blocks) for blocks in product(*pieces)])


def contact_fit(tokens, measured, length):
    """Once words are assigned, use the entire capture to polish small roots."""
    n,d,_ = tokens.shape
    tree = cKDTree(np.r_[measured,-measured].reshape(2*len(measured),-1))
    rng = np.random.default_rng(4524)
    sample = rng.choice(len(measured),min(len(measured),140),replace=False)
    digits = np.array(np.unravel_index(sample,(n,)*length)).T
    idx = tree.query(all_products(tokens,length)[sample].reshape(len(sample),-1))[1]
    target = np.r_[measured,-measured][idx]
    for _ in range(8):
        pref = [np.broadcast_to(np.eye(d),(len(sample),d,d))]
        for j in range(length):
            pref.append(pref[-1]@tokens[digits[:,j]])
        err = target-pref[-1]
        if norm(err) < 1.e-14*norm(target):
            break
        jac = np.zeros((len(sample),n,d,d,d,d))
        post = pref[0]
        for j in range(length-1,-1,-1):
            jac[np.arange(len(sample)),digits[:,j]] += np.einsum('mik,mlj->mijkl',pref[j],post)
            post = tokens[digits[:,j]] @ post
        jac = jac.transpose(0,2,3,1,4,5).reshape(err.size,tokens.size)
        tokens = tokens+solve(jac,err.ravel()).reshape(tokens.shape)
    return tokens


def contact(cal,left,right):
    n,s = cal['alphabet'],cal['stride']
    d = left.shape[1]
    observed = phase_images(cal['shutters'],left,right)
    # A cyclic shift preserves the spectrum, hence all nonconstant
    # words have a partner. The pure powers are spectral singletons.
    invariants = np.stack([np.trace(np.linalg.matrix_power(observed,k),axis1=1,axis2=2)
                           for k in range(1,min(d,3)+1)],axis=1)
    invariants *= np.where(invariants[:,:1]<0,-1,1)**np.arange(1,invariants.shape[1]+1)
    invtree = cKDTree(unit(invariants))
    separation = invtree.query(unit(invariants),k=2)[0][:,1]
    pure = observed[np.argsort(-separation)[:n]]
    singular = np.median(np.linalg.svdvals(observed)[:,-1]/norm(observed,axis=(1,2)))<1.e-12
    choices = [odd_roots(m,s,singular) for m in pure]
    tree = cKDTree(np.r_[observed,-observed].reshape(-1,d*d))
    cross = []
    for i,j in combinations(range(n),2):
        a,b = choices[i],choices[j]
        score = 0.
        for t in (1,s-1):
            mixed = np.linalg.matrix_power(a,t)[:,None]@np.linalg.matrix_power(b,s-t)
            dist = tree.query(mixed.reshape(len(a),len(b),-1))[0]
            score += dist/np.maximum(norm(mixed,axis=(2,3)),1.e-100)
        cross.append((i,j,score))
    indices = np.indices([len(c) for c in choices]).reshape(n,-1)
    costs = sum(b[indices[i],indices[j]] for i,j,b in cross)
    best = indices[:,costs.argmin()]
    tokens = np.array([c[i] for c,i in zip(choices,best)])
    tokens = contact_fit(tokens,observed,s)
    return signed_labels(tokens,cal,left,right)


def exterior(a):
    i,j = np.triu_indices(a.shape[0],1)
    k,l = np.triu_indices(a.shape[1],1)
    return a[i[:,None],k]*a[j[:,None],l]-a[i[:,None],l]*a[j[:,None],k]


def lift_basis(d,area):
    i,j = np.triu_indices(d,int(area))
    basis = np.zeros((len(i),d,d))
    basis[np.arange(len(i)),i,j] = 1
    basis[np.arange(len(i)),j,i] = -1 if area else 1
    return basis/norm(basis,axis=(1,2))[:,None,None]


def lift(a,basis):
    """Symmetric square or exterior square representation, in orthonormal coordinates."""
    return ((a[:,None]@basis@a[:,None].transpose(0,1,3,2)).reshape(
        len(a),len(basis),-1)@basis.reshape(len(basis),-1).T).transpose(0,2,1)


def unlift(t,basis,area):
    d = basis.shape[1]
    if not area:
        # Pick one column via its square and polarize against the rest.
        diag = np.einsum('kii->ki',basis)
        squares = t@diag
        pivot = np.argmax(norm(squares,0))
        val,v = la.eigh(np.einsum('i,ijk->jk',squares[:,pivot],basis))
        col = v[:,-1]*np.sqrt(max(val[-1],1.e-30))
        both = np.einsum('ij,jk,ilm->klm',t,basis[:,pivot,:],basis)
        proj = np.eye(d)-np.outer(col,col)/(2*col@col)
        return (2/(col@col))*proj@(both@col).T
    # The exterior images for (i,j) describe planes spanned by
    # columns i and j. Intersect the planes containing each column.
    i,j = np.triu_indices(d,1)
    planes = np.einsum('pq,pij->qij',t,basis)
    directions = []
    for h in range(d):
        p = planes[(i==h)|(j==h)]
        normal = np.sum(p@p.transpose(0,2,1),axis=0)
        directions.append(la.eigh(normal)[1][:,-1])
    dirs = np.array(directions).T
    test = exterior(dirs)
    scale = np.sum(t*test,axis=0)/np.maximum(1.e-30,np.sum(test**2,axis=0))
    lengths = np.exp(solve(np.eye(d)[i]+np.eye(d)[j],np.log(np.maximum(abs(scale),1.e-30))))
    signs = np.r_[1,np.sign(scale[:d-1])]
    return dirs*(signs*lengths)


def integrated_data(cal,left,right,basis,area):
    if area:
        l,r = exterior(left),exterior(right)
    else:
        l = np.einsum('ia,ib,jab->ij',left,left,basis)
        r = np.einsum('ai,bi,jab->ji',right,right,basis)
    raw = np.array(cal['shutters'])
    # The two ungained sums coincide. Their one-dimensional dependence
    # fixes every exposure, including the overall scale via image (0,0).
    a = raw.reshape(2*cal['alphabet'],-1).T
    coef = kernel(a,1)[:,0]
    coef = abs(coef/coef[0]).reshape(2,-1)
    data = (np.linalg.pinv(l)@raw@np.linalg.pinv(r))*coef[:,:,None,None]
    tr = np.trace(data,axis1=2,axis2=3)
    perm = linear_sum_assignment(abs(tr[0,:,None]-tr[1]))[1]
    data[1] = data[1,perm]
    return data


def integrated_choices(data,basis,area,s):
    n,h,_ = data[0].shape
    total = data[0].sum(axis=0)
    # If K=S^(q-p), the later measurements times K are K times the
    # earlier ones. This linear equation identifies K up to scale.
    eye = np.eye(h)
    eqs = np.vstack([np.kron(b,eye)-np.kron(eye,a.T) for a,b in zip(*data)])
    k = kernel(eqs,1).reshape(h,h)
    ks = np.linalg.matrix_power(k,s)
    choices = []
    for gap in range(1,s):
        target = np.linalg.matrix_power(total,gap)
        factor = np.sum(ks*target)/np.sum(ks**2)
        error = norm(factor*ks-target)/norm(target)
        choices.append((error,gap,k*(np.sign(factor)*abs(factor)**(1/s))))
    for error,gap,shift in sorted(choices,key=lambda a:a[0]):
        if error > 2.e-5 and error > 100*min(a[0] for a in choices):
            continue
        # The stride is prime. Use both powers to choose each eigenvalue
        # branch of S, even when the individual tokens are singular.
        ev,u = la.eig(shift)
        ui = la.inv(u)
        high = (ui@total@u).diagonal()
        opts = abs(ev[:,None])**(1/gap)*np.exp(1j*(np.angle(ev)[:,None]+2*np.pi*np.arange(gap))/gap)
        root = opts[np.arange(h),np.argmin(abs(opts**s-high[:,None]),axis=1)]
        parts = ui@data@u
        for p in range(s-gap):
            pos = [p,p+gap]
            factors = np.stack([root[:,None]**j * root**(s-1-j) for j in pos])
            den = np.sum(abs(factors)**2,axis=0)
            lifted = np.sum(factors[:,None].conj()*parts,axis=0)/np.maximum(den,den.max()*1.e-28)
            lifted = (u@lifted@ui).real
            guess = np.stack([unlift(t,basis,area) for t in lifted])
            if np.all(np.isfinite(guess)):
                yield norm(lift(guess,basis)-lifted)/norm(lifted),pos,guess


def exposure(tokens,basis,s,pos,jacobian=False):
    lifted = lift(tokens,basis)
    n,h,_ = lifted.shape
    total = lifted.sum(axis=0)
    powers = [np.eye(h)]
    for j in range(s):
        powers.append(powers[-1]@total)
    output = np.stack([powers[i]@lifted@powers[s-1-i] for i in pos])
    if not jacobian:
        return output
    # Directional derivatives of the two powers and of the held token.
    d = tokens.shape[1]
    dt = 2*np.einsum('iak,nkl,jbl->nabij',basis,tokens,basis,optimize=True)
    dt = dt.reshape(tokens.size,h,h)
    deriv = [np.zeros_like(dt)]
    for j in range(s):
        deriv.append(deriv[-1]@total + powers[j]@dt)
    jac = []
    for i in pos:
        l,r = powers[i],powers[s-1-i]
        z = (deriv[i][:,None]@lifted@r + l@lifted@deriv[s-1-i][:,None])
        z[np.arange(tokens.size),np.arange(tokens.size)//(d*d)] += l@dt@r
        jac.append(z.reshape(tokens.size,-1).T)
    return np.vstack(jac)


def integrated(cal,left,right):
    area = cal['mode']=='area'
    s = cal['stride']
    basis = lift_basis(left.shape[1],area)
    data = integrated_data(cal,left,right,basis,area)
    best = np.inf
    for error,pos,guess in sorted(integrated_choices(data,basis,area,s),key=lambda a:a[0]):
        def residual(x):
            return (exposure(x.reshape(guess.shape),basis,s,pos)-data).ravel()
        def jac(x):
            return exposure(x.reshape(guess.shape),basis,s,pos,True)
        result = least_squares(residual,guess.ravel(),jac=jac,method='lm',
                               max_nfev=50,xtol=1.e-14,ftol=1.e-14,gtol=1.e-14)
        rel = norm(result.fun)/norm(data)
        if rel<best:
            labeled = signed_labels(result.x.reshape(guess.shape),cal,left,right)
            if labeled is not None:
                answer,best = labeled,rel
                if best<1.e-10:
                    break
    return answer


def predict(cal, probes):
    l,r = factor(cal['idle'],cal['width'])
    mode = cal.get('mode')
    if mode=='contact':
        tokens = contact(cal,l,r)
    elif mode:
        tokens = integrated(cal,l,r)
    else:
        from directduplex import direct
        tokens = direct(cal,l,r)
    for p in probes:
        x = p['launch']@l
        for i in p['word']:
            x = x @ tokens[i]
        yield x@(r@p['pickup'])
