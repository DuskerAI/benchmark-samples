"""Discrete search over the common spectral factors."""
import numpy as np
from math import cos, tan, sqrt, log, pi


class Block:
    """Lookup table for a small group of mixed-radix digits."""
    def __init__(self, branch, indices, z):
        self.indices = np.array(indices)
        self.radius = branch.radix[self.indices]
        self.strides = np.cumprod(np.r_[1,self.radius[:-1]])
        self.size = int(self.strides[-1]*self.radius[-1])
        self.digits = np.arange(self.size)[:,None]//self.strides % self.radius
        self.action = branch.action[:,indices[0]]
        x = branch.var_x[self.indices,None]
        change = (z-x)/(1-x.conj()*z)
        self.table = np.ones((self.size,len(z)),complex)
        for i,f in enumerate(change):
            self.table *= np.power(f,self.digits[:,i,None])


def energy_limit(D):
    # Sum of -log cos(theta/2) = -log a(0). As a function of
    # theta^2 the summand is convex, so concentrating as much energy
    # as possible in peak-sized ticks gives an upper bound.
    p = min(pi-1e-9,D.peak+2e-6)
    def group(size):
        cost = min(size*p*p,D.budget+5e-6)
        count = min(size,int(cost/(p*p)))
        return -count*log(cos(p/2))-log(cos(sqrt(max(0,cost-count*p*p))/2))
    k,r = divmod(D.n,D.window)
    if p>pi-1e-6:
        return np.inf, np.inf
    return k*group(D.window)+group(r), D.n*D.s*group(D.window)/D.window


def endpoint_bounds(branch, margin):
    """Necessary linear inequalities in the digits, prior to inversion."""
    D = branch.data
    we = -np.log(np.maximum(1e-80,abs(branch.x)))
    # Normalize each product of linear factors before evaluating its end
    # coefficients. For a factor 1-conj(x)z only the leading term gets
    # multiplied by |x|. For z-x it is the constant term instead.
    z = D.z
    amp = np.maximum(abs(1-branch.x.conj()[:,None]*z),1e-100)
    scales = (np.log(np.exp(2*(branch.counts@np.log(amp))).mean(2))-
                np.log(np.maximum(1.e-100,D.mass)))*0.5
    lo = scales+branch.inside@we
    hi = scales+(branch.counts-branch.inside)@we
    weights = -np.log(np.maximum(1e-80,abs(branch.var_x)))
    act = branch.action
    a = -(act == -1).astype(float)*weights
    b = (act == 1)*weights
    # log tan(theta/2) for the first and last rotations, and -log(a0).
    base = np.array([lo[:,0]-hi[:,1],lo[:,0]-lo[:,1],lo[:,0]])
    delta = np.array([a+b,a-b,a])
    e, total_e = energy_limit(D)
    peak = min(D.peak,sqrt(max(D.budget,0)))
    limit = log(tan((peak+margin)/2)) if peak+margin<pi else np.inf
    bound = np.array([limit,limit,e+margin*(D.n+1)])[:,None]-base
    mat = delta[:,D.active].reshape(3*int(D.active.sum()),branch.dim)
    rhs = bound[:,D.active].ravel()
    if D.active.all():
        mat = np.vstack((mat,a.sum(0)))
        rhs = np.r_[rhs,total_e+margin*D.s*D.n-lo[:,0].sum()]
    return mat,rhs,base,delta


