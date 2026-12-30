"""Reconstruct the attention bank from merged softmax derivatives."""

from itertools import combinations_with_replacement
from math import gcd, tanh

import numpy as np
from scipy.linalg import eig, svd


def _polarizer(n):
    pairs = list(combinations_with_replacement(range(n), 2))
    p = np.zeros((n, n, len(pairs)))
    for r, (i, j) in enumerate(pairs):
        if i == j:
            p[i, i, r] = 1
        else:
            p[i, j, r] = 0.5
            p[i, j, [pairs.index((i, i)), pairs.index((j, j))]] = -0.5
            p[j, i] = p[i, j]
    return p


def _measurements(cal):
    q, k, v = cal['shape']
    # P'(0) = 2/9 and P''(0) = 2/27. Each head's quadratic
    # coefficients are separately symmetric in query and key indices.
    first = np.asarray(cal['slope']).reshape(q * k, v).T * 4.5
    second = np.einsum('ila,jmb,abv->vijlm', _polarizer(q), _polarizer(k),
                       cal['curvature'], optimize=True)
    return first, second.reshape(v, q * k, q * k) * 13.5


def _lift(maps):
    """Impose maps[i] x[j] = maps[j] x[i] on a tuple of input vectors."""
    v, rows, cols = maps.shape
    i, j = np.triu_indices(v, 1)
    eq = np.zeros((len(i), rows, v, cols))
    eq[np.arange(len(i)), :, i] = maps[j]
    eq[np.arange(len(i)), :, j] = -maps[i]
    _, s, vt = svd(eq.reshape(-1, v * cols), full_matrices=False)
    return vt[np.count_nonzero(s > 1e-9 * s[0]):].T.reshape(v, cols, -1)


def _groups(second, heads, rng):
    v, n, _ = second.shape
    if heads <= n:
        size = heads
        frame = svd(second.reshape(-1, n), full_matrices=False)[2][:size].T
        if v == 1:
            return [(np.ones(1), frame)]
        bank = frame.T @ second @ frame
    else:
        # A pencil of the raw slices can be defective or even identically
        # singular. Write W for the columns of flattened heads and J for
        # ker W. Each group block J_i has full column rank by deletion.
        # In the first lift the skew residual before applying W lies in J,
        # and its group i rows lie in c_i wedge R^v. These exterior spaces
        # have zero common intersection (at least three independent lines),
        # so W_i^T X = d_i c_i^T for each group separately.
        #
        # Lifting again replaces c_i by c_i squared. Those squares are
        # independent: a product of two linear forms can kill every other
        # line. Thus the compatibility condition with J now forces each
        # J_i^T d_i = 0 separately. The result is an ordinary simultaneous
        # pencil with multiplicities r_i - dim J, no spurious directions.
        lifted = _lift(_lift(second))
        _, rows, size = lifted.shape
        images = lifted.transpose(1, 0, 2).reshape(rows, -1)
        basis = svd(images, full_matrices=False)[0][:, :size]
        bank = basis.T @ lifted
    mixtures = rng.normal(size=(12, v)) @ bank.reshape(v, -1)
    mixtures = mixtures.reshape(-1, size, size)
    base = mixtures[np.argmin(np.linalg.cond(mixtures))]
    _, vectors = eig(np.einsum('i,ijk->jk', rng.normal(size=v), bank), base)
    lines = []
    counts = []
    for x in vectors.T:
        images = bank @ x
        ref = base @ x
        line = (images @ ref.conj() / np.vdot(ref, ref)).real
        for j, other in enumerate(lines):
            if np.linalg.norm(other - line) < 1e-7 * np.linalg.norm(line):
                counts[j] += 1
                break
        else:
            lines.append(line)
            counts.append(1)

    groups = []
    ranks = np.asarray(counts) + max(0, heads - n)
    for i, line in enumerate(lines):
        r = ranks[i]
        if heads <= n:
            constraints = (bank - line[:, None, None] * base).reshape(-1, size)
            kernel = svd(constraints, full_matrices=False)[2][-r:].T
            space = np.linalg.qr(frame @ (base @ kernel))[0]
        else:
            # Null out v-1 lines per contraction. Two surviving sums
            # intersect exactly in this group and omit a common group.
            rest = [j for j in range(len(lines)) if j != i]
            exclusions = [rest[:v - 1], rest[1 - v:]]
            equations = []
            for excluded in exclusions:
                normal = svd(np.asarray(lines)[excluded])[2][-1]
                moment = np.einsum('i,ijk->jk', normal, second)
                rank = heads - ranks[excluded].sum()
                equations.append(svd(moment)[2][rank:])
            space = svd(np.vstack(equations))[2][-r:].T
        groups.append((line / np.linalg.norm(line), space))
    return groups


