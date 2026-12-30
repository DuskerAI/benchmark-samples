"""Recovery from normalized spatial and temporal derivatives."""
from itertools import combinations
from math import comb
import numpy as np
import scipy.linalg as la
from algebra import (monomials, multiply, projective_zeros, normalize,
                     orthogonal_sets)


def undo_bridge(record):
    # J (I+D) = I-D. Symmetry fixes the ray of J, and det J = 1
    # fixes its magnitude. The spectral bound fixes the sign.
    d = record.shape[1]
    jm = np.eye(d*d).reshape(d*d,1,d,d) @ record
    anti = (jm-jm.swapaxes(2,3)).reshape(d*d,-1)
    j = np.linalg.svd(anti,full_matrices=False)[0][:,-1].reshape(d,d)
    j *= np.sign(np.trace(j)) / abs(np.linalg.det(j))**(1/d)
    left = (np.eye(d)+j)*.5
    right = (np.eye(d)+np.linalg.inv(j))*.5
    m = left @ record @ right.T
    return (m+m.swapaxes(1,2))*.5


def determinant_poly(d, a,b,c,e,f,g):
    """det [[a,b,e],[b,c,f],[e,f,g]], entries quadratic forms."""
    ind = multiply(d,2,2)
    terms = np.stack([np.outer(a,c)-np.outer(b,b),
                      np.outer(b,f)*2-np.outer(e,c),
                      -np.outer(a,f)])
    prod = np.stack([np.bincount(ind.ravel(), t.ravel()) for t in terms])
    return np.bincount(multiply(d,2,4).ravel(),
                       (np.array([g,e,f]).T @ prod).ravel())


def polish(x, systems, d):
    # Newton iteration on the unit sphere. Use all the quadrics, even
    # when a square subsystem was used for the eigenvalue computation.
    if len(x)==0:
        return x
    polys = []
    for degree, mat in systems:
        if not len(mat):
            continue
        idx = np.array(monomials(d,degree))
        jac = np.zeros((len(mat), d, len(monomials(d, degree-1))))
        for i, dest in enumerate(multiply(d,1,degree-1)):
            jac[:,i,:] = normalize(mat)[:,dest] * (idx[dest]==i).sum(axis=1)
        polys.append((degree,jac,np.array(monomials(d,degree-1))))
    x = normalize(x)
    for _ in range(5):
        grad = []
        residual = []
        for degree, jac, idx in polys:
            v = np.prod(x[:,idx],axis=2)
            g = (v @ jac.reshape(-1,v.shape[1]).T).reshape(len(x),-1,d)
            grad.append(g)
            residual.append(np.einsum('pij,pj->pi',g,x)/degree)
        g = np.concatenate(grad+[x[:,None,:]],axis=1)
        y = np.column_stack(residual+[np.zeros(len(x))])
        step = (np.linalg.pinv(g) @ y[:,:,None])[:,:,0]
        x = normalize(x-step)
        if np.max(abs(step)) < 2.e-13:
            break
    return x


def ordinary_points(d, r, f, sheets, h, scale, bridge, rng):
    # A direction u is represented by v = vec_sym(u u^T). If the
    # quartic has rank r, the dual row for subtracting it is
    # v^T F^+ / (v^T F^+ v). The denominator also gives its fourth weight.
    u,s,_ = np.linalg.svd(f if bridge else np.column_stack([f,sheets]),
                          full_matrices=False)
    quadrics = u[:,r:].T * scale
    k = sheets.shape[1]-7 if bridge else 0
    eqs = [(2,quadrics)]
    if k:
        fi = np.linalg.pinv(f,hermitian=True,rcond=1.e-12)
        dual = (fi @ sheets).T * scale
        a,b,c,e,j,_,t0,t1 = dual[:8]
        sextics = [determinant_poly(d,a,b,c,t0,t1,
                                   np.outer(h,h)[np.triu_indices(d)] * scale**2)]
        if k == 2:
            sextics.append(determinant_poly(d,a,b,c,e,j,dual[8]))
        eqs.append((6,np.stack(sextics)))
    target = 2**(d-1-k)*6**k
    if len(quadrics)>d-1:
        # A subcritical rack often reaches its final Hilbert function
        # several degrees earlier than the complete intersection.
        for deg in range(3,d+1):
            if (len(monomials(d,deg))-len(quadrics)*len(monomials(d,deg-2))>r):
                continue
            points = projective_zeros(d,eqs,deg,None,rng)
            if len(points)==r:
                break
        if len(points)!=r:
            narrow = [(2,rng.normal(size=(d-1,len(quadrics))) @ quadrics)]
            points = projective_zeros(d,narrow,d,target,rng)
            points = points[np.linalg.norm((points[:,np.triu_indices(d)[0]] *
                          points[:,np.triu_indices(d)[1]]) @ quadrics.T,axis=1)<1.e-5]
    else:
        points = projective_zeros(d,eqs,d+4*k,target,rng)
    points = polish(points,eqs,d)
    return points[np.abs(points @ h) >= .11999]


