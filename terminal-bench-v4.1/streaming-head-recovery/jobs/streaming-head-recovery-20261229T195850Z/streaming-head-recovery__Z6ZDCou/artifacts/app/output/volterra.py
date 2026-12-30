"""Recover spatial spectra of Volterra filters, then invert lane moments."""
import itertools as it
import numpy as np
import scipy.linalg as la
from scipy.spatial import cKDTree
from algebra import (unit, mono, weights, split, powers, slices, null, pencil_points,
                     minor_polynomials, complete_intersection, orthogonal_basis,
                     random_frame)


def straighten(bridge):
    # X Y is symmetric on every sheet for X=(I-D)(I+D)^-1.
    # The determinant condition fixes its scale and its trace is positive.
    y = np.asarray(bridge)
    d = y.shape[1]
    i, j = np.triu_indices(d, 1)
    eq = np.einsum('ia,mbj->mijab', np.eye(d), y)
    x = null((eq[:, i, j] - eq[:, j, i]).reshape(-1, d*d), 1).reshape(d, d)
    x *= np.sign(np.trace(x)) / abs(np.linalg.det(x))**(1./d)
    m = ((np.eye(d) + x) @ y @ (np.eye(d) + np.linalg.inv(x).T))*.25
    return (m + m.swapaxes(1, 2))*.5


def sextic_forms(d, inv, data, pilot):
    # For a candidate u the rank drop fixes the fourth weight, and
    # fixes all sheet coefficients by the same inverse-quartic dual.
    # The weighted Gram forms on (1,a,g*h.u) and (1,a,a*p) have rank 2.
    p = inv @ data.T
    n = len(p)
    x = mono(d, 2)
    index = {a:i for i, a in enumerate(mono(d, 6))}
    idx = np.array([index[tuple(sorted(a + b + c))] for a in x for b in x for c in x])
    wt = weights(d, 2)
    result = []
    cols = [(p[:, 6], p[:, 7], powers(pilot, 2))]
    if p.shape[1] == 9:
        cols.append((p[:, 3], p[:, 4], p[:, 8]))
    for f, g, h in cols:
        a, b, c = p[:, :3].T
        coeff = np.zeros((n, n, n))
        for r, s, t in [(a, c, h), (2*b, f, g), (-b, b, h), (-a, g, g), (-c, f, f)]:
            coeff += np.einsum('i,j,k->ijk', r*wt, s*wt, t*wt)
        result.append(np.bincount(idx, weights=coeff.ravel())/weights(d, 6))
    return unit(np.asarray(result))


def refine_points(x, quad, sex):
    d = x.shape[1]
    # In normalized symmetric coordinates, the gradient is obtained
    # from a single contraction with the next lower monomial vector.
    terms = [(2, slices(quad.T, d, 2))]
    if len(sex):
        terms.append((6, slices(sex.T, d, 6)))
    for _ in range(7):
        j, values = [], []
        for t, b in terms:
            z = np.einsum('nl,dlr->nrd', powers(x, t - 1), b, optimize=True)
            scale = np.maximum(np.linalg.norm(z, axis=2, keepdims=True), 1.e-15)
            z /= scale
            j.append(t*z)
            values.append((z @ x[:, :, None])[:, :, 0])
        res = np.hstack(values)
        if not len(x) or np.abs(res).max() < 5.e-15:
            break
        jac = np.concatenate(j + [x[:, None, :]], axis=1)
        step = np.linalg.pinv(jac)[:, :, :-1] @ res[:, :, None]
        x = unit(x - step[:, :, 0])
    return x


def intersection(d, r, rng, quad, sex, inv, active):
    for _ in range(5):
        # A generic complete section also works below full density.
        q = random_frame(rng, len(quad), d - 1 - len(sex)).T @ quad
        x = complete_intersection(d, q, sex, rng)
        if len(quad) > len(q):
            x = x[np.linalg.norm(powers(x, 2) @ quad.T, axis=1) < 1.e-3]
        if len(x) < r:
            continue
        x = refine_points(x, quad, sex)
        sq = powers(x, 2)
        if active:
            try:
                return x[orthogonal_basis(sq, inv, r)]
            except ValueError:
                continue
        return x
    raise ValueError('spatial factorization failed')