def _rank_one_rays(space, q, k, rng):
    """Intersect a linear space with the two-factor Segre variety."""
    r = space.shape[1]
    if r == 1:
        return space
    f = np.linalg.qr(space, mode='complete')[0][:, r:].T.reshape(-1, q, k)
    # Each biform f(a,b) vanishes on every candidate. Prolong it by
    # a-monomials, leaving the b-degree at one. At degree (k,1) the
    # right kernel is spanned by the distinct lifted points.
    previous = r
    for degree in range(2, k + 1):
        upper = {m: i for i, m in enumerate(combinations_with_replacement(range(q), degree))}
        lower = combinations_with_replacement(range(q), degree - 1)
        shifts = np.array([[upper[tuple(sorted(m + (j,)))] for j in range(q)] for m in lower])
        eq = np.zeros((len(shifts), len(f), len(upper), k))
        for i, cols in enumerate(shifts):
            eq[i][:, cols] = f
        eq = eq.reshape(-1, len(upper) * k)
        _, s, vh = svd(eq, full_matrices=eq.shape[0] < eq.shape[1])
        kernel = vh[np.count_nonzero(s > 1e-9):].T
        count = kernel.shape[1]
        if count == r or degree == k or (degree > 2 and count == previous and q == 3):
            break
        previous = count

    # The q slices evaluate the same monomials times one extra a_j.
    # A pencil recovers columns of the evaluation basis up to scale.
    lifts = kernel.reshape(len(upper), k, count)[shifts]
    slices = lifts.transpose(1, 0, 2, 3).reshape(q, -1, count)
    trials = (rng.normal(size=(10, q)) @ slices.reshape(q, -1)).reshape(10, -1, count)
    denominator = trials[np.argmin(np.linalg.cond(trials))]
    numerator = np.einsum('i,ijk->jk', rng.normal(size=q), slices)
    roots, vec = eig(np.linalg.lstsq(denominator, numerator, rcond=None)[0])
    real = np.abs(roots.imag) < 1e-7
    rows = lifts.reshape(-1, q * k, count) @ vec[:, real].real
    norms = np.linalg.norm(rows, axis=1)
    best = norms.argmax(axis=0)
    return (rows[best, :, np.arange(len(best))] / norms.max(axis=0)[:, None]).T


def _support(coords, moment):
    # In a basis diagonalizing this signed moment by congruence,
    # distinct atoms are orthogonal under the inverse form.
    r, count = coords.shape
    if r == count:
        return coords
    metric = np.linalg.solve(moment, coords)
    residual = np.abs(coords.T @ metric) / np.linalg.norm(metric, axis=0)
    adjacent = np.maximum(residual, residual.T) < 1e-6

    def clique(indices, need):
        if need == 0:
            return []
        for j in range(len(indices) - need + 1):
            i = indices[j]
            tail = indices[j + 1:]
            rest = clique(tail[adjacent[i, tail]], need - 1)
            if rest is not None:
                return [i, *rest]
        return None

    return coords[:, clique(np.arange(count), r)]


