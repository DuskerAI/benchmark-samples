"""Reconstruction of attention banks from derivatives of the test signal."""
from itertools import combinations, product
import numpy as np
import scipy.linalg as la
from algebra import (normalize, kernel, shift_points, monomials, multiply,
                     orthogonal_sets)


def rank_one(span,q,k,minimum,rng):
    """Find the simple rank-one directions in a space of q-by-k matrices.

    For a*b^T in the space, each perpendicular matrix E supplies a^T E b=0.
    Multiply these equations by monomials of a, retaining just one copy of
    b. Once the quotient dimensions stabilize, two contractions recover a.
    """
    n = span.shape[1]
    if n==1:
        return normalize(span.T)
    u = la.qr(span,mode='full',check_finite=False)[0]
    eq = u[:,n:].T.reshape(-1,q,k)
    prev = n
    for deg in range(2,k+4):
        indices = multiply(q,deg-1,1)
        mat = np.zeros((len(indices),len(eq),len(monomials(q,deg)),k))
        mat[np.arange(len(indices))[:,None,None],np.arange(len(eq))[None,:,None],
            indices[:,None,:]] = eq
        z = kernel(mat.reshape(len(indices)*len(eq),-1),tol=2.e-8)
        r = z.shape[1]
        stable = (prev == r)
        prev = r
        if not stable or r<minimum or (r>minimum and deg<k):
            continue
        basis = z.reshape(-1,k,r)[indices.T].reshape(q,-1,r)
        aa = shift_points(basis,rng)
        if len(aa)<minimum:
            continue
        bb = np.linalg.svd(np.einsum('pij,ai->apj',eq,aa))[2][:,-1]
        for _ in range(4):
            ca = np.einsum('pij,ai->apj',eq,aa)
            cb = np.einsum('pij,aj->api',eq,bb)
            err = np.einsum('apj,aj->ap',ca,bb)
            jac = np.concatenate([cb,ca],axis=2)
            # Two normalizations remove the scale freedoms.
            jac = np.concatenate([jac,np.concatenate([aa,0*bb],axis=1)[:,None,:],
                                  np.concatenate([0*aa,bb],axis=1)[:,None,:]],axis=1)
            da = (np.linalg.pinv(jac)[:,:,:len(eq)] @ err[:,:,None])[:,:,0]
            aa,bb = normalize(aa-da[:,:q]),normalize(bb-da[:,q:])
            if np.max(abs(da))<1.e-12:
                break
        v = (aa[:,:,None]*bb[:,None,:]).reshape(len(aa),-1)
        v = v[np.linalg.norm(v @ u[:,n:],axis=1)<1.e-7]
        v = v[~np.tril(abs(v @ v.T)>1-1.e-10,-1).any(axis=1)]
        if len(v)>=minimum:
            return v
    raise ValueError('Rank-one section did not stabilize')


def unpolarize(n):
    i,j = np.triu_indices(n)
    pos = np.zeros((n,n),dtype=int)
    pos[i,j] = pos[j,i] = np.arange(len(i))
    a = np.eye(len(i))[pos]
    for s,t in zip(i,j):
        if s!=t:
            a[s,t] = a[t,s] = .5*(a[s,t]-a[s,s]-a[t,t])
    return a


