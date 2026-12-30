"""Recover the two types of merged attention bank."""
from itertools import combinations, product
import math
import numpy as np
import scipy.linalg as la
from algebra import kernel, prolong, points, rank_one, orthogonal_basis, norm, solve, unit


def polarization(d):
    pairs = np.triu_indices(d)
    p = np.zeros((d, d, len(pairs[0])))
    idx = {}
    for h, (i,j) in enumerate(zip(*pairs)):
        idx[i,j] = h
        p[i,j,h] = p[j,i,h] = 1
    for i,j in combinations(range(d), 2):
        part = (p[i,j] - p[i,i] - p[j,j]) / 2
        p[i,j] = p[j,i] = part
    return p


def slices(cal):
    q, k, v = cal['shape']
    first = np.asarray(cal['slope']).reshape(q*k, v).T * 4.5
    # The second derivative is 2/27. Separate polarization of the
    # queries and keys gives a full square because every W has rank one.
    second = np.einsum('ija,klb,abv->vikjl', polarization(q), polarization(k),
                       cal['curvature'], optimize=True) * 13.5
    return first, second.reshape(v, q*k, q*k)


def independent_groups(first, second, h):
    v, n = first.shape
    u = la.svd(np.hstack(second), full_matrices=False)[0][:,:h]
    m = u.T @ second @ u
    # Whiten the stacked arrays before the pencil solve. This avoids
    # squaring the condition number of a nearly dense family of heads.
    m = np.linalg.qr(m.reshape(v*h,h))[0].reshape(v,h,h)
    rng = np.random.default_rng(8739)
    axes = unit(rng.normal(size=(20, v)), 1)
    pencils = np.einsum('iv,vjk->ijk', axes, m)
    den = pencils[np.argmin(np.linalg.cond(pencils[:-1]))]
    vals, vec = la.eig(pencils[-1], den)
    # Dual coordinates separate all nonproportional gains. Group by the
    # actual gain direction to keep close pencil eigenvalues separate.
    gain = np.einsum('vij,jh->vih', m, vec)
    keys = unit(np.einsum('vih,ih->vh', gain, (den @ vec).conj()).real)
    left = np.ones(h, dtype=bool)
    while np.any(left):
        c = keys[:, np.argmax(left)]
        group = norm(keys - c[:,None] * (c @ keys), axis=0) < 2.e-7
        group &= left
        left[group] = False
        size = group.sum()
        span = den @ vec[:,group]
        real_span = np.hstack((span.real, span.imag))
        s = u @ la.svd(real_span, full_matrices=False)[0][:,:size]
        yield c, s
        if size == 0:
            raise ValueError("Degenerate gain direction")


def gain_lines(second):
    # A rank-one array (M_j x)_j must have a gain direction as its
    # first factor. Repeated gains retain an entire space of x's.
    v, n, _ = second.shape
    b = la.orth(second.reshape(v*n, n)).reshape(v, n, n)
    for degree in range(2, 7):
        b = prolong(b)
        if degree >= 4 and b.shape[1] == b.shape[2]:
            break
    dirs, _ = points(b)
    lines = []
    for c in dirs.T:
        if not any(norm(c-t*(c@t)) < 2.e-7 for t in lines):
            lines.append(c)
    return np.array(lines)


def dependent_groups(first, second, h):
    """Isolate each group using two contractions with a shared omission."""
    v, n = first.shape
    lines = gain_lines(second)
    g = len(lines)
    for i, c in enumerate(lines):
        others = np.delete(lines, i, axis=0)
        # Both contractions kill at least one common group. Consequently
        # all remaining columns are independent, and only the target
        # occurs in both ranges.
        axes = []
        for keep in (others[:v-1], others[-(v-1):]):
            a = kernel(keep, 1)[:,0]
            axes.append(a/(a@c))
        m1, m2 = np.einsum('ij,jkl->ikl', axes, second)
        u1 = la.orth(m1, rcond=1.e-9)
        u2 = la.orth(m2, rcond=1.e-9)
        uu, sv, _ = la.svd(u1.T @ u2, full_matrices=False)
        yield c, u1 @ uu[:, sv > 1 - 1.e-10]


