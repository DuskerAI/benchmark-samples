"""Read emergency-store books against the public writing samples."""

from functools import cache
from PIL import Image
import numpy as np


A = (3, 4, 4, 4, 3, 3)
B = (3, 3, 3, 2, 3, 3)


def pen(page):
    red, _, blue = page.split()
    return np.asarray(blue, dtype=np.int16) - np.asarray(red, dtype=np.int16)


def digit(patch):
    ys, xs = np.nonzero(patch)
    top, bot = ys.min(), ys.max() + 1
    left, right = xs.min(), xs.max() + 1
    glyph = Image.fromarray(patch[top:bot, left:right].astype("uint8") * 255)
    width = max(4, min(24, round(34 * glyph.width / glyph.height)))
    frame = Image.new("L", (28, 40))
    frame.paste(glyph.resize((width, 34), Image.Resampling.BILINEAR), ((28 - width) // 2, 3))
    return np.asarray(frame)


def unzip(tile, n):
    ink = tile > 45
    # Locate the frame from the ink, not the table rule. Crossbars and detached
    # leading strokes need not be connected to the main stroke.
    density = ink.sum(axis=0)
    occupied = np.flatnonzero(density)
    lo, hi = occupied[0], occupied[-1]
    pitch = min(61, max(46, (hi - lo - 30) / (n - 1)))
    midpoints = (lo + hi) / 2 + (np.arange(1, n) - n / 2) * pitch
    marks = [0]
    for pos in midpoints:
        candidates = np.arange(round(pos) - 18, round(pos) + 19)
        penalties = density[candidates] * 50 + abs(candidates - pos)
        marks.append(candidates[penalties.argmin()])
    marks.append(tile.shape[1])
    return [digit(ink[:, a:b]) for a, b in zip(marks, marks[1:])]


def features(glyphs):
    data = np.array(glyphs, dtype=np.float32) / 255
    # Overlapping windows of unsigned gradient directions supplement the stroke silhouette.
    gx = data[:, :, 2:] - data[:, :, :-2]
    gy = data[:, 2:, :] - data[:, :-2, :]
    gx = np.pad(gx, ((0, 0), (0, 0), (1, 1)))
    gy = np.pad(gy, ((0, 0), (1, 1), (0, 0)))
    parts = []
    for t in range(6):
        a = np.pi * t / 6
        magnitude = np.abs(gx * np.cos(a) + gy * np.sin(a)).astype("float32")
        parts.append(magnitude.reshape(-1, 10, 4, 7, 4).mean(axis=(2, 4)))
    parts.append(data.reshape(-1, 10, 4, 7, 4).mean(axis=(2, 4)) * 1.3)
    v = np.stack(parts, axis=-1).reshape(len(data), -1)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


@cache
def library(base):
    examples = []
    for path in sorted((base / "specimens").glob("*.png")):
        with Image.open(path) as img:
            sheet = pen(img)
        for j in range(2):
            y = 245 + 88 * j
            for k in range(10):
                x = 120 + 144 * k
                examples.append(digit(sheet[y - 37 : y + 35, x - 50 : x + 50] > 45))
    # Fit a quadratic kernel ridge classifier using only the public clerk samples.
    x = features(examples)
    gram = (x @ x.T) ** 2
    gram.flat[:: len(gram) + 1] += 0.035
    return x, np.linalg.solve(gram, np.eye(10, dtype=np.float32)[np.arange(len(x)) % 10])


def reconcile(scores, target):
    """Maximise the sum of the recognition scores, subject to the clerk's sum.
    Keep only the carry between successive decimal positions."""
    n, places, _ = scores.shape
    result = scores.argmax(axis=2)
    if sum(int("".join(map(str, row))) for row in result) == target:
        return result
    log = []
    best = np.array([0.0])
    for pos in reversed(range(places)):
        history = []
        for confidence in scores[:, pos]:
            # The next total is a previous total plus one digit 0..9.
            candidates = np.full((10, len(best) + 9), -np.inf)
            for k, weight in enumerate(confidence):
                candidates[k, k : k + len(best)] = best + weight
            history.append(candidates.argmax(axis=0))
            best = candidates.max(axis=0)
        target, correct = divmod(target, 10)
        best = best[correct::10]
        log.append((pos, correct, history))
    carry = target
    for pos, correct, history in reversed(log):
        carry = 10 * carry + correct
        for j in reversed(range(n)):
            number = history[j][carry]
            result[j, pos] = number
            carry -= number
    assert carry == 0
    return result


def readings(file, examples, shape):
    from outturn import read

    with Image.open(file) as im:
        totals = [read(im, 158 + 320 * k, 2416, 24, 5) for k in range(6)]
        marks = pen(im)
        green = np.asarray(im.getchannel("G"))
    glyphs = []
    cancelled = []
    for j in range(24):
        y = 246 + j * 89
        for k, n in enumerate(shape):
            left = 58 + 320 * k
            tile = marks[y - 42 : y + 42, left : left + 304]
            glyphs.extend(unzip(tile, n))
            if np.count_nonzero((tile < -90) & (green[y - 42 : y + 42, left : left + 304] < 140)) > 330:
                cancelled.append(k)
    assert len(cancelled) == 24
    x, weights = examples
    scores = (((features(glyphs) @ x.T) ** 2) @ weights).reshape(24, -1, 10)
    bounds = np.cumsum((0,) + shape)
    columns = [reconcile(scores[:, a:b], t) for a, b, t in zip(bounds, bounds[1:], totals)]
    values = [["".join(map(str, block[j])) for block in columns] for j in range(24)]
    return list(zip(values, cancelled))


def open_books(desk, name):
    examples = library(desk)
    docs = []
    for tag, widths in [("A", A), ("B", B)]:
        rows = readings(desk / "paper" / f"{name}-{tag}.png", examples, widths)
        entries = {int(row[0]): (list(map(int, row)), crossed) for row, crossed in rows}
        assert len(entries) == 24
        docs.append(entries)
    return docs


def adjust(row, entry, bench, skip=()):
    receipt, qty, day, grade, intact = row
    times, strike = entry
    counter, withdrawn = bench

    def clock(n):
        h, m = divmod(n, 100)
        return 60 * h + m

    transit = (clock(times[5 - strike]) - clock(times[1])) % 1440
    safe = max(times[4:]) if "sum" not in skip else sum(times[4:])
    vulnerable = max(0, transit - safe)
    if vulnerable > 45:
        intact = 0
    peak = counter[3 - withdrawn] - counter[3]
    if vulnerable >= 30 and peak >= 120:
        grade = "X"
    elif peak >= 85 and grade == "C":
        grade = "W"
    steps = counter[5] - counter[4]
    if "wrap" not in skip:
        steps %= 1000
    return [receipt, qty - max(0, steps) // 4, day, grade, intact]


def adjudicate(desk, previous, books=None, skip=()):
    if books is None:
        books = {name: open_books(desk, name) for name in sorted({i.split("/")[0] for i in previous})}
    return {
        i: adjust(row, *(page[row[0]] for page in books[i.split("/")[0]]), skip=skip)
        for i, row in previous.items()
    }
