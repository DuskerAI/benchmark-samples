"""Volterra rack: recover the spatial support, then separate temporal lanes."""

from itertools import combinations, combinations_with_replacement

import numpy as np
from scipy.linalg import eigh, qr, solve_triangular


def _terms(d, degree):
    return list(combinations_with_replacement(range(d), degree))


def _squares(lines):
    i, j = np.triu_indices(lines.shape[1])
    return (lines[:, i] * lines[:, j]).T


def _kernel(system, count):
    upper, perm = qr(system, mode='r', pivoting=True)
    rank = system.shape[1] - count
    basis = np.empty((system.shape[1], count))
    basis[perm[rank:]] = np.eye(count)
    basis[perm[:rank]] = solve_triangular(upper[:rank, :rank], -upper[:rank, rank:])
    return qr(basis, mode='economic')[0]


def _powers(d, quadrics, sextics, count):
    # Interpolate the complete intersection in degree sum(degree_i - 1).
    # For the sparse legacy racks, surplus quadrics cut away any residual
    # points by degree d-1 (the retained points span projective space).
    degree = d - 1 + 4 * len(sextics)
    cols = {term: j for j, term in enumerate(_terms(d, degree))}
    blocks = [(eq, _terms(d, n), _terms(d, degree - n))
              for eq, n in ((quadrics, 2), (sextics, 6)) if len(eq)]
    nr = sum(len(eq) * len(mult) for eq, _, mult in blocks)
    system = np.zeros((nr, len(cols)))
    row = 0
    for eq, terms, mult in blocks:
        for monomial in mult:
            selected = [cols[tuple(sorted(monomial + m))] for m in terms]
            system[row:row + len(eq), selected] = eq
            row += len(eq)
    basis = _kernel(system, count)

    # Multiplication by each variable, dualized.
    smaller = _terms(d, degree - 1)
    return np.array([basis[[cols[tuple(sorted(m + (i,)))] for m in smaller]]
                     for i in range(d)])


def _directions(d, r, equations, sextics=()):
    # Replacing a quadric by a sextic triples the Bezout count.
    n = 2**(d - 1) * 3**len(sextics) if len(equations) <= d - 1 else r
    c = _powers(d, equations, sextics, n)

    # Prolong once without constructing another Macaulay matrix.
    # A symmetric degree-d form has slices y_i satisfying C_i y_j = C_j y_i.
    # The following Gram matrix is for precisely these linear constraints.
    gram = -np.einsum('jka,ikb->iajb', c, c, optimize=True)
    diagonal = np.arange(d)
    gram[diagonal, :, diagonal, :] += np.einsum('ika,ikb->ab', c, c)
    kernel = eigh(gram.reshape(d * n, d * n), subset_by_index=(0, n - 1))[1]
    slices = kernel.reshape(d, n, n)

    # In the unknown evaluation bases the slices are diagonal, with
    # entries v_i. Choose a nonsingular projective chart and separate
    # the points with a generic linear form in that chart.
    rng = np.random.default_rng(23071)
    forms = rng.normal(size=(9, d))
    forms /= np.linalg.norm(forms, axis=1, keepdims=True)
    pencils = (forms @ slices.reshape(d, -1)).reshape(-1, n, n)
    chart = min(pencils[:-1], key=np.linalg.cond)
    _, coordinates = np.linalg.eig(np.linalg.solve(chart, pencils[-1]))
    images = (slices @ coordinates).transpose(2, 0, 1)
    vectors = np.linalg.svd(images, full_matrices=False)[0][:, :, 0]
    pivot = vectors[np.arange(n), np.abs(vectors).argmax(axis=1)]
    vectors = vectors / pivot[:, None]
    real = vectors[np.max(np.abs(vectors.imag), axis=1) < 1e-6].real
    real /= np.linalg.norm(real, axis=1, keepdims=True)

    # Polish against the original quadrics rather than propagating the
    # conditioning of the degree-d powers into the temporal separation.
    gradients = np.zeros((len(equations), d, d))
    i, j = np.triu_indices(d)
    gradients[:, i, j] = equations
    gradients[:, j, i] += equations
    if len(sextics):
        indices = np.array(_terms(d, 6)).T
        masks = [np.eye(d)[idx] for idx in indices]
    for v in real:
        for _ in range(3):
            jac = gradients @ v
            rhs = -0.5 * (jac @ v)
            if len(sextics):
                parts = v[indices]
                rhs = np.r_[rhs, -sextics @ parts.prod(axis=0)]
                deriv = sum(mask * np.prod(np.delete(parts, k, axis=0), axis=0)[:, None]
                            for k, mask in enumerate(masks))
                jac = np.vstack((jac, sextics @ deriv))
            delta = np.linalg.lstsq(np.vstack((jac, v)), np.r_[rhs, 0.0], rcond=None)[0]
            v += delta
            if np.linalg.norm(delta) < 1e-14:
                break
    return real / np.linalg.norm(real, axis=1, keepdims=True)


