"""Recovery from merged softmax derivative measurements."""
import itertools as it
import math

import numpy as np
import scipy.linalg as la

from algebra import null, unit, random_frame, rank_one_space, orthogonal_basis


def polarize(n):
    pairs = list(it.combinations_with_replacement(range(n), 2))
    m = np.zeros((n, n, len(pairs)))
    for l, (i, j) in enumerate(pairs):
        if i == j:
            m[i, i, l]=1.
        else:
            m[i, j, l]=.5
            m[i, j, pairs.index((i, i))]=-.5
            m[i, j, pairs.index((j, j))]=-.5
            m[j, i]=m[i, j]
    return m


def reduce_overfull(tensor):
    # In the overcomplete case no single pencil separates all the heads.
    # Find symmetric X for which T_i X T_j = T_j X T_i. In head coordinates
    # these X have no cross-group terms. Their ranges are the direct sum
    # of the subspaces that annihilate all but one gain group.
    v, n, _ = tensor.shape
    i, j = np.triu_indices(n, 1)
    a, b = np.triu_indices(n)
    blocks = []
    for s, t in it.combinations(tensor, 2):
        def cross(i, j):
            return s[i[:, None], a]*t[j[:, None], b] + s[i[:, None], b]*t[j[:, None], a]
        blocks.append(cross(i, j) - cross(j, i))
    z = null(np.vstack(blocks), tol=5.e-11)
    mats = np.zeros((n, n, len(z.T)))
    mats[a, b] = z
    mats[b, a] += z
    u, s, _ = la.svd(mats.reshape(n, -1), full_matrices=False)
    return u[:, s > s[0]*1.e-7]


def gain_groups(tensor, H, rng):
    v, n, _=tensor.shape
    if H <= n:
        left = la.svd(np.hstack(tensor), full_matrices=False)[0][:, :H]
        right = left
    else:
        right = reduce_overfull(tensor)
        left = la.svd(np.hstack(tensor @ right), full_matrices=False)[0][:, :right.shape[1]]
    t = left.T @ tensor @ right
    if v == 1:
        return [(np.ones(1), left)]
    # Use well-separated projections of the gain lines.
    best_quality = -1
    for trial in range(8):
        a, b = np.einsum('ki,kmn->imn', random_frame(rng, v, 2), t)
        eig, z = la.eig(a, b)
        if np.max(abs(eig.imag)) > 1e-5 or not np.isfinite(eig).all():
            continue
        z = z * np.exp(-1j*np.angle(z[np.abs(z).argmax(0), np.arange(len(eig))]))
        images = (t @ z.real).transpose(2, 0, 1)
        u, s, _ = np.linalg.svd(images, full_matrices=False)
        groups = []
        cs = []
        for i, c in enumerate(u[:, :, 0]):
            for j, known in enumerate(cs):
                if abs(known @ c) > 1 - 1e-10:
                    groups[j].append(i)
                    break
            else:
                cs.append(c)
                groups.append([i])
        if sum(len(g) + (H - n if H > n else 0) for g in groups) != H:
            continue
        sep = np.array([eig[g[0]].real for g in groups])
        angles = np.arctan(sep)
        quality = np.min(abs(np.sin(angles[:, None] - angles)) + np.eye(len(groups)))
        if quality > best_quality:
            best_quality = quality
            best = []
            for g in groups:
                span = la.svd(np.hstack([z[:, g].real, z[:, g].imag]), full_matrices=False)[0][:, :len(g)]
                data = t @ span
                c = la.svd(data.reshape(v, -1), full_matrices=False)[0][:, 0]
                space = la.qr(left @ np.einsum('i,ijk->jk', c, data), mode='economic')[0]
                best.append((c, space))
    if H <= n:
        return best

    # With v-1 gains killed the remaining groups form a direct sum.
    # Intersect such sums to obtain each original full group space.
    cs = np.array([c for c, s in best])
    sizes = [s.shape[1] + H - n for c, s in best]
    orth = [[] for _ in best]
    for kill in it.combinations(range(len(cs)), v - 1):
        vec = null(cs[list(kill)], 1)[:, 0]
        comb = np.einsum('i,imn->mn', vec, tensor)
        live = [j for j in range(len(cs)) if j not in kill]
        ker = null(comb, n - sum(sizes[j] for j in live))
        for j in live:
            orth[j].append(ker.T)
    return [(c, null(np.vstack(orth[j]), sizes[j])) for j, c in enumerate(cs)]