def compound_equations(mats, m):
    """Coefficients of all order-m minors of a linear matrix pencil."""
    d = mats.shape[1]
    n = len(mats)
    prev = np.ones((1,1,1))
    subsets = [()]
    for size in range(1,m+1):
        last = {c:i for i,c in enumerate(subsets)}
        subsets = list(combinations(range(d),size))
        mul = multiply(n,1,size-1)
        result = np.zeros((len(monomials(n,size)),len(subsets),len(subsets)))
        row = np.array([c[0] for c in subsets])
        prevrow = np.array([last[c[1:]] for c in subsets])
        a = prev[:,prevrow,:]
        for j in range(size):
            col = np.array([c[j] for c in subsets])
            prevcol = np.array([last[c[:j]+c[j+1:]] for c in subsets])
            factor = (-1)**j*mats[:,row[:,None],col]
            terms = a[:,:,prevcol]
            for i in range(n):
                result[mul[i]] += terms * factor[i]
        prev = result
    return prev[:,*np.triu_indices(len(subsets))].T


def dark_points(mats,r,rng):
    # At degree m the minors span the square-free products of m of
    # the linear lane coefficients (Cauchy-Binet). Their zeros are
    # the intersections of seven coefficient hyperplanes.
    d = mats.shape[1]
    m = r-6
    a = mats.reshape(8,d*d)
    ortho = np.linalg.svd(a,full_matrices=False)[2].reshape(8,d,d)
    minors = compound_equations(ortho,m)
    q = la.qr(minors.T,mode='economic',pivoting=True,check_finite=False)[0]
    eqs = q[:,:comb(r,m)].T
    y = projective_zeros(8,[(m,eqs)],m+1,comb(r,7),rng)
    # Each of these combinations has range spanned by just m-1 lines.
    # A one dimensional intersection identifies a physical direction.
    for _ in range(7):
        mixes = (y @ ortho.reshape(8,-1)).reshape(-1,d,d)
        u,s,_ = np.linalg.svd(mixes)
        if np.max(s[:,m-1])<1.e-14:
            break
        # Polish each hyperplane intersection directly by nulling the
        # restriction of its sheet to the four-dimensional kernel.
        null = u[:,:,m-1:]
        blocks = null.transpose(0,2,1)[:,None] @ ortho @ null[:,None]
        deriv = blocks.reshape(len(y),8,-1).transpose(0,2,1)
        jac = np.concatenate([deriv,y[:,None,:]],axis=1)
        step = np.linalg.pinv(jac)[:,:,:-1] @ (deriv @ y[:,:,None])
        y = normalize(y-step[:,:,0])
    bases = u[np.argsort(s[:,m-1]/s[:,m-2]),:,:m-1]
    points = []
    for i,b in enumerate(bases):
        left,sv,_ = np.linalg.svd(b.T @ bases[i+1:])
        for j in np.where((sv[:,0]>1-1.e-10)&(sv[:,1]<1-1.e-5))[0]:
            z = b @ left[j,:,0]
            if len(points) and np.max(abs(points @ z))>1.-1.e-6:
                continue
            # Refit using the full incidence set, including poorly
            # conditioned intersections.
            dist = np.linalg.norm(z-(bases @ (bases.transpose(0,2,1) @ z)[:,:,None])[:,:,0],axis=1)
            sub = bases[np.argsort(dist)[:comb(r-1,m-2)]]
            z = np.linalg.eigh(np.einsum('aij,akj->ik',sub,sub))[1][:,-1]
            if len(points) and np.max(abs(points @ z))>1.-1.e-6:
                continue
            if np.linalg.norm(z-(sub @ (sub.transpose(0,2,1) @ z)[:,:,None])[:,:,0])>1.e-3:
                continue
            points.append(z)
            if len(points)==r:
                return np.stack(points)
    return np.array(points)


