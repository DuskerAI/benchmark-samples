"""Recover switched state transitions and evaluate fresh streams."""
import time
import numpy as np
import scipy.linalg as la
from scipy.optimize import least_squares
from algebra import rng,kernel,normalize,basis
from shutters import contact,integrated,words


def overlap(B,n):
    # Compare a burst followed by one symbol to a symbol followed by
    # a burst. This is a *linear* condition on the one-clock matrices.
    w = B.shape[1]
    V = B.reshape(n,-1,w,w).transpose(0,2,1,3).reshape(n*w,-1)
    H = B.reshape(-1,n,w,w).transpose(0,2,1,3).reshape(-1,n*w)
    U = basis(V)
    if np.linalg.matrix_rank(B.reshape(-1,w))==w:
        X = np.kron(U,np.eye(w))
    elif np.linalg.matrix_rank(B.transpose(0,2,1).reshape(-1,w))==w:
        X = np.kron(basis(H.T),np.eye(w)).reshape(n,w,w,-1).transpose(0,2,1,3).reshape(n*w*w,-1)
    else:
        X = np.eye(n*w*w)
    m = len(B)//n
    for a in normalize(rng.normal(size=(min(m,12),m))):
        left = np.einsum('m,imab->iab',a,B.reshape(n,m,w,w))
        right = np.einsum('m,mjab->jab',a,B.reshape(m,n,w,w))
        F = X.T.reshape(-1,n,w,w)
        E = F[:,:,None]@right-left[:,None]@F[:,None]
        E = E.reshape(len(F),-1).T
        if np.linalg.norm(E)<1e-11*np.linalg.norm(left):
            break
        K = kernel(E,tol=2e-10)
        X = X@K
        if X.shape[1]<=1 or K.shape[0]==K.shape[1]:
            break
    return X.T.reshape(-1,n,w,w)


def simple_spectrum(B,V,n,s,tests):
    # With a simple spectrum on a token mixture, enumerate the admissible
    # real roots in its eigenbasis. There are at most 2^16 of them.
    d,_,w,_ = V.shape
    if d>w:
        return
    c = normalize(rng.normal(size=n))
    a = c
    for _ in range(1,s):
        a = np.kron(a,c)
    T = np.einsum('i,ijk->jk',a,B)
    y,U = np.linalg.eig(T)
    if (np.min(abs(y))<np.max(abs(y))*1e-9 or
        np.min(abs(y[:,None]-y+np.eye(w)))<np.max(abs(y))*1e-7):
        return
    Ui = np.linalg.inv(U)
    F = Ui@np.einsum('j,ijab->iab',c,V)@U
    Z = np.diagonal(F,axis1=1,axis2=2).T
    values = []
    rows = []
    for i,t in enumerate(y):
        if t.imag>0:
            roots=t**(1/s)*np.exp((2j*np.pi/s)*np.arange(s))
            rows.extend((Z[i].real,Z[i].imag))
            values.append(np.stack((roots.real,roots.imag),axis=1))
        if t.imag==0:
            if s%2==0 and t.real<0:
                return
            root = np.sign(t.real)*abs(t.real)**(1/s)
            rows.append(Z[i].real)
            values.append(np.array([[root],[-root]]) if s%2==0 else np.array([[root]]))
    W = np.array(rows)
    if np.linalg.matrix_rank(W)<d:
        return
    Y = np.zeros((1,0))
    for a in values:
        Y = np.column_stack((np.repeat(Y,len(a),axis=0),np.tile(a,(len(Y),1))))
    X = Y@np.linalg.pinv(W).T
    X = X[np.linalg.norm(X@W.T-Y,axis=1)<1e-6*np.linalg.norm(Y,axis=1)]
    lev,z,P,Q,b,H = tests
    if len(lev):
        X = X[np.max(abs(X@lev.T-z),axis=1)<1e-5*(1+la.norm(z))]
    if len(P):
        X = X[np.max(abs((X@P.T)*(X@Q.T)-b),axis=1)<1e-5*(1+la.norm(b))]
    for row in H:
        if not len(X):
            return
        X = X[X@row>-1e-10]
    for x in X:
        A = (x@V.reshape(d,-1)).reshape(n,w,w)
        if la.norm(words(A,s)-B)<1e-6*la.norm(B):
            return x


