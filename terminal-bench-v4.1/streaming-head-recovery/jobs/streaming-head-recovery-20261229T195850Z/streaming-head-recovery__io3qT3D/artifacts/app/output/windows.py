"""Polyphase window captures: spectral candidates, meter pencils and FIR."""
from itertools import combinations,product
from math import comb
import numpy as np
import scipy.linalg as la
from numpy.polynomial import polynomial as poly
from algebra import kernel
from polish import polish
from polyphase import kind,roots_period,moments,supports


def multipliers(data,W,L):
    # Every port annihilates one common window combination. A degree-d
    # polynomial times lambda^n requires multiplicity d+1 in that filter.
    q = kernel(data,1).ravel()@W
    q /= la.norm(q)
    lo,hi = .992**L,.9995**L
    roots = poly.polyroots(q)
    candidates = []
    used = np.zeros(len(roots),bool)
    for j,z in enumerate(roots):
        if used[j] or z.imag<-.004 or abs(z)<lo-.004 or abs(z)>hi+.004:
            continue
        match = abs(roots-z)<.0048
        used |= match
        d = int(match.sum())
        if d>3:
            continue
        a = np.mean(roots[match])
        # Refine a multiple root using its last vanishing derivative.
        u = poly.polyder(q,d-1)
        v = poly.polyder(u)
        for _ in range(4):
            a -= poly.polyval(a,u)/poly.polyval(a,v)
        if abs(a.imag)<1e-6:
            a = complex(a.real)
        if lo<=abs(a)<=hi and a.imag>=0:
            candidates.append((a,d))
    return candidates


def interpretations(candidates,R,width,L,compact):
    for k in range(1,min(len(candidates),4)+1):
        for seq in combinations(candidates,k):
            groups = [(a,d) for a,d in seq]+[(a.conjugate(),d) for a,d in seq if a.imag]
            if (sum(d for _,d in groups)!=R or len(groups)>4 or
                (compact and len(groups)!=2) or (len(groups)>k and L>12)):
                continue
            if any(abs(a-b)<.03999 for (a,_),(b,_) in combinations(groups,2)):
                continue
            if any(not len(supports(L,width,kind(l))) for l,d in seq):
                continue
            yield seq,groups


