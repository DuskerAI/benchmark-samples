"""Recover single-clock transfers in an arbitrary minimal realization."""
import itertools as it
from math import prod

import numpy as np
from scipy.linalg import eig, svd
from scipy.optimize import least_squares


def clocks(cal, L, R):
    a, k, d = (cal[f] for f in ('alphabet', 'stride', 'width'))
    blocks = np.linalg.pinv(L) @ cal['bursts'] @ np.linalg.pinv(R)
    # Both cuts of a stride+1 word must give the same transfer. This linear
    # system is much smaller than solving directly for a common set of roots.
    order = a * d * d
    gram = np.zeros((order, order))
    eye = np.eye(d)
    apart = a ** (k-1)
    for i, j in it.product(range(a), repeat=2):
        p = slice(i*d*d, (i+1)*d*d)
        q = slice(j*d*d, (j+1)*d*d)
        for mid in range(apart):
            right = np.kron(eye, blocks[mid*a+j].T)
            left = np.kron(blocks[i*apart+mid], eye)
            gram[p,p] += right.T @ right
            gram[q,q] += left.T @ left
            cross = right.T @ left
            gram[p,q] -= cross
            gram[q,p] -= cross.T
    spectrum, vectors = np.linalg.eigh(gram)
    zero = spectrum < spectrum[-1] * 1e-12
    basis = vectors[:, zero].T.reshape(-1, a, d, d) * np.sqrt(order / (d * zero.sum()))
    return basis, blocks


def split_clocks(basis, blocks, k):
    # A simple eigenline of a strobed linear combination is also an
    # eigenline of its single-clock root. Collect independent coordinates.
    n, a = basis.shape[:2]
    rows, options = [], []
    for mix in np.random.default_rng(278).normal(size=(5,a)):
        mix /= np.linalg.norm(mix)
        power = np.array([prod(x) for x in it.product(mix, repeat=k)])
        view = np.einsum('t,ntij->nij', mix, basis)
        vals, V = np.linalg.eig(np.einsum('t,tij->ij', power, blocks))
        if np.linalg.cond(V) > 1e6:
            continue
        for i, w in enumerate(np.linalg.inv(V)):
            lam = vals[i]
            if abs(lam) < 1e-5 or np.count_nonzero(abs(vals-lam) < 1e-6) != 1:
                continue
            coeff = (w @ view) @ V[:, i]
            roots = abs(lam)**(1/k) * np.exp(1j*(np.angle(lam)+2*np.pi*np.arange(k))/k)
            plane = np.array([coeff.real, coeff.imag])
            U, S, _ = svd(plane, full_matrices=True)
            rank = int((S > 1e-7).sum())
            if not rank:
                continue
            joined = rows + list((U.T @ plane)[:rank])
            if np.linalg.matrix_rank(joined, tol=1e-6) != len(joined):
                continue
            coords = U.T @ [roots.real, roots.imag]
            keep = np.all(abs(coords[rank:]) < 1e-7, axis=0)
            options.append(coords[:rank, keep].T)
            rows = joined
            if len(rows) == n:
                return np.linalg.solve(rows, np.array([np.concatenate(x) for x in it.product(*options)]).T).T
    return None


def polynomials(basis, blocks, k, levels, pairs):
    # Coefficients are indexed by commutative monomials in the unknown
    # coordinates; the matrix coefficients themselves stay ordered.
    n, a, d, _ = basis.shape
    terms = {(): np.eye(d)[None]}
    for _ in range(k):
        more = {}
        for mon, matrix in terms.items():
            for j in range(n):
                key = tuple(sorted(mon+(j,)))
                value = (matrix[:,None] @ basis[j]).reshape(-1,d,d)
                if key in more:
                    more[key] += value
                else:
                    more[key] = value
        terms = more
    terms[()] = -blocks
    table = np.stack([v.ravel() for v in terms.values()], axis=1)
    _, s, vt = svd(table, full_matrices=False)
    eq = [dict(zip(terms, row)) for row in vt[s > s[0]*1e-9]]
    for p, q, val in pairs:
        f = {(): -val}
        for i,j in it.product(range(n), repeat=2):
            key = tuple(sorted((i,j)))
            f[key] = f.get(key, 0.) + p[i]*q[j]
        eq.append(f)
    for p, val in levels:
        eq.append({(): -val, **{(i,): x for i,x in enumerate(p)}})
    return eq