def dark_space(data, d, r, rng):
    # In the all-dark case use the m-minors of the pencil of 8 sheets.
    # Their span is the space of products of m distinct lane-pair forms.
    # Its orthogonal complement is spanned by the m-th powers of points
    # where seven such linear forms vanish at once.
    m = r - 6
    eq = minor_polynomials(unit(data.reshape(8, -1)).reshape(8, d, d).transpose(1, 2, 0), m, True)
    dim = len(mono(8, m - 1))
    ker = null(eq, dim)
    b = slices(ker, 8, m)
    normalized = unit(data.reshape(8, -1))
    pts = pencil_points(b, rng)
    mats = (pts @ normalized).reshape(-1, d, d)
    u, sv, _ = np.linalg.svd(mats)
    # The range at each point is the span of an (m-1)-subset of true
    # directions. Intersect pairs of ranges and collect repeated lines.
    ids = np.argsort(sv[:, m - 1]/sv[:, m - 2])
    bases = u[ids, :, :m - 1]
    found = []
    for start in range(min(len(bases), 40)):
        a = bases[start]
        other = bases[start + 1:]
        if not len(other):
            break
        resid = a - other @ (other.transpose(0, 2, 1) @ a)
        _, s, v = np.linalg.svd(resid, full_matrices=False)
        viable = (s[:, -1] < 5e-4) & (s[:, -2] > 1.e-3)
        for direction in v[viable, -1] @ a.T:
            found.append(direction)
    cand = np.array(found)
    tree = cKDTree(powers(cand, 2))
    counts = tree.query_ball_point(powers(cand, 2), 1.e-3, return_length=True)
    lines = []
    for i in np.argsort(-counts):
        if lines and np.max(np.abs(lines @ cand[i])) > 1 - 1.e-5:
            continue
        idx = np.flatnonzero(np.abs(cand @ cand[i]) > 1 - 1.e-6)
        x = la.svd(cand[idx], full_matrices=False)[2][0]
        lines.append(x)
        if len(lines) == r:
            break
    return np.array(lines)


def choose_dark(x, r, active, span, F, data, h):
    # Active directions are distinguished by membership in range(F).
    # Only up to three zero-weight directions remain to be selected.
    sq = powers(x, 2)
    score = np.linalg.norm(sq - (sq @ span) @ span.T, axis=1)
    order = np.argsort(score)
    fixed = order[:active]
    rest = order[active:]
    needed = r - active
    if len(rest) == needed:
        return x[order]
    fourth = np.linalg.lstsq(np.einsum('ij,ik->ijk', sq[fixed], sq[fixed]).reshape(active, -1).T,
                             F.ravel(), rcond=None)[0] if active else np.array([])
    fourth = np.r_[fourth, np.zeros(needed)]
    best = np.inf
    for sub in it.combinations(rest, needed):
        select = np.r_[fixed, sub].astype(int)
        val = np.linalg.lstsq(sq[select].T, data.T, rcond=None)[0]
        a, b, c, e, l, m = val.T
        # g on a two-pole line is affine in p. Its norm in the
        # weighted Gram matrix must reproduce the fourth moment.
        gram = a*c - b*b
        res = c*l*l + a*m*m - 2*b*l*m - (x[select] @ h)**2*fourth*gram
        err = np.max(abs(res)/(1 + np.abs(val).max(1)**3))
        if err < min(best, 1e-5):
            try:
                pars = unpack(x[select], val, h, False)
            except (ValueError, np.linalg.LinAlgError):
                continue
            u, w, g, p, f = pars
            b = w/g**2
            if (np.max(abs(g)) > 2.0001 or np.min(abs(g)) < .4999 or np.max(abs(p)) > .9001
                or np.max(abs(b)) > 3.0001 or np.min(abs(b)) < .2499):
                continue
            xx = powers(u, 2)
            err += np.linalg.norm((xx.T*(w*g*g)) @ xx - F)/(1 + np.linalg.norm(F))
            if err < best:
                best = err
                answer = x[select]
    return answer