class Engine:
    def __init__(self, branch, margin=1e-6):
        D = self.data = branch.data
        self.branch = branch
        self.margin = margin
        self.number = branch.number
        self.blocks = []
        self.order = list(np.flatnonzero(D.active))
        self.risk = np.zeros(D.s)
        self.ntried = 0
        self.nfiltered = 0
        self.mat,self.rhs,self.base,self.delta = endpoint_bounds(branch, margin)
        self.impossible = (np.minimum(self.mat,0)@(branch.radix-1) > self.rhs+1e-9).any()
        self.identical = {}
        # If two m profiles agree up to a phase and the longitudinal
        # profiles agree up to a sign, their interior angles coincide.
        a,b = branch.factors(D.z).transpose(1,0,2)
        m = 2*a.conj()*b
        for j in self.order.copy():
            for i in self.order:
                if i>=j:
                    break
                if np.any((branch.action[i]==0)!=(branch.action[j]==0)):
                    continue
                for sign in [1,-1]:
                    if abs(D.long[i]-sign*D.long[j]).max()>1e-10:
                        continue
                    rot = np.exp(1j*np.angle(np.vdot(m[i],m[j])))
                    if abs(m[j]-rot*m[i]).max()<1e-9:
                        self.identical[j] = (i,sign)
                        break
                if j in self.identical:
                    self.order.remove(j)
                    break
        if self.impossible:
            return
        # Same action on all shots within a block. Keep the lookup tables
        # small enough that a whole set of them fits comfortably in cache.
        z = np.exp(2j*np.pi*np.arange(D.n)/D.n)
        types = {}
        for i in np.argsort(abs(branch.var_x)):
            types.setdefault(tuple(branch.action[:,i]),[]).append(i)
        for indices in types.values():
            block = []
            size = 1
            for i in indices:
                if size*branch.radix[i]>2048:
                    self.blocks.append(Block(branch,block,z))
                    block = []
                    size = 1
                block.append(i)
                size *= branch.radix[i]
            if block:
                self.blocks.append(Block(branch,block,z))

        self.spectra = {}
        values = branch.factors(z)
        for j in self.order:
            for k,act in enumerate([-1,1]):
                tables = []
                for i,block in enumerate(self.blocks):
                    if block.action[j] == act:
                        table = block.table if act==1 else block.table.conj()
                        tables.append((i,table))
                # The sample-to-coefficient FFT can itself be cached if
                # a single index controls this whole polynomial.
                if not tables:
                    entry = np.fft.fft(values[j,k])[:,None]/D.n
                else:
                    i,first = tables[0]
                    first = first*values[j,k]/D.n
                    if len(tables)==1:
                        first = np.fft.fft(first)
                    tables[0] = (i,first)
                    entry = tables
                self.spectra[j,k] = entry

        self.checks = []
        for i,(row,limit) in enumerate(zip(self.mat,self.rhs)):
            if np.maximum(row,0)@(branch.radix-1) <= limit:
                continue
            pieces = []
            for l,block in enumerate(self.blocks):
                coeff = row[block.indices]
                if np.any(coeff):
                    pieces.append((l,block.digits@coeff))
            self.checks.append((pieces,limit+1e-10))

    def codes(self, ids):
        v = np.empty((len(self.blocks),len(ids)),np.int64)
        for i,block in enumerate(self.blocks):
            v[i] = ids % block.size
            ids = ids//block.size
        return v

    def encode(self,digits):
        return np.stack([digits[:,b.indices]@b.strides for b in self.blocks])

    def decode(self, codes):
        digits = np.empty((codes.shape[1],self.branch.dim),np.int64)
        for i,b in enumerate(self.blocks):
            digits[:,b.indices] = b.digits[codes[i]]
        return digits

    def filter(self,codes):
        if not self.checks or not codes.shape[1]:
            return codes
        ok = np.ones(codes.shape[1],bool)
        for pieces,limit in self.checks:
            value = 0.
            for i,t in pieces:
                value = value+t[codes[i]]
            ok &= value<=limit
            if not ok.any():
                return codes[:,:0]
        return codes[:,ok]

    def coeffs(self, j, k, codes):
        tables = self.spectra[j,k]
        if isinstance(tables, np.ndarray):
            return tables
        i,vals = tables[0]
        y = vals[codes[i]]
        if len(tables)>1:
            for i,t in tables[1:]:
                y *= t[codes[i]]
            y = np.fft.fft(y)
        return y.T.copy()

    def angles(self, j, codes):
        """Batched layer stripping. A common normalization cancels in b/a."""
        n = self.data.n
        a = self.coeffs(j,0,codes)
        b = self.coeffs(j,1,codes)
        if a.shape[1]==1 and b.shape[1]>1:
            a = np.broadcast_to(a,b.shape).copy()
        u = np.empty((n,codes.shape[1]),complex)
        for k in range(n-1,0,-1):
            v = b[0]/a[0]
            u[k] = v
            bp = b[1:]-v*a[1:]
            a = a[:k]
            if k==n-1 and a.shape[1]==1:
                a = a+v.conj()*b[:k]
            else:
                a += v.conj()*b[:k]
            b = bp
        u[0] = b[0]/a[0]
        return (2*np.arctan(abs(u)))**2

    def all_angles(self,codes):
        D = self.data
        t = np.zeros((D.s,D.n,codes.shape[1]))
        for j in self.order:
            t[j] = self.angles(j,codes)
        for j,(i,sign) in self.identical.items():
            t[j] = t[i]
            if sign < 0:
                t[j,0] = (pi-np.sqrt(t[i,0]))**2
        for j in np.flatnonzero(~D.active):
            if D.long[j].mean()<0:
                t[j,-1] = D.peak**2
        return t.reshape(D.s*D.n,-1)

    def scores(self, codes):
        D = self.data
        t = self.all_angles(codes)
        w = D.window
        cs = np.cumsum(np.vstack((np.zeros((1,t.shape[1])),t,t[:w-1])),0)
        pw = (cs[w:]-cs[:-w])/max(1e-14,D.budget)
        pk = t/max(1e-14,D.peak**2)
        high = np.maximum(pw.max(0),pk.max(0))
        score = np.maximum(pk-0.95,0)**2
        score += np.maximum(pw-0.95,0)**2/w**0.6
        return high+np.sqrt(score.sum(0)), high

    def feasible(self,codes):
        """Filter first on the more restrictive shots. Include every seam."""
        D = self.data
        w = D.window
        peak2 = (D.peak+self.margin)**2
        budget = D.budget+max(2e-6,self.margin*2*w)
        if self.identical or not D.active.all():
            u = self.all_angles(codes)
            cs = np.cumsum(np.vstack((np.zeros((1,u.shape[1])),u,u[:w-1])),0)
            ok = (u.max(0)<=peak2)&((cs[w:]-cs[:-w]).max(0)<=budget)
            return codes[:,ok]
        prev = {}
        for j in self.order:
            t = self.angles(j,codes)
            ok = t.max(0)<=peak2
            self.risk[j] = self.risk[j]*0.95+(1-ok.mean())*0.05
            if not ok.any():
                return codes[:,:0]
            cs = np.cumsum(t,0)
            ok &= cs[w-1]<=budget
            if w<D.n:
                ok &= (cs[w:]-cs[:-w]).max(0)<=budget
            if not ok.any():
                return codes[:,:0]
            sides = (cs[:w-1], cs[-1]-cs[-w:-1])
            left,right = (j-1)%D.s,(j+1)%D.s
            if left in prev:
                ok &= (prev[left][1]+sides[0]).max(0)<=budget
            if right in prev:
                ok &= (sides[1]+prev[right][0]).max(0)<=budget
            if not ok.any():
                return codes[:,:0]
            prev[j] = sides
            codes = codes[:,ok]
            prev = {k:(v[0][:,ok],v[1][:,ok]) for k,v in prev.items()}
        return codes

    def scan(self, codes):
        self.ntried += codes.shape[1]
        codes = self.filter(codes)
        self.nfiltered += codes.shape[1]
        for i in range(0,codes.shape[1],512):
            good = self.feasible(codes[:,i:i+512])
            if good.shape[1]:
                yield from self.decode(good)
        self.order.sort(key=lambda j:-self.risk[j])


