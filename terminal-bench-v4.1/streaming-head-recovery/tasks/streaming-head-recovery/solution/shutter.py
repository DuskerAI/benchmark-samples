"""Identify unordered transfer exposures by reconstructing the quadratic state."""
import itertools as it
import numpy as np
from scipy.linalg import svd


def lift(A, area):
    i, j = np.triu_indices(A.shape[-2], k=int(area))
    k, l = np.triu_indices(A.shape[-1], k=int(area))
    uv = A[..., i[:,None], k] * A[..., j[:,None], l]
    vu = A[..., i[:,None], l] * A[..., j[:,None], k]
    return uv-vu if area else (uv+vu)/(1+(k==l).astype(float))


def unlift(B, d, area):
    # The exterior-square transfer gives the plane of every pair of rows.
    # Its two-form times its transpose is a scaled orthogonal projection.
    # Symmetric-square diagonals give the individual row directions directly.
    i,j = np.triu_indices(d, k=int(area))
    if area:
        forms = np.zeros((len(i),d,d))
        forms[:,i,j] = B
        forms[:,j,i] = -B
        projectors = forms @ forms.transpose(0,2,1)
        frame = np.stack([projectors[(i==t) | (j==t)].sum(axis=0) for t in range(d)])
    else:
        frame = np.zeros((d,d,d))
        frame[:,i,j] = B[i==j]/np.where(i==j, 1., 2.)
        frame[:,j,i] = frame[:,i,j]
    unit = np.linalg.eigh(frame)[1][:,:,-1]
    guess = lift(unit, area)
    products = np.sum(B*guess, axis=1) / np.sum(guess**2, axis=1)
    design = np.eye(d)[i] + np.eye(d)[j]
    radii = np.exp(np.linalg.lstsq(design, np.log(abs(products)), rcond=None)[0])
    signs = np.r_[1., np.sign(products[(i==0)&(j>0)])]
    return (signs*radii)[:,None] * unit