def direct(cal):
    rng = np.random.default_rng(9738)
    q, k, v = cal['shape']
    H, n = cal['heads'], q*k
    linear = np.asarray(cal['slope']).reshape(n, v)*4.5
    tensor = np.einsum('ija,klb,abv->vikjl', polarize(q), polarize(k),
                       np.array(cal['curvature'])*13.5, optimize=True).reshape(v, n, n)
    groups = gain_groups(tensor, H, rng)
    # Solve for each group's second-order matrix, using its known column space.
    basis = np.hstack([np.kron(c[:, None], s) for c, s in groups])
    pieces = np.linalg.lstsq(basis, tensor.reshape(v*n, n), rcond=None)[0]
    lines = []
    offset = 0
    for c, space in groups:
        r = space.shape[1]
        part = pieces[offset:offset + r] @ space
        offset += r
        for trial in range(5):
            dirs = rank_one_space(space, q, k, rng)
            try:
                chosen = orthogonal_basis(dirs @ space, np.linalg.inv(part), r)
                lines.extend((u, c) for u in dirs[chosen])
                break
            except ValueError:
                if trial == 4:
                    raise
    u, c = map(np.array, zip(*lines))
    # First and second powers give c*t and c*t^2 separately.
    features = (u[:, :, None]*c[:, None, :]).reshape(H, -1)
    alpha = np.linalg.lstsq(features.T, linear.ravel(), rcond=None)[0]
    squares = np.einsum('iv,ij,ik->ivjk', c, u, u).reshape(H, -1)
    beta = np.linalg.lstsq(squares.T, tensor.ravel(), rcond=None)[0]
    scale = beta/alpha
    return (u*scale[:, None]).reshape(H, q, k), c*(alpha/scale)[:, None]


def panel_lines(panel, n, H, rng):
    loss = panel['loss']
    r = H + panel['pilot']
    i, j = np.triu_indices(n)
    keep = i < n - loss
    i, j = i[keep], j[keep]
    t = np.zeros((n, n, 3))
    t[i, j] = t[j, i] = np.array(panel['bridge'])
    # The skew matrix is the sum of z z^T tensored with [b]_cross.
    # Its leading block already has rank 2r. Its nullspace consists
    # precisely of the linear maps L taking z into the corresponding b.
    skew = np.zeros((n, n, 3, 3))
    skew[:, :, 1, 2], skew[:, :, 2, 0], skew[:, :, 0, 1] = t.transpose(2, 0, 1)
    skew -= skew.swapaxes(2, 3)
    skew = skew.transpose(0, 2, 1, 3).reshape(3*n, 3*n)
    if loss:
        m = 3*(n - loss)
        a, s, b = la.svd(skew[:m, :m])
        inverse = (b[:2*r].T/s[:2*r]) @ a[:, :2*r].T
        skew[m:, m:] = skew[m:, :m] @ inverse @ skew[:m, m:]
    ell = 3*n - 2*r
    linear = null(skew, ell).reshape(n, 3*ell).T
    q, tri = la.qr(linear, mode='economic')
    for trial in range(8):
        cand = rank_one_space(q, 3, ell, rng)
        if len(cand) < r:
            continue
        z = unit(la.solve_triangular(tri, q.T @ cand.T), 0)
        squares = z[i]*z[j]
        pickup = np.linalg.lstsq(squares, t[i, j], rcond=None)[0]
        order = np.argsort(-np.linalg.norm(pickup, axis=1))[:r]
        fit = squares[:, order] @ pickup[order]
        if np.linalg.norm(fit - t[i, j]) < 1.e-4*np.linalg.norm(t[i, j]):
            return z[:, order]
    raise ValueError('panel recovery failed')