class Group:
    def __init__(self,c,lam,d,readings):
        self.lam,self.d = lam,d
        self.w = c['width']
        self.real = not lam.imag
        self.L = c['period']
        self.z = roots_period(lam,self.L)
        self.sub = supports(self.L,self.w,kind(lam))
        self.meter = np.array([h['meter'] for h in c['ports']])
        self.g = len(c['gains'])
        self.known = next(i for i,v in enumerate(c['gains']) if v is not None)
        self.unknown = np.delete(np.arange(self.g),self.known)
        self.fixed = 1/c['gains'][self.known]
        self.A,self.B = (np.stack([moments(port,self.z,key) for port in c['ports']],axis=1)
                         for key in ['aperture','echo'])
        self.data = readings
        self.Y = np.eye(self.g)[self.meter]*readings[:,-1,None]
        self.bound = 1.5*abs(lam)+1e-4

    def complete(self,sub,v0,h):
        # Descend the polynomial orders. At each step only the next
        # coefficient vector and one new moment of the echo FIR enter.
        d,w = self.d,self.w
        A,B = self.A[:,:,sub],self.B[:,:,sub]
        D = A[0]+v0*B[0]
        y = self.data*h[self.meter,None]
        x = np.zeros((w,3),complex)
        v = np.zeros(d,complex)
        v[0] = v0
        x[:,d-1] = np.linalg.lstsq(D,y[:,-1],rcond=1e-10)[0]
        error = la.norm(D@x[:,d-1]-y[:,-1])
        for k in range(d-2,-1,-1):
            b = y[:,k].copy()
            for j in range(k+1,d):
                a = j-k
                M = A[a]+sum(comb(a,t)*v[t]*B[a-t] for t in range(a+1))
                b -= comb(j,k)*(M@x[:,j])
            E = np.column_stack((D,comb(d-1,k)*(B[0]@x[:,d-1])))
            u = np.linalg.lstsq(E,b,rcond=1e-10)[0]
            error += la.norm(E@u-b)
            x[:,k],v[d-1-k] = u[:-1],u[-1]
        magnitude = np.max(abs(x),axis=1)
        error /= 1+la.norm(y)
        error += max(0.,magnitude.max()-1.0000001,.0099999-magnitude.min())
        if self.real:
            error += la.norm(v.imag)
        error += max(0.,abs(h).max()-2.5000001,.4999999-abs(h).min())
        if not error<1e-3:
            return
        Y = self.Y*h
        U = Y[:,self.unknown]
        bx = B[0]@x[:,d-1]
        J = np.column_stack((D,U))
        checks = [J,np.column_stack((D,bx))]
        if len(D)>=w+self.g:
            checks.extend([np.column_stack((A[0]+2*B[0],Y)),np.column_stack((J,bx))])
        if any(la.svdvals(M)[-1]<5e-7 for M in checks):
            return
        tangent = np.linalg.lstsq(J,bx,rcond=None)[0][w:]
        return error, h.real, v, (self.lam,self.z[sub],x), tangent

    def standard(self):
        # Eliminate all gains by projecting away the meter columns.
        # The projected D(2) is injective. 1/(2-v) is an eigenvalue of
        # its left inverse applied to the projected B.
        N = kernel(self.Y.conj().T).conj().T
        F = (N@(self.A[0]+2*self.B[0])).T[self.sub].transpose(0,2,1)
        G = (N@self.B[0]).T[self.sub].transpose(0,2,1)
        M = np.linalg.pinv(F,rcond=1e-11)@G
        ev = np.linalg.eigvals(M)
        with np.errstate(divide='ignore',invalid='ignore'):
            roots = 2-1/ev
        ok = abs(roots)<self.bound
        if self.real:
            ok &= abs(roots.imag)<1e-5
        ix,j = np.where(ok)
        if not len(ix):
            return []
        v = roots[ix,j]
        chosen = self.sub[ix]
        D = self.A[0].T[chosen]+v[:,None,None]*self.B[0].T[chosen]
        U = -self.Y[:,self.unknown].T
        J = np.concatenate((D,np.broadcast_to(U,(len(v),*U.shape))),axis=1).transpose(0,2,1)
        y = self.Y[:,self.known]*self.fixed
        H = np.linalg.pinv(J,rcond=1e-11)@y
        h = H[:,self.w:]
        valid = ((np.linalg.norm((J@H[:,:,None])[:,:,0]-y,axis=1)<2e-5*(1+la.norm(y)))&
                 (abs(h.imag).max(axis=1)<2e-5)&(abs(h).max(axis=1)<2.5001)&
                 (abs(h).min(axis=1)>.4999)&(abs(H[:,:self.w]).max(axis=1)<1.0001))
        out = []
        for k in np.where(valid)[0]:
            sub = chosen[k]
            # Newton correction also handles poorly conditioned pencils.
            A,B = self.A[0][:,sub],self.B[0][:,sub]
            x,t = H[k].copy(),v[k]
            for _ in range(3):
                J0 = np.column_stack((A+t*B,U.T))
                P = np.column_stack((J0,B@x[:self.w]))
                dx = np.linalg.lstsq(P,y-J0@x,rcond=1e-12)[0]
                x += dx[:-1]
                t += dx[-1]
                if la.norm(dx)<2e-13:
                    break
            gain = np.full(self.g,self.fixed)
            gain[self.unknown]=x[self.w:].real
            ans = self.complete(sub,t,gain)
            if ans is not None:
                out.append(ans)
        return out


def curve(A,B,Y):
    # Compact fixture. The polynomial kernel of Y^perp D(v)
    # parameterizes the two unknown gains as a rational plane curve.
    w = A.shape[1]
    Q = kernel(Y.conj().T).conj().T
    E = np.kron(np.eye(w+1,w),Q@A)+np.kron(np.eye(w+1,w,-1),Q@B)
    h = kernel(E,1).reshape(w,w)
    X = np.zeros((w+1,w+2),complex)
    X[:-1] += h@A.T
    X[1:] += h@B.T
    return np.linalg.lstsq(Y,X.T,rcond=None)[0]


def implicit(A,B,Y):
    # Rows ell(v) of degree <= w-1 with ell(v)D(v)=0. Evaluating
    # ell(v)Y on a gain vector gives w polynomials sharing a root;
    # their coefficient matrix must be singular.
    w = A.shape[1]
    E = np.kron(np.eye(w+1,w),A.T)+np.kron(np.eye(w+1,w,-1),B.T)
    T = kernel(E,w).T.reshape(w,w,w+2)
    return T@Y


def intersect(C,F):
    # The implicit matrix evaluated along the other curve is a matrix
    # polynomial in one variable. A companion pencil yields all roots.
    P = F@C
    w = len(P)
    M = np.eye(w*w,k=w,dtype=complex)
    N = np.eye(w*w,dtype=complex)
    M[-w:] = -P[:,:,:w].transpose(0,2,1).reshape(w,-1)
    N[-w:,-w:] = P[:,:,w]
    vals,vec = la.eig(M,N,check_finite=False)
    Y = vec[:w]
    v = np.sum(Y[1:]*Y[:-1].conj(),axis=0)/np.maximum(1e-100,np.sum(abs(Y[:-1])**2,axis=0))
    return vals,v


