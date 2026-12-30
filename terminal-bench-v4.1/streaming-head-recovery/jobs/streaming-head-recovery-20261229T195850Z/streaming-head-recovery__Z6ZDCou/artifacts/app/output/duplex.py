"""Switched row-state transfers from fixed-length products and side taps."""
import time
import numpy as np
import scipy.linalg as la
from scipy.optimize import least_squares
from algebra import null, unit, mono, split, slices, weights, powers


def linear_space(bursts, m, n):
    # For every middle word w, X_i B_(w,j) = B_(i,w) X_j. Accumulate
    # the normal matrix in blocks, without materializing the tall operator.
    a, b = bursts.reshape(m, -1, n, n), bursts.reshape(-1, m, n, n)
    diag = (np.kron(np.eye(n), np.einsum('tjab,tjcb->ac', b, b)) +
            np.kron(np.einsum('itab,itac->bc', a, a), np.eye(n)))
    gram = np.einsum('itac,tjbd->iabjcd', a, b, optimize=True).reshape(m*n*n, -1)
    gram = np.kron(np.eye(m), diag) - gram - gram.T
    d, u = la.eigh(gram)
    small = d < max(d[-1]*1.e-10, 1.e-30)
    ker = u[:, small]
    if len(ker.T) < 100:
        # Normal equations give an inexpensive first subspace. Refine it
        # using the residual of the original linear relations.
        e = u[:, ~small]
        for _ in range(2):
            k = ker.reshape(m, n, n, -1)
            eq = (np.einsum('iabl,tjbc->itjacl', k, b, optimize=True) -
                  np.einsum('itab,jbcl->itjacl', a, k, optimize=True))
            grad = (np.einsum('itjacl,tjbc->iabl', eq, b, optimize=True) -
                    np.einsum('itjacl,itab->jbcl', eq, a, optimize=True))
            ker -= e @ ((e.T @ grad.reshape(ker.shape))/d[~small, None])
        ker = la.qr(ker, mode='economic')[0]
    if 1 < len(ker.T) < 100:
        k = ker.reshape(m, n, n, -1)
        eq = (np.einsum('iabl,tjbc->itjacl', k, b, optimize=True) -
              np.einsum('itab,jbcl->itjacl', a, k, optimize=True))
        _, sv, z = la.svd(eq.reshape(-1, k.shape[-1]), full_matrices=False)
        ker = ker @ z[sv < 3e-9*np.sqrt(max(d[-1], 1.e-30))].T
    return ker.T.reshape(-1, m, n, n)


def side_constraints(cal, L, R, basis):
    d = len(basis)
    def feature(t):
        return ((t['launch'] @ L) @ basis[:, t['word'][0]]) @ (R @ t['pickup'])
    signs = np.array([s*feature(t) for t, s in cal['polarity']]).reshape(-1, d)
    pairs = np.array([[*feature(a), *feature(b), c] for a, b, c in cal['pairs']]).reshape(-1, 2*d + 1)
    levels = np.array([[*feature(a), b] for a, b in cal['levels']]).reshape(-1, d + 1)
    return (unit(signs), levels[:, :d], levels[:, -1], pairs[:, :d], pairs[:, d:2*d], pairs[:, -1])


def product_samples(basis, bursts, s, rng):
    # A random contraction of the two end wires and each token index
    # gives a scalar degree-s polynomial constraint.
    d, m, n, _ = basis.shape
    count = max(24, 4*d + 6)
    launch, pickup = rng.normal(size=(2, count, n))
    clock = unit(rng.normal(size=(s, count, m)))
    tensors = (clock @ basis.transpose(1, 0, 2, 3).reshape(m, -1)).reshape(s, count, d, n, n)
    word = clock[0]
    for row in clock[1:]:
        word = (word[:, :, None]*row[:, None, :]).reshape(count, -1)
    observed = np.einsum('tia,ta->ti', (word @ bursts.reshape(len(bursts), -1)).reshape(-1, n, n), pickup)
    target = (observed*launch).sum(1)
    return tensors, launch, pickup, target


