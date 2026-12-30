"""Two-clock rendezvous in the release frame; no discretization of the final times."""
import numpy as np
from scipy.spatial import cKDTree

TAU = 2*np.pi


def project(rate):
    # Log amplitudes translate under decay. Discard the span of the two clocks.
    u, s, _ = np.linalg.svd(rate, full_matrices=True)
    return u[:, int((s > 1e-12).sum()):]


def logamp(z):
    return np.log(np.maximum(1e-12, abs(z)))


def keep(score, n):
    return np.argpartition(score, n-1)[:n] if len(score) > n else np.arange(len(score))


def geared(m, left, right, use):
    """When angular rates are proportional only a combined phase is visible
    on the quiet channels. Use an excited mode to split that combined time.
    """
    omega = m.hold[use, 0].imag
    ratio = np.median(m.hold[use, 1].imag/omega)
    amp = np.minimum(abs(left[use]), abs(right[use]))
    angle = np.angle(right[use]/left[use])
    ref = (amp*omega).argmax()
    window = np.array([1., ratio])@m.windows
    lo, hi = (window*omega[ref]-angle[ref])/TAU
    total = (angle[ref]+TAU*np.arange(np.floor(lo), np.ceil(hi)+1))/omega[ref]
    for _ in range(2):
        err = (angle-total[:, None]*omega+np.pi) % TAU-np.pi
        total += err@(omega*amp**2)/np.sum((omega*amp)**2)
    cost = np.linalg.norm(amp*(np.exp(1j*(angle-total[:, None]*omega))-1), axis=1)
    out = []
    k = (abs(m.kick)*abs(m.hold[:, 1].imag)).argmax()
    a, b = m.hold[k]
    for u in total[keep(cost, 3)]:
        lo = max(m.windows[1, 0], (u-m.windows[0, 1])/ratio)
        hi = min(m.windows[1, 1], (u-m.windows[0, 0])/ratio)
        if hi < lo:
            continue
        if abs(m.kick[k]) > 1:
            mid = (hi+lo)/2
            forced = right[k]-left[k]*np.exp(a*u+(b-a*ratio)*mid)
            phase = np.angle(forced/m.kick[k])
            n0, n1 = (np.array([lo, hi])*b.imag-phase)/TAU
            t = (phase+TAU*np.arange(np.floor(n0), np.ceil(n1)+1))/b.imag
        else:
            t = np.linspace(lo, hi, 100)
        out.append(np.stack([u-ratio*t, t], axis=1))
    return np.vstack(out) if out else np.empty((0, 2))


def aliases(m, left, right, use):
    """Lift the wrapped angle of two strong independent modes. Enumerate cycles
    inside the timer box, not a Cartesian grid of both cycle numbers.
    """
    span = m.windows[:, 1]-m.windows[:, 0]
    w = m.hold[use].imag
    if np.linalg.cond(w) > 1e5:
        return geared(m, left, right, use)
    amp = np.minimum(abs(left[use]), abs(right[use]))
    p, q = (w*amp[:, None]).T
    i, j = np.unravel_index(abs(p[:, None]*q-q[:, None]*p).argmax(), (len(p), len(p)))
    (a, b), (c, d) = w[[i, j]]
    phase = np.angle(right[use[[i, j]]]/left[use[[i, j]]])-w[[i, j]]@m.windows[:, 0]
    y0 = phase[0]+TAU*np.arange(np.floor(-phase[0]/TAU), np.ceil((a*span[0]+b*span[1]-phase[0])/TAU)+1)
    # The first congruence cuts a line segment in the box.
    lo = np.maximum(-.12, (y0-b*(span[1]+.12))/a)
    hi = np.minimum(span[0]+.12, (y0+b*.12)/a)
    slope = c-d*a/b
    base = y0*(d/b)-phase[1]
    v, u = (base+lo*slope)/TAU, (base+hi*slope)/TAU
    start = np.ceil(np.minimum(v, u))
    count = np.maximum(0, np.floor(np.maximum(v, u))-start+1).astype(int)
    ids = np.repeat(np.arange(len(start)), count)
    n = np.arange(len(ids))+(start-np.cumsum(count)+count)[ids]
    x = (TAU*n-base[ids])/slope
    y = (y0[ids]-a*x)/b
    t = np.stack((x, y), axis=1)+m.windows[:, 0]
    # Near-proportional rates make the two-mode lift very noisy along the
    # weak direction. Polish with all quiet phases before adding the impulse.
    if np.linalg.cond(w) > 12:
        phase = np.angle(right[use]/left[use])
        correction = np.linalg.pinv(w*amp[:, None])*amp
        for _ in range(2):
            residual = (phase-t@w.T+np.pi) % TAU-np.pi
            t += residual@correction.T
    return t


