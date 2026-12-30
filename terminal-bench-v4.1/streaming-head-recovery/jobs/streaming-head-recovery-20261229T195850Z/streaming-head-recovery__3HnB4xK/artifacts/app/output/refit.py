"""Variable projection in the original Polyphase observation coordinates."""
import numpy as np
from scipy.sparse import coo_matrix
import math


def meters(cal):
    """Return sample maps for the fixed arm and for each individual FIR tap."""
    if 'windows' in cal:
        ports = cal['ports']
        W = np.asarray(cal['windows'])
        gains = cal['gains']
        length = cal['period']
        num = cal['taps']
        order = [p['meter'] for p in ports]
        shift = length
    else:
        ports = cal['clocks']
        gains = [p['gain'] for p in ports]
        length = math.lcm(*(p['stride'] for p in ports))
        num = 0
        order = range(len(ports))
    lost = [i for i,g in enumerate(gains) if g is None]
    rhs = []
    maps = [[] for _ in range(num+1)]
    count = 0
    for k,p in zip(order,ports):
        m = len(p['samples'])
        scale = np.zeros(1+len(lost))
        if k in lost:
            scale[1+lost.index(k)] = 1
        else:
            scale[0] = 1/gains[k]
        rhs.append(np.outer(p['samples'],scale))
        if num:
            i,j = np.where(W)
            weights = W[i,j]
        else:
            i = j = np.arange(m)
            weights = np.ones(m)
            shift = p['stride']
        for tap,entries in enumerate(maps):
            filt = np.asarray(p['echo'] if tap else p['aperture'])
            ticks = (p['first']+shift*(j+tap))[:,None]+np.arange(len(filt))
            rows = np.broadcast_to((i+count)[:,None],ticks.shape)
            entries.append((rows.ravel(),ticks.ravel(),(weights[:,None]*filt).ravel()))
        count += m
    cols = 1+max(e[1].max() for maps1 in maps for e in maps1)
    designs = []
    for entries in maps:
        i,j,x = map(np.concatenate,zip(*entries))
        designs.append(coo_matrix((x,(i,j)),shape=(count,cols)).tocsr())
    return length,designs,np.vstack(rhs)


def refine(cal,terms,taps=None):
    """Refit coefficients and gains linearly at each pole/filter update.

    Conjugation is built into the basis. Only the real full-period
    parameters and the shared filter need nonlinear steps.
    """
    length,readouts,rhs = meters(cal)
    n = np.arange(readouts[0].shape[1])
    z,degree,weights,groups = [],[],[],[]
    columns = []
    group_deriv = []
    for i,(poles,coeff) in enumerate(terms):
        lam = poles[0]**length
        if lam.imag<-.01:
            continue
        nonreal = lam.imag>.01
        group_deriv.append((i,nonreal))
        for j,pole in enumerate(poles):
            if not nonreal and pole.imag < -1.e-8:
                continue
            pair = abs(pole.imag)>1.e-8
            for t in range(coeff.shape[1]):
                for scalar in ([2.,2j] if pair else [1.]):
                    z.append(pole)
                    degree.append(t)
                    weights.append(scalar)
                    groups.append(i)
                    columns.append((i,j,t))
    z,degree,weights,groups = map(np.array,(z,degree,weights,groups))
    changes = np.zeros(len(terms),complex)
    taps = np.array([] if taps is None else taps)
    fixed = weights*(n[:,None]/256)**degree
    deriv = []
    for i,nonreal in group_deriv:
        deriv.append((groups==i).astype(complex))
        if nonreal:
            deriv.append((groups==i)*1j)
    differential = np.stack(deriv,axis=1)
    best = np.inf
    output = terms
    for it in range(7):
        poles = z*np.exp(changes[groups]/length)
        basis = fixed*poles**n[:,None]
        design = readouts[0]@basis.real
        echo = [op@basis.real for op in readouts[1:]]
        for val,arm in zip(taps,echo):
            design += val*arm
        linear = np.column_stack((design,-rhs[:,1:]))
        co = np.linalg.lstsq(linear,rhs[:,0],rcond=1.e-14)[0]
        values = co[:len(z)]
        residual = rhs[:,0]-linear@co
        err = np.linalg.norm(residual)
        if err < best:
            fit = [(u*np.exp(changes[i]/length),np.zeros_like(a,dtype=complex))
                   for i,(u,a) in enumerate(terms)]
            for (i,j,t),factor,x in zip(columns,weights,values):
                fit[i][1][j,t] += factor/abs(factor)*x
            for i,nonreal in group_deriv:
                poles,x = fit[i]
                if nonreal:
                    fit[i+1] = poles.conj(),x.conj()
                else:
                    opposite = np.argmin(abs(poles[:,None]-poles.conj()),axis=1)
                    x[poles.imag<-1.e-8] = x[opposite[poles.imag<-1.e-8]].conj()
            best = err
            output = fit
        elif err > best*1.2:
            break
        # Differentiate each exponential in log radius and phase, then
        # project away updates already accounted for by the linear fit.
        updated = (basis@(values[:,None]*differential)).real*(n[:,None]/length)
        jac = readouts[0]@updated
        for val,arm in zip(taps,readouts[1:]):
            jac += val*(arm@updated)
        jac = np.column_stack([jac]+[arm@values for arm in echo])
        jac -= linear@np.linalg.lstsq(linear,jac,rcond=1.e-14)[0]
        delta = np.linalg.lstsq(jac,residual,rcond=1.e-13)[0]
        if np.linalg.norm(delta)>0.02 or np.linalg.norm(delta)<1.e-15:
            break
        j = 0
        for i,nonreal in group_deriv:
            changes[i] += delta[j]
            j += 1
            if nonreal:
                changes[i] += 1j*delta[j]
                changes[i+1] = np.conj(changes[i])
                j += 1
        taps = taps+delta[j:]
    return output