def scalar_polys(tensors, l, r, target):
    # Form symmetrized coefficients of each test, compressing dependent
    # constraints before root-finding.
    s, count, d, n, _ = tensors.shape
    left = np.einsum('qi,qkij->qkj', l, tensors[0])
    right = np.einsum('qi,qkji->qkj', r, tensors[-1])
    if s > 2:
        left = (left[:, None] @ tensors[1]).swapaxes(1, 2).reshape(count, d*d, n)
    if s > 3:
        right = (right[:, None] @ tensors[2].swapaxes(2, 3)).reshape(count, d*d, n)
    arr = (left @ right.swapaxes(1, 2)).reshape(count, -1)
    ids = np.arange(len(mono(d, s)))
    for k in range(s, 1, -1):
        ix, _ = split(d, k)
        ids = ids[..., ix].reshape(-1, len(mono(d, k - 1)))
    ids = ids.ravel()
    mat = np.array([np.bincount(ids, row) for row in arr])/weights(d, s)
    u, sv, vt = la.svd(mat, full_matrices=False)
    keep = sv > sv[0]*1e-10
    return vt[keep], (u[:, keep].T @ target)/sv[keep]


def diagonal_roots(mat, rhs, s, d, side, rng):
    # When the products are diagonal powers in some (possibly complex)
    # coordinates, two Hessians at a generic point reveal those axes.
    # Enumerate the real root branches and filter with the side channel.
    if len(mat) != d or d > 18:
        return None
    co = mat.T
    for t in range(s, 2, -1):
        co = np.einsum('i,ijr->jr', rng.normal(size=d), slices(co, d, t))
    hess = slices(co, d, 2).transpose(2, 0, 1)
    a, b = np.einsum('li,ijk->ljk', rng.normal(size=(2, d)), hess)
    eig, v = la.eig(a, b)
    if not np.isfinite(eig).all() or np.linalg.cond(v) > 1e7:
        return None
    rotated = v.T @ hess @ v
    rotated[:, np.arange(d), np.arange(d)] = 0
    if np.linalg.norm(rotated) > np.linalg.norm(hess)*1.e-7:
        return None
    mix = mat @ powers(v.T, s).T
    if np.linalg.cond(mix) > 1.e10:
        return None
    coeff = np.linalg.solve(mix, rhs)
    choices = []
    for j, e in enumerate(eig):
        if e.imag < 0:
            continue
        if e.imag == 0:
            root = np.sign(coeff[j].real)*abs(coeff[j].real)**(1/s)
            opt = (root*v[:, j].real)[None]
            if s%2 == 0:
                opt = np.vstack([opt, -opt])
        else:
            opt = 2*(v[:, j]*coeff[j]**(1/s)*np.exp(2j*np.pi*np.arange(s)[:, None]/s)).real
        choices.append(opt)
    cand = np.zeros((1, d))
    for opt in choices:
        cand = (cand[:, None] + opt).reshape(-1, d)
    signs, levels, val, t1, t2, prod = side
    for a in range(0, len(signs), 10):
        cand = cand[(cand @ signs[a:a + 10].T >= -1.e-8).all(1)]
    if not len(cand):
        return None
    err = np.linalg.norm((cand @ levels.T - val), axis=1)
    err += np.linalg.norm((cand @ t1.T)*(cand @ t2.T) - prod, axis=1)
    err += np.maximum(-cand @ signs.T, 0).sum(1)
    return cand[err.argmin()]


