"""Shades that a document paints as a row of narrow pieces.

Code for patterns often imitates a shading with many pieces side by side, each
in a colour of its own and with a pen in that colour to hide the seams.
PowerPoint shows the seams anyway, and thousands of pieces are no object to
edit. One shape with a native gradient takes their place, and a ring becomes a
few arcs. Pieces that can be told apart on the page stay as they are.
"""

import math
from dataclasses import replace
from typing import NamedTuple

import numpy as np
import pathops as sk

from .forms import polygon
from .shading import Gradient, stops
from .trace import Drawing

FEWEST = 6  # pieces that are worth it
NEAR = 0.03  # corners that are the same, in points
NARROW, STEP, SMALL = 4, 20, 8  # difference in colour between neighbours, for narrow pieces and for others
THIN = 3  # pieces without a pen in their colour are only a shade if they are thinner than this
BEND = math.radians(25)  # an arc turns less to either side


class Piece(NamedTuple):
    op: Drawing
    corners: list
    color: np.ndarray
    key: tuple


def piece(op):
    if not isinstance(op, Drawing) or op.label or op.mark is not None or op.bundle is not None:
        return None
    if not isinstance(op.fill, tuple) or op.fill[1] < 0.999 or len(op.path.verbs) > 9:
        return None
    pen = op.stroke
    if pen and (pen.color != op.fill[0] or pen.alpha < 0.999 or pen.dash):
        return None
    corners = []
    for verb, points in op.path:
        if verb == sk.PathVerb.CLOSE:
            continue
        if verb not in (sk.PathVerb.MOVE, sk.PathVerb.LINE) or verb == sk.PathVerb.MOVE and corners:
            return None
        if not corners or math.dist(points[0], corners[-1]) > NEAR:
            corners.append(points[0])
    if len(corners) > 1 and math.dist(corners[0], corners[-1]) <= NEAR:
        corners.pop()
    if not 3 <= len(corners) <= 6:
        return None
    key = op.owner, op.equation, op.figure, op.within, op.table, op.cell, op.chart, pen and round(pen.width, 3)
    return Piece(op, corners, np.array([*bytes.fromhex(op.fill[0])], float), key)


def seam(one, two):
    """Numbers of the corners at both ends of the common side: (a, b) in the first piece and in the second."""
    pairs = [(i, k) for i, p in enumerate(one.corners) for k, q in enumerate(two.corners) if math.dist(p, q) <= NEAR]
    if len(pairs) != 2:
        return None
    (a, c), (b, d) = pairs
    beside = lambda i, k, n: abs(i - k) in (1, n - 1)
    return ((a, b), (c, d)) if beside(a, b, len(one.corners)) and beside(c, d, len(two.corners)) else None


def alike(one, two, side):
    """Whether the eye takes two neighbours for one surface."""
    step = np.abs(one.color - two.color).max()
    if step > STEP:
        return False
    length = math.dist(*(one.corners[i] for i in side))
    thick = max(abs(polygon(p.corners).area) for p in (one, two)) / max(length, 1e-6)
    return (one.op.stroke is not None or thick < THIN) and (step <= SMALL or thick < NARROW)


def rows(ops):
    """Runs of (pieces, their common sides) in paint order, and all other operators alone."""
    run, seams = [], []
    for op in ops:
        new = piece(op)
        joint = seam(run[-1], new) if new and run and run[-1].key == new.key else None
        # The way through a piece leads from one side to another one.
        if joint and alike(run[-1], new, joint[0]) and not (seams and set(seams[-1][1]) == set(joint[0])):
            run.append(new)
            seams.append(joint)
            continue
        if run:
            yield run, seams
        run, seams = ([new], []) if new else ([], [])
        if new is None:
            yield op, None
    if run:
        yield run, seams


def outline(run, seams):
    """The border of the pieces together. The sides that two of them share are inside."""
    places, numbers = [], []
    for item, joint in zip(run, [None, *seams]):
        known = dict(zip(joint[1], (numbers[-1][i] for i in joint[0]))) if joint else {}
        for i, p in enumerate(item.corners):
            if i not in known:
                known[i] = len(places)
                places.append(p)
        numbers.append([known[i] for i in range(len(item.corners))])
    if len(run) > 2 and (joint := seam(run[-1], run[0])):
        # The row is a ring.
        same = {numbers[0][k]: numbers[-1][i] for i, k in zip(*joint)}
        numbers = [[same.get(n, n) for n in row] for row in numbers]
    sides = set()
    for item, row in zip(run, numbers):
        if polygon(item.corners).clockwise:
            row = row[::-1]
        for side in zip(row, row[1:] + row[:1]):
            if side[::-1] in sides:
                sides.remove(side[::-1])
            else:
                sides.add(side)
    follow = dict(sides)
    path = sk.Path()
    while follow:
        first, n = follow.popitem()
        points = [places[first]]
        while n != first:
            points.append(places[n])
            if (n := follow.pop(n, None)) is None:
                return None
        if len(points := trimmed(points)) > 2:
            path.addPath(polygon(points))
    return path


