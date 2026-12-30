"""Integrated polyphase meters, including the compact two-group fixture."""
import itertools as it
import math
import numpy as np
import scipy.linalg as la

from polyphase import roots, supports, real_type, arm, valid_coeff


def candidates(cal, samples):
    # A common left-out window is an annihilating polynomial. Extra
    # roots in the annulus are allowed and must be tested as alternatives.
    L = cal['period']
    w = np.asarray(cal['windows'])
    R = w.shape[0] - 1
    kernel = la.svd(samples)[2][-1]
    poly = kernel @ w
    poly /= np.max(abs(poly))
    while abs(poly[-1]) < 2.e-14:
        poly = poly[:-1]
    low, high = .992**L, .9995**L
    vals = np.roots(poly[::-1]).astype(complex)
    vals = list(vals[(abs(vals) > low - .005) & (abs(vals) < high + .005)])
    nodes = []
    while vals:
        v = vals.pop()
        cluster = [v]
        for z in vals[:]:
            if abs(z - v) < .005:
                vals.remove(z)
                cluster.append(z)
        k = len(cluster)
        z = np.mean(cluster)
        if k > 3 or z.imag < -1.e-6:
            continue
        if abs(z.imag) < 1.e-6:
            z = complex(z.real)
        # A repeated root is simple in the appropriate derivative.
        p = np.polynomial.polynomial.polyder(poly, k - 1)
        dp = np.polynomial.polynomial.polyder(p)
        for _ in range(3):
            z -= np.polynomial.polynomial.polyval(z, p)/np.polynomial.polynomial.polyval(z, dp)
        if low < abs(z) < high and (z.imag == 0 or z.imag >= .01999):
            nodes.append((z, k))
    compact = len(cal['ports']) == cal['width'] + 2 and len(cal['gains']) == 3
    for n in range(1, 5):
        for group in it.combinations(nodes, n):
            expanded = [u for z, k in group for u in ([z, z.conjugate()] if z.imag else [z])]
            if len(expanded) > 4 or (compact and len(expanded) != 2):
                continue
            if len(expanded)*cal['width'] > 24:
                continue
            if len(expanded) > n and L > 12:
                continue
            if any(abs(a - b) < .03999999 for a, b in it.combinations(expanded, 2)):
                continue
            if sum(k*(2 if z.imag else 1) for z, k in group) == R:
                yield group


def separate(cal, samples, group):
    # Polynomial coefficients in n*period/256 before integration.
    L = cal['period']
    W = np.array(cal['windows'])
    idx = np.arange(W.shape[1])
    cols, index = [], []
    for lam, deg in group:
        index.append(len(cols))
        for z in ([lam, lam.conjugate()] if lam.imag else [lam]):
            for j in range(deg):
                cols.append(W @ (z**idx*(idx*L/256.)**j))
    design = np.array(cols).T
    sol, _, rank, _ = np.linalg.lstsq(design, samples.T, rcond=1.e-12)
    if rank < len(cols) or la.norm(design @ sol - samples.T) > 2.e-6*la.norm(samples):
        return None
    return [sol[i:i + k] for i, (_, k) in zip(index, group)]


def project(a, y):
    """Batched least squares of small full-column-rank systems."""
    u, s, v = np.linalg.svd(a, full_matrices=False)
    return v.conj().swapaxes(-1, -2) @ ((u.conj().swapaxes(-1, -2) @ y)/
                                            np.maximum(s[..., None], 1.e-20))


