"""Read movement plates as signed road graphs. No knowledge of the underlying street plan."""

from collections import defaultdict
from math import sqrt

import numpy as np


def _components(mask):
    # Union runs of ink touching on adjacent rows. Plates have a clear margin.
    width = mask.shape[1]
    flat = mask.ravel()
    edges = (np.flatnonzero(flat[1:] != flat[:-1]) + 1).tolist()
    runs = []
    roots = []

    def root(i):
        while roots[i] != i:
            roots[i] = i = roots[roots[i]]
        return i

    prev = 0
    for i in range(0, len(edges), 2):
        y, left = divmod(edges[i], width)
        right = left + edges[i + 1] - edges[i]
        group = len(roots)
        roots.append(group)
        while prev < group and (runs[prev][0] < y - 1 or runs[prev][0] == y - 1 and runs[prev][2] < left):
            prev += 1
        for j in range(prev, group):
            row, x, _ = runs[j]
            if row == y or x > right:
                break
            other = root(j)
            roots[group] = group = other
        runs.append((y, left, right))
    parts = defaultdict(list)
    for i, run in enumerate(runs):
        parts[root(i)].append(run)
    return parts.values()


def _blobs(mask):
    for runs in _components(mask):
        if len(runs) < 6:
            continue
        y, bottom = runs[0][0], runs[-1][0] + 1
        x, right = min(r[1] for r in runs), max(r[2] for r in runs)
        cut = mask[y:bottom, x:right]
        if cut.sum() > 240:
            yield (x + right) // 2, (y + bottom) // 2, cut


def _controls(orange, teal):
    for x, y, patch in _blobs(orange):
        area = patch.sum()
        if area > 1450:
            # Only the broad head leaves the narrow annulus of the arrow shaft.
            rows, cols = np.nonzero(~patch)
            points = cols - patch.shape[1] // 2 + 1j * (rows - patch.shape[0] // 2)
            arrow = points[abs(points) < 25]
            head = arrow[abs(abs(arrow) - 15) > 4].mean()
            cw = (arrow.mean() / head).imag < 0
            yield x, y, "C" if cw else "A", None, 62
        else:
            rows, cols = np.nonzero(patch)
            points = cols - cols.mean() + 1j * (rows - rows.mean())
            inertia = (points**2).sum()
            axis = (inertia / abs(inertia)) ** 0.5
            if area < 465:
                # Orient the principal axis towards the long, narrow tail of the distribution.
                if ((points / axis).real ** 3).sum() < 0:
                    axis = -axis
                # A permit ring has two separated strokes on rows through the window.
                splits = np.diff(patch, axis=1, prepend=False, append=False).sum(axis=1)
                if (splits >= 4).sum() >= 4:
                    yield x, y, "permit", axis, 31
                else:
                    yield x, y, "scale", axis, 20
            else:
                yield x, y, "bridge" if area > 850 else "divider", axis, 37

    def perimeter(mark):
        x, y, _ = mark
        h, w = teal.shape
        return min((y, 0, x), (w - x, 1, y), (h - y, 2, -x), (x, 3, -y))[1:]

    # Numbering follows the rim, independently for dispatch squares and gate circles.
    for x, y, patch in sorted(_blobs(teal), key=perimeter):
        yield x, y, "start" if patch[6, 6] else "gate", None, 42


_RING = np.exp(2j * np.pi * np.arange(512) / 512)
_PORTS = {
    "scale": (2,),
    "permit": (2,),
    "divider": (4,),
    "bridge": (4,),
    "gate": (1,),
    "start": (1,),
    "C": (4, 6),
    "A": (4, 6),
}


def _arms(road, controls):
    # Cut out the signs, not the roads between them. Each remaining continuous
    # swept path has two ends, possibly even on the same rotary.
    for x, y, _, _, r in controls:
        for dy in range(-r, r + 1):
            reach = int(sqrt(r * r - dy * dy))
            road[y + dy, x - reach : x + reach + 1] = False
    labels = np.zeros(road.shape, np.int32)
    for n, runs in enumerate(_components(road), 1):
        for row, left, right in runs:
            labels[row, left:right] = n
    connections, arms = defaultdict(list), []
    for i, (x, y, kind, _, r) in enumerate(controls):
        circle = np.rint(_RING * (r + 3))
        samples = labels[y + circle.imag.astype(int), x + circle.real.astype(int)]
        ports = []
        for label in np.unique(samples):
            if not label:
                continue
            on = samples == label
            # A returning road visits the sampling circle twice.
            for first in np.flatnonzero(on & ~np.roll(on, 1)):
                end = first
                while on[(end + 1) % len(on)]:
                    end += 1
                if end - first >= 5:
                    ports.append(((first + end) // 2 % len(on), label))
        ports.sort()
        assert len(ports) in _PORTS[kind], (x, y, kind, ports)
        for k, (_, label) in enumerate(ports):
            connections[label].append((i, k))
        arms.append([_RING[p] for p, _ in ports])
    links = {}
    for ends in connections.values():
        assert len(ends) == 2, [controls[i] for i, _ in ends]
        a, b = ends
        links[a], links[b] = b, a
    return arms, links


def _bay(image, both_ways):
    r = np.asarray(image.getchannel("R"))
    g = np.asarray(image.getchannel("G"))
    road = (r < 70) & (g < 95)
    controls = list(_controls((r > 165) & (g < 100), (r < 35) & (g > 98)))
    arms, links = _arms(road, controls)
    starts, gates, turns = [], {}, {}
    for i, (x, y, kind, axis, _) in enumerate(controls):
        dirs = arms[i]
        n = len(dirs)
        if kind == "start":
            starts.append((i, 0))
        elif kind == "gate":
            gates[i, 0] = "ABCDEF"[len(gates)]
        elif kind in ("C", "A"):
            step = 1 if kind == "C" else -1
            orders = []
            for u in dirs:
                rays = np.rint(u * np.arange(37, 63))
                bars = r[y + rays.imag.astype(int), x + rays.real.astype(int)] > 165
                orders.append(sum(bars[k : k + 7].sum() >= 2 for k in (1, 10, 19)))
            for k, number in enumerate(orders):
                if number:
                    exits = [(k + step * j) % n for j in range(1, n) if not orders[(k + step * j) % n]]
                    turns[i, k] = kind, (i, exits[number - 1])
        else:
            for k, u in enumerate(dirs):
                if kind == "divider":
                    (j,) = [j for j, v in enumerate(dirs) if k != j and (v / axis).imag * (u / axis).imag > 0]
                    code = "L" if (dirs[j] / u).imag > 0 else "R"
                elif kind == "bridge":
                    j = (k + 2) % 4
                    code = "D" if abs((u / axis).real) > 0.8 else "U"
                elif kind == "permit":
                    j = 1 - k
                    code = "P" if (u / axis).imag < 0 else ""
                else:
                    j = 1 - k
                    code = "W" if both_ways or (u / axis).real < 0 else ""
                turns[i, k] = code, (i, j)
    for origin in starts:
        log = ""
        arm = links[origin]
        while arm not in gates:
            code, out = turns.pop(arm)
            log += code
            arm = links[out]
        yield log + "-" + gates[arm]


def _trace(image, both_ways):
    side = image.width // 2
    return [
        log
        for y in (image.height - 2 * side, image.height - side)
        for x in (0, side)
        for log in _bay(image.crop((x, y, x + side, y + side)), both_ways)
    ]


def read(image):
    return _trace(image, both_ways=False)
