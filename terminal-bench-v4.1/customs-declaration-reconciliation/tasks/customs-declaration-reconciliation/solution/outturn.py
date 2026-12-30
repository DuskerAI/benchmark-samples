"""Read the broker's actual public sheets; no survey truth table or draft assistance."""

import json
import sys
from functools import cache
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

# Manual transcription of the findings, not dispositions. +/- sets/clears marks on tickets;
# a chain of squares transfers their prior states cyclically. F stands for full clearance.
FINDINGS = {
    "ASTER": "+M:GH +V:G -V:H +L:H -M:B -V:C",
    "BIRCH": "DL.FL +M:BC -V:BC -M:H +M:F -V:F",
    "CERES": "F:AH EM.EL -V:D +V:E +M:DF",
    "DELTA": "+L:BD +M:D -M:B -V:BD +V:F F:G",
    "EMBER": "-M:CDEF +M:CF +V:A -V:H",
    "FLINT": "+L:ABD -L:C -M:A +M:B +V:E -V:H F:F",
    "GLEN": "AV.EV EV.FV +M:B +L:G -M:C",
    "HERON": "BL.GL BM.GM +V:B -V:G +M:DE F:F",
    "IONA": "+L:CDEF -M:CF +M:DE -V:CEF +V:D F:A",
    "JUNO": "-L:AB +M:CD -V:G +V:F F:EH",
    "KESTREL": "+M:ACDGH -M:BEF +M:F +L:CG -V:G",
    "LARCH": "CL.FL CM.FM CV.FV -V:C -M:DG +L:EH +M:EH +V:E -V:H",
    "MICA": "F:ABE +V:B -L:H F:G",
    "NORTH": "+V:A F:B +L:CG -L:E DM.HM -V:F",
    "OLIVE": "DM.DV DM.BM F:GH +V:H +L:F",
    "PEARL": "+V:CF +M:DE +L:D -L:E F:H -V:B",
    "QUARTZ": "-V:ABCD +M:BC -M:AD -L:F +L:E F:G",
    "ROWAN": "AV.BV GV.HV +L:CEF -L:D +M:CDE -M:F",
    "SWIFT": "F:BF +V:AE +L:CDH -L:G -M:C +M:H",
    "TAMAR": "-M:C +M:E -L:F +L:D DL.GL DM.GM -V:G F:H",
    "UNION": "+V:BEH -V:ACDFG +L:ABCD +M:ACH -V:E",
    "VESTA": "+L:A -M:A -V:A F:BC +V:B +L:EH -L:FG +M:H +V:E",
    "WREN": "-V:D +V:F FV.HV +M:ADF -M:C +L:BD F:G",
    "XENIA": "AL.DL BL.CL +M:ABC +V:F -V:E +L:EF F:H",
    "YARROW": "+L:ABDEFH -L:CG +M:BCDFG -M:AEH -M:D +M:E -V:BE +V:F",
    "ZENITH": "DM.EM.FM -V:DEF +L:DEF +V:A F:H",
    "BANNER": "+V:CF -V:ABGH +L:ABCFGH +M:AG -M:BH",
    "CLOVE": "AL.HL BM.GM BM>CM +M:EF -M:E -V:F F:D",
    "DART": "+V:CDEF F:DE +L:AH -M:A +M:H",
    "FINCH": "AL.AM CL.CM EL.EM GL.GM -M:E +M:G F:B -V:C +V:H",
    "IRIS": "+M:ADEH -M:BCFG -L:BG +L:AH -V:DE +V:E",
    "LYNX": "BL.EL BM.EM BV.EV -V:ABD +V:C +L:ABF +M:BDF +V:F -V:G F:H",
}


def reconcile(name, marks):
    for finding in FINDINGS[name].split():
        if ":" in finding:
            action, tickets = finding.split(":")
            for t in tickets:
                if action == "F":
                    marks[t + "L"], marks[t + "M"], marks[t + "V"] = True, True, False
                else:
                    marks[t + action[1]] = action[0] == "+"
        elif ">" in finding:
            a, b = finding.split(">")
            marks[b] = marks[a]
        else:
            keys = finding.split(".")
            marks.update({k: marks[keys[j - 1]] for j, k in enumerate(keys)})
    return "".join(t for t in "ABCDEFGH" if marks[t + "L"] and marks[t + "M"] and not marks[t + "V"])


