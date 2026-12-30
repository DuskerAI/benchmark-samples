"""Merlin behavioral acceptance: replay the submitted controls, not a witness."""
import cmath
import math

import numpy as np

from sweep_extrema import sweep


# World coordinates in mm, read from merlin.step with qa/hexapod_step.py.
# Each row follows the same cylinder chain from the bed to the crown.
BED = np.array([[91, 6, 19], [65, 49, 57], [-52, 77, 29],
                [-77, 43, 48], [-39, -74, 22], [10, -94, 53]], float)
CROWN = np.array([[61, -20, 150], [16, 73, 189], [-16, 70, 145],
                  [-64, -23, 169], [-52, -52, 186], [51, -42, 164]], float)

MISSING = object()


def _describe(value):
    # Don't format untrusted containers, strings or arbitrarily long integers.
    if type(value) is list:
        return f'array of length {len(value)}'
    if type(value) is int and value.bit_length() > 128:
        return f'{value.bit_length()}-bit integer'
    if type(value) in (int, float, bool):
        return repr(value)
    return type(value).__name__


def _item(values, i):
    return values[i] if values is not None else MISSING


def _array(name, value, n):
    if type(value) is list and len(value) == n:
        yield name+'.shape', ''
        return value
    issue = 'blocked: missing field or invalid parent array' if value is MISSING else (
        f'expected array of length {n}, got {_describe(value)}')
    yield name+'.shape', issue
    return None


def _control(name, value, lo, hi, index=False):
    if value is MISSING:
        yield name, 'blocked: control array unavailable'
        return None
    numeric = type(value) is int or (not index and type(value) is float and math.isfinite(value))
    if numeric and lo <= value <= hi:
        yield name, ''
        return value
    kind = 'integer port index' if index else 'finite number'
    yield name, f'expected {kind} in [{lo}, {hi}], got {_describe(value)}'
    # Never clip. A modest overshoot still has meaningful physical consequences;
    # don't feed an arbitrary out-of-bounds magnitude to the numeric replay.
    if numeric and not index and abs(value) <= 1000:
        return value
    return None


def _pose(row):
    pose = np.array(row, float)
    pose[3:7] /= math.hypot(*pose[3:7])
    return pose


def _controls(run, answer):
    fields = {'ports', 'trim', 'hold'}
    if type(answer) is not dict:
        issue = f'expected object, got {_describe(answer)}'
        answer = {}
    elif answer.keys() != fields:
        missing = fields-answer.keys()
        extra = len(answer)-len(fields)+len(missing)
        issue = f'missing fields: {sorted(missing)}; unexpected fields: {extra}'
    else:
        issue = ''
    yield 'schema', issue
    ports = yield from _array('ports', answer.get('ports', MISSING), 2)
    trim = yield from _array('trim', answer.get('trim', MISSING), 2)
    hold = yield from _array('hold', answer.get('hold', MISSING), 2)
    delays = []
    for i, (lo, hi) in enumerate(run['windows']):
        delay = yield from _control(f'hold.{i}', _item(hold, i), lo, hi)
        delays.append(delay)

    home = _pose(run['home'])
    paths, offsets = [], []
    for b, bank in enumerate(run['banks']):
        choices = yield from _array(f'ports.{b}', _item(ports, b), len(bank))
        rows = yield from _array(f'trim.{b}', _item(trim, b), len(bank))
        path, controls = [home], [[0., 0.]]
        for i, station in enumerate(bank):
            k = yield from _control(f'ports.{b}.{i:03d}', _item(choices, i), 0, len(station['ports'])-1, True)
            name = f'trim.{b}.{i:03d}'
            pair = yield from _array(name, _item(rows, i), 2)
            a = yield from _control(name+'.0', _item(pair, 0), -6, 6)
            c = yield from _control(name+'.1', _item(pair, 1), -6, 6)
            controls.append([a, c])
            if k is None or a is None or c is None:
                path.append(None)
            else:
                pose = _pose(station['ports'][k])
                pose[:3] += np.array([a, c]) @ station['axis']
                path.append(pose)
        paths.append(path+[home])
        offsets.append(controls+[[0., 0.]])

    if any(v is None for bank in offsets for row in bank for v in row):
        issue = 'blocked: incomplete or unsafe trim'
    else:
        squared = math.fsum(v*v for bank in offsets for row in bank for v in row)
        roughness = math.fsum((v-u)**2 for bank in offsets for p, q in zip(bank, bank[1:])
                              for u, v in zip(p, q))
        strain = squared + run['smooth']*roughness
        issue = '' if strain <= run['strain']+1e-7 else (
            f"both banks: strain {strain:.16g} (squared trim {squared:.16g}, roughness {roughness:.16g}) "
            f"exceeds {run['strain']:.16g} + 1e-7")
    yield 'strain', issue
    return paths, delays