class Explorer:
    """Search large factorizations with a population of low-drive choices."""
    def __init__(self, engine, rng):
        self.E = engine
        self.rng = rng
        self.branch = B = engine.branch
        self.dim = B.dim
        self.sizes = B.radix
        self.reset()
        self.count = 0
        # Give some draws a bias towards larger |a(0)|, which controls
        # the total energy. Aim the distribution at the feasible interval
        # for the two endpoints, even for complementary scans.
        energy = -(engine.delta[2]).sum(0)
        if energy.max()>0:
            energy = np.minimum(2,energy/np.mean(energy[energy>0]))
        else:
            energy[:] = 0
        self.bias = np.stack([self.center(energy*scale)
                              for scale in (0.,1.6,4.,12.)])

    def reset(self):
        self.elites = np.empty((0,self.dim),np.int64)
        self.loss = np.empty(0)
        self.best = np.inf
        self.stale = 0

    def center(self, bias):
        from scipy.special import expit
        from scipy.optimize import minimize
        A = self.E.mat*(self.sizes-1)
        b = self.E.rhs
        select = np.isfinite(b)&(np.maximum(A,0).sum(1)>b)
        A,b = A[select],b[select]
        if len(A)==0:
            return expit(bias)
        def obj(lam):
            t = bias - lam@A
            return np.logaddexp(0,t).sum()+lam@b, b-A@expit(t)
        res = minimize(obj,np.zeros(len(b)),method='L-BFGS-B',jac=True,
                       bounds=[(0.,2000.)]*len(b), options={'maxiter':60})
        return expit(bias-res.x@A)

    def random(self,n):
        rng = self.rng
        p = self.bias[rng.integers(len(self.bias),size=n)]
        if np.all(self.sizes==2):
            return (rng.random(p.shape)<p).astype(np.int64)
        return rng.binomial(self.sizes-1,p)

    def propose(self,n):
        rng=self.rng
        size=len(self.elites)
        if size<4:
            return self.random(n)
        def parent(m):
            return self.elites[(size*rng.random(m)**1.45).astype(int)]
        nr = n//6
        samples = parent(n-nr)
        nc = len(samples)//3
        other = parent(nc)
        swap = rng.random(other.shape) < rng.uniform(.2,.8,size=(nc,1))
        samples[:nc][swap] = other[swap]
        # Single changes, exchanges, and larger jumps out of local minima.
        prob = np.exp(rng.uniform(np.log(1.1),np.log(max(2,self.dim*.3)),size=(len(samples),1)))/self.dim
        change = rng.random(samples.shape)<prob
        if np.all(self.sizes==2):
            samples ^= change
        else:
            new = (samples+rng.integers(1,self.sizes,size=samples.shape))%self.sizes
            samples[change] = new[change]
        return np.vstack((samples,self.random(nr)))

    def step(self, size=1024):
        E = self.E
        codes = E.encode(self.propose(size*2))
        selected = E.filter(codes)
        if selected.shape[1]<size//4:
            # Keep a path towards feasible endpoints for a very narrow
            # allowed interval. A single change can leave that interval.
            excess = np.maximum(E.mat@E.decode(codes).T-E.rhs[:,None],0)
            idx = np.argsort((excess**2).sum(0))
            selected = codes[:,idx[:size]]
        else:
            selected = selected[:,:size]
        # Discard duplicate children.
        arr = selected.T.copy()
        key = arr.view(np.dtype((np.void,arr.dtype.itemsize*arr.shape[1]))).ravel()
        selected = selected[:,np.unique(key,return_index=True)[1]]
        score = []
        worst = []
        for j in range(0,selected.shape[1],512):
            a,b = E.scores(selected[:,j:j+512])
            score.append(a)
            worst.append(b)
        score = np.nan_to_num(np.concatenate(score),nan=np.inf)
        worst = np.concatenate(worst)
        self.count += len(score)
        all_digits = E.decode(selected)
        if worst.min()<=1+1.e-5:
            yield from all_digits[worst<=1+1.e-5]
        self.stale += 1
        if worst.min()<self.best:
            self.stale = 0
            self.best = worst.min()
        pop = np.vstack([self.elites,all_digits])
        loss = np.r_[self.loss,score]
        unique = np.unique(pop.astype(np.uint8).view(np.dtype((np.void,self.dim))).ravel(),return_index=True)[1]
        ids = unique[np.argsort(loss[unique])[:96]]
        self.elites,self.loss = pop[ids],loss[ids]
        if self.stale>21:
            self.reset()
