"""What the drawings of one pgfplots axis show, checked against its coordinates.

The export hook tells which drawing is a bar, a curve or a tick, and the values
behind them. A series is only recognised if a chart with these values would
paint the same things in the same places.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from urllib.parse import unquote

from .curves import steps
from .flow import Typesetter, typeface
from .trace import Drawing, Text

NEAR = 0.35  # page points. TeX's own arithmetic is that coarse on a large axis.
TOUCH = 0.05
PAIR = re.compile(r"\{\{([^{}]*)\}\{([^{}]*)\}\}")
FLOAT = re.compile(r"([0-5])Y([-+.\d]+)e([-+]?\d+)\]?")


class Unlike(Exception):
    """A chart would not look like this axis."""


def read(path):
    """{number of the axis: {fact: value}} as the hook wrote them."""
    result = {}
    if not path.is_file():
        return result
    for line in path.read_text("utf-8", "replace").splitlines():
        number, _, rest = line.partition("\t")
        name, _, value = rest.partition("\t")
        if number.isdigit():
            result.setdefault(int(number), {}).setdefault(name, value)
    return result


def number(text):
    """A number as pgf writes it, or None for no value at this place."""
    if match := FLOAT.fullmatch(text):
        kind, digits, power = match.groups()
        return None if kind in "345" else (-1 if kind == "2" else 1) * float(f"{digits}e{power}")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def tidy(value, digits=10):
    return float(f"{value:.{digits}g}") + 0.0


class Scale:
    """One direction of an axis: values, what TeX calculates with, and the page."""

    def __init__(self, facts, name, start, end):
        self.name = name
        power, shift = facts[f"scale-{name}"].split("/")
        self.power, self.shift = int(power), float(shift)
        self.low, self.high = map(number, facts[f"range-{name}"].split("/"))
        self.base = facts.get(f"base-{name}")
        if self.base is not None:
            self.base = float(self.base[1:] or math.e)
        self.reversed = facts.get(f"direction-{name}") == "r"
        self.start, self.end = (end, start) if self.reversed else (start, end)
        if None in (self.low, self.high) or self.high <= self.low or abs(end - start) < 5:
            raise Unlike("range")
        self.major = [(int(i), number(v)) for i, v in PAIR.findall(facts.get(f"major-{name}", ""))]
        self.minor = [number(v) for _, v in PAIR.findall(facts.get(f"minor-{name}", ""))]
        self.names = []
        while f"name-{name}-{len(self.names)}" in facts:
            self.names.append(re.sub(r"\\[A-Za-z]*\s*|[{}]", "", facts[f"name-{name}-{len(self.names)}"]).strip())

    def inner(self, coordinate):
        """What TeX places on the axis for a coordinate. It has the logarithm already."""
        return coordinate if self.base else coordinate * 10.0**self.power - self.shift

    def value(self, inner):
        """The plainest number at a place. TeX's arithmetic keeps about five digits."""
        slack = 1.5e-4 * (self.high - self.low)
        if self.base:
            exact = self.base**inner
            tries = (tidy(exact, digits) for digits in range(1, 9))
            return next((v for v in tries if v > 0 and abs(math.log(v, self.base) - inner) <= slack), exact)
        exact = (inner + self.shift) / 10.0**self.power
        return math.copysign(plain(abs(exact), slack / 10.0**self.power), exact) + 0.0

    def place(self, inner):
        return self.start + (inner - self.low) / (self.high - self.low) * (self.end - self.start)

    def at(self, value):
        if self.base:
            return self.place(math.log(value, self.base)) if value > 0 else math.nan
        return self.place(self.inner(value))

    def back(self, place):
        return self.value(self.low + (place - self.start) / (self.end - self.start) * (self.high - self.low))

    def sees(self, place, slack=NEAR):
        return min(self.start, self.end) - slack <= place <= max(self.start, self.end) + slack

    def clip(self, place):
        return min(max(place, min(self.start, self.end)), max(self.start, self.end))


@dataclass
class Look:
    """Letters that one text setting of a chart can show."""

    latin: object
    asian: object
    size: float
    color: str
    alpha: float
    bold: bool
    italic: bool

    @property
    def key(self):
        faces = tuple(typeface(f) if f else None for f in (self.latin, self.asian))
        return *faces, round(self.size, 1), self.color, round(self.alpha, 3), self.bold, self.italic

    def count(self):
        """Embed all digits: the numbers change with the data."""
        for face in (self.latin, self.asian):
            if face:
                face.used.update("0123456789.,\u2212")