class Group:
    def __init__(self, cal, lam, y, gains):
        L = cal['period']
        z = roots(lam, L)
        self.lam = lam
        self.z = z
        self.real = not lam.imag
        self.w = cal['width']
        self.supports = supports(L, self.w, real_type(lam))
        self.ap = np.array([arm(z, port, 'aperture') for port in cal['ports']]).transpose(1, 0, 2)
        self.echo = np.array([arm(z, port, 'echo') for port in cal['ports']]).transpose(1, 0, 2)
        self.Y = y[:, :, None]*gains
        self.top = self.Y[-1]
        self.degree = len(y) - 1
        t = np.arange(1, cal['taps'] + 1)
        self.jet = np.array([(t*L/256.)**j*lam**t for j in range(len(y))])
        self.idx = np.arange(len(self.supports))
        self.a = self.ap[0][:, self.supports].transpose(1, 0, 2)
        self.b = self.echo[0][:, self.supports].transpose(1, 0, 2)

    def gain_matrix(self, idx, v):
        d = self.a[idx] + v[:, None, None]*self.b[idx]
        neg = np.broadcast_to(-self.top[:, 1:], (len(idx),) + self.top[:, 1:].shape)
        return np.concatenate([d, neg], axis=2)

    def gain_vector(self, idx, v, with_deriv=False):
        a = self.gain_matrix(idx, v)
        y = self.top[None, :, :1]
        pinv = np.linalg.pinv(a, rcond=1.e-13)
        sol = pinv @ y
        if with_deriv:
            delta = -pinv @ (self.b[idx] @ sol[:, :self.w])
            return sol[:, self.w:, 0], delta[:, self.w:, 0]
        return sol[:, self.w:, 0]

    def standard(self):
        if not len(self.idx):
            return []
        # Project away all meter columns. D(2) has full column rank here.
        # A true setting gives eigenvalue 1/(2-v) in the reduced pencil.
        q = la.qr(self.top, mode='full')[0][:, self.top.shape[1]:].conj().T
        b = q @ self.b
        mat = project(q @ self.a + 2*b, b)
        eig = np.linalg.eigvals(mat)
        ids, j = np.nonzero(abs(eig) > .27)
        v = 2. - 1./eig[ids, j]
        keep = (abs(v) < 1.5*abs(self.lam) + 1e-4)
        if self.real:
            keep &= abs(v.imag) < 1.e-4
        ids, v = ids[keep], v[keep]
        h = self.gain_vector(ids, v)
        keep = ((abs(h.imag) < 1.e-4) & (abs(h) > .4999) & (abs(h) < 2.5001)).all(1)
        return self.complete(ids[keep], v[keep], h[keep].real)

    def complete(self, idx, v, gains):
        # Recover coefficients from high degree to low. At order j the
        # next unknown FIR moment occurs only along B times the top vector.
        if not len(v):
            return []
        h = np.column_stack((np.ones(len(v)), gains))
        support = self.supports[idx]
        a, b = (arm[:, :, support].transpose(0, 2, 1, 3) for arm in (self.ap, self.echo))
        d = [a[0] + v[:, None, None]*b[0]]
        obs = self.Y[:, None] @ h[None, :, :, None]
        top = project(d[0], obs[-1])
        scale = np.maximum(1.e-9, np.linalg.norm(obs[:, :, :, 0], axis=(0, 2)))
        keep = np.linalg.norm(d[0] @ top - obs[-1], axis=(1, 2)) < 5.e-5*scale
        keep &= np.max(abs(top[:, :, 0]), axis=1) < 1.0001
        if not keep.any():
            return []
        vectors = [top]
        jets = [v]
        for j in range(1, self.degree + 1):
            # Split D_j = known + jet_j * B_0.
            part = a[j].copy()
            for i in range(j):
                part += math.comb(j, i)*jets[i][:, None, None]*b[j - i]
            d.append(part)
            k = self.degree - j
            rem = obs[k].copy()
            for i, x in enumerate(vectors):
                rem -= math.comb(self.degree - i, k)*(d[j - i] @ x)
            system = np.concatenate([d[0], math.comb(self.degree, k)*(b[0] @ top)], axis=2)
            sol = project(system, rem)
            keep &= np.linalg.norm(system @ sol - rem, axis=(1, 2)) < 5.e-5*scale
            moment = sol[:, -1, 0]
            keep &= abs(moment) < 1.5*np.max(abs(self.jet[j])) + 1.e-5
            if self.real:
                keep &= abs(moment.imag) < 1.e-4
            vectors.append(sol[:, :self.w])
            jets.append(moment)
            d[-1] += moment[:, None, None]*b[0]
        result = []
        co = np.array(vectors[::-1])[:, :, :, 0]
        for i in np.flatnonzero(keep):
            if valid_coeff(co[:, i], tol=3.e-5):
                result.append((h[i], np.array(jets)[:, i], self.z[support[i]], co[:, i]))
        return result

    def curve(self):
        # With two extra ports the two unknown gains are rational functions
        # of v. Use homogeneous Cramer coordinates to avoid poles.
        t = np.exp(2j*np.pi*np.arange(self.w + 1)/(self.w + 1))
        D = self.a[:, None] + t[None, :, None, None]*self.b[:, None]
        values = []
        for i, j in [(1, 2), (2, 0), (0, 1)]:
            cols = np.broadcast_to(self.top[:, [i, j]], D.shape[:-1] + (2,))
            values.append(np.linalg.det(np.concatenate((D, cols), axis=-1)))
        curves = np.fft.fft(np.stack(values, axis=2), axis=1)/(self.w + 1)
        curves /= np.maximum(np.linalg.norm(curves, axis=(1, 2), keepdims=True), 1.e-100)
        return curves