def polish(x, data, F, active):
    """Refit directions jointly with linear weights. Eliminate the linear
    coefficients by orthogonal projection at each Gauss-Newton step."""
    r, d = x.shape
    i, j = np.triu_indices(d)
    scale = weights(d, 2)
    n = len(i)
    for _ in range(8):
        sq = powers(x, 2)
        ds = (np.eye(d)[i]*x[:, j, None] + np.eye(d)[j]*x[:, i, None])*scale[:, None]
        def term(mat, deriv, target):
            a = mat.shape[0]
            c = np.linalg.lstsq(mat.T, target, rcond=None)[0]
            err = target - mat.T @ c
            grad = np.einsum('idl,ij->djil', deriv, c).reshape(len(mat.T), -1)
            grad -= mat.T @ np.linalg.lstsq(mat.T, grad, rcond=None)[0]
            jac = np.zeros((err.size, r*d))
            jac[:, :a*d] = grad.reshape(err.size, a*d)
            return err.ravel(), jac
        e, g = term(sq, ds, data.T)
        if active:
            y = sq[:active]
            dy = np.einsum('ijk,il->ijlk', ds[:active], y)
            ef, gf = term((y[:, :, None]*y[:, None, :]).reshape(active, n*n),
                         (dy + dy.swapaxes(1, 2)).reshape(active, n*n, d), F.reshape(-1, 1))
            e, g = np.r_[e, ef], np.vstack([g, gf])
        if np.linalg.norm(e) < 1.e-14:
            break
        # Constrain the update to the tangent spaces of the spheres.
        tang = np.eye(r)[:, :, None]*x[:, None, :]
        delta = np.linalg.lstsq(np.vstack([g, tang.reshape(r, -1)]), np.r_[e, np.zeros(r)], rcond=None)[0]
        x = unit(x + delta.reshape(r, d))
        if np.linalg.norm(delta) < 2.e-14:
            break
    return x


def bridge_fit(x, data, F, h):
    """Improve the spatial fit without losing the two-lane constraints.
    Keep the Gram determinants factored, avoiding cancellation in the
    coefficients of the expanded degree-six polynomials.
    """
    r, d = x.shape
    s = len(data)
    sq = powers(x, 2)
    c = np.linalg.lstsq(sq.T, data.T, rcond=None)[0]
    f = np.linalg.lstsq((sq[:, :, None]*sq[:, None, :]).reshape(r, -1).T, F.ravel(), rcond=None)[0]
    params = np.column_stack((x, c, f))
    npar = params.shape[1]
    i, j = np.triu_indices(d)
    def model(y):
        u = y[:, :d]
        z = y[:, d:-1]
        q = (u[:, i]*u[:, j])*weights(d, 2)
        fourth = q[:, :, None]*q[:, None, :]*y[:, -1, None, None]
        sheets = z[:, :, None]*q[:, None, :]
        a, b, c = z[:, :3].T
        def det(f, g, k):
            return a*(c*k - g*g) - b*(b*k - g*f) + f*(b*g - c*f)
        local = [(u*u).sum(1) - 1, det(z[:, 6], z[:, 7], (u @ h)**2*y[:, -1])]
        if s == 9:
            local.append(det(z[:, 3], z[:, 4], z[:, 8]))
        return np.hstack([fourth.reshape(r, -1), sheets.reshape(r, -1)]), np.column_stack(local)
    target = np.r_[F.ravel(), data.ravel()]
    for _ in range(7):
        mat, res = model(params)
        err = np.r_[target - mat.sum(0), -res.ravel()]
        aa, bb = [], []
        for l in range(npar):
            y = params.astype(complex)
            y[:, l] += 1j*1e-20
            a, b = model(y)
            aa.append(a.imag*1e20)
            bb.append(b.imag*1e20)
        j1 = np.stack(aa, axis=1).reshape(r*npar, -1).T
        j2 = np.stack(bb, axis=2)
        jac = np.vstack((j1, la.block_diag(*j2)))
        delta = np.linalg.lstsq(jac, err, rcond=1e-13)[0].reshape(r, npar)
        params += delta
        if np.linalg.norm(delta) < 1.e-13:
            break
    return unit(params[:, :d]), params[:, d:-1]


