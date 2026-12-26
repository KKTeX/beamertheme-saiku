"""Basic shapes that PowerPoint offers, recognized in painted outlines."""

import math
from dataclasses import dataclass

import pathops as sk

from .curves import steps
from .drawing_paths import box as path_box
from .drawing_paths import simplify


@dataclass
class Form:
    kind: str  # preset of Office, or "path"
    box: tuple  # before it is turned
    radius: float = 0
    turn: float = 0  # degrees clockwise around the middle
    path: sk.Path | None = None  # upright outline of a freeform

    @property
    def middle(self):
        l, t, r, b = self.box
        return (l + r) / 2, (t + b) / 2

    def page(self, x, y):
        """A point of the upright shape where it is on the page."""
        (cx, cy), a = self.middle, math.radians(self.turn)
        x, y = x - cx, y - cy
        return cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a)

    def local(self, x, y):
        """A point of the page in the upright shape."""
        (cx, cy), a = self.middle, math.radians(self.turn)
        x, y = x - cx, y - cy
        return cx + x * math.cos(a) + y * math.sin(a), cy - x * math.sin(a) + y * math.cos(a)

    @property
    def sites(self):
        """Where PowerPoint attaches connectors, in its order."""
        (l, t, r, b), (cx, cy) = self.box, self.middle
        points = [(cx, t), (l, cy), (cx, b), (r, cy)]
        if self.kind == "ellipse":
            x, y = (r - l) / 2 * math.sqrt(0.5), (b - t) / 2 * math.sqrt(0.5)
            for i, corner in zip((1, 3, 5, 7), ((cx - x, cy - y), (cx - x, cy + y), (cx + x, cy + y), (cx + x, cy - y))):
                points.insert(i, corner)
        elif self.kind == "path":
            return []
        return [self.page(x, y) for x, y in points]

    @property
    def inner(self):
        """The part of the upright shape in which PowerPoint sets its text."""
        l, t, r, b = self.box
        dx = dy = 0
        if self.kind == "roundRect":
            dx = dy = 0.29289 * self.radius
        elif self.kind == "ellipse":
            dx, dy = 0.146447 * (r - l), 0.146447 * (b - t)
        elif self.kind == "diamond":
            dx, dy = (r - l) / 4, (b - t) / 4
        return l + dx, t + dy, r - dx, b - dy


def rounded(path):
    """(corner box, radius) of a rectangle with four equal circular corners."""
    ops = "".join(s[0] for s in path)
    if ops.count("C") != 4 or ops.count("M") != 1 or set(ops) - set("MLCZ") or len(ops) > 11:
        return None
    l, t, r, b = path_box(path)
    w, h = r - l, b - t
    if min(w, h) <= 0:
        return None
    tolerance = 0.002 * min(w, h) + 0.01
    current = path[0][1]
    radii = []
    for op, *points in path[1:]:
        if op == "C":
            (x0, y0), (x1, y1) = current, points[-1]
            radii += [abs(x1 - x0), abs(y1 - y0)]
            corner = min(
                ((x, y) for x in (l, r) for y in (t, b)),
                key=lambda c: math.dist(c, (x0, y0)) + math.dist(c, (x1, y1)),
            )
            for p, c in (((x0, y0), points[0]), ((x1, y1), points[1])):
                # Both tangents run along the sides towards the corner.
                if abs(math.dist(p, corner) - radii[-1]) > 3 * tolerance:
                    return None
                if abs(math.dist(p, c) - 0.5523 * radii[-1]) > 0.02 * radii[-1] + tolerance:
                    return None
        elif op == "L":
            (x0, y0), (x1, y1) = current, points[0]
            if min(abs(x1 - x0), abs(y1 - y0)) > tolerance:
                return None
        if points:
            current = points[-1]
    radius = sum(radii) / 8
    if max(radii) - min(radii) > 3 * tolerance or radius > min(w, h) / 2 + tolerance:
        return None
    return (l, t, r, b), min(radius, min(w, h) / 2)


def snapped(path):
    """Steps of a path without the noise of the coordinates."""
    return [(op, *((round(x, 3), round(y, 3)) for x, y in points)) for op, *points in steps(path)]


def upright(path):
    """The shape of a path whose sides follow the axes, else None."""
    basic = simplify(path)
    if basic[0][0] in "RE":
        return Form("rect" if basic[0][0] == "R" else "ellipse", path_box(basic))
    if corner := rounded(path):
        return Form("roundRect", *corner)
    if "".join(step[0] for step in path) in ("MLLLZ", "MLLLLZ"):
        l, t, r, b = path_box(path)
        cx, cy = (l + r) / 2, (t + b) / 2
        points = [step[1] for step in path[:4]]
        near = 0.004 * min(r - l, b - t) + 0.01
        if all(min(math.dist(p, k) for p in points) < near for k in ((cx, t), (l, cy), (cx, b), (r, cy))):
            return Form("diamond", (l, t, r, b))
    return None


def recognize(path, angle=None):
    """The basic shape of a closed path. The angle is that of the text in it."""
    steps_ = snapped(path)
    if not steps_ or [step[0] for step in steps_].count("M") > 1:
        return None
    if angle is None:
        form = upright(steps_)
        if form or len(steps_) > 11:
            return form
        # The longest side tells how the shape is turned.
        points = [step[-1] for step in steps_ if len(step) > 1]
        sides = [(math.dist(a, b), a, b) for a, b, step in zip(points, points[1:], steps_[1:]) if step[0] == "L"]
        if len(sides) < 2 or steps_[-1][0] != "Z":
            return None
        _, (x, y), (u, v) = max(sides)
        angle = math.degrees(math.atan2(v - y, u - x))
        angle -= 90 * round(angle / 90)
    if abs(angle) < 0.01:
        return upright(steps_)
    l, t, r, b = path.bounds
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    form = upright(noisy(path.transform(c, -s, s, c, 0, 0)))
    if form is None:
        return None
    (x, y), (l, t, r, b) = form.middle, form.box
    dx, dy = c * x - s * y - x, s * x + c * y - y
    return Form(form.kind, (l + dx, t + dy, r + dx, b + dy), form.radius, angle)


def freeform(path, turn=0):
    """Any other path, turned as the text in it."""
    if abs(turn) < 0.01:
        return Form("path", path.bounds, path=path)
    x, y, r, b = path.bounds
    x, y = (x + r) / 2, (y + b) / 2
    c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    flat = path.transform(c, -s, s, c, x - c * x - s * y, y + s * x - c * y)
    l, t, r, b = flat.bounds
    # The middle of the upright box is elsewhere on the page.
    u, v = (l + r) / 2 - x, (t + b) / 2 - y
    flat = flat.transform(1, 0, 0, 1, c * u - s * v - u, s * u + c * v - v)
    return Form("path", flat.bounds, 0, turn, flat)


def noisy(path):
    """Snap the corners of a turned path to common coordinates."""
    seen = []

    def near(value):
        for old in seen:
            if abs(old - value) < 0.004:
                return old
        seen.append(value)
        return value

    return [(op, *((near(x), near(y)) for x, y in points)) for op, *points in steps(path)]


def polygon(points):
    path = sk.Path()
    path.moveTo(*points[0])
    for p in points[1:]:
        path.lineTo(*p)
    path.close()
    return path