def _recover(cal):
    if 'panels' in cal:
        return _rotor(cal)
    rng = np.random.default_rng(0)
    q, k, v = cal['shape']
    first, second = _measurements(cal)
    groups = _groups(second, cal['heads'], rng)
    # Demix both moments using the now known line-times-space bases.
    design = np.hstack([np.kron(line[:, None], space) for line, space in groups])
    rhs = np.concatenate((first[..., None], second), axis=2).reshape(v * q * k, -1)
    local = np.linalg.lstsq(design, rhs, rcond=None)[0]
    weights, gains = [], []
    for line, space in groups:
        r = space.shape[1]
        block, local = local[:r], local[r:]
        moment = block[:, 1:] @ space
        rays = _rank_one_rays(space, q, k, rng)
        coords = _support(space.T @ rays, moment)
        # A head with gain g and scale s contributes gs and gs^2.
        inv = np.linalg.inv(coords)
        alpha = inv @ block[:, 0]
        beta = np.diag(inv @ moment @ inv.T)
        weights.append((space @ coords * (beta / alpha)).T)
        gains.append(np.outer(alpha * alpha / beta, line))
    return np.vstack(weights).reshape(-1, q, k), np.vstack(gains)


def _panel(panel, heads, rng):
    """Use the exterior product on the three unknown pickup coefficients."""
    n = heads - 2
    m = n - panel['loss']
    count = heads + panel['pilot']
    i, j = np.triu_indices(n)
    i, j = i[i < m], j[i < m]
    a = np.zeros((n, n, 3))
    a[i, j] = a[j, i] = panel['bridge']
    x, y, z = a.transpose(2, 0, 1)
    o = np.zeros_like(x)
    skew = np.block([[o, -z, y], [z, o, -x], [-y, x, o]])
    # Each atom contributes rank two. The surviving principal block
    # already has that full rank, so even its missing corners are forced.
    seen = np.tile(np.arange(n) < m, 3)
    if m < n:
        cross = skew[np.ix_(~seen, seen)]
        inv = np.linalg.pinv(skew[np.ix_(seen, seen)], rcond=1e-10)
        skew[np.ix_(~seen, ~seen)] = -cross @ inv @ cross.T
    # A kernel vector reshaped to 3 x n sends each atom to its pickup
    # line. Intersect this family of rank-one tests simultaneously.
    ker = svd(skew)[2][2 * count:].reshape(-1, 3, n)
    maps = ker.transpose(1, 0, 2).reshape(-1, n)
    span, upper = np.linalg.qr(maps)
    rays = _rank_one_rays(span, 3, len(ker), rng)
    points = np.linalg.solve(upper, span.T @ rays)
    points /= np.linalg.norm(points, axis=0)
    atoms = (points[i] * points[j])
    coeff = np.linalg.lstsq(atoms, panel['bridge'], rcond=None)[0]
    support = np.argsort(np.linalg.norm(coeff, axis=1))[-count:]
    return points[:, support]


def _register(points, phase, regular):
    """Order and rescale a projective cloud by its two linear relations."""
    h = len(phase)
    best = np.inf
    # Deleting a possible pilot leaves a rank n configuration with
    # nullity two. In the projective line incidence preserves cyclic
    # order up to reversal, even when the columns have unknown signs.
    for drop in range(points.shape[1]) if points.shape[1] > h else [None]:
        frame = points if drop is None else np.delete(points, drop, axis=1)
        g = svd(frame)[2][-2:]
        order = np.argsort(np.arctan2(g[1], g[0]) % np.pi)
        for sign in ([1] if regular else [1, -1]):
            for shift in range(1 if regular else h):
                z = frame[:, order[(sign * np.arange(h) + shift) % h]]
                equations = np.vstack([z * row for row in phase.T])
                _, s, vt = svd(equations, full_matrices=False)
                if s[-1] < best:
                    result = z * vt[-1]
                    best = s[-1]
    return result


