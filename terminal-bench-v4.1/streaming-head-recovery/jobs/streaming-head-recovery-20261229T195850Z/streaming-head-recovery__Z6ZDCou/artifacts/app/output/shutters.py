"""Unlabelled Duplex shutter exposures and the two tensor-square representations."""
import itertools as it
import numpy as np
import scipy.linalg as la
from scipy.spatial import cKDTree
from scipy.optimize import linear_sum_assignment
from algebra import null


def phase_rows(magnitudes, basis):
    # Determine a column in col(basis) up to one sign from its moduli.
    n = basis.shape[1]
    idx = la.qr(basis.T, pivoting=True, mode='economic')[2][:n]
    interp = basis @ np.linalg.inv(basis[idx])
    signs = np.array([(1,) + s for s in it.product([-1, 1], repeat=n - 1)])
    values = magnitudes[..., None, idx]*signs
    options = values @ interp.T
    loss = ((np.abs(options) - magnitudes[..., None, :])**2).sum(-1)
    choice = loss.argmin(-1)
    return np.take_along_axis(options, choice[..., None, None], axis=-2)[..., 0, :]


def odd_roots(mat, s, deficient):
    if deficient:
        # Work on the invariant column space. This keeps a small active
        # eigenvalue separate from the structural zero of the product.
        u, d, v = la.svd(mat)
        u, v = u[:, :-1], v[:-1]
        change = v @ u
        sub = odd_roots(d[:-1, None]*change, s, False)
        return u @ sub @ np.linalg.solve(change, v)
    w, v = np.linalg.eig(mat)
    u = np.linalg.inv(v)
    fixed = np.zeros_like(mat)
    rotations = np.exp(2j*np.pi*np.arange(s)/s)
    choices = []
    for i, z in enumerate(w):
        part = np.outer(v[:, i], u[i])
        if z.imag == 0.:
            fixed += (np.sign(z.real)*abs(z)**(1/s))*part.real
        elif z.imag > 0.:
            choices.append(2*(part[None]*((z**(1/s))*rotations)[:, None, None]).real)
    return np.asarray([fixed + sum(p) for p in it.product(*choices)])