class Constraints:
    def __init__(self,B,V,s,tests):
        d,n,w,_ = V.shape
        self.n,self.w,self.d,self.s = n,w,d,s
        self.V = V
        self.B = B
        # Contract bursts multilinearly at independent word positions.
        # Use more scalar contractions than free parameters. Verify
        # candidates on the complete array afterwards.
        m = 3*d+15
        k = normalize(rng.normal(size=(s,m,n)))
        y = normalize(rng.normal(size=(m,w)))
        z = normalize(rng.normal(size=(m,w)))
        F = np.einsum('tmn,dnij->tmijd',k,V,optimize=True)
        a = k[0]
        for j in range(1,s):
            a = (a[:,:,None]*k[j,:,None,:]).reshape(m,-1)
        t = np.einsum('mi,mij,mj->m',y,(a@B.reshape(len(B),-1)).reshape(m,w,w),z)
        rms = max(la.norm(t)/np.sqrt(m),1e-8)
        if la.norm(B)<1e-13:
            rms = .1
        self.target = t
        self.scale = rms
        self.C = np.einsum('mi,mijd->mjd',y,F[0])
        self.D = np.einsum('mj,mijd->mid',z,F[-1])
        self.F = F[1:-1]
        self.m = m
        self.poly = (s==2 or d<=34)
        if self.poly:
            if s==2:
                Q = self.C.transpose(0,2,1)@self.D
                self.A = (Q+Q.transpose(0,2,1))*.5
            if s>=3:
                A = self.C.transpose(0,2,1)[:,None]@F[1].transpose(0,2,1,3)
                self.A = ((A+A.transpose(0,1,3,2))*.5).reshape(m*w,d*d)
            if s==4:
                A = self.D.transpose(0,2,1)[:,None]@F[2]
                self.G = ((A+A.transpose(0,1,3,2))*.5).reshape(m*w,d*d)
        l,a,P,Q,b,H = tests
        self.levels,self.signs = l,H
        self.P,self.Q,self.b = P,Q,b
        self.a = a
        self.hinge = 2.
        self.cache = None

    def bursts(self,x):
        d,m,w,s = self.d,self.m,self.w,self.s
        if not self.poly:
            f = self.C@x
            g = self.D@x
            T = self.F@x
            fs = [f]
            for A in T:
                fs.append(np.einsum('ma,mab->mb',fs[-1],A))
            J = np.einsum('ma,mad->md',fs[-1],self.D)
            value = np.sum(fs[-1]*g,axis=1)
            for j in reversed(range(s-2)):
                J += np.einsum('ma,mabd,mb->md',fs[j],self.F[j],g)
                g = np.einsum('mab,mb->ma',T[j],g)
            J += np.einsum('ma,mad->md',g,self.C)
            return value,J
        if s==2:
            A = self.A@x
            return A@x,A*2.
        S = np.outer(x,x).ravel()
        f = (self.A@S).reshape(m,w)
        if s==4:
            g = (self.G@S).reshape(m,w)
            I = (self.G.reshape(m,w,-1).transpose(0,2,1)@f[:,:,None]).reshape(m,d,d)
            J = (I@x)*2.
        else:
            g = self.D@x
            J = (self.D.transpose(0,2,1)@f[:,:,None]).reshape(m,d)
        I = (self.A.reshape(m,w,-1).transpose(0,2,1)@g[:,:,None]).reshape(m,d,d)
        return np.sum(f*g,axis=1),J+2*(I@x)

    def evaluate(self,x):
        if self.cache is None or not np.array_equal(x,self.cache):
            self.cache = x.copy()
            f,J = self.bursts(x)
            p,q = self.P@x,self.Q@x
            h = self.signs@x
            a = self.hinge
            self.err = np.concatenate(((f-self.target)/self.scale,
                         3*(p*q-self.b),5*(self.levels@x-self.a),a*np.minimum(0,h)))
            self.jacobian = np.vstack((J/self.scale,
                         3*(p[:,None]*self.Q+q[:,None]*self.P),5*self.levels,
                         a*(h<0)[:,None]*self.signs))
        return self.err

    def jac(self,x):
        self.evaluate(x)
        return self.jacobian

    def solve(self,t0):
        V = self.V
        d = self.d
        H = self.signs
        l,a = self.levels,self.a
        center = np.linalg.lstsq(l,a,rcond=1e-11)[0] if len(l) else np.zeros(d)
        free = kernel(l)
        if not free.shape[1]:
            return center
        x = simple_spectrum(self.B,V,self.n,self.s,(l,a,self.P,self.Q,self.b,H))
        if x is not None:
            return least_squares(self.evaluate,x,jac=self.jac,method='lm',
                                 ftol=1e-14,xtol=1e-14,gtol=1e-14,max_nfev=12).x
        base = None
        if len(H):
            base = center+free@np.linalg.lstsq(H@free,0.8-H@center,rcond=1e-9)[0]
            for _ in range(8):
                y = H@base
                sel = y<.08
                if not np.any(sel):
                    break
                T = H[sel]@free
                delta = np.linalg.lstsq(np.vstack((T,.3*np.eye(free.shape[1]))),
                          np.r_[.15-y[sel],np.zeros(free.shape[1])],rcond=None)[0]
                base += free@delta
        best = np.inf
        good = None
        for trial in range(4500):
            if trial%3==2 and good is not None:
                x = good+free@rng.normal(size=free.shape[1])*rng.uniform(.15,1.8)
            elif base is not None and trial%4!=3:
                x = base+free@rng.normal(size=free.shape[1])*(0 if trial==0 else rng.uniform(.15,1.4))
            else:
                x = center+free@rng.normal(size=free.shape[1])*rng.uniform(.4,1.7)
            self.hinge = (8.,3.,15.,1.,5.,.3)[trial%6]
            self.cache = None
            res = least_squares(self.evaluate,x,jac=self.jac,method='lm',
                       max_nfev=120,ftol=2e-11,xtol=2e-12,gtol=1e-11)
            score = la.norm(res.fun)
            if score<best:
                good,best=res.x,score
            if score < 1e-7:
                A = np.einsum('a,anij->nij',res.x,V)
                if (la.norm(words(A,self.s)-self.B)<2e-8*(1+la.norm(self.B)) and
                        np.all(H@res.x>0)):
                    return res.x
            if trial>10 and time.monotonic()-t0>45:
                break
        return good


