"""Path clipping that keeps lines as lines and Béziers as Béziers."""

from math import isclose

import numpy as np
import pathops as sk


def rectangle(x, y, right, bottom, path=None):
    p = sk.Path() if path is None else path
    p.moveTo(x, y)
    p.lineTo(right, y)
    p.lineTo(right, bottom)
    p.lineTo(x, bottom)
    p.close()
    return p


def inside(one, two, tolerance=0.02):
    x, y, r, b = one
    left, top, u, v = two
    return x >= left - tolerance and y >= top - tolerance and r <= u + tolerance and b <= v + tolerance


def rectangular(p):
    x, y, r, b = p.bounds
    return len(p.verbs) <= 6 and p.isConvex and isclose(abs(p.area), (r - x) * (b - y), rel_tol=1e-6)


def intersect(path, clip):
    if clip is None or (rectangular(clip) and inside(path.bounds, clip.bounds)):
        return path
    if rectangular(path) and rectangular(clip):
        a, b = path.bounds, clip.bounds
        x, y, r, t = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
        return rectangle(x, y, r, t) if x < r and y < t else sk.Path()
    try:
        return sk.op(path, clip, sk.PathOp.INTERSECTION)
    except sk.PathOpsError:
        return path


def steps(path):
    """Absolute (command, point, ...) tuples as used by drawing_paths."""
    result = []
    for verb, points in path:
        if verb == sk.PathVerb.CLOSE:
            if result and result[-1][0] != "Z":
                result.append(("Z",))
            continue
        op = {
            sk.PathVerb.MOVE: "M",
            sk.PathVerb.LINE: "L",
            sk.PathVerb.QUAD: "Q",
            sk.PathVerb.CUBIC: "C",
        }.get(verb)
        if op is None:
            raise ValueError("conic")
        if op == "M" and result and result[-1][0] == "M":
            result.pop()
        result.append((op, *points))
    if result and result[-1][0] == "M":
        result.pop()
    return result


def crossings(points, box):
    """Curve parameters where one segment meets the four borders."""
    x, y = np.array(points, float).T
    values = [0.0, 1.0]
    for coord, lo, hi in ((x, box[0], box[2]), (y, box[1], box[3])):
        if coord.min() >= lo and coord.max() <= hi:
            continue
        if len(coord) == 2:
            poly = [coord[1] - coord[0], coord[0]]
        elif len(coord) == 3:
            a, b, c = coord
            poly = [a - 2 * b + c, 2 * (b - a), a]
        else:
            a, b, c, d = coord
            poly = [d - 3 * c + 3 * b - a, 3 * (c - 2 * b + a), 3 * (b - a), a]
        for limit in (lo, hi):
            shifted = [*poly[:-1], poly[-1] - limit]
            if any(abs(v) > 1e-12 for v in shifted[:-1]):
                values.extend(
                    float(r.real) for r in np.roots(shifted) if abs(r.imag) < 1e-7 and 1e-6 < r.real < 1 - 1e-6
                )
    return sorted(set(values))


def split(points, t0, t1):
    """de Casteljau: the control polygon between two parameters."""

    def cut(pts, t):
        left, right = [pts[0]], [pts[-1]]
        while len(pts) > 1:
            pts = [tuple(a + (b - a) * t for a, b in zip(p, q)) for p, q in zip(pts, pts[1:])]
            left.append(pts[0])
            right.insert(0, pts[-1])
        return left, right

    right = cut(points, t0)[1] if t0 > 0 else list(points)
    return cut(right, (t1 - t0) / (1 - t0))[0] if t1 < 1 else right


def clip_strokes(path, box):
    """The part of a centre line inside a rectangle, or None if it is unusable."""
    out = sk.Path()
    pen = None

    def add(points):
        nonlocal pen
        if pen is None or max(abs(a - b) for a, b in zip(pen, points[0])) > 1e-6:
            out.moveTo(*points[0])
        {2: out.lineTo, 3: out.quadTo, 4: out.cubicTo}[len(points)](*[v for p in points[1:] for v in p])
        pen = points[-1]

    current = start = None
    try:
        commands = steps(path)
    except ValueError:
        return None
    if not commands:
        return None
    x, y, r, b = path.bounds
    if inside((x, y, r, b), box):
        return path
    for op, *points in commands:
        if op == "M":
            current = start = points[0]
            continue
        if op == "Z":
            points = [start]
            if current == start:
                continue
        segment = [current, *points]
        current = points[-1]
        cuts = crossings(segment, box)
        for t0, t1 in zip(cuts, cuts[1:]):
            if t1 - t0 < 1e-6:
                continue
            piece = split(segment, t0, t1)
            mid = split(piece, 0, 0.5)[-1]
            if inside((*mid, *mid), box, 1e-4):
                add(piece)
    return out