def _cliques(edges, pool, size):
    if size == 0:
        yield []
        return
    for j, i in enumerate(pool[:len(pool) - size + 1]):
        neighbors = [k for k in pool[j + 1:] if edges[i, k]]
        if len(neighbors) >= size - 1:
            for rest in _cliques(edges, neighbors, size - 1):
                yield [i, *rest]


def _completions(lines, squares, quartic, data, pilot, complement, r):
    # The range of F contains exactly the visible squares. Work in
    # its quotient, of dimension <= 3, rather than refitting the entire
    # spatial basis for each possible set of missing lines.
    visible = np.linalg.norm(complement.T @ squares, axis=0) < 1e-6
    known = np.flatnonzero(visible)
    n = len(known)
    residual = np.linalg.svd(complement.T @ data, full_matrices=False)[0][:, :r-n]
    dual = np.linalg.pinv(np.column_stack((squares[:, known], complement @ residual)))
    moments = dual @ data
    coords = (dual @ squares).T
    tails = np.array(list(combinations(np.flatnonzero(~visible), r-n)))
    pivots = coords[tails, n:].transpose(0, 2, 1)
    sv = np.linalg.svdvals(pivots)
    independent = sv[:, -1] > 1e-10 * sv[:, 0]
    tails = tails[independent]
    dark = np.linalg.solve(pivots[independent], moments[None, n:])
    bright = moments[:n] - coords[tails, :n].transpose(0, 2, 1) @ dark

    # Each line's Gram on (1, p, g*(h.u)) has at most two signed
    # atoms. Reject whole batches via its determinant before extracting
    # poles and enforcing the bounds and all six moments individually.
    bottom = np.zeros(r)
    bottom[:n] = np.diag(dual[:n] @ quartic @ dual[:n].T) * (lines[known] @ pilot)**2
    h0, h1, h2, _, t0, t1 = np.concatenate((bright, dark), axis=1).transpose(2, 0, 1)
    det = (h0*h2 - h1*h1)*bottom - h0*t1*t1 - h2*t0*t0 + 2*h1*t0*t1
    scale = (np.abs(h0*h2) + h1*h1)*np.abs(bottom) + np.abs(h0)*t1*t1 + np.abs(h2)*t0*t0
    for tail in tails[np.all(np.abs(det) < 1e-7*(1 + scale), axis=1)]:
        yield [*known, *tail]


def _supports(lines, quartic, r, data, pilot):
    squares = _squares(lines)
    total = squares.shape[1]
    if total == r:
        yield list(range(r))
        return
    u, s, _ = np.linalg.svd(quartic)
    rank = np.count_nonzero(s > s[0] * 1e-10)
    if rank < r:
        yield from _completions(lines, squares, quartic, data, pilot, u[:, rank:], r)
    else:
        # For F = A diag(alpha) A.T, A.T F^+ A = diag(1 / alpha).
        # This works with mixed signs too; do not whiten as if F were PSD.
        metric = np.linalg.pinv(quartic, rcond=1e-10, hermitian=True)
        products = squares.T @ metric @ squares
        edges = np.abs(products) < 1e-6
        yield from _cliques(edges, list(range(total)), r)


