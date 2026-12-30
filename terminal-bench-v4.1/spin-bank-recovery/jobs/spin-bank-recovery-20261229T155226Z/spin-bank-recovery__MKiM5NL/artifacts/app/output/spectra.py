"""Recover the possible spectral factors from the two kinds of scans."""
from itertools import product
import numpy as np
from scipy.linalg import qr
from scipy.optimize import linear_sum_assignment
from scipy.cluster.hierarchy import single, fcluster
from scipy.spatial.distance import pdist


def quadrature(square, degree):
    """Real trigonometric polynomial with this square, up to a global sign.

    If H = f^2, the *linear* identity 2 H f' = H' f determines f up to
    scale. Use more sample points to avoid aliasing the products. This
    avoids choosing signs near zeros or dividing by small samples of f.
    """
    size = len(square)
    if np.max(square) < 4e-13:
        return np.zeros(size)
    m = 6 * degree + 1
    k = np.arange(1, degree + 1)
    z = np.exp(2j * np.pi / m * np.arange(m)[:, None] * k)
    basis = np.column_stack((np.ones(m), z.real, z.imag))
    deriv = np.column_stack((np.zeros(m), -z.imag*k, z.real*k)) / degree
    coeff = np.fft.rfft(square) / size
    h = np.fft.irfft(coeff, n=m)*m
    dh = np.fft.irfft(coeff*(1j*np.arange(len(coeff))/degree), n=m)*m
    mat = (2*h)[:, None]*deriv - dh[:, None]*basis
    v = np.linalg.svd(mat, full_matrices=False)[2][-1]
    v *= np.sqrt(np.mean(square) / np.mean((basis @ v)**2))
    # Polish in the original squared equation.
    for _ in range(6):
        f = basis @ v
        err = h - f*f
        step = np.linalg.lstsq((2*f)[:, None]*basis, err, rcond=1e-11)[0]
        v += step
        if np.linalg.norm(step) < 2e-14:
            break
    return np.fft.irfft(np.fft.rfft(basis @ v)[:degree+1], n=size)*(size/m)


def spectral_roots(power, d):
    """One disk representative per reciprocal-conjugate pair of zeros.

    Each representative x allows a choice of z-x or 1-conj(x)*z in
    the spectral factor. At x=0 the choice is between z and 1.
    """
    c = np.fft.fft(power)/len(power)
    h = np.flatnonzero(np.abs(c[1:d+1]) > 5e-15)
    if not len(h):
        return np.zeros(d, complex)
    h = h[-1]+1
    p = np.r_[c[h:0:-1], c[0].real, c[1:h+1].conj()]
    r = np.roots(p)
    order = np.argsort(abs(r))
    inside = r[order[:h]]
    outside = 1/r[order[h:]].conj()
    perm = linear_sum_assignment(abs(inside[:, None]-outside)**2)[1]
    x = (inside+outside[perm])/2
    if len(x)>1:
        # A multiple root can split into a small cloud under roundoff.
        # Coalesce it only if its monic factor stays the same to high
        # accuracy. Work from the largest clusters down.
        groups = [[k] for k in range(len(x))]
        for i,j,diam,_ in single(pdist(np.column_stack((x.real,x.imag)))):
            if diam>0.02:
                break
            groups.append(groups[int(i)]+groups[int(j)])
        used = set()
        for group in groups[:len(x)-1:-1]:
            if not used.isdisjoint(group):
                continue
            cluster = x[group]
            center = cluster.mean()
            if abs(np.poly(cluster-center)[1:]).max()<2e-12:
                x[group] = center
                used.update(group)
    return np.r_[x, np.zeros(d-h, complex)]


