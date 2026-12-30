"""Spatial and temporal factorization of the Volterra calibrations."""
from itertools import combinations, combinations_with_replacement
import math
import numpy as np
import scipy.linalg as la
from algebra import solve, kernel, norm, unit, prolong, points, orthogonal_basis


def unpack(d, values, order):
    lookup = {t:i for i,t in enumerate(combinations_with_replacement(range(d), order))}
    idx = [lookup[tuple(sorted(t))] for t in np.ndindex((d,)*order)]
    return np.asarray(values)[...,idx]


def undrift(readings):
    # J=(I-D)(I+D)^-1 symmetrizes all observations on the left.
    k,d,_ = readings.shape
    i,j = np.triu_indices(d,1)
    eye = np.eye(d)
    mat = (eye[i,None,:,None]*readings[:,:,j].transpose(2,0,1)[:,:,None,:]
           - eye[j,None,:,None]*readings[:,:,i].transpose(2,0,1)[:,:,None,:])
    J = kernel(mat.reshape(-1,d*d),1).reshape(d,d)
    J *= np.sign(np.trace(J))/abs(np.linalg.det(J))**(1/d)
    a = (eye+J)/2
    b = (eye+np.linalg.inv(J))/2
    m = a@readings@b.T
    return ((m+m.transpose(0,2,1))/2).reshape(k,-1).T


def squares(u):
    return np.einsum('ih,jh->ijh',u,u).reshape(u.shape[0]**2,-1)


def sextic_terms(k):
    # The first 3 sheets give the two-by-two moment matrix of (1,a).
    # On two lanes every scalar is in their span. Its squared norm is
    # a Schur complement, yielding one sextic for g and one for a*p.
    out = []
    for m,l,z in [(6,7,-1),(3,4,8)][:k]:
        out.append([(1,2,m,m),(-2,1,m,l),(1,0,l,l),(-1,0,2,z),(1,1,1,z)])
    return out


def refine_points(x, comp, forms, terms):
    """Newton iteration on the projective quadrics and optional sextics."""
    d = x.shape[0]
    for y in x.T:
        for _ in range(9):
            deriv = list(2 * (comp @ y))
            residual = list((comp @ y) @ y)
            if terms:
                df = 2*(forms @ y)
                v = df @ y / 2
                for eq in terms:
                    residual.append(sum(a*v[i]*v[j]*v[l] for a,i,j,l in eq))
                    deriv.append(sum(a*(v[i]*v[j]*df[l] + v[j]*v[l]*df[i] + v[i]*v[l]*df[j])
                                     for a,i,j,l in eq))
            jac = np.vstack(deriv+[y])
            scale = np.maximum(norm(jac,1),1.e-40)
            update = solve(jac/scale[:,None], np.r_[residual,0]/scale)
            y[:] = unit(y-update)
            if norm(update)<2.e-14:
                break
    return x


def intersection(space, d, forms=None):
    """Symmetric rank-one intersection, optionally cut by extra sextics."""
    r = space.shape[1]
    k = len(forms)-8 if forms is not None else 0
    terms = sextic_terms(k)
    # Remove the skew complement, which vanishes identically.
    i,j = np.triu_indices(d)
    embed = np.zeros((d,d,len(i)))
    embed[i,j,np.arange(len(i))] = embed[j,i,np.arange(len(i))] = 1
    embed = unit(embed.reshape(d*d,-1))
    comp = (embed @ kernel(space.T@embed, len(i)-r)).T.reshape(-1,d,d)
    maps = [np.eye(d).reshape(d,1,d), space.reshape(d,d,r)]
    if k:
        # The Hilbert series of the given complete intersection.
        series = np.ones(1,dtype=int)
        for deg in [2]*(d-1-k)+[6]*k:
            series = np.convolve(series, np.ones(deg,dtype=int))
        sizes = series.cumsum()
    for degree in range(3, d+4*k+3):
        size = None
        if k:
            size = sizes[min(degree,len(sizes)-1)]
            if degree == 6:
                size += k
        b = prolong(maps[-1],size)
        maps.append(b)
        if degree == 6 and k:
            # Multiplication by a quadratic is two tensor restrictions
            # contracted with the matrix of the form.
            parts = [np.einsum('zij,iah,jhb->zab', forms, maps[t], maps[t+1],
                               optimize=True) for t in (0,2,4)]
            a,c,e = parts
            cut = np.vstack([sum(s*a[i]@c[j]@e[l] for s,i,j,l in eq) for eq in terms])
            maps[-1] = b = b @ kernel(unit(cut,1),size-k)
        if b.shape[1] == b.shape[2] and (not k or degree >= len(sizes)):
            x,_ = points(b,real_tol=.001)
            if x.shape[1] >= r:
                break
    return refine_points(x,comp,forms,terms)