def groups(m,h,rng):
    """Decompose a symmetric matrix pencil into its gain-line blocks."""
    v,n,_ = m.shape
    if v==1:
        return np.ones((1,1)),[np.linalg.svd(m[0])[0][:,:h]]
    flat = m.reshape(v,-1)
    # For H>N a generic pencil also has isolated eigenvalues with no
    # connection to a gain line. Only the physical kernels have collinear
    # images under *all* slices of the tensor.
    excess = max(0,h-n)
    for _ in range(5):
        a,b = (rng.normal(size=(2,v)) @ flat).reshape(2,n,n)
        u = np.linalg.svd(a)[0][:,:h]
        eig,x = la.eig(u.T @ a @ u,u.T @ b @ u)
        lines = []
        subspaces = []
        for i in range(len(eig)):
            if abs(eig[i].imag)>1.e-6:
                continue
            xi = u @ x[:,i]
            if np.linalg.norm(xi.imag)>np.linalg.norm(xi.real):
                xi = xi.imag
            else:
                xi = xi.real
            dirs,s,_ = np.linalg.svd(m @ xi,full_matrices=False)
            if s[1]>s[0]*2.e-6:
                continue
            c = dirs[:,0]
            if len(lines) and np.max(abs(lines @ c))>1-1.e-10:
                continue
            lines.append(c)
            null = np.linalg.svd(a-eig[i].real*b)[2]
            count = (abs(eig-eig[i])<2.e-7*(1+abs(eig[i]))).sum()
            if h<n:
                reduced = u.T @ (a-eig[i].real*b) @ u
                null = np.linalg.svd(reduced)[2] @ u.T
            ker = null[-count:].T
            # Refine using the joint image, including all repeated roots.
            images = (m @ ker).reshape(v,-1)
            lines[-1] = np.linalg.svd(images,full_matrices=False)[0][:,0]
            subspaces.append(np.linalg.qr(b @ ker)[0])
        if sum(x.shape[1]+excess for x in subspaces)==h:
            break
    lines = np.stack(lines)
    if not excess:
        for i,(line,space) in enumerate(zip(lines,subspaces)):
            # Use all channels orthogonal to this line to extract its
            # joint kernel, mitigating close incidental pencil roots.
            other = np.eye(v)-np.outer(line,line)
            joint = ((other @ flat).reshape(-1,n) @ u)
            dual = u @ np.linalg.svd(joint,full_matrices=False)[2][-space.shape[1]:].T
            images = m @ dual
            lines[i] = np.linalg.svd(images.reshape(v,-1),full_matrices=False)[0][:,0]
            subspaces[i] = np.linalg.qr(np.einsum('a,abc->bc',lines[i],images))[0]
        return lines,subspaces

    # Annihilating any v-1 groups leaves an independent collection.
    # Intersect its column spaces over the choices containing group i.
    sizes = np.array([a.shape[1]+excess for a in subspaces])
    missing = [[] for _ in lines]
    for off in combinations(range(len(lines)),v-1):
        on = [i for i in range(len(lines)) if i not in off]
        vec = np.linalg.svd(lines[list(off)])[2][-1]
        null = np.linalg.svd((vec @ flat).reshape(n,n))[2][sum(sizes[on]):]
        for i in on:
            missing[i].append(null)
    spaces = [np.linalg.svd(np.vstack(rest))[2][-size:].T
              for size,rest in zip(sizes,missing)]
    return lines,spaces


