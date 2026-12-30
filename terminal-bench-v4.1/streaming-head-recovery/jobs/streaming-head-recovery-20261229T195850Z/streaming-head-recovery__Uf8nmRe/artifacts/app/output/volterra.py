"""Spatial tensor decomposition and temporal moment inversion."""
import itertools as it
from math import comb, factorial
import numpy as np
from algebra import svd, unit, solve, kernel, orth, square_cols, homogeneous, orthogonal_basis, diag_products


def undrift(bridge):
    # J times every recorded sheet must be symmetric. This determines
    # J = (I-D)(I+D)^-1 up to scale. det J = 1 and tr J > 0.
    _, d, _ = bridge.shape
    i, j = np.triu_indices(d, k=1)
    rows = np.einsum('il,taj->tijla', np.eye(d), bridge)
    J = kernel((rows[:, i, j] - rows[:, j, i]).reshape(-1, d*d), 1).reshape(d, d)
    J *= np.sign(np.trace(J)) / abs(np.linalg.det(J))**(1/d)
    inv = (np.eye(d)+J)*0.5
    M = inv @ bridge @ (inv @ np.linalg.inv(J)).T
    return (M+M.transpose(0, 2, 1))*0.5


def forms(coeff, d):
    """Packed rows of quadratic coefficients to symmetric matrices."""
    i, j = np.triu_indices(d)
    m = np.zeros((len(coeff), d, d))
    m[:, i, j] = coeff
    return (m + m.transpose(0, 2, 1)) * 0.5


def gram_det(a, b, c, x, y, z):
    """Coefficient tensor of a symmetric 3x3 determinant of quadratic forms."""
    def mul(A, B, C):
        return np.einsum('ij,kl,mn->ijklmn', A, B, C)
    return (mul(a,c,z) + 2*mul(b,x,y) - mul(c,x,x) - mul(a,y,y) - mul(b,b,z))


def bridge_constraints(sheets, inverse, h, d):
    # For a candidate line u, write v = packed(uu^T). Removing a term
    # from F drops rank exactly at weight 1/(v^T inverse v). The ratios
    # of all sheet weights to this weight are v^T inverse sheets.
    s = forms((inverse @ sheets).T, d)
    a,b,c,p,q,_,t,y = s[:8]
    # A pair of lanes makes a 3x3 Gram matrix singular for each choice
    # of the third feature (g * pilot projection, or a*p).
    equations = [(a,b,c,t,y,np.outer(h,h))]
    if len(s) == 9:
        equations.append((a,b,c,p,q,s[8]))
    return equations


def correct_lines(x, q, equations):
    # Projective Newton refinement of all real directions.
    scales = np.linalg.norm(q.reshape(len(q), x.shape[0]**2), axis=1)
    scales = np.concatenate((scales, [np.prod(np.linalg.norm([a,c,z], axis=(1,2)))
                                      for a,b,c,_,_,z in equations]))
    allq = np.array(list(q) + [m for equation in equations for m in equation])
    for _ in range(6):
        grad = 2 * (allq @ x)
        values = 0.5 * np.sum(grad * x, axis=1)
        rows, jac = list(values[:len(q)]), list(grad[:len(q)])
        for l in range(len(equations)):
            idx = len(q)+6*l
            a,b,c,u,v,w = values[idx:idx+6]
            cof = np.array([c*w-v*v,2*(u*v-b*w),a*w-u*u,2*(b*v-c*u),2*(b*u-a*v),a*c-b*b])
            rows.append(a*cof[0]+b*(u*v-b*w)+u*(b*v-c*u))
            jac.append(np.einsum('ik,ijk->jk', cof, grad[idx:idx+6]))
        J = np.array(jac)/scales[:,None,None]
        J = np.concatenate((J, x[None]),axis=0).transpose(2,0,1)
        e = np.vstack((np.array(rows)/scales[:,None], np.zeros(x.shape[1])))
        if np.max(abs(e)) < 3e-16:
            break
        dx = (np.linalg.pinv(J,rcond=1e-13) @ e.T[...,None])[...,0]
        x = unit(x - dx.T)
    return x


