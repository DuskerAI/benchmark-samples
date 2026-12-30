"""A second route to the pulse polynomials for very small outer harmonics.

At each sample the scans fix both magnitudes. They also fix all relative
phases, up to one sign per overlap, one common transverse phase function,
and one spinor phase function per shot. Fit these functions by suppressing
Fourier coefficients outside the admissible polynomial support.
"""
from itertools import product
from time import monotonic

import numpy as np
from scipy.linalg import circulant, solve, svd
from scipy.special import expit
from scipy.optimize import least_squares

from nearby import balanced_inverse


def smooth(M,d,wind=0):
    """Start with parallel transport, then minimize high-frequency energy."""
    s,K = M.shape
    rot = np.angle((M*np.roll(M,-1,axis=1).conj()).sum(0))
    dif = rot-np.mean(rot)
    dif += 2*np.pi*(wind+round(rot.sum()/(2*np.pi)))/K
    x = np.cumsum(np.r_[0.,dif[:-1]])
    k = abs(np.fft.fftfreq(K)*K)
    for mid in range(3,d+1,2):
        w = expit(2.2*(k-mid))
        C = circulant(np.fft.ifft(w).real)
        h = 0.
        for _ in range(10):
            m = M*np.exp(1j*x)
            pred = np.fft.ifft(np.fft.fft(m)*w)
            f = pred*m.conj()
            obj = f.real.sum()
            grad = f.imag.sum(0)
            H = ((m.real.T@m.real)+(m.imag.T@m.imag))*C
            H.flat[::K+1] += max(1.e-14,h)
            for _ in range(6):
                dx = solve(H,grad,assume_a='pos')
                next_x = x-dx
                val = (abs(np.fft.fft(M*np.exp(1j*next_x)))**2*w).sum()/K
                if val<obj:
                    x = next_x
                    h *= .1
                    break
                h = max(1e-13,h*10)
                H.flat[::K+1] += h
            else:
                break
            if val>obj*.99999 or abs(dx).max()<1e-4:
                break
        if obj<1.e-13:
            break
    return M*np.exp(1j*x)


def transport(M,winding):
    dots = (M*np.roll(M,-1,axis=-1).conj()).sum(-2)
    ang = np.angle(dots)
    rot = ang.mean(-1,keepdims=True)
    dif = ang-rot
    dif += 2*np.pi*(winding+np.round(rot*M.shape[-1]/(2*np.pi)))/M.shape[-1]
    return np.cumsum(dif,-1)-dif


def samples(L,cross):
    phases = np.cumsum(np.vstack([np.zeros(L.shape[1]),np.angle(cross)]),0)
    return np.sqrt(np.clip(1-L**2,0,1))*np.exp(-1j*phases)