def score_clocks(m, left, right, times):
    # A few iterations on the exact affine maps eliminate the phase error of
    # the seeds, including the transient at the latch. Try nearby aliases too.
    a, b = m.hold.T
    times = times.clip(*m.windows.T)
    for iteration in range(7):
        e, f = np.exp(times[:, :1]*a), np.exp(times[:, 1:]*b)
        src = left*e*f
        dst = src+m.kick*f
        diff = dst-right
        score = (abs(diff)**2).sum(1)
        if iteration == 6 or not len(score):
            break
        if iteration == 0:
            take = keep(score, 16)
            src, dst, diff, times = src[take], dst[take], diff[take], times[take]
        jac = np.stack([src*a, dst*b], axis=-1)
        j = np.concatenate([jac.real, jac.imag], axis=1)
        v = np.concatenate([diff.real, diff.imag], axis=1)
        jt = j.swapaxes(1, 2)
        change = np.linalg.solve(jt@j+1e-12*np.eye(2), jt@v[..., None])[:, :, 0]
        times = (times-change).clip(*m.windows.T)
    if len(score):
        i = score.argmin()
        return score[i], times[i]
    return np.inf, m.windows.mean(1)


def unforced(m, a, b, use, wide):
    # Index the quieter modes only. The rest still enter phase scoring,
    # the fixed-route constrained solve, and the final residual tests.
    swap = len(b) < len(a)
    p, q = (b, a) if swap else (a, b)
    basis = project(m.hold[use].real)
    shift = (.5 if not swap else -.5)*(m.hold[use].real@m.windows.mean(1))
    floor = 0 if wide else 3*np.sqrt(m.run['strain'])

    def index(z, bias):
        # Regularize weak channels about the centre of the timer box to
        # limit the effect of a close cancellation on log amplitude.
        return logamp(np.hypot(abs(z[:, use])*np.exp(bias), floor))@basis

    tree = cKDTree(index(q, -shift), leafsize=24)
    coords = index(p, shift)
    radius = .22 if wide else .16
    if not wide:
        dist, jj = tree.query(coords, distance_upper_bound=radius)
        ii = np.nonzero(np.isfinite(dist))[0]
        ii = ii[keep(dist[ii], 80)]
        ii = ii[np.argsort(dist[ii])]
        jj = jj[ii]
    else:
        # Near-coincident ports can hide the feasible pair behind dozens of
        # neighbours. Recover the whole local cloud; discount the log error
        # on weak channels by fitting decay to absolute (not relative) error.
        rows = tree.query_ball_point(coords, radius, return_sorted=False)
        size = np.fromiter(map(len, rows), int)
        ii = np.repeat(np.arange(len(p)), size)
        if not len(ii):
            return
        jj = np.fromiter((j for row in rows for j in row), int, count=len(ii))
        x, y = (jj, ii) if swap else (ii, jj)
        u, v = abs(a[x][:, use]), abs(b[y][:, use])
        decay = m.hold[use].real
        jac = decay*np.minimum(u, v)[..., None]
        dt = np.linalg.pinv(jac)@((logamp(v)-logamp(u))*np.minimum(u, v))[..., None]
        mag = u*np.exp(dt[:, :, 0].clip(*m.windows.T)@decay.T)
        score = np.linalg.norm(mag-v, axis=1)
        top = np.argsort(score)[:256]
        ii, jj = ii[top], jj[top]
    for k, j in zip(ii, jj):
        i, other = (j, k) if swap else (k, j)
        times = aliases(m, a[i], b[other], use)
        yield i, other, times


def transient(m, left, right, radius, density):
    """If the fixture kicks every mode, a two-clock log projection is false.
    Sweep the cheaper side through one hold, account for the impulse, then
    remove the *other* hold by projection. A sampled time only seeds refinement.
    """
    widths = np.diff(m.windows, axis=1).ravel()
    flip = len(right)*widths[1] < len(left)*widths[0]
    src, dst = (right, left) if flip else (left, right)
    first, second = (1, 0) if flip else (0, 1)
    sign = -1 if flip else 1
    a, b = sign*m.hold[:, [first, second]].T
    kick = sign*m.kick
    basis = project(b.real[:, None])
    tree = cKDTree(logamp(dst)@basis, leafsize=16)
    size = max(2, int(np.ceil(widths[first]*density))+1)
    grid = np.linspace(*m.windows[first], size)
    ex = np.exp(grid[:, None]*a)
    pairs = []
    for start in range(0, len(src)*size, 32768):
        idx = np.arange(start, min(start+32768, len(src)*size))
        p, q = divmod(idx, size)
        y = src[p]*ex[q]+kick
        d, jj = tree.query(logamp(y)@basis, distance_upper_bound=radius)
        ok = np.nonzero(np.isfinite(d))[0]
        for i in ok[keep(d[ok], 128)]:
            pairs.append((d[i], p[i], jj[i], q[i]))
    pairs.sort()
    for _, i, j, k in pairs[:400]:
        y = src[i]*ex[k]+kick
        mode = (np.minimum(abs(y), abs(dst[j]))*abs(b.imag)).argmax()
        angle = np.angle(dst[j, mode]/y[mode])
        bounds = np.sort((m.windows[second]*b[mode].imag-angle)/TAU)
        phases = np.arange(np.floor(bounds[0]), np.ceil(bounds[1])+1)
        free = (angle+TAU*phases)/b[mode].imag
        times = np.stack((np.full_like(free, grid[k]), free), axis=1)
        yield (j, i, times[:, ::-1]) if flip else (i, j, times)


