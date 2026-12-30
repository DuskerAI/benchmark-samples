"""Switched realization for directly recorded bursts."""
import math
import time
import numpy as np
import scipy.linalg as la
from scipy.optimize import least_squares
from algebra import norm, solve, kernel, unit


def linear_space(b, n):
    """Null space of the overlap equations X_i B_vj = B_iv X_j.

    Accumulate their Gram matrix analytically, then refine the null
    vectors with the unexpanded equations to avoid cancellation.
    """
    _,d,_ = b.shape
    dim = n*d*d
    if not np.any(b):
        return np.eye(dim).reshape(dim,n,d,d)
    left = b.reshape(n,-1,d,d)
    right = b.reshape(-1,n,d,d)
    cross = np.einsum('ivac,vjbe->iabjce',left,right,optimize=True).reshape(dim,dim)
    g1 = np.einsum('ijk,ilk->jl',b,b)
    g2 = np.einsum('ijk,ijl->kl',b,b)
    gram = np.kron(np.eye(n),np.kron(np.eye(d),g1)+np.kron(g2,np.eye(d)))-cross-cross.T
    ev,vec = la.eigh(gram,driver='evd')
    size = np.count_nonzero(ev < 1.e-10*ev[-1])
    size = max(size,1)
    basis = vec[:,:size].T.copy()
    if size==dim:
        return basis.reshape(-1,n,d,d)
    inv = (vec[:,size:]/ev[size:]) @ vec[:,size:].T
    def overlap(z):
        x = z.reshape(-1,n,d,d)
        return (x[:,:,None,None]@right - left[:,:,None]@x[:,None,None])
    def adjoint(y):
        v1 = (y@right.swapaxes(-1,-2)).sum(axis=(2,3))
        v2 = (left.swapaxes(-1,-2)[:,:,None]@y).sum(axis=(1,2))
        return (v1-v2).reshape(len(y),dim)
    chunk = max(1,3000000//(n*b.size))
    for j in range(0,size,chunk):
        batch = basis[j:j+chunk]
        batch -= adjoint(overlap(batch)) @ inv
    if size>1 and ev[size-1]>1.e-13*ev[-1]:
        small = np.concatenate([overlap(basis[j:j+chunk]).reshape(-1,n*b.size)
                                for j in range(0,size,chunk)])
        basis = kernel(small.T,tol=2.e-8).T @ basis
    return basis.reshape(-1,n,d,d)


class Measurements:
    """All side measurements in coordinates of the overlap space."""
    def __init__(self, cal, l, r, space):
        self.space = space
        m = len(space)
        def tap(t):
            left,right = t['launch']@l,r@t['pickup']
            val = left @ space[:,t['word'][0]] @ right
            if norm(val)<1.e-12*norm(left)*norm(right):
                val = np.zeros(m)
            return val
        def mat(rows):
            return np.array(rows).reshape(-1,m)
        self.pol = unit(mat([sign*tap(t) for t,sign in cal['polarity']]),1)
        self.lin = mat([tap(t) for t,y in cal['levels']])
        self.lev = np.array([y for t,y in cal['levels']])
        use = norm(self.lin,1)>0
        self.lin,self.lev = self.lin[use],self.lev[use]
        scale = norm(self.lin,1)
        self.lin /= scale[:,None]
        self.lev = self.lev/scale
        a = mat([tap(t) for t,u,y in cal['pairs']])
        b = mat([tap(u) for t,u,y in cal['pairs']])
        y = np.array([y for t,u,y in cal['pairs']])
        use = (norm(a,1)>0)&(norm(b,1)>0)
        a,b,y = a[use],b[use],y[use]
        self.a,self.b = unit(a,1),unit(b,1)
        self.pair = y/np.maximum(norm(a,1)*norm(b,1),1.e-30)
        self.base = solve(self.lin,self.lev) if len(self.lev) else np.zeros(m)
        self.free = la.null_space(self.lin,rcond=1.e-10) if len(self.lev) else np.eye(m)

    def select(self, candidates):
        for a,b,w in ((self.lin,None,self.lev),(self.a,self.b,self.pair)):
            if len(w):
                values = candidates @ a.T
                if b is not None:
                    values *= candidates @ b.T
                candidates = candidates[(abs(values-w)<1.e-6*(1+abs(w))).all(axis=1)]
        if len(self.pol):
            candidates = candidates[np.all(candidates@self.pol.T>0,axis=1)]
        return candidates

    def tokens(self, x):
        return np.einsum('r,rnij->nij',x,self.space)


class PowerMap:
    """Small set of linear combinations of the burst equations.

    Each word position has independent mixing coefficients. Multilinearity
    allows the mixed burst to be evaluated with just s matrix factors.
    """
    def __init__(self, space, b, s, rng):
        m,n,d,_ = space.shape
        count = max(3, min(10, math.ceil(3*m/(d*d))))
        weights = unit(rng.normal(size=(count,s,n)),2)
        self.v = np.einsum('bsn,mnij->sbijm', weights,space,optimize=True)
        self.v = np.ascontiguousarray(self.v)
        self.weights = [v.reshape(-1,m) for v in self.v]
        cw = weights[:,0]
        for j in range(1,s):
            cw = (cw[:,:,None]*weights[:,j,None,:]).reshape(count,-1)
        self.obs = cw@b.reshape(len(b),-1)
        self.obs = self.obs.ravel()
        self.m,self.d,self.s,self.count = m,d,s,count

    def evaluate(self,x):
        z = self.weights[0]@x
        z = z.reshape(-1,self.d,self.d)
        for v in self.weights[1:]:
            z = z @ (v@x).reshape(-1,self.d,self.d)
        return z.ravel()

    def gradient(self,x):
        z = [(v@x).reshape(-1,self.d,self.d) for v in self.weights]
        pref = [np.eye(self.d)]
        for part in z:
            pref.append(pref[-1]@part)
        deriv = np.zeros_like(self.v[0])
        post = np.eye(self.d)
        for i in reversed(range(self.s)):
            term = self.v[i].transpose(0,3,1,2)
            if i:
                term = pref[i][:,None]@term
            if i!=self.s-1:
                term = term@post[:,None]
            deriv += term.transpose(0,2,3,1)
            post = z[i]@post
        return pref[-1].ravel(),deriv.reshape(-1,self.m)


def simple_powers(power, side, rng):
    """Separate independent power choices by a differential pencil.

    If the channels are simple, the vector polynomial is a sum of
    independent pure powers. Its differentials have the same factors.
    """
    m,s = power.m,power.s
    _,j0 = power.gradient(rng.normal(size=m))
    _,j1 = power.gradient(rng.normal(size=m))
    if np.linalg.matrix_rank(j0,tol=norm(j0)*1.e-10)<m:
        return None
    ev,u = la.eig(solve(j0,j1))
    coeff = np.column_stack([power.evaluate(x) for x in u.T])
    scales = solve(coeff,power.obs)
    if norm(coeff@scales-power.obs)>1.e-7*norm(power.obs):
        return None
    y = rng.normal(size=m)
    actual = power.evaluate(u@y)
    if norm(actual-coeff@(y**s))>1.e-6*norm(actual):
        return None
    branches = []
    for i,z in enumerate(ev):
        if abs(z.imag)<1.e-9:
            c = scales[i].real
            if c<0 and s%2==0:
                return None
            x = u[:,i].real*np.sign(c)*abs(c)**(1/s)
            branches.append([x,-x] if s%2==0 else [x])
        elif z.imag>0:
            phase = (np.angle(scales[i])+2*np.pi*np.arange(s))/s
            x = u[:,i] * abs(scales[i])**(1/s)
            branches.append(2*(x*np.exp(1j*phase[:,None])).real)
    if math.prod(map(len,branches))>2**21:
        return None
    candidates = np.zeros((1,m))
    for t in branches:
        candidates = (candidates[:,None]+t).reshape(-1,m)
    ok = side.select(candidates)
    return ok[0] if len(ok) else None


class Objective:
    """Scaled low-dimensional equations with optional polarity inequalities."""
    def __init__(self, power, side, rng):
        self.power,self.side = power,side
        m = power.m
        self.m = m
        self.free,self.base = side.free,side.base
        # Compress dependent burst coordinates and equilibrate them
        # by their response to trial directions in the overlap space.
        samples = rng.normal(size=(max(3*m,36),m))
        f = np.stack([power.evaluate(x) for x in samples])
        if not np.any(power.obs):
            taps = np.r_[abs(side.lev),np.sqrt(abs(side.pair))]
            self.scale = np.median(taps[taps>0]) if np.any(taps) else 1.
        else:
            self.scale = (norm(power.obs)/np.median(norm(f,1)))**(1/power.s)
        f *= self.scale**power.s
        u,ss,v = la.svd(f,full_matrices=False)
        keep = ss>ss[0]*1.e-10
        self.proj = v[keep]*np.sqrt(len(f))/ss[keep,None]
        self.target = self.proj@power.obs
        if power.s==2 and m<160:
            q = np.stack([self.proj@power.gradient(x)[1] for x in np.eye(m)],axis=-1)
            self.quad = (q+q.transpose(0,2,1))/2
        else:
            self.quad = None
        self.gain_b = self.gain_p = self.gain_sign = 1.
        self.saved = None

    def equations(self, y):
        if self.saved is not None and np.array_equal(y,self.saved):
            return self.outputs
        self.saved = y.copy()
        x = self.base + self.free @ y
        obs = self.side
        if self.quad is not None:
            grad = self.quad@x
            diff = .5*grad@x-self.target
        else:
            values,jac = self.power.gradient(x)
            grad = self.proj@jac
            diff = self.proj@values-self.target
        a,b = obs.a@x,obs.b@x
        val = (a*b-obs.pair)
        der = a[:,None]*obs.b+b[:,None]*obs.a
        dots = obs.pol@x
        gain = self.gain_sign/self.scale
        pair_scale = self.gain_p/(self.scale**2+.4*abs(obs.pair))
        res = np.concatenate((self.gain_b*diff,pair_scale*val,gain*np.minimum(dots,0.)))
        jac = np.vstack((self.gain_b*grad,pair_scale[:,None]*der,
                         gain*(dots<0)[:,None]*obs.pol)) @ self.free
        self.outputs = res,jac
        return self.outputs

    def fit(self,y,gb=1.,gp=1.,gs=1.,limit=120):
        self.saved = None
        self.gain_b,self.gain_p,self.gain_sign = gb,gp,gs
        sol = least_squares(lambda t:self.equations(t)[0], y,jac=lambda t:self.equations(t)[1],
                            method='lm',ftol=1.e-12,xtol=1.e-13,gtol=1.e-13,max_nfev=limit)
        return sol.x, norm(sol.fun)


def cone_seed(pol, base, free, scale, rng, initial):
    """Interior starting value using just measured half spaces and levels."""
    if not len(pol):
        return initial
    mat = pol@free
    goal = scale-pol@base
    def residual(y):
        return np.r_[np.minimum(mat@y-goal,0),.4*(y-initial)]
    def jac(y):
        return np.vstack([mat*((mat@y<goal)[:,None]), .4*np.eye(len(y))])
    return least_squares(residual,initial,jac=jac,method='lm',max_nfev=20).x


def optimize(power, side, rng):
    obj = Objective(power,side,rng)
    m = side.free.shape[1]
    signs = len(side.pol)
    best = np.inf
    elites = []
    start = time.monotonic()
    for trial in range(2200):
        if trial and time.monotonic()-start > 45:
            break
        initial = rng.normal(size=m)*obj.scale
        if trial==0:
            initial *= 0.
        if trial%4 in (0,1) and signs:
            initial = cone_seed(side.pol,side.base,side.free,obj.scale,rng,initial)
        elif trial>=5 and trial%4==2:
            prior = elites[rng.integers(len(elites))][1]
            initial = prior+initial*rng.uniform(.12,1.1)
        if norm(initial)<1.e-12:
            initial = rng.normal(size=m)
        initial *= obj.scale*math.sqrt(m)/norm(initial)
        if trial%3:
            ratio = 10**rng.uniform(-1.4,1.)
            sign = 10**rng.uniform(-.5,.8)
            y,loss = obj.fit(initial,ratio,1,sign,limit=60)
        else:
            y = initial
        y,loss = obj.fit(y)
        x = side.base + side.free@y
        if loss < 1.e-8 and np.all(side.pol@x>0):
            return x
        if loss<best:
            best,answer = loss,x
        if all(norm(y-old)>1.e-4*obj.scale for _,old in elites):
            elites.append((loss,y))
            elites.sort(key=lambda a:a[0])
            elites = elites[:10]
    return answer


def direct(cal,l,r):
    n,s = cal['alphabet'],cal['stride']
    bursts = np.linalg.pinv(l)@np.asarray(cal['bursts'])@np.linalg.pinv(r)
    if np.max(abs(bursts))<1.e-13:
        bursts = np.zeros_like(bursts)
    space = linear_space(bursts,n)
    side = Measurements(cal,l,r,space)
    if side.free.shape[1]==0:
        return side.tokens(side.base)
    rng = np.random.default_rng(12527)
    power = PowerMap(space,bursts,s,rng)
    x = simple_powers(power,side,rng) if np.any(bursts) else None
    if x is None:
        x = optimize(power,side,rng)
    else:
        # Restore full precision after the eigenvector and branch choices.
        for _ in range(3):
            values,grad = power.gradient(x)
            a,b = side.a@x,side.b@x
            jac = np.vstack([grad,side.lin,side.a*b[:,None]+side.b*a[:,None]])
            res = np.r_[power.obs-values,side.lev-side.lin@x,side.pair-a*b]
            update = solve(jac,res)
            x += update
            if norm(update)<1.e-14*norm(x):
                break
    return side.tokens(x)
