"""Lines between shapes as connectors, which follow when a shape is moved."""

import math
from collections import defaultdict
from dataclasses import dataclass

from .arrows import flat, open_line
from .common import add, q
from .curves import split
from .forms import recognize, snapped
from .trace import Drawing

NEAR = 0.35  # points between the end of a line and a site, beside half the outline of the shape
ANY = 60  # steps of a freeform that can still be the outline of a node
CLEAR = 0.8  # points between a curve and a text beside it
LEAST = 0.05  # a connector has some extent even where its ends are above each other
LIKE = 0.07, 0.3  # a curve can be replaced by a connector: distance, relative, and mean angle (rad)
LOOP = 0.2, 0.4  # the same for a loop, which would stay behind otherwise
TURN = 0.2  # weight of the angle beside the distance where the closest connector is chosen
TILT = 0.005  # how much closer a connector must be that is not along the axes
GAP = 3  # points that a line may end before a shape, as "shorten" and rounded corners leave them
AIM = 0.95  # cosine of the angle in which a line has to point to the middle of a shape without text
RIGHT = math.pi / 2
CXN = {"start": "a:stCxn", "end": "a:endCxn"}


@dataclass
class Wire:
    preset: str
    points: list  # corners in page units, without superfluous ones
    adjust: tuple = ()
    start: tuple | None = None  # (drawing, site)
    end: tuple | None = None
    angle: float | None = None  # direction of the first side of a curve


