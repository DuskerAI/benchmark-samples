"""A local correction for ill-conditioned polynomial factorizations."""
import numpy as np
from time import monotonic
from scipy.linalg import cho_factor, cho_solve


def controls(v):
    return np.tan(abs(v)/2)*np.exp(1j*np.angle(v))


def residual(D,v,jac=False):
    # Coordinates are the two Cartesian components of the flip angle.
    # This keeps the scale of a change bounded near a 180 degree pulse.
    r = abs(v)
    c = np.cos(r/2)
    g = np.sinc(r/(2*np.pi))/2
    h = v*g
    n,s,K = D.n,D.s,D.K
    size = s*n
    if jac:
        dr = np.stack((v.real,v.imag),axis=2)/np.maximum(1e-40,r[:,:,None])
        dc = (-.5*np.sin(r/2))[:,:,None]*dr
        dh = (g[:,:,None]*[1,1j] +
              dr*np.exp(1j*np.angle(v))[:,:,None]*(.5*c-g)[:,:,None])
        eta = np.empty((s,n,2,K),complex)
    a = np.ones((s,K),complex)
    b = np.zeros_like(a)
    for i in range(n):
        p,q = a,b*D.z
        C,S = c[:,i,None],h[:,i,None]
        a,b = C*p-S.conj()*q, S*p+C*q
        if jac:
            C,S = dc[:,i,:,None],dh[:,i,:,None]
            da = C*p[:,None]-S.conj()*q[:,None]
            db = S*p[:,None]+C*q[:,None]
            # Only the component orthogonal to (a,b) changes the scans.
            # Each subsequent step multiplies this determinant by z.
            eta[:,i] = a[:,None]*db-b[:,None]*da
    L = abs(a)**2-abs(b)**2
    M = 2*a.conj()*b
    e = L-D.long
    o = (M[:-1]*M[1:].conj()).real-D.over
    w = D.window
    sq = r.ravel()**2
    win = np.convolve(np.r_[sq,sq[:w-1]],np.ones(w),'valid')
    peaks = r.ravel()-D.peak
    energy = win-D.budget
    peak_ix = np.flatnonzero(peaks>0)
    win_ix = np.flatnonzero(energy>0)
    F = np.concatenate([e.ravel(),o.ravel(),peaks[peak_ix]*6,energy[win_ix]*2])
    violation = max(abs(F[:(2*s-1)*K]).max()/1.99e-6,peaks.max()/9.8e-8,energy.max()/9.8e-7)
    if not jac:
        return F,violation
    eta = eta.reshape(s,2*n,K)
    eta *= np.repeat(D.z**np.arange(n-1,-1,-1)[:,None],2,axis=0)
    dl = -4*(eta*(a*b).conj()[:,None]).real
    dm = 2*(eta*(a.conj()**2)[:,None]-eta.conj()*(b**2)[:,None])
    J = np.zeros((len(F),size*2))
    J1 = J[:s*K].reshape(s,K,s,2*n)
    J2 = J[s*K:(2*s-1)*K].reshape(s-1,K,s,2*n)
    for j in range(s):
        J1[j,:,j,:] = dl[j].T
        if j+1<s:
            J2[j,:,j,:] = (dm[j]*M[j+1].conj()).real.T
            J2[j,:,j+1,:] = (dm[j+1]*M[j].conj()).real.T
    off = (2*s-1)*K
    for i in peak_ix:
        J[off,2*i:2*i+2] = 6*dr.reshape(size,2)[i]
        off+=1
    for i in win_ix:
        ix = (i+np.arange(w))%size
        J[off,2*ix] = 4*v.real.ravel()[ix]
        J[off,2*ix+1] = 4*v.imag.ravel()[ix]
        off+=1
    return F,J,violation


def projected_step(v,peak,factor,free):
    """Constrain the radial component for pulses reaching the peak."""
    dv = free.copy()
    r = abs(v.ravel())
    direction = np.exp(1j*np.angle(v.ravel()))
    mask = abs(v.ravel()-dv.view(complex))>peak
    if not mask.any():
        return dv,None
    for _ in range(10):
        m = np.flatnonzero(mask)
        L = np.zeros((len(m),len(dv)))
        L[np.arange(len(m)),m*2] = direction[m].real
        L[np.arange(len(m)),m*2+1] = direction[m].imag
        Y = cho_solve(factor,L.T,check_finite=False)
        proj = Y@np.linalg.inv(L@Y)
        dv = free+proj@(r[m]-peak-L@free)
        extra = abs(v.ravel()-dv.view(complex))>peak
        if not (extra&~mask).any():
            break
        mask |= extra
    return dv,(proj,L)


