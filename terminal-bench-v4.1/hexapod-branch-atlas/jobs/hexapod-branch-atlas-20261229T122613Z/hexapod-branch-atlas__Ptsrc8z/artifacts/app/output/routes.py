"""Search the layered port graph. Use the practice margin distributions
only as priors. Acceptance is decided by the physical equations."""

import numpy as np

from stage import dot


def penalty(x):
    x = np.abs(x)
    return np.where(x <= 2, x * x, 4 * x - 4)


def outside(x, lo, hi):
    return np.maximum(np.maximum(lo - x, x - hi), 0.0)


def best_ids(scores, n, sort=False):
    if scores.size <= n:
        idx = np.arange(scores.size)
    else:
        idx = np.argpartition(scores, n - 1)[:n]
    return idx[np.argsort(scores[idx])] if sort else idx


def clearance_scores(s, ib):
    groups = [[[0]], *s.groups[ib], [[0]]]
    result = []
    all_spreads = []
    for j, matrix in enumerate(s.edges[0][ib]):
        e = matrix.ravel()
        leg = s.clear[e].argmin(1)
        u = s.clear_u[e, leg]
        v, p = s.at(e, leg, u)
        frac = s.projection[e, leg]
        sep = p - v * frac[:, None]
        grad = sep * (frac / np.sqrt(np.maximum(dot(sep, sep), 1e-12)))[:, None]
        a = s.n0 if ib else 0
        n = len(s.banks[ib])
        der = np.zeros(len(e))
        if j:
            g = grad @ s.axis[a + j - 1].T
            der += dot(g, g) * (1 - u) ** 2
        if j < n:
            g = grad @ s.axis[a + j].T
            der += dot(g, g) * u**2
        sig = 0.013 + s.sigma * np.sqrt(der + 0.025)
        c = s.clearance[e]
        tight = penalty((c - 0.013) / sig) - np.clip(2 * np.log(0.78 / sig), 1.0, 6.0)
        loose = penalty(outside(c, 1.50, 9.0) / (sig + 0.024))
        loose = np.minimum(loose, 10 + 1.8 * outside(c, 1.50, 9.0))
        score = np.minimum(tight, loose)
        score = np.maximum(score, penalty(np.minimum(c, 0.0) / (sig + 0.03)) - 5.0)
        score = score.reshape(matrix.shape)
        if matrix.shape != s.edges[1][ib][j].shape:
            ans = []
            for g in groups[j]:
                row = []
                for h in groups[j + 1]:
                    block = score[np.ix_(g, h)]
                    row.append(-2 * np.log(np.mean(np.exp(-0.5 * block.clip(max=200)))))
                ans.append(row)
            score = np.array(ans)
        result.append(score)
    for st, opts in zip(s.banks[ib], s.groups[ib]):
        for g in opts:
            pos = np.array(st["ports"])[g, :3]
            all_spreads.append(pos.var(axis=0).sum() / 3)
    return result, np.mean(all_spreads) if all_spreads else 0.0