def ordinary_lanes(u, coeff):
    m0,m1,m2,m3,t0,t1 = coeff
    if abs(m0*m2-m1*m1) < 1.e-8:
        p = np.array([m1/m0])
        weights = np.array([m0])
        g = np.array([t0/m0])
    else:
        p,weights = two_atoms(m0,m1,m2,m3)
        g = np.array([p[1]*t0-t1, t1-p[0]*t0]) / ((p[1]-p[0])*weights)
    return [(u,gi,w/gi**2,pi,pi) for gi,w,pi in zip(g,weights,p)]


def two_atoms(m0,m1,m2,m3):
    # Two-point moments satisfy a second-order linear recurrence.
    minus_product,total = np.linalg.solve([[m0,m1],[m1,m2]],[m2,m3])
    gap = np.sqrt(max(total**2 + 4*minus_product,0))
    poles = np.array([total-gap,total+gap])/2
    w = np.array([poles[1]*m0-m1,m1-poles[0]*m0])/gap
    return poles,w


def bridge_lanes(u, c):
    m0,m1,m2,m3,m4,m5,t0,t1 = c[:8]
    # Write a*p=alpha+beta*a. Then C(0,3) determines the -1 moment.
    alpha,beta = np.linalg.solve([[m0,m1],[m1,m2]],[m3,m4])
    mm = (m5-2*alpha*beta*m0-beta**2*m1)/alpha**2
    a,w = two_atoms(mm,m0,m1,m2)
    p = beta+alpha/a
    weights = w*a
    g = np.array([a[1]*t0-t1,t1-a[0]*t0]) / ((a[1]-a[0])*weights)
    return [(u,gi,wi/gi**2,pi,ai) for gi,wi,pi,ai in zip(g,weights,p,a)]


def missing_directions(f, m, x, pilot, r, rank):
    """Try up to three dark lines in a finite direct intersection."""
    xx = squares(x)
    active = la.svd(f)[0][:,:rank]
    residual = norm(xx - active@(active.T@xx),0)
    lit = np.argsort(residual)[:rank]
    rest = np.argsort(residual)[rank:]
    base = xx[:,lit]
    fourth = np.sum(solve(base,f)*solve(base,np.eye(len(f))),axis=1)
    fourth = np.r_[fourth,np.zeros(r-rank)]
    best = np.inf
    bestidx = None
    for pos in combinations(rest,r-rank):
        idx = np.r_[lit, list(pos)].astype(int)
        proj = pilot @ x[:,idx]
        if np.min(abs(proj)) < .11999:
            continue
        coeff = solve(xx[:,idx],m)
        coeff[:,4:] /= proj[:,None]
        a,b,c,_,t,w = coeff.T
        err = (a*c-b*b)*fourth - (c*t*t-2*b*t*w+a*w*w)
        score = norm(err/(1+abs(c*t*t)+abs(a*w*w)))
        # In a cancellation, several choices can satisfy the determinant
        # test identically. Check their actual one- or two-lane laws.
        if score < 1.e-4:
            valid = True
            with np.errstate(divide="ignore",invalid="ignore",over="ignore"):
                for j,values in enumerate(coeff):
                    lanes = ordinary_lanes(x[:,idx[j]],values)
                    _,gg,bb,pp,_ = map(np.asarray,zip(*lanes))
                    if not (np.all((abs(gg)>=.49999)&(abs(gg)<=2.00001))
                            and np.all((abs(bb)>=.24999)&(abs(bb)<=3.00001))
                            and np.all(abs(pp)<=.90001)
                            and (len(pp)==1 or abs(pp[1]-pp[0])>=.19999)):
                        valid = False
                        break
                    recovered = [sum(bb*gg**2*pp**t) for t in range(4)]
                    recovered += [sum(bb*gg**3*pp**t) for t in range(2)]
                    if (norm(recovered-values)>1.e-5
                            or abs(sum(bb*gg**4)-fourth[j])>1.e-5):
                        valid = False
                        break
            if valid:
                return x[:,idx]
            score += .01
        if score < best:
            best = score
            bestidx = idx
    return x[:,bestidx]