def trimmed(points):
    result = []
    for i, p in enumerate(points):
        a = result[-1] if result else points[-1]
        b = points[(i + 1) % len(points)]
        length = math.dist(a, b)
        off = abs((b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])) / length if length > 1e-9 else math.dist(a, p)
        if off > 0.004:
            result.append(p)
    return result


def turns(run, seams):
    """Unwrapped directions of the common sides."""
    angles = []
    for item, (side, _) in zip(run, seams):
        (x, y), (u, v) = (item.corners[i] for i in side)
        a = math.atan2(v - y, u - x)
        angles.append(a if not angles else a - math.pi * round((a - angles[-1]) / math.pi))
    return np.array(angles)


def ramp(run, angles):
    """Direction in which the colour changes, if every piece has about its own colour in a linear gradient."""
    a = (angles.min() + angles.max()) / 2 + math.pi / 2
    middles = np.array([np.mean(p.corners, 0) for p in run])
    way = np.array([math.cos(a), math.sin(a)])
    if (middles[-1] - middles[0]) @ way < 0:
        a, way = a + math.pi, -way
    at = middles @ way
    if (np.diff(at) <= 0).any():
        return None
    colors = np.array([p.color for p in run])
    change = np.abs(np.diff(colors, axis=0)).max(1)
    allowed = np.maximum(np.append(change, 0), np.insert(change, 0, 0)) + 3
    for p, limit in zip(run, allowed):
        ends = np.array(p.corners) @ way
        for k in range(3):
            if np.abs(np.interp(ends, at, colors[:, k]) - p.color[k]).max() > limit:
                return None
    return math.degrees(a)


def merged(run, seams, angle):
    path, op = outline(run, seams), run[0].op
    if path is None:
        return None
    whole = sum(abs(polygon(p.corners).area) for p in run)
    if abs(abs(path.area) - whole) > 0.02 * whole + 0.01:
        return None
    colors = np.array([p.color for p in run])
    if angle is None or np.ptp(colors, 0).max() <= 2:
        middle = "".join(f"{round(v):02X}" for v in colors.mean(0))
        return replace(op, path=path, fill=(middle, 1.0), stroke=op.stroke and replace(op.stroke, color=middle))
    if op.stroke:
        # The pen has the colours of the pieces too. Its area becomes part of the shape.
        builder = sk.OpBuilder(fix_winding=True, keep_starting_points=False)
        for part in (path, replace(op.stroke, join=0, miter=2).outline(path)):
            builder.add(part, sk.PathOp.UNION)
        try:
            path = builder.resolve()
        except sk.PathOpsError:
            return None
    shade = Gradient("linear", angle, [])
    at = shade.position(path.bounds, *np.array([np.mean(p.corners, 0) for p in run]).T)
    where = np.concatenate([[0], np.clip(at, 0, 1), [1]])
    table = np.c_[colors[[0, *range(len(run)), -1]], np.full(len(run) + 2, 255)]
    shade.stops = stops(where, table)
    return replace(op, path=path, fill=shade, stroke=None) if shade.stops else None


def blend(ops):
    result = []
    for run, seams in rows(ops):
        if seams is None:
            result.append(run)
            continue
        if len(run) < FEWEST:
            result += [p.op for p in run]
            continue
        if np.ptp([p.color for p in run], 0).max() <= 2 and (one := merged(run, seams, None)):
            result.append(one)
            continue
        angles = turns(run, seams)
        start = 0
        while start < len(run):
            wide = angles[start:]
            spread = np.maximum.accumulate(wide) - np.minimum.accumulate(wide)
            count, one = 1 + int((spread <= 2 * BEND).sum()), None
            while count >= FEWEST:
                part = run[start : start + count], seams[start : start + count - 1]
                angle = ramp(part[0], angles[start : start + count - 1])
                if angle is not None and (one := merged(*part, angle)):
                    break
                count = int(count * 0.75)
            if one is None:
                count, one = 1, run[start].op
            result.append(one)
            start += count
    return result
