"""Read the case-pool return drawings and allocate serviceable covers."""

import numpy as np


# In a face-on view the four long-edge seats are about 22% of the width
# apart. Sample the lands BETWEEN consecutive seats too, so a pair of bores
# is distinguishable from a continuous slot. Rows: far, near, left, right.
LONG = np.arange(7) * 0.11 + 0.17
SHORT = np.array([0.35, 0.50, 0.65])
U = np.r_[LONG, LONG, [0.085] * 3, [0.915] * 3]
V = np.r_[[0.12] * 7, [0.88] * 7, SHORT, SHORT]


def nest(rgb, outline, through):
    # Recover the face and wall projections from the silhouette alone.
    top = outline.any(axis=1)
    y = top.argmax()
    rear = round(np.flatnonzero(outline[y]).mean())
    bottom = len(top) - 1 - top[::-1].argmax()
    corners = [(0, outline[:, 0].argmax()), (len(rgb[0]) - 1, outline[:, -1].argmax())]
    (a, b), (c, d) = sorted(corners, key=lambda p: abs(p[0] - rear), reverse=True)
    front = a + c - rear, b + d - y
    depth = bottom - front[1]
    layers = round(depth / 19)
    # Trace the centre of each sidewall strip, from corner to corner. A
    # missing keeper leaves a wide, unbroken black window on that strip.
    ok = np.ones(layers, dtype=bool)
    for col, row in corners:
        xx = np.arange(min(col, front[0]) + 3, max(col, front[0]) - 2)
        path = row + (xx - col) * (front[1] - row) / (front[0] - col)
        yy = path + (np.arange(layers)[:, None] + 0.5) * depth / layers
        dark = rgb[np.rint(yy).astype(int), xx, 1] < 80
        ok &= dark.sum(axis=1) < 16

    # Rectify the rails in a right-handed view even if the long rail
    # recedes to the right rather than the left in the drawing.
    u = U if a > rear else 1 - U
    xx = np.rint(rear + u * (a - rear) + V * (c - rear)).astype(int)
    yy = np.rint(y + u * (b - y) + V * (d - y)).astype(int)
    sockets = rgb[yy, xx, 1] < 80
    pins = rgb[yy - 4, xx, 0] > rgb[yy - 4, xx, 2].astype(int) + 80
    lid = sockets.any()
    marks = sockets if lid else pins
    if not through:
        marks[1:7:2] = marks[8:14:2] = marks[15] = marks[18] = False
    # One bit per occupied centre or bridge. Turning a cover over either
    # way reverses one coordinate, not both.
    far, near, left, right = np.split(marks, [7, 14, 17])

    def mask(rows):
        return int.from_bytes(np.packbits(np.concatenate(rows)))

    if lid:
        return True, int(ok.sum()), (
            mask((near, far, left[::-1], right[::-1])),
            mask((far[::-1], near[::-1], right, left)),
        )
    return False, int(ok.sum()), mask((far, near, left, right))


def matched(stacks):
    pans, lids = [], []
    for cover, n, pattern in stacks:
        (lids if cover else pans).extend([pattern] * n)
    choices = [[i for i, pair in enumerate(lids) if any(p & ~q == 0 for q in pair)] for p in pans]
    owner = {}

    def assign(pan, seen):
        for i in choices[pan]:
            if i not in seen:
                seen.add(i)
                if i not in owner or assign(owner[i], seen):
                    owner[i] = pan
                    return True
        return False

    for pan in range(len(pans)):
        assign(pan, set())
    return len(owner)


def reconcile(image, through):
    pixels = np.asarray(image)
    values = []
    for y in range(130, image.height, 600):
        for x in range(12, image.width, 1000):
            stacks = []
            for row in (y, y + 270):
                strip = pixels[row : row + 270, x : x + 976]
                ink = strip[:, :, 1] < 90
                edges = np.flatnonzero(np.diff(ink.any(axis=0))) + 1
                for start, stop in edges.reshape(-1, 2):
                    stacks.append(nest(strip[:, start:stop], ink[:, start:stop], through))
            values.append(matched(stacks))
    return values


def read(image):
    return reconcile(image, through=True)