def finite(f, m, d, r, pilot, bridge):
    u,s,_ = la.svd(f)
    rank = np.count_nonzero(s>s[0]*1.e-10)
    if bridge:
        rank = r
        space = u[:,:r]
        forms = np.vstack((solve(f,m).T,np.outer(pilot,pilot).ravel())).reshape(-1,d,d)
    else:
        space = la.svd(np.column_stack((f,m)),full_matrices=False)[0][:,:r]
        forms = None
    x = intersection(space,d,forms)
    if x.shape[1]==r:
        return x
    if rank<r:
        return missing_directions(f,m,x,pilot,r,rank)
    # Orthogonality in the inverse fourth-moment metric selects the basis.
    sq = squares(x)
    selected = orthogonal_basis(la.pinvh(f,rtol=1.e-11),sq,r)
    return x[:,np.argmax(selected.T@sq,axis=1)]


def compounds(sheets,m):
    """Coefficients of all order-m minors of a pencil of eight sheets."""
    d,_,k = sheets.shape
    prev = np.ones((1,1,1))
    rows = [()]
    mon = [()]
    for order in range(1,m+1):
        tuples = list(combinations(range(d),order))
        powers = list(combinations_with_replacement(range(k),order))
        rowid = {a:i for i,a in enumerate(rows)}
        monid = {a:i for i,a in enumerate(powers)}
        cols = np.array(tuples)
        first = cols[:,0]
        tails = [rowid[s[1:]] for s in tuples]
        result = np.zeros((len(tuples),len(tuples),len(powers)))
        # Laplace expansion in the first row. Multiply each minor by a
        # linear form, accumulating monomials with their multiplicities.
        pp = prev[tails]
        for j in range(order):
            ids = [rowid[s[:j]+s[j+1:]] for s in tuples]
            p = pp[:,ids]
            a = sheets[first[:,None],cols[:,j]]
            for i in range(k):
                targets = [monid[tuple(sorted(s+(i,)))] for s in mon]
                result[:,:,targets] += ((-1)**j*a[:,:,i,None])*p
        prev, rows, mon = result, tuples, powers
    i,j = np.triu_indices(len(rows))
    return prev[i,j], mon


def dark(m,d,r):
    # A contraction loses seven terms iff all (r-6)-minors vanish.
    # The null space in degree r-6 consists of the Veronese images of
    # all such contractions. Its dimension equals that of degree r-7.
    order = r-6
    num = math.comb(r,7)
    whitened = la.orth(m).reshape(d,d,8)
    c,mon = compounds(whitened,order)
    ids = {a:i for i,a in enumerate(mon)}
    lifts = kernel(c/np.maximum(norm(c,1)[:,None],1.e-100),num)
    restrict = [[ids[tuple(sorted(s+(i,)))] for s in
                 combinations_with_replacement(range(8),order-1)] for i in range(8)]
    y,_ = points(lifts[restrict], real_tol=.002)
    pencil = np.einsum('ijk,kl->lij',whitened,y)
    us,sv,_ = np.linalg.svd(pencil)
    t = order-1
    spaces = us[:,:,:t]
    # Two surviving sets sharing just one term intersect in its line.
    # Vote with all recovered spaces to suppress unstable intersections.
    found = []
    for i in np.argsort(-sv[:,t-1])[:60]:
        a = spaces[i]
        u,s,_ = np.linalg.svd(a.T@spaces)
        ids = (s[:,0] > 1-1.e-6) & (s[:,1]<1-1.e-5)
        if not np.any(ids):
            continue
        candidates = a@u[ids,:,0].T
        votes = (norm(spaces.transpose(0,2,1)@candidates,axis=1)>1-1.e-7).sum(axis=0)
        for j in np.argsort(-votes):
            direction = candidates[:,j]
            if votes[j] >= math.comb(r-1,t-1)*.6 and all(
                    abs(old@direction)<1-1.e-6 for old in found):
                found.append(direction)
                if len(found)==r:
                    return np.stack(found,axis=1)
    return np.stack(found,axis=1)


