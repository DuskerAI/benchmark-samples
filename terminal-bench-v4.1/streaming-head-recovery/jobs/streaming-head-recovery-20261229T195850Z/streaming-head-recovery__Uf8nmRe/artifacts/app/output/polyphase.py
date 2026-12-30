"""Identification of aliased, polynomially modulated impulse responses."""
import itertools as it
import math
import numpy as np
import scipy.linalg as la
from algebra import svd, kernel, solve


def all_roots(lam,L):
    return np.exp((np.log(complex(lam))+2j*np.pi*np.arange(L))/L)


def supports(lam,L,w):
    z = all_roots(lam,L)
    if np.isreal(lam):
        # Real multipliers require conjugate-closed supports.
        singles = np.nonzero(abs(z.imag)<1e-10)[0]
        pairs = np.nonzero(z.imag>1e-10)[0]
        both = {i:np.argmin(abs(z-z[i].conjugate())) for i in pairs}
        indices = []
        for k in range(len(singles)+1):
            if w>=k and (w-k)%2==0:
                for real in it.combinations(singles,k):
                    for group in it.combinations(pairs,(w-k)//2):
                        indices.append(real+group+tuple(both[i] for i in group))
    else:
        indices = list(it.combinations(range(L),w))
    return np.array(indices,int).reshape(-1,w)


def filter_moments(port,key,z):
    filt = np.asarray(port[key])
    f = port['first']+np.arange(len(filt))
    return (f[None,:]/256)**np.arange(3)[:,None] @ (filt[:,None]*z[None,:]**f[:,None])


def root_clusters(roots, gap):
    parts = []
    for z in roots:
        close = [i for i,p in enumerate(parts) if np.min(abs(z-np.asarray(p)))<gap]
        group = [z]
        for i in reversed(close):
            group.extend(parts.pop(i))
        parts.append(group)
    return parts


def multiplier_subsets(c,values,W,compact):
    L,w = c['period'],c['width']
    R = len(W)-1
    q = kernel(values,1)[:,0] @ W
    polynomial = np.polynomial.Polynomial(q)
    lo,hi = .992**L,.9995**L
    eig = polynomial.roots()
    cand = []
    for group in root_clusters(eig[(abs(eig)>lo-.006)&(abs(eig)<hi+.006)],.0045):
        lam,d = np.mean(group),len(group)
        if d>3:
            continue
        # A multiple root is a simple root of the appropriate derivative.
        P = polynomial.deriv(d-1)
        Q = P.deriv()
        for _ in range(4):
            lam -= P(lam)/Q(lam)
        if abs(lam.imag)<1e-6:
            lam = lam.real
        if lo<abs(lam)<hi and lam.imag>=0 and (not lam.imag or L<=12):
            cand.append((lam,d))
    for k in range(1,5):
        for sub in it.combinations(cand,k):
            size = sum(1+int(np.iscomplex(x)) for x,d in sub)
            rank = sum(d*(1+int(np.iscomplex(x))) for x,d in sub)
            if size>4 or size*w>24 or rank!=R or (compact and size!=2):
                continue
            if any(abs(x-y)<.03999 for (x,_),(y,_) in it.combinations(sub,2)):
                continue
            if any(x.imag and x.imag<.01999 for x,_ in sub):
                continue
            yield sub


def project_ports(sub,W,Y,L):
    n = np.arange(W.shape[1])
    basis = []
    for lam,d in sub:
        J = W @ (lam**n[:,None]*(n[:,None]*L/256)**np.arange(d))
        basis.append(J)
        if np.iscomplex(lam):
            basis.append(J.conj())
    basis = np.column_stack(basis)
    co = solve(basis,Y.T).T
    if np.linalg.norm(co@basis.T-Y)>1e-5*np.linalg.norm(Y):
        return None
    result = []
    for lam,d in sub:
        result.append(co[:,:d].T.copy())
        co = co[:,d*(1+int(np.iscomplex(lam))):]
    return result


class PortGroup:
    def __init__(self,c,lam,co):
        self.lam = lam
        self.L = c['period']
        self.z = all_roots(lam,self.L)
        self.w = c['width']
        ports = c['ports']
        self.support = supports(lam,self.L,self.w)
        self.known = next(i for i,x in enumerate(c['gains']) if x is not None)
        self.gain = c['gains'][self.known]
        self.G = len(c['gains'])
        self.free = [i for i in range(self.G) if i!=self.known]
        self.meters = np.array([p['meter'] for p in ports])
        self.A,self.B = (np.stack([filter_moments(p,key,self.z) for p in ports],axis=1)
                         for key in ['aperture','echo'])
        self.co = np.asarray(co,dtype=complex)
        self.d = len(co)
        self.Y = np.eye(self.G)[self.meters]*co[-1,:,None]
        r = np.arange(1,c['taps']+1)
        self.fir = lam**r * (r[None,:]*self.L/256)**np.arange(self.d)[:,None]

    def leading(self,idx,v):
        """Infer inverse gains and their derivative along the leading curve."""
        A = self.A[0][:,idx]
        B = self.B[0][:,idx]
        H = np.column_stack((A+v*B,-self.Y[:,self.free]))
        rhs = self.Y[:,self.known]/self.gain
        inv = np.linalg.pinv(H,rcond=1e-12)
        ans = inv@rhs
        grad = -inv @ (B@ans[:self.w])
        return ans,grad

    def complete(self,idx,v):
        # Work from the highest degree down. Each lower coefficient
        # introduces one new FIR moment, multiplying B times the leading x.
        w = self.w
        A,B = self.A[:,:,idx], self.B[:,:,idx]
        H = A[0]+v*B[0]
        M = np.column_stack((H,-self.Y[:,self.free]))
        rhs = self.Y[:,self.known]/self.gain
        ans = solve(M,rhs)
        gains = np.full(self.G,1/self.gain,dtype=complex)
        gains[self.free] = ans[w:]
        if (max(abs(gains.imag))>0.004 or max(abs(gains))>2.505 or
            min(abs(gains))<.496 or abs(v)>1.502):
            return
        if np.isreal(self.lam) and abs(v.imag)>1e-4:
            return
        if np.linalg.norm(M@ans-rhs)>8e-4*np.linalg.norm(self.co[-1]):
            return
        gains = gains.real
        x = np.zeros((3,w),complex)
        x[self.d-1] = ans[:w]
        moments = [v]
        H1 = A[1]+v*B[1]
        if self.d>=2:
            d = self.d-1
            C = B[0]@x[d]
            y = self.co[d-1]*gains[self.meters] - d*H1@x[d]
            Q = np.column_stack((H,d*C))
            mid = solve(Q,y)
            if np.linalg.norm(Q@mid-y)>2e-3*(1+np.linalg.norm(y)):
                return
            x[d-1] = mid[:w]
            m1 = mid[-1]
            moments.append(m1)
            if self.d==3:
                H1 += m1*B[0]
                H2 = A[2]+v*B[2]+2*m1*B[1]
                y = self.co[0]*gains[self.meters] - H1@x[1] - H2@x[2]
                Q[:,-1] = C
                low = solve(Q,y)
                if np.linalg.norm(Q@low-y)>2e-3*(1+np.linalg.norm(y)):
                    return
                x[0] = low[:w]
                moments.append(low[-1])
        if np.max(abs(x)) > 1.002 or np.min(np.max(abs(x),axis=0))<.009:
            return
        return gains,np.array(moments),self.z[idx],x.T

    def standard(self):
        # The known leading readings Y times the inverse gain vector
        # are in range(A+v B). At v=2 the augmented matrix has full
        # rank, so (2-v)^-1 is an ordinary eigenvalue.
        if not len(self.support):
            return []
        I = self.support
        B = self.B[0].T[I].transpose(0,2,1)
        A = self.A[0].T[I].transpose(0,2,1)
        D = A+2*B
        C = np.concatenate((D,np.broadcast_to(self.Y,(*D.shape[:2],self.G))),axis=2)
        Z = np.linalg.pinv(C,rcond=1e-11) @ B
        eig,V = np.linalg.eig(Z[:,:self.w])
        with np.errstate(invalid='ignore',divide='ignore'):
            v = 2-1/eig
            g = -(Z[:,self.w:]@V)/eig[:,None,:]
            scale = 1/(g[:,self.known]*self.gain)
            g *= scale[:,None,:]
        ok = ((abs(v)<=1.502) & (np.max(abs(g.imag),axis=1)<0.005) &
              (np.min(abs(g),axis=1)>.495) & (np.max(abs(g),axis=1)<2.505))
        if np.isreal(self.lam):
            ok &= abs(v.imag)<1e-4
        ix,jx = np.where(ok)
        result = []
        for i,j in zip(ix,jx):
            idx = I[i]
            t = v[i,j]
            # Refine using the full rectangular pencil.
            H = np.column_stack((A[i]+t*B[i],-self.Y[:,self.free]))
            rhs = self.Y[:,self.known]/self.gain
            sol = solve(H,rhs)
            if np.linalg.norm(H@sol-rhs)>2e-3*np.linalg.norm(self.co[-1]):
                continue
            for _ in range(2):
                update = solve(np.column_stack((H,B[i]@sol[:self.w])),rhs-H@sol)
                t += update[-1]
                H[:,:self.w] = A[i]+t*B[i]
                sol += update[:-1]
            item = self.complete(idx,t)
            if item is not None:
                result.append(item)
        return result

    def gain_polys(self):
        # In the compact fixture the augmented matrix has one more column
        # than rows. Its signed maximal minors parametrize the gains by v.
        # Interpolate these degree-w polynomials on the unit circle.
        w = self.w
        z = np.exp(2j*np.pi*np.arange(w+1)/(w+1))
        A = self.A[0].T[self.support].transpose(0,2,1)
        B = self.B[0].T[self.support].transpose(0,2,1)
        D = A[:,None]+z[None,:,None,None]*B[:,None]
        Y = np.broadcast_to(self.Y,(*D.shape[:3],3))
        y = np.stack([np.linalg.det(np.concatenate((D,Y[...,[i,(i+1)%3]]),axis=3))
                      for i in [1,2,0]],axis=-1)
        return np.fft.fft(y,axis=1)/(w+1)

    def implicit(self):
        # Every polynomial row l(t) of degree w-1 satisfying
        # l(t)(A+tB)=0 gives an equation l(t)Yg=0. Stack the w rows.
        # At a physical inverse gain vector the resulting w-by-w matrix
        # kills [1,t,...,t^(w-1)].
        w = self.w
        matrices = []
        for idx in self.support:
            A,B = self.A[0][:,idx],self.B[0][:,idx]
            M = np.kron(np.eye(w,w+1),A)+np.kron(np.eye(w,w+1,k=1),B)
            left = kernel(M.T,w).T.reshape(w,w,w+2)
            matrices.append(left @ self.Y)
        return np.array(matrices)


def intersections(poly,implicit,real):
    """Intersect the two compact leading curves by a polynomial eigenproblem."""
    w = len(poly)-1
    mat = np.einsum('ijg,ag->aij',implicit,poly)
    scale = np.max(abs(mat))
    if scale==0:
        return
    mat /= scale
    # Block companion pencil for sum_i mat[i] v^i
    A = np.eye(w*w,k=w,dtype=complex)
    B = np.eye(w*w,dtype=complex)
    A[-w:] = -np.hstack(mat[:-1])
    B[-w:,-w:] = mat[-1]
    eig,Z = la.eig(A,B,check_finite=False)
    idx = np.where((abs(eig)<1.5002) & (abs(eig.imag)<1e-4 if real else True))[0]
    if len(idx)==0:
        return
    vec = Z[:w,idx]
    t = np.sum(vec[1:]*vec[:-1].conj(),axis=0)/np.maximum(1e-100,np.linalg.norm(vec[:-1],axis=0)**2)
    filt = (abs(t)<1.501) & ((abs(t.imag)<2e-4) if real else (abs(t-eig[idx].conj())<1e-3))
    for u,v in zip(eig[idx[filt]],t[filt]):
        yield u,v


def compact_options(groups):
    g1,g2 = groups[0],groups[-1]
    real = len(groups)==2
    params = g1.gain_polys()
    implicit = g2.implicit()
    if not real:
        implicit = implicit.conj()
    pairs = it.product(range(len(params)),range(len(implicit))) if real else ((i,i) for i in range(len(params)))
    for i,j in pairs:
        idx,jdx = g1.support[i],g2.support[j]
        for v,t in intersections(params[i],implicit[j],real):
            # The signed minors also give an inexpensive rejection test
            # before the full two-curve Newton correction.
            estimate = (v**np.arange(g1.w+1)) @ params[i]
            if np.linalg.norm(estimate)>1e-7*np.linalg.norm(params[i]):
                denom = abs(estimate[g1.known]*g1.gain)
                if np.min(abs(estimate))<.47*denom or np.max(abs(estimate))>2.55*denom:
                    continue
            if real:
                v,t = v.real,t.real
                for _ in range(3):
                    x,dx = g1.leading(idx,v)
                    z,dz = g2.leading(jdx,t)
                    step = solve(np.column_stack((dx[-2:],-dz[-2:])),z[-2:]-x[-2:])
                    v,t = v+step[0].real,t+step[1].real
            else:
                for _ in range(3):
                    x,dx = g1.leading(idx,v)
                    step = solve(np.column_stack((dx[-2:].imag,dx[-2:].real)),-x[-2:].imag)
                    v += step[0]+1j*step[1]
            a = g1.complete(idx,v)
            if a is None:
                continue
            if real:
                b = g2.complete(jdx,t)
                if b is not None:
                    yield a,b
            else:
                yield (a,)


def compatible(options,tol=0.008):
    if len(options)==1:
        yield from ((x,) for x in options[0])
        return
    # Prune incompatible gains as soon as a group is appended, even
    # if each separate group admits many roots of its leading pencil.
    def extend(chosen):
        if len(chosen)==len(options):
            yield chosen
            return
        for item in options[len(chosen)]:
            if not chosen or np.linalg.norm(item[0]-chosen[0][0])<tol:
                yield from extend(chosen+(item,))
    yield from extend(())


def window_solutions(c):
    W = np.array(c['windows'])
    values = np.array([p['samples'] for p in c['ports']])
    compact = len(c['ports'])==c['width']+2 and len(c['gains'])==3
    for sub in multiplier_subsets(c,values,W,compact):
        readings = project_ports(sub,W,values,c['period'])
        if readings is None:
            continue
        groups = [PortGroup(c,lam,y) for (lam,d),y in zip(sub,readings)]
        if compact:
            choices = compact_options(groups)
        else:
            options = [g.standard() for g in groups]
            choices = compatible(options)
        F = np.vstack([g.fir for g in groups])
        F = np.vstack((F.real,F.imag))
        for solution in choices:
            gain = solution[0][0]
            if any(np.linalg.norm(gain-x[0])>0.008 for x in solution):
                continue
            b = np.concatenate([x[1] for x in solution])
            b = np.r_[b.real,b.imag]
            taps = solve(F,b)
            err = np.linalg.norm(F@taps-b)
            if np.linalg.norm(taps,ord=1)>1.514 or err>0.003:
                continue
            fitted = [(g.lam,g.d,x[2],x[3]) for g,x in zip(groups,solution)]
            yield fitted,1/gain,taps


def layout(c):
    """Linear maps from impulse samples to meter readings, before gains."""
    from scipy.sparse import coo_matrix
    if 'windows' in c:
        L = c['period']
        W = np.asarray(c['windows'])
        known = c['gains']
        meters = [port['meter'] for port in c['ports']]
        taps = c['taps']
        data = c['ports']
    else:
        known = [rec['gain'] for rec in c['clocks']]
        meters = range(len(known))
        taps = 0
        data = c['clocks']
    samples = np.concatenate([p['samples'] for p in data])
    which = np.repeat(meters,[len(p['samples']) for p in data])
    maps = []
    for r in range(taps+1):
        rows,cols,coeff = [],[],[]
        base = 0
        for p in data:
            filt = p['echo' if r else 'aperture']
            f = np.arange(len(filt))+p['first']
            count = len(p['samples'])
            if 'windows' in c:
                idx = f[None,:]+(np.arange(W.shape[1])[:,None]+r)*L
                ind = np.broadcast_to(idx,(count,)+idx.shape)
                val = W[:,:,None]*np.asarray(filt)
            else:
                ind = f[None,:]+np.arange(count)[:,None]*p['stride']
                val = np.broadcast_to(filt,ind.shape)
            rows.append(np.repeat(np.arange(base,base+count),ind.size//count))
            cols.append(ind.ravel())
            coeff.append(val.ravel())
            base += count
        maps.append(tuple(np.concatenate(x) for x in (rows,cols,coeff)))
    size = (len(samples),max(max(z[1]) for z in maps)+1)
    maps = [coo_matrix((v,(i,j)),shape=size).tocsr() for i,j,v in maps]
    return samples,which,[i for i,g in enumerate(known) if g is None],maps


def fit_response(setup,groups,gains,taps):
    """Polish all real parameters using the original captures.

    Pole angles within one full-period class have fixed offsets. Use
    one common log-radius and (where applicable) frequency increment.
    """
    y,which,free,maps = setup
    t = np.arange(maps[0].shape[1])
    rates = t/256
    G = np.array(gains,dtype=float)
    p = np.array(taps,dtype=float)
    z0,modes,reals,ids = [],[],[],[]
    nonreal = []
    for l,(lam,d,z,_) in enumerate(groups):
        nonreal.append(bool(np.iscomplex(lam)))
        for pole in z:
            if not np.iscomplex(lam) and pole.imag<-1e-9:
                continue
            real = abs(pole.imag)<1e-9
            reals.append(real)
            z0.append(pole)
            modes.append(l)
            ids.extend([(len(z0)-1,j) for j in range(d)])
    z = np.array(z0)
    real = np.array(reals)
    modes = np.array(modes)
    ix,orders = np.array(ids).T
    imag = ~real[ix]
    width = len(ix)+sum(imag)
    poly = rates[:,None]**orders
    best = np.inf
    out = None
    for iteration in range(8):
        M = maps[0]
        for a,Q in zip(p,maps[1:]):
            M = M+a*Q
        basic = (z[None,:]**t[:,None])*np.where(real,1.,2.)
        basis = basic[:,ix]*poly
        basis_real = np.column_stack((basis.real,-basis[:,imag].imag))
        design = (M @ basis_real)*G[which,None]
        co = solve(design,y,tol=1e-13)
        err = y-design@co
        norm = np.linalg.norm(err)/np.linalg.norm(y)
        x = co[:len(ix)].astype(complex)
        x[imag] += 1j*co[len(ix):]
        coeff = np.zeros((len(z),3),complex)
        coeff[ix,orders] = x
        size = np.max(abs(coeff),axis=1)
        violation = max(0.,max(abs(G))-2,.4-min(abs(G)),max(size)-1,.01-min(size),
                        max(abs(z))-.9995,.992-min(abs(z)),sum(abs(p))-1.5)
        score = norm+violation
        if score < best:
            best = score
            out = z.copy(),coeff,np.where(real,1.,2.)
        if norm<1e-14 or (iteration>0 and norm>1.02*best):
            break
        # Derivative of z^t w.r.t. 256 log(z) is (t/256) z^t.
        partial = basic*(coeff[:,0]+rates[:,None]*(coeff[:,1]+rates[:,None]*coeff[:,2]))
        h = partial.real.sum(axis=1)
        base = M@h
        J = [design]
        for i,complex_group in enumerate(nonreal):
            u = partial[:,modes==i].sum(axis=1)*rates
            J.append((M@u.real)*G[which])
            if complex_group:
                J.append(-(M@u.imag)*G[which])
        J.extend((which==i)*base for i in free)
        J.extend((P@h)*G[which] for P in maps[1:])
        A = np.column_stack(J)
        step = solve(A,err,tol=1e-12)[width:]
        if np.max(abs(step))>0.5:
            break
        j = 0
        for i,complex_group in enumerate(nonreal):
            theta = step[j]+(1j*step[j+1] if complex_group else 0.)
            z[modes==i] *= np.exp(theta/256)
            j += 1+int(complex_group)
        G[free] += step[j:j+len(free)]
        p += step[j+len(free):]
    return best,out


def predict(c,probes):
    setup = layout(c)
    if 'windows' in c:
        gen = window_solutions(c)
    else:
        gen = clock_solutions(c)
    best,ans = np.inf,None
    for groups,gains,taps in gen:
        err,fit = fit_response(setup,groups,gains,taps)
        if err<best:
            best,ans = err,fit
            if best<2e-11:
                break
    if ans is None:
        raise ValueError("No joint fit to the polyphase captures")
    z,co,weights = ans
    t = np.arange(4096)[:,None]
    u = t/256
    h = ((z**t)*(co[:,0]+u*(co[:,1]+u*co[:,2]))).real@weights
    return [sum(v*h[probe['end']-j] for j,v in probe['events']) for probe in probes]


def joint_spectra(clocks,L):
    """Resolve close aliases with a single shift of one full period.

    Each possible starting phase contributes a row of a common Hankel
    matrix. This can preserve the small singular directions lost when
    estimating two nearby multiple poles from a single clock.
    """
    spans = sorted(len(p['samples'])//(L//p['stride']) for p in clocks)
    best = {}
    for periods in set([int(.85*spans[0]),int(.8*spans[len(spans)//2]),
                        int(.6*spans[-1]),min(spans[0],20)]):
        if periods<4:
            continue
        parts = []
        for p in clocks:
            step = L//p['stride']
            y = np.asarray(p['samples'])
            idx = np.arange(len(y)-step*(periods-1))
            if len(idx):
                parts.append(y[idx[:,None]+np.arange(periods)*step])
        _,s,V = svd(np.vstack(parts),full_matrices=False)
        r = np.sum(s>2e-11*s[0])
        if not 1<=r<=12 or periods<=r:
            continue
        Z = V[:r].T
        poles = np.linalg.eigvals(solve(Z[:-1],Z[1:]))
        clusters = root_clusters(poles,.014)
        if len(clusters)>4 or max(map(len,clusters))>3:
            continue
        groups = []
        for cl in clusters:
            lam = np.mean(cl)
            if abs(lam.imag)<.006:
                lam = lam.real
            if lam.imag>=0:
                groups.append((lam,len(cl)))
        if (sum((1+int(np.iscomplex(z)))*d for z,d in groups)!=r or
            any(not .992**L-.003<abs(z)<.9995**L+.003 for z,d in groups)):
            continue
        ratio = s[r-1]/s[0]
        if r not in best or ratio>best[r][0]:
            best[r] = ratio,groups
    for r,(_,groups) in sorted(best.items(),reverse=True):
        if any(r*(L//p['stride'])>len(p['samples']) for p in clocks):
            continue
        # With sufficient periods, expand in every bin at once. First
        # identify the occupied bins, then re-fit on only those columns.
        lambdas = [z for z,d in groups]
        modes = [[dict.fromkeys(range(L//p['stride']),d) for z,d in groups] for p in clocks]
        data = refine_spectra(clocks,L,lambdas,modes,initial=True)
        if data is None:
            continue
        peak = max(abs(b).max() for _,_,bins in data for b in bins)
        for tol in (1e-6,1e-4,2e-8,.002):
            subset = [[{} for _ in lambdas] for _ in clocks]
            for j,(_,d,bins) in enumerate(data):
                for i,arr in enumerate(bins):
                    for b in np.nonzero(np.max(abs(arr),axis=1)>tol*peak)[0]:
                        subset[i][j][b] = d
            if any(not any(p[j] for p in subset) for j in range(len(groups))):
                continue
            result = refine_spectra(clocks,L,lambdas.copy(),subset)
            if result:
                yield result


def clock_spectra(clocks,L,tol):
    # The column space of each Hankel matrix is shift-invariant. A
    # degree-j exponential gives j+1 eigenvalues in a confluent cluster.
    scale = max(np.max(abs(np.array(p['samples']))) for p in clocks)
    measured = []
    for i,p in enumerate(clocks):
        y = np.asarray(p['samples'])
        d = p['stride']
        t = len(y)//2
        H = la.hankel(y[:t],y[t-1:])
        U,s,_ = svd(H,full_matrices=False)
        r = min(len(y)//5,np.sum(s>max(tol*s[0],scale*t*2e-13)))
        if not r:
            continue
        U = U[:,:r]
        eigen = np.linalg.eigvals(solve(U[:-1],U[1:]))
        for group in root_clusters(eigen,.004):
            mu = np.mean(group)
            if not .992**d-.004<abs(mu)<.9995**d+.004:
                continue
            lam = mu**(L//d)
            if abs(lam.imag)<.009:
                lam = lam.real
            if lam.imag>=0:
                measured.append((i,mu,min(3,len(group)),lam))
    if not measured:
        return
    clusters = root_clusters(np.array([t[3] for t in measured]),.017)
    if sum(1+int(np.mean(g).imag>0) for g in clusters)>4:
        return
    lambdas = [np.mean(g) for g in clusters]
    for j,x in enumerate(lambdas):
        if not x.imag:
            lambdas[j] = x.real
    modes = [[{} for _ in lambdas] for c in clocks]
    for i,mu,k,lam in measured:
        j = np.argmin(abs(lam-np.array(lambdas)))
        m = L//clocks[i]['stride']
        pos = int(np.argmin(abs(mu-all_roots(lambdas[j],m))))
        old = modes[i][j].get(pos,0)
        modes[i][j][pos] = min(3,old+k)
    return refine_spectra(clocks,L,lambdas,modes)


def refine_spectra(clocks,L,lambdas,modes,initial=False):
    scale = max(np.max(abs(np.array(p['samples']))) for p in clocks)
    # Joint variable projection. Amplitudes are still independent per
    # surviving alias bin here; frequencies use the common full period.
    nonreal = [j for j,x in enumerate(lambdas) if x.imag]
    count = len(lambdas)+len(nonreal)
    for iteration in range(10):
        residual, jac = [],[]
        readings = []
        for i,p in enumerate(clocks):
            y = np.asarray(p['samples'])
            d,m = p['stride'],L//p['stride']
            t = np.arange(len(y))[:,None]
            data = []
            for j,group in enumerate(modes[i]):
                roots = all_roots(lambdas[j],m)
                for b,k in group.items():
                    data.extend((roots[b],l,j,b,1) for l in range(k))
                    if j in nonreal:
                        data.extend((roots[b].conjugate(),l,j,b,-1) for l in range(k))
            if not data:
                continue
            mu,deg,ix,bins,sgn = map(np.asarray,zip(*data))
            mat = mu**t*(t*d/256)**deg
            inv = np.linalg.pinv(mat,rcond=1e-13)
            amps = inv@y
            err = y-mat@amps
            readings.extend((i,j,b,l,z) for j,b,l,z,sign in zip(ix,bins,deg,amps,sgn) if sign==1)
            J = np.zeros((len(y),count),complex)
            for j in range(len(lambdas)):
                use = (ix==j)
                J[:,j] = mat[:,use]@amps[use]
                if j in nonreal:
                    J[:,len(lambdas)+nonreal.index(j)] = mat[:,use]@(1j*sgn[use]*amps[use])
            J *= t/m
            residual.append(err.real)
            jac.append((J-mat@(inv@J)).real)
        res = np.concatenate(residual)
        J = np.vstack(jac)
        step = solve(J,res,tol=1e-12)
        if max(abs(step))<5e-15 or iteration==9 or initial:
            break
        if max(abs(step))>.02:
            return
        for j in range(len(lambdas)):
            shift = step[j]
            if j in nonreal:
                shift += 1j*step[len(lambdas)+nonreal.index(j)]
            lambdas[j] *= np.exp(shift)
    if np.linalg.norm(res)>1e-6*scale:
        return
    results = []
    for j,lam in enumerate(lambdas):
        bins = [np.zeros((L//p['stride'],3),complex) for p in clocks]
        deg = 0
        for i,k,b,t,val in readings:
            if k==j:
                bins[i][b,t] = val
                deg = max(deg,t+1)
        results.append((lam,deg,bins))
    return results


def possible_supports(w,L,lam,bins):
    idx = supports(lam,L,w)
    # Every observed bin needs a pole. An unobserved bin cannot contain
    # just one, since no active pole is annihilated by any aperture.
    for readings in sorted(bins,key=len,reverse=True):
        m = len(readings)
        alive = np.nonzero(np.max(abs(readings),axis=1)>0)[0]
        positions = idx%m
        for b in alive:
            mask = np.any(positions==b,axis=1)
            idx,positions = idx[mask],positions[mask]
        if not len(idx):
            break
        if len(alive)<m:
            x = np.sort(positions,axis=1)
            eq = x[:,1:]==x[:,:-1]
            dup = np.zeros_like(x,bool)
            dup[:,1:] |= eq
            dup[:,:-1] |= eq
            valid = np.zeros(m,bool)
            valid[alive] = True
            idx = idx[np.all(dup | valid[x],axis=1)]
    return idx


def clock_options(clocks,L,w,lam,bins):
    """Eliminate the spectral coefficients for each admissible support.

    The remaining real constraints are homogeneous in [1, reciprocal
    unknown gains]. Keep this linear system even if it does not fix the
    gains until combined with another group.
    """
    candidates = possible_supports(w,L,lam,bins)
    z = all_roots(lam,L)
    num = 1+sum(p['gain'] is None for p in clocks)
    rows = 3*sum(len(x) for x in bins)
    Y = np.zeros((rows,num),complex)
    A = np.zeros((rows,3*L),complex)
    base = 0
    t = 1
    for p,y in zip(clocks,bins):
        end = base+y.size
        if p['gain'] is None:
            Y[base:end,t] = y.ravel()
            t += 1
        else:
            Y[base:end,0] = y.ravel()/p['gain']
        moments = filter_moments(p,'aperture',z)
        for degree in range(3):
            for j in range(degree+1):
                A[base+3*(np.arange(L)%len(y))+j,3*np.arange(L)+degree] = (
                    math.comb(degree,j)*moments[degree-j])
        base = end
    scale = np.linalg.norm(Y)
    if not scale:
        return []
    out = []
    for offset in range(0,len(candidates),256):
        idx = candidates[offset:offset+256]
        select = (3*idx[:,:,None]+np.arange(3)).reshape(len(idx),-1)
        P = A.T[select].transpose(0,2,1)
        # All three diagonal blocks are the same zeroth moment matrix.
        ranktest = svd(P[:,::3,::3],compute_uv=False)
        good = ranktest[:,-1]>1e-10*ranktest[:,0]
        if not good.any():
            continue
        P,idx = P[good],idx[good]
        X = np.linalg.pinv(P,rcond=1e-12)@Y
        err = (P@X - Y)/scale
        err = np.concatenate((err.real,err.imag),axis=1)
        _,s,vh = svd(err,full_matrices=False)
        for j in np.where(s[:,-1]<3e-6)[0]:
            R = s[j,:,None]*vh[j]
            # Even a free gain must obey its bound. Rows which force
            # a zero gain, e.g. an invisible explanation, are infeasible.
            if max(abs(R[:,0])-2.5*abs(R[:,1:]).sum(axis=1))>1e-5:
                continue
            if num>=2 and s[j,-2]>1e-6:
                if abs(vh[j,-1,0])<.1:
                    continue
                coeff = vh[j,-1]/vh[j,-1,0]
                size = abs(coeff[1:])
                if max(size)>2.501 or min(size)<.499:
                    continue
                value = abs(X[j] @ coeff).reshape(w,3).max(axis=1)
                if max(value)>1.002 or min(value)<.008:
                    continue
            out.append((R,z[idx[j]],X[j]))
    return out


def combine_clocks(clocks,spectra,options):
    w = len(options[0][0][1])
    num = 1+sum(p['gain'] is None for p in clocks)
    order = np.argsort([len(o) for o in options])
    def search(pos,chosen,M):
        if pos==len(order):
            x = np.r_[1.,solve(M[:,1:],-M[:,0],tol=1e-9)]
            if np.linalg.norm(M@x)>1e-5 or np.any((abs(x)<.4995)|(abs(x)>2.5005)):
                return
            inv = iter(x[1:])
            gains = np.array([p['gain'] if p['gain'] is not None else 1/next(inv) for p in clocks])
            groups = []
            for j,(_,z,X) in zip(order,chosen):
                co = (X@x).reshape(w,3)
                if max(abs(co).max(axis=1))>1.001 or min(abs(co).max(axis=1))<.008:
                    return
                groups.append((*spectra[j][:2],z,co))
            yield groups,gains,[]
            return
        for item in options[order[pos]]:
            T = np.vstack((M,item[0]))
            if svd(T,compute_uv=False)[-1]<5e-6:
                yield from search(pos+1,chosen+[item],T)
    yield from search(0,[],np.zeros((0,num)))


def clock_solutions(c):
    clocks = c['clocks']
    L = math.lcm(*(p['stride'] for p in clocks))
    def initializers():
        yield clock_spectra(clocks,L,1e-11)
        yield from joint_spectra(clocks,L)
        for tol in (5e-13,2e-10,5e-9):
            yield clock_spectra(clocks,L,tol)
    for spectra in initializers():
        if not spectra:
            continue
        # A completely silent meter contributes zero equations on
        # every alias bin. Its gain has no effect on the prediction.
        meters = [dict(p,gain=1.) if p['gain'] is None and not any(
            np.any(bins[i]) for _,_,bins in spectra) else p for i,p in enumerate(clocks)]
        options = [clock_options(meters,L,c['width'],lam,bins) for lam,degree,bins in spectra]
        if all(options):
            yield from combine_clocks(meters,spectra,options)
