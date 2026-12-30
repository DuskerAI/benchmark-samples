"""Relationship networks and independently generated filing-code tariffs."""

from math import isqrt
from random import Random


def _draw(seed):
    unit = Random(seed).random
    return lambda bound: int(unit() * bound)


def _shuffle(draw, n):
    order = list(range(n))
    for i in range(n - 1, 0, -1):
        j = draw(i + 1)
        order[i], order[j] = order[j], order[i]
    return order


def _pairs(n, weight):
    matrix = [[0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i):
            matrix[i][j] = matrix[j][i] = weight(i, j)
    return matrix


def _instance(draw, flow, distance, fee_range):
    rows = range(len(flow))
    fees = [[draw(fee_range) for _ in rows] for _ in rows]
    return {"flow": flow, "distance": distance, "fees": fees}


def _market(draw, n):
    # Heterogeneous bilateral tariffs, without spatial structure on either side.
    flow = _pairs(n, lambda i, j: draw(100))
    distance = _pairs(n, lambda i, j: draw(120))
    return _instance(draw, flow, distance, 5500)


def _relays(draw, n):
    # Three separate relay circuits. Repeated handoffs accumulate.
    flow = [[0] * n for _ in range(n)]
    for _ in range(3):
        circuit = _shuffle(draw, n)
        for k, i in enumerate(circuit):
            j = circuit[k - 1]
            flow[i][j] = flow[j][i] = flow[i][j] + 25 + draw(70)
    # Some pairs have expensive compatibility exceptions, most do not.
    distance = _pairs(n, lambda i, j: draw(51) + (140 if draw(5) < 2 else 0))
    return _instance(draw, flow, distance, 2000)


def _arcade(draw, n):
    teams = [draw(10) for _ in range(n)]
    shifts = [draw(15) for _ in range(n)]

    def volume(i, j):
        return ((20 + draw(80) if teams[i] == teams[j] else 0)
                + (draw(48) if shifts[i] == shifts[j] else 0)
                + (draw(65) if draw(17) == 0 else 0))

    # Parallel aisles connected at the ends and by one cross-passage.
    desks = [divmod(k, 11) for k in _shuffle(draw, n)]

    def route(i, j):
        a, x = desks[i]
        b, y = desks[j]
        steps = (abs(x - y) if a == b else
                 min(abs(x - t) + abs(y - t) for t in (0, 4, 10)))
        return 12 * abs(a - b) + 9 * steps + draw(10)

    return _instance(draw, _pairs(n, volume), _pairs(n, route), 4750)


def _rates(draw, n):
    # Dense, highly skewed weights with a separate scale for rush charges.
    flow = _pairs(n, lambda i, j: draw(21) * draw(12))
    distance = _pairs(n, lambda i, j: draw(50) + (draw(215) if draw(7) == 0 else 0))
    return _instance(draw, flow, distance, 9000)


def _switchyard(draw, n):
    origins = [(draw(100), draw(100)) for _ in range(n)]

    def volume(i, j):
        x, y = origins[i]
        u, v = origins[j]
        radius = isqrt((x - u) ** 2 + (y - v) ** 2)
        if radius < 24 and draw(5):
            return (26 - radius) * (2 + draw(6))
        return draw(75) if draw(23) == 0 else 0

    # Different numbers of codes per stop along a circular haulage route.
    stops = [draw(300) for _ in range(n)]

    def tariff(i, j):
        gap = abs(stops[i] - stops[j])
        return min(gap, 300 - gap) + draw(28)

    return _instance(draw, _pairs(n, volume), _pairs(n, tariff), 3600)


def _annexes(draw, n):
    # Files travel in overlapping batches, not disjoint communities.
    flow = [[0] * n for _ in range(n)]
    for _ in range(n + n // 3):
        batch = _shuffle(draw, n)[:3 + draw(4)]
        count = 5 + draw(46)
        for k, i in enumerate(batch):
            for j in batch[:k]:
                flow[i][j] += count
                flow[j][i] += count
    offices = [draw(18) for _ in range(n)]

    def tariff(i, j):
        a, b = offices[i], offices[j]
        return draw(40) + 45 * (a != b) + 110 * (a // 3 != b // 3)

    return _instance(draw, flow, _pairs(n, tariff), 4250)


def _terminals(draw, n):
    # Busy hubs, partially overlapping catchments and occasional express links.
    hubs = _shuffle(draw, n)[:17]
    flow = _pairs(n, lambda i, j: 5 + draw(65) if draw(24) == 0 else 0)
    for hub in hubs:
        for i in _shuffle(draw, n)[:14 + draw(31)]:
            if i != hub:
                flow[i][hub] += 25 + draw(90)
                flow[hub][i] = flow[i][hub]
    # Irregular footprint; storage sites on opposite banks pay a surcharge.
    sites = [divmod(k, 23) for k in _shuffle(draw, 23 * 15)[:n]]

    def tariff(i, j):
        x, y = sites[i]
        u, v = sites[j]
        direct = isqrt(144 * (x - u) ** 2 + 64 * (y - v) ** 2)
        return direct + 55 * ((y < 9) != (v < 9)) + draw(18)

    return _instance(draw, flow, _pairs(n, tariff), 6800)


def cases():
    yield "align_market", _market(_draw(416509), 63)
    yield "align_relays", _relays(_draw(748231), 76)
    yield "align_arcade", _arcade(_draw(392557), 88)
    yield "align_rates", _rates(_draw(660713), 97)
    yield "align_switchyard", _switchyard(_draw(143653), 108)
    yield "align_annexes", _annexes(_draw(986207), 126)
    yield "align_terminals", _terminals(_draw(571987), 153)


def practice():
    return _market(_draw(326489), 9)