def polish_direct(cal, mats, gains):
    q,k,v = cal['shape']
    h = len(mats)
    mat = mats.reshape(-1,q,k)
    u,s,w = np.linalg.svd(mat, full_matrices=False)
    x = u[:,:,0]*np.sqrt(s[:,:1])
    y = w[:,0,:]*np.sqrt(s[:,:1])
    def drives(d):
        i,j = np.triu_indices(d)
        return np.eye(d)[i] + (i!=j)[:,None]*np.eye(d)[j]
    inputs = [(np.eye(q), np.eye(k), np.array(cal['slope'])*4.5),
              (drives(q), drives(k), np.array(cal['curvature'])*13.5)]
    for _ in range(3):
        parts = []
        residual = []
        for degree,(a,b,target) in enumerate(inputs,1):
            qx, ky = a @ x.T, b @ y.T
            logits = qx[:,None,:]*ky[None,:,:]
            values = logits ** degree
            deriv = degree * logits**(degree-1)
            residual.append((target - values@gains).ravel())
            jx = np.einsum('ijh,ia,jh,hv->ijvha', deriv,a,ky,gains)
            jy = np.einsum('ijh,jb,ih,hv->ijvhb', deriv,b,qx,gains)
            jg = np.einsum('ijh,vl->ijvhl', values,np.eye(v))
            parts.append(np.concatenate([jx,jy,jg],axis=-1).reshape(target.size,-1))
        step = la.lstsq(np.vstack(parts), np.hstack(residual), cond=2.e-10,
                        lapack_driver='gelsy')[0].reshape(h,-1)
        if norm(step) > 1.e-3:
            break
        x += step[:,:q]
        y += step[:,q:q+k]
        gains += step[:,q+k:]
        if norm(step) < 1.e-13:
            break
    return (x[:,:,None]*y[:,None,:]).reshape(h,-1), gains


def direct(cal):
    q, k, v = cal['shape']
    h = cal['heads']
    first, second = slices(cal)
    if h <= q*k:
        groups = list(independent_groups(first, second, h))
    else:
        groups = list(dependent_groups(first, second, h))

    # A joint linear solve with the gain factor attached is nonsingular
    # even when there are more heads than flattened matrix coordinates.
    left = np.hstack([np.outer(c, s.ravel()).reshape(v*q*k, -1) for c,s in groups])
    rows = solve(left, second.reshape(v*q*k, q*k))
    blocks = []
    start = 0
    for c,s in groups:
        r = s.shape[1]
        mat = s @ rows[start:start+r]
        start += r
        if r > 1:
            choices = rank_one(s.reshape(q,k,r))
            directions = orthogonal_basis(la.pinvh((mat+mat.T)/2, rtol=1.e-11), choices, r)
        else:
            directions = s
        blocks.extend((c, x) for x in directions.T)
    dirs = np.array([x for c,x in blocks])
    gains = np.array([c for c,x in blocks])
    # The ratio of second to first order fixes the head scale, including sign.
    design = np.einsum('hi,hj->ijh', gains, dirs).reshape(-1,h)
    t1 = solve(design, first.ravel())
    t2 = np.einsum('ij,ji->i', solve(design, second.reshape(-1,q*k)), dirs.T)
    return polish_direct(cal, dirs * (t2/t1)[:,None], gains * (t1*t1/t2)[:,None])