class Sites:
    """Connection sites of the shapes on a page, found by their place."""

    CELL = 4

    def __init__(self, ops, texts):
        self.cells, self.loose, self.rims = defaultdict(list), [], []
        for order, op in enumerate(ops):
            if not isinstance(op, Drawing) or op.bundle is not None or op.label or op.equation is not None:
                continue
            if op.fill is None and open_line(op) is not None:
                continue
            path = snapped(op.path)
            x, y, r, b = op.path.bounds
            if len(path) > ANY or min(r - x, b - y) < 2 or path[-1][0] != "Z":
                continue
            slack = NEAR + (op.stroke.width / 2 if op.stroke else 0)
            form = recognize(op.path)
            if form is None:
                if id(op) in texts:
                    self.loose.append((order, op, slack, flat(path)))
                continue
            for number, site in enumerate(form.sites):
                self.cells[self.cell(site)].append((order, op, number, site, slack, form.middle))
            self.rims.append((op, form, slack, flat(path), 0.15 if id(op) in texts else AIM))

    def cell(self, p):
        return int(p[0] // self.CELL), int(p[1] // self.CELL)

    def at(self, p, before):
        """(drawing, site) for the end of a line that comes from another point."""
        x, y = self.cell(p)
        found = [
            (math.dist(p, site) - slack, -order, op, number)
            for i in (x - 1, x, x + 1) for j in (y - 1, y, y + 1)
            for order, op, number, site, slack, middle in self.cells.get((i, j), ())
            if heading(before, p, middle) > 0.15
        ]  # fmt: skip
        found = [f for f in found if f[0] <= 0]
        if found:
            _, _, op, number = min(found, key=lambda f: f[1])
            return op, number
        for _, op, slack, line in reversed(self.loose):
            l, t, r, b = op.path.bounds
            near = l - slack <= p[0] <= r + slack and t - slack <= p[1] <= b + slack
            if near and heading(before, p, ((l + r) / 2, (t + b) / 2)) > 0:
                spot, distance = nearest(line, p)
                if distance <= slack:
                    # A freeform can have its sites anywhere.
                    if spot not in op.sites:
                        op.sites.append(spot)
                    return op, op.sites.index(spot)
        for op, form, slack, line, aim in reversed(self.rims):
            l, t, r, b = op.path.bounds
            free = slack + GAP
            near = l - free <= p[0] <= r + free and t - free <= p[1] <= b + free
            if near and heading(before, p, form.middle) > aim and nearest(line, p)[1] <= free:
                # A basic shape has few sites. The line stays where it is until the shape is
                # moved, and goes to the closest site of the same side then.
                return op, closest(form, p)
        return None

    def apart(self, first, last, ends):
        """Different sites for both ends of a loop. On a single one it would vanish with the next move."""
        (op, one), (_, two) = ends
        if one == two:
            form = next((form for other, form, *_ in self.rims if other is op), None)
            one, two = (form and closest(form, p, one) for p in (first, last))
        return [None, None] if one == two else [(op, one), (op, two)]


def closest(form, p, besides=None):
    """Number of the site closest to a point, measured in the extent of the shape."""
    (l, t, r, b), (x, y) = form.box, form.local(*p)
    places = [(n, form.local(*site)) for n, site in enumerate(form.sites) if n != besides]
    return min(places, key=lambda s: math.hypot((s[1][0] - x) / (r - l), (s[1][1] - y) / (b - t)))[0]


def heading(before, p, middle):
    """Cosine of the angle between a line and the way from its end to the middle of a shape.

    A line that only grazes a shape, such as an axis under the marks of a plot,
    does not lead to it.
    """
    (a, b), (c, d) = (p[0] - before[0], p[1] - before[1]), (middle[0] - p[0], middle[1] - p[1])
    return (a * c + b * d) / (math.hypot(a, b) * math.hypot(c, d) or 1)


def nearest(line, p):
    """The point of a polygon closest to another point, and the distance."""
    best = None, math.inf
    for a, b in zip(line, line[1:]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        size = dx * dx + dy * dy
        t = min(1, max(0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / size)) if size else 0
        spot = round(a[0] + t * dx, 2), round(a[1] + t * dy, 2)
        if (distance := math.dist(spot, p)) < best[1]:
            best = spot, distance
    return best


def corners(path):
    """The corners of a polyline whose sides follow the axes."""
    points = [step[1] for step in path]
    result = [points[0]]
    for p in points[1:]:
        if math.dist(p, result[-1]) < 0.02:
            continue
        if min(abs(p[0] - result[-1][0]), abs(p[1] - result[-1][1])) > 0.02:
            return None
        across = abs(p[0] - result[-1][0]) > abs(p[1] - result[-1][1])
        if len(result) > 1:
            q_, r = result[-2:]
            if (abs(r[0] - q_[0]) > abs(r[1] - q_[1])) == across:
                if ((r[0] - q_[0]) * (p[0] - r[0]) + (r[1] - q_[1]) * (p[1] - r[1])) < 0:
                    return None
                result.pop()
        result.append(p)
    return result if len(result) > 1 else None


class Course:
    """Places relative to both ends, as the presets count them: along the first side, then across."""

    def __init__(self, start, end, across, least=LEAST):
        self.start, self.turned = start, across
        dx, dy = end[0] - start[0], end[1] - start[1]
        along, side = (dy, dx) if across else (dx, dy)
        self.flips = along < 0, side < 0
        self.wide, self.high = max(abs(along), least), max(abs(side), least)

    def local(self, p):
        dx, dy = p[0] - self.start[0], p[1] - self.start[1]
        u, v = (dy, dx) if self.turned else (dx, dy)
        return (-u if self.flips[0] else u) / self.wide, (-v if self.flips[1] else v) / self.high

    def page(self, u, v):
        u, v = u * self.wide * (-1 if self.flips[0] else 1), v * self.high * (-1 if self.flips[1] else 1)
        return (self.start[0] + v, self.start[1] + u) if self.turned else (self.start[0] + u, self.start[1] + v)


def steep(points):
    """Whether the first side runs up or down."""
    return abs(points[1][0] - points[0][0]) < abs(points[1][1] - points[0][1])


def bent(points):
    """(preset, adjust values) of an elbow. Every second coordinate is free."""
    count = len(points) - 1
    if not 2 <= count <= 5:
        return None
    course = Course(points[0], points[-1], steep(points))
    inner = [course.local(p) for p in points[1:-1]]
    values = [p[i % 2] for i, p in enumerate(inner)][: count - 2]
    return f"bentConnector{count}", tuple(values)


def turn(p, angle):
    c, s = math.cos(angle), math.sin(angle)
    return c * p[0] - s * p[1], s * p[0] + c * p[1]


def paces(line, count=24):
    """(point, direction) at equal distances along a line."""
    line = [line[0], *(b for a, b in zip(line, line[1:]) if math.dist(a, b) > 1e-6)]
    sides = [(a, b, math.dist(a, b)) for a, b in zip(line, line[1:])]
    whole, done, result = sum(side[2] for side in sides), 0, []
    for n in range(count + 1):
        while len(sides) > 1 and done + sides[0][2] < whole * n / count:
            done += sides.pop(0)[2]
        (x, y), (u, v), size = sides[0]
        t = min(1, (whole * n / count - done) / size)
        result.append(((x + t * (u - x), y + t * (v - y)), math.atan2(v - y, u - x)))
    return result


def bow(line, w, h):
    """How far along the first side a curve is halfway across it."""
    for a, b in zip(line, line[1:]):
        if min(a[1] / h, b[1] / h) <= 0.5 <= max(a[1] / h, b[1] / h) and a[1] != b[1]:
            return (a[0] + (h / 2 - a[1]) / (b[1] - a[1]) * (b[0] - a[0])) / w
    return None


def sides(way, least):
    """(flips, width, height) of the frame that spans a way. It has some extent in any case."""
    return tuple(v < -least for v in way), *(max(abs(v), least) for v in way)


def routes(line, angle):
    """The curves that the presets make when their first side points in one direction."""
    line = [turn((x - line[0][0], y - line[0][1]), -angle) for x, y in line]
    flips, *extent = sides(line[-1], LEAST)
    w, h = (-v if flip else v for v, flip in zip(extent, flips))
    if min(abs(w), abs(h)) > LEAST:
        yield "curvedConnector2", (), [[(0, 0), (w / 2, 0), (w, h / 2), (w, h)]]
    if abs(h) > LEAST and (share := bow(line, w, h)) is not None:
        x = share * w
        first = [(0, 0), (x / 2, 0), (x, h / 4), (x, h / 2)]
        yield "curvedConnector3", (share,), [first, [(x, h / 2), (x, 3 * h / 4), ((w + x) / 2, h), (w, h)]]


def around(path, op):
    """Whether a curve leaves a shape and comes back to it."""
    l, t, r, b = op.path.bounds
    line = flat(path)
    return any(s[0] == "C" for s in path) and all(not (l < x < r and t < y < b) for x, y in line[2:-2])


def touches(line, box):
    """Whether a line runs through a box or hardly past it."""
    l, t, r, b = box[0] - CLEAR, box[1] - CLEAR, box[2] + CLEAR, box[3] + CLEAR
    for (x, y), (u, v) in zip(line, line[1:]):
        enter, leave = 0, 1
        for p, way, low, high in ((x, u - x, l, r), (y, v - y, t, b)):
            if abs(way) < 1e-9:
                enter = enter if low < p < high else 2
            else:
                one, two = sorted(((low - p) / way, (high - p) / way))
                enter, leave = max(enter, one), min(leave, two)
        if enter <= leave:
            return True
    return False


def curved(path, loop=False, words=()):
    """(preset, adjust values, angle) of the connector closest to a curve.

    PowerPoint has curves that leave both ends along the sides of their frame, which
    can stand at any angle. It draws them along the axes once a shape is moved, so
    such a frame is best where it is nearly as close. words has the boxes of texts, such
    as that on the line. The connector stays off them where the curve does.
    """
    start, end = path[0][1], path[-1][-1]
    line = flat(path, 16)
    size = max(math.dist(start, p) for p in line)
    if size < 1:
        return None
    course = paces(line)
    way = course[0][1]
    if path[1][0] == "C" and math.dist(start, path[1][1]) > 0.5:
        way = math.atan2(path[1][1][1] - start[1], path[1][1][0] - start[0])
    best, limits = (math.inf, None), LOOP if loop else LIKE
    words = [box for box in words if not touches(line, box)]
    for angle in (*(math.radians(5 * n) for n in range(72)), way):
        for preset, adjust, parts in routes(line, angle):
            drawn = [turn(split(part, 0, i / 16)[-1], angle) for part in parts for i in range(17)]
            drawn = [(x + start[0], y + start[1]) for x, y in drawn]
            pairs = [*zip(course, paces(drawn))]
            bends = [abs(math.remainder(a - b, 2 * math.pi)) for (_, a), (_, b) in pairs]
            apart, bend = max(math.dist(a, b) for (a, _), (b, _) in pairs), math.hypot(*bends) / math.sqrt(len(bends))
            found = preset, adjust, angle
            cost = apart / size + TURN * bend + TILT * (abs(math.sin(2 * angle)) > 1e-6)
            if apart < limits[0] * size and bend < limits[1] and cost < best[0] - 1e-6 and not any(touches(drawn, box) for box in words):
                best = cost, found
    return best[1]


def plan(ops, texts=(), words=(), curves=True):
    """Find the lines that PowerPoint would draw as connectors.

    texts names the shapes with a text in them. Only these attract a line when
    they have an irregular outline. words has the boxes of the other texts.
    PowerPoint draws most curves a little differently. Without curves they stay
    drawings.
    """
    lines = []
    for op in ops:
        if not isinstance(op, Drawing) or op.label or op.equation is not None:
            continue
        path = open_line(op)
        if path is not None and len(path) <= 12:
            lines.append((op, path))
    if not lines:
        return
    sites = Sites(ops, texts)
    for op, path in lines:
        first, last = path[0][1], path[-1][-1]
        points = [p for _, *points in path for p in points if math.dist(p, first) > 0.02]
        inner = points[0] if points else last, next((p for p in reversed([first, *points]) if math.dist(p, last) > 0.02), first)
        # A tip that stays a drawing would not follow the line.
        ends = [sites.at(*pair) if op.bundle is None else None for pair in zip((first, last), inner)]
        loop = None not in ends and ends[0][0] is ends[1][0]
        if loop:
            ends = sites.apart(first, last, ends) if around(path, ends[0][0]) else [None, None]
        if len(path) == 2 and path[1][0] == "L":
            preset = "straightConnector1" if op.head or op.tail or any(ends) else "line"
            op.wire = Wire(preset, [first, last], (), *ends)
        elif all(step[0] == "L" for step in path[1:]):
            points = corners(path) if any(ends) else None
            if found := points and (("straightConnector1", ()) if len(points) == 2 else bent(points)):
                op.wire = Wire(found[0], points, found[1], *ends)
        elif curves and (all(ends) or any(ends) and (op.head or op.tail)) and (found := curved(path, loop, words)):
            op.wire = Wire(found[0], [first, last], found[1], *ends, found[2])


def write(shape, wire, scaled):
    """Position and geometry of a connector. scaled maps page points to EMU."""
    props = add(shape, "spPr")
    points = [step[1] for step in scaled([("M", wire.points[0]), *(("L", p) for p in wire.points[1:])])]
    (x, y), (u, v) = points[0], points[-1]
    one = scaled([("M", (0, 0)), ("L", (LEAST, 0))])
    least = one[1][1][0] - one[0][1][0]
    if wire.angle is not None:
        angle = round(math.degrees(wire.angle) * 60000) % 21600000
        flips, w, h = sides(turn((u - x, v - y), -wire.angle), least)
    elif len(points) == 2:
        angle, flips, w, h = 0, (u < x - 0.5, v < y - 0.5), abs(u - x), abs(v - y)
    else:
        course = Course(points[0], points[-1], steep(points), least)
        angle, flips, w, h = 5400000 * course.turned, course.flips, course.wide, course.high
        if course.turned:
            # Turning by 90° swaps the sense of one axis.
            flips = flips[0], not flips[1]
    xf = add(props, "a:xfrm", rot=angle or None)
    for flip, name in zip(flips, ("flipH", "flipV")):
        if flip:
            xf.set(name, "1")
    add(xf, "a:off", x=round((x + u - w) / 2), y=round((y + v - h) / 2))
    add(xf, "a:ext", cx=round(w), cy=round(h))
    guides = add(add(props, "a:prstGeom", prst=wire.preset), "a:avLst")
    for number, value in enumerate(wire.adjust, 1):
        add(guides, "a:gd", name=f"adj{number}", fmla=f"val {round(100000 * value)}")
    return props


def link(wires, made):
    """Name the joined shapes once every object of the slide has its identifier."""
    for wire, holder in wires:
        for side, tag in CXN.items():
            joint = getattr(wire, side)
            target = joint and made.get(id(joint[0]))
            if target is not None:
                add(holder, tag, id=target.get("id"), idx=joint[1])


def relink(tree, identifiers=None):
    """Follow new identifiers, and let go of shapes that are no longer there."""
    known = {n.get("id") for n in tree.iter(q("cNvPr"))}
    for node in [n for tag in CXN.values() for n in tree.iter(q(tag))]:
        ident = node.get("id") if identifiers is None else identifiers.get(node.get("id"))
        if ident in known:
            node.set("id", ident)
        else:
            node.getparent().remove(node)


def write_sites(props, sites):
    """Connection sites of a freeform, which keep their relative place in it."""
    if not sites:
        return
    off, ext = (props.find(q("a:xfrm") + "/" + q("a:" + k)) for k in ("off", "ext"))
    guides, joints = (props.find(q("a:custGeom") + "/" + q("a:" + k)) for k in ("gdLst", "cxnLst"))
    for number, site in enumerate(sites):
        names = f"siteX{number}", f"siteY{number}"
        for name, value, start, size, side in zip(names, site, ("x", "y"), ("cx", "cy"), "wh"):
            length = max(1, int(ext.get(size)))
            place = min(length, max(0, round(value - int(off.get(start)))))
            add(guides, "a:gd", name=name, fmla=f"*/ {place} {side} {length}")
        add(add(joints, "a:cxn", ang=0), "a:pos", x=names[0], y=names[1])