def direct_lanes(c,t,hu):
    hank = np.array([c[:2],c[1:3]])
    if abs(np.linalg.det(hank)) < 1.e-8 * max(abs(c))**2:
        p = c[1]/c[0]
        g = t[0]/(hu*c[0])
        return [(p,0.,g,c[0]/g**2)]
    poles = np.linalg.eigvals(np.linalg.solve(hank,np.array([c[1:3],c[2:4]]))).real
    basis = np.array([np.ones(2),poles])
    weights = np.linalg.solve(basis,c[:2])
    gains = np.linalg.solve(basis,t/hu)/weights
    return list(zip(poles,[0.,0.],gains,weights/gains**2))


def bridge_lanes(c,hu):
    c0,c1,c2,m0,m1,n,t0,t1 = c[:8]
    # On two lanes, a*p = e + j*a. C(0,3) supplies the moment at
    # exponent -1, completing a two-by-two generalized eigenproblem.
    mat = np.array([[c0,c1],[c1,c2]])
    e,j = np.linalg.solve(mat,[m0,m1])
    cm = (n-2*e*j*c0-j*j*c1)/(e*e)
    avals = np.linalg.eigvals(np.linalg.solve([[cm,c0],[c0,c1]],mat)).real
    basis = np.array([np.ones(2),avals])
    weights = np.linalg.solve(basis,[c0,c1])
    poles = j+e/avals
    gains = np.linalg.solve(basis,[t0/hu,t1/hu])/weights
    return list(zip(poles,avals-poles,gains,weights/gains**2))


def select_points(points, r, f, sheets, h, idx, scale):
    if len(points)<=r:
        return points
    v = points[:,idx[0]] * points[:,idx[1]] * scale
    u,s,_ = np.linalg.svd(f,full_matrices=False)
    rank = (s>1.e-10*s[0]).sum()
    if rank==r:
        return points[orthogonal_sets(v,np.linalg.pinv(f,hermitian=True,rcond=1.e-12),r)]
    # With cancelled lines the active ones are exactly the directions
    # lying in the range of F. Test the few missing lines by their
    # temporal moments and their vanishing fourth weights.
    order = np.argsort(np.linalg.norm(v @ u[:,rank:],axis=1))
    best = np.inf
    for extra in combinations(order[rank:],r-rank):
        take = np.r_[order[:rank],list(extra)]
        x = v[take].T
        inv = np.linalg.pinv(x)
        coeff = inv @ sheets
        fourth = np.diag(inv @ f @ inv.T)
        err = np.linalg.norm(x @ coeff-sheets)
        for c,t,hh,b4 in zip(coeff[:,:4],coeff[:,4:],points[take] @ h,fourth):
            det = c[0]*c[2]-c[1]**2
            if abs(det) < 1.e-8 * max(abs(c))**2:
                err += abs(t[0]**2-b4*c[0]*hh**2)+abs(c[0]*c[3]-c[1]*c[2])
            else:
                val = (t[0]**2*c[2]-2*t[0]*t[1]*c[1]+t[1]**2*c[0])/(hh*hh*det)
                err += abs(val-b4)
        if err < best:
            best, chosen = err,take
        if err<1.e-8:
            break
    return points[chosen]


