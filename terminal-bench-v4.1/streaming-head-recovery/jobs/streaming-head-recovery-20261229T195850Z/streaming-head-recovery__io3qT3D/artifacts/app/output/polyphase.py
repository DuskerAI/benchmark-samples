"""Recovery of confluent exponential sums measured by several meters."""
from itertools import combinations,product
from functools import lru_cache
from math import lcm
import numpy as np
import scipy.linalg as la


def roots_period(lam,L):
    phase = np.angle(lam) if lam.imag else (0. if lam.real>0 else np.pi)
    return np.exp((np.log(abs(lam))+1j*(phase+2*np.pi*np.arange(L)))/L)


@lru_cache(None)
def supports(L,width,kind):
    # A real multiplier needs a subset closed under conjugation.
    if kind==0:
        return np.array(list(combinations(range(L),width)),int).reshape(-1,width)
    flip = (-np.arange(L)-int(kind<0))%L
    single = np.flatnonzero(flip==np.arange(L))
    pairs = np.flatnonzero(flip>np.arange(L))
    sets = []
    for n in range(len(single)+1):
        if n>width or (width-n)%2:
            continue
        for ix in combinations(single,n):
            for js in combinations(pairs,(width-n)//2):
                sets.append(list(ix)+list(js)+[flip[j] for j in js])
    return np.array(sets,int).reshape(-1,width)


def kind(lam):
    return 0 if lam.imag else int(np.sign(lam.real))


def moments(record,z,key):
    # Aperture moments for the shift of a degree-at-most-two polynomial.
    h = np.array(record[key])
    t = record['first']+np.arange(len(h))
    V = h*z[:,None]**t
    return np.stack([V.sum(axis=1),V@(t/256),V@(t/256)**2])


def spectrum(y,threshold):
    # Shift invariance of a Hankel range includes Jordan chains, so
    # eigenvalue multiplicity recovers each surviving polynomial order.
    t = len(y)//2
    A = la.hankel(y[:t+1],y[t:])
    U,s,_ = np.linalg.svd(A,full_matrices=False)
    r = min(len(y)//5, np.sum(s>max(threshold,s[0]*2e-13)))
    if not r:
        return np.array([],dtype=complex)
    U = U[:,:r]
    return np.linalg.eigvals(np.linalg.lstsq(U[:-1],U[1:],rcond=None)[0])



def common_spectrum(clocks,L):
    # Interleave by residue modulo the full period. Each resulting
    # sequence sees at most 12 polynomial-exponential terms. Stack the
    # Hankel matrices to pool rank across clocks and across residues.
    seq = [np.array(c['samples'][j::(L//c['stride'])])
           for c in clocks for j in range(L//c['stride'])]
    lengths = sorted({len(y) for y in seq})
    best = (0,0)
    result = None
    for k in sorted({int(n*.66) for n in lengths}|{13,10,7}):
        if k<3 or k>max(lengths):
            continue
        A = np.hstack([la.hankel(y[:k],y[k-1:]) for y in seq if len(y)>=k])
        U,s,_ = np.linalg.svd(A,full_matrices=False)
        r = int(sum(s>3e-13*s[0]))
        if r>12 or r>=k or not r or (r,s[r-1]/s[0])<=best:
            continue
        Z = np.linalg.lstsq(U[:-1,:r],U[1:,:r],rcond=None)[0]
        y = np.linalg.eigvals(Z)
        groups = []
        while len(y):
            idx = abs(y-y[0])<.018
            v = np.mean(y[idx])
            if abs(v.imag)<1e-7:
                v = complex(v.real)
            groups.append((v,int(idx.sum())))
            y = y[~idx]
        if (len(groups)>4 or any(d>3 or abs(l)<.992**L-.002 or abs(l)>.9995**L+.002
                                for l,d in groups)):
            continue
        best = (r,s[r-1]/s[0])
        result = groups
    return result


def clock_groups(clocks,L):
    readings = [np.asarray(c['samples']) for c in clocks]
    largest = max(map(la.norm,readings))
    estimates = []
    for m,c in enumerate(clocks):
        a = L//c['stride']
        vals = spectrum(readings[m],largest*6e-13)
        for x in vals:
            estimates.append((m,x,x**a))
    # Group all the clock frequencies by their full-period multiplier.
    # Taking centroids also undoes the splitting of multiple roots.
    poles = np.array([t[2] for t in estimates],complex)
    labels = np.full(len(poles),-1)
    lam = []
    for j,y in enumerate(poles):
        if labels[j]>=0:
            continue
        hit = abs(poles-y)<.017
        labels[hit] = len(lam)
        a = poles[hit].mean()
        if abs(a.imag)<1e-7:
            a = complex(a.real)
        lam.append(a)
    lam = np.array(lam)
    order = []
    for m,c in enumerate(clocks):
        a = L//c['stride']
        R = [roots_period(x,a) for x in lam]
        deg = {}
        for (n,x,_),g in zip(estimates,labels):
            if n!=m:
                continue
            j = np.argmin(abs(R[g]-x))
            deg[g,j] = deg.get((g,j),0)+1
        order.append(deg)
    def fit(lam):
        coeff = []
        errors = []
        deriv = []
        for c,y,deg in zip(clocks,readings,order):
            if not deg:
                coeff.append({})
                errors.append(y)
                deriv.append(np.zeros((len(y),len(lam)),complex))
                continue
            d = c['stride']
            a = L//d
            t = np.arange(len(y))
            R = [roots_period(x,a) for x in lam]
            idx = [(g,j,l) for (g,j),p in deg.items() for l in range(p)]
            Y = np.column_stack([lam[g]**(t//a)*R[g][j]**(t%a)*(t*d/256)**l for g,j,l in idx])
            X = np.linalg.lstsq(Y,y,rcond=1e-14)[0]
            D = np.zeros((len(t),len(lam)),complex)
            co = {}
            for r,(g,j,l) in enumerate(idx):
                D[:,g] += Y[:,r]*X[r]*(t/a)
                co.setdefault((g,j),np.zeros(3,complex))[l]=X[r]
            D -= Y@np.linalg.lstsq(Y,D,rcond=1e-14)[0]
            errors.append(y-Y@X)
            deriv.append(D)
            coeff.append(co)
        return coeff, np.concatenate(errors),np.vstack(deriv)
    def refine(lam):
        real = lam.imag==0
        pair = abs(lam[:,None]-lam.conj()).argmin(axis=1)
        for _ in range(7):
            coeff,err,J = fit(lam)
            step = np.linalg.lstsq(J,err,rcond=1e-10)[0]
            if np.max(abs(step))>.01:
                break
            lam *= np.exp(step)
            lam = (lam+lam[pair].conj())*.5
            lam[real] = lam[real].real
            if la.norm(step)<1e-14:
                break
        coeff,err,J = fit(lam)
        return lam,coeff,la.norm(err)

    simple = order
    primary = lam
    common = common_spectrum(clocks,L)
    if common is not None:
        lam = np.array([z for z,d in common],complex)
        order = []
        modes = sum(d for z,d in common)
        for m,c in enumerate(clocks):
            a = L//c['stride']
            if a*modes+2<=len(readings[m]):
                deg = {(g,j):d for g,(z,d) in enumerate(common) for j in range(a)}
            else:
                R = [roots_period(x,a) for x in lam]
                deg = {}
                for n,x,l in estimates:
                    if n!=m:
                        continue
                    g = np.argmin(abs(l-lam))
                    j = np.argmin(abs(R[g]-x))
                    deg[g,j] = min(common[g][1],deg.get((g,j),0)+1)
            order.append(deg)
        v,coef,err = refine(lam)
        if err<largest*2e-9:
            # Remove invisible residue classes, including ones erased
            # exactly by cancellation in an individual instrument.
            for i,co in enumerate(coef):
                deg = {}
                for key,b in co.items():
                    ix = np.flatnonzero(abs(b)>5e-8)
                    if len(ix):
                        deg[key]=int(ix[-1]+1)
                order[i]=deg
            v,coef,err = refine(v)
            if err<largest*1e-10:
                return v,coef
    order = simple
    return refine(primary)[:2]


def meter_equations(clocks,width,L,lam,g,coef):
    z = roots_period(lam,L)
    indices = supports(L,width,kind(lam))
    # A singleton on a clock always survives, regardless of degree.
    # Every other unobserved alias class must be empty or a cancellation.
    As,Bs = [], []
    for m,c in enumerate(clocks):
        a = L//c['stride']
        j = np.arange(L)%a
        obs = np.zeros((a,3,len(clocks)),complex)
        for (h,i),p in coef[m].items():
            if h==g:
                obs[i,:,m]=p
        level = np.max(abs(obs[:,:,m]),axis=1)
        active = level>2e-7
        freq = j[indices]
        counts = np.zeros((len(freq),a),np.int16)
        np.add.at(counts,(np.arange(len(freq))[:,None],freq),1)
        indices = indices[np.all(np.where(active,counts>0,(counts!=1)|(level>1e-12)),axis=1)]
        F = np.zeros((a,3,L,3),complex)
        t = np.arange(L)
        u,v,w = moments(c,z,'aperture')
        for i in range(3):
            F[j,i,t,i] = u
        F[j,0,t,1] = v
        F[j,0,t,2] = w
        F[j,1,t,2] = 2*v
        As.append(F.reshape(3*a,L,3))
        Bs.append(obs.reshape(3*a,-1))
    A = np.concatenate(As)
    B = np.concatenate(Bs)
    return z,indices,A,B


def clock_supports(clocks,width,L,lam,g,coef):
    z,indices,A,B = meter_equations(clocks,width,L,lam,g,coef)
    # For fixed support all equations, including the unknown reciprocal
    # gains, are linear. Eliminate just the local coefficient triples.
    # The three diagonal blocks are identical, so solve in order of
    # descending degree, reusing the factorization on every order.
    out = []
    n = len(clocks)
    known = np.array([c['gain'] is not None for c in clocks])
    inv = np.array([1./c['gain'] if c['gain'] is not None else 0. for c in clocks])
    R = np.column_stack((np.eye(n)[:,~known],inv))
    bound = 3e-7*max(1.,la.norm(B))
    for start in range(0,len(indices),2048):
        sub = indices[start:start+2048]
        M = A[::3,:,0].T[sub].transpose(0,2,1)
        U,s,V = np.linalg.svd(M,full_matrices=False)
        ok = s[:,-1] > 2e-11*s[:,0]
        if not np.any(ok):
            continue
        sub,M = sub[ok],M[ok]
        P = V[ok].conj().transpose(0,2,1)@(U[ok]/s[ok,None,:]).conj().transpose(0,2,1)
        T = A[::3,:,1].T[sub].transpose(0,2,1)
        G = A[::3,:,2].T[sub].transpose(0,2,1)
        X2 = P@B[2::3]
        D1 = B[1::3]-2*(T@X2)
        X1 = P@D1
        D0 = B[::3]-T@X1-G@X2
        X0 = P@D0
        E = np.concatenate((M@X2-B[2::3],M@X1-D1,M@X0-D0),axis=1)
        E = np.concatenate((E.real,E.imag),axis=1)
        J = E@R
        _,sigma,W = np.linalg.svd(J,full_matrices=False)
        ok = sigma[:,-1]<bound
        # Each known meter is fixed, and every unknown has a nonzero
        # reciprocal gain. Reject candidates forcing a zero component.
        valid = np.sum(W**2*(sigma[:,:,None]<bound),axis=1)
        ok &= valid.min(axis=1)>1e-4
        for l in np.flatnonzero(ok):
            F = np.stack((X0[l],X1[l],X2[l]),axis=1).reshape(-1,n)
            if W.shape[1]==1 or sigma[l,-2]>bound:
                h = R@(W[l,-1]/W[l,-1,-1])
                if min(abs(h))<.495 or max(abs(h))>2.505:
                    continue
                a = np.max(abs(F@h).reshape(width,3),axis=1)
                if min(a)<.008 or max(a)>1.002:
                    continue
            out.append((np.linalg.qr(E[l],mode='r'),z[sub[l]],F))
    return out



def compatible(choices,clocks,inv):
    # In difficult alias patterns the local affine constraints can leave
    # many supports. A basis of the combined constraints needs at most
    # three groups, since at most three instrument gains are missing.
    if any(not x for x in choices):
        return
    if np.prod([len(c) for c in choices],dtype=float)<20000:
        yield from product(*choices)
        return
    n = len(inv)
    lost = np.where((inv==0)&np.array([la.norm(c['samples'])>1e-10 for c in clocks]))[0]
    m = len(lost)
    all_D = [np.stack([r[0] for r in c]) for c in choices]
    order = np.argsort(list(map(len,choices)))
    selected = {}
    def search(j,rank,E):
        if rank==m:
            h = inv.copy()
            if m:
                h[lost] = np.linalg.lstsq(E[:,lost],-E@h,rcond=1e-10)[0]
                if min(abs(h[lost]))<.498 or max(abs(h[lost]))>2.502:
                    return
            candidates = []
            for i,C in enumerate(choices):
                if i in selected:
                    candidates.append([selected[i]])
                    continue
                ok = np.where(np.linalg.norm(all_D[i]@h,axis=1)<2e-5)[0]
                if not len(ok):
                    return
                F = np.array([C[a][2] for a in ok])
                size = np.max(abs(F@h).reshape(len(ok),-1,3),axis=-1)
                valid = (size.min(axis=1)>.008)&(size.max(axis=1)<1.002)
                candidates.append([C[a] for a in ok[valid]])
                if not candidates[-1]:
                    return
            yield from product(*candidates)
        elif j<len(order):
            i = order[j]
            D = all_D[i]
            if E is not None:
                D = np.concatenate((np.broadcast_to(E,(len(D),*E.shape)),D),axis=1)
            s = np.linalg.svd(D[:,:,lost],compute_uv=False)
            ranks = np.sum(s>1e-8,axis=1)
            if np.any(ranks==rank):
                yield from search(j+1,rank,E)
            for a in np.flatnonzero(ranks>rank):
                selected[i] = choices[i][a]
                yield from search(j+1,ranks[a],D[a])
                del selected[i]
    yield from search(0,0,None)


def clocks_solve(cal):
    clocks = cal['clocks']
    L = lcm(*(c['stride'] for c in clocks))
    width = cal['width']
    lam,coef = clock_groups(clocks,L)
    G = [g for g,y in enumerate(lam) if y.imag>=0]
    known = np.array([c['gain'] is not None for c in clocks])
    inv = np.array([1./c['gain'] if c['gain'] is not None else 0. for c in clocks])
    choices = [clock_supports(clocks,width,L,lam[g],g,coef) for g in G]
    best = np.inf
    solution = None
    for selection in compatible(choices,clocks,inv):
        D = np.vstack([x[0] for x in selection])
        h = inv.copy()
        if not known.all():
            M = D[:,~known]
            active = la.norm(M,axis=0)>1e-10
            idx = np.flatnonzero(~known)[active]
            if len(idx):
                h[idx] = np.linalg.lstsq(D[:,idx],-D@h,rcond=1e-10)[0]
        err = la.norm(D@h)
        if err>best:
            continue
        score = err
        mag = abs(h[h!=0])
        score += max(0.,max(mag)-2.5000001,.4999999-min(mag))
        out = []
        for g,(_,z,F) in zip(G,selection):
            x = (F@h).reshape(-1,3)
            a = np.max(abs(x),axis=1)
            score += max(0.,np.max(a)-1.0000001,.0099999-np.min(a))
            out.append((lam[g],z,x))
        if score<best:
            solution,best,best_inv = out,score,h
    if solution:
        from polish import polish
        degs = [np.nonzero(np.max(abs(x),axis=0)>1e-7)[0][-1]+1 for _,z,x in solution]
        return polish(cal,solution,L,degs,best_inv)


def solve(cal,probes):
    if 'clocks' in cal:
        solution = clocks_solve(cal)
    else:
        from windows import window_solve
        solution = window_solve(cal)
    t = np.arange(1+max((p['end'] for p in probes),default=0))
    impulse = np.zeros(len(t))
    for lam,z,x in solution:
        V = t[:,None]/256
        pol = x[:,0]+V*(x[:,1]+V*x[:,2])
        impulse += (1 if not lam.imag else 2)*np.sum((z**t[:,None]*pol).real,axis=1)
    return [sum(a*impulse[p['end']-tick] for tick,a in p['events']) for p in probes]