def polish(D,U,deadline,steps=48,accelerate=False,project=False):
    v = (2*np.arctan(abs(U)))*np.exp(1j*np.angle(U))
    rows = (2*D.s-1)*D.K
    best = np.inf
    best_v = v
    damping = 1e-8 if accelerate else 1e-6
    for _ in range(steps):
        if monotonic()>=deadline:
            break
        F,J,err = residual(D,v,True)
        if err<best:
            best_v,best = v,err
        if err<=1:
            break
        if project:
            F,J = F[:rows],J[:rows]
        cost = F@F
        H = J.T@J
        grad = J.T@F
        for _ in range(10):
            R = H.copy()
            R.flat[::len(R)+1] += damping
            factor = cho_factor(R,check_finite=False)
            dv = cho_solve(factor,grad,check_finite=False)
            tangent = None
            if project:
                dv,tangent = projected_step(v,D.peak,factor,dv)
            if accelerate:
                linear = F-J@dv
                maxstep = np.linalg.norm(dv)
            trial_cost = cost
            for it in range(15 if project else 8 if accelerate else 1):
                new = v-dv.view(complex).reshape(v.shape)
                if project:
                    new *= np.minimum(1.,D.peak/np.maximum(abs(new),1.e-14))
                test,err = residual(D,new)
                if project:
                    test = test[:rows]
                if err<best:
                    best_v,best = new,err
                if test@test<trial_cost:
                    candidate,trial_cost = new,test@test
                # Correct the curvature of a long step using the same
                # linearization, provided the active limits did not change.
                if not accelerate or len(test)!=len(linear):
                    break
                discrepancy = test-linear
                if np.linalg.norm(discrepancy)<.25*np.sqrt(max(1e-25,cost-linear@linear)):
                    break
                correction = cho_solve(factor,J.T@discrepancy,check_finite=False)
                if tangent is not None:
                    proj,L = tangent
                    correction -= proj@(L@correction)
                if np.linalg.norm(correction)>maxstep*.75:
                    break
                dv += correction
            if trial_cost<cost:
                v = candidate
                if project:
                    damping = max(1.e-12,damping*(.35 if it<5 else 1.))
                elif accelerate:
                    damping = max(1.e-11,damping*(.3 if it<4 else 1.))
                else:
                    damping = max(2e-10,damping*.25)
                break
            damping *= 5 if project else 7 if accelerate else 6
        else:
            break
        if best<=1 or damping>1e5:
            break
    return controls(best_v)


def minimax(D,U,deadline):
    """Bound the worst reading error in a small linearized neighborhood."""
    from scipy.optimize import linprog
    rows = (2*D.s-1)*D.K
    v = (2*np.arctan(abs(U)))*np.exp(1j*np.angle(U))
    best = U
    score = D.test(U)[0]
    w = D.window
    for radius in [48.,60.,30.,8.,2.]:
        if monotonic()+2.5>=deadline:
            break
        F,J,_ = residual(D,v,True)
        free = J.shape[1]
        # Use microradians so the tolerances of the LP itself are much
        # smaller than the allowed change in the signal.
        r = abs(v.ravel())
        t = np.exp(1j*np.angle(v.ravel()))
        radial = np.zeros((len(t),free))
        i = np.arange(len(t))
        radial[i,2*i],radial[i,2*i+1] = t.real,t.imag
        ix = (i[:,None]+np.arange(w))%len(t)
        heat = (r[ix]**2).sum(1)
        window_derivative = (radial*(2*r[:,None]))[ix].sum(1)
        limits = np.vstack((radial,window_derivative))
        slack = np.r_[D.peak-r,D.budget-heat]
        A = np.vstack([J[:rows],-J[:rows],limits])
        b = np.r_[-F[:rows],F[:rows],slack]*1e6
        A = np.column_stack((A,np.r_[-np.ones(2*rows),np.zeros(len(slack))]))
        lp = linprog(np.r_[np.zeros(free),1.],A,b,
                     bounds=[(-radius,radius)]*free+[(0.,None)],
                     method='highs-ipm',options={'time_limit':1.5})
        if lp.x is None:
            continue
        step = lp.x[:-1].view(complex).reshape(v.shape)*1.e-6
        for factor in (1.,.5,.25):
            trial = v+factor*step
            W = controls(trial)
            err,peak,power = D.test(W)
            if err<score and peak<9.9e-8 and power<9.9e-7:
                score,v,best = err,trial,W
                break
        if score<1.999e-6:
            break
    return best