def encode(z, angles):
    """Match the projective kernel of one panel to the encoder coordinates."""
    h = len(angles)
    co, si = np.cos(angles), np.sin(angles)
    best = np.inf
    for subset in it.combinations(range(z.shape[1]), h):
        zz = z[:, subset]
        k = null(zz, 2)
        order = np.argsort(np.arctan2(k[:, 1], k[:, 0])%np.pi)
        for sign in (1, -1):
            for start in range(h):
                perm = order[(start + sign*np.arange(h))%h]
                u = k[perm]
                eq = np.hstack((si[:, None]*u, -co[:, None]*u))
                _, s, b = la.svd(eq, full_matrices=False)
                if s[-1] < best:
                    best = s[-1]
                    scale = co*(u @ b[-1, :2]) + si*(u @ b[-1, 2:])
                    result = zz[:, perm]*scale
                    unused = [j for j in range(z.shape[1]) if j not in subset]
    return result, z[:, unused]


def polish_panel(panel, angles, projected, extra):
    # Fit in the encoder subspace. This removes the effect of conditioning
    # of the skew completion and of the projective coordinate match.
    n, h = projected.shape
    basis = null(np.array([np.cos(angles), np.sin(angles)]), n).T
    projected = projected*(np.sqrt(h)/np.linalg.norm(projected))
    z = np.hstack([projected, extra])
    if panel['pilot']:
        basis = la.block_diag(basis, 1.)
    a = z @ basis.T
    i, j = np.triu_indices(n)
    keep = i < n - panel['loss']
    i, j = i[keep], j[keep]
    data = np.array(panel['bridge'])
    data /= np.linalg.norm(data)
    for _ in range(3):
        z = a @ basis
        mat = z[i]*z[j]
        b = np.linalg.lstsq(mat, data, rcond=None)[0]
        residual = data - mat @ b
        # Project out the linear pickup variables.
        cols = np.eye(n)
        dz = (cols[i, :, None]*z[j, None, :] + cols[j, :, None]*z[i, None, :])
        jac = np.einsum('imr,kr,rl->ilmk', dz, basis, b, optimize=True)
        jac = jac.reshape(len(i), 3, -1)
        raw = jac.reshape(len(i), -1)
        jac = (raw - mat @ np.linalg.lstsq(mat, raw, rcond=None)[0]).reshape(len(i)*3, -1)
        da = la.lstsq(jac, residual.ravel(), cond=1e-10)[0].reshape(a.shape)
        a += da
        if np.linalg.norm(da) < 1e-13:
            break
    return (a @ basis)[:, :h]


