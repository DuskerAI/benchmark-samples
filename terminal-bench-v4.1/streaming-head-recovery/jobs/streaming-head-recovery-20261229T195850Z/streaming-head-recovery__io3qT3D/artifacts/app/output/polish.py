"""Joint numerical refinement on the original polyphase measurements."""
import numpy as np
import scipy.linalg as la


def group_impulse(group,d,t,L):
    # Use period and residue separately, keeping phase errors bounded.
    lam,z,x = group
    T = np.power(lam,t//L)[:,None]*np.power(z,t[:,None]%L)
    m = (t[:,None]/256)**np.arange(d)
    terms = T[:,:,None]*m[:,None,:]
    s = 2 if lam.imag else 1
    h = s*(terms.reshape(len(t),-1)@x[:,:d].ravel())
    cols = [h.real,(h*t/L).real]
    if lam.imag:
        cols.append(-(h*t/L).imag)
    # Coefficient variations respect complex conjugation.
    for r,v in enumerate(z):
        if lam.imag or v.imag>1e-8:
            cols.extend([2*terms[:,r].real,-2*terms[:,r].imag])
        elif abs(v.imag)<1e-8:
            cols.append(terms[:,r].real)
    return np.column_stack(cols)


def adjust_group(group,d,delta,L):
    lam,z,x = group
    x = x.copy()
    dl = delta[0]
    k = 1
    if lam.imag:
        dl = dl+1j*delta[1]
        k += 1
    for r,v in enumerate(z):
        if lam.imag or v.imag>1e-8:
            x[r,:d] += delta[k:k+d]+1j*delta[k+d:k+2*d]
            k += 2*d
            if not lam.imag:
                x[abs(z-v.conjugate()).argmin()] = x[r].conj()
        elif abs(v.imag)<1e-8:
            x[r,:d] = x[r,:d].real+delta[k:k+d]
            k += d
    return (lam*np.exp(dl),z*np.exp(dl/L),x)


def polish(cal,sol,L,degs,inverse,taps=()):
    records = cal.get('ports',cal.get('clocks'))
    taps = np.array(taps)
    win = 'ports' in cal
    if win:
        W = np.array(cal['windows'])
        meters = [p['meter'] for p in records]
        gains = cal['gains']
    else:
        meters = np.arange(len(records))
        gains = [r['gain'] for r in records]
    lost = np.flatnonzero([a is None for a in gains])
    inv = np.array(inverse)
    ids = []
    for r in records:
        if win:
            t = L*np.arange(W.shape[1]+len(taps))
        else:
            t = r['stride']*np.arange(len(r['samples']))
        ids.append(r['first']+t)
    lag = np.arange(max(q[-1] for q in ids)+10)
    best = np.inf
    for _ in range(6):
        terms = [group_impulse(a,d,lag,L) for a,d in zip(sol,degs)]
        cols = [sum(f[:,0] for f in terms)]+[f[:,1:] for f in terms]
        T = np.column_stack(cols)
        rows, errs = [], []
        for r,idx,g in zip(records,ids,meters):
            # Derivatives through both arms of the port.
            R = sum(a*T[idx+j] for j,a in enumerate(r['aperture']))
            if win:
                E = sum(a*T[idx+j] for j,a in enumerate(r['echo']))
                n = W.shape[1]
                X = R[:n]+sum(p*E[j:j+n] for j,p in enumerate(taps,1))
                Z = np.column_stack([E[j:j+n,0] for j in range(1,len(taps)+1)])
                R = W@np.column_stack((X,Z))
            y = np.array(r['samples'])
            errs.append(y*inv[g]-R[:,0])
            rows.append(np.column_stack((R[:,1:],-y[:,None]*(lost==g))))
        e,J = np.concatenate(errs),np.vstack(rows)
        if la.norm(e)<best:
            answer = sol
            best = la.norm(e)
        step = la.lstsq(J,e,cond=1e-12,lapack_driver='gelsy')[0]
        if la.norm(step)>.05 or la.norm(step)<3e-14:
            break
        s = 0
        sol = sol.copy()
        for i,f in enumerate(terms):
            k = f.shape[1]-1
            sol[i] = adjust_group(sol[i],degs[i],step[s:s+k],L)
            s += k
        taps = taps+step[s:s+len(taps)]
        inv[lost] += step[s+len(taps):]
    return answer