class Bank:
    def __init__(self, s, ib, wide=False):
        self.ib = ib
        edges = s.edges[1][ib]
        costs, self.scatter = clearance_scores(s, ib)
        sig = 0.018 + np.sqrt(s.sigma**2 * 0.85**2 + self.scatter)
        self.sig = sig

        # Accumulate paths in station order, discarding locally implausible
        # transitions. Ends at home are treated just like any other edge.
        seq = np.zeros((1, 1), np.int16)
        co = np.zeros(1)
        ss = np.full((1, 12), np.inf)
        for j, (edge, cost) in enumerate(zip(edges, costs)):
            nxt = edge[seq[:, -1]]
            val = co[:, None] + cost[seq[:, -1]]
            slack = np.minimum(ss[:, None, :], s.slack[nxt])
            lower = np.maximum(-slack, 0.0)
            part = penalty(lower / sig).sum(2)
            ranking = part + val
            if wide:
                ranking = part + 0.3 * val
            keep = np.flatnonzero(ranking.ravel() < max(32.0, ranking.min() + 32.0))
            if len(keep) > 175000:
                keep = keep[best_ids(ranking.ravel()[keep], 175000)]
            i, k = np.divmod(keep, edge.shape[1])
            seq = np.column_stack((seq[i], k.astype(np.int16)))
            co = val[i, k]
            ss = slack[i, k]
        # A bank can leave a bound for the other bank to approach.
        x = np.minimum(0.0, ss - 4.0)
        errs = np.minimum(penalty(x / (sig + 0.02)), 12 + np.abs(x))
        errs = np.minimum(errs, penalty((ss - 0.013) / sig) + 5)
        score = co + (errs.sum(1) - errs[:, :6].max(1) - errs[:, 6:].max(1))
        score += penalty(np.minimum(ss, 0.0) / sig).sum(1)
        if wide:
            score = 0.35 * score + penalty(np.minimum(ss, 0.0) / sig).sum(1)
        idx = best_ids(score, 55000, True)
        idx = idx[score[idx] <= max(22, score[idx[0]] + 32)]
        self.seq = seq[idx, 1:-1]
        self.score = score[idx]
        self.co = co[idx]
        self.slack = ss[idx]
        self.edges = np.stack([m[seq[idx, j], seq[idx, j + 1]] for j, m in enumerate(edges)], 1)
        self.heat = np.zeros((len(idx), s.nw, 6))
        for col in self.edges.T:
            self.heat += s.energy[col].reshape(-1, s.nw, 6)
        self.heat /= np.maximum(s.heat, 1.0e-6)
        self.worst = self.heat.max(1)
        self.z = s.response(self.edges, ib)
        if ib:
            self.z, self.factor = self.z


def stroke_cost(slack, sig):
    # The full route, across both banks, sets each of the twelve extrema.
    tot = np.zeros(slack.shape[0])
    for m in (slack[:, :6], slack[:, 6:]):
        gap = outside(m, 4.0, 16.0)
        loose = np.minimum(penalty(gap / (sig + 0.028)), 12 + gap)
        tight = penalty((m - 0.013) / sig)
        err = np.minimum(tight + 6.0, loose)
        extra = np.minimum((tight - err).min(1), 12.0)
        tot += err.sum(1) + extra + penalty(np.minimum(m, 0.0) / (1.5 * sig)).sum(1)
    return tot


def heat_cost(heat, sigh):
    loose = penalty(outside(heat, 0.692, 0.924) / sigh)
    tight = penalty((heat - 0.9999) / sigh)
    err = np.minimum(loose, tight + 4.0)
    extra = np.partition(tight - err, 1, axis=1)[:, :2]
    return err.sum(1) + np.minimum(extra, 9.0).sum(1)


def join_score(a, b, i, j, sig, sigh):
    st = np.minimum(a.slack[i], b.slack[j])
    ht = (a.heat[i] + b.heat[j]).max(1)
    return a.co[i] + b.co[j] + stroke_cost(st, sig) + heat_cost(ht, sigh)


def margins(s, a, b):
    sig = max(a.sig, b.sig)
    sigh = 0.004 + np.sqrt(s.sigma**2 + 0.5 * (a.scatter + b.scatter)) * 0.103
    return sig, sigh