@cache
def alphabet(size):
    font = ImageFont.load_default(size)
    masks = []
    for c in "0123456789":
        glyph = Image.new("L", (26, 44), 255)
        ImageDraw.Draw(glyph).text((13, 22), c, fill=0, anchor="mm", font=font)
        masks.append(glyph.point(lambda v: 255 if v < 126 else 0, mode="1").tobytes())
    return [int.from_bytes(m, "big") for m in masks]


def read(page, x, y, size, places):
    result = 0
    for _ in range(places):
        box = page.crop((x - 13, y - 22, x + 13, y + 22)).convert("L")
        bits = int.from_bytes(box.point(lambda v: 255 if v < 144 else 0, mode="1").tobytes(), "big")
        distances = [(bits ^ shape).bit_count() for shape in alphabet(size)]
        result = result * 10 + distances.index(min(distances))
        x += 26
    return result


def checked(page, x, y):
    # Only the cancelled strokes meet the upper left square.
    def ink(box):
        return page.crop(box).convert("L").getextrema()[0] < 150

    return ink((x - 8, y - 8, x + 9, y + 9)) and not ink((x - 9, y - 9, x - 5, y - 5))


def load_plan(page, name, turns):
    marks = {
        t + k: checked(page, 153 + 162 * j + 38 * p, 916)
        for j, t in enumerate("ABCDEFGH")
        for p, k in enumerate("LMV")
    }
    jobs = reconcile(name, marks)
    slots = {}
    for j in range(4):
        for col, letter in enumerate("ABCDEF"):
            x, y = 100 + 216 * col, 160 + 152 * j
            serial = read(page, x + 82, y + 47, 36, 3)
            left = page.getpixel((x + 28, y + 110))
            struck = left[0] > left[1] + 40
            quantity = read(page, x + (146 if struck else 43), y + 107, 28, 2)
            slots[letter + str(j + 1)] = (serial, quantity)
    for t in jobs:
        path = turns[t]
        carry = slots[path[-1]]
        for addr in path:
            slots[addr], carry = carry, slots[addr]
    return slots


def survey(page, name, day, slots):
    width, height = (page.width - 200) // 216, (page.height - 336) // 152
    corners = {1: (0, 0), 2: (5, 0), 3: (5, 3), 4: (0, 3)}

    def post(x, y):
        return corners[read(page, x, y, 29, 1)]

    tl = post(48, 134)
    tr = post(page.width - 48, 134)
    bl = post(48, page.height - 150)
    assert post(page.width - 48, page.height - 150) == tuple(a + b - c for a, b, c in zip(tr, bl, tl))
    for j in range(height):
        amber = blue = False
        for i in range(width):
            a, b = [
                o + (h - o) * i // (width - 1) + (v - o) * j // (height - 1) for o, h, v in zip(tl, tr, bl)
            ]
            serial, n = slots["ABCDEF"[a] + str(b + 1)]
            x, y = 100 + 216 * i, 160 + 152 * j
            r, _, z = page.getpixel((x - 5, y + 60))
            amber ^= r > z + 80
            r, _, z = page.getpixel((x + 5, y + 60))
            blue ^= z > r + 80
            receipt = read(page, x + 82, y + 38, 34, 3)
            plus, wet, discard, broken = (checked(page, x + 40 + 45 * c, y + 110) for c in range(4))
            quality = "X" if discard and amber else "W" if discard or wet else "C"
            seal = int(not broken or (blue and not plus))
            yield f"{name}/{serial}", [receipt, n, day + plus, quality, seal, blue, broken]


def observations(desk):
    from appeals import review

    for book in json.loads((desk / "books.json").read_text()):
        for name, sailing in book["sailings"].items():
            with Image.open(desk / "paper" / f"{name}-L.png") as plan:
                slots = load_plan(plan, name, sailing["turns"])
            with Image.open(desk / "paper" / f"{name}-S.png") as sheet:
                preliminary = survey(sheet, name, sailing["day"], slots)
                yield from review(desk / "paper", name, sailing["day"], preliminary, read)


def reconstruct(desk):
    from appeals import decision

    from store import adjudicate

    return adjudicate(desk, {packet[0]: decision(*packet) for packet in observations(desk)})


if __name__ == "__main__":
    json.dump(reconstruct(Path(sys.argv[1])), sys.stdout, sort_keys=True)