def _lanes(lines, pilot, data, quartic):
    projection = lines @ pilot
    if np.min(np.abs(projection)) < 0.12 - 1e-6:
        return None
    squares = _squares(lines)
    dual = np.linalg.pinv(squares)
    if np.max(np.abs(dual @ squares - np.eye(len(lines)))) > 1e-6:
        return None
    alpha = dual @ quartic @ dual.T
    if np.max(np.abs(alpha - np.diag(np.diag(alpha)))) > 1e-6:
        return None
    h = dual @ data
    h[:, 4:] /= projection[:, None]
    # Unmix the two exponential sequences on each line. The Hankel
    # determinant is exactly zero for one pole, bounded away from zero
    # for two even when the zeroth moment itself cancels.
    lanes = []
    for i, (h0, h1, h2, h3, t0, t1) in enumerate(h):
        det = h0 * h2 - h1 * h1
        if abs(det) < 1e-6:
            if abs(h0) < 0.06:
                return None
            poles = np.array([h1 / h0])
            weights = np.array([h0])
            skew = np.array([t0])
        else:
            a = (h0 * h3 - h1 * h2) / det
            c = (h2 * h2 - h1 * h3) / det
            disc = a * a + 4 * c
            if disc < 0.04 - 1e-6:
                return None
            gap = np.sqrt(disc)
            poles = np.array([a - gap, a + gap]) / 2
            weights = np.array([poles[1] * h0 - h1, h1 - poles[0] * h0]) / gap
            skew = np.array([poles[1] * t0 - t1, t1 - poles[0] * t0]) / gap
        if np.min(np.abs(weights)) < 0.06 or np.max(np.abs(poles)) > 0.900001:
            return None
        gains = skew / weights
        if np.min(np.abs(gains)) < 0.499999 or np.max(np.abs(gains)) > 2.000001:
            return None
        output = weights / gains**2
        if np.min(np.abs(output)) < 0.249999 or np.max(np.abs(output)) > 3.000001:
            return None
        # Surplus real points can pass the spatial tests, particularly
        # with vanished quartic totals. Require the same lanes to explain
        # *all* calibration orders and lags.
        moments = poles[:, None] ** np.arange(4)
        if (abs(weights @ gains**2 - alpha[i, i]) > 1e-6
                or np.max(np.abs(weights @ moments - h[i, :4])) > 1e-6
                or np.max(np.abs(skew @ moments[:, :2] - h[i, 4:])) > 1e-6):
            return None
        lanes.extend((g * lines[i], p, b) for g, p, b in zip(gains, poles, output))
    return lanes


def _legacy(calibration, quartic, data):
    d, r = calibration['d'], calibration['r']
    u = np.linalg.svd(np.column_stack((quartic, data)))[0]
    directions = _directions(d, r, u[:, r:].T)
    for support in _supports(directions, quartic, r, data, calibration['pilot']):
        lanes = _lanes(directions[support], calibration['pilot'], data, quartic)
        if lanes is not None:
            return [(drive, pole, weight, 0.0) for drive, pole, weight in lanes]
    raise ValueError('No physical Volterra support')


def _register(bridge):
    # Y = L H R^T. The left symmetrizer is R L^{-1}, with positive
    # trace and determinant one. Neither L nor R need be symmetric.
    d = bridge.shape[-1]
    i, j = np.triu_indices(d, 1)
    product = np.einsum('ia,tbj->tijab', np.eye(d), bridge)
    constraints = (product[:, i, j] - product[:, j, i]).reshape(-1, d*d)
    w = np.linalg.svd(constraints, full_matrices=False)[2][-1].reshape(d, d)
    w *= np.sign(np.trace(w)) / abs(np.linalg.det(w))**(1/d)
    left_inv = (np.eye(d) + w) / 2
    right_inv = (np.eye(d) + np.linalg.inv(w)) / 2
    sheets = left_inv @ bridge @ right_inv.T
    return (sheets + sheets.transpose(0, 2, 1)) / 2