def refine_direct(w,g,counts,slope,m):
    # Fit the two polarized derivatives together. A single gain-line
    # variable is shared by all the heads in a repeated eigenspace.
    h,q,k = w.shape
    n,v = slope.shape
    u,s,vh = np.linalg.svd(w,full_matrices=False)
    a,b = u[:,:,0],vh[:,0]*s[:,:1]
    line = normalize(g[np.cumsum(counts)-1])
    src = np.repeat(np.arange(len(line)),counts)
    amp = np.sum(g*line[src],axis=1)
    i,j = np.triu_indices(n)
    nloc = q+k+1
    params = h*nloc+len(line)*v
    for it in range(5):
        w = (a[:,:,None]*b[:,None,:]).reshape(h,n)
        c = line[src]*amp[:,None]
        ww = w[:,i]*w[:,j]
        delta = np.column_stack([c.T @ ww-m[:,i,j],c.T @ w-slope.T]).ravel()
        if np.linalg.norm(delta)<3.e-15*(np.linalg.norm(m)+np.linalg.norm(slope)):
            break
        dw = np.zeros((h,nloc,n))
        dw[:,:q] = (np.eye(q)[:,:,None]*b[:,None,None,:]).reshape(h,q,n)
        dw[:,q:q+k] = (a[:,None,:,None]*np.eye(k)[:,None,:]).reshape(h,k,n)
        derivative = np.concatenate([dw[:,:,i]*w[:,None,j]+dw[:,:,j]*w[:,None,i],dw],axis=2)
        vals = np.column_stack([ww,w])
        jac1 = derivative[:,:,None,:]*c[:,None,:,None]
        jac1[:,-1] = line[src,:,None]*vals[:,None,:]
        total = np.zeros((len(line),vals.shape[1]))
        np.add.at(total,src,amp[:,None]*vals)
        jac2 = total[:,None,None,:]*np.eye(v)[:,:,None]
        jac = np.vstack([jac1.reshape(h*nloc,-1),jac2.reshape(len(line)*v,-1)])
        norms = np.zeros((params,h+len(line)))
        norms[:h*nloc,:h].reshape(h,nloc,h)[:,:q] = a[:,:,None]*np.eye(h)[:,None,:]
        norms[h*nloc:,h:] = (line[:,:,None]*np.eye(len(line))[:,None,:]).reshape(-1,len(line))
        step = la.lstsq(np.hstack([jac,norms]).T,np.r_[delta,np.zeros(h+len(line))],
                        lapack_driver='gelsy')[0]
        loc = step[:h*nloc].reshape(h,nloc)
        a = normalize(a-loc[:,:q])
        b -= loc[:,q:q+k]
        amp -= loc[:,-1]
        line = normalize(line-step[h*nloc:].reshape(line.shape))
    return a[:,:,None]*b[:,None,:],line[src]*amp[:,None]


def direct_once(c,rng):
    q,k,v = c['shape']
    h = c['heads']
    n = q*k
    # P'(0)=2/9 and P''(0)=2/27 for the two zero rivals.
    m = np.einsum('iju,klw,uwv->vikjl',unpolarize(q),unpolarize(k),
                  np.array(c['curvature'])*13.5,optimize=True).reshape(v,n,n)
    slope = 4.5*np.array(c['slope']).reshape(n,v)
    lines,spaces = groups(m,h,rng)
    counts = [a.shape[1] for a in spaces]
    if h<=n:
        dual = np.linalg.pinv(np.column_stack(spaces))
        blocks = []
        j = 0
        for count,line in zip(counts,lines):
            d = dual[j:j+count]
            blocks.append(d @ np.einsum('i,ijk->jk',line,m) @ d.T)
            j += count
    else:
        terms = [np.einsum('i,ja,kb->ijkab',line,s,s).reshape(v*n*n,-1)
                 for s,line in zip(spaces,lines)]
        coeff = la.lstsq(np.column_stack(terms),m.ravel(),lapack_driver='gelsy')[0]
        blocks = [t.reshape(r,r) for t,r in zip(
            np.split(coeff,np.cumsum(np.square(counts))[:-1]), counts)]
    chosen = []
    for space,block,r in zip(spaces,blocks,counts):
        cand = rank_one(space,q,k,r,rng)
        if len(cand)>r:
            cand = cand[orthogonal_sets(cand @ space,np.linalg.inv(block),r)]
        chosen.extend(cand)
    w = np.stack(chosen)
    lines = np.repeat(lines,counts,axis=0)
    linear = (w[:,:,None]*lines[:,None,:]).reshape(h,-1)
    alpha = np.linalg.lstsq(linear.T,slope.ravel(),rcond=None)[0]
    quad = np.einsum('ai,aj,ak->aijk',lines,w,w).reshape(h,-1)
    beta = np.linalg.lstsq(quad.T,m.ravel(),rcond=None)[0]
    W = (w*(beta/alpha)[:,None]).reshape(h,q,k)
    return refine_direct(W,lines*(alpha**2/beta)[:,None],counts,slope,m)


