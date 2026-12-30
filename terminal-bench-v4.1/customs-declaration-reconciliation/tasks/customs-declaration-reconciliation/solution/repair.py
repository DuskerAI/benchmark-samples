"""Apply the engineers' signed minutes to chronological traces."""


def flip(s):
    return s.translate(str.maketrans("01", "10"))


def earlier(s):
    return s[1:] + s[0]


def later(s):
    return s[-1] + s[:-1]


def fix(vessel, serial, day, row, midnight, channels):
    receipt, units, date, grade, _, inside, broken = row
    m, b, w = channels
    late = date != day
    h = midnight
    match vessel:
        case "ASTER":
            if receipt < 500:
                m, w = w[:10] + m[10:], m[:10] + w[10:]
            if late:
                b = b[:h] + flip(b[h:])
        case "BIRCH":
            m = earlier(m) if inside else flip(m[:6]) + m[6:]
            if grade == "W":
                w = w[:4] + w[4:15][::-1] + w[15:]
        case "CERES":
            if 300 <= receipt <= 799:
                b, w = w[:h] + b[h:], b[:h] + w[h:]
            if receipt >= 600:
                b = b[: h - 2] + flip(b[h - 2 : h + 2]) + b[h + 2 :]
            m = later(m)
        case "DELTA":
            if serial < 400:
                m = flip(m)
            if broken:
                m, b = m[:8] + b[8:], b[:8] + m[8:]
        case "EMBER":
            if grade in ("W", "X"):
                m, b, w = (s[:h] + s[h:][::-1] for s in (m, b, w))
            if units > 25:
                w = flip(w[:8]) + w[8:]
        case "FLINT":
            if not late:
                m, b = m[:3] + b[3:13] + m[13:], b[:3] + m[3:13] + b[13:]
            if not broken:
                b = earlier(b)
        case "GLEN":
            if grade != "X":
                w, m = w[:h] + m[h:], m[:h] + w[h:]
            if inside:
                m = m[:h] + flip(m[h:])
        case "HERON":
            shift = earlier if receipt <= 525 else later
            b = b[:4] + shift(b[4:])
            b, w = b[:6] + w[6:11] + b[11:], w[:6] + b[6:11] + w[11:]
        case "IONA":
            m = (m[:h][::-1] if units <= 20 else flip(m[:h])) + m[h:]
            if broken and inside:
                b = b[:-5] + flip(b[-5:])
        case "JUNO":
            if 201 <= receipt <= 700:
                m, w = m[:2] + w[2:14] + m[14:], w[:2] + m[2:14] + w[14:]
            if grade == "C":
                w = later(w)
        case "KESTREL":
            if not inside:
                b = b[:8] + b[8:][::-1]
            if broken:
                b = flip(b[:8]) + b[8:]
            m = m[: h - 1] + m[h] + m[h - 1] + m[h + 1 :]
        case "LARCH":
            m = earlier(m[:h]) + m[h:] if receipt >= 500 else m[:h] + earlier(m[h:])
            if units >= 30:
                b, w = w, b
        case "MICA":
            if grade == "W":
                m, b = b, m
            if inside:
                b, w = b[:5] + w[5:], w[:5] + b[5:]
        case "NORTH":
            if receipt > 700:
                w = flip(w)
            elif grade != "X":
                m = m[0] + m[1:13][::-1] + m[13:]
        case "OLIVE":
            a, z = (8, 14) if late else (4, 10)
            m, w = m[:a] + w[a:z] + m[z:], w[:a] + m[a:z] + w[z:]
            if not broken:
                m = m[:h] + flip(m[h:])
        case "PEARL":
            if 250 <= serial <= 750:
                m, b, w = b[:h] + m[h:], m[:h] + w[h:], w[:h] + b[h:]
            else:
                w = w[::-1]
        case "QUARTZ":
            if units >= 24:
                m = m[:h] + flip(m[h:])
            else:
                b = b[:h] + flip(b[h:])
            if grade == "C":
                w = earlier(w)
        case "ROWAN":
            if inside:
                m = m[:12][::-1] + m[12:]
            if receipt >= 450:
                m, w = m[:6] + w[6:], w[:6] + m[6:]
        case "SWIFT":
            if receipt < 650:
                b, w = w[:12] + b[12:], b[:12] + w[12:]
            if late:
                m = m[0] + later(m[1:-1]) + m[-1]
        case "TAMAR":
            if broken:
                m = m[:3] + flip(m[3:])
            else:
                m, b = m[:3] + b[3:], b[:3] + m[3:]
            w = w[:h][::-1] + w[h:]
        case "UNION":
            if inside and broken:
                b = b[:6] + flip(b[6:])
            if grade == "W":
                m, w = w, m
        case "VESTA":
            m = earlier(m[:9]) + m[9:] if serial <= 600 else m[:-9] + earlier(m[-9:])
            if not late:
                w = w[:h] + flip(w[h:])
        case "WREN":
            if grade == "C":
                m, b = b[:h] + m[h:], m[:h] + b[h:]
            if grade == "W":
                m, b = m[:h] + b[h:], b[:h] + m[h:]
            if inside:
                b = b[:2] + b[2:-1][::-1] + b[-1]
        case "XENIA":
            if units >= 33:
                w = w[:2] + flip(w[2:-2]) + w[-2:]
            else:
                m = earlier(m)
            if 300 <= receipt <= 600:
                b, w = b[:h] + w[h:], w[:h] + b[h:]
        case "YARROW":
            if receipt < 350:
                m, b, w = m[::-1], b[::-1], w[::-1]
            if serial > 500:
                m, b = b[:8] + m[8:], m[:8] + b[8:]
        case "ZENITH":
            if inside:
                m, w = w[:7] + m[7:], m[:7] + w[7:]
            else:
                m, w = m[:-7] + w[-7:], w[:-7] + m[-7:]
            if late:
                b = b[:4] + flip(b[4:12]) + b[12:]
        case "BANNER":
            if grade != "X":
                b = later(b[:h]) + earlier(b[h:])
            m = m[:4] + flip(m[4:12]) + m[12:]
        case "CLOVE":
            if inside:
                m = flip(m[:10]) + m[10:]
            else:
                b = flip(b[:10]) + b[10:]
            if broken:
                m, w = w, m
        case "DART":
            m = m[::-1] if late else m[:4] + later(m[4:])
            if receipt < 575:
                b = b[:h] + flip(b[h:])
        case "FINCH":
            w = flip(w[:h]) + w[h:] if serial >= 400 else w[:h] + flip(w[h:])
            if grade != "C":
                m, b = m[0] + b[1:-1] + m[-1], b[0] + m[1:-1] + b[-1]
        case "IRIS":
            if grade == "C":
                b, w = b[:3] + w[3:13] + b[13:], w[:3] + b[3:13] + w[13:]
            if receipt > 450:
                m, b = m[:h] + b[h:], b[:h] + m[h:]
            if broken:
                m = earlier(m)
        case "LYNX":
            b = b[:-10] + b[-10:][::-1] if units >= 30 else b[:10][::-1] + b[10:]
            if grade != "X":
                m, w = m[:5] + w[5:14] + m[14:], w[:5] + m[5:14] + w[14:]
            if inside:
                b = b[:h] + flip(b[h:])
        case _:
            raise ValueError(vessel)
    return m, b, w