def split_end(mats, a):
    # Singular channels retain the first letter's image. Otherwise a change
    # of only the first letter gives the same left ratio for every suffix.
    count, d, _ = mats.shape
    size = count//a
    if np.linalg.matrix_rank(mats[0], tol=1e-8) < d:
        u, s, _ = np.linalg.svd(mats)
        frames = (u * (s[:,None,:] > 1e-8)) @ u.transpose(0,2,1)
        remaining = np.ones(count, dtype=bool)
        result = []
        while np.any(remaining):
            ref = frames[np.argmax(remaining)]
            ids = np.flatnonzero(np.linalg.norm(ref-frames, axis=(1,2)) < 1e-6)
            remaining[ids] = False
            result.append(ids)
        return result
    ratios = (mats[:,None] @ np.linalg.inv(mats)).reshape(-1,d*d)
    # An arbitrary scalar projection of the normalized ratios separates
    # their finitely many projective classes. Ignore diagonal pairs.
    rng = np.random.default_rng(801)
    directions = rng.normal(size=(d*d, 3))
    keys = ratios @ directions
    norm = np.linalg.norm(keys, axis=1)
    keys /= np.copysign(norm, keys[:, :1].ravel())[:,None]
    ids = np.flatnonzero(np.arange(count*count) % (count+1))
    _, idx, used = np.unique(np.round(keys[ids], 6),axis=0,return_inverse=True,return_counts=True)
    # Equal steps of a physical rotor can give the same replacement on
    # several pairs of letters. Group by the entire set of available shifts.
    frequent = np.flatnonzero(used>=size)
    membership = np.zeros((count,len(frequent)), dtype=bool)
    for j,key in enumerate(frequent):
        membership[ids[idx==key]//count,j] = True
    labels, sizes = np.unique(membership, axis=0, return_inverse=True, return_counts=True)[1:]
    if len(sizes)!=a or np.any(sizes!=size):
        raise ValueError('ambiguous contact grouping')
    return [np.flatnonzero(labels==i) for i in range(a)]


def contact(data, L, R, count):
    mags = np.sqrt(np.asarray(data))

    def phase(bank, samples):
        kernel = np.linalg.svd(bank)[0][:,bank.shape[1]:]
        signs = np.asarray([[1,*v] for v in it.product((-1,1), repeat=len(bank)-1)])
        # Lift each unsigned wire vector into the calibrated subspace.
        trials = samples[:,None,:]*signs
        error = np.linalg.norm(trials @ kernel, axis=2)
        return signs[np.argmin(error,axis=1)]

    left = phase(L, mags.transpose(0,2,1).reshape(-1,len(L)))
    left = left.reshape(len(mags), -1, len(L)).transpose(0,2,1)
    right = phase(R.T, mags[:,0,:])
    transfer = np.linalg.pinv(L) @ (mags*left*right[:,None,:]) @ np.linalg.pinv(R)
    squares = lift(transfer, False)
    return [np.stack([squares[ids].sum(axis=0) for ids in split_end(mats,count)])
            for mats in (transfer, transfer.transpose(0,2,1))]


def pooled(cal, L, R, area):
    left = lift(L, area)
    right = lift(R, area)
    if not area:
        i,j = np.triu_indices(len(L))
        left = left[i==j]
        i,j = np.triu_indices(R.shape[1])
        right = right[:,i==j]
    sheets = np.linalg.pinv(left) @ np.asarray(cal['shutters']) @ np.linalg.pinv(right)
    # The two unweighted totals must coincide. The first gain fixes scale.
    rows = sheets.reshape(2*cal['alphabet'], -1)
    coeff = np.linalg.svd(rows, full_matrices=False)[0][:,-1]
    coeff /= coeff[0]
    coeff[cal['alphabet']:] *= -1
    return sheets * coeff.reshape(2,-1,1,1)


def shifts(first, last, F):
    # A transition subspace invariant across every token can have its own
    # unknown clock normalization. Separate the components before taking powers.
    eye = np.eye(len(F))
    eq = np.vstack([np.kron(b,eye)-np.kron(eye,a.T) for a,b in zip(first,last)])
    _, s, vt = svd(eq,full_matrices=False)
    kernel = vt[s < s[0]*1e-10]
    if not len(kernel):
        return
    rng = np.random.default_rng(9355)
    tries = (rng.normal(size=(20,len(kernel))) @ kernel).reshape(-1,*F.shape)
    Z = min(tries, key=np.linalg.cond)
    if np.linalg.cond(Z)>1e9:
        return
    if len(kernel)==1:
        yield Z, [eye]
        return
    # Ratios of two intertwiners commute with every first exposure. The
    # real, inequivalent sectors here give scalar eigenvalues on each block.
    relative = np.linalg.solve(Z, tries[0] + tries[1])
    vals, vectors = np.linalg.eig(relative)
    if np.max(abs(vals.imag))>1e-6 or np.linalg.cond(vectors)>1e6:
        return
    inverse = np.linalg.inv(vectors)
    keep = np.ones(len(vals),dtype=bool)
    projectors = []
    while keep.any():
        same = abs(vals-vals[np.argmax(keep)])<1e-6
        projectors.append((vectors[:,same]@inverse[same]).real)
        keep[same]=False
    if len(projectors)==len(kernel):
        yield Z, projectors


def recover_pools(first, last, k, d, area):
    F = first.sum(axis=0)
    if np.linalg.cond(F)>1e8:
        raise ValueError('ill-conditioned total exposure')
    power = np.linalg.matrix_power
    tr = np.trace(first,axis1=1,axis2=2)
    best = np.inf
    for perm in it.permutations(range(len(first))):
        other = last[list(perm)]
        if not np.allclose(tr, np.trace(other,axis1=1,axis2=2), atol=1e-8):
            continue
        for Z, parts in shifts(first,other,F):
            for delta in range(1,k):
                x = pow(delta,-1,k)
                if x > k/2:
                    x -= k
                root = power(Z,x) @ power(F,(1-x*delta)//k)
                W = power(root,k)
                T = np.zeros_like(root)
                for P in parts:
                    block = W @ P
                    ratio = np.vdot(F @ P,block)/np.vdot(block,block)
                    T += (root @ P) * (np.sign(ratio)*abs(ratio)**(1/k))
                if np.linalg.norm(power(T,k)-F)>1e-5 or np.linalg.cond(T)>1e7:
                    continue
                for i in range(k-delta):
                    ops = power(T,-i) @ first @ power(T,i+1-k)
                    A = np.stack([unlift(B,d,area) for B in ops])
                    error = np.linalg.norm(lift(A,area)-ops)
                    error += np.linalg.norm(power(T,i+delta)@ops@power(T,k-1-i-delta)-other)
                    if error < best:
                        best, recovered = error, A
    if best > 1e-5:
        raise ValueError('no legal exposure positions')
    return recovered


def recover(cal, L, R):
    area = cal['mode']=='area'
    a = cal['alphabet']
    if cal['mode']=='contact':
        first,last = contact(cal['shutters'], L, R, a)
    else:
        first,last = pooled(cal, L, R, area)
    bank = recover_pools(first, last, cal['stride'], cal['width'], area)
    candidates = []
    for i in range(a):
        rows = []
        for tap, sign in cal['polarity']:
            if tap['word']==[i]:
                rows.append(sign*((tap['launch'] @ L) @ bank @ (R @ tap['pickup'])))
        candidates.append([(j,s) for j in range(a) for s in (-1,1)
                           if all(s*row[j]>0 for row in rows)])
    assignment, = (c for c in it.product(*candidates) if len({i for i,_ in c})==a)
    return np.stack([s*bank[i] for i,s in assignment])
