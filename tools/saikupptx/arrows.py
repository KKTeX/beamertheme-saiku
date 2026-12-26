"""A line and the tip drawn at its end are one arrow.

TeX shortens the line and paints a small shape before it. PowerPoint has a few
kinds of line ends instead, whose size depends on the width of the line. Where
one of them looks like the tip, the line gets it and reaches the point of the
tip again. Other tips stay drawings, grouped with their line.
"""

import math
from itertools import count

import pathops as sk

from .curves import split, steps
from .forms import polygon
from .trace import Drawing

# Length and width of a line end relative to the line, of which the first 2 pt count at least.
SIZES = {"sm": 2, "med": 3, "lg": 5}
THIN = 2
# Outlines of length and width 1 with the point at the origin
OUTLINES = {
    "triangle": [(0, 0), (-1, 0.5), (-1, -0.5)],
    "stealth": [(0, 0), (-1, 0.5), (-0.6, 0), (-1, -0.5)],
    "diamond": [(0, 0), (-0.5, 0.5), (-1, 0), (-0.5, -0.5)],
    "oval": [((math.cos(i * math.pi / 16) - 1) / 2, math.sin(i * math.pi / 16) / 2) for i in range(32)],
}
CENTERED = ("diamond", "oval")  # these lie around the end of the line, the others before it
UNLIKE = 0.35  # area in which two shapes of equal size may differ, relative to the tip
CLOSE = 1.55  # and how much longer or wider one may be


def flat(path, parts=8):
    """Points along the outline."""
    result, current, start = [], None, None
    for op, *points in path:
        if op == "M":
            current = start = points[0]
            result.append(current)
        elif op == "Z":
            result.append(start)
        elif op == "L":
            current = points[0]
            result.append(current)
        else:
            curve = [current, *points]
            result += [split(curve, 0, i / parts)[-1] for i in range(1, parts)] + [points[-1]]
            current = points[-1]
    return result


def cubic(path):
    """The same path with cubic curves only."""
    result, current = [], None
    for op, *points in path:
        if op == "Q":
            ctrl, end = points
            points = [*(tuple((a + 2 * b) / 3 for a, b in zip(p, ctrl)) for p in (current, end)), end]
            op = "C"
        result.append((op, *points))
        current = points[-1] if points else current
    return result


def backwards(path):
    """An open path walked from its end."""
    points = [p for _, *part in path for p in part][::-1]
    result, i = [("M", points[0])], 1
    for op, *part in path[:0:-1]:
        result.append((op, *points[i : i + len(part)]))
        i += len(part)
    return result


def heading(path):
    """Unit vector in which an open path arrives at its end."""
    points = [p for _, *part in path for p in part]
    end = points[-1]
    for p in points[-2::-1]:
        if (length := math.dist(p, end)) > 1e-3:
            return (end[0] - p[0]) / length, (end[1] - p[1]) / length
    return None


def open_line(op):
    """The steps of a stroked path with two ends, else None."""
    if not isinstance(op, Drawing) or op.stroke is None or op.fill is not None or op.equation is not None:
        return None
    try:
        path = cubic(steps(op.path))
    except ValueError:
        return None
    if len(path) < 2 or any(part[0] in "MZ" for part in path[1:]):
        return None
    points = [p for _, *part in path for p in part]
    return path if math.dist(points[0], points[-1]) > 0.01 or len(points) > 2 else None


class Tip:
    """A small drawing seen from the end of a line, in the direction of the line."""

    def __init__(self, op, end, ahead):
        (x, y), (c, s) = end, ahead
        self.op = op
        self.local = lambda p: (c * (p[0] - x) + s * (p[1] - y), c * (p[1] - y) - s * (p[0] - x))
        area = op.path if op.stroke is None else op.stroke.outline(op.path)
        if op.stroke and op.fill is not None:
            area = sk.op(op.path, area, sk.PathOp.UNION)
        self.area = area.transform(c, -s, s, c, -c * x - s * y, s * x - c * y)
        self.back, self.low, self.front, self.high = self.area.bounds
        self.length, self.width = self.front - self.back, self.high - self.low
        self.tall = self.across(self.front, 0.02)
        side = (self.tall[0] + self.tall[1]) / 2
        self.point = x + c * self.front - s * side, y + s * self.front + c * side

    def across(self, u, reach):
        """Lowest and highest point of the outline near one place of its length."""
        found = [v for t, v in flat(steps(self.area)) if abs(t - u) <= reach * self.length]
        return (min(found), max(found)) if found else (0, 0)

    def fits(self, pen):
        """Lies at the end of the line, the same on both sides of it. The line can end between two tips."""
        w = pen.width
        return (
            -2 * self.length - w < self.back < 0.75 * w and self.front > -self.length - w
            and abs(self.low + self.high) < 0.12 * self.width + 0.1 * w
            and max(self.length, self.width) < 30 * w + 12
        )  # fmt: skip

    def barbs(self):
        """Two strokes that meet at the point."""
        path = open_line(self.op)
        if path is None or self.length < 0.25 * self.width or self.tall[1] - self.tall[0] > 0.4 * self.width:
            return False
        line = [self.local(p) for p in flat(path)]
        ends, reach = (line[0], line[-1]), max(u for u, _ in line)
        middle = [abs(v) for u, v in line if abs(u - (self.back + reach) / 2) < 0.2 * self.length]
        return (
            ends[0][1] * ends[1][1] < 0 and all(u < self.back + 0.35 * self.length for u, _ in ends)
            and reach > self.front - 1.5 * self.op.stroke.width
            and max(middle, default=0) < 0.36 * self.width
        )  # fmt: skip

    def kind(self):
        """The line end with this shape, whatever its size."""
        if self.op.fill is None:
            return "arrow" if self.barbs() else None
        size = abs(self.area.area)
        unlike = {}
        for name, shape in OUTLINES.items():
            other = polygon([(self.front + u * self.length, (self.low + self.high) / 2 + v * self.width) for u, v in shape])
            common = abs(sk.op(self.area, other, sk.PathOp.INTERSECTION).area)
            unlike[name] = (size + abs(other.area) - 2 * common) / size
        best = min(unlike, key=unlike.get)
        return best if unlike[best] < UNLIKE else None

    def native(self, pen, factor):
        """(type, w, len) of the line end that looks like this tip, and its length on the page."""
        kind = self.kind() if self.front > -0.1 * pen.width and self.back > -self.length - pen.width else None
        if kind is None:
            return None
        base = max(pen.width, THIN / factor)
        sizes = {name: (size + 0.5 * (kind == "arrow")) * base for name, size in SIZES.items()}
        found = []
        for wanted in (self.width, self.length):
            name = min(sizes, key=lambda n: abs(math.log(sizes[n] / wanted)))
            if not 1 / CLOSE < sizes[name] / wanted < CLOSE:
                return None
            found.append(name)
        return (kind, *found), sizes[found[1]]