def product_algebra(basis, bursts, stride, rng):
    # Large linear spaces occur, for example, with several repeated
    # channels. Tabulate multiplication in the small space of two-step
    # products. This avoids a dense quartic tensor and makes each
    # nonlinear evaluation two small bilinear operations.
    d, m, n, _ = basis.shape
    def sample(a, b):
        ca, l, _, _ = a.shape
        cb, r, _, _ = b.shape
        k = max(ca, cb)*4 + 16
        launch, pickup = rng.normal(size=(2, k, n))
        pre, post = unit(rng.normal(size=(k, l))), unit(rng.normal(size=(k, r)))
        left = np.einsum('it,ia,ktab->ikb', pre, launch, a, optimize=True)
        right = np.einsum('it,ia,ktba->ibk', post, pickup, b, optimize=True)
        return left @ right, pre, post, launch, pickup
    approx, *_ = sample(basis, basis)
    u, s, v = la.svd(approx.reshape(len(approx), -1), full_matrices=False)
    if s[-1] > s[0]*1.e-11:
        return None
    c = v[s > s[0]*1.e-11].reshape(-1, d, d)
    basis2 = np.einsum('kij,ipab,jqbc->kpqac', c, basis, basis, optimize=True)
    basis2 = basis2.reshape(-1, m*m, n, n)
    c = .5*(c + c.transpose(0, 2, 1))
    mat, pre, post, l, r = sample(basis2, basis2 if stride == 4 else basis)
    k = len(l)
    observed = np.einsum('it,iu,ia,ib,tuab->i', pre, post, l, r,
                           bursts.reshape(pre.shape[1], post.shape[1], n, n), optimize=True)
    if stride == 4:
        mat = .5*(mat + mat.transpose(0, 2, 1))
    u, s, v = la.svd(mat.reshape(k, -1), full_matrices=False)
    live = s > s[0]*1.e-10
    rhs = (u[:, live].T @ observed)/s[live]
    mat = np.ascontiguousarray(v[live].reshape(-1, *mat.shape[1:]))
    c = np.ascontiguousarray(c)

    def equation(x):
        grad = c @ x
        y = grad @ x
        if stride == 4:
            second = mat @ y
            return second @ y - rhs, 4*(second @ grad)
        second = mat @ x
        return second @ y - rhs, 2*(second @ grad) + mat.transpose(0, 2, 1) @ y
    return equation, rhs