def panel_directions(panel, h):
    n = h-2
    r = h + panel['pilot']
    d = n - panel['loss']
    i, j = np.triu_indices(n)
    i, j = i[i < d], j[i < d]
    t = np.zeros((n,n,3))
    t[i,j] = t[j,i] = panel['bridge']
    # Flatten the tensor using cross products with the pickup vector.
    # The fully logged rows already have the full rank 2r, even with loss.
    a,b,c = np.moveaxis(t[:d], 2, 0)
    z = np.zeros_like(a)
    skew = np.block([[z,-c,b], [c,z,-a], [-b,a,z]])
    maps = kernel(skew, 3*n - 2*r).reshape(3,n,-1).transpose(0,2,1)
    # Maps evaluated on one head must all point along its pickup.
    candidates = rank_one(maps)
    x = unit(solve(maps.reshape(-1,n), candidates))
    pickups = solve(x[i]*x[j], t[i,j])
    active = np.argsort(-norm(pickups, 1))[:r]
    return x[:,active]


def polish_panel(panel, z, law):
    """Polish projected directions with the encoder equations included."""
    n,r = z.shape
    h = law.shape[1]
    i, j = np.triu_indices(n)
    i,j = i[i<n-panel['loss']], j[i<n-panel['loss']]
    data = np.asarray(panel['bridge'])
    data = data / norm(data)
    z = z.copy()
    z[:,:h] *= np.sqrt(h)/norm(z[:,:h])
    pickup = solve(z[i]*z[j], data)
    enc = np.zeros((r,2))
    enc[:h] = law.T
    constraint = np.kron(np.eye(n), enc.T)
    ids = np.eye(n)
    for _ in range(3):
        pairs = z[i]*z[j]
        err = np.r_[(data - pairs@pickup).ravel(), -(z@enc).ravel()]
        dz = ids[i,:,None]*z[j,None,:] + ids[j,:,None]*z[i,None,:]
        jac = np.zeros((len(err), n*r+r*3))
        jac[:-2*n,:n*r] = np.einsum('ilr,rk->iklr', dz,pickup).reshape(-1,n*r)
        jac[:-2*n,n*r:] = np.kron(pairs, np.eye(3))
        jac[-2*n:,:n*r] = constraint
        step = la.lstsq(jac,err,cond=3.e-12,lapack_driver='gelsy')[0]
        z += step[:n*r].reshape(n,r)
        pickup += step[n*r:].reshape(r,3)
        if norm(step[:n*r]) < 5.e-14:
            break
    return z[:,:h]


def ordered_panel(x, angles, panel):
    """Match projective null-space coordinates around the real line."""
    h = len(angles)
    law = np.stack((np.cos(angles), np.sin(angles)))
    ids = np.arange(h)
    orders = np.vstack([(ids+i)%h for i in ids] + [(i-ids)%h for i in ids])
    best = np.inf
    for subset in combinations(range(x.shape[1]), h):
        y = x[:,subset]
        gale = kernel(y, 2)
        around = np.argsort(np.arctan2(gale[:,1], gale[:,0]) % np.pi)
        ys = y.T[around[orders]].transpose(0,2,1)
        systems = (ys[:,None] * law[None,:,None,:]).reshape(2*h,-1,h)
        _, s, vt = np.linalg.svd(systems, full_matrices=False)
        k = np.argmin(s[:,-1])
        if s[k,-1] < best:
            best = s[k,-1]
            out = ys[k] * vt[k,-1]
            if panel["pilot"]:
                out = np.column_stack((out, x[:,list(set(range(h+1))-set(subset))]))
    return polish_panel(panel, out, law)