def bezout(curves):
    # The Bezout matrix of a parametrized plane curve C(t). Contract
    # with y to get the coefficients of det(C(t),C(s),y)/(t-s).
    n, d, _ = curves.shape
    d -= 1
    b = np.zeros((n, d, d, 3), complex)
    for i in range(1, d + 1):
        for j in range(i):
            coeff = np.cross(curves[:, i], curves[:, j])
            for r in range(i - j):
                b[:, i - 1 - r, j + r] += coeff
    return b


def primitive_curves(curves):
    # Common factors of all three Cramer determinants are possible at
    # other settings. Detect them from the fixed Bezout nullspace and
    # replace a deficient parametrization by its primitive one.
    n, d, _ = curves.shape
    dims = np.full(n, d - 1)
    if n == 0:
        return curves, dims
    b = bezout(curves)
    stacked = b.transpose(0, 3, 1, 2).reshape(n, -1, d - 1)
    sv = np.linalg.svd(stacked, compute_uv=False)
    t = np.exp(2j*np.pi*np.arange(2*d)/(2*d))
    powers = t[:, None]**np.arange(d)
    for i in np.flatnonzero(sv[:, -1] < 1.e-10*sv[:, 0]):
        size = max(1, np.count_nonzero(sv[i] > 1.e-10*sv[i, 0]))
        # Solve C_primitive(t) cross C(t) = 0 in the lower degree.
        values = powers @ curves[i]
        cross = np.cross(values[:, None, :], np.eye(3)).transpose(0, 2, 1)
        mat = np.einsum('iab,ij->iajb', cross, powers[:, :size + 1])
        u, s, v = la.svd(mat.reshape(-1, 3*(size + 1)), full_matrices=False)
        if s[-1] < 1.e-8*s[0]:
            dims[i] = size
            curves[i, :size + 1] = v[-1].conj().reshape(size + 1, 3)
            curves[i, size + 1:] = 0.
    return curves, dims


def companion(p):
    # Roots of det(P(v)) for the small matrix polynomial P.
    n, d, m, _ = p.shape
    d -= 1
    a = np.zeros((n, m*d, m*d), dtype=p.dtype)
    a[:, :-m, m:] = np.eye((d - 1)*m)
    last = -p[:, :d].transpose(0, 2, 1, 3).reshape(n, m, m*d)
    val = np.full((n, m*d), np.inf + 0j)
    regular = np.linalg.cond(p[:, -1]) < 1.e9
    a[regular, -m:] = np.linalg.solve(p[regular, -1], last[regular])
    if regular.any():
        val[regular] = np.linalg.eigvals(a[regular])
    for i in np.flatnonzero(~regular):
        b = np.eye(m*d, dtype=p.dtype)
        b[-m:, -m:] = p[i, -1]
        a[i, -m:] = last[i]
        val[i] = la.eigvals(a[i], b, check_finite=False)
    return val


