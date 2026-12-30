"""Build trimmed-bank reachability frontiers in the two fixture frames."""
import numpy as np
from plant import dot


def expense(m, left, right, guard, stroke):
    # A displacement of the crown by v changes an actuator length or the
    # distance from its closed segment by at most |v|. Bound required slider
    # effort for every edge, independently of the actual choice of trims.
    p = np.repeat(left, len(right), 0)
    q = np.tile(right, (len(left), 1))
    fraction = np.linspace(0., 1., 25)
    u = m.legs(p, q, fraction)
    g = guard[:3]+fraction[:, None]*(guard[3:6]-guard[:3])
    d = g[:, None, None]-m.a
    length = np.linalg.norm(u, axis=-1)
    lam = np.clip(dot(d, u)/length**2, 0., 1.)
    dist = np.linalg.norm(d-u*lam[..., None], axis=-1)
    shortage = np.maximum(guard[6]+8-dist, np.maximum(m.low-length, length-m.high))
    miss = shortage.max((2, 3)).clip(min=0)
    op = np.linalg.norm(m.adjust[stroke], ord=2, axis=(1, 2))
    bound = ((1-fraction)*op[0])**2+(fraction*op[1])**2
    return (miss**2/np.maximum(bound, 1e-20)).max(1).reshape(len(left), len(right))


def frontier(m, bank):
    """Apply each affine stroke map (or inverse) to feasible partial routes."""
    nodes = m.nodes[bank]
    offset = 0 if bank == 0 else len(m.nodes[0])-1
    steps = []
    for j, (g, kick) in enumerate(m.edge_maps(nodes)):
        cost = expense(m, nodes[j], nodes[j+1], m.guards[offset+j], offset+j)
        if bank:
            g, kick, cost = (1/g).swapaxes(0, 1), (-kick/g).swapaxes(0, 1), cost.T
        steps.append((g, kick, cost))
    if bank:
        steps.reverse()
    z = np.zeros_like(m.start) if bank else m.start
    blocks = [(z[None], np.empty((1, 0), np.int16), np.zeros((1, 2)))]
    for j, (gain, impulse, cost) in enumerate(steps):
        layer = []
        for k in range(cost.shape[1]):
            rows = []
            for i, (state, labels, spent) in enumerate(blocks):
                debit = cost[i, k]
                if debit > m.run['strain']+2e-7:
                    continue
                ok = spent[:, j % 2] <= m.run['strain']+2e-7-debit
                if not ok.any():
                    continue
                updated = spent[ok]
                updated[:, j % 2] += debit
                rows.append((state[ok]*gain[i, k]+impulse[i, k], labels[ok], updated))
            if rows:
                z, labels, spent = map(np.concatenate, zip(*rows))
                labels = np.column_stack([labels, np.full(len(z), k, np.int16)])
            else:
                z, labels, spent = (np.empty((0, len(m.start)), complex), np.empty((0, j+1), np.int16),
                                    np.empty((0, 2)))
            layer.append((z, labels, spent))
        blocks = layer
    z, labels, _ = blocks[0]
    return z, labels[:, -2::-1] if bank else labels[:, :-1]