def compact(groups):
    a = groups[0]
    conjugate = len(groups)==1
    b = a if conjugate else groups[1]
    w = a.w
    one = [curve(a.A[0][:,sub],a.B[0][:,sub],a.Y) for sub in a.sub]
    two = [implicit(b.A[0][:,sub],b.B[0][:,sub],b.Y) for sub in b.sub]
    other = [x.conj() for x in one] if conjugate else [
        curve(b.A[0][:,sub],b.B[0][:,sub],b.Y) for sub in b.sub]
    if conjugate:
        two = [x.conj() for x in two]
    exps = np.arange(w+1)
    for i,C in enumerate(one):
        for j in ([i] if conjugate else range(len(two))):
            roots,second = intersect(C,two[j])
            ok = (abs(roots)<a.bound)&(abs(second)<b.bound)
            if conjugate:
                ok &= (abs(roots.conj()-second)<2e-4)
            else:
                ok &= (abs(roots.imag)+abs(second.imag)<1e-4)
            if not np.any(ok):
                continue
            u,v = roots[ok],second[ok]
            Y = C@u[None,:]**exps[:,None]
            with np.errstate(divide='ignore',invalid='ignore'):
                H = Y*a.fixed/Y[a.known]
            ok = ((abs(H.imag).max(axis=0)<1e-3)&(abs(H).max(axis=0)<2.501)&
                  (abs(H).min(axis=0)>.499))
            for k in np.flatnonzero(ok):
                x,y = u[k],v[k]
                # Correct the intersection in affine gain coordinates.
                def at(M,z):
                    r = M@z**exps
                    s = M[:,1:]@(exps[1:]*z**exps[:-1])
                    h = r/r[a.known]
                    return h*a.fixed,(s-h*s[a.known])*a.fixed/r[a.known]
                for _ in range(6):
                    h1,d1 = at(C,x)
                    h2,d2 = at(other[j],y)
                    step = np.linalg.lstsq(np.column_stack((d1,-d2)),h2-h1,rcond=1e-12)[0]
                    x += step[0]
                    y += step[1]
                    if la.norm(step)<1e-13:
                        break
                h = at(C,x)[0]
                if (max(abs(h.imag))>1e-6 or max(abs(h))>2.50001 or
                    min(abs(h))<.49999 or abs(x)>a.bound or abs(y)>b.bound):
                    continue
                first = a.complete(a.sub[i],x,h.real)
                if first is None:
                    continue
                if conjugate:
                    yield [first]
                else:
                    last = b.complete(b.sub[j],y,h.real)
                    if last is not None:
                        yield [first,last]


def standard(groups):
    out = []
    for group in groups:
        out.append(group.standard())
        if not out[-1]:
            return
    for tpl in product(*out):
        if all(la.norm(q[1]-tpl[0][1])<.0001 for q in tpl):
            yield tpl


def window_solve(cal):
    L,w,K = cal['period'],cal['width'],cal['taps']
    data = np.array([p['samples'] for p in cal['ports']])
    W = np.asarray(cal['windows'])
    R = W.shape[0]-1
    N = W.shape[1]
    small = len(data)==w+2 and len(cal['gains'])==3
    candidates = multipliers(data,W,L)
    t = np.arange(N)
    r = np.arange(1,K+1)
    best = np.inf
    ans = None
    for seq,all_groups in interpretations(candidates,R,w,L,small):
        V = np.column_stack([W@(lam**t*(t*L/256)**i)
                             for lam,d in all_groups for i in range(d)])
        readings = np.linalg.lstsq(V,data.T,rcond=1e-12)[0].T
        groups = []
        start = 0
        T = []
        for lam,d in seq:
            groups.append(Group(cal,lam,d,readings[:,start:start+d]))
            start += d
            T.extend([lam**r*(r*L/256)**k for k in range(d)])
        T = np.array(T)
        real_sys = np.vstack((T.real,T.imag))
        for tpl in (compact(groups) if small else standard(groups)):
            # The echo moments on different multipliers must be samples
            # of one and the same short real filter.
            if small:
                u = tpl[0][4]
                v = tpl[1][4] if len(tpl)==2 else u.conj()
                if la.svdvals(np.stack((u,v)))[-1]<5e-7:
                    continue
            rhs = np.concatenate([x[2] for x in tpl])
            p = np.linalg.lstsq(real_sys,np.r_[rhs.real,rhs.imag],rcond=1e-12)[0]
            err = la.norm(T@p-rhs)+max(0.,la.norm(p,1)-1.5000001)
            err += sum(x[0]+la.norm(x[1]-tpl[0][1]) for x in tpl)
            if err<best:
                best = err
                ans = [x[3] for x in tpl]
                config = ([d for l,d in seq],tpl[0][1],p)
                if err<5e-10:
                    return polish(cal,ans,L,*config)
    if ans:
        return polish(cal,ans,L,*config)