def compact_pair(groups):
    # Intersect the two rational gain curves, accounting for conjugation.
    g = groups[0]
    real = g.real
    curve = g.curve()
    if real:
        other = groups[1]
        right_curve, dims = primitive_curves(other.curve())
        indices = np.indices((len(curve), len(right_curve))).reshape(2, -1).T
    else:
        right_curve, dims = primitive_curves(curve.conj())
        indices = np.column_stack((g.idx, g.idx))
    if real:
        # Conjugate-closed supports have real curves up to one common
        # phase per determinant. Work with real companion matrices.
        def real_coefficients(arr):
            if not len(arr):
                return arr.real
            flat = arr.reshape(len(arr), -1)
            col = abs(flat).argmax(1)
            phase = np.angle(flat[np.arange(len(arr)), col])
            return (arr*np.exp(-1j*phase[:, None, None])).real
        curve = real_coefficients(curve)
        right_curve = real_coefficients(right_curve)
    b = bezout(right_curve)
    if real:
        b = b.real.copy()
    for i in np.flatnonzero(dims < g.w):
        b[i, dims[i]:, dims[i]:, 0] = np.eye(g.w - dims[i])
    for offset in range(0, len(indices), 300):
        ii, jj = indices[offset:offset + 300].T
        p = np.einsum('bti,bjki->btjk', curve[ii], b[jj])
        vals = companion(p)
        valid = abs(vals) < 1.5*abs(g.lam) + 1e-4
        if real:
            valid &= abs(vals.imag) < 1e-4
        a, k = np.nonzero(valid)
        ids, jds, v = ii[a], jj[a], vals[a, k]
        if not len(v):
            continue
        h = g.gain_vector(ids, v)
        mask = ((abs(h.imag) < .0002) & (abs(h) > .499) & (abs(h) < 2.501)).all(1)
        ids, jds, v, h = ids[mask], jds[mask], v[mask], h[mask]
        if not len(v):
            continue
        if real:
            # The kernel is the evaluation vector (1,u,...,u^(w-1)).
            y = np.column_stack((np.ones(len(h)), h))
            z = np.linalg.svd(np.einsum('bjki,bi->bjk', b[jds], y))[2][:, -1].conj()
            prev = z[:, :-1]*(np.arange(1, g.w) < dims[jds, None])
            u = ((prev.conj()*z[:, 1:]).sum(1)/
                 np.maximum(1.e-30, (abs(prev)**2).sum(1)))
            line = dims[jds] == 1
            if line.any():
                cs = right_curve[jds[line], :2]
                diff = cs[:, :, 1:] - cs[:, :, :1]*h[line, None, :]
                u[line] = -(diff[:, 0]*diff[:, 1].conj()).sum(1)/np.maximum(
                            1.e-30, (abs(diff[:, 1])**2).sum(1))
            mask = (abs(u.imag) < 1.e-3) & (abs(u) < 1.5*abs(other.lam) + .001)
            ids, jds, v, u = ids[mask], jds[mask], v[mask].real, u[mask].real
        if not len(v):
            continue
        # Newton refinement uses the unexpanded linear systems.
        for _ in range(3):
            h, dh = g.gain_vector(ids, v, True)
            if real:
                f, df = other.gain_vector(jds, u, True)
                jac = np.stack((dh.real, -df.real), axis=2)
                error = (h - f).real
            else:
                jac = np.stack((dh.imag, dh.real), axis=2)
                error = h.imag
            step = (np.linalg.pinv(jac) @ error[:, :, None])[:, :, 0]
            if real:
                v -= step[:, 0]
                u -= step[:, 1]
            else:
                v -= step[:, 0] + 1j*step[:, 1]
        h = g.gain_vector(ids, v)
        keep = ((abs(h.imag) < 1.e-4) & (abs(h) > .4999) & (abs(h) < 2.5001)).all(1)
        keep &= abs(v) < 1.5*abs(g.lam) + 1e-5
        if real:
            keep &= (abs(h - other.gain_vector(jds, u)) < 1.e-4).all(1)
            keep &= abs(u) < 1.5*abs(other.lam) + 1e-5
        if not keep.any():
            continue
        left = g.complete(ids[keep], v[keep], h[keep].real)
        if real:
            right = other.complete(jds[keep], u[keep], h[keep].real)
            yield from match_gains([left, right])
        else:
            for s in left:
                yield [s]