def uniform_orders(ys, blocks):
    """Resolve the dihedral choices with one odd Fourier frequency.

    An ordered and rescaled panel is antiperiodic, with period 2H.
    A shift is a phase and a reversal conjugates the Fourier column.
    """
    p, n, h = ys.shape
    f = next(i for i in range(3,h,2) if math.gcd(i,h)==1)
    freq = np.exp(1j * np.pi * f * np.arange(h)/h)
    ft = (blocks @ ys) @ freq
    signs = np.array([(1,)+s for s in product([1,-1], repeat=p-1)])
    pencils = (ft.real + 1j*signs[:,:,None]*ft.imag).transpose(0,2,1)
    _, _, vt = np.linalg.svd(pencils, full_matrices=True)
    coeffs = vt[:,-1,:].conj()
    phases = np.angle(coeffs/coeffs[:,:1])*h/np.pi
    shifts = (-np.rint(phases).astype(int) * pow(f,-1,h)) % h
    error = norm(phases - np.rint(phases), 1)
    ids = np.arange(h)
    for j in np.argsort(error)[:10]:
        indices = (ids[None,:]+shifts[j,:,None])*signs[j,:,None]
        yield np.take_along_axis(ys, indices[:,None,:] % h, axis=2) * (
            (-1.) ** (indices//h))[:,None,:]


def rotor(cal):
    h = cal['heads']
    panels = cal['panels']
    p, n = len(panels), h-2
    uniform = cal['encoder'] == 'uniform'
    theta = np.pi*np.arange(h)/h if uniform else np.asarray(cal['encoder'])
    ys = np.stack([ordered_panel(panel_directions(a,h), theta, a) for a in panels])
    drives = np.vstack([a['drives'] for a in panels])
    blocks = kernel(drives.T, p-1).T.reshape(p-1,p,n).transpose(1,0,2)
    best = np.inf
    for ordered in (uniform_orders(ys, blocks) if uniform else [ys]):
        # Scale each panel so the stacked projection is in range.
        m = (blocks @ ordered).reshape(p, -1)
        u, s, _ = la.svd(m, full_matrices=False)
        if s[-1] < best:
            best = s[-1]
            aligned = ordered * u[:,-1,None,None]
    heads = unit(solve(drives, aligned.reshape(p*n,h)))
    def monitor(name, factor):
        values = np.asarray(cal[name])
        return values[:,:-1] @ heads, factor * values[:,-1]

    rise, b = monitor('rise', 4.5)
    bend, bb = monitor('bend', 13.5)
    spread, bs = monitor('spread', 4.5**2)
    beta = np.linalg.solve(bend**2, bb)
    a0 = solve(rise,b)
    u,v = kernel(rise, 2).T
    quad = np.stack((2*a0*u, 2*a0*v, u*u, 2*u*v, v*v), axis=1)
    m = spread**2
    xy = np.linalg.solve(m @ quad, bs - m@(a0**2))[:2]
    # Polish the two unknown coordinates against the five measurements.
    uv = np.stack((u,v),axis=1)
    for _ in range(3):
        a = a0 + uv @ xy
        xy += solve((m*(2*a))@uv, bs-m@(a*a))
    alpha = a0 + uv @ xy
    return heads.T * (beta/alpha)[:,None], (alpha**2/beta)[:,None]


def predict(cal, probes):
    q,k,v = cal['shape']
    mats, gains = rotor(cal) if 'panels' in cal else direct(cal)
    mats = mats.reshape(-1,q,k)
    outputs = []
    for probe in probes:
        ticks, keep, queries, keys, vals = map(np.asarray, zip(*probe['steps']))
        responses = vals @ gains.T
        keys = np.column_stack([keys, np.zeros(len(ticks))])
        queries = np.column_stack([queries, np.zeros(len(ticks))])
        y = 0.
        for i,t in enumerate(ticks):
            shown = keep[:i+1].copy()
            shown[i] = 1
            dt = t-ticks[:i+1]
            ids = np.where((shown==1) & (dt <= probe['window']))[0]
            keys[:i+1,-1] = dt/(1+dt)
            queries[i,-1] = np.tanh(y)
            logits = (queries[i] @ mats) @ keys[ids].T
            ex = np.exp(logits-logits.max(axis=1, keepdims=True))
            y = ((ex * responses[ids].T).sum(axis=1)/ex.sum(axis=1)).sum()
        outputs.append(y)
    return outputs