def direct(c,rng):
    for attempt in range(5):
        try:
            return direct_once(c,rng)
        except (np.linalg.LinAlgError,ValueError):
            if attempt==4:
                raise


def solve(c,probes):
    rng = np.random.default_rng(6241)
    w,gains = rotor(c,rng) if 'panels' in c else direct(c,rng)
    out = []
    for item in probes:
        win = item['window']
        ticks,keep,query,key,value = map(np.array,zip(*item['steps']))
        n = len(ticks)
        with_age = np.empty((n,key.shape[1]+1))
        with_age[:,:-1] = key
        q = np.empty(query.shape[1]+1)
        values = gains @ value.T
        y = 0.
        for i in range(n):
            q[:-1],q[-1] = query[i],np.tanh(y)
            ages = ticks[i]-ticks[:i+1]
            ix = np.where((ages==0)|((ages<=win)&(keep[:i+1]==1)))[0]
            with_age[ix,-1] = ages[ix]/(1.+ages[ix])
            logits = np.einsum('j,hjk->hk',q,w) @ with_age[ix].T
            weights = np.exp(logits-logits.max(axis=1,keepdims=True))
            y = np.sum((weights*values[:,ix]).sum(axis=1)/weights.sum(axis=1))
        out.append(float(y))
    return out


def refine_panel(z,idx,readings):
    r,n = z.shape
    i,j = idx
    b = np.linalg.lstsq((z[:,i]*z[:,j]).T,readings,rcond=None)[0]
    # Refine the projected columns and pickup vectors. Unit lengths
    # fix the unobservable scale of each direction.
    for _ in range(5):
        zz = z[:,i]*z[:,j]
        delta = (zz.T @ b-readings).ravel()
        if np.linalg.norm(delta)<2.e-15*np.linalg.norm(readings):
            break
        dz = (z[:,None,i]*np.eye(n)[:,j]+z[:,None,j]*np.eye(n)[:,i])
        jac1 = (dz[:,:,:,None]*b[:,None,None,:]).reshape(r*n,-1)
        jac2 = (zz[:,None,:,None]*np.eye(3)[:,None,:]).reshape(r*3,-1)
        jac = np.vstack([jac1,jac2])
        norms = np.zeros((r*(n+3),r))
        norms[:r*n] = (z[:,:,None]*np.eye(r)[:,None,:]).reshape(r*n,r)
        step = la.lstsq(np.hstack([jac,norms]).T,np.r_[delta,np.zeros(r)],
                        lapack_driver='gelsy')[0]
        z = normalize(z-step[:r*n].reshape(r,n))
        b -= step[r*n:].reshape(r,3)
    return z


def panel_directions(panel,h,rng):
    n = h-2
    r = h+panel['pilot']
    loss = panel['loss']
    i,j = np.triu_indices(n)
    idx = i[i<n-loss],j[i<n-loss]
    t = np.zeros((3,n,n))
    readings = np.array(panel['bridge'])
    t[:,*idx] = t[:,idx[1],idx[0]] = readings.T
    a,b,c = t
    zero = np.zeros_like(a)
    # Skew flattening: the nullspace consists of L with b_i cross Lz_i
    # zero for every i. The recorded block rows already have rank 2r.
    skew = np.block([[zero,-c,b],[c,zero,-a],[-b,a,zero]])
    mat = skew[np.arange(3*n)%n<n-loss]
    ell = np.linalg.svd(mat)[2][2*r:].reshape(-1,3,n)
    span = ell.transpose(1,0,2).reshape(-1,n)
    product_vectors = rank_one(span,3,len(ell),r,rng)
    z = normalize(np.linalg.lstsq(span,product_vectors.T,rcond=None)[0].T)
    if len(z)>r:
        picks = np.linalg.lstsq((z[:,idx[0]]*z[:,idx[1]]).T,readings,rcond=None)[0]
        z = z[np.argsort(np.linalg.norm(picks,axis=1))[-r:]]
    return refine_panel(z,idx,readings)