def match_gains(options):
    if any(not x for x in options):
        return
    # Match before taking products. The compact fixture can have many
    # individually feasible candidates on each real multiplier.
    first = min(range(len(options)), key=lambda i:len(options[i]))
    coordinates = [np.array([s[0] for s in entries]) for entries in options]
    for solution in options[first]:
        choices = []
        for j, entry in enumerate(options):
            if first == j:
                choices.append([solution])
            else:
                match = np.max(abs(coordinates[j] - solution[0]), axis=1) < 2.e-4
                if not match.any():
                    break
                choices.append([entry[k] for k in np.flatnonzero(match)])
        else:
            yield from it.product(*choices)


def fir_solution(groups, sol):
    a = np.vstack([g.jet for g in groups])
    y = np.concatenate([s[1] for s in sol])
    w = np.linalg.norm(a, axis=1)
    a, y = a/w[:, None], y/w
    mat = np.vstack([a.real, a.imag])
    rhs = np.r_[y.real, y.imag]
    x = np.linalg.lstsq(mat, rhs, rcond=None)[0]
    if la.norm(mat @ x - rhs) > 3.e-4:
        return None
    # Nearly equal multipliers can make the power basis for the FIR
    # poorly conditioned even when the required impulse is well determined.
    if np.sum(abs(x)) > 1.501:
        if np.linalg.cond(mat) < 1.e4:
            return None
        x = np.linalg.lstsq(mat, rhs, rcond=1.e-6)[0]
        if la.norm(mat @ x - rhs) > 3.e-4 or la.norm(x) > 1.51:
            return None
    if not np.isfinite(x).all():
        return None
    return x


def window_solution(cal):
    meters = np.asarray(cal['gains'])
    known = next(i for i, g in enumerate(meters) if g is not None)
    selector = np.eye(len(meters))[[p['meter'] for p in cal['ports']]]
    gains = selector[:, [known] + [i for i in range(len(meters)) if i != known]]
    gains[:, 0] /= meters[known]
    samples = np.array([p['samples'] for p in cal['ports']])
    compact = len(samples) == cal['width'] + 2 and len(meters) == 3
    for group in candidates(cal, samples):
        readings = separate(cal, samples, group)
        if readings is None:
            continue
        groups = [Group(cal, lam, y, gains) for (lam, k), y in zip(group, readings)]
        if compact:
            options = compact_pair(groups)
        else:
            lists = [None]*len(groups)
            for i in sorted(range(len(groups)), key=lambda j:len(groups[j].idx)):
                lists[i] = groups[i].standard()
                if not lists[i]:
                    break
            options = match_gains(lists)
        for sol in options:
            fir = fir_solution(groups, sol)
            if fir is None:
                continue
            from refine import window_operator, refine
            factors = [(s[2], g.degree + 1, not g.real) for g, s in zip(groups, sol)]
            refined = refine(factors, *window_operator(cal, gains), fir)
            if refined is not None:
                return refined
    raise ValueError('No window spectrum')
