"""Recovery of confluent exponentials from clock and window measurements."""
from functools import lru_cache
from itertools import combinations, product
from math import comb, lcm
import numpy as np
import scipy.linalg as la


def clusters(points,sep):
    # Group split copies of the same multiple eigenvalue/root.
    remaining = list(range(len(points)))
    while remaining:
        group = [remaining.pop()]
        for i in group:
            for k in remaining[:]:
                if abs(points[i]-points[k])<sep:
                    group.append(k)
                    remaining.remove(k)
        yield group


def roots_of(lam,L):
    argument = np.angle(lam) if abs(lam.imag)>1.e-12 else np.pi*(lam.real<0)
    return abs(lam)**(1/L)*np.exp((1j/L)*(argument+2*np.pi*np.arange(L)))


@lru_cache(None)
def supports(L,width,kind):
    """All admissible subsets. A real multiplier requires conjugate closure."""
    if kind==0:
        return np.array(list(combinations(range(L),width)),dtype=int).reshape(-1,width)
    pairs,single = [],[]
    for i in range(L):
        j = (-i-int(kind<0))%L
        if j==i:
            single.append((i,))
        if j>i:
            pairs.append((i,j))
    sets = []
    for n in range(min(len(single),width)+1):
        if (width-n)%2:
            continue
        for a in combinations(single,n):
            for b in combinations(pairs,(width-n)//2):
                sets.append(sum(a+b,()))
    return np.array(sets,dtype=int).reshape(-1,width)


def pole_sets(lam,L,width):
    k = 0 if lam.imag else (1 if lam.real>0 else -1)
    return supports(L,width,k)


def aperture(z,ports,name='aperture'):
    """Zeroth, first and second moments of each finite aperture."""
    rows = []
    for port in ports:
        w = np.array(port[name])
        offsets = port['first']+np.arange(len(w))
        mats = w[:,None]*z[None,:]**offsets[:,None]
        rows.append(((offsets[None,:]/256.)**np.arange(3)[:,None]) @ mats)
    return np.stack(rows,axis=1)


def clock_modes(m,max_signal):
    y = np.asarray(m['samples'])
    n = len(y)
    a = n//2
    if np.linalg.norm(y)<=1.e-13*max_signal:
        return []
    hankel = la.hankel(y[:a],y[a-1:])
    u,s,_ = np.linalg.svd(hankel,full_matrices=False)
    rank = min(n//5,int((s>s[0]*2.e-13).sum()))
    shift = np.linalg.lstsq(u[:-1,:rank],u[1:,:rank],rcond=None)[0]
    vals = np.linalg.eigvals(shift)
    modes = []
    for group in clusters(vals,.0048):
        root = np.mean(vals[group])
        if .992**m['stride']-.004 < abs(root) < 1.003:
            modes.append([root,min(3,len(group))])
    if not modes:
        return []
    # Average the eigenvalue splittings, then refine against the
    # original trace with a confluent Vandermonde matrix.
    k = np.arange(n)
    z = np.array([a for a,b in modes],dtype=complex)
    powers = np.concatenate([np.arange(b) for a,b in modes])
    ids = np.repeat(np.arange(len(z)),[b for a,b in modes])
    poly = (k[:,None]/n)**powers
    for _ in range(4):
        F = (z[ids]**k[:,None])*poly
        coeff = np.linalg.lstsq(F,y,rcond=None)[0]
        amp = np.zeros((len(coeff),len(z)),dtype=complex)
        amp[np.arange(len(coeff)),ids] = coeff
        der = (k/n)[:,None]*(F @ amp)
        delta = np.linalg.lstsq(np.column_stack([F,der]),y-F @ coeff,rcond=1.e-13)[0][-len(z):]
        if np.max(abs(delta))>.5:
            break
        z *= 1+delta/n
        if np.max(abs(delta))<1.e-13:
            break
    return [(root,b) for root,(_,b) in zip(z,modes)]


def clock_decompose(clocks,L):
    max_signal = max(np.linalg.norm(m['samples']) for m in clocks)
    modes = [clock_modes(m,max_signal) for m in clocks]
    mults = np.array([z**(L//m['stride']) for m,rec in zip(clocks,modes)
                      for z,_ in rec],dtype=complex)
    # Work on representatives of conjugate pairs.
    reps = mults.real+1j*abs(mults.imag)
    lam = []
    for group in clusters(reps,.016):
        root = reps[group].mean()
        if root.imag<.01:
            root = complex(root.real)
        lam.append(root)
    lam = np.asarray(lam)
    info = []
    for m,rec in zip(clocks,modes):
        d = m['stride']
        step = L//d
        y = np.asarray(m['samples'])
        k = np.arange(len(y))
        inds = []
        for z,order in rec:
            g = z**step
            i = np.argmin(abs(lam-(g.real+1j*abs(g.imag))))
            conj = lam[i].imag!=0 and g.imag<0
            j = np.argmin(abs(roots_of(lam[i],L)[:step]**d-(z.conjugate() if conj else z)))
            inds.append((i,conj,j,order))
        info.append((step,d,y,k,inds))
    # Tie the frequencies across clocks. Sharing multipliers is useful
    # when a particular clock barely sees one of the poles.
    for iteration in range(5):
        output = [dict() for _ in lam]
        jac = []
        rhs = []
        for a,(step,d,y,k,inds) in enumerate(info):
            if not inds:
                continue
            cols = []
            for i,conj,j,order in inds:
                z = roots_of(lam[i],L)[j]**d
                if conj:
                    z = z.conjugate()
                cols.append((z**k[:,None])*((k*d/256)[:,None]**np.arange(order)))
            f = np.column_stack(cols)
            coeff = np.linalg.lstsq(f,y,rcond=1.e-14)[0]
            start = 0
            deriv = np.zeros((len(k),len(lam)*2),dtype=complex)
            for mat,(i,conj,j,order) in zip(cols,inds):
                w = coeff[start:start+order]
                start += order
                val = (mat @ w)*k/step
                deriv[:,2*i] += val
                if lam[i].imag:
                    deriv[:,2*i+1] += (-1j if conj else 1j)*val
                if not conj:
                    output[i][a,j] = np.pad(w,(0,3-order))
            residual = y-f @ coeff
            deriv -= f @ np.linalg.lstsq(f,deriv,rcond=1.e-14)[0]
            rhs.append(residual.real)
            jac.append(deriv.real)
        delta = np.linalg.lstsq(np.vstack(jac),np.concatenate(rhs),rcond=1.e-12)[0]
        if np.max(abs(delta))<3.e-16 or iteration==4:
            break
        if abs(delta).max()>.02:
            raise ValueError('Unresolved frequencies')
        lam *= np.exp(delta[::2]+1j*delta[1::2]*(lam.imag!=0))
    return list(zip(lam,output))


def gain_map(clocks):
    # q[0]=1 handles every retained gain. The remaining coordinates
    # represent the unknown inverse gains, common to every pole group.
    basis = np.zeros((len(clocks),1+sum(m['gain'] is None for m in clocks)))
    i = 1
    for j,m in enumerate(clocks):
        if m['gain'] is None:
            basis[j,i] = 1.
            i += 1
        else:
            basis[j,0] = 1./m['gain']
    return basis


def clock_options(lam,y,clocks,L,width,gmap):
    z = roots_of(lam,L)
    sup = pole_sets(lam,L,width)
    # At a bin with a zero reading there must be either zero active
    # aliases or at least two, since the aperture kills no pole.
    active = []
    for a,m in enumerate(clocks):
        step = L//m['stride']
        nonzero = np.array([(a,j) in y for j in range(step)])
        active.append(nonzero)
        if not len(sup):
            break
        bins = sup%step
        good = np.ones(len(sup),dtype=bool)
        for j in range(step):
            counts = (bins==j).sum(axis=1)
            good &= (counts>0 if nonzero[j] else counts!=1)
        sup = sup[good]
    # Convert n-polynomials to equations for a,b,c. The inverse gains
    # occur linearly on the right. Eliminate the pole coefficients to
    # retain small linear constraints for the joint gain fit.
    A,B,C = aperture(z,clocks)
    design = []
    target = []
    for a,act in enumerate(active):
        step = len(act)
        size = 3*step
        H = np.zeros((step,3,L,3),dtype=complex)
        T = np.zeros((step,3,gmap.shape[1]),dtype=complex)
        i = np.arange(L)
        j = i%step
        H[j,0,i,0] = H[j,1,i,1] = H[j,2,i,2] = A[a]
        H[j,0,i,1] = B[a]
        H[j,1,i,2] = 2*B[a]
        H[j,0,i,2] = C[a]
        for j in np.where(act)[0]:
            T[j] = y[a,j][:,None]*gmap[a]
        design.append(H.reshape(size,L,3))
        target.append(T.reshape(size,-1))
    H = np.vstack(design)
    T = np.vstack(target)
    norm = np.linalg.norm(T)
    out = []
    for start in range(0,len(sup),512):
        use = sup[start:start+512]
        cols = H.transpose(1,2,0)[use].reshape(len(use),3*width,-1).transpose(0,2,1)
        Q,R = np.linalg.qr(cols)
        if R.shape[1]!=3*width:
            continue
        valid = abs(R.diagonal(axis1=1,axis2=2)).min(axis=1)>1.e-10
        Q,R,use = Q[valid],R[valid],use[valid]
        if not len(use):
            continue
        proj = Q.conj().transpose(0,2,1) @ T
        err = (Q @ proj-T)/norm
        constraints = np.linalg.qr(np.concatenate([err.real,err.imag],axis=1),mode='r')
        coeff = np.linalg.solve(R,proj)
        out.append((use,constraints,coeff))
    return z,tuple(np.concatenate(x) for x in zip(*out))


def compatible(C,threshold):
    """Batched gain feasibility, allowing an underdetermined intersection."""
    n = C.shape[-1]
    if n==1:
        q = np.ones((len(C),1))
        determined = np.ones(len(C),dtype=bool)
    else:
        a = C[:,:,1:]
        u,s,v = np.linalg.svd(a,full_matrices=False)
        good = s>threshold
        delta = (u.transpose(0,2,1) @ C[:,:,:1])[:,:,0]
        unk = -np.einsum('bij,bi->bj',v,delta*good/np.maximum(s,threshold))
        q = np.column_stack([np.ones(len(C)),unk])
        determined = good.all(axis=1)
    eps = np.linalg.norm((C @ q[:,:,None])[:,:,0],axis=1)
    ok = (eps<threshold*10) & (np.linalg.norm(q[:,1:],axis=1)<2.501*np.sqrt(n))
    ok &= ~determined | ((abs(q[:,1:])>.4998)&(abs(q[:,1:])<2.501)).all(axis=1)
    return ok,determined,q,eps


def choose_clocks(options,width,gmap,tol):
    groups = []
    for z,item in options:
        if not item:
            return None
        sets,C,coeff = item
        ok,known,q,_ = compatible(C,tol)
        strength = abs(coeff @ q[:,:,None]).reshape(len(coeff),width,3).max(axis=2)
        ok &= ~known | ((strength<1.0005)&(strength>.0099)).all(axis=1)
        if not ok.any():
            return None
        groups.append((z,sets[ok],C[ok],coeff[ok]))
    groups.sort(key=lambda t:len(t[1]))
    def extend(index,previous,choices):
        z,sets,C,coeff = groups[index]
        if len(previous):
            C = np.concatenate([C,np.broadcast_to(previous,(len(C),*previous.shape))],axis=1)
        ok,known,q,err = compatible(C,tol)
        for i in np.argsort(np.where(ok,err,np.inf))[:ok.sum()]:
            selected = choices+[i]
            if index+1<len(groups):
                ans = extend(index+1,C[i],selected)
                if ans is not None:
                    return ans
            elif known[i]:
                modes = []
                for (z,sets,_,cf),j in zip(groups,selected):
                    val = (cf[j] @ q[i]).reshape(width,3)
                    strength = abs(val).max(axis=1)
                    if (strength.min()<.0099 or strength.max()>1.0005):
                        break
                    modes.append((z[sets[j]],val))
                else:
                    return modes,gmap @ q[i]
    return extend(0,np.empty((0,gmap.shape[1])),[])


def period_spectra(meters,L):
    # Decimate every trace once more to the common period. Consecutive
    # Hankel columns from every phase now have a shared recurrence.
    seq = [np.asarray(m['samples'][i::L//m['stride']]) for m in meters
           for i in range(L//m['stride'])]
    sizes = [len(x) for x in seq]
    seen = []
    for n in dict.fromkeys([max(4,min(45,int(np.median(sizes)*.55))),
                            min(35,max(sizes)//2),13,9,6]):
        parts = [la.hankel(y[:n],y[n-1:]) for y in seq if len(y)>=n]
        if not parts or n<3:
            continue
        u,s,_ = np.linalg.svd(np.column_stack(parts),full_matrices=False)
        for tol in (5.e-13,2.e-14,2.e-11):
            rank = int((s>tol*s[0]).sum())
            if rank<1 or rank>12 or rank>=n:
                continue
            z = np.linalg.eigvals(np.linalg.lstsq(u[:-1,:rank],u[1:,:rank],rcond=None)[0])
            modes = []
            for group in clusters(z,.018):
                val = z[group].mean()
                if len(group)>3 or not (.992**L-.01 < abs(val)<.9995**L+.01):
                    break
                if abs(val.imag)<.01:
                    val = complex(val.real)
                if val.imag>=0:
                    modes.append((val,len(group)))
            else:
                if (sum((1 if not v.imag else 2)*d for v,d in modes)==rank and
                    sum(1 if not v.imag else 2 for v,d in modes)<=4 and
                    not any(a.imag and L>24 for a,d in modes)):
                    modes.sort(key=lambda a:a[0].real)
                    if any(len(old)==len(modes) and all(d==e and abs(a-b)<1.e-7
                           for (a,d),(b,e) in zip(old,modes)) for old in seen):
                        continue
                    seen.append(modes)
                    yield modes
    # For very close same-sign groups, high multiplicity can split a
    # cluster beyond recognition. Also try a bounded real initial grid
    # when the observed phases agree on that sign.
    est = []
    for m in meters:
        seq = clock_modes(m,0.)
        est.extend(z**(L//m['stride']) for z,_ in seq)
    if (est and all(abs(x.imag)<.25 and x.real*est[0].real>0 for x in est)):
        low,high = .992**L,.9995**L
        for count in (3,2,4):
            if (count-1)*.04>high-low:
                continue
            for a,b in ((.12,.12),(0.,0.),(.25,.125),(.125,.25),(.25,.0),(.0,.25),(.25,.25)):
                grid = np.linspace(low+a*(high-low),high-b*(high-low),count)
                if grid[1]-grid[0]<.035:
                    continue
                for degree in (3,2):
                    yield [(x*np.sign(est[0].real),degree) for x in grid]


def period_fit(meters,L,modes):
    lam = np.array([v for v,d in modes],dtype=complex)
    free = np.array([[not i or z.imag!=0 for i in range(2)] for z in lam]).ravel()
    orders = np.array([d for _,d in modes])
    for iteration in range(8):
        out = [dict() for _ in modes]
        jac = []
        rhs = []
        for a,m in enumerate(meters):
            d = m['stride']
            step = L//d
            y = np.asarray(m['samples'])
            k = np.arange(len(y))
            length = np.sum(orders*(1+(lam.imag!=0)))*step
            if length>len(y):
                return
            design = []
            lead = []
            for u,(root,order) in enumerate(zip(lam,orders)):
                # One block for every possible residue modulo L/stride.
                zs = roots_of(root,L)[:step]**d
                base = (root**(k[:,None]//step))*(zs**(k[:,None]%step))
                mat = base[:,:,None]*(k[:,None,None]*d/256)**np.arange(order)
                mat = mat.reshape(len(y),-1)
                design.append(mat)
                lead.append((u,False,order))
                if root.imag:
                    design.append(mat.conj())
                    lead.append((u,True,order))
            A = np.column_stack(design)
            Q,r = np.linalg.qr(A)
            coeff = la.solve_triangular(r,Q.conj().T @ y,check_finite=False)
            der = np.zeros((len(y),2*len(modes)),dtype=complex)
            pos = 0
            for mat,(u,isconj,order) in zip(design,lead):
                vec = coeff[pos:pos+mat.shape[1]]
                pos += mat.shape[1]
                val = (mat @ vec)*(k/step)
                der[:,2*u] += val
                der[:,2*u+1] += (-1j if isconj else 1j)*val
                if not isconj:
                    for j,row in enumerate(vec.reshape(step,order)):
                        out[u][a,j] = np.pad(row,(0,3-order))
            dM = der[:,free]
            jac.append((dM-Q @ (Q.conj().T @ dM)).real)
            rhs.append((y-A @ coeff).real)
        delta = np.zeros(len(free))
        delta[free] = np.linalg.lstsq(np.vstack(jac),np.concatenate(rhs),rcond=1.e-12)[0]
        if np.linalg.norm(delta)>.06 or not np.isfinite(delta).all():
            return
        if abs(delta).max()<1.e-14 or iteration==7:
            break
        lam *= np.exp(delta[::2]+1j*delta[1::2])
    if max(np.linalg.norm(e) for e in rhs)>1.e-7*max(np.linalg.norm(m['samples']) for m in meters):
        return
    if any(max(abs(row).max() for row in rec.values())>100 for rec in out):
        return
    for threshold in (2.e-8,1.e-6,1.e-4,2.e-3):
        cleaned = [{key:r for key,r in rec.items() if abs(r).max()>threshold} for rec in out]
        if all(cleaned):
            yield list(zip(lam,cleaned)),threshold


def coefficient_map(z,real):
    """Map free real coefficients to the conjugate-symmetric pole weights."""
    if not real:
        return np.hstack([np.eye(len(z)),1j*np.eye(len(z))])
    mat = np.zeros((len(z),len(z)),dtype=complex)
    for j,pole in enumerate(z):
        i = np.argmin(abs(z-pole.conjugate()))
        if i==j:
            mat[j,j] = 1
        elif i>j:
            mat[j,j] = 1
            mat[i,j] = 1
            mat[j,i],mat[i,i] = 1j,-1j
    return mat


def polish_clocks(modes,invg,meters,L,threshold):
    # Fit only after choosing the support. Using raw samples here avoids
    # amplification from close modes in the individual clock traces.
    modes = [(z.copy(),x.copy()) for z,x in modes]
    Y = np.concatenate([m['samples'] for m in meters])
    which = np.repeat(np.arange(len(meters)),[len(m['samples']) for m in meters])
    unknown = [i for i,m in enumerate(meters) if m['gain'] is None]
    scales = Y[:,None]*(which[:,None]==np.array(unknown))
    taps = max(len(m['aperture']) for m in meters)
    weights = np.stack([np.pad(m['aperture'],(0,taps-len(m['aperture']))) for m in meters])[which]
    ticks = np.concatenate([np.arange(len(m['samples']))*m['stride']+m['first']
                            for m in meters])[:,None]+np.arange(taps)
    ts = ticks/256
    info = []
    for z,cf in modes:
        real = abs((z[0]**L).imag)<1.e-6
        mat = coefficient_map(z,real)
        deg = np.where(abs(cf).max(axis=0)>min(1.e-3,max(1.e-9,5*threshold)))[0][-1]+1
        cf[:,deg:] = 0.
        info.append((mat,deg,real))
    invg = invg.copy()
    best = np.inf
    for _ in range(6):
        signal = np.zeros(len(Y))
        cols = []
        for (z,cf),(mat,n,real) in zip(modes,info):
            g = z[0]**L
            if real:
                g = g.real
            phase = weights[:,:,None]*(g**(ticks[:,:,None]//L))*(z**(ticks[:,:,None]%L))
            waves = np.stack([(phase*(ts[:,:,None]**j)).sum(axis=1) for j in range(n+1)],axis=-1)
            val = np.einsum('ijk,jk->i',waves[:,:,:n],cf[:,:n])
            deriv = np.einsum('ijk,jk->i',waves[:,:,1:],cf[:,:n])
            factor = 1 if real else 2
            signal += factor*val.real
            cols.append(factor*deriv.real)
            if not real:
                cols.append(-factor*deriv.imag)
            cols.append(factor*np.einsum('ijk,jl->ilk',waves[:,:,:n],mat).real.reshape(len(Y),-1))
        err = signal-Y*invg[which]
        residual = np.linalg.norm(err)
        if residual<best:
            best = residual
            result = expand_groups(modes,L)
        if residual<2.e-15*np.linalg.norm(Y):
            break
        J = np.column_stack([*cols,-scales])
        step = np.linalg.lstsq(J,err,rcond=5.e-14)[0]
        if np.linalg.norm(step)>1.:
            break
        start = 0
        for (z,cf),(mat,n,real) in zip(modes,info):
            delta = step[start]
            start += 1
            if not real:
                delta += 1j*step[start]
                start += 1
            z *= np.exp(-delta/256.)
            width = mat.shape[1]*n
            cf[:,:n] -= mat @ step[start:start+width].reshape(-1,n)
            start += width
        invg[unknown] -= step[start:]
        if np.max(abs(step))<2.e-13:
            break
    if best>1.e-8*max(1.,np.linalg.norm(Y)):
        return None
    return result


def dense_clocks(meters,L,width,gmap):
    """Variable projection for several nearby real groups on the same bins.

    A multiple cluster can have reliable angular support even when its
    radial splittings in the separate Hankel pencils are inaccurate.
    In that case retain the actual finite apertures in the frequency fit.
    """
    from scipy.optimize import least_squares
    records = [clock_modes(m,0.) for m in meters]
    phase = [[(L//m['stride'])*np.angle(z)/np.pi for z,_ in rec]
             for m,rec in zip(meters,records)]
    if not any(phase):
        return
    sign = (-1)**int(round(next(x[0] for x in phase if x)))
    sets = supports(L,width,sign)
    nbins = []
    for m,vals in zip(meters,phase):
        step = L//m['stride']
        bins = {round((v-int(sign<0))/2)%step for v in vals}
        nbins.append(len(bins))
        if len(bins)>width:
            return
        if bins:
            sets = sets[np.array([set(x%step)==bins for x in sets],dtype=bool)]
    if not len(sets):
        return
    y = np.concatenate([m['samples'] for m in meters])
    which = np.repeat(np.arange(len(meters)),[len(m['samples']) for m in meters])
    target = y[:,None]*gmap[which]
    ticks = np.concatenate([m['first']+np.arange(len(m['samples']))*m['stride'] for m in meters])
    offsets = max(len(m['aperture']) for m in meters)
    weights = np.stack([np.pad(m['aperture'],(0,offsets-len(m['aperture']))) for m in meters])[which]
    t = ticks[:,None]+np.arange(offsets)
    ts = t/256.
    lo,hi = np.log([.992,.9995])*256
    best = np.inf
    answer = None
    for count in (4,3,2):
        if count*width>24 or (.9995**L-.992**L)<.04*(count-1):
            continue
        for degree in (3,2):
            if any(k*count*degree>len(m['samples'])//5 for k,m in zip(nbins,meters)):
                continue
            size = width*count*degree
            trials = []
            for supp in sets:
                z0 = roots_of(sign,L)[supp]
                phases = sign**(t//L)*(z0[:,None,None]**(t%L))
                mat = coefficient_map(z0,True)
                fixed = np.einsum('ijk,ia->jka',phases,mat).real*weights[:,:,None]
                fixed = (fixed[:,:,:,None]*(ts[:,:,None,None]**np.arange(degree))).reshape(*weights.shape,-1)
                def design(rad,reg,fixed=fixed):
                    waves = np.exp(rad[:,None,None]*ts)
                    A = np.einsum('lij,ijk->ilk',waves,fixed).reshape(len(y),-1)
                    B = np.column_stack([A,-target[:,1:]])
                    B = np.vstack([B,np.eye(B.shape[1])*reg])
                    rhs = np.r_[target[:,0],np.zeros(B.shape[1])]
                    Q,R = np.linalg.qr(B)
                    params = la.solve_triangular(R,Q.T @ rhs,check_finite=False)
                    residual = B @ params-rhs
                    der = np.einsum('lij,ijk,lk->il',waves*ts,fixed,params[:size].reshape(count,-1))
                    der = np.vstack([der,np.zeros((B.shape[1],count))])
                    return residual,der-Q @ (Q.T @ der),params
                start = np.linspace(lo+.125*(hi-lo),hi-.125*(hi-lo),count)
                score = np.linalg.norm(design(start,1.e-8)[0])
                if score<1.e-3*np.linalg.norm(y):
                    trials.append((score,z0,mat,design))
            for _,z0,mat,design in sorted(trials,key=lambda a:a[0])[:12]:
                for p,q in ((.125,.075),(.25,.125),(.075,.2),(.05,.05)):
                    start = np.linspace(lo+p*(hi-lo),hi-q*(hi-lo),count)
                    for reg in (1.e-9,1.e-11,0.):
                        fit = least_squares(lambda r:design(r,reg)[0],start,
                                            jac=lambda r:design(r,reg)[1],
                                            gtol=None,bounds=(lo,hi),max_nfev=45)
                        start = fit.x
                    err,_,params = design(start,0.)
                    vals = np.sort(np.exp(start*L/256))
                    if np.min(np.diff(vals))<.039 or np.linalg.norm(err)>=best:
                        continue
                    coeff = params[:size].reshape(count,width,degree)
                    modes = [(z0*np.exp(r/256),np.pad(mat @ x,((0,0),(0,3-degree))))
                             for r,x in zip(start,coeff)]
                    if max(abs(x).max() for _,x in modes)>1.002:
                        continue
                    best = np.linalg.norm(err)
                    answer = expand_groups(modes,L)
                    if best<1.e-13*np.linalg.norm(y):
                        return answer
    if best<1.e-8*np.linalg.norm(y):
        return answer


def clocks(c):
    meters = c['clocks']
    # A completely dark trace constrains amplitudes but supplies no
    # gain information. Its unidentified gain can be set to one.
    largest = max(np.linalg.norm(m['samples']) for m in meters)
    meters = [dict(m,gain=1.) if m['gain'] is None and
              np.linalg.norm(m['samples'])<=1.e-13*largest else m for m in meters]
    L = lcm(*(m['stride'] for m in meters))
    width = c['width']
    gmap = gain_map(meters)
    def attempt(modes,eps):
        if sum(1 if not v.imag else 2 for v,_ in modes)>4:
            return None
        if any(v.imag and L>24 for v,_ in modes):
            return None
        options = []
        for lam,y in modes:
            options.append(clock_options(lam,y,meters,L,width,gmap))
            if not options[-1][1]:
                return None
        for tol in [eps,eps*10,eps*100]:
            res = choose_clocks(options,width,gmap,tol)
            if res is not None:
                return polish_clocks(*res,meters,L,tol)
    try:
        res = attempt(clock_decompose(meters,L),1.e-9)
        if res is not None:
            return res
    except (ValueError,np.linalg.LinAlgError):
        pass
    for spectrum in period_spectra(meters,L):
        try:
            for modes,eps in period_fit(meters,L,spectrum):
                res = attempt(modes,eps)
                if res is not None:
                    return res
        except (ValueError,np.linalg.LinAlgError):
            continue
    result = dense_clocks(meters,L,width,gmap)
    if result is not None:
        return result
    raise ValueError('No clock assignment')


def expand_groups(modes,L):
    poles = []
    coeff = []
    for z,w in modes:
        poles.extend(z)
        coeff.extend(w)
        if abs((z[0]**L).imag)>1.e-6:
            poles.extend(z.conj())
            coeff.extend(w.conj())
    return np.array(poles),np.array(coeff)


def solve(c,probes):
    z,coeff = clocks(c) if 'clocks' in c else windows(c)
    lag = np.arange(1+max(p['end'] for p in probes))[:,None]
    impulse = np.sum(z**lag * (coeff[:,0]+(lag/256)*(coeff[:,1]+(lag/256)*coeff[:,2])),axis=1).real
    return [float(sum(x*impulse[p['end']-tick] for tick,x in p['events'])) for p in probes]


def window_roots(w,y,L):
    # The unobserved linear combination of the windows yields a single
    # annihilating polynomial. Its other roots can be genuine decoys.
    q = np.linalg.svd(y)[2][-1] @ w
    q /= np.linalg.norm(q)
    poly = np.polynomial.polynomial
    z = poly.polyroots(q)
    z = z[(abs(z)>.992**L-.006)&(abs(z)<.9995**L+.006)]
    roots = []
    for group in clusters(z,.0049):
        order = len(group)
        if order>3:
            continue
        x = z[group].mean()
        if abs(x.imag)<1.e-5:
            x = complex(x.real)
        if x.imag<0:
            continue
        deriv = poly.polyder(q,order-1)
        for _ in range(4):
            denom = poly.polyval(x,poly.polyder(deriv))
            if denom==0:
                break
            x -= poly.polyval(x,deriv)/denom
        if .992**L<=abs(x)<=.9995**L:
            roots.append((x,order))
    return roots


def window_subsets(w,y,L,compact):
    roots = window_roots(w,y,L)
    r = len(w)-1
    k = np.arange(w.shape[1])
    choices = []
    for size in range(1,3 if compact else 5):
        for group in combinations(roots,size):
            points = [z for z,_ in group]+[z.conjugate() for z,_ in group if z.imag]
            if (len(points)!=2 if compact else len(points)>4):
                continue
            if sum(d*(2 if z.imag else 1) for z,d in group)!=r:
                continue
            if any(abs(a-b)<.03999 for a,b in combinations(points,2)):
                continue
            if L>12 and any(z.imag for z in points):
                continue
            design = []
            offsets = []
            j = 0
            for z,d in group:
                f = w @ ((z**k[:,None])*((k*L/256)[:,None]**np.arange(d)))
                design.append(f)
                offsets.append(slice(j,j+d))
                j += d
                if z.imag:
                    design.append(f.conj())
                    j += d
            a = np.column_stack(design)
            coeff,_,rank,s = np.linalg.lstsq(a,y.T,rcond=1.e-13)
            if rank!=r or abs(coeff).max()>500:
                continue
            seq = [(lam,coeff[off].T) for (lam,d),off in zip(group,offsets)]
            choices.append((s[-1]/s[0],seq))
    for _,seq in sorted(choices,key=lambda a:-a[0]):
        yield seq


def real_system(a):
    return np.concatenate([a.real,a.imag],axis=0)


class WindowBlock:
    def __init__(self,c,lam,y):
        ports = c['ports']
        self.L = c['period']
        self.lam = lam
        self.real = lam.imag==0
        self.d = y.shape[1]
        self.width = c['width']
        self.y = y
        self.sets = pole_sets(lam,self.L,self.width)
        self.z = roots_of(lam,self.L)
        self.a = aperture(self.z,ports)
        self.b = aperture(self.z,ports,'echo')
        self.meter = np.array([p['meter'] for p in ports])
        self.g0 = gain_map([dict(gain=g) for g in c['gains']])
        self.Y = self.g0[self.meter]*y[:,-1,None]
        self.A = self.a[0].T[self.sets].transpose(0,2,1)
        self.B = self.b[0].T[self.sets].transpose(0,2,1)
        ticks = np.arange(1,c['taps']+1)
        self.echo = (lam**ticks)*(ticks*self.L/256)**np.arange(self.d)[:,None]
        self.max_v = 1.5001*abs(lam)

    def leading(self,indices,vals):
        # Solve for the highest pole coefficients and the common inverse
        # gains at each proposed echo value.
        ix = np.where(abs(vals)<self.max_v)[0]
        if self.real:
            ix = ix[abs(vals[ix].imag)<1.e-5]
        if not len(ix):
            return
        indices = indices[ix]
        vals = vals[ix]
        D = self.A[indices]+vals[:,None,None]*self.B[indices]
        M = np.concatenate([D,np.broadcast_to(-self.Y[:,1:],
                            (len(D),len(self.Y),self.Y.shape[1]-1))],axis=2)
        U,R = np.linalg.qr(M)
        idx = np.where(abs(R.diagonal(axis1=1,axis2=2)).min(axis=1)>1.e-9)[0]
        rhs = self.Y[:,0]
        param = np.linalg.solve(R[idx],(U[idx].conj().transpose(0,2,1) @ rhs)[:,:,None])[:,:,0]
        error = np.linalg.norm((M[idx] @ param[:,:,None])[:,:,0]-rhs,axis=1)
        gains = param[:,self.width:]
        lead = param[:,:self.width]
        good = ((error<2.e-6*max(1,np.linalg.norm(rhs)))&
                (abs(gains.imag).max(axis=1)<2.e-5)&
                (abs(gains).min(axis=1)>=.49995)&(abs(gains).max(axis=1)<2.5002)&
                (abs(lead).max(axis=1)<1.0001))
        for i in np.where(good)[0]:
            j = idx[i]
            yield indices[j],vals[j],np.r_[1.,gains[i].real],lead[i]

    def standard(self):
        # Project away the gain columns. At the true v, A+v B drops
        # column rank. At 2 it has full rank by the fixture test.
        Q = np.linalg.qr(self.Y,mode='complete')[0][:,self.Y.shape[1]:].conj().T
        A,B = Q @ self.A,Q @ self.B
        transfer = np.linalg.pinv(A+2*B,rcond=1.e-12) @ B
        eig = np.linalg.eigvals(transfer)
        i,j = np.where(abs(eig)>.28)
        vals = 2-1/eig[i,j]
        return self.leading(i,vals)

    def lower(self,index,v,gains,lead):
        # Work down through the polynomial degrees. Each new echo moment
        # occurs only in the direction B x_top at its first appearance.
        a = self.a[:,:,self.sets[index]]
        b = self.b[:,:,self.sets[index]]
        t = self.d-1
        x = np.zeros((3,self.width),dtype=complex)
        x[t] = lead
        moments = [v]
        matrices = [a[0]+v*b[0]]
        data = self.y*(self.g0 @ gains)[self.meter,None]
        penalty = np.linalg.norm(matrices[0] @ lead-data[:,t])
        for i in range(1,self.d):
            j = t-i
            mix = a[i]+sum(comb(i,u)*moments[u]*b[i-u] for u in range(i))
            mat = np.column_stack([matrices[0],comb(t,j)*b[0] @ lead])
            y = data[:,j]-comb(t,j)*mix @ lead
            for k in range(j+1,t):
                y -= comb(k,j)*matrices[k-j] @ x[k]
            sol = np.linalg.lstsq(mat,y,rcond=None)[0]
            penalty += np.linalg.norm(mat @ sol-y)
            x[j] = sol[:-1]
            moments.append(sol[-1])
            matrices.append(mix+sol[-1]*b[0])
        strength = abs(x).max(axis=0)
        if strength.max()>1.0002 or strength.min()<.0098 or penalty>1.e-5*max(1.,np.linalg.norm(data)):
            return None
        z = self.z[self.sets[index]]
        if self.real:
            perm = abs(z[:,None]-z.conj()).argmin(axis=1)
            if abs(x-x[:,perm].conj()).max()>1.e-4:
                return None
        return z,x.T,np.array(moments),gains,penalty

    def curves(self):
        # Cramer's rule for the compact fixture. The three homogeneous
        # gain coordinates are polynomials of degree at most width in v.
        n = self.width+1
        grid = np.exp(2j*np.pi*np.arange(n)/n)
        D = self.A[:,None]+grid[None,:,None,None]*self.B[:,None]
        arr = np.empty((len(D),n,3),dtype=complex)
        for i in range(3):
            block = -self.Y[:,[1,2]].copy()
            if i>0:
                block[:,i-1] = self.Y[:,0]
            mat = np.concatenate([D,np.broadcast_to(block,(*D.shape[:3],2))],axis=3)
            arr[:,:,i] = np.linalg.det(mat)
        raw = np.fft.fft(arr,axis=1)/n
        return raw/np.maximum(np.linalg.norm(raw,axis=(1,2))[:,None,None],1.e-100)


def joint_window(blocks,parts):
    # The echo moments from *every* group must interpolate one common
    # real filter, including both members of non-real conjugate pairs.
    gains = parts[0][3]
    if any(abs(a[3]-gains).max()>5.e-5 for a in parts):
        return None
    mat = real_system(np.vstack([a.echo for a in blocks]))
    target = real_system(np.concatenate([p[2] for p in parts]))
    filt = np.linalg.lstsq(mat,target,rcond=1.e-12)[0]
    err = np.linalg.norm(mat @ filt-target)
    if err>2.e-5:
        return None
    if np.sum(abs(filt))>1.5005:
        # Hermite interpolation may be ill-conditioned for nearby
        # multipliers. Keep an approximate filter for the joint fit.
        filt = np.linalg.lstsq(np.vstack([mat,np.eye(len(filt))*1.e-6]),
                               np.r_[target,np.zeros(len(filt))],rcond=None)[0]
        err = np.linalg.norm(mat @ filt-target)
        if err>2.e-5 or np.linalg.norm(filt)>1.51:
            return None
    score = err+sum(p[-1]+np.linalg.norm(p[3]-gains) for p in parts)
    return score,[(p[0],p[1]) for p in parts],gains,filt


def standard_fixture(blocks):
    collection = []
    for block in blocks:
        choices = []
        for leading in block.standard():
            if collection and not any(abs(p[3]-leading[2]).max()<5.e-5 for p in collection[0]):
                continue
            candidate = block.lower(*leading)
            if candidate is not None:
                choices.append(candidate)
        if not choices:
            return
        collection.append(choices)
    for parts in product(*collection):
        result = joint_window(blocks,parts)
        if result is not None:
            yield result


def reduced_curve(c):
    # Discard common homogeneous factors in a parametrization, e.g.
    # when the echo arm has a rank-deficient leading matrix.
    while len(c)>1 and np.linalg.norm(c[-1])<1.e-11:
        c = c[:-1]
    n = np.linalg.norm(c,axis=0).argmax()
    if len(c)>1:
        for root in np.polynomial.polynomial.polyroots(c[:,n]):
            if len(c)<=1 or abs(root)>1.e6:
                continue
            values = np.polynomial.polynomial.polyval(root,c)
            if np.linalg.norm(values)<2.e-9*max(1,abs(root))**(len(c)-1):
                tmp = np.zeros_like(c[:-1])
                tmp[-1] = c[-1]
                for i in range(len(tmp)-1,0,-1):
                    tmp[i-1] = c[i]+root*tmp[i]
                c = tmp/np.linalg.norm(tmp)
    return c


def bezout(c):
    # Implicit equation of the rational gain curve. For a point y,
    # this gives coefficients of det[y, c(u), c(t)] / (u-t).
    n = len(c)-1
    b = np.zeros((n,n,3),dtype=complex)
    cross = np.cross(c[:,None,:],c[None,:,:])
    for i in range(n+1):
        for j in range(i):
            k = np.arange(i-j)
            b[i-1-k,j+k] += cross[i,j]
    return b


def polynomial_eigs(p):
    # Companion linearization for a small square polynomial matrix.
    n = p.shape[-1]
    dim = n*(len(p)-1)
    if dim==0:
        return []
    left = np.eye(dim,k=n,dtype=complex)
    left[-n:] = -np.hstack(p[:-1])
    right = np.eye(dim,dtype=complex)
    right[-n:,-n:] = p[-1]
    return la.eigvals(left,right,check_finite=False)


def compact_fixture(blocks):
    # For each group the leading measurements sweep out a curve in
    # the projective inverse-gain plane. The common gains are at a
    # transverse intersection. Substitute the first parametrization
    # into the second curve's Bezout matrix and solve for its roots.
    x,y = blocks[0],blocks[-1]
    cg = [reduced_curve(c) for c in x.curves()]
    if len(blocks)==1:
        ch = [c.conj() for c in cg]
        pairs = [(i,i) for i in range(len(cg))]
    else:
        ch = [reduced_curve(c) for c in y.curves()]
        pairs = product(range(len(cg)),range(len(ch)))
    bmat = [bezout(c) for c in ch]
    ind,vals,other = [],[],[]
    for i,j in pairs:
        poly = np.einsum('abc,dc->dab',bmat[j],cg[i])
        roots = np.asarray(polynomial_eigs(poly))
        roots = roots[abs(roots)<=x.max_v]
        if x.real:
            roots = roots[abs(roots.imag)<2.e-5]
        if len(roots)==0:
            continue
        h = roots[:,None]**np.arange(len(cg[i])) @ cg[i]
        coords = h[:,1:]/(h[:,:1]+1.e-100)
        mask = ((abs(coords.imag).max(axis=1)<1.e-4)&
                (abs(coords).max(axis=1)<2.501)&(abs(coords).min(axis=1)>.499))
        vals.extend(roots[mask])
        ind.extend([i]*mask.sum())
        other.extend([j]*mask.sum())
    if not ind:
        return
    if not x.real:
        for lead in x.leading(np.asarray(ind),np.asarray(vals)):
            part = x.lower(*lead)
            if part is None:
                continue
            result = joint_window(blocks,[part])
            if result is not None:
                yield result
    else:
        # When y lies on the second curve, the Bezout kernel is the
        # vector [1, u, ..., u^(d-1)] at the desired parameter.
        for i,j,val in zip(ind,other,vals):
            coord = val**np.arange(len(cg[i])) @ cg[i]
            B = bmat[j] @ coord
            z = np.linalg.svd(B)[2][-1].conj()
            if len(z)<2:
                # A line has a linear parametrization, invert it directly.
                ab = np.linalg.lstsq(ch[j].T,coord,rcond=None)[0]
                if len(ab)<2 or abs(ab[0])<1.e-15:
                    continue
                u = ab[1]/ab[0]
            else:
                u = np.vdot(z[:-1],z[1:])/max(1.e-30,np.vdot(z[:-1],z[:-1]).real)
            if abs(u)>y.max_v or abs(u.imag)>1.e-4:
                continue
            for a in x.leading(np.array([i]),np.array([val])):
                first = x.lower(*a)
                if first is None:
                    continue
                for b in y.leading(np.array([j]),np.array([u])):
                    last = y.lower(*b)
                    if last is None:
                        continue
                    result = joint_window(blocks,[first,last])
                    if result is not None:
                        yield result


def instrument(c):
    # Map the raw impulse into each measured window, keeping one matrix
    # for every delayed-arm tap so that the FIR derivative is exact.
    w = np.asarray(c['windows'])
    L,K = c['period'],c['taps']
    m,N = w.shape
    p = len(c['ports'])
    out = np.zeros((1+K,p,m,L*(N+K)+30))
    ticks = L*np.arange(N)
    for i,port in enumerate(c['ports']):
        for delay in range(K+1):
            for j,x in enumerate(port['echo' if delay else 'aperture']):
                out[delay,i][:,ticks+port['first']+j+L*delay] += w*x
    return out.reshape(1+K,p*m,-1)


def refine_windows(c,blocks,candidate):
    # Joint Gauss-Newton steps on the actual measurements avoid
    # extrapolating small errors in nearly coincident multiple roots.
    _,modes,gains,filt = candidate
    gains,filt = gains.copy(),filt.copy()
    modes = [(z.copy(),x.copy()) for z,x in modes]
    L = c['period']
    F = instrument(c)
    t = np.arange(F.shape[-1])
    y = np.array([p['samples'] for p in c['ports']])
    meter = blocks[0].g0[blocks[0].meter]
    Y = (y[:,:,None]*meter[:,None,:]).reshape(y.size,-1)
    coords = []
    for b,(z,x) in zip(blocks,modes):
        # A real group has a real coefficient for a real pole and a
        # conjugate pair of coefficients on every non-real pair.
        mat = coefficient_map(z,b.real)
        coords.append(mat)
    for iteration in range(6):
        h = np.zeros(len(t))
        deriv = []
        for b,(z,x),mat in zip(blocks,modes,coords):
            coeff = x[:,:b.d]
            mult = z[0]**L if not b.real else (z[0]**L).real
            waves = (mult**(t[:,None]//L))*(z**(t[:,None]%L))
            powers = (t[:,None]/256)**np.arange(b.d)
            response = ((waves @ coeff)*powers).sum(axis=1)
            scale = 1 if b.real else 2
            h += scale*response.real
            deriv.append(scale*(response.real*t/256)[:,None])
            if not b.real:
                deriv.append(-scale*(response.imag*t/256)[:,None])
            linear = (waves @ mat).real
            deriv.append(scale*(linear[:,:,None]*powers[:,None,:]).reshape(len(t),-1))
        raw = F.reshape(-1,len(t)) @ h
        taps = raw.reshape(len(F),-1).T
        err = taps @ np.r_[1.,filt]-Y @ gains
        if iteration>0 and np.linalg.norm(err)<3.e-15*np.linalg.norm(y):
            break
        M = (np.r_[1.,filt] @ F.reshape(len(F),-1)).reshape(y.size,-1)
        jac = np.column_stack([M @ np.column_stack(deriv),taps[:,1:],-Y[:,1:]])
        step = np.linalg.lstsq(jac,err,rcond=5.e-14)[0]
        start = 0
        for b,(z,x),mat in zip(blocks,modes,coords):
            delta = step[start]
            start += 1
            if not b.real:
                delta += 1j*step[start]
                start += 1
            z *= np.exp(-delta/256.)
            nr = mat.shape[1]*b.d
            x[:,:b.d] -= mat @ step[start:start+nr].reshape(-1,b.d)
            start += nr
        filt -= step[start:start+len(filt)]
        gains[1:] -= step[start+len(filt):]
        if np.max(abs(step))<2.e-13:
            break
    if (np.linalg.norm(err)>5.e-9*np.linalg.norm(y) or np.sum(abs(filt))>1.5003 or
            abs(gains[1:]).max()>2.50005 or abs(gains[1:]).min()<.49995):
        return None
    return expand_groups(modes,L)


def windows(c):
    L = c['period']
    w = np.array(c['windows'])
    y = np.array([row['samples'] for row in c['ports']])
    compact = len(c['ports'])==c['width']+2 and len(c['gains'])==3
    solve_fixture = compact_fixture if compact else standard_fixture
    pending = []
    for seq in window_subsets(w,y,L,compact):
        blocks = [WindowBlock(c,lam,readings) for lam,readings in seq]
        if any(len(b.sets)==0 for b in blocks):
            continue
        for candidate in solve_fixture(blocks):
            if candidate[0]<1.e-9:
                result = refine_windows(c,blocks,candidate)
                if result is not None:
                    return result
            else:
                pending.append((candidate,blocks))
    for candidate,blocks in sorted(pending,key=lambda x:x[0][0]):
        result = refine_windows(c,blocks,candidate)
        if result is not None:
            return result
    raise ValueError('No window assignment')