def direct_selection(u, F, M, h, r):
    """Resolve extra points when some quartic coefficients have cancelled."""
    i,j = np.triu_indices(len(u))
    v = u[i]*u[j]
    active = orth(F)
    c = active.shape[1]
    if c == r:
        return orthogonal_basis(v, F, r)
    # The directions actually in range(F) are precisely the active ones.
    idx = np.argsort(np.linalg.norm(v-active@(active.T@v),axis=0))
    bright, rest = idx[:c], idx[c:]
    S = v[:,bright]
    weight = np.zeros(r)
    weight[:c] = solve(square_cols(S), F.ravel())
    # Test the small number of missing columns by the third-order moments.
    # With time features [1,p], skew is the cross moment with g * (h.u).
    best = np.inf
    rv = v[:,idx[:r]]
    groups = list(it.combinations(rest, r-c))
    for start in range(0,len(groups),500):
        choices = np.asarray(groups[start:start+500])
        cols = np.hstack((np.tile(bright,(len(choices),1)), choices))
        mat = v.T[cols].transpose(0,2,1)
        co = np.linalg.pinv(mat,rcond=1e-11) @ M
        a,b,e,f,t,y = co.transpose(2,0,1)
        w = (h@u)[cols]**2*weight
        det = a*e-b*b
        err = det*w-e*t*t-a*y*y+2*b*t*y
        scale = 1+abs(det*w)+abs(e*t*t)+abs(a*y*y)+abs(2*b*t*y)
        # Also handle single lanes, whose first two features are dependent.
        single = abs(det)<1e-7
        correction = np.where(single, abs(w*a-t*t)+abs(b*t-a*y)+abs(e*b-a*f),0)
        errors = np.max((abs(err)+correction)/scale,axis=1)
        errors += np.max(abs(mat @ co - M),axis=(1,2))
        # If the moment identities permit more than one subset, also
        # enforce the physical bounds and the individual fourth totals.
        for k in np.argsort(errors):
            if errors[k] >= best or (errors[k] > 1e-6 and best < np.inf):
                break
            score = errors[k]
            for j0,(line,ht) in enumerate(zip(co[k],(h@u)[cols[k]])):
                if abs(ht)<.12-1e-6 or max(abs(line))<1e-8:
                    score += 1.
                    break
                if abs(line[0])<1e-9 and single[k,j0]:
                    score += 1.
                    break
                param = lanes(line,ht,False)
                w0,g0,p0,_ = param.T
                if (not np.all(np.isfinite(param)) or max(abs(p0))>.90001 or
                    max(abs(g0))>2.00001 or min(abs(g0))<.49999 or
                    max(abs(w0/g0**2))>3.00001 or min(abs(w0/g0**2))<.24999 or
                    (len(p0)==2 and p0[1]-p0[0]<.19999)):
                    score += 1.
                    break
                score += abs(w0@g0**2-weight[j0])/(1+abs(weight[j0]))
            if score < best:
                rv,best = mat[k],score
    return rv


def finite_spatial(F, M, h, r, bridge):
    d = len(h)
    i,j = np.triu_indices(d)
    span = orth(np.hstack((F,M)), r)
    q = forms(kernel(span.T).T, d)
    equations = []
    if bridge:
        inv = np.linalg.pinv(F, hermitian=True, rcond=1e-13)
        equations = bridge_constraints(M, inv, h, d)
    sextic = np.array([gram_det(*e) for e in equations])
    u = homogeneous(q, sextic)
    u = correct_lines(u, q, equations)
    v = u[i]*u[j]
    if v.shape[1] > r:
        if bridge:
            v = orthogonal_basis(v,F,r)
        else:
            v = direct_selection(u,F,M,h,r)
    mat = np.zeros((r,d,d))
    mat[:,i,j] = mat[:,j,i] = v.T
    return np.linalg.eigh(mat)[1][:,:,-1].T


def compounds(sheets, m):
    """Polynomial coefficient space of the order-m minors of a matrix pencil.

    Interpolate in the normalized symmetric power. The Cauchy-Binet
    expansion and spatial independence make the row space precisely the
    products of m distinct linear forms (the individual sheet weights).
    """
    rng = np.random.default_rng(437)
    d = len(sheets[0])
    powers = np.array(list(it.combinations_with_replacement(range(8), m)))
    count = len(powers)
    x = unit(rng.normal(size=(2*count, 8)),1)
    weights = np.array([np.sqrt(factorial(m)/np.prod([factorial(n) for n in np.bincount(p)]))
                        for p in powers])
    design = x[:, powers].prod(axis=2)*weights
    T = np.linalg.qr(rng.normal(size=(d,d)))[0]
    mat = (x @ (T @ sheets @ T.T).reshape(8,-1)).reshape(-1,d,d)
    rows = np.array(list(it.combinations(range(d),m)))
    a,b = np.triu_indices(len(rows))
    # Sample minors after a generic rotation to reduce intermediate size.
    l = comb(d+3,m)
    idx = rng.permutation(len(a))[:min(len(a),2*l+30)]
    ri,rj = rows[a[idx]], rows[b[idx]]
    minors = np.empty((len(x),len(idx)))
    for i in range(0,len(x),64):
        minors[i:i+64] = np.linalg.det(mat[i:i+64,ri[:,:,None],rj[:,None,:]])
    coeff = np.linalg.solve(design.T@design,design.T@minors)
    null = kernel(coeff.T, count-l) / weights[:,None]
    prev = np.array(list(it.combinations_with_replacement(range(8), m-1)))
    lookup = {tuple(p):i for i,p in enumerate(powers)}
    blocks = np.array([[lookup[tuple(sorted((*p,i)))] for p in prev] for i in range(8)])
    return null[blocks]