def even(path, goals):
    """Whether a curve gets equally long handles, as edges of TikZ have, when only its ends are moved."""
    if len(path) != 2 or path[1][0] != "C":
        return False
    (_, a), (_, b, c, d) = path
    return abs(math.dist(goals.get("head", a), b) - math.dist(c, goals.get("tail", d))) < 0.05


def reach(path, goal, moving=False):
    """The line with its last point moved to the goal, without a visible change of the rest."""
    op, *points = path[-1]
    start = path[-2][-1]
    if op == "L":
        return [*path[:-1], ("L", goal)]
    curve = [start, *points]
    old = [split(curve, 0, i / 16)[-1] for i in range(1, 17)]
    options = [[*curve[:-1], goal]]
    # TeX either moves the end of a curve only or cuts the curve. Undo both.
    length = max(math.dist(start, points[-1]), 1e-6)
    around = [1 + i / 40 * min(1, 2 * math.dist(points[-1], goal) / length) for i in range(41)]
    longer = min((grown(curve, t) for t in around), key=lambda c: math.dist(c[-1], goal))
    options.append([*longer[:-1], goal])

    def change(option):
        dots = [split(option, 0, i / 64)[-1] for i in range(1, 65)]
        return max(min(math.dist(p, r) for r in dots) for p in old)

    # Moving the end keeps its direction, so it goes first when both are about as close.
    moved, cut = map(change, options)
    best = options[moved > 1.4 * cut + 0.05 and not moving]
    if min(moved, cut) > 0.4 + 0.02 * length:
        return [*path, ("L", goal)]
    return [*path[:-1], ("C", *best[1:])]


def grown(points, t):
    """The same polynomial curve up to a parameter beyond its end."""
    left, rest = [points[0]], list(points)
    while len(rest) > 1:
        rest = [tuple(a + (b - a) * t for a, b in zip(p, r)) for p, r in zip(rest, rest[1:])]
        left.append(rest[0])
    return left


def trace_back(path):
    out = sk.Path()
    for op, *points in path:
        {"M": out.moveTo, "L": out.lineTo, "C": out.cubicTo}[op](*[v for p in points for v in p])
    return out


KEYS = ("owner", "equation", "figure", "within", "table", "cell")


def join(ops, factor):
    """Give the lines their tips back. Consecutive drawings of the page, in paint order."""
    result, bundles, i = [], count(1), 0
    while i < len(ops):
        line, i = ops[i], i + 1
        result.append(line)
        path = open_line(line)
        if path is None:
            continue
        pen, ends = line.stroke, {}
        paint = pen.color, pen.alpha
        sides = {"tail": path, "head": backwards(path)}
        sides = {side: (p, heading(p)) for side, p in sides.items()}
        taken = []
        while i + len(taken) < len(ops):
            op = ops[i + len(taken)]
            if (
                not isinstance(op, Drawing) or any(getattr(op, k) != getattr(line, k) for k in KEYS)
                or any(p != paint for p in (op.fill, op.stroke and (op.stroke.color, op.stroke.alpha)) if p is not None)
            ):  # fmt: skip
                break
            x, y, r, b = op.path.bounds
            if max(r - x, b - y) > 30 * pen.width + 12:
                break
            for side, (p, ahead) in sides.items():
                tip = ahead and Tip(op, p[-1][-1], ahead)
                if tip and tip.fits(pen):
                    ends.setdefault(side, []).append(tip)
                    break
            else:
                break
            taken.append(op)
        if not taken:
            continue
        i += len(taken)
        native = {side: tips[0].native(pen, factor) if len(tips) == 1 else None for side, tips in ends.items()}
        if all(native.values()):
            goals = {}
            for side, (kind, length) in native.items():
                (x, y), (c, s) = ends[side][0].point, sides[side][1]
                back = length / 2 if kind[0] in CENTERED else 0
                goals[side] = x - c * back, y - s * back
                setattr(line, side, kind)
            moving = even(path, goals)
            for side, goal in goals.items():
                walk = reach(path if side == "tail" else backwards(path), goal, moving)
                path = walk if side == "tail" else backwards(walk)
            line.path = trace_back(path)
        else:
            number = next(bundles)
            for op in (line, *taken):
                op.bundle = number
            result.extend(taken)
    return result