def polish(x, m, f):
    """Jointly refine the spatial directions and all sheet coefficients."""
    d,r = x.shape
    z = squares(x)
    w = solve(z,m)
    use_fourth = norm(f)>1.e-9
    if use_fourth:
        a = solve(squares(z),f.ravel())
    for _ in range(4):
        z = squares(x)
        dz = np.einsum('ik,jr->ijkr',np.eye(d),x)
        dz = (dz+dz.swapaxes(0,1)).reshape(d*d,d,r)
        jac = np.einsum('ikr,rj->ijkr',dz,w).reshape(m.size,d*r)
        jac = np.hstack((jac,np.kron(z,np.eye(m.shape[1]))))
        err = (m-z@w).ravel()
        if use_fourth:
            fq = np.einsum('ikr,jr,r->ijkr',dz,z,a)
            fq = (fq+fq.swapaxes(0,1)).reshape(f.size,d*r)
            jac = np.block([[jac,np.zeros((m.size,r))],
                            [fq,np.zeros((f.size,w.size)),squares(z)]])
            err = np.r_[err,(f-(z*a)@z.T).ravel()]
        step = la.lstsq(jac,err,cond=1.e-11,lapack_driver='gelsy')[0]
        x += step[:x.size].reshape(x.shape)
        w += step[x.size:x.size+w.size].reshape(w.shape)
        if use_fourth:
            a += step[-r:]
        if norm(step)<1.e-13:
            break
    return unit(x)


def polish_bridge(x, m, f, pilot):
    """Fit the two-lane Schur identities together with the physical sheets.

    This also refines directions when the rank-one intersection is
    positive-dimensional before the two-lane identities are imposed.
    """
    d,r = x.shape
    z = squares(x)
    w = solve(z,m[:,:8])
    # The free variables of one line are u and its first eight sheet
    # coefficients. Using complex-step differentiation on the small
    # per-line expressions avoids differencing the summed readings.
    def contributions(y):
        t = y[:d]
        q = y[d:]
        h = pilot @ t
        a,b,c,x1,x2,_,t1,t2 = q
        det = a*c-b*b
        fourth = (c*t1*t1-2*b*t1*t2+a*t2*t2)/(det*h*h)
        if m.shape[1]==9:
            ninth = (c*x1*x1-2*b*x1*x2+a*x2*x2)/det
            q = np.vstack((q,ninth))
        v = squares(t)
        return np.vstack((squares(v)*fourth,np.einsum('ir,jr->ijr',v,q).reshape(m.size,r)))
    target = np.r_[f.ravel(),m.ravel()]
    y = np.vstack((x,w.T))
    for _ in range(10):
        err = target-contributions(y).sum(axis=1)
        jac = []
        for i in range(d+8):
            trial = y.astype(complex)
            trial[i] += 1.e-20j
            jac.append(contributions(trial).imag*1.e20)
        delta = la.lstsq(np.hstack(jac),err,cond=1.e-12,lapack_driver='gelsy')[0].reshape(y.shape)
        for step in (1.,.5,.2,.05,.01):
            new = y+step*delta
            if norm(target-contributions(new).sum(axis=1)) < norm(err):
                y = new
                break
        else:
            break
        if norm(delta)<1.e-13:
            break
    return unit(y[:d])


def recover(cal):
    d,r = cal['d'],cal['r']
    pilot = np.asarray(cal['pilot'])
    f = unpack(d,cal['quartic'],4).reshape(d*d,d*d)
    bridge = 'bridge' in cal
    if bridge:
        m = undrift(np.array(cal['bridge']))
    else:
        m = unpack(d,list(cal['curvature'])+list(cal['skew']),2).T
    if bridge and norm(f)<1.e-9:
        x = dark(m,d,r)
    else:
        x = finite(f,m,d,r,pilot,bridge)
    x = polish(x,m,f)
    if bridge and norm(f)>1.e-9:
        x = polish_bridge(x,m,f,pilot)
    coeff = solve(squares(x),m)
    col = 6 if bridge else 4
    coeff[:,col:col+2] /= (pilot@x)[:,None]
    lanes = []
    for u,c in zip(x.T,coeff):
        lanes.extend(bridge_lanes(u,c) if bridge else ordinary_lanes(u,c))
    return lanes


def predict(cal, probes):
    u,g,b,p,a = map(np.array,zip(*recover(cal)))
    # A reversed impulse response handles both a nonzero delay tap and
    # all-zero frames, and resets the state for every probe.
    weights = np.vstack((np.ones_like(g),a*p**np.arange(63)[:,None]))*g
    coeffs = weights[:,:,None]*u
    for frames in probes:
        z = np.einsum('td,thd->h',np.asarray(frames)[::-1],coeffs[:len(frames)])
        yield (np.tanh(.5+z)-np.tanh(.5))@b