def roots(a, b, c, d):
    # Moments of a two-atom signed measure, in increasing order.
    t, s = np.linalg.solve([[a, b], [b, c]], [c, d])
    disc = s*s + 4*t
    if disc <= 0:
        raise ValueError()
    return (s + np.array([-1, 1])*np.sqrt(disc))*.5


def unpack(x, coeff, h, bridge):
    lanes = []
    for u, vals in zip(x, coeff):
        if bridge:
            c0, c1, c2, c3, c4, c5, t0, t1 = vals[:8]
            l, m = np.linalg.solve([[c0, c1], [c1, c2]], [c3, c4])
            # a*p = l + m*a at both atoms. Thus the a*p^2 reading
            # gives the moment at exponent -1 of a.
            cm = (c5 - m*m*c1 - 2*l*m*c0)/(l*l)
            a = roots(cm, c0, c1, c2)
            p = m + l/a
            f = a - p
        else:
            c0, c1, c2, c3, t0, t1 = vals
            if abs(c0*c2 - c1*c1) < 1.e-7:
                if abs(c0) < 1.e-8:
                    raise ValueError()
                lanes.append((u, c0, t0/(c0*(h @ u)), c1/c0, 0.))
                continue
            p = a = roots(c0, c1, c2, c3)
            f = np.zeros(2)
        w, wg = np.linalg.solve([np.ones(2), a], [[c0, t0], [c1, t1]]).T
        g = wg/(w*(h @ u))
        lanes.extend(zip([u, u], w, g, p, f))
    return tuple(map(np.array, zip(*lanes)))


def recover(cal):
    rng = np.random.default_rng(1263)
    d, r = cal['d'], cal['r']
    h = np.asarray(cal['pilot'])
    pairs = mono(d, 2)
    n = len(pairs)
    lookup = dict(zip(mono(d, 4), cal['quartic']))
    F = np.array([[lookup[tuple(sorted(i + j))] for j in pairs] for i in pairs])
    wt = weights(d, 2)
    F *= np.outer(wt, wt)
    bridge = 'bridge' in cal
    if bridge:
        physical = straighten(cal['bridge'])
        data = physical[:, *np.triu_indices(d)]*wt
    else:
        data = np.vstack((cal['curvature'], cal['skew']))*wt
    if bridge and np.linalg.norm(F) < 1.e-8:
        x = dark_space(physical, d, r, rng)
        active = 0
    else:
        u, s, v = la.svd(F)
        active = r if bridge else min(r, np.count_nonzero(s > max(1.e-11, 1.e-11*s[0])))
        inv = (v[:active].T/s[:active]) @ u[:, :active].T
        quad = v[r:] if active == r else null(np.vstack((F, data)), n - r).T
        sex = sextic_forms(d, inv, data, h) if bridge else []
        x = intersection(d, r, rng, quad, sex, inv, active == r)
        if active < r:
            x = choose_dark(x, r, active, u[:, :active], F, data, h)
    if bridge and active:
        x, coeff = bridge_fit(x, data, F, h)
    else:
        x = polish(x, data, F, active)
        coeff = np.linalg.lstsq(powers(x, 2).T, data.T, rcond=None)[0]
    return unpack(x, coeff, h, bridge)


def predict(cal, probes):
    u, w, g, p, f = recover(cal)
    b = w/(g*g)
    # Convolution with the impulse factors is the closed-form reset update.
    taps = np.vstack((np.ones(len(g)), (p + f)*p**np.arange(63)[:, None]))
    out = []
    for stream in probes:
        z = (np.asarray(stream)[::-1] @ u.T * taps[:len(stream)]).sum(0)*g
        out.append(float(b @ (np.tanh(.5 + z) - np.tanh(.5))))
    return out