def contact(cal, L, R):
    m, s = cal['alphabet'], cal['stride']
    n = L.shape[1]
    magnitude = np.sqrt(np.maximum(np.array(cal['shutters']), 0))
    rows = phase_rows(magnitude, R.T)
    cols = phase_rows(magnitude.transpose(0, 2, 1), L).transpose(0, 2, 1)
    # Match the row and column sign conventions by their common entries.
    signmat = np.sign(rows*cols)
    left = np.linalg.svd(signmat, full_matrices=False)[0][:, :, 0]
    signed = rows * np.sign(left)[:, :, None]
    products = np.linalg.pinv(L) @ signed @ np.linalg.pinv(R)
    # Trace is invariant under cyclic permutation. A nonconstant word has
    # partners in the list. The m singleton cyclic orbits are the pure powers.
    traces = np.column_stack([np.abs(np.trace(np.linalg.matrix_power(products, j), axis1=1, axis2=2))
                              for j in (1, 2, 3)])
    traces /= np.maximum(traces.max(0), 1.e-30)
    nearest = cKDTree(traces).query(traces, 2)[0][:, 1]
    powers = products[np.argsort(-nearest)[:m]]
    singular = np.linalg.svd(products, compute_uv=False)
    deficient = np.median(singular[:, -1]/singular[:, 0]) < 1.e-11
    tree = cKDTree(np.concatenate((products, -products)).reshape(-1, n*n))
    opts = [odd_roots(p, s, deficient) for p in powers]
    # Check mixed words to resolve independent odd-root branches.
    errors = []
    for i, j in it.combinations(range(m), 2):
        x, y = opts[i], opts[j]
        cost = np.zeros((len(x), len(y)))
        for t in (1, s - 1):
            a, b = np.linalg.matrix_power(x, t), np.linalg.matrix_power(y, s - t)
            for pred in (a[:, None] @ b, b @ a[:, None]):
                cost += tree.query(pred.reshape(len(x), len(y), -1))[0]**2
        errors.append((i, j, cost))
    best = min(it.product(*(range(len(o)) for o in opts)),
               key=lambda ids:sum(c[ids[i], ids[j]] for i, j, c in errors))
    tokens = np.array([a[j] for a, j in zip(opts, best)])
    estimated = sum(c[best[i], best[j]] for i, j, c in errors)
    if estimated > 1.e-14*np.sum(products**2)/len(products):
        # A power can erase a very small eigenvalue numerically. Recover
        # such a transition X instead from mixed words X A^(s-1), using
        # the additional linear condition that X commutes with X^s.
        eye = np.eye(n)
        target = products.reshape(len(products), -1)
        candidates = [tokens]
        def score(ts):
            a = np.linalg.matrix_power(ts, s - 1)
            return np.linalg.norm(tree.query((ts[:, None] @ a).reshape(-1, n*n))[0])
        pair = min(errors, key=lambda e:e[2].min())
        for anchor in pair[:2]:
            ref = opts[anchor][np.unravel_index(pair[2].argmin(), pair[2].shape)[pair[:2].index(anchor)]]
            base = np.linalg.matrix_power(ref, s - 1)
            trial = tokens.copy()
            trial[anchor] = ref
            for idx, power in enumerate(powers):
                if idx == anchor:
                    continue
                commute = np.kron(eye, power.T) - np.kron(power, eye)
                action = np.kron(eye, base.T)
                eq = np.vstack((action, commute*np.linalg.norm(action)/np.linalg.norm(commute)))
                all_x = (target @ np.linalg.pinv(eq)[:, :n*n].T).reshape(-1, n, n)
                pure = np.linalg.matrix_power(all_x, s)
                dis = np.minimum(np.linalg.norm(pure - power, axis=(1, 2)),
                                 np.linalg.norm(pure + power, axis=(1, 2)))
                dis += np.linalg.norm(all_x @ base - products, axis=(1, 2))
                trial[idx] = all_x[dis.argmin()]
            candidates.append(trial)
        tokens = min(candidates, key=score)
    # A few sweeps using all the products also recover small eigenvalues
    # that were poorly conditioned in the pure powers.
    words = np.array(list(it.product(range(m), repeat=s)))
    targets = tree.data.reshape(-1, n, n)
    for _ in range(8):
        prefix = [np.broadcast_to(np.eye(n), (len(words), n, n))]
        for w in words.T:
            prefix.append(prefix[-1] @ tokens[w])
        pred = prefix[-1]
        dist, which = tree.query(pred.reshape(len(words), -1))
        if np.linalg.norm(dist) < 1e-13*np.linalg.norm(pred):
            break
        residual = targets[which] - pred
        jac = np.zeros((len(words), n, n, m, n, n))
        suffix = np.broadcast_to(np.eye(n), pred.shape)
        for l in reversed(range(s)):
            jac[np.arange(len(words)), :, :, words[:, l]] += np.einsum('xik,xlj->xijkl', prefix[l], suffix)
            suffix = tokens[words[:, l]] @ suffix
        step = np.linalg.lstsq(jac.reshape(-1, m*n*n), residual.ravel(), rcond=None)[0]
        tokens += step.reshape(tokens.shape)
        if np.linalg.norm(step) < 1.e-13:
            break
    return tokens


def tensor_basis(n, sym):
    i, j=np.triu_indices(n, 0 if sym else 1)
    e = np.zeros((len(i), n, n))
    e[np.arange(len(i)), i, j]=1
    e += (1 if sym else -1)*e.swapaxes(1, 2)
    return e/np.linalg.norm(e, axis=(1, 2))[:, None, None]