def simultaneous_roots(eqs, n):
    # On repeated eigenspaces even a single burst has infinitely many roots.
    # In the finite quotient defined by all the telemetry, multiplication by
    # a generic linear form separates the admissible points.
    mon = [()]
    for degree in range(1, 11):
        prev = len(mon)
        mon.extend(it.combinations_with_replacement(range(n), degree))
        if degree < max(len(m) for e in eqs for m in e):
            continue
        index = {m: i for i,m in enumerate(mon)}
        equations = []
        for eq in eqs:
            limit = degree - max(map(len, eq))
            scale = np.linalg.norm(list(eq.values()))
            for m in mon:
                if len(m) > limit:
                    break
                row = np.zeros(len(mon))
                for key, value in eq.items():
                    row[index[tuple(sorted(m+key))]] = value / scale
                equations.append(row)
        _, s, vt = svd(equations, full_matrices=len(equations) < len(mon))
        Z = vt[np.count_nonzero(s > 2e-10*s[0]):].T
        if not Z.shape[1] or np.linalg.matrix_rank(Z[:prev], tol=1e-7) < Z.shape[1]:
            continue
        shift = np.zeros_like(Z[:prev])
        for j, c in enumerate(np.random.default_rng(147).normal(size=n)):
            shift += c * Z[[index[tuple(sorted(m+(j,)))] for m in mon[:prev]]]
        action = np.linalg.lstsq(Z[:prev], shift, rcond=None)[0]
        points = Z[:n+1] @ eig(action)[1]
        ratios = points[1:] / points[:1]
        return ratios[:,np.max(abs(ratios.imag),axis=0) < 1e-6].real.T
    raise ValueError('incomplete root space')


def identify(calibration):
    d = calibration['width']
    u, s, vt = svd(calibration['idle'], full_matrices=False)
    L = u[:, :d] * np.sqrt(s[:d])
    R = np.sqrt(s[:d, None]) * vt[:d]
    if 'shutters' in calibration:
        from shutter import recover
        return L, R, recover(calibration, L, R)
    if len(calibration['pairs']) >= calibration['alphabet'] * d * d:
        from coincidence import intensity
        ops = intensity(calibration, L, R)
        if ops is not None:
            return L, R, ops

    basis, blocks = clocks(calibration, L, R)
    k = calibration['stride']

    def tap(t):
        return ((t['launch'] @ L) @ basis[:,t['word'][0]]) @ (R @ t['pickup'])

    levels = [(tap(t), v) for t,v in calibration['levels']]
    pairs = [(tap(a), tap(b), v) for a,b,v in calibration['pairs']]
    signs = [tap(t)*sign for t,sign in calibration['polarity']]
    candidates = split_clocks(basis, blocks, k)
    if candidates is None:
        eqs = polynomials(basis, blocks, k, levels, pairs)
        candidates = simultaneous_roots(eqs, len(basis))
    if signs:
        candidates = candidates[np.all(candidates @ np.array(signs).T > 0., axis=1)]

    def residual(x):
        ops = np.einsum('b,btij->tij', x, basis)
        grid = ops
        for _ in range(k-1):
            grid = (grid[:,None] @ ops).reshape(-1, *ops.shape[1:])
        return np.concatenate([(grid-blocks).ravel(), [p@x-v for p,v in levels],
                               [(p@x)*(q@x)-v for p,q,v in pairs]])

    exact = [x for x in candidates if np.max(abs(residual(x))) < 1e-5]
    if len(exact) != 1:
        raise ValueError(f'{len(exact)} matching transfers')
    x = least_squares(residual, exact[0], method='lm').x
    return L, R, np.einsum('b,btij->tij', x, basis)


def predict(calibration, probes):
    L, R, ops = identify(calibration)
    scores = []
    for p in probes:
        state = p['launch'] @ L
        for token in p['word']:
            state = state @ ops[token]
        scores.append(float(state @ R @ p['pickup']))
    return scores