def encoded_panel(z,h,encoder):
    uniform = isinstance(encoder,str)
    angles = np.arange(h)*(np.pi/h) if uniform else np.array(encoder)
    cos,sin = np.cos(angles),np.sin(angles)
    best = np.inf
    for group in combinations(range(len(z)),h):
        x = z[list(group)].T
        null = np.linalg.svd(x)[2][-2:]
        # A projective change of coordinates preserves circular order
        # on the real projective line, up to reversal.
        order = np.argsort(np.arctan2(*null) % np.pi)
        for direction in ([1] if uniform else [1,-1]):
            for start in range(1 if uniform else h):
                ordered = x[:,order[(start+direction*np.arange(h))%h]]
                _,s,v = np.linalg.svd(np.vstack([ordered*cos,ordered*sin]),
                                      full_matrices=False)
                if s[-1]<best:
                    best = s[-1]
                    solution = ordered*v[-1]
    return solution


def synchronize(panels,cons):
    # Uniform encoding permits a signed cyclic shift (antiperiod H)
    # and a reversal. Each odd harmonic individually gives a one-
    # dimensional nullspace for the p complex panel multipliers.
    p,n,h = panels.shape
    freq = np.arange(3,h,2)
    coeff = np.exp((1j*np.pi/h)*np.outer(np.arange(h),freq))
    # enumeration over reversals only, fixing the first panel's order
    modes = (cons @ panels @ coeff).transpose(2,1,0)
    rev = np.array([[1,*rest] for rest in product([1,-1],repeat=p-1)])
    m = np.where(rev[:,None,None,:]>0,modes,modes.conj())
    v = np.linalg.svd(m)[2][:,:,-1,:].conj()
    ratios = v/v[:,:,:1]
    ratios /= np.maximum(abs(ratios),1.e-30)
    phases = np.exp((1j*np.pi/h)*np.outer(freq,np.arange(h)))
    score = np.where(rev[:,None,:]>0,ratios,ratios.conj())
    fit = abs((score.transpose(0,2,1) @ phases).real)
    i = np.argmax(fit.max(axis=2).sum(axis=1))
    shifts = np.argmax(fit[i],axis=1)
    ix = shifts[:,None]+rev[i,:,None]*np.arange(h)
    return np.take_along_axis(panels,ix[:,None,:]%h,axis=2)*(1-2*((ix[:,None,:]//h)%2))


def panel_correction(panel,P,frame,pilot):
    """Whiten each panel's linearized error in encoder coordinates.

    P @ frame already obeys the two angle constraints. Eliminate nuisance
    directions (pickup gains and optional pilot) by projection, and remove
    the overall scale freedom of P.
    """
    n,h = frame.shape
    i,j = np.triu_indices(n)
    valid = i<n-panel['loss']
    i,j = i[valid],j[valid]
    measured = np.asarray(panel['bridge'])
    raw = (P @ frame).T
    lengths = np.linalg.norm(raw,axis=1)
    z = raw/lengths[:,None]
    if pilot is not None:
        z = np.vstack([z,pilot])
    zz = z[:,i]*z[:,j]
    b = np.linalg.lstsq(zz.T,measured,rcond=None)[0]
    diff = (zz.T @ b-measured).ravel()
    dz = (z[:,None,i]*np.eye(n)[:,j]+z[:,None,j]*np.eye(n)[:,i])
    jac = (dz[:,:,:,None]*b[:,None,None,:]).reshape(len(z),n,-1)
    nuisance = (zz[:,None,:,None]*np.eye(3)[:,None,:]).reshape(3*len(z),-1)
    if pilot is not None:
        tangent = la.null_space(pilot[None,:])
        nuisance = np.vstack([nuisance,tangent.T @ jac[-1]])
    q = np.linalg.qr(nuisance.T)[0]
    tangent = la.null_space(P.reshape(1,-1))
    J = np.einsum('hij,kh->jik',jac[:h],frame/lengths).reshape(len(diff),n*n)
    J = J @ tangent
    J -= q @ (q.T @ J)
    u,r = np.linalg.qr(J)
    change = la.solve_triangular(r,tangent.T,trans='T').T
    local = P.ravel()-change @ (u.T @ diff)
    return local.reshape(n,n),change.T.reshape(-1,n,n)


def join_panels(c,proj,pilots,cons):
    # A constrained least squares step in the panel measurements, with
    # the left nullspace of the stacked drives enforcing compatibility.
    p,n,h = proj.shape
    theta = np.arange(h)*np.pi/h if isinstance(c['encoder'],str) else np.asarray(c['encoder'])
    frame = np.linalg.svd(np.stack([np.cos(theta),np.sin(theta)]))[2][2:]
    P = proj @ frame.T
    changes = []
    for i,panel in enumerate(c['panels']):
        P[i],change = panel_correction(panel,P[i],frame,pilots[i])
        changes.append(change)
    alignment = (cons @ P).reshape(p,-1).T
    u,s,v = np.linalg.svd(alignment)
    scales = v[-1]
    perp = u[:,p-1:].T
    residual = perp @ alignment @ scales
    directions = np.vstack([(f @ w).reshape(len(w),-1)*t for f,w,t in
                            zip(cons,changes,scales)])
    step = la.lstsq(perp @ directions.T,residual,lapack_driver='gelsy')[0]
    for i,(delta,w) in enumerate(zip(np.split(step,p),changes)):
        P[i] -= np.einsum('i,ijk->jk',delta,w)
    return P @ frame


def rotor(c,rng):
    q,k,_ = c['shape']
    h = c['heads']
    p = len(c['panels'])
    d = np.vstack([a['drives'] for a in c['panels']])
    proj,pilots = [],[]
    for panel in c['panels']:
        z = panel_directions(panel,h,rng)
        enc = encoded_panel(z,h,c['encoder'])
        proj.append(enc)
        pilot = None
        if panel['pilot']:
            pilot = z[np.argmin(abs(z @ normalize(enc,axis=0)).max(axis=1))]
        pilots.append(pilot)
    proj = np.array(proj)
    cons = np.linalg.svd(d.T)[2][q*k:].reshape(p-1,p,h-2).transpose(1,0,2)
    if isinstance(c['encoder'],str):
        proj = synchronize(proj,cons)
    proj = join_panels(c,proj,pilots,cons)
    scalings = np.linalg.svd((cons @ proj).reshape(p,-1),full_matrices=False)[0][:,-1]
    x = (proj*scalings[:,None,None]).reshape(len(d),h)
    u = normalize(np.linalg.lstsq(d,x,rcond=None)[0],axis=0)
    def monitor(name,factor):
        data = np.array(c[name])
        return data[:,:-1] @ u,data[:,-1]*factor
    r,y = monitor('rise',4.5)
    bend,z = monitor('bend',13.5)
    sp,s = monitor('spread',4.5**2)
    beta = np.linalg.solve(bend*bend,z)
    # Rise leaves an affine plane for alpha=c*t. Spread is linear
    # after adjoining the three quadratic monomials on this plane.
    base = np.linalg.lstsq(r,y,rcond=None)[0]
    a,b = np.linalg.svd(r)[2][-2:]
    mat = (sp*sp) @ np.stack([2*base*a,2*base*b,a*a,2*a*b,b*b]).T
    init = np.linalg.solve(mat,s-(sp*sp) @ base**2)
    alpha = base+a*init[0]+b*init[1]
    for _ in range(3):
        jac = np.vstack([r,2*sp**2*alpha])
        alpha -= np.linalg.lstsq(jac,np.r_[r @ alpha-y,(sp*sp) @ alpha**2-s],rcond=None)[0]
    return (u*(beta/alpha)).T.reshape(h,q,k),(alpha**2/beta)[:,None]