def align(projections, drivers, uniform):
    """Undo the independent cyclic orders and scale each projected matrix."""
    p, n, h=projections.shape
    ker = null(drivers.T, p - 1).T.reshape(p - 1, p, n).transpose(1, 0, 2)
    constraint = ker @ projections
    def try_ordering(ordered):
        a = (ker @ ordered).reshape(p, -1)
        u, s, _ = la.svd(a, full_matrices=False)
        return s[-1], ordered*u[None, :, -1].reshape(p, 1, 1)

    if not uniform:
        return try_ordering(projections)[1]
    # Signed cyclic shifts are diagonal on odd Fourier frequencies.
    # A reversal acts as conjugation. Try the reversal flags and get
    # all relative phases from one (p-1) by p complex nullspace.
    freq = next(j for j in range(3, h, 2) if math.gcd(j, h) == 1)
    phase = np.exp(1j*np.pi*freq*np.arange(h)/h)
    data = constraint @ phase
    flags = np.array([(False,) + t for t in it.product((False, True), repeat=p - 1)])
    mats = np.where(flags[:, :, None], data.conj(), data).transpose(0, 2, 1)
    z = np.linalg.svd(mats)[2][:, -1].conj()
    z /= z[:, :1]
    ratio = z/np.maximum(np.abs(z), 1e-30)
    dist = np.abs((ratio[:, :, None]*phase).imag)
    loss = (dist.min(2)**2).sum(1)
    best = np.inf
    ids = np.arange(h)
    for trial in np.argsort(loss)[:10]:
        rev = np.where(flags[trial], -1, 1)
        # If old column j is put at new column s +/- j, its phase
        # gets multiplied by phase[s].
        shift = (-dist[trial].argmin(1))%h
        pos = rev[:, None]*(ids - shift[:, None])
        ordered = np.take_along_axis(projections, (pos%h)[:, None, :], axis=2)
        ordered *= (1 - 2*((pos//h)%2))[:, None, :]
        err, result = try_ordering(ordered)
        if err < best:
            best, answer = err, result
    return answer


def rotor(cal):
    rng = np.random.default_rng(48234)
    h = cal['heads']
    n = h - 2
    uniform = cal['encoder'] == 'uniform'
    angles = np.arange(h)*np.pi/h if uniform else np.array(cal['encoder'])
    panels = cal['panels']
    z = np.array([polish_panel(panel, angles, *encode(panel_lines(panel, n, h, rng), angles)) for panel in panels])
    drivers = np.vstack([panel['drives'] for panel in panels])
    proj = align(z, drivers, uniform)
    u = unit(np.linalg.lstsq(drivers, proj.reshape(-1, h), rcond=None)[0], 0)
    def read(key, divisor):
        rows = np.asarray(cal[key])
        return rows[:, :-1] @ u, rows[:, -1]*divisor

    rise, linear = read('rise', 4.5)
    bend, curved = read('bend', 13.5)
    spread, power = read('spread', 4.5**2)
    beta = np.linalg.solve(bend**2, curved)
    first = np.linalg.lstsq(rise, linear, rcond=None)[0]
    a, b = null(rise, 2).T
    features = np.array([2*first*a, 2*first*b, a*a, 2*a*b, b*b]).T
    x, y = np.linalg.solve(spread**2 @ features, power - spread**2 @ (first**2))[:2]
    alpha = first + x*a + y*b
    for _ in range(3):
        correction = np.linalg.lstsq(2*(spread**2*alpha) @ np.array([a, b]).T,
                                      power - spread**2 @ (alpha**2), rcond=None)[0]
        alpha += correction @ np.array([a, b])
    scale = beta/alpha
    return (u*scale).T.reshape(h, *cal['shape'][:2]), (alpha/scale)[:, None]


def predict(cal, probes):
    w, c = rotor(cal) if 'panels' in cal else direct(cal)
    h, q, k = w.shape
    wt = w.transpose(1, 0, 2).reshape(q, h*k)
    results = []
    for probe in probes:
        steps = probe['steps']
        tick, keep, query, key, value = zip(*steps)
        tick = np.asarray(tick)
        keep = np.asarray(keep, bool)
        keys = np.column_stack((key, np.zeros(len(tick))))
        queries = np.column_stack((query, np.zeros(len(tick))))
        weighted = np.array(value) @ c.T
        y = 0.
        for i, t in enumerate(tick):
            dt = t - tick[:i]
            vis = np.r_[np.flatnonzero(keep[:i] & (dt <= probe['window'])), i]
            if len(vis) == 1:
                y = float(weighted[i].sum())
                continue
            queries[i, -1] = math.tanh(y)
            d = t - tick[vis]
            keys[vis, -1] = d/(1. + d)
            logits = keys[vis] @ (queries[i] @ wt).reshape(h, k).T
            probs = np.exp(logits - logits.max(axis=0))
            y = float(((weighted[vis]*probs).sum(0)/probs.sum(0)).sum())
        results.append(y)
    return results