def joint(D,cross,inside,deadline,wind=0,scale=2):
    s = D.s
    if D.K%3==0:
        L = D.long[:,::3]
        c = cross[:,::3]
    else:
        # Retain the complete degree-2d cross spectrum on a shorter grid.
        size = 4*D.d+1
        def resample(y):
            t = np.fft.fft(y)
            t = np.concatenate((t[:,:2*D.d+1],t[:,-2*D.d:]),1)
            return np.fft.ifft(t)*(size/D.K)
        L = resample(D.long).real
        c = resample(cross)
    N = L.shape[1]
    m = smooth(samples(L,c),D.d,wind)
    v = np.stack((np.sqrt(np.maximum(0,(1+L)/2)),
                  np.sqrt(np.maximum(0,(1-L)/2))*np.exp(1j*np.angle(m))),axis=1)
    ph = transport(v,int(np.round(D.d/2))+inside)
    v *= np.exp(1j*ph[:,None])
    k = abs((np.arange(N)+N//2-D.d/2)%N-N//2)
    for mid in [D.d*.3,D.d*.4,D.d*.5,0]:
        if mid==0:
            w = (k>D.d/2).astype(float)
            h = 1.e-9
        else:
            w = expit(scale*(k-mid))
            h = 1.e-5
        C = circulant(np.fft.ifft(w))
        for _ in range(20 if mid>0 else 160):
            if monotonic()>deadline:
                return None
            pred = np.fft.ifft(np.fft.fft(v)*w)
            f = pred*v.conj()
            obj = f.real.sum()
            # Phases 0..s-1 rotate both elements of the corresponding
            # spinor. Phase s rotates just the second element of all shots.
            g = np.concatenate((f.imag.sum(1),f[:,1].imag.sum(0,keepdims=True)),0).ravel()
            H = np.zeros((s+1,N,s+1,N))
            for j,(a,b) in enumerate(v):
                A = (C*a.conj()[:,None]*a).real
                B = (C*b.conj()[:,None]*b).real
                H[j,:,j,:] = A+B
                H[j,:,s,:] = B
                H[s,:,j,:] = B
                H[s,:,s,:] += B
            H = H.reshape((s+1)*N,-1)
            inc = 0.
            for _ in range(12):
                H.flat[::len(H)+1] += h-inc
                inc = h
                dx = solve(H,g,assume_a='pos',check_finite=False).reshape(s+1,N)
                phase = np.stack([dx[:-1],dx[:-1]+dx[-1]],1)
                vn = v*np.exp(-1j*phase)
                val = (abs(np.fft.fft(vn))**2*w).sum()/N
                if val<obj:
                    v = vn
                    h = max(3e-15,h*.15)
                    break
                h *= 6
            else:
                break
            if val>obj*.99999999 or abs(dx).max()<1e-7 or val<1e-26:
                break
    p = np.fft.fft(v)[:,:,:D.n]/N
    a,b = np.fft.ifft(p,n=D.K,axis=-1).transpose(1,0,2)*D.K
    return 2*a.conj()*b


def basis(D,j,m):
    """Small singular vectors of the spinor equations with m fixed."""
    a = D.z[:,None]**np.arange(D.n)
    L = D.long[j]
    F = np.hstack([a*m[:,None],-a*(1+L)[:,None]])
    F = np.vstack([F,np.hstack([a*(1-L)[:,None],-a*m.conj()[:,None]])])
    _,l,v = svd(F,full_matrices=False)
    return l[::-1],v[::-1].conj().reshape(len(v),2,-1)


def spinfit(l,V,init):
    """Fit unit length in the small basis of approximate solutions."""
    r = max(1,np.count_nonzero(l<1.e-2))
    n = V.shape[-1]
    F = (np.fft.ifft(V[:r],n=2*n)*(2*n)).reshape(r,-1)
    u = init[:r]/max(1e-100,np.linalg.norm(init[:r]))
    x = np.r_[u.real,u.imag]
    c = np.tile(l[:r],2)
    def err(x):
        y = (x[:r]+1j*x[r:])@F
        return np.r_[(abs(y.reshape(2,-1))**2).sum(0)-1,c*x]
    def jac(x):
        y = ((x[:r]+1j*x[r:])@F).reshape(2,-1)
        T = 2*(y.conj()*F.reshape(r,2,-1)).sum(1).T
        return np.vstack([np.column_stack([T.real,-T.imag]),np.diag(c)])
    fit = least_squares(err,x,jac=jac,method='lm',x_scale=1.,max_nfev=100,
                        gtol=1e-14,ftol=1e-14,xtol=1e-14)
    z = fit.x[:r]+1j*fit.x[r:]
    return (z@V[:r].reshape(r,-1)).reshape(2,n)


def project(P):
    # Project a polynomial pair to unit norm at 2d+1 points.
    n = P.shape[1]
    size = 2*n-1
    z = np.exp(2j*np.pi*np.arange(size)/size)
    T = z[:,None]**np.arange(n)[None,:]
    v = P.copy()
    for _ in range(20):
        a,b = v@T.T
        F = (abs(a)**2+abs(b)**2)-1
        J = 2*np.hstack([a.conj()[:,None]*T,b.conj()[:,None]*T])
        J = np.column_stack([J.real,-J.imag])
        d = np.linalg.lstsq(J,F,rcond=1e-10)[0]
        v -= (d[:2*n]+1j*d[2*n:]).reshape(2,n)
        if np.linalg.norm(d)<2e-12:
            break
    return v


def reconstruct(D,M,deadline):
    W = []
    for j,m in enumerate(M):
        l,V = basis(D,j,m)
        best = np.inf
        sol = None
        # Regularized projection of a unit impulse onto the small basis.
        for threshold in [1.e-11,1.e-9,1.e-7,1.e-6,1.e-4]:
            if monotonic()>=deadline:
                return None
            init = V[:,0,0].conj()/(1+(l/threshold)**2)
            P = spinfit(l,V,init)
            for Q in [P,project(P)]:
                u = balanced_inverse(*Q)
                L,m_pred = D.replay(u[None,:])
                error = max(abs(m_pred[0]-m).max(),abs(L[0]-D.long[j]).max())
                score = error+max(0,2*np.arctan(abs(u)).max()-D.peak)*.1
                if score<best:
                    best = score
                    sol = u
        if sol is None:
            return None
        W.append(sol)
    return np.array(W)


def seeds(D,deadline):
    ranked = []
    for signs in product((1,-1),repeat=D.s-2):
        if monotonic()>=deadline:
            return
        c = np.where(np.array((1,*signs))[:,None]>0,D.cross,D.cross.conj())
        m = smooth(samples(D.long,c),D.d)
        rank = np.linalg.norm(np.fft.fft(m)[:,D.d+1:-D.d])
        ranked.append((rank,c))
    ranked.sort(key=lambda pair:pair[0])
    if ranked:
        _,cross = ranked[0]
        for shift,wind in [(-1,0),(0,-2),(-2,0),(0,0),(-1,1),(-1,-1),(1,0)]:
            for c in [cross,cross.conj()]:
                if monotonic()>=deadline:
                    return
                M = joint(D,c,shift,deadline,wind)
                if M is None:
                    return
                W = reconstruct(D,M,deadline)
                if W is not None:
                    yield W
