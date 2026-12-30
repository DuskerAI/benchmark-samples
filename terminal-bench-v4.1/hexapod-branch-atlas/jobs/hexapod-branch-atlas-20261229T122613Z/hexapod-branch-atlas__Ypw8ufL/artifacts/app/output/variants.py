"""Resolve individual nearby ports at a candidate latch time."""
import numpy as np
from paths import best_indices
from refine import Fit, Motion, metric, stack_real


def near_sums(U, V, h, cap):
    # Factor the projected minimum-strain metric. For a fixed hold the
    # modal error is a sum of two terms, one from each bank.
    vals, basis = np.linalg.eigh(h)
    factor = basis*np.sqrt(np.maximum(vals, 0.))
    a, b = U @ factor, V @ factor
    s = (2.*a) @ b.T
    s += np.sum(a*a, axis=1)[:, None]
    s += np.sum(b*b, axis=1)
    idx = best_indices(s.ravel(), cap)
    return np.divmod(idx, len(b))


def periods(D):
    """Find a common or nearly common oscillation period on each timer.

    The winding numbers need not agree in sign or magnitude. Damping
    and small frequency offsets are retained as a slow change per cycle.
    """
    period = np.zeros(2)
    slow = np.zeros((D.nm, 2), complex)
    for j, rate in enumerate((D.r, D.t)):
        omega = rate.imag
        top = np.max(abs(omega), initial=0.)
        for n in range(1, 25):
            if top*np.ptp(D.windows[j]) < 2*np.pi*n:
                break
            order = np.rint(omega*(n/top))
            base = (order @ omega)/(order @ order)
            if np.max(abs(omega-base*order)) < min(.04, .012*base):
                period[j] = 2*np.pi/base
                slow[:, j] = rate - 1j*base*order
                break
    return period, slow


def beam(D, choices, hold, W, width=4200):
    """Select port combinations when the full product is too large.

    Estimate the response change for each individual substitution. Rank
    partial assignments in the projected strain metric, adding the
    covariance of the remaining port choices until they are resolved.
    The final shortlist is re-evaluated using the actual clocks and poses.
    """
    ids = np.r_[:D.n0, D.n0+1:D.n+1]
    choices = [choices[i] for i in ids]

    def edge_list(indices):
        ports = np.column_stack((indices, np.zeros(len(indices), int)))
        return np.column_stack([ix[ports[:, j], ports[:, k]] for ix, (j, k)
                                in zip(D.index, D.ends)]).astype(np.int16)

    base = np.array([g[0] for g in choices])
    indices = np.tile(base, (sum(map(len, choices)), 1))
    k = 0
    for j, g in enumerate(choices):
        indices[k:k+len(g), j] = g
        k += len(g)
    edges = edge_list(indices)
    lt = D.response(edges[:, :D.n0+1], 0)
    rt = D.response(edges[:, D.n0+1:], 1)
    after = np.exp(D.h[edges[:, D.n0+1:]].sum(1)[:, None]*D.move)
    z = ((lt*np.exp(hold[0]*D.r)+D.kick)*np.exp(hold[1]*D.t)-rt)*after
    vals, basis = np.linalg.eigh(W)
    response = stack_real(z.T).T @ (basis*np.sqrt(np.maximum(vals, 0.)))
    r = response[:1].copy()
    groups = {}
    scale = D.dim/max(.01, D.budget)
    H = np.eye(len(W))
    k = 0
    for j, g in enumerate(choices):
        a = response[k:k+len(g)] - response[0]
        k += len(g)
        if len(g)>1:
            r += a.mean(0)
            a -= a.mean(0)
            var = scale*(a.T @ a)/len(g)
            groups[j] = a, var
            H += var
    ports = base[None, :]
    while groups:
        inv = np.linalg.inv(H)
        j = max(groups, key=lambda i: np.sum(groups[i][1]*inv))
        a, var = groups.pop(j)
        H -= var
        inv = np.linalg.inv(H)
        # Each row is a partial assignment, each column one extension.
        score = np.einsum('ij,ij->i', r @ inv, r)[:, None] + 2.*(r @ (inv @ a.T))
        score += np.einsum('ij,ij->i', a @ inv, a)
        parents, col = np.divmod(best_indices(score.ravel(), width), len(a))
        r = r[parents]+a[col]
        ports = ports[parents]
        ports[:, j] = np.array(choices[j])[col]
    return edge_list(ports)