def refine(points, lanes, counts, f, sheets, h, bridge, idx, scale):
    """Polish all coefficients and spatial lines jointly in measurement space."""
    r,d = points.shape
    src = np.repeat(np.arange(r),counts)
    u = points.copy()
    p,delay,g,b = lanes[:,-4:].T
    params = np.column_stack([p,g,b*g*g])
    if bridge:
        params = np.column_stack([params,p+delay])
    def moments(x):
        p,g,c = x[:,:3].T
        a = x[:,3] if bridge else p
        base = [np.ones_like(c),a,a*a]
        if bridge:
            base.extend([a*p,a*a*p,a*p*p])
        else:
            base.append(p**3)
        base.extend([g,g*a])
        if sheets.shape[1]==9:
            base.append((p*a)**2)
        return np.array([g*g,*base]).T*c[:,None]

    eye = np.eye(d)
    skew = slice(7,9) if bridge else slice(5,7)
    for iteration in range(6):
        raw = moments(params)
        tot = np.zeros((r,raw.shape[1]))
        np.add.at(tot,src,raw)
        factors = np.ones_like(tot)
        factors[:,skew] = (u @ h)[:,None]
        w = tot*factors
        i,j = idx
        vec = u[:,i]*u[:,j]*scale
        err = np.r_[(u*u).sum(axis=1)-1,
                    ((vec.T*w[:,0])@vec-f).ravel(),
                    (vec.T@w[:,1:]-sheets).ravel()]
        if np.linalg.norm(err)<1.e-13:
            break
        n = u.size+params.size
        du = np.zeros((n,d))
        du[:u.size] = np.tile(eye,(r,1))
        which = np.r_[np.repeat(np.arange(r),d),np.repeat(src,params.shape[1])]
        dw = np.zeros((n,w.shape[1]))
        dw[:u.size,skew] = (du[:u.size]@h)[:,None]*tot[which[:u.size],skew]
        for a in range(params.shape[1]):
            temp = params.astype(complex)
            temp[:,a] += 1.e-20j
            dw[u.size+a::params.shape[1]] = moments(temp).imag*1.e20*factors[src]
        x = u[which]
        dv = (du[:,i]*x[:,j]+du[:,j]*x[:,i])*scale
        v = vec[which]
        outer = v[:,:,None]*dv[:,None,:]
        df = (outer+outer.transpose(0,2,1))*w[which,0,None,None]+(
             v[:,:,None]*v[:,None,:])*dw[:,0,None,None]
        ds = dv[:,:,None]*w[which,None,1:]+v[:,:,None]*dw[:,None,1:]
        norm = (2*du*x).sum(axis=1)[:,None]*np.eye(r)[which]
        jac = np.column_stack([norm,df.reshape(n,-1),ds.reshape(n,-1)])
        step = la.lstsq(jac.T,err,lapack_driver='gelsy')[0]
        u -= step[:u.size].reshape(u.shape)
        params -= step[u.size:].reshape(params.shape)
        if np.max(abs(step))<1.e-12:
            break
    p,g,wt = params[:,:3].T
    delay = params[:,3]-p if bridge else p*0
    return np.column_stack([u[src],p,delay,g,wt/g**2])


def recover(c):
    d,r = c['d'],c['r']
    h = np.array(c['pilot'])
    bridge = 'bridge' in c
    idx = np.triu_indices(d)
    scale = np.where(idx[0]==idx[1],1.,np.sqrt(2.))
    f = np.array(c['quartic'])[multiply(d,2,2)]*scale[:,None]*scale
    rng = np.random.default_rng(291)
    if bridge:
        mats = undo_bridge(np.array(c['bridge']))
        sheets = mats[:,*idx].T*scale[:,None]
    else:
        sheets = np.array(c['curvature']+c['skew']).T*scale[:,None]
    if bridge and np.max(abs(f)) < 1.e-10:
        points = dark_points(mats,r,rng)
    else:
        points = ordinary_points(d,r,f,sheets,h,scale,bridge,rng)
        points = select_points(points,r,f,sheets,h,idx,scale)
    v = points[:,idx[0]] * points[:,idx[1]] * scale
    coeff = np.linalg.lstsq(v.T,sheets,rcond=None)[0]
    lanes,counts = [],[]
    for u,vec,hu in zip(points,coeff,points @ h):
        params = bridge_lanes(vec,hu) if bridge else direct_lanes(vec[:4],vec[4:],hu)
        counts.append(len(params))
        lanes.extend([(*u,*a) for a in params])
    return refine(points,np.array(lanes),counts,f,sheets,h,bridge,idx,scale)


def solve(c,probes):
    lanes = recover(c)
    p,f,g,b = lanes[:,-4:].T
    # q[0] is one even for a pure delay-free zero pole.
    impulse = np.vstack([np.ones(len(p)), (p+f)*p**np.arange(63)[:,None]])
    spatial = lanes[:,:-4].T*g
    out = []
    for x in probes:
        z = ((np.asarray(x)[::-1] @ spatial)*impulse[:len(x)]).sum(axis=0)
        out.append(float((np.tanh(.5+z)-np.tanh(.5)) @ b))
    return out