def cross_roots(cross, x):
    """Orient the union of both shots' zeros using the complex cross scan.

    Only the *count* of inside zeros is identifiable within each group
    of equal roots. The missing extreme coefficients encode zeros at
    the origin or infinity (delays or shorter shots).
    """
    d2 = len(x)//2
    c = np.fft.fft(cross)/len(cross)
    p = np.r_[c[-d2:], c[:d2+1]]
    nz = np.flatnonzero(abs(p) > max(2e-14, abs(p).max()*1e-13))
    if len(nz) == 0:
        return np.zeros(len(x), int)
    left, right = nz[0], nz[-1]
    roots = np.roots(p[right::-1][:right-left+1])
    inside = abs(roots) < 1
    roots[~inside] = 1/roots[~inside].conj()
    roots = np.r_[roots, np.zeros(left + len(x)-right, complex)]
    inside = np.r_[inside, np.ones(left, bool), np.zeros(len(x)-right, bool)]
    perm = linear_sum_assignment(abs(x[:, None]-roots)**2)[1]
    return inside[perm].astype(int)



def closest_counts(A, y, upper, width):
    """Bounded integer least squares in a triangular basis.

    Keep several alternatives for late columns, which are the least
    well determined when several zeros are very close.
    """
    Q,R,perm = qr(A, mode="economic", pivoting=True)
    z = Q.T@y
    candidates = np.empty((1,0),np.int32)
    cost = np.zeros(1)
    for k in range(len(upper)-1,-1,-1):
        residual = z[k] - candidates@R[k,k+1:]
        count = int(upper[perm[k]])+1
        loss = cost[:,None]+(residual[:,None]-np.arange(count)*R[k,k])**2
        if loss.size>width:
            ids = np.argpartition(loss.ravel(),width-1)[:width]
        else:
            ids = np.arange(loss.size)
        parents,values = divmod(ids,count)
        cost = loss[parents,values]
        candidates = np.column_stack((values.astype(np.int32),candidates[parents]))
    return candidates[cost.argmin(),np.argsort(perm)]


