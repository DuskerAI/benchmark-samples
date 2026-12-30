"""Identify the aliased exponential polynomials and evaluate their raw response."""
from itertools import combinations, product
import math
import numpy as np
import scipy.linalg as la
from algebra import solve, norm, unit
from refit import refine


def roots(lam, length):
    # Use a consistent branch on negative real full-period multipliers.
    log = np.log(abs(lam)) + 1j*(np.pi if lam.imag == 0 and lam.real<0 else np.angle(lam))
    return np.exp((log + 2j*np.pi*np.arange(length))/length)


def supports(lam,length,width):
    if lam.imag:
        return np.array(list(combinations(range(length),width)), dtype=np.int32)
    pairs, singles = [],[]
    for i in range(length):
        other = (-i-int(lam.real<0)) % length
        if i == other:
            singles.append(i)
        if i < other:
            pairs.append((i, other))
    ids = []
    for t in range(len(singles)+1):
        if t>width or (width-t)%2:
            continue
        for single in combinations(singles,t):
            for subset in combinations(pairs,(width-t)//2):
                ids.append(single + sum(subset,()))
    return np.asarray(ids,dtype=np.int32).reshape(-1,width)


def filt(port, z, key, degree):
    weights = port[key]
    t = np.arange(len(weights)) + port['first']
    return (np.asarray(weights)*(t/256.)**degree) @ (z[None,:]**t[:,None])


def clock_pencil(y, stride, length, threshold):
    """ESPRIT, allowing a Jordan chain of length up to three per frequency."""
    y = np.asarray(y)
    hankel = np.lib.stride_tricks.sliding_window_view(y,len(y)//2+1)
    u,s,_ = la.svd(hankel,full_matrices=False)
    rank = min(len(y)//5, np.count_nonzero(s>max(threshold*s[0], 2.e-13)))
    if rank==0:
        return []
    u = u[:,:rank]
    values = la.eigvals(solve(u[:-1],u[1:]))
    powers = length//stride
    # The centroid of eigenvalues of a perturbed confluent block is
    # much more accurate than its separate split eigenvalues.
    remaining = list(values)
    clusters = []
    while remaining:
        a = remaining.pop()
        near = [x for x in remaining if abs(x-a)<min(.0048,.018/powers)]
        for x in near:
            remaining.remove(x)
        value = np.mean([a]+near)
        if .992**stride-.003 < abs(value) < .9995**stride+.003:
            clusters.append((value,len(near)+1))
    return clusters


def pooled_pencil(clocks, length, threshold):
    """A complementary pencil on the full-period subsequences.

    All residues and all meters now have a common pole set. Stacking
    them helps separate nearby repeated multipliers on short records.
    """
    seqs = []
    for c in clocks:
        step = length//c['stride']
        seqs.extend(np.asarray(c['samples'][j::step]) for j in range(step))
    width = max(4, min(44, int(np.median([len(y) for y in seqs])*.62)))
    pieces = [np.lib.stride_tricks.sliding_window_view(y,width).T
              for y in seqs if len(y)>=width]
    if not pieces:
        raise ValueError("No full-period pencil")
    mat = np.hstack(pieces)
    u,s,_ = la.svd(mat,full_matrices=False)
    rank = min(12,width-1,np.count_nonzero(s>threshold*s[0]))
    if not rank:
        raise ValueError("Empty pencil")
    vals = la.eigvals(solve(u[:-1,:rank],u[1:,:rank]))
    groups = [[z] for z in vals]
    while len(groups)>1:
        dist,i,j = min((abs(np.mean(a)-np.mean(b)),i,j)
                       for i,a in enumerate(groups) for j,b in enumerate(groups) if i<j)
        if dist>.022 or len(groups[i])+len(groups[j])>3:
            break
        groups[i].extend(groups.pop(j))
    return groups


def clock_modes(clocks, length, threshold, expand=False, pool=False):
    pencils = [clock_pencil(c['samples'], c['stride'], length, threshold) for c in clocks]
    approx = [u**(length//c['stride']) for c,pencil in zip(clocks,pencils) for u,d in pencil]
    groups = []
    for z in sorted(approx, key=lambda z:z.real):
        for g in groups:
            if abs(z-np.mean(g)) < .019:
                g.append(z)
                break
        else:
            groups.append([z])
    if expand:
        # A highly confluent pencil can lose one singular value or
        # split a triple into a pair and a singleton. Pool the clocks.
        while len(groups)>1:
            means = np.array([np.mean(g) for g in groups])
            dist = abs(means[:,None]-means)+np.eye(len(groups))*10
            i,j = np.unravel_index(np.argmin(dist),dist.shape)
            if dist[i,j]>.034:
                break
            groups[i].extend(groups.pop(j))
    if pool:
        groups = pooled_pencil(clocks,length,threshold)
    lam = np.array([np.mean(g) for g in groups])
    if len(lam)==0 or len(lam)>4:
        raise ValueError("Inconsistent pole count")
    real = abs(lam.imag)<.01
    lam[real] = lam[real].real
    # Record each bucket's index in the full lattice, and its observed
    # polynomial order. Use one set of multipliers for all the clocks.
    data = []
    for c,pencil in zip(clocks,pencils):
        stride = c['stride']
        count = length//stride
        orders = np.zeros((len(lam),count),int)
        allvals = np.array([roots(z,count) for z in lam])
        for z,d in pencil:
            h,i = np.unravel_index(np.argmin(abs(z-allvals)),allvals.shape)
            orders[h,i] += d
        if pool:
            degrees = np.array([len(g) for g in groups])
            if count*sum(degrees)<len(c['samples']):
                orders[:] = degrees[:,None]
            else:
                orders[:] = np.where(orders>0,degrees[:,None],0)
        elif expand:
            orders[orders>0]=3
        if orders.max()>3:
            raise ValueError("Inconsistent multiplicities")
        h,i,t = np.where(orders[:,:,None]>np.arange(3))
        n = np.arange(len(c['samples']))
        data.append((c,count,orders,h,i,t,n))
    for _ in range(20 if expand else 7):
        derivatives = []
        residuals = []
        combined = []
        for c,count,orders,h,i,t,n in data:
            values = np.array([roots(z,count) for z in lam])
            basis = values[h,i]**n[:,None] * (n[:,None]*c['stride']/256)**t
            obs = np.array(c['samples'])
            coefficients = solve(basis,obs)
            pred = basis*coefficients
            res = obs-pred.sum(axis=1)
            jac = (n[:,None]/count) * (pred @ np.eye(len(lam))[h])
            jac -= basis@solve(basis,jac)
            derivatives.append(jac)
            residuals.append(res)
            y = np.zeros((*orders.shape,3),complex)
            y[h,i,t] = coefficients
            combined.append((orders,y))
        delta = solve(np.vstack(derivatives),np.hstack(residuals))
        delta[real] = delta[real].real
        if max(abs(delta))<1.e-14:
            break
        if not np.isfinite(delta).all() or np.max(abs(delta))>.09:
            raise ValueError("Unstable clock fit")
        lam *= np.exp(delta)
        if np.max(abs(lam))>1.08 or np.min(abs(lam))<.55:
            raise ValueError("Implausible multipliers")
    if expand:
        for o,y in combined:
            # Keep only polynomial orders supported by the fit.
            o[:] = ((abs(y)>2.e-7)*np.arange(1,4)).max(axis=2)
    if any(norm(err)>2.e-7*max(norm(c['samples']),1.e-5)
           for err,c in zip(residuals,clocks)):
        raise ValueError("Residual in clock modes")
    return [(z,[(o[j],y[j]) for o,y in combined]) for j,z in enumerate(lam)
            if z.imag>=0 and any(o[j].max()>0 for o,y in combined)]


def bucket_basis(clocks, length, z, degree):
    """Map raw polynomial coefficients to folded polynomial coefficients."""
    rows = []
    for c in clocks:
        count = length//c['stride']
        design = np.zeros((count,degree,len(z),degree),complex)
        moments = [filt(c,z,'aperture',i) for i in range(degree)]
        idx = np.arange(len(z))
        for j in range(degree):
            for k in range(j+1):
                design[idx%count,k,idx,j] = math.comb(j,k)*moments[j-k]
        rows.append(design.reshape(count*degree,len(z),degree))
    return np.concatenate(rows,axis=0)


def gain_matrix(data, clocks, degree):
    # Use a homogeneous coordinate 1 for the meters of known gain.
    unknown = [i for i,c in enumerate(clocks) if c['gain'] is None]
    mats = []
    for i,(orders,y) in enumerate(data):
        scale = np.zeros(1+len(unknown))
        if i in unknown:
            scale[1+unknown.index(i)] = 1
        else:
            scale[0] = 1/clocks[i]['gain']
        mats.append(y[:,:degree].reshape(-1,1)*scale)
    return np.vstack(mats)


def clock_candidates(clocks, length, width, lam, data):
    ids = supports(lam,length,width)
    z = roots(lam,length)
    degree = int(max(max(orders) for orders,y in data))
    # Every visible bucket must be hit. Every invisible bucket must be
    # empty or have at least two poles whose entire readings cancel.
    for orders,y in data:
        count = len(orders)
        for j in range(count):
            n = ((ids%count)==j).sum(axis=1)
            ids = ids[(n>=1) if orders[j] else (n!=1)]
    design = bucket_basis(clocks,length,z,degree)
    targets = gain_matrix(data,clocks,degree)
    base = max(norm(targets),1.e-20)
    if len(ids)>250:
        # The highest degree has no contribution from lower moments.
        # Reject large support batches using only this smaller system.
        top = design[degree-1::degree,:,-1]
        y = targets[degree-1::degree]
        survivors = []
        for offset in range(0,len(ids),2048):
            batch = ids[offset:offset+2048]
            block = top.T[batch].transpose(0,2,1)
            q = np.linalg.qr(block,mode="reduced")[0]
            diff = y-q@(q.conj().transpose(0,2,1)@y)
            sv = np.linalg.svdvals(np.concatenate([diff.real,diff.imag],axis=1))
            survivors.append(batch[sv[:,-1]<2.e-5*base])
        ids = np.concatenate(survivors)
    good = []
    for subset in ids:
        a = design[:,subset,:].reshape(len(design),-1)
        # A full column rank fit is required. Unobserved buckets are
        # included as zero measurements in this solve.
        coef,_,rank,_ = np.linalg.lstsq(a,targets,rcond=2.e-11)
        if rank < a.shape[1]:
            continue
        diff = a@coef-targets
        err = np.vstack([diff.real,diff.imag])/base
        _,sv,v = np.linalg.svd(err,full_matrices=False)
        if sv[-1] > 1.e-6:
            continue
        strong = sv>1.e-6
        null = v[~strong]
        if norm(null[:,0]) < .19:
            continue
        if len(null)==1:
            alpha = null[0]/null[0,0]
            if not gain_bounds(alpha[1:]):
                continue
            mag = np.max(abs((coef@alpha).reshape(width,degree)),axis=1)
            if mag.max()>1.0002 or mag.min()<.0098:
                continue
        good.append((v*sv[:,None],z[subset],coef.reshape(width,degree,-1)))
    return good


def gain_bounds(alpha, eps=2.e-4):
    return np.all((abs(alpha)>=.5-eps)&(abs(alpha)<=2.5+eps))


def combine_clocks(options, i=0, prev=None, path=()):
    for mat,z,x in options[i]:
        combined = mat if prev is None else np.vstack([prev,mat])
        _,sv,v = np.linalg.svd(combined,full_matrices=False)
        if sv[-1]>2.e-6:
            continue
        if i+1 < len(options):
            yield from combine_clocks(options,i+1,sv[:,None]*v,path+((z,x),))
        else:
            if abs(v[-1,0])<.19:
                continue
            alpha = v[-1]/v[-1,0]
            if not gain_bounds(alpha[1:]):
                continue
            terms = []
            for poles,linear in path+((z,x),):
                coeff = linear@alpha
                mag = np.max(abs(coeff),axis=1)
                if mag.max()>1.0002 or mag.min()<.0098:
                    break
                terms.append((poles,coeff))
            else:
                yield sv[-1],terms,alpha


def clocks_solution(cal):
    # An entirely canceled meter supplies homogeneous zero constraints.
    # Its (irrelevant) scale must not add a spurious free coordinate.
    clocks = [dict(c, gain=1., samples=np.zeros(len(c['samples'])))
              if np.max(np.abs(c['samples'])) < 2.e-10 else c for c in cal['clocks']]
    cal = dict(cal,clocks=clocks)
    width = cal['width']
    length = math.lcm(*(c['stride'] for c in clocks))
    for threshold,expand,pool in [(1.e-12,False,False),(1.e-12,True,True),
                                  (3.e-14,False,False),(1.e-12,True,False),
                                  (2.e-13,True,False),(2.e-13,True,True),
                                  (2.e-11,False,False),(2.e-13,False,False)]:
        try:
            modes = clock_modes(clocks,length,threshold,expand,pool)
        except (ValueError, np.linalg.LinAlgError):
            continue
        options = [clock_candidates(clocks,length,width,lam,data) for lam,data in modes]
        options.sort(key=len)
        if not options or not options[0]:
            continue
        best = min(combine_clocks(options), default=None,key=lambda el:el[0])
        if best is not None:
            terms = []
            for z,a in best[1]:
                terms.append((z,a))
                if abs(z[0]**length - (z[0]**length).real)>.01:
                    terms.append((z.conj(),a.conj()))
            return refine(cal,terms)
    raise ValueError("No joint clock model")


def predict(cal, probes):
    terms = clocks_solution(cal) if 'clocks' in cal else windows_solution(cal)
    n = np.arange(max((p['end'] for p in probes),default=0)+1)
    response = np.zeros(len(n))
    for z,a in terms:
        poly = a @ ((n/256.)**np.arange(a.shape[1])[:,None])
        response += np.sum(poly*z[:,None]**n,axis=0).real
    return [sum(x*response[p['end']-t] for t,x in p['events']) for p in probes]


def window_roots(samples, W, length):
    """Read candidate full-period multipliers from the annihilating window."""
    _,_,vt = la.svd(samples, full_matrices=True)
    q = vt[-1]@W
    lo,hi = .992**length, .9995**length
    idx = np.where(abs(q)>norm(q)*1.e-14)[0]
    candidate = np.roots(q[idx[-1]::-1])
    remaining = [z for z in candidate if lo-.004 < abs(z) < hi+.004]
    groups = []
    while remaining:
        a = remaining.pop()
        near = [z for z in remaining if abs(z-a)<.0025]
        for z in near:
            remaining.remove(z)
        d = 1+len(near)
        z = np.mean([a]+near)
        if z.imag < -.003 or d>3:
            continue
        if abs(z.imag)<.003:
            z = complex(z.real)
        # A simple root of the (d-1)st derivative is stable even when
        # the repeated root of the original polynomial has split.
        p = np.polynomial.polynomial.polyder(q,d-1)
        dp = np.polynomial.polynomial.polyder(p)
        for _ in range(3):
            z -= np.polynomial.polynomial.polyval(z,p)/np.polynomial.polynomial.polyval(z,dp)
        if lo-2.e-5 < abs(z) < hi+2.e-5:
            groups.append((z,d))
    return groups


def root_sets(groups, rank, compact):
    for k in range(1,5):
        for subset in combinations(groups,k):
            lam = [z for z,d in subset]
            lam += [z.conjugate() for z,d in subset if z.imag]
            if len(lam)>4 or (compact and len(lam)!=2):
                continue
            if any(abs(x-y)<.03999 for x,y in combinations(lam,2)):
                continue
            if sum(d*(2 if z.imag else 1) for z,d in subset)==rank:
                yield subset


class Group:
    """One full-period exponential polynomial, possibly with its conjugate."""
    def __init__(self, cal, lam, y):
        self.lam = lam
        self.y = y
        self.degree = y.shape[1]
        self.width = cal['width']
        self.length = cal['period']
        self.z = roots(lam,self.length)
        self.ids = supports(lam,self.length,self.width)
        self.a,self.b = [np.stack([[filt(p,self.z,key,d) for p in cal['ports']]
                                    for d in range(self.degree)]) for key in ('aperture','echo')]
        gains = cal['gains']
        meter = np.array([p['meter'] for p in cal['ports']])
        known = next(i for i,g in enumerate(gains) if g is not None)
        order = [known]+[i for i in range(len(gains)) if i!=known]
        self.scale = np.eye(len(gains))[meter][:,order]
        self.scale[:,0] /= gains[known]
        self.Y = self.scale*y[:,-1,None]

    def recovered(self, idx, v, alpha):
        """Read lower coefficients and successive FIR moments by back substitution."""
        a,b = self.a[:,:,idx],self.b[:,:,idx]
        d,w = self.degree,self.width
        observed = self.y * (self.scale@alpha)[:,None]
        design = a[0]+v*b[0]
        x = np.zeros((w,d),complex)
        x[:,-1] = solve(design,observed[:,-1])
        err = norm(observed[:,-1]-design@x[:,-1])
        moments = [v]
        # Degree j needs just one new moment v_{d-1-j}. Its coefficient
        # is a binomial multiple of B times the highest-order amplitude.
        for j in range(d-2,-1,-1):
            rhs = observed[:,j].copy()
            for i in range(j+1,d):
                l = i-j
                mat = a[l]+sum(math.comb(l,t)*b[l-t]*u for t,u in enumerate(moments) if t<=l)
                rhs -= math.comb(i,j)*mat@x[:,i]
            aug = np.column_stack((design,math.comb(d-1,j)*b[0]@x[:,-1]))
            values = solve(aug,rhs)
            err += norm(rhs-aug@values)
            x[:,j] = values[:-1]
            moments.append(values[-1])
        mag = np.max(abs(x),axis=1)
        if mag.max()>1.001 or mag.min()<.009 or err>2.e-5*max(norm(observed),1.e-3):
            return None
        if not self.lam.imag and max(abs(np.imag(moments)))>.0001:
            return None
        return self.lam,self.z[idx],x,np.array(moments),alpha,err


def separate_windows(cal, groups, samples, W):
    n = np.arange(W.shape[1])
    basis = []
    pos = []
    for z,d in groups:
        pos.append(len(basis))
        for j in range(d):
            column = W @ (z**n * (n*cal['period']/256)**j)
            basis.append(column)
        if z.imag:
            basis.extend(np.conj(basis[-d:]))
    coeff = solve(np.array(basis).T,samples.T).T
    return [Group(cal,z,coeff[:,i:i+d]) for i,(z,d) in zip(pos,groups)]


def standard_options(group):
    # Project against the unknown inverse gains. At v=2 the augmented
    # matrix has full column rank. Its left inverse turns rank loss at
    # the unknown FIR value into a small ordinary eigenproblem.
    ids = group.ids
    if not len(ids):
        return []
    w = group.width
    a = group.a[0].T[ids].transpose(0,2,1)
    b = group.b[0].T[ids].transpose(0,2,1)
    y = np.broadcast_to(group.Y,(len(ids),)+group.Y.shape)
    t = np.linalg.pinv(np.concatenate([a+2*b,-y],axis=2),rcond=1.e-12)@b
    eig,vectors = np.linalg.eig(t[:,:w])
    with np.errstate(divide='ignore',invalid='ignore'):
        v = 2-1/eig
        alpha = (t[:,w:]@vectors).transpose(0,2,1)
        alpha = alpha/alpha[:,:,:1]
    valid = ((abs(v)<1.501) & (np.max(abs(alpha.imag),axis=2)<.001)
             & (np.min(abs(alpha),axis=2)>.499) & (np.max(abs(alpha),axis=2)<2.501))
    if not group.lam.imag:
        valid &= abs(v.imag)<.001
    results = []
    for i,j in zip(*np.where(valid)):
        # Refine v using the actual overdetermined system.
        value = v[i,j]
        for _ in range(3):
            mat = np.column_stack((a[i]+value*b[i],-group.Y[:,1:]))
            x = solve(mat,group.Y[:,0])
            res = group.Y[:,0]-mat@x
            aug = np.column_stack((mat,b[i]@x[:w]))
            step = solve(aug,res)
            value += step[-1]
            if abs(step[-1])<1.e-13:
                break
        inv = np.r_[1,(x+step[:-1])[w:]]
        if max(abs(inv.imag))>1.e-5 or not gain_bounds(inv.real[1:]):
            continue
        option = group.recovered(ids[i],value,inv.real)
        if option is not None:
            results.append(option)
    return results


def gain_curve(group):
    """Parametrize the projective inverse gains on a compact fixture.

    The three maximal minors of [D(v),Y] omitting a meter column are
    polynomials of degree at most w. Evaluate on roots of unity to get
    their coefficients without a Vandermonde inversion.
    """
    w = group.width
    a = group.a[0].T[group.ids].transpose(0,2,1)
    b = group.b[0].T[group.ids].transpose(0,2,1)
    v = np.exp(2j*np.pi*np.arange(w+1)/(w+1))
    mats = a[:,None]+v[None,:,None,None]*b[:,None]
    cols = []
    for j in range(3):
        y = np.delete(group.Y,j,axis=1)
        mat = np.concatenate([mats,np.broadcast_to(y, mats.shape[:-1]+(2,))],axis=-1)
        cols.append((-1)**j*np.linalg.det(mat))
    curves = np.fft.fft(np.stack(cols,axis=2),axis=1)/(w+1)
    return curves/np.maximum(1.e-60,np.max(abs(curves),axis=(1,2),keepdims=True))


def gain_implicit(group):
    """Linear determinantal equation for the same curve in meter space.

    A polynomial row K of degree w-1 that kills A+vB also kills Y*alpha
    at the sought v. There are w basis rows and w monomials, giving
    a square matrix, linear in alpha, with a null Vandermonde vector.
    """
    w = group.width
    a = group.a[0].T[group.ids]
    b = group.b[0].T[group.ids]
    mat = np.zeros((len(a), w+1,w,w,w+2),complex)
    for i in range(w):
        mat[:,i,:,i] = a
        mat[:,i+1,:,i] = b
    _,_,vt = np.linalg.svd(mat.reshape(len(a),w*(w+1),-1))
    kernel = vt[:,-w:].conj().reshape(len(a),w,w,w+2)
    return np.einsum('sijk,kl->sijl',kernel,group.Y)


def curve_roots(implicit, curve):
    """Intersect two gain curves using a polynomial matrix in one variable."""
    w = len(curve)-1
    coeff = np.einsum('ijl,kl->kij',implicit,curve)
    # Linearize the degree-w, w-by-w polynomial. A generalized
    # eigenproblem also handles a singular leading coefficient.
    a = np.eye(w*w,k=w,dtype=complex)
    b = np.eye(w*w,dtype=complex)
    a[-w:] = -np.hstack(coeff[:-1])
    b[-w:,-w:] = coeff[-1]
    vals = la.eigvals(a,b,check_finite=False)
    return vals[abs(vals)<1.51]


def eval_curve(c,v):
    powers = v**np.arange(len(c))
    y = powers @ c
    dy = (np.arange(1,len(c))*powers[:-1]) @ c[1:]
    return y/y[0],(dy*y[0]-dy[0]*y)/y[0]**2


def compact_options(groups):
    """Two real multipliers or one conjugate pair, with two lost gains."""
    first = groups[0]
    real = len(groups)==2
    second = groups[-1]
    if not len(first.ids) or not len(second.ids):
        return
    c1 = gain_curve(first)
    imp = gain_implicit(first)
    if real:
        c2 = gain_curve(second)
        pairs = product(range(len(c1)),range(len(c2)))
    else:
        c2 = c1.conj()
        pairs = zip(range(len(c1)),range(len(c1)))
    w = first.width
    for i,j in pairs:
        vals = curve_roots(imp[i],c2[j])
        if real:
            vals = vals[abs(vals.imag)<.001].real
        if not len(vals):
            continue
        y = vals[:,None]**np.arange(w+1)@c2[j]
        y /= np.where(abs(y[:,:1])>1.e-40,y[:,:1],1.e-40)
        ok = ((abs(y.imag).max(axis=1)<.005) & (abs(y).min(axis=1)>.49)
              & (abs(y).max(axis=1)<2.51))
        for val,inv in zip(vals[ok],y[ok]):
            if real:
                _,_,vt = np.linalg.svd(imp[i]@inv)
                x = vt[-1].conj()
                v1 = (np.vdot(x[:-1],x[1:])/np.vdot(x[:-1],x[:-1])).real
                v2 = val.real
                if abs(v1)>1.51:
                    continue
            else:
                v1,v2 = val.conjugate(),val
            for _ in range(5):
                alpha,d1 = eval_curve(c1[i],v1)
                beta,d2 = eval_curve(c2[j],v2)
                step = solve(np.column_stack((d1,-d2)),beta-alpha)
                v1 += step[0]
                v2 += step[1]
                if norm(step)<1.e-13:
                    break
            if max(abs(v1),abs(v2))>1.5001 or norm(alpha-beta)>2.e-6:
                continue
            if max(abs(alpha.imag))>1.e-5 or not gain_bounds(alpha.real[1:]):
                continue
            option = first.recovered(first.ids[i],v1,alpha.real)
            if option is None:
                continue
            if real:
                opt2 = second.recovered(second.ids[j],v2,alpha.real)
                if opt2 is not None:
                    yield [option,opt2]
            else:
                yield [option]


def test_fir(cal, path):
    """The local moments must interpolate a single short real FIR."""
    length = cal['period']
    t = np.arange(1,cal['taps']+1)
    lhs,rhs,terms = [],[],[]
    error = 0.
    for lam,z,x,moments,alpha,err in path:
        mat = lam**t * (t*length/256)**np.arange(len(moments))[:,None]
        lhs.extend([mat.real,mat.imag])
        rhs.extend([moments.real,moments.imag])
        error += norm(alpha-path[0][4])+err
        terms.append((z,x))
        if lam.imag:
            terms.append((z.conj(),x.conj()))
    lhs,rhs = np.vstack(lhs),np.hstack(rhs)
    p = solve(lhs,rhs)
    error += norm(lhs@p-rhs)+max(0,sum(abs(p))-1.50001)
    return error,terms,p


def windows_solution(cal):
    samples = np.array([p['samples'] for p in cal['ports']])
    W = np.array(cal['windows'])
    compact = len(cal['gains']) == 3 and len(samples)==cal['width']+2
    groups = window_roots(samples,W,cal['period'])
    best = None
    for chosen in root_sets(groups,len(W)-1,compact):
        components = separate_windows(cal,chosen,samples,W)
        if compact:
            paths = compact_options(components)
        else:
            options = [standard_options(g) for g in components]
            paths = product(*options)
        for path in paths:
            if any(norm(o[4]-path[0][4])>1.e-4 for o in path):
                continue
            score,terms,p = test_fir(cal,path)
            if best is None or score < best[0]:
                best = score,terms,p
                if score < 1.e-9:
                    return refine(cal,terms,p)
    if best is None:
        raise ValueError("Inconsistent integrating fixture")
    return refine(cal,best[1],best[2])