def refine_spatial(u, sheets):
    d,r = u.shape
    a = sheets.reshape(-1,d*d).T
    for _ in range(6):
        v = square_cols(u)
        inv = np.linalg.pinv(v)
        weights = inv @ a
        resid = a - v @ weights
        if np.linalg.norm(resid)<5e-15*np.linalg.norm(a):
            break
        jac = np.einsum('ia,jb->ijba',np.eye(d),u)
        jac = (jac+jac.transpose(1,0,2,3)).reshape(d*d,r*d)
        jac -= v @ (inv @ jac)
        jac = np.einsum('ija,js->isja',jac.reshape(d*d,r,d),weights).reshape(a.size,r*d)
        du = solve(jac,resid.ravel(),tol=1e-10).reshape(r,d).T
        u = unit(u+du)
    return u


def dark_spatial(sheets,r):
    # Combinations annihilating seven of the w's have rank m-1. Their
    # m-th powers form the entire kernel of the order-m compound pencil.
    d = r-3
    m = r-6
    # Change coordinates in the eight sheets to equilibrate the pencil.
    orig = sheets
    sheets = orth(sheets.reshape(8,-1).T,8).T.reshape(8,d,d)
    blocks = compounds(sheets,m)
    x = diag_products(blocks)
    mat = (x.T@sheets.reshape(8,-1)).reshape(-1,d,d)
    u,s,_ = svd(mat)
    # Refine the low rank combinations by zeroing the null-null block.
    for step in range(3):
        h = u[:,:,m-1:]
        deriv = (h[:,None].transpose(0,1,3,2) @ sheets @ h[:,None]).reshape(len(h),8,-1)
        dx = svd(deriv,full_matrices=False)[0][:,:,-1]
        mat = (dx@sheets.reshape(8,-1)).reshape(-1,d,d)
        u,s,_ = svd(mat)
    order = np.argsort(s[:,m-1]/s[:,m-2])
    bases = u[order,:,:m-1]
    # Any two of these small spatial subspaces intersect precisely on
    # their common lines. Repeated isolated intersections identify U.
    found = []
    # Each line occurs in C(r-1,m-2) of the subspaces. Count incidences
    # to reject near-intersections between unrelated subspaces.
    target = comb(r-1,m-2)
    for i,B in enumerate(bases):
        others = bases[i+1:]
        if len(others) == 0:
            break
        left,sv,_ = svd(B.T@others)
        select = (sv[:,0]>1-1e-11) & (sv[:,1]<1-1e-6)
        for col in left[select,:,0]:
            v = B @ col
            if found and np.max(abs(np.asarray(found)@v))>1-1e-7:
                continue
            support = np.linalg.norm(v @ bases,axis=1)>1-1e-9
            if np.sum(support) >= target * 0.5:
                U = bases[support].transpose(1,0,2).reshape(d,-1)
                v = np.linalg.eigh(U@U.T)[1][:,-1]
                if not found or np.max(abs(np.asarray(found)@v))<1-1e-7:
                    found.append(v)
        if len(found)>=r:
            break
    return refine_spatial(np.array(found[:r]).T,orig)


def unpack(c):
    d,r = c['d'],c['r']
    h = np.asarray(c['pilot'])
    i,j = np.triu_indices(d)
    table = dict(zip(it.combinations_with_replacement(range(d),4),c['quartic']))
    F = np.array([[table[tuple(sorted((a,b,s,t)))] for s,t in zip(i,j)] for a,b in zip(i,j)])
    bridge = 'bridge' in c
    if bridge:
        sheets = undrift(np.asarray(c['bridge']))
        M = sheets[:,i,j].T
    else:
        M = np.asarray(c['curvature']+c['skew']).T
    if bridge and np.linalg.norm(F)<1e-10:
        u = dark_spatial(sheets,r)
    else:
        u = finite_spatial(F,M,h,r,bridge)
    moments = solve(u[i]*u[j],M)
    return u,moments,h@u,F,M