def _sextics(d, pilot, quartic, data):
    # At an actual direction v, v^2 F^+ applied to a sheet evaluates
    # its coefficient on that line, divided by the quartic coefficient.
    # Each three-by-three Gram below then has just two signed atoms.
    # Rows are the sampled functions 1, a, g(h.v) or 1, a, a*p.
    coeff = np.linalg.pinv(quartic, hermitian=True) @ data
    pairs = _terms(d, 2)
    cols = {m: i for i, m in enumerate(_terms(d, 6))}
    indices = [cols[tuple(sorted(x + y + z))] for x in pairs for y in pairs for z in pairs]

    def determinant(x, y, z):
        a, b, c = coeff[:, :3].T
        polynomial = np.einsum('i,j,k->ijk', a, c, z)
        polynomial -= np.einsum('i,j,k->ijk', b, b, z)
        polynomial += 2 * np.einsum('i,j,k->ijk', b, x, y)
        polynomial -= np.einsum('i,j,k->ijk', a, y, y)
        polynomial -= np.einsum('i,j,k->ijk', c, x, x)
        return np.bincount(indices, weights=polynomial.ravel())

    pilot2 = np.array([pilot[i]*pilot[j]*(1 if i == j else 2) for i, j in pairs])
    result = [determinant(coeff[:, 6], coeff[:, 7], pilot2)]
    if coeff.shape[1] == 9:
        result.append(determinant(coeff[:, 3], coeff[:, 4], coeff[:, 8]))
    return qr(np.array(result).T, mode='economic')[0].T


def _minor_coefficients(matrices, order):
    # Lift all order-m minors of sum x_i H_i as homogeneous polynomials
    # in x by Laplace expansion, sharing all preceding-order cofactors.
    s, d, _ = matrices.shape
    smaller = {(): 0}
    prev = np.ones((1, 1, 1))
    for k in range(1, order + 1):
        subsets = list(combinations(range(d), k))
        terms = {term: i for i, term in enumerate(_terms(s, k))}
        poly = np.zeros((len(terms), len(subsets), len(subsets)))
        first = np.array([s[0] for s in subsets])
        rows = np.array([smaller[s[1:]] for s in subsets])
        for j in range(k):
            cols = np.array([smaller[s[:j] + s[j+1:]] for s in subsets])
            minors = prev[:, rows[:, None], cols]
            picked = [s[j] for s in subsets]
            for i, mat in enumerate(matrices):
                out = [terms[tuple(sorted(t + (i,)))] for t in _terms(s, k - 1)]
                poly[out] += (-1)**j * minors * mat[first[:, None], picked]
        smaller = {subset: i for i, subset in enumerate(subsets)}
        prev = poly
    return poly.reshape(len(poly), -1).T


def _dark_directions(d, r, data):
    # Whiten the sheet space without requiring a definite element.
    s = data.shape[1]
    packed = qr(data, mode='economic')[0]
    i, j = np.triu_indices(d)
    mats = np.empty((s, d, d))
    mats[:, i, j] = mats[:, j, i] = packed.T
    # A mixture of rank <= k = r-s+1 annihilates exactly s-1 lines:
    # the independent compounds force all (k+1)-fold products to vanish.
    # Each surviving k-subset gives one point. Their k-th powers
    # interpolate (the corresponding product vanishes at all the others).
    k = r - s + 1
    basis = _kernel(_minor_coefficients(mats, k + 1), len(_terms(s, k)))
    idx = {m: t for t, m in enumerate(_terms(s, k + 1))}
    smaller = _terms(s, k)
    slices = np.array([basis[[idx[tuple(sorted(m + (a,)))] for m in smaller]]
                       for a in range(s)])
    # A generic linear pencil diagonalizes all these evaluations.
    rng = np.random.default_rng(514)
    x, y = rng.normal(size=(2, s))
    f, g = np.einsum('ij,jkl->ikl', [x, y], slices)
    vectors = np.linalg.eig(np.linalg.solve(f, g))[1].real
    images = (slices @ vectors).transpose(2, 0, 1)
    points = np.linalg.svd(images, full_matrices=False)[0][:, :, 0]
    for step in range(4):
        mixtures = np.einsum('ts,sij->tij', points, mats)
        frames = np.linalg.svd(mixtures)[0]
        if step < 3:
            # Project back onto the determinantal locus. Its tangent
            # constraints are exactly the lower-right null blocks.
            z = frames[:, :, k:]
            tangent = np.einsum('tia,sij,tjb->tabs', z, mats, z, optimize=True)
            points = np.linalg.svd(tangent.reshape(len(z), -1, s), full_matrices=False)[2][:, -1]

    # Each pair of k-subspaces whose supports meet in a single line
    # reveals that line. Here 2k <= d, so no forced intersections.
    spans = frames[:, :, :k]
    lines = []
    for n, space in enumerate(spans[:-1]):
        left, sigma, _ = np.linalg.svd(space.T @ spans[n+1:])
        candidates = np.flatnonzero((sigma[:, 0] > 1 - 1e-11) & (sigma[:, 1] < 1 - 1e-6))
        for t in candidates[np.argsort(sigma[candidates, 1])]:
            u = space @ left[t, :, 0]
            if all(abs(u @ v) < 1 - 1e-6 for v in lines):
                lines.append(u)
                if len(lines) == r:
                    return np.array(lines)
    raise ValueError('Incomplete dark span')