def refine(x,problem):
    # Refit in the overlap space using every recorded product.
    V = problem.V
    n,w,s = problem.n,problem.w,problem.s
    P,Q,b = problem.P,problem.Q,problem.b
    L,a = problem.levels,problem.a
    B = problem.B
    scale = max(1e-7,la.norm(B)/np.sqrt(x.size))
    for _ in range(3):
        A = np.einsum('a,anij->nij',x,V)
        R = A
        J = V
        for j in range(1,s):
            J = (J[:,:,None]@A+R[None,:,None]@V[:,None]).reshape(len(x),-1,w,w)
            R = (R[:,None]@A).reshape(-1,w,w)
        p,q = P@x,Q@x
        res = np.concatenate(((B-R).ravel()/scale,b-p*q,a-L@x))
        if la.norm(res)<2e-14:
            break
        D = np.vstack((J.reshape(len(x),-1).T/scale,p[:,None]*Q+q[:,None]*P,L))
        dx = la.lstsq(D,res,cond=1e-12,lapack_driver='gelsy')[0]
        x = x+dx
        if la.norm(dx)<1e-13:
            break
    return np.einsum('a,anij->nij',x,V)


def direct(c,L,R,pol):
    start = time.monotonic()
    s,n,w = c['stride'],c['alphabet'],c['width']
    B = np.linalg.pinv(L)@np.asarray(c['bursts'])@np.linalg.pinv(R)
    V = overlap(B,n)
    d = len(V)
    # Normalize so typical coordinates are order one.
    amp = (la.norm(B)/np.sqrt(w*len(B)))**(1/s)
    V *= (amp if amp>1e-6 else 1.)*np.sqrt(w*n/d)
    def tap(h):
        # A tap can vanish on the entire overlap space. Normalizing
        # such a functional would turn SVD roundoff into a constraint.
        M = V[:,h['word'][0]]
        u,y = h['launch']@L,R@h['pickup']
        v = u@M@y
        if la.norm(v)<=1e-10*la.norm(M)*la.norm(u)*la.norm(y):
            return None
        return v
    levels,targets,first,second,meas = [],[],[],[],[]
    for h,z in c['levels']:
        v = tap(h)
        if v is None:
            continue
        wt = la.norm(v)
        levels.append(v/wt)
        targets.append(z/wt)
    for h,g,z in c['pairs']:
        u,v = tap(h),tap(g)
        if u is None or v is None:
            continue
        a,b = la.norm(u),la.norm(v)
        first.append(u/a)
        second.append(v/b)
        meas.append(z/(a*b))
    signs = [normalize((x@V[:,i]@y)*a) for i,x,y,a in pol]
    def mat(X):
        return np.array(X).reshape(-1,d)
    tests = (mat(levels),np.array(targets),mat(first),mat(second),np.array(meas),mat(signs))
    problem = Constraints(B,V,s,tests)
    x = problem.solve(start)
    return refine(x,problem)


def solve(c,probes):
    w = c['width']
    U,s,V = la.svd(np.array(c['idle']),full_matrices=False)
    L = U[:,:w]*np.sqrt(s[:w])
    R = np.sqrt(s[:w,None])*V[:w]
    pol = [(h['word'][0],h['launch']@L,R@h['pickup'],a) for h,a in c['polarity']]
    if 'mode' not in c:
        A = direct(c,L,R,pol)
    elif c['mode']=='contact':
        A = contact(c,L,R,pol)
    else:
        A = integrated(c,L,R,pol)
    ans = []
    n,s = c['alphabet'],c['stride']
    if 'mode' not in c:
        B = np.linalg.pinv(L)@np.asarray(c['bursts'])@np.linalg.pinv(R)
    for h in probes:
        x = h['launch']@L
        word = h['word']
        t = 0
        if 'mode' not in c:
            # For complete strides use the measured products directly.
            while t+s<=len(word):
                idx = 0
                for i in word[t:t+s]:
                    idx = idx*n+i
                x = x@B[idx]
                t += s
        for i in word[t:]:
            x = x@A[i]
        ans.append(x@(R@h['pickup']))
    return ans