def lift_map(a, basis, deriv=False):
    b = a @ basis @ a.T
    value = b.reshape(len(basis), -1) @ basis.reshape(len(basis), -1).T
    if not deriv:
        return value.T
    jac = 2*np.einsum('aij,bjk->abik', basis, a @ basis, optimize=True)
    # The exterior product gains a minus sign under transposition.
    if basis[0, 0, 0] == 0:
        jac = -jac
    return value.T, jac.reshape(*value.shape, -1)


def unlift(matrix, basis):
    k, n, _ = basis.shape
    e = basis.reshape(k, n*n)
    # After rearrangement the extreme positive eigenmatrix has the
    # singular directions and signs of A for both types of tensor square.
    raw = (e.T @ matrix @ e).reshape(n, n, n, n).transpose(0, 2, 1, 3).reshape(n*n, n*n)
    a = la.eigh(raw, subset_by_index=(n*n - 1, n*n - 1))[1].reshape(n, n)
    value = lift_map(a, basis)
    a *= np.sqrt(np.linalg.norm(matrix)/np.linalg.norm(value))
    for _ in range(9):
        value, jac = lift_map(a, basis, True)
        step = np.linalg.lstsq(jac.reshape(-1, n*n), (matrix - value).ravel(), rcond=1e-10)[0]
        a += step.reshape(n, n)
        if np.linalg.norm(step) < 1.e-11:
            break
    return a


def unpack_banks(cal, L, R, basis):
    def wires(A):
        if cal['mode'] == 'flux':
            return np.einsum('ri,kij,rj->rk', A, basis, A)
        i, j = np.triu_indices(len(A), 1)
        return np.sqrt(2)*np.einsum('ri,kij,rj->rk', A[i], basis, A[j])
    def inverse_wires(A):
        if cal['mode'] == 'area':
            i, j=np.triu_indices(len(A), 1)
            inv = np.linalg.pinv(A).T
            return (np.sqrt(2)*np.einsum('ri,kij,rj->rk', inv[i], basis, inv[j])).T
        return np.linalg.pinv(wires(A))
    x = inverse_wires(L) @ np.array(cal['shutters']) @ inverse_wires(R.T).T
    m = x.shape[1]
    a = x.reshape(2*m, -1).T
    # The two banks have a common sum. Fix its absolute scale from gain 0.
    t = np.linalg.lstsq(a[:, 1:], -a[:, 0], rcond=None)[0]
    x *= np.r_[1, t[:m - 1], -t[m - 1:]].reshape(2, m, 1, 1)
    # Token exposures at different positions are similar.
    trace = np.stack([np.trace(np.linalg.matrix_power(x, i), axis1=2, axis2=3)
                      for i in (1, 2, 3)], axis=-1)
    trace /= np.maximum(abs(trace).max((0, 1)), 1.e-30)
    order = linear_sum_assignment(np.linalg.norm(trace[0, :, None] - trace[1], axis=2))[1]
    x[1] = x[1, order]
    return x


def resolve_sum(x, s):
    # X_q T = T X_p where T=S^(q-p), S=sum B_i. Determine T up to
    # scale by this linear equation, and use S^s to fix scale and branch.
    n = x.shape[-1]
    eye = np.eye(n)
    eq = np.vstack([np.kron(a, eye) - np.kron(eye, b.T) for b, a in zip(*x)])
    t = null(eq, 1).reshape(n, n)
    power = x[0].sum(0)
    _, v = np.linalg.eig(t + 0.37*power/np.linalg.norm(power))
    u = np.linalg.inv(v)
    mu, lam = np.diag(u @ power @ v), np.diag(u @ t @ v)
    j = abs(mu).argmax()
    rotations = np.exp(2j*np.pi*np.arange(s)/s)
    roots = mu[:, None].astype(complex)**(1/s)*rotations
    best = np.inf
    for gap in range(1, s):
        for lead in roots[j]:
            alpha = (lam[j]/lead**gap).real
            diff = abs(lam[:, None] - alpha*roots**gap)
            err = np.linalg.norm(diff.min(axis=1))
            if err < best:
                best = err
                z = roots[np.arange(n), diff.argmin(1)]
                # Use the lower power to restore small eigenvalues.
                if abs(alpha) > 1.e-14:
                    low = (lam.astype(complex)/alpha)**(1/gap)
                    opts = low[:, None]*np.exp(2j*np.pi*np.arange(gap)/gap)
                    z = opts[np.arange(n), abs(opts - z[:, None]).argmin(1)]
                answer = (v*z @ u).real, gap
    return answer


