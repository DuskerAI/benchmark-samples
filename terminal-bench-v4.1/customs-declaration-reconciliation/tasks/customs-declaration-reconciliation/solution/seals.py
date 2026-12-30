"""Read the crossed-key register and the filed impressions, directly from the plate."""

from math import atan2, cos, sin

import numpy as np
from PIL import Image, ImageFilter


# Read the wire in polar coordinates; leave the seal face and the paper margins out.
_angles = np.arange(360)[:, None] * (np.pi / 180)
_wire = tuple(np.rint(f(_angles) * np.arange(103, 125)).astype(int) for f in (np.sin, np.cos))


def secure(paper, x, y):
    arc = paper[y + _wire[0], x + _wire[1]]
    cable = (arc[:, :, 1] < 210).any(axis=1)
    # A cut leaves two distinct arcs instead of one, even with the frayed tips.
    if np.count_nonzero(cable != np.roll(cable, 1)) > 2:
        return False
    brass = arc[:, :, 0].astype(int) - arc[:, :, 2] > 65
    if not brass.any():
        return True
    # Fit the splice plate, then examine the two sockets along the tangent.
    dx = _wire[1][brass].mean()
    dy = _wire[0][brass].mean()
    for sign in (-1, 1):
        u, v = x + round(dx - sign * dy * 0.08), y + round(dy + sign * dx * 0.08)
        if paper[v - 2 : v + 3, u - 2 : u + 3, 2].mean() > 160:
            return False
    return True


def impressions(sheet, tone, x, y, width, field):
    # Locate large coloured disks by breadth, not individual ink shades. Estimate
    # the oblique press from a disk's second moments and undo it before comparison.
    swatch = sheet[y - 100 : y + 101 : 3, x : x + width : 3]
    disks = (np.ptp(swatch, axis=2) > 27).sum(axis=0) > 28
    edges = np.flatnonzero(np.diff(disks, prepend=False, append=False))
    for a, b in edges.reshape(-1, 2):
        if b - a < 30:
            continue
        cx = x + 3 * (a + b - 1) // 2
        h = 119 if field else 104
        rgb = sheet[y - h : y + h + 1 : 2, cx - 104 : cx + 105 : 2]
        v, u = np.nonzero(np.ptp(rgb, axis=2) > 27)
        u, v = u * 2 + cx - 104, v * 2 + y - h
        face = (u - u.mean()) ** 2 + (v - v.mean()) ** 2 < 100**2
        u, v = u[face], v[face]
        cx, cy = u.mean(), v.mean()
        if field and not secure(sheet, round(cx), round(cy)):
            continue
        axes, basis = np.linalg.eigh(np.cov((u, v)))
        (a, b), (_, d) = (basis * (np.sqrt(axes) / 48)) @ basis.T
        affine = (a, b, cx + 0.5 - 75.5 * (a + b), b, d, cy + 0.5 - 75.5 * (b + d))
        stamp = tone.transform((151, 151), Image.Transform.AFFINE, affine, Image.Resampling.BILINEAR)
        yield np.asarray(stamp.filter(ImageFilter.BoxBlur(0.65)))


_y, _x = np.mgrid[-75:76, -75:76]
_r = _x**2 + _y**2
_core = (_r <= 7**2) & (_r >= 4**2)
_stems = (_r >= 16**2) & (_r <= 23**2)


def axis(x, y):
    # Direction of the long principal axis, modulo half a turn.
    return atan2(2 * (x @ y), x @ x - y @ y) / 2


def bow(ink):
    # Flood the unprinted runs by row. A border of blank paper joins the
    # exterior runs; only full-sized *interior* components are handle holes.
    paper = np.pad(~ink, 1, constant_values=True)
    rows, edges = np.nonzero(np.diff(paper, axis=1, prepend=False, append=False))
    areas = {}
    previous, current = [], []
    last = -1
    for y, x, stop in zip(rows[::2].tolist(), edges[::2].tolist(), edges[1::2].tolist()):
        if y != last:
            previous, current = current, []
            last = y
        touching = {k for a, b, k in previous if a < stop and b > x}
        if touching:
            group = min(touching)
            if len(touching) > 1:
                for run in previous + current:
                    if run[2] in touching:
                        run[2] = group
                for k in touching - {group}:
                    areas[group] += areas.pop(k)
        else:
            group = max(areas, default=0) + 1
            areas[group] = 0
        areas[group] += stop - x
        current.append([x, stop, group])
    return sum(area > 25 for k, area in areas.items() if k != 1)


_v, _u = np.mgrid[-25:26, -73:74]
_outside = _u**2 + _v**2 > 74**2
_u[_outside] = _v[_outside] = 0


def key(mask, angle):
    # Align a shaft. The bit is the end with a large one-sided projection;
    # the bow, at the opposite end, is balanced across the shaft.
    c, s = cos(angle), sin(angle)
    aligned = mask[75 + np.rint(_u * s + _v * c).astype(int), 75 + np.rint(_u * c - _v * s).astype(int)]
    aligned[_outside] = False

    def bias(end):
        return int(end[35:].sum()) - int(end[:16].sum())

    if abs(bias(aligned[:, :43])) > abs(bias(aligned[:, -43:])):
        aligned = aligned[::-1, ::-1]
        c, s = -c, -s
    eyes = bow(aligned[:, :49])
    blade = aligned[:, -43:-6]
    side = 1 if bias(blade) > 0 else -1
    teeth = blade[::side][34:41].sum(axis=0) >= 4
    edges = np.flatnonzero(np.diff(teeth, prepend=False, append=False))
    count = np.count_nonzero(edges[1::2] - edges[::2] > 3)
    return (eyes, side * count), (c, s)


def device(stamp, reverse):
    # Read the uninterrupted shank at the crossing. Separate and refine both
    # shaft directions in the annulus between the crossing and the collars.
    rubbing = stamp.mean() > 128
    mask = stamp < 128 if rubbing else stamp > 128
    if reverse and rubbing:
        mask = mask[:, ::-1]
    center = mask & _core
    direction = axis(_x[center], _y[center])
    stems = mask & _stems
    x, y = _x[stems], _y[stems]
    upper = abs(x * sin(direction) - y * cos(direction)) < 10
    top, (a, b) = key(mask, axis(x[upper], y[upper]))
    bottom, (c, d) = key(mask, axis(x[~upper], y[~upper]))
    # Store in crossing order; the signed angle fixes the order of the bows.
    return top, bottom, a * d > b * c


def examine(image, reverse_rubbings):
    sheet = np.asarray(image)
    tone = image.convert("L")
    registry = {}
    for row in range(2):
        for stamp in impressions(sheet, tone, 0, 176 + 212 * row, 3384, False):
            registry[device(stamp, False)] = chr(65 + len(registry))
    assert len(registry) == 24
    result = []
    for i in range(24):
        marks = impressions(sheet, tone, 846 * (i % 4), 709 + 322 * (i // 4), 846, True)
        codes = [registry.get(device(m, reverse_rubbings), "?") for m in marks]
        result.append("".join(sorted(codes, key=lambda c: "Z" if c == "?" else c)))
    return result


def read(image):
    return examine(image, reverse_rubbings=True)