def families(m):
    """Cluster near-coherent hold rates on the time scale of the order."""
    groups = []
    for k, rate in enumerate(m.hold):
        for members in groups:
            if max(abs(m.hold[members[0]]-rate)*m.windows[:, 1]) < .09:
                members.append(k)
                break
        else:
            groups.append([k])
    return [np.array(group) for group in groups if len(group) >= 3 and np.linalg.norm(m.kick[group]) > .1]


def signature(z, basis):
    # Remove the unknown phasor along the fixture kick. In each two-coordinate
    # section of the quotient use three coordinates invariant to common phase.
    out = []
    for cols, null in basis:
        v = z[:, cols]@null
        den = np.maximum((abs(v)**2).sum(axis=1), 1e-20)
        for i in range(v.shape[1]-1):
            x, y = v[:, i], v[:, i+1]
            prod = 2*x.conj()*y/den
            out.extend([(abs(x)**2-abs(y)**2)/den, prod.real, prod.imag])
    return np.stack(out, axis=1)


def coherent(m, left, right, bands, radius):
    basis = [(g, np.linalg.qr(m.kick[g, None].conj(), mode='complete')[0][:, 1:]) for g in bands]
    d, j = cKDTree(signature(right, basis), leafsize=16).query(signature(left, basis), distance_upper_bound=radius)
    ii = np.nonzero(np.isfinite(d))[0]
    ii = ii[keep(d[ii], 40)]
    for i in ii[np.argsort(d[ii])]:
        # Each band also gives the two hold phasors individually, modulo
        # full cycles. Lift the best conditioned one and test all bands.
        options = []
        for cols in bands:
            matrix = np.stack([left[i, cols], -right[j[i], cols]], axis=1)
            pair, _, _, sig = np.linalg.lstsq(matrix, -m.kick[cols], rcond=None)
            options.append((sig[-1], cols, pair))
        _, cols, pair = max(options, key=lambda x: x[0])
        grids = []
        for w, phi, window in zip(m.hold[cols].imag.mean(0)*[1, -1], np.angle(pair), m.windows):
            lo, hi = np.sort((window*w-phi)/TAU)
            grids.append((phi+TAU*np.arange(np.floor(lo), np.ceil(hi)+1))/w)
        times = np.stack(np.meshgrid(*grids), axis=-1).reshape(-1, 2)
        yield i, j[i], times


def candidates(m, a, b, wide=False):
    # Work in positive-frequency coordinates when the sensor is reversed.
    neg = m.hold[:, 0].imag < 0
    if neg.any():
        from copy import copy
        m = copy(m)
        m.hold = np.where(neg[:, None], m.hold.conj(), m.hold)
        m.kick = np.where(neg, m.kick.conj(), m.kick)
        a = np.where(neg, a.conj(), a)
        b = np.where(neg, b.conj(), b)
    scale = np.sqrt(m.run['strain'])
    quiet = np.where(abs(m.kick) <= .24*scale)[0]
    bands = families(m)
    if sum(len(g)-2 for g in bands) >= 4:
        seeds = coherent(m, a, b, bands, .31 if wide else .145)
    elif len(quiet) >= 7:
        seeds = unforced(m, a, b, quiet, wide)
    else:
        seeds = transient(m, a, b, .195 if wide else .123, 260 if wide else 65)
    scores = {}
    for i, j, times in seeds:
        score, clocks = score_clocks(m, a[i], b[j], times)
        if score < scores.get((i, j), (np.inf,))[0]:
            scores[i, j] = score, clocks
        if score < .8*scale**2:
            break
    for (i, j), (score, times) in sorted(scores.items(), key=lambda pair: pair[1][0]):
        yield i, j, times, np.sqrt(score)