def lanes(m,h,bridge):
    if not bridge:
        a,b,c,f,t,y = m
        if abs(a*c-b*b)<1e-7:
            return np.array([[a, t/(h*a), b/a, 0.]])
        # Two-atom Prony inversion in the pole variable.
        prod,neg_sum = solve(np.array([[a,b],[b,c]]),[-c,-f])
        poles = np.sort(np.roots([1,neg_sum,prod]).real)
        taps = np.zeros(2)
        V = np.array([np.ones(2),poles])
        w = solve(V,[a,b])
    else:
        a,b,c,s,l,z,t,y = m[:8]
        # Reconstruct the third moment in the a=p+f variable by
        # interpolating a as an affine function of p under weights b*g^2*a.
        k = np.array([c,l])
        m3 = k @ np.linalg.solve([[b,s],[s,z]],k)
        prod,neg_sum = np.linalg.solve([[a,b],[b,c]],[-c,-m3])
        impulse = np.sort(np.roots([1,neg_sum,prod]).real)
        V = np.array([np.ones(2),impulse])
        w = solve(V,[a,b])
        poles = solve(V,[s,l])/(w*impulse)
        taps = impulse-poles
    gains = solve(V,[t,y])/(w*h)
    return np.stack((w,gains,poles,taps),axis=1)


def polish(u, params, bridge, F, M, h):
    """Refit the actual calibration with a common set of physical lanes.

    Subtraction and individual temporal inversions divide by moments
    which can be small. Joint corrections use the measured sums directly.
    """
    d,r = u.shape
    i,j = np.triu_indices(d)
    cols = np.repeat(np.arange(r),[len(x) for x in params])
    A = np.vstack(params)
    if bridge:
        A[:,3] += A[:,2]
    else:
        A = A[:,:3]
    z = np.r_[u.ravel(),A.ravel()]
    target = np.r_[F.ravel(),M.ravel(),np.ones(r)]
    def model(x):
        U = x[:,:d*r].reshape(-1,d,r)
        v = U[:,i]*U[:,j]
        lanes = x[:,d*r:].reshape(len(x),len(cols),-1)
        w,g,p = lanes[:,:,:3].transpose(2,0,1)
        t = g*(h@U)[:,cols]
        if bridge:
            a = lanes[:,:,3]
            features = [w,w*a,w*a*a,w*a*p,w*a*a*p,w*a*p*p,w*t,w*a*t]
            if M.shape[1]==9:
                features.append(w*a*a*p*p)
        else:
            features = [w,w*p,w*p*p,w*p*p*p,w*t,w*p*t]
        sp = v[:,:,cols]
        F0 = (sp*(w*g*g)[:,None,:]) @ sp.transpose(0,2,1)
        M0 = sp @ np.stack(features,axis=2)
        return np.hstack((F0.reshape(len(x),-1),M0.reshape(len(x),-1),(U*U).sum(axis=1)))
    for _ in range(5):
        resid = target-model(z[None])[0]
        if np.linalg.norm(resid)<1e-15*np.linalg.norm(target):
            break
        # Complex step gives all columns of the analytic Jacobian at once.
        J = model(z+1e-16j*np.eye(len(z))).imag.T*1e16
        delta = solve(J,resid,tol=1e-12)
        if np.linalg.norm(delta)>0.2:
            break
        z += delta
        if np.linalg.norm(delta)<2e-13:
            break
    result = z[:d*r].reshape(d,r)
    w,g,p = z[d*r:].reshape(len(cols),-1).T[:3]
    f = z[d*r:].reshape(len(cols),-1)[:,3]-p if bridge else np.zeros_like(p)
    return result[:,cols],w,g,p,f


def predict(c,probes):
    u,moments,h,F,M = unpack(c)
    bridge = 'bridge' in c
    params = [lanes(m,hi,bridge) for m,hi in zip(moments,h)]
    U,w,g,p,f = polish(u,params,bridge,F,M,np.asarray(c['pilot']))
    b = w/(g*g)
    inputs = U*g
    lag = np.arange(64)[:,None]
    coeff = p**lag + np.where(lag>0, f * p**np.maximum(0,lag-1), 0.)
    out = []
    for frames in probes:
        z = np.sum((np.array(frames)[::-1] @ inputs)*coeff[:len(frames)],axis=0)
        out.append(b@(np.tanh(0.5+z)-np.tanh(0.5)))
    return out