@dataclass
class Label:
    text: str
    ops: list
    box: tuple
    angle: float = 0
    lines: list = field(default_factory=list)
    look: Look | None = None
    shift: tuple = (0, 0)  # to keep a title clear of the numbers

    @property
    def center(self):
        l, t, r, b = self.box
        return (l + r) / 2, (t + b) / 2


@dataclass
class Mark:
    symbol: str
    size: float
    fill: tuple | None
    stroke: object

    @property
    def key(self):
        pen = self.stroke and (self.stroke.color, round(self.stroke.width, 2), self.stroke.alpha)
        return self.symbol, round(self.size, 1), self.fill, pen


@dataclass
class Series:
    number: int
    kind: str  # "bar", "area" or "line"
    points: list
    order: int
    fill: tuple | None = None
    stroke: object = None
    smooth: bool = False
    line: bool = True
    marks: dict = field(default_factory=dict)  # index of the point → Mark
    labels: dict = field(default_factory=dict)  # index of the point → Label
    bars: list = field(default_factory=list)  # index of the point → (start, end, low side, high side)
    width: float = 0  # of the bars, on the page
    offset: float = 0  # of their middle from the coordinate
    edge: list = field(default_factory=list)  # lower outline of an area
    near: tuple | None = None  # how the numbers beside the points are set
    along: int = 1  # the direction in which its values are measured
    base: float | None = None  # inner coordinate where the bars or the area begin
    name: str = ""
    totals: list = field(default_factory=list)
    errors: dict = field(default_factory=dict)  # direction → {index of the point: [down, up]}
    whisker: tuple | None = None  # their pen, and whether they have caps
    used: list = field(default_factory=list)


def pieces(op):
    """Contours of a drawing as (corner points, closed, any curve)."""
    found = []
    for verb, *points in steps(op.path):
        if verb == "M":
            found.append([[points[0]], False, False])
        elif verb == "Z":
            found[-1][1] = True
        else:
            found[-1][0].append(points[-1])
            found[-1][2] |= verb != "L"
    for piece in found:
        points = piece[0]
        if piece[1] and len(points) > 1 and close(points[0], points[-1], 0.01):
            points.pop()
    return found


def close(a, b, slack=NEAR):
    return abs(a[0] - b[0]) <= slack and abs(a[1] - b[1]) <= slack


def rectangles(op):
    """Bounds of all contours if every one of them is an upright rectangle."""
    result = []
    for points, closed, curved in pieces(op):
        xs, ys = zip(*points)
        l, r, t, b = min(xs), max(xs), min(ys), max(ys)
        corners = all(min(abs(x - l), abs(x - r)) < 0.02 and min(abs(y - t), abs(y - b)) < 0.02 for x, y in points)
        if not closed or curved or len(points) != 4 or not corners:
            return None
        result.append((l, t, r, b))
    return result


def symbol(op):
    """The marker of PowerPoint with the outline of a plot mark."""
    parts = pieces(op)
    l, t, r, b = op.path.bounds
    w, h = r - l, b - t
    if not parts or max(w, h) < 0.1:
        return None
    points, closed, curved = parts[0]
    if len(parts) == 1 and closed:
        if curved:
            round_ = abs(w - h) < 0.02 * w and abs(abs(op.path.area) - math.pi * w * h / 4) < 0.02 * w * h
            return "circle" if round_ else None
        if len(points) == 4 and abs(w - h) < 0.02 * w:
            if rectangles(op):
                return "square"
            middle = all(min(abs(x - (l + r) / 2), abs(y - (t + b) / 2)) < 0.02 * w for x, y in points)
            return "diamond" if middle else None
        if len(points) == 3:
            low = [y for _, y in points if abs(y - b) < 0.05 * h]
            top = [x for x, y in points if abs(y - t) < 0.05 * h]
            return "triangle" if len(low) == 2 and abs(top[0] - (l + r) / 2) < 0.05 * w else None
        return None
    if op.fill is not None or any(c or k or len(p) != 2 for p, c, k in parts):
        return None
    slopes = {round(math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) % 180 / 15) % 12 for (p, q), *_ in parts}
    known = {(0, 6): "plus", (3, 9): "x", (2, 6, 10): "star", (0, 4, 8): "star"}.get(tuple(sorted(slopes)))
    return known if len(parts) == len(slopes) else None