def refine_counts(cross, measured, z, x, t, r, width):
    """Resolve ambiguous zeros from phase increments on the unit circle.

    Flipping a factor changes the phase by arg((z-x)/(1-conj(x)z)).
    Its continuous phase increments have a simple linear dependence on
    the number of flips. Weight differences near weak signals less.
    """
    X = x[:,None]
    phase = 2*np.angle(1-X*z.conj()) + np.arange(len(z))*(2*np.pi/len(z))
    base = t@np.angle(1-X.conj()*z) - np.angle(z)*(len(z)//4)
    weight = np.minimum(measured[1:],measured[:-1])
    A = np.diff(phase).T
    def mismatch(count):
        delta = cross*np.exp(-1j*(base+count@phase))
        return np.angle(delta[1:]*delta[:-1].conj())
    def error(count):
        delta = cross*np.exp(-1j*(base+count@phase))
        return np.linalg.norm((delta*np.exp(-1j*np.angle(delta.sum()))).imag)
    best = error(r)
    if best<1e-10:
        return r
    for exponent in [1,2,2.5,0.5]:
        v = weight**exponent
        rhs = mismatch(r)+A@r
        cand = closest_counts(A*v[:,None],rhs*v,t,width)
        score = error(cand)
        if score<best:
            best,r = score,cand
            if best<1e-9:
                break
    return r


class Scans:
    def __init__(self, data):
        self.n = data['n']
        self.d = d = self.n-1
        self.long = L = np.array(data['longitudinal'])
        self.over = O = np.array(data['overlap'])
        self.s, self.K = L.shape
        self.window = data['window']
        self.budget = data['budget']
        self.peak = data['peak']
        self.z = np.exp(2j*np.pi*np.arange(self.K)/self.K)
        # Axis 1 enumerates the spectra of a and b respectively.
        self.power = np.stack([(1+L)/2, (1-L)/2], axis=1)
        self.mass = np.maximum(self.power.mean(2), 0)
        self.roots = np.array([[spectral_roots(p,d) for p in row]
                               for row in self.power])
        self.active = np.max(1-L**2, axis=1) > 1e-12
        self.edges = self.active[1:] & self.active[:-1]
        self.cross = np.empty_like(O, complex)
        orient = []
        for j, overlap in enumerate(O):
            union = self.roots[j:j+2].ravel()
            if self.edges[j]:
                square = (1-L[j]**2)*(1-L[j+1]**2)-overlap**2
                self.cross[j] = overlap+1j*quadrature(square,2*d)
                orient.append(cross_roots(self.cross[j],union))
            else:
                self.cross[j] = 0
                orient.append(np.zeros(4*d, int))
        self.orient = np.array(orient)
        x = self.roots.ravel()
        self.tree = single(pdist(np.column_stack((x.real,x.imag))))

    def replay(self, U):
        a = np.ones((len(U), self.K),complex)
        b = np.zeros_like(a)
        for u in U.T:
            u = u[:, None]
            g = np.hypot(1,abs(u))
            zb = self.z*b
            a,b = (a-u.conj()*zb)/g, (u*a+zb)/g
        return abs(a)**2-abs(b)**2, 2*a.conj()*b

    def test(self, U):
        L, M = self.replay(U)
        overlap = (M[:-1]*M[1:].conj()).real
        t = 2*np.arctan(abs(U.ravel()))
        w = self.window
        windows = np.convolve(np.r_[t,t[:w-1]]**2, np.ones(w), 'valid')
        return (max(abs(L-self.long).max(), abs(overlap-self.over).max()),
                t.max()-self.peak, windows.max()-self.budget)

    def branches(self, tol=1e-8, refine=0):
        """Group equal roots and solve their integer multiplicity constraints.

        Write q[j] for the number of inside zeros of z^d m[j] in a group
        with t[j] available pairs. In z^(2d) m[j] conj(m[j+1]) the count
        is q[j]+t[j+1]-q[j+1]. Hence each sign choice fixes all differences
        and leaves just a bounded common integer for the group.
        """
        labels = fcluster(self.tree, tol, criterion='distance').reshape(self.roots.shape)-1
        ng = 1+labels.max()
        x = np.zeros(ng, complex)
        np.add.at(x, labels.ravel(), self.roots.ravel())
        x /= np.bincount(labels.ravel())
        counts = np.array([[np.bincount(v,minlength=ng) for v in row]
                           for row in labels])
        total = counts.sum(1)
        r = np.array([np.bincount(labels[j:j+2].ravel(), a, minlength=ng)
                      for j,a in enumerate(self.orient)],int)
        if refine:
            for j in np.flatnonzero(self.edges):
                t = total[j]+total[j+1]
                ix = t>0
                mag = np.sqrt(np.maximum(0,(1-self.long[j]**2)*(1-self.long[j+1]**2)))
                r[j,ix] = refine_counts(self.cross[j],mag,self.z,x[ix],t[ix],r[j,ix],refine)
        diff = total[1:]-r
        # A constant term a(0) is strictly positive. Thus zeros of A at
        # the origin must all be assigned to the reversed a in m.
        lower = counts[:,0]*(x == 0)
        fixed = abs(x)>1-2e-7
        x[fixed] /= abs(x[fixed])
        choices = [((1,-1) if self.edges[j] and np.any(2*diff[j] !=
                    total[j+1]-total[j]) else (1,)) for j in range(self.s-1)]
        for signs in product(*choices):
            dq = np.where(np.array(signs)[:,None] == 1, diff, total[1:]-total[:-1]-diff)
            base = np.zeros_like(total)
            variables = []
            start = 0
            for end in [*list(np.flatnonzero(~self.edges)+1),self.s]:
                off = np.vstack([np.zeros(ng, int),np.cumsum(dq[start:end-1],0)])
                lo = (lower[start:end]-off).max(0)
                hi = (total[start:end]-off).min(0)
                lo[fixed] = 0
                hi[fixed] = 0
                if (hi < lo).any():
                    break
                base[start:end] = off+lo
                base[start:end, fixed] = 0
                if self.active[start]:
                    for g in np.flatnonzero(hi>lo):
                        variables.append((g, int(hi[g]-lo[g]), start, end))
                start = end
            else:
                # m = 2 conj(a) b, so q counts *outside* roots of a
                # and inside roots of b.
                a_in = np.maximum(0, counts[:,0]-base)
                b_in = np.maximum(0, base-counts[:,0])
                inside = np.stack([a_in,b_in], axis=1)
                yield Branch(self, signs, x, counts, inside, variables)


class Branch:
    """All solutions for one consistent set of quadrature signs."""
    def __init__(self, scans, signs, x, counts, inside, variables):
        self.data = scans
        self.cross = np.where(np.array(signs)[:,None]==1, scans.cross, scans.cross.conj())
        self.signs = signs
        self.x = x
        self.counts = counts
        self.inside = inside
        # If a zero of A and a zero of B are numerically coincident,
        # assign the available changes to A first, then to B. Split
        # the digit where the affected polynomial changes.
        split = []
        actions = []
        for g,maximum,start,end in variables:
            ac = inside[start:end,0,g]
            cuts = np.unique(np.r_[0,maximum,np.minimum(ac,maximum)])
            for left,right in zip(cuts,cuts[1:]):
                split.append((g,int(right-left),start,end))
                actions.append(np.where(ac>left,-1,1))
        self.variables = variables = split
        self.radix = np.array([v[1]+1 for v in variables],dtype=np.int64)
        self.dim = len(variables)
        self.number = 1
        for size in self.radix:
            self.number *= int(size)
        # For each shot and each free digit, entry -1 decreases the number
        # of inside a roots, +1 increases the number of inside b roots.
        self.action = np.zeros((scans.s,self.dim),np.int8)
        for i,(g,_,start,end) in enumerate(variables):
            self.action[start:end,i] = actions[i]
        self.var_x = np.array([x[g] for g,_,_,_ in variables],complex)

    def factors(self, z, digits=None):
        """Evaluate normalized a,b for the given choice of the free digits."""
        inside = self.inside.copy()
        if digits is not None:
            for i,(g,_,start,end) in enumerate(self.variables):
                for j in range(start,end):
                    act = self.action[j,i]
                    inside[j,int(act==1),g] += act*digits[i]
        result = np.ones((self.data.s,2,len(z)), complex)
        for j in range(self.data.s):
            for k in range(2):
                v = result[j,k]
                for g in np.flatnonzero(self.counts[j,k]):
                    x = self.x[g]
                    p = inside[j,k,g]
                    q = self.counts[j,k,g]-p
                    if p:
                        v *= (z-x)**p
                    if q:
                        v *= (1-x.conjugate()*z)**q
                v *= np.sqrt(self.data.mass[j,k]/(abs(v)**2).mean())
        return result

    def error(self):
        """Check the root assignments independent of free all-pass factors."""
        D = self.data
        a,b = self.factors(D.z).transpose(1,0,2)
        m = 2*a.conj()*b
        c = m[:-1]*m[1:].conj()
        phase = np.angle((self.cross*c.conj()).sum(1))
        e = abs(D.over-(c*np.exp(1j*phase[:,None])).real)
        return max(e.max(), abs(abs(a)**2-abs(b)**2-D.long).max())

    def waveforms(self, digits):
        D = self.data
        # Use extra samples for the final synthesis.
        a,b = np.fft.fft(self.factors(D.z,digits),axis=2)[:,:,:D.n].transpose(1,0,2)/D.K
        U = np.zeros((D.s,D.n),complex)
        for j in range(D.s):
            if D.active[j]:
                U[j] = invert(a[j],b[j])
            elif D.long[j].mean()<0:
                U[j,-1] = np.tan(min(D.peak,np.pi-1e-9)/2)
        self.align(U)
        return U

    def align(self,U):
        D = self.data
        # Recover the relative constant phases. Rotation of all pulses in
        # one shot rotates its m by the same phase and leaves a unchanged.
        _,m = D.replay(U)
        c = m[:-1]*m[1:].conj()
        phase = np.angle((self.cross.conj()*c).sum(1))
        U[1:] *= np.exp(1j*np.cumsum(phase))[:,None]


def invert(a,b):
    """Strip the last rotation, then undo multiplication by z."""
    u = np.empty_like(a)
    for k in range(len(a)-1,-1,-1):
        v = u[k] = b[0]/a[0]
        a,b = a[:-1]+v.conjugate()*b[:-1], b[1:]-v*a[1:]
    return u