def fit_system(basis, bursts, s, side, rng):
    t_start = time.monotonic()
    d = len(basis)
    signs, levels, val, t1, t2, prod = side
    origin = np.linalg.lstsq(levels, val, rcond=1e-10)[0]
    span = null(levels)
    if not span.size:
        return origin
    tensors, l, r, target = product_samples(basis, bursts, s, rng)
    start = None
    reduced = product_algebra(basis, bursts, s, rng) if s >= 3 and d > 16 else None
    if reduced is not None:
        equation, rhs = reduced
        size = np.linalg.norm(rhs)**(1/s)
        strength = np.linalg.norm(rhs)/np.sqrt(len(rhs))
    elif d**s < 160000:
        mat, rhs = scalar_polys(tensors, l, r, target)
        start = diagonal_roots(mat, rhs, s, d, side, rng)
        deriv = np.ascontiguousarray(slices(mat.T, d, s).transpose(2, 0, 1))
        # Evaluation via an Euler contraction also gives the Jacobian.
        if s > 2:
            ind = np.array(mono(d, s - 1))
            weight = weights(d, s - 1)
            def low(x):
                return weight*np.prod(x[ind], 1)
        else:
            def low(x):
                return x
        def equation(x):
            u = deriv @ low(x)
            return u @ x - rhs, s*u
        size = np.linalg.norm(rhs)**(1/s)
        strength = np.linalg.norm(rhs)/np.sqrt(len(rhs))
    else:
        def equation(x):
            a = np.einsum('tqdij,d->tqij', tensors, x, optimize=True)
            left = [l]
            for b in a[:-1]:
                left.append((left[-1][:, None] @ b)[:, 0])
            y = r
            jac = np.zeros((len(l), d))
            for j in reversed(range(s)):
                jac += np.einsum('qi,qdij,qj->qd', left[j], tensors[j], y, optimize=True)
                y = (a[j] @ y[:, :, None])[:, :, 0]
            return (left[0]*y).sum(1) - target, jac
        size = np.linalg.norm(bursts)**(1/s)
        strength = np.linalg.norm(target)/np.sqrt(len(target))

    original_scale = max(strength, 1.e-12)
    strength = original_scale
    radius = max(size*d**(.5 - .5/s), np.linalg.norm(origin)*1.1, 1.e-5)
    pnorm = np.linalg.norm(t1, axis=1)*np.linalg.norm(t2, axis=1)
    if len(prod) and size < 1.e-5:
        radius = max(radius, np.sqrt(d*np.median(abs(prod)/np.maximum(pnorm, 1.e-30))))
        strength = original_scale = max(strength, (radius/np.sqrt(d))**s)
    pnorm = np.maximum(pnorm*radius**2/d + abs(prod), 1e-12)
    t1, t2, prod = t1/np.sqrt(pnorm[:, None]), t2/np.sqrt(pnorm[:, None]), prod/pnorm
    signs = signs*np.sqrt(d)/radius
    def objective(y, penalty=1.):
        x = origin + span @ y
        f, g = equation(x)
        z1, z2, pol = t1 @ x, t2 @ x, signs @ x
        sidevalue = z1*z2 - prod
        fl = np.concatenate([f/strength, sidevalue, penalty*np.minimum(0, pol)])
        jac = np.vstack([g/strength, t1*z2[:, None] + t2*z1[:, None],
                         signs*(penalty*(pol < 0))[:, None]]) @ span
        return fl, jac
    def run(x, penalty=1., budget=140):
        cached = [None, None]
        def evaluate(y):
            if cached[0] is None or not np.array_equal(cached[0], y):
                cached[:] = y.copy(), objective(y, penalty)
            return cached[1]
        res = least_squares(lambda y:evaluate(y)[0], span.T @ (x - origin),
                            jac=lambda y:evaluate(y)[1], method='lm',
                            ftol=3e-13, xtol=3e-14, gtol=1e-14, max_nfev=budget)
        return origin + span @ res.x

    guess = origin
    if len(signs):
        guess = origin + span @ np.linalg.lstsq(signs @ span,
                                .75 - signs @ origin, rcond=1e-8)[0]
    best = np.inf
    bestx = origin
    for trial in range(1600):
        if trial and time.monotonic() - t_start > 99.:
            break
        if trial == 0 and start is not None:
            x = start
        elif trial < 2 and np.linalg.norm(guess) > 1.e-6:
            x = guess
        else:
            x = origin + span @ unit(rng.normal(size=span.shape[1]))*radius*rng.uniform(.4, 1.8)
            if trial%4 == 0 and best < np.inf:
                x = bestx + rng.uniform(.1, .8)*(x - origin)
            elif trial%2:
                x = .5*(x + guess)
        # Put a random start closer to the cone of allowed polarities.
        if len(signs) and trial > 0 and trial%3:
            for j in range(8):
                pol = signs @ x
                if np.all(pol >= 0):
                    break
                update = (np.minimum(pol - .03, 0) @ signs) @ span
                x -= span @ update * (radius**2/(d + len(pol)))
        penalty = (2., .4, 1., 6., .12)[trial%5]
        # Change the relative weighting between starts. Strong product
        # penalties can trap an iterate near the wrong root component.
        strength = original_scale*(1., 6., 30., 10., 2., 50., .4)[trial%7]
        x = run(x, penalty)
        strength = original_scale
        err = np.linalg.norm(objective(span.T @ (x - origin))[0])
        if err < best:
            best, bestx = err, x
        if best < 1.e-7:
            return run(bestx, 1.)
    return bestx


def direct(cal, L, R):
    m, n, s = cal['alphabet'], cal['width'], cal['stride']
    bursts = np.linalg.pinv(L) @ np.asarray(cal['bursts']) @ np.linalg.pinv(R)
    basis = linear_space(bursts, m, n)
    side = side_constraints(cal, L, R, basis)
    coeff = fit_system(basis, bursts, s, side, np.random.default_rng(4728))
    return np.einsum('d,dijk->ijk', coeff, basis)


def predict(cal, probes):
    n = cal['width']
    a, s, b = la.svd(np.asarray(cal['idle']), full_matrices=False)
    L, R = a[:, :n]*np.sqrt(s[:n]), np.sqrt(s[:n, None])*b[:n]
    if 'mode' in cal:
        import shutters
        tokens = shutters.recover(cal, L, R)
    else:
        tokens = direct(cal, L, R)
    out = []
    for p in probes:
        z = p['launch'] @ L
        for i in p['word']:
            z = z @ tokens[i]
        out.append(float(z @ (R @ p['pickup'])))
    return out