def _synchronize(frames, products):
    # With uniform phases, columns are samples on an antiperiodic
    # lattice. Shifts on it multiply an odd harmonic by a root of
    # unity; reflection conjugates it. Use a primitive harmonic other
    # than the suppressed fundamental. Fix the first panel's gauge.
    p, _, h = frames.shape
    frequency = next(j for j in range(3, h, 2) if gcd(h, j) == 1)
    wave = np.exp((1j * np.pi * frequency / h) * np.arange(h))
    image = products @ wave
    # Each choice of orientation determines the complex panel scales
    # by p-1 constraints. Only the true one has all phases on-grid.
    bits = (np.arange(2 ** (p - 1))[:, None] >> np.arange(p - 1)) & 1
    systems = np.where(bits[:, None, :], image[1:].T.conj(), image[1:].T)
    factors = np.linalg.solve(systems, -image[0, :, None])[..., 0]
    error = np.abs(np.sin(h * np.angle(factors))).max(axis=1)
    which = error.argmin()
    for r, (bit, factor) in enumerate(zip(bits[which], factors[which]), 1):
        sign = 1 - 2 * bit
        shift = np.abs((factor * wave ** sign).imag).argmin()
        idx = sign * np.arange(h) + shift
        frames[r] = frames[r][:, idx % h] * np.where(idx % (2 * h) < h, 1, -1)


def _rotor(cal):
    q, k, _ = cal['shape']
    h = cal['heads']
    n = h - 2
    regular = cal['encoder'] == 'uniform'
    angles = np.pi * np.arange(h) / h if regular else np.asarray(cal['encoder'])
    phase = np.stack([np.cos(angles), np.sin(angles)], axis=1)
    rng = np.random.default_rng(82)
    frames = np.array([_register(_panel(panel, h, rng), phase, regular)
                       for panel in cal['panels']])
    p = len(frames)
    sensing = np.vstack([panel['drives'] for panel in cal['panels']])
    checks = svd(sensing)[0][:, q * k:].T.reshape(p - 1, p, n).transpose(1, 0, 2)
    if regular:
        _synchronize(frames, checks @ frames)
    # The remaining ambiguity is one real scale per panel.
    products = (checks @ frames).reshape(p, -1)
    scales = svd(products, full_matrices=False)[0][:, -1]
    lifted = (frames * scales[:, None, None]).reshape(p * n, h)
    directions = np.linalg.lstsq(sensing, lifted, rcond=None)[0]
    directions /= np.linalg.norm(directions, axis=0)

    # A unit ray times scale s contributes alpha=g*s and beta=g*s*s.
    # The linear trace leaves a two-dimensional affine ambiguity in
    # alpha. The spread trace is linear in its componentwise square.
    def trace(kind):
        readings = np.asarray(cal[kind])
        return readings[:, :-1] @ directions, readings[:, -1]

    rise, f = trace('rise')
    bend, b = trace('bend')
    spread, w = trace('spread')
    beta = np.linalg.solve(bend**2, b * 13.5)
    a = np.linalg.lstsq(rise, f * 4.5, rcond=None)[0]
    u, v = svd(rise)[2][-2:]
    lifted = np.stack([2*a*u, 2*a*v, u*u, 2*u*v, v*v], axis=1)
    power = spread**2
    x = np.linalg.solve(power @ lifted, w * 4.5**2 - power @ (a*a))
    alpha = a + x[0]*u + x[1]*v
    weights = (directions * (beta / alpha)).T.reshape(h, q, k)
    return weights, (alpha**2 / beta)[:, None]


def predict(calibration, probes):
    weights, gains = _recover(calibration)
    result = []
    for probe in probes:
        window = probe['window']
        y = 0.0
        cache = []
        for tick, keep, query, key, value in probe['steps']:
            cache = [row for row in cache if tick - row[0] <= window]
            cache.append((tick, key, value))
            keys = np.array([[*k, (tick - t) / (1 + tick - t)] for t, k, _ in cache])
            values = np.array([x for _, _, x in cache])
            logits = (np.array([*query, tanh(y)]) @ weights) @ keys.T
            mass = np.exp(logits - logits.max(axis=1, keepdims=True))
            y = float(np.sum(((mass / mass.sum(axis=1, keepdims=True)) @ values) * gains))
            if not keep:
                cache.pop()
        result.append(y)
    return result