def _delayed(lines, pilot, data, quartic):
    dual = np.linalg.pinv(_squares(lines))
    moments = dual @ data
    alpha = np.diag(dual @ quartic @ dual.T)
    lanes = []
    for u, h, q in zip(lines, moments, alpha):
        h0, h1, h11, h2, h12, h3, t0, t1 = h[:8]
        # On two atoms a*p = A + B*a. Thus the third response
        # a*p^2 = A^2/a + 2AB + B^2*a supplies a negative moment.
        A, B = np.linalg.solve([[h0, h1], [h1, h11]], [h2, h12])
        inv = (h3 - 2*A*B*h0 - B*B*h1) / (A*A)
        prod, neg_sum = np.linalg.solve([[inv, h0], [h0, h1]], [-h1, -h11])
        gap = np.sqrt(neg_sum**2 - 4*prod)
        taps = (-neg_sum + np.array([-gap, gap])) / 2
        poles = B + A / taps
        hg = u @ pilot
        weights, tilted = np.linalg.solve([np.ones(2), taps], [[h0, t0], [h1, t1]]).T
        gains = tilted / (weights * hg)
        if abs(weights @ gains**2 - q) > 1e-6:
            raise ValueError('Inconsistent delayed derivatives')
        lanes.extend((g*u, p, w/g**2, a-p) for g, p, w, a in zip(gains, poles, weights, taps))
    return lanes


def _bridge(calibration, quartic):
    d, r, pilot = (calibration[k] for k in ('d', 'r', 'pilot'))
    sheets = _register(np.array(calibration['bridge']))
    i, j = np.triu_indices(d)
    data = sheets[:, i, j].T
    if np.linalg.norm(quartic) < 1e-9:
        lines = _dark_directions(d, r, data)
    else:
        quadrics = np.linalg.svd(quartic)[0][:, r:].T
        sextics = _sextics(d, pilot, quartic, data)
        directions = _directions(d, r, quadrics, sextics)
        support = next(_supports(directions, quartic, r, data, pilot))
        lines = directions[support]
    return _delayed(lines, pilot, data, quartic)


def predict(calibration, probes):
    d = calibration['d']
    pairs = _terms(d, 2)
    values = dict(zip(_terms(d, 4), calibration['quartic']))
    quartic = np.array([[values[tuple(sorted(x + y))] for y in pairs] for x in pairs])
    if 'bridge' in calibration:
        lanes = _bridge(calibration, quartic)
    else:
        data = np.array(calibration['curvature'] + calibration['skew']).T
        lanes = _legacy(calibration, quartic, data)
    filters, poles, output, taps = map(np.array, zip(*lanes))
    baseline = np.tanh(0.5)
    answers = []
    for stream in probes:
        state = np.zeros_like(poles)
        drives = np.asarray(stream) @ filters.T
        state += drives[0]
        for t in range(1, len(drives)):
            state *= poles
            state += drives[t] + taps * drives[t - 1]
        answers.append(float(output @ (np.tanh(0.5 + state) - baseline)))
    return answers
