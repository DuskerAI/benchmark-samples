"""Read the authority's recorders and contractors' paper scale tickets, not EDI fields."""

from functools import cache
from itertools import groupby
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def shape(ink):
    cropped = ink.crop(ink.getbbox())
    return cropped.size, cropped.tobytes()


@cache
def stock():
    # A conventional OCR type specimen: one row of 0123456789 per face and point size.
    glyphs = {}
    with Image.open(Path(__file__).with_name("typecase.png")) as sample:
        page = sample.point(lambda x: 255 if x < 128 else 0)
        for y in range(0, page.height, 52):
            for k in range(10):
                key = shape(page.crop((52 * k, y, 52 * k + 52, y + 52)))
                assert glyphs.setdefault(key, str(k)) == str(k)
    return glyphs


def printed(page, x, y):
    box = page.crop((x - 78, y - 24, x + 78, y + 24)).convert("L").point(lambda v: 255 if v < 128 else 0)
    columns = box.getprojection()[0]
    groups = groupby(range(box.width), key=columns.__getitem__)
    digits = []
    for bit, run in groups:
        if bit:
            indices = list(run)
            digits.append(stock()[shape(box.crop((indices[0], 0, indices[-1] + 1, box.height)))])
    return int("".join(digits))


@cache
def captions(category):
    labels = {}
    for s in category:
        img = Image.new("L", (340, 46), 0)
        ImageDraw.Draw(img).text((170, 23), s, fill=255, font=ImageFont.load_default(23), anchor="mm")
        labels[shape(img.point(lambda x: 255 if x > 160 else 0))] = s
    return labels


def disposition(page, x, y):
    # Read the green channel against the paper's own coloured header.
    band = page.crop((x + 650, y + 5, x + 841, y + 46)).getchannel("G")
    bg = band.getpixel((0, 0))
    bitmap = band.point(lambda z: 255 if z > bg + (255 - bg) * 160 / 255 else 0)
    size, data = shape(bitmap)

    def distance(pair):
        (w, h), bits = pair
        return abs(size[0] - w) + abs(size[1] - h) + sum(a != b for a, b in zip(data, bits))

    library = captions(("POSTED", "VOID", "HELD"))
    return library[min(library, key=distance)]


@cache
def labels():
    # Identify printed field names by their silhouettes rather than treating field order as fixed.
    results = []
    for s in (
        "PALLET",
        "GROSS",
        "OVER",
        "EACH",
        "TOLERANCE",
        "RECEIPT",
        "TARE",
        "UNDER",
        "PACKING",
        "SAMPLES",
    ):
        image = Image.new("L", (156, 24), 255)
        ImageDraw.Draw(image).text((78, 12), s, fill=0, font=ImageFont.load_default(18), anchor="mm")
        results.append((s.lower(), image))
    return results


def caption(page, x, y):
    box = page.crop((x - 78, y - 12, x + 78, y + 12)).convert("L")
    # Ink coverage separates labels from blank space. Compare fixed width / height as well as pixels.
    reference = box.point(lambda v: 255 if v < 170 else 0)
    bits = int.from_bytes(reference.convert("1").tobytes(), "big")
    return min(((bits ^ mask).bit_count(), label) for label, mask in templates())[1]


@cache
def templates():
    return [
        (label, int.from_bytes(img.point(lambda v: 255 if v < 128 else 0, mode="1").tobytes(), "big"))
        for label, img in labels()
    ]


def slips(page, identity):
    # Four paper stock layouts. Locate the top-left heading by its baseline and label occupancy.
    records = {}
    for j in range(20):
        x, y = 40 + 870 * (j % 2), 115 + 240 * (j // 2)

        def heading(a, b):
            return (
                page.crop((x + a - 15, y + b - 5, x + a + 15, y + b + 6)).convert("L").getextrema()[0] < 160
            )

        if heading(153, 76):
            positions = [(153, 76), (430, 76), (700, 76), (272, 152), (564, 152)]
        elif heading(365, 76):
            positions = [(130, 93), (365, 76), (670, 76), (365, 152), (670, 152)]
        elif heading(279, 76):
            positions = [(279, 76), (574, 76), (152, 152), (427, 152), (711, 152)]
        else:
            positions = [(88 + 168 * c, 93) for c in range(5)]
        info = {caption(page, x + a, y + b): printed(page, x + a, y + b + 36) for a, b in positions}
        info["state"] = disposition(page, x, y)
        assert len(info) == 6 and info[identity] not in records
        records[info[identity]] = info
    return records


def traces(page, read):
    # Warm columns are after midnight. Work in chronological order even for a reverse-feed roll.
    offset = [293 + 90 * i for i in range(16)]
    shifts = [int(page.getpixel((x, 98))[0] > 240) for x in offset]
    if shifts[0]:
        offset.reverse()
        shifts.reverse()
    boundary = shifts.index(1)
    result = {}
    for j in range(24):
        y = 150 + j * 107
        receipt = read(page, 61, y + 50, 32, 3)
        tracks = [
            "".join("1" if page.getpixel((x, y + 21 + 30 * channel))[1] < 150 else "0" for x in offset)
            for channel in range(3)
        ]
        result[receipt] = tracks
    return boundary, result


def revise(preliminary, day, boundary, tracks, full, empty, skip=()):
    rc, qty, when, condition, _, blue, broken = preliminary
    movement, custody, water = tracks
    t = -1
    for i, signal in groupby(enumerate(movement), lambda kv: kv[1]):
        run = list(signal)
        if i == "1" and len(run) > 1:
            t = run[0][0]
            if "last" in skip:
                break
    if t < 0:
        t = boundary if when > day else 0
    late = t >= boundary
    seal = not broken or (not late and blue)
    for bit, streak in groupby(custody[t:]):
        n = len(list(streak))
        if bit == "0" and n >= 2:
            seal = False
        if bit == "1" and n >= 3 and blue and "restore" not in skip:
            seal = True
    score = maximum = 0
    for event in water[t:]:
        score = score + 2 if event == "1" else max(0, score - 1)
        maximum = max(maximum, score)
    if "peak" in skip:
        maximum = score
    severity = max("CWX".index(condition), 2 if maximum >= 8 and seal else int(maximum >= 5))

    def legal(slip):
        return slip and (slip["state"] == "POSTED" or (slip["state"] == "HELD" and seal))

    if "scale" not in skip and legal(full) and legal(empty):
        net = full["gross"] - full["over"] - empty["tare"] - empty["under"] - empty["packing"]
        q, r = divmod(net, full["each"])
        if min(r, full["each"] - r) <= full["tolerance"]:
            qty = q + int(2 * r >= full["each"]) + empty["samples"]
    return [rc, qty, day + late, "CWX"[severity], int(seal)]


def review(base, name, day, observations, read):
    with Image.open(base / f"{name}-W.png") as w, Image.open(base / f"{name}-T.png") as t:
        loaded, unloaded = slips(w, "pallet"), slips(t, "receipt")
    with Image.open(base / f"{name}-N.png") as n:
        cut, trace = traces(n, read)
    for i, prelim in observations:
        key = int(i.partition("/")[2])
        full, empty = loaded.get(key), unloaded.get(prelim[0])
        yield i, prelim, day, cut, trace[prelim[0]], full, empty


def decision(i, prelim, day, cut, signals, full, empty, skip=()):
    from repair import fix

    if "findings" not in skip:
        name, serial = i.split("/")
        signals = fix(name, int(serial), day, prelim, cut, signals)
    return revise(prelim, day, cut, signals, full, empty, skip)