def exposures(tokens, basis, s, positions, deriv=False):
    m, n, _ = tokens.shape
    k = len(basis)
    if deriv:
        parts, jacs = map(np.array, zip(*(lift_map(a, basis, True) for a in tokens)))
        derivs = np.zeros((m, m, n*n, k, k))
        derivs[np.arange(m), np.arange(m)] = jacs.transpose(0, 3, 1, 2)
        derivs = derivs.reshape(m, m*n*n, k, k)
        dt = derivs.sum(0)
        gradients = [np.zeros_like(dt)]
    else:
        parts = np.array([lift_map(a, basis) for a in tokens])
    total = parts.sum(0)
    powers = [np.eye(k)]
    for _ in range(s - 1):
        if deriv:
            gradients.append(gradients[-1] @ total + powers[-1] @ dt)
        powers.append(powers[-1] @ total)
    pred, jac = [], []
    for p in positions:
        q = s - 1 - p
        pred.append(powers[p] @ parts @ powers[q])
        if deriv:
            jac.append((gradients[p] @ parts[:, None] + powers[p] @ derivs) @ powers[q]
                       + (powers[p] @ parts)[:, None] @ gradients[q])
    if deriv:
        return np.array(pred), np.array(jac).transpose(0, 1, 3, 4, 2).reshape(-1, m*n*n)
    return np.array(pred)


def integrated(cal, L, R):
    n, s = cal['width'], cal['stride']
    basis = tensor_basis(n, cal['mode'] == 'flux')
    x = unpack_banks(cal, L, R, basis)
    total, gap = resolve_sum(x, s)
    powers = [np.linalg.matrix_power(total, j) for j in range(s)]
    options = []
    for p in range(s - gap):
        # Undo both powers on either side in one least-squares problem.
        pos = p, p + gap
        mat = np.vstack([np.kron(powers[i], powers[s - 1 - i].T) for i in pos])
        target = np.vstack([a.reshape(len(a), -1).T for a in x])
        parts = np.linalg.lstsq(mat, target, rcond=1.e-13)[0].T.reshape(x.shape[1:])
        tokens = np.array([unlift(a, basis) for a in parts])
        err = np.linalg.norm(exposures(tokens, basis, s, pos) - x)
        options.append((err, pos, tokens))
    _, pos, a = min(options, key=lambda item:item[0])
    # Optimize the original measured quantities to avoid loss of digits
    # from taking a high matrix root or undoing a small singular value.
    for _ in range(14):
        pred, jac = exposures(a, basis, s, pos, True)
        step = np.linalg.lstsq(jac, (x - pred).ravel(), rcond=1.e-12)[0]
        a += step.reshape(a.shape)
        if np.linalg.norm(step) < 1.e-14:
            break
    return a


def recover(cal, L, R):
    tokens = (contact if cal['mode'] == 'contact' else integrated)(cal, L, R)
    # Both detectors forget the individual sign and label of each token.
    score = np.zeros(tokens.shape[:1]*2)
    for tap, sign in cal['polarity']:
        value = ((tap['launch'] @ L) @ tokens) @ (R @ tap['pickup'])
        score[tap['word'][0]] += sign*np.sign(value)
    a, b = linear_sum_assignment(-np.abs(score))
    return tokens[b]*np.where(score[a, b] < 0, -1, 1)[:, None, None]