def variants(D, G, a, b, hold, cap=64, drift=None):
    """Resolve the individual ports, also testing nearby oscillation cycles."""
    edges = np.r_[a, b]
    choices = [lookup[e] for e, lookup in zip(edges, G.local)]
    sizes = [len(g) for g in choices]
    count0 = np.prod(sizes[:D.n0+1])
    count1 = np.prod(sizes[D.n0+1:])
    f = Fit(Motion(D, edges), hold)
    W, correction = metric(D, f.jz)
    first = np.exp(D.r*hold[0])
    second = np.exp(D.t*hold[1])
    after = f.motion.after
    period, slow = drift if drift is not None else (np.zeros(2), None)
    cycle = np.any(period > 0.)
    if not cycle and count0 == count1 == 1:
        z = stack_real(f.z)
        return [(float(z @ W @ z), edges, hold)]

    joint = W
    if cycle:
        # For ranking the port combinations, relax the winding counts to
        # real numbers. Project out their two additional derivatives.
        sens = np.divide(f.jz[:, -2:], np.stack((D.r, D.t), axis=1),
                         where=np.stack((D.r, D.t), axis=1) != 0,
                         out=np.zeros_like(f.jz[:, -2:]))
        slow_j = stack_real(sens*slow*period)
        lt, rt = D.windows.T-hold
        safe = np.where(period > 0, period, np.inf)
        lo, hi = np.ceil(lt/safe), np.floor(rt/safe)
        L = slow_j.T @ W
        H = L @ slow_j
        H += np.diag(.01/np.maximum(hi-lo, 1.)**2)
        update = np.linalg.solve(H, L)
        joint = W - L.T @ update
    large = count0*count1 > 14000000 or max(count0, count1)>16000
    if large:
        e = beam(D, choices, hold, joint, 9000 if cap > 100 else 4200)
        A, B = e[:, :D.n0+1], e[:, D.n0+1:]
    else:
        A = G.expand(D, a, 0)
        B = G.expand(D, b, 1)
    aa = D.response(A, 0)*first
    bb = -D.response(B, 1)*after
    late = second*after
    u = stack_real(((aa+D.kick)*late).T).T
    v = stack_real(bb.T).T
    if large:
        i = j = np.arange(len(e))
    else:
        i, j = near_sums(u, v, joint, max(5000, 30*cap))
        e = np.column_stack((A[i], B[j]))
    z = u[i]+v[j]
    if cycle:
        # Re-evaluate the exponential envelopes and restore integer
        # windings. The fast phase is free in the subsequent local fit.
        wind = np.zeros((len(i), 2))
        for _ in range(3):
            wind -= z @ update.T
            np.clip(wind, lo, hi, out=wind)
            delta = wind*period
            y = ((aa[i]*np.exp(delta[:, :1]*slow[:, 0])+D.kick)
                 * np.exp(delta[:, 1:]*slow[:, 1])*late + bb[j])
            z = stack_real(y.T).T
        wind = np.rint(wind)
        times = hold + wind*period
        y = ((aa[i]*np.exp((wind*period)[:, :1]*slow[:, 0])+D.kick)
             * np.exp((wind*period)[:, 1:]*slow[:, 1])*late + bb[j])
        z = stack_real(y.T).T
    cost = np.einsum('ij,ij->i', z @ W, z)
    dx = z @ correction.T
    # Linearized thermal and geometric constraints are useful even before
    # optimizing an individual port assignment.
    hj = f.jh
    heat = D.H[e].sum(1) + dx[:, :-2] @ hj.T
    over = np.maximum((heat-D.heat)/f.hscale, 0.)
    cost += 2*np.sum(over.reshape(len(i), -1, 6).max(1)**2, axis=1)
    tr = np.zeros((len(i), D.n+1, 2))
    tr[:, :D.n] = dx[:, :-2].reshape(-1, D.n, 2)
    margin = D.cl[e] + np.einsum('nsij,nsij->ns', D.cgrad[e], tr[:, D.ends])
    cost += 2*np.sum((np.minimum(margin, 0.) / np.maximum(.05, D.cscale[e]))**2, axis=1)
    cost += np.sum(np.minimum(D.sl[e].min(axis=1), 0.)**2, axis=1)
    return [(float(cost[k]), e[k], times[k] if cycle else hold) for k in cost.argsort()[:cap]]