class Axis:
    """The drawings and texts of one axis, by the part they belong to."""

    def __init__(self, area, facts, ops, fonts, factor):
        if facts.get("type") != "rectangle" or "solid" in facts or not area.straight:
            raise Unlike("shape of the axis")
        self.fonts, self.factor = fonts, factor
        self.rect = l, t, r, b = area.rect
        self.facts = facts
        self.scales = Scale(facts, "x", l, r), Scale(facts, "y", b, t)
        self.stacked = {"x": 0, "y": 1}.get(facts.get("stacked"))
        self.parts = {}
        for order, op in ops:
            self.parts.setdefault(op.chart[1], []).append((order, op))

    def drawings(self, part):
        return [op for _, op in self.parts.get(part, ()) if isinstance(op, Drawing)]

    def texts(self, part):
        return [op for _, op in self.parts.get(part, ()) if isinstance(op, Text)]

    # ---- texts ---------------------------------------------------------
    def label(self, ops):
        """The words of a part, and how a chart can set them."""
        flow = Typesetter(ops, self.fonts, self.factor)
        blocks = flow.blocks()
        if not blocks or flow.outlines:
            return None
        text = " ".join(line.text.strip() for b in blocks for line in b.lines)
        boxes = [b.page_box for b in blocks]
        box = tuple(f(k[i] for k in boxes) for i, f in enumerate((min, min, max, max)))
        block = blocks[0]
        label = Label(text, ops, box, block.angle, block.lines if len(blocks) == 1 else [])
        if len(blocks) == 1 and not block.vertical and not any(line.bullet for line in block.lines):
            label.look = self.look([g for line in block.lines for g in line.glyphs if g.char != " "])
        return label

    @staticmethod
    def look(glyphs):
        words = [g for g in glyphs if g.char.isalnum()] or glyphs
        latin, asian = [g for g in words if not g.cjk], [g for g in words if g.cjk]
        main = latin if len(latin) >= len(asian) else asian
        faces = [Counter(id(g.face) for g in part).most_common(1)[0][0] if part else None for part in (latin, asian)]
        first = main[0]
        for g in glyphs:
            sign = not g.char.isalnum()
            if g.shift or g.hole or g.pen is not None or g.color != first.color or g.alpha != first.alpha:
                return None
            if abs(g.size - first.size) > 0.13 * first.size or (not sign and id(g.face) != faces[g.cjk]):
                return None
        styles = {(g.face.bold, g.face.italic or g.slant) for g in words}
        if len(styles) != 1:
            return None
        bold, italic = styles.pop()
        faces = [next((g.face for g in words if id(g.face) == f), None) for f in faces]
        return Look(*faces, first.size, first.color, first.alpha, bold, italic)

    # ---- plots ---------------------------------------------------------
    def coordinates(self, number_):
        """Values of the points, and the words that stand for some of them."""
        rows, _, typed = self.facts.get(f"plot-{number_}", "").partition("\t")
        rows = [tuple(number(v) for v in row.split(",")) for row in rows.split(" ") if row]
        typed = [tuple(unquote(v) for v in row.split(",")) for row in typed.split(" ") if row]
        if any(len(row) != 2 for row in rows):
            raise Unlike("coordinates")
        return rows, typed if len(typed) == len(rows) else None

    def series(self):
        """Every plot of the axis, in the order of the source."""
        orders = {}
        for part, ops in self.parts.items():
            if match := re.fullmatch(r"(default|markers|errorbars|mark)-(\d+)(?:-\d+)?", part):
                orders.setdefault(int(match[2]), []).extend(order for order, _ in ops)
        result = []
        for n, places in sorted(orders.items()):
            rows, typed = self.coordinates(n)
            if not rows:
                raise Unlike("plot")
            points = [None if None in row else tuple(s.inner(v) for s, v in zip(self.scales, row)) for row in rows]
            places = [p and tuple(s.place(v) for s, v in zip(self.scales, p)) for p in points]
            item = Series(n, "line", self.exact(rows, typed), min(orders[n]))
            item.totals = points
            self.body(item, places)
            self.marks(item, places)
            self.errors(item, places)
            result.append(item)
        if not result:
            raise Unlike("no plot")
        return result

    def exact(self, rows, typed):
        """Values without the rounding of TeX, where the author's numbers tell them."""
        result = []
        for i, row in enumerate(rows):
            if None in row:
                result.append(None)
                continue
            values = []
            for d, (scale, v) in enumerate(zip(self.scales, row)):
                value = tidy(scale.base**v, 5) if scale.base else tidy(v)
                given = number(typed[i][d]) if typed else None
                stacked = self.stacked == d
                if given is not None and (stacked or abs(given - value) <= 2e-4 * max(abs(value), 1e-9)):
                    value = given
                elif stacked:
                    value = math.nan
                values.append(value)
            result.append(tuple(values))
        return result

    def body(self, item, places):
        """Bars, an area or a curve. Raises unless it follows the coordinates."""
        ops = self.drawings(f"default-{item.number}")
        if not ops:
            item.line = False
            return
        main, *rest = ops
        if not isinstance(main.fill, (tuple, type(None))) or main.label:
            raise Unlike("paint")
        item.used = [main]
        item.fill, item.stroke = main.fill, main.stroke
        if main.fill and not main.stroke and rest and rest[0].stroke and not rest[0].fill:
            # What reaches out of the axis is filled and outlined in two steps.
            l, t, r, b = main.path.bounds
            u, v, x, y = rest[0].path.bounds
            if l - NEAR < u and t - NEAR < v and x < r + NEAR and y < b + NEAR:
                item.stroke = rest[0].stroke
                item.used.append(rest[0])
        # Anything after that is a node on the plot, and stays an object of its own.
        boxes = rectangles(main)
        if boxes and any(self.bars(item, places, boxes, d) for d in (1, 0)):
            return
        if main.fill:
            self.area(item, places, main)
        else:
            self.curve(item, places, main)

    def bars(self, item, places, boxes, d):
        """Pair the rectangles with the points. All keep the same distance across."""
        across, along = self.scales[1 - d], self.scales[d]
        seen = [i for i, p in enumerate(places) if p and across.sees(p[1 - d], TOUCH)]
        middle = lambda box: (box[1 - d] + box[3 - d]) / 2
        widths = [box[3 - d] - box[1 - d] for box in boxes]
        if max(widths) - min(widths) > NEAR:
            return False
        shifts = sorted((middle(boxes[0]) - places[i][1 - d] for i in seen), key=abs)
        for shift in shifts:
            bars, rest = {}, seen[:]
            for box in boxes:
                for i in rest:
                    goal = along.clip(places[i][d])
                    near, far = sorted((box[d], box[d + 2]), key=lambda v: -abs(v - goal))
                    if abs(middle(box) - shift - places[i][1 - d]) <= NEAR and abs(far - goal) <= NEAR:
                        bars[i] = near, far, box[1 - d], box[3 - d]
                        rest.remove(i)
                        break
                else:
                    break
            if len(bars) < len(boxes):
                continue
            bases = [near for near, *_ in bars.values()]
            base = sum(bases) / len(bases)
            if self.stacked is None and max(bases) - min(bases) > NEAR:
                continue
            if any(self.stacked is not None or abs(along.clip(places[i][d]) - base) > NEAR for i in rest):
                continue
            item.kind, item.along, item.bars = "bar", d, bars
            item.width, item.offset, item.base = sum(widths) / len(widths), shift, along.back(base)
            return True
        return False

    def curve(self, item, places, op):
        """All visible points lie on the pen's way, and it bends nowhere else."""
        if self.stacked is not None:
            raise Unlike("stacked lines")
        runs = [[]]
        for p in places:
            if p:
                runs[-1].append(p)
            elif runs[-1]:
                runs.append([])
        # A single point between two gaps has a mark but no line.
        runs = [run for run in runs if len(run) > 1]
        rest = [p for run in runs for p in run if self.visible(p)]
        parts = [piece for piece in pieces(op) if len(piece[0]) > 1]
        for points, _, curved in parts:
            item.smooth |= curved
            for p in points:
                if rest and close(p, rest[0]):
                    rest.pop(0)
                elif not self.border(p):
                    raise Unlike("curve")
        if rest or (len(parts) != len(runs) and all(self.visible(p) for run in runs for p in run)):
            raise Unlike("curve")

    def visible(self, p):
        return all(scale.sees(v, TOUCH) for scale, v in zip(self.scales, p))

    def border(self, p):
        return any(abs(p[d] - edge) < NEAR for d in (0, 1) for edge in (self.scales[d].start, self.scales[d].end))

    def area(self, item, places, op):
        parts = pieces(op)
        if len(parts) != 1 or None in places or not parts[0][1]:
            raise Unlike("area")
        points, _, item.smooth = parts[0]
        # It may begin anywhere on its outline, but keeps the order of the points.
        start = next((i for i, p in enumerate(points) if close(p, places[0])), None)
        if start is None or item.smooth:
            raise Unlike("area")
        points = points[start:] + points[:start]
        if not all(close(p, q) for p, q in zip(points, places)) or len(points) <= len(places):
            raise Unlike("area")
        rest = points[len(places) :]
        item.kind = "area"
        item.edge = rest
        if self.stacked is None:
            if max(y for _, y in rest) - min(y for _, y in rest) > NEAR:
                raise Unlike("area")
            item.base = self.scales[1].back(rest[0][1])

    def marks(self, item, places):
        """Plot marks and the words near them, each at its own point."""
        n = item.number
        found = {}
        single = {int(k.rpartition("-")[2]): k for k in self.parts if k.startswith(f"mark-{n}-")}
        for i, part in sorted(single.items()):
            if words := self.texts(part):
                item.labels[i] = self.label(words)
            for op in self.drawings(part):
                found.setdefault(i, []).append(op)
        step = 0
        for op in self.drawings(f"markers-{n}"):
            l, t, r, b = op.path.bounds
            middle = (l + r) / 2, (t + b) / 2
            slack = 0.2 * max(r - l, b - t) + NEAR
            i = next((k for k in range(step, len(places)) if places[k] and close(middle, places[k], slack)), None)
            if i is None:
                raise Unlike("marks")
            found.setdefault(i, []).append(op)
            step = i + 1
        for i, ops in found.items():
            kind = symbol(ops[0]) if len(ops) == 1 else None
            if kind is None or not (ops[0].fill is None or isinstance(ops[0].fill, tuple)):
                raise Unlike("mark")
            l, t, r, b = ops[0].path.bounds
            if item.kind != "line":
                raise Unlike("marks on bars")
            item.marks[i] = Mark(kind, max(r - l, b - t), ops[0].fill, ops[0].stroke)
            item.used = item.used + ops
        if not item.used and not item.labels:
            raise Unlike("invisible plot")

    def errors(self, item, places):
        """Error bars: lines from the points in the direction of one axis, and their caps."""
        ops = self.drawings(f"errorbars-{item.number}")
        if not ops:
            return
        caps, ends = [], []
        for op in ops:
            for points, closed, curved in pieces(op):
                if closed or curved or len(points) != 2 or op.stroke is None:
                    raise Unlike("error bars")
                a, b = points
                d = 0 if abs(a[1] - b[1]) < 0.02 else 1
                start = [a[0], a[1]]
                if item.kind == "bar":
                    start[1 - item.along] -= item.offset
                i = next((k for k, p in enumerate(places) if p and close(start, p, NEAR)), None)
                if abs(a[1 - d] - b[1 - d]) > 0.02:
                    raise Unlike("error bars")
                if i is None:
                    caps.append(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2))
                    continue
                ends.append(b)
                scale, point = self.scales[d], item.points[i]
                far = scale.back(b[d])
                size = plain(abs(far - point[d]), 2e-4 * abs(scale.value(scale.high) - scale.value(scale.low)))
                item.errors.setdefault(d, {}).setdefault(i, [0, 0])[far > point[d]] = size
        if any(min((math.dist(c, e) for e in ends), default=9) > NEAR for c in caps) or (caps and len(caps) != len(ends)):
            raise Unlike("caps")
        if len({(op.stroke.color, op.stroke.width, op.stroke.dash) for op in ops}) != 1 or (item.kind == "area"):
            raise Unlike("error bars")
        item.whisker = ops[0].stroke, bool(caps)
        item.used = item.used + ops


def plain(value, slack):
    """The shortest decimal number near a value."""
    if value <= slack:
        return 0.0
    first = -math.ceil(math.log10(slack)) - 4
    return next((v for v in (round(value, k) + 0.0 for k in range(first, first + 8)) if abs(v - value) <= slack), value)