def pair_blocks(a, b, sig, sigh, wide):
    """Intersect packed sets of possible partners for each first path."""
    na, nb = len(a.seq), len(b.seq)
    if na * nb < 30000:
        yield np.repeat(np.arange(na), nb), np.tile(np.arange(nb), na)
        return

    def bits(mask):
        return int.from_bytes(np.packbits(mask, bitorder="little").tobytes(), "little")

    all_bits = (1 << nb) - 1
    # Interval lookups on the worst calibration's heat are conservative
    # about which world sets the maximum after combining both banks.
    step = 128
    indices = np.floor(a.worst * step).astype(int).clip(0, step * 2)
    lo = 0.683 - 3 * sigh
    hi = 1.005 + 3.8 * sigh
    tight = 1.0 - max(0.07, 3.8 * sigh)
    if wide:
        lo, tight = 0.30, 0.75
    filters = []
    for leg in range(6):
        mn = b.heat[:, :, leg].min(1)
        mx = b.worst[:, leg]
        filters.append(
            [
                (
                    bits((mx >= lo - (k + 1) / step) & (mn <= hi - k / step)),
                    bits(mx >= tight - (k + 1) / step),
                )
                for k in range(2 * step + 1)
            ]
        )
    stroke_sets = []
    cap = 0.10 + 4.8 * sig
    narrow = na * nb > 12000000 and not wide
    stroke_mask = []
    for side in (0, 6):
        near = b.slack[:, side : side + 6]
        stroke_sets.append(bits(near.min(1) < cap))
        if narrow:
            # In very large products, schedule the strongest candidates
            # first. Each side of the stroke range usually has one close
            # leg, shared between the two paths.
            vals = b.slack[:, side : side + 6]
            f = vals < max(1.5, 4.0 - 4.3 * sig)
            count = f.sum(1)
            none = bits(count == 0)
            pair = [bits((count == 1) & f[:, k]) for k in range(6)]
            tightleg = [bits((count == 1) & (vals[:, k] < cap)) for k in range(6)]
            first = a.slack[:, side : side + 6]
            match = first < max(1.5, 4.0 - 4.3 * sig)
            cls = np.where(
                match.sum(1) > 1,
                13,
                np.where(~match.any(1), 12, match.argmax(1) + 6 * (first.min(1) >= cap)),
            )
            table = [k | none for k in pair] + tightleg + [sum(tightleg), 0]
            stroke_mask.append((cls, table))
    far = 16.5 + 4 * sig
    farsets = [bits(m < far) for m in b.slack.T]

    first, second, total = [], [], 0
    if narrow:
        bound = max(2.0, a.score[0] + b.score[0] + 20.0)
        end = np.searchsorted(b.score, bound - a.score, side="right")
    for i in range(na):
        possible = all_bits
        if narrow:
            if end[i] == 0:
                break
            for cls, table in stroke_mask:
                possible &= table[cls[i]]
            if not possible:
                continue
            if end[i] < nb:
                possible &= (1 << int(end[i])) - 1
        one = two = 0
        for row, k in zip(filters, indices[i]):
            valid, hot = row[k]
            possible &= valid
            if not possible:
                break
            two |= one & hot
            one |= hot
        if not possible:
            continue
        if not wide:
            possible &= two
            if a.slack[i, :6].min() >= cap:
                possible &= stroke_sets[0]
            if a.slack[i, 6:].min() >= cap:
                possible &= stroke_sets[1]
            for m in np.flatnonzero(a.slack[i] >= far):
                possible &= farsets[m]
        elif na * nb > 20000000:
            possible &= one
        if not possible:
            continue
        if possible.bit_count() < 10:
            x = []
            while possible:
                last = possible & -possible
                x.append(last.bit_length() - 1)
                possible ^= last
            x = np.array(x)
        else:
            raw = possible.to_bytes((possible.bit_length() + 7) // 8, "little")
            x = np.flatnonzero(np.unpackbits(np.frombuffer(raw, np.uint8), bitorder="little"))
        first.append(np.full(x.size, i, dtype=int))
        second.append(x)
        total += x.size
        if total >= 20000:
            yield np.concatenate(first), np.concatenate(second)
            first, second, total = [], [], 0
    if total:
        yield np.concatenate(first), np.concatenate(second)


def combine(s, a, b, wide=False, seconds_left=None):
    sig, sigh = margins(s, a, b)
    ans = []
    count = 0
    rev = len(a.seq) > len(b.seq)
    for i, j in pair_blocks(b if rev else a, a if rev else b, sig, sigh, wide):
        if rev:
            i, j = j, i
        score = join_score(a, b, i, j, sig, sigh)
        good = best_ids(score, 30000)
        ans.append((i[good], j[good], score[good]))
        count += len(good)
        if count >= 360000:
            x, y, z = map(np.concatenate, zip(*ans))
            take = best_ids(z, 45000)
            ans = [(x[take], y[take], z[take])]
            count = len(take)
        if seconds_left and seconds_left() < 0:
            break
    if not ans:
        i, j = np.indices((min(200, len(a.seq)), min(200, len(b.seq)))).reshape(2, -1)
        ans = [(i, j, join_score(a, b, i, j, sig, sigh))]
    x, y, z = map(np.concatenate, zip(*ans))
    take = best_ids(z, 50000, True)
    return x[take], y[take], z[take]