def _rate(pair):
    damping, omega = pair
    return complex(-damping, omega)


def _residual(mode, steps, delays):
    z = complex(*mode['start'])
    move = _rate(mode['move'])
    weights = np.array(mode['weights'])
    for b, bank in enumerate(steps):
        if b == 1:
            first, second = map(_rate, mode['hold'])
            z = (cmath.exp(first*delays[0])*z + complex(*mode['kick']))*cmath.exp(second*delays[1])
        for dt, delta in bank:
            z = cmath.exp(move*dt)*z + float(weights @ delta)
    return abs(z)


def _extension(samples, bound, lower):
    actual, bank, stroke, tau = (min if lower else max)(samples)
    if (actual >= bound-1e-6 if lower else actual <= bound+1e-6):
        return ''
    relation = 'below' if lower else 'above'
    sign = '-' if lower else '+'
    return (f'bank {bank} stroke {stroke} tau={tau:.14g}: {actual:.16g} mm {relation} '
            f'{bound:.16g} {sign} 1e-6 mm')


def _world(run, world, paths, delays):
    bed = BED + world['bed']
    crown = CROWN - [0., 0., 210.] + world['crown']
    low, high = [[] for _ in range(6)], [[] for _ in range(6)]
    steps = [[], []]
    blocked = ''
    for b, path in enumerate(paths):
        for i, (left, right) in enumerate(zip(path, path[1:])):
            name = f'bank.{b}.stroke.{i:03d}.clearance'
            if left is None or right is None:
                blocked = 'blocked: incomplete path (invalid port or trim)'
                yield name, 'blocked: stroke endpoint unavailable'
                continue
            guard = run['guards'][b][i]
            lengths, mins, maxes, closest = sweep(left, right, bed, crown, guard)
            distance, leg, tau, along = closest
            # Single rounding matters at inclusive tangency (e.g. 2.000001 + 8 - 1e-6).
            threshold = math.fsum((guard[6], 8, -1e-6))
            yield name, '' if distance >= threshold else (
                f'leg {leg} tau={tau:.14g} fraction={along:.14g}: distance {distance:.16g} mm '
                f'below {guard[6]+8:.16g} - 1e-6 mm')
            for j in range(6):
                low[j].append((mins[j][0], b, i, mins[j][1]))
                high[j].append((maxes[j][0], b, i, maxes[j][1]))
            dt = (left[7]+right[7])/4
            steps[b].extend((dt, delta) for delta in np.diff(lengths, axis=0))

    for j, (lo, hi) in enumerate(run['stroke']):
        name = f'leg.{j}.'
        yield name+'min', blocked or _extension(low[j], lo, True)
        yield name+'max', blocked or _extension(high[j], hi, False)
        issue = blocked
        if not blocked:
            parts = [(delta[j]**2/dt, b, k) for b, bank in enumerate(steps)
                     for k, (dt, delta) in enumerate(bank)]
            heat, limit = math.fsum(v for v, _, _ in parts), run['heat'][j]
            if not heat <= limit+1e-5:
                peak, b, k = max(parts)
                issue = (f'total heat {heat:.16g} exceeds {limit:.16g} + 1e-5; largest term '
                         f'{peak:.16g} at bank {b} stroke {k//2} half {k%2}')
        yield name+'heat', issue

    for i, mode in enumerate(world['modes']):
        issue = blocked
        if not issue and None in delays:
            issue = 'blocked: incomplete or unsafe hold'
        if not issue:
            try:
                residual = _residual(mode, steps, delays)
            except OverflowError:  # A large negative, out-of-window hold can amplify rather than damp.
                residual = math.inf
            if not math.isfinite(residual):
                issue = 'blocked: hold makes the mode nonfinite'
            elif residual > mode['limit']+1e-7:
                issue = f"final amplitude {residual:.16g} exceeds {mode['limit']:.16g} + 1e-7"
        yield f'mode.{i:03d}', issue


def checks(run, answer):
    """Stable check inventory determined by the trusted run, never by the answer."""
    paths, delays = yield from _controls(run, answer)
    for w, world in enumerate(run['worlds']):
        for name, issue in _world(run, world, paths, delays):
            yield f'world.{w:02d}.'+name, issue
