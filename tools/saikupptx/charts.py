"""pgfplots axes → PowerPoint charts with their data.

What a chart paints exactly like TeX goes into the chart. Everything else of
the axis, from a tick label with a formula to an arrow drawn by hand, stays an
ordinary object around it.
"""

import io
import math
import re
from collections import Counter
from dataclasses import dataclass, field

from lxml import etree as ET

from .common import NS, add, q
from .drawing_style import Style, write_style
from .flow import back, runs, typeface
from .fonts import rise
from .pies import pie
from .plots import NEAR, Axis, Unlike, pieces, rectangles, tidy
from .trace import Area, Mark, Text

C = "http://schemas.openxmlformats.org/drawingml/2006/chart"
CAPS, JOINS = ("butt", "round", "rect"), ("miter", "round", "bevel")
SHIFT = 1.5  # how far the bars at the edge may move for the sake of native axes
WIDEST = 5  # PowerPoint's largest gap, in widths of a bar
# Measured in PowerPoint for Mac 16, in sizes of the type: from the axis to the names beside it, or to
# the middle of those below it, and what an offset of 100 adds. Numbers always have that offset.
BESIDE, BELOW, OFFSET = 0.6, 0.9, 0.3
PADDING = 2.9, 1.0  # of a title, in points
SPARE = 0.5  # a gap that much larger makes the bars a little wider, which hardly shows
FIGURES = re.compile(r"(\D*?)([-−]?)(\d[\d,]*(?:\.\d+)?)(\D*)")


@dataclass
class Side:
    """One axis of the chart."""

    line: object = None  # Stroke
    cross: float | None = None  # page coordinate where it meets the other axis
    end: bool = False  # at the last category instead of the first
    look: object = None  # of the tick labels
    place: str = "none"
    format: str = "General"
    unit: float | None = None
    minor: float | None = None
    ticks: str = "none"
    grid: object = None
    fine: object = None  # the lines between them
    title: object = None
    skip: int = 1
    apart: int = 100  # offset of the tick labels from the line
    span: tuple | None = None  # from the axis to their far side: page coordinates in PowerPoint


@dataclass
class Chart(Mark):
    kind: str = ""  # "category" or "scatter"
    along: int = 1
    axis: Axis = None
    series: list = field(default_factory=list)
    names: list = field(default_factory=list)  # of the categories
    rows: list = field(default_factory=list)  # their inner coordinates
    between: bool = True
    blanks: str = "gap"  # what a line does at a missing value
    plot: tuple = ()  # place of the plot area on the page
    box: tuple = ()
    sides: tuple = ()
    border: object = None
    back: tuple | None = None
    title: object = None
    legend: tuple | None = None  # box, look, fill, stroke
    gap: int = 150
    overlap: int = 0
    flanks: tuple = (0, 0)  # series without values that keep narrow bars narrow
    turn: int = 0  # degrees from the top to the first slice of a pie
    sheet: object = None
    cover: list = field(default_factory=list)  # drawings that go on top of it
    second: object = None  # another axis in the same place, with its own scale

    @property
    def tag(self):
        return self.owner, self.figure, self.cell

    def join(self, other):
        """Take in a chart that only adds values with a scale of their own."""
        near = lambda a, b: len(a) == len(b) and all(abs(x - y) < NEAR for x, y in zip(a, b))
        d = 1 - self.along
        idle = other.sides[d]
        if (
            self.second is not None
            or (self.owner, self.figure, self.kind, self.names, self.between, self.blanks, self.along)
            != (other.owner, other.figure, other.kind, other.names, other.between, other.blanks, 1)
            or not near(self.plot, other.plot)
            or not near(self.axis.rect, other.axis.rect)
            or not near(self.spread, other.spread)
            or any((self.legend, other.legend, other.title, other.back, other.border, other.cover))
            or any((*self.flanks, *other.flanks))
            or any((idle.line, idle.look, idle.title, idle.grid, idle.fine))
        ):
            return False
        self.second = other
        self.box = enclose([self.box, other.box])
        self.sheet.join(other.sheet)
        return True

    @property
    def spread(self):
        """Where the categories are, or where x begins and ends."""
        scale = self.axis.scales[1 - self.along]
        return [scale.place(v) for v in self.rows] or [scale.at(0), scale.at(1)]

    def row(self, item, i):
        """The category of a point."""
        place = item.totals[i][1 - self.along]
        return min(range(len(self.rows)), key=lambda k: abs(self.rows[k] - place))


def adopt(ops, facts, fonts, factor):
    """Replace the drawings of every axis that a chart can show."""
    areas, members = {}, {}
    for order, op in enumerate(ops):
        if isinstance(op, Area):
            areas.setdefault(op.chart[0], op)
        elif op.chart:
            members.setdefault(op.chart[0], []).append((order, op))
    gone, charts, last = set(), {}, None
    for number, own in members.items():
        if number not in facts:
            continue
        try:
            if number in areas:
                chart, used = Planner(Axis(areas[number], facts[number], own, fonts, factor)).plan()
            else:
                chart, used = round_(*pie(facts[number], own))
        except (Unlike, ValueError, LookupError, ArithmeticError, TypeError):
            continue
        marks = {(op.owner, op.figure) for op in used}
        # The legend is a table of its own.
        if len(marks) != 1 or any(op.cell for item in chart.series for op in item.used):
            continue
        chart.owner, chart.figure = marks.pop()
        gone.update(map(id, used))
        if last is None or not last.join(chart):
            charts[min(item.order for item in chart.series)] = chart
            last = chart if chart.axis else None
    result = []
    for order, op in enumerate(ops):
        if order in charts:
            result += [charts[order], *charts[order].cover]
        if id(op) not in gone and not isinstance(op, Area):
            result.append(op)
    return result


def round_(circle, start, names, item):
    """The slices of a pie. Its labels stay texts, which may stand anywhere."""
    chart = Chart(kind="pie", series=[item], names=names, rows=list(range(len(names))), plot=circle, turn=start)
    chart.box = tuple(v + (SHIFT if i > 1 else -SHIFT) for i, v in enumerate(circle))
    item.name = "系列1"
    chart.sheet = Sheet(chart)
    return chart, item.used


class Planner:
    """Decides, part by part, what the chart paints."""

    def __init__(self, axis):
        self.axis = axis
        self.scales = axis.scales
        self.series = axis.found = axis.series()
        self.used = [op for item in self.series for op in item.used]
        self.chart = Chart(axis=axis)

    def plan(self):
        chart = self.chart
        kinds = [item.kind for item in sorted(self.series, key=lambda s: s.order)]
        rank = {"area": 0, "bar": 1, "line": 2}
        if any(rank[a] > rank[b] for a, b in zip(kinds, kinds[1:])):
            raise Unlike("order of the series")
        bars = [item for item in self.series if item.kind == "bar"]
        solid = [item for item in self.series if item.kind != "line"]
        if len({item.along for item in bars}) > 1 or (bars and not bars[0].along and len(bars) < len(self.series)):
            raise Unlike("directions")
        chart.along = bars[0].along if bars else 1
        scale = self.scales[1 - chart.along]
        chart.sides = Side(), Side()
        chart.kind = "category" if solid or scale.names else "either"
        try:
            self.categories(bars, solid)
            self.gaps()
        except Unlike:
            if chart.kind != "either":
                raise
            chart.kind = "scatter"
        if chart.kind == "either":
            ticks = {round(self.position(v), 2) for v in chart.rows}
            own = self.ticks(1 - chart.along)
            counted = self.fits and own and not scale.base and {round(p, 2) for p in own} <= ticks
            chart.kind = "category" if counted else "scatter"
        if chart.kind == "scatter":
            chart.names, chart.rows, chart.plot, self.fits = [], [], self.axis.rect, True
            chart.blanks = "gap"
        chart.series = sorted(self.series, key=lambda s: s.number)
        if chart.kind == "category" and any(set(item.errors) - {chart.along} for item in self.series):
            raise Unlike("error bars across")
        self.base = self.foot(solid)
        if bars:
            self.slots(bars)
        self.stack(solid)
        self.outline()
        self.numbers()
        self.grids()
        self.words()
        self.captions()
        self.space()
        for item in chart.series:
            item.name = item.name or f"系列{chart.series.index(item) + 1}"
        chart.sheet = Sheet(chart)
        return chart, self.used

    # ---- categories ----------------------------------------------------
    def position(self, inner):
        return self.scales[1 - self.chart.along].place(inner)

    def categories(self, bars, solid):
        """Evenly spaced places, and the plot area that a chart needs for them."""
        chart = self.chart
        c = 1 - chart.along
        scale = self.scales[c]
        found = sorted({round(p[c], 4) for item in self.series for p in item.totals if p})
        if scale.names:
            found = [scale.inner(i) for i in range(len(scale.names)) if scale.sees(scale.at(i))]
            used = {round(p[c], 4) for item in self.series for p in item.totals if p}
            if not used <= {round(v, 4) for v in found}:
                raise Unlike("hidden categories")
        if not found:
            raise Unlike("no categories")
        gaps = [b - a for a, b in zip(found, found[1:])]
        if gaps:
            step = min(gaps)
            count = round((found[-1] - found[0]) / step) + 1
            rows = [found[0] + i * step for i in range(count)]
            if count > 3 * len(found) or any(min(abs(v - r) for r in rows) > 0.01 * step for v in found):
                raise Unlike("spacing")
        else:
            rows, step = found, 2 * min(found[0] - scale.low, scale.high - found[0])
            if step <= 0:
                raise Unlike("one category at the edge")
        names = rows
        if bars and (self.axis.stacked is not None or (len(bars) > 1 and all(abs(s.offset) <= NEAR for s in bars))):
            # Rows without data keep narrow bars narrow.
            wide = abs(scale.place(step) - scale.place(0)) / bars[0].width
            split = max(1, math.ceil(wide / (1 + WIDEST + SPARE)))
            step /= split
            rows = [rows[0] + i * step for i in range((len(rows) - 1) * split + 1)]
        chart.rows = rows
        wide = scale.place(rows[0] - step / 2), scale.place(rows[-1] + step / 2)
        tight = scale.place(rows[0]), scale.place(rows[-1])
        ends = scale.start, scale.end
        match = lambda span: all(abs(a - b) <= SHIFT for a, b in zip(span, ends))
        self.step = abs(scale.place(rows[0] + step) - scale.place(rows[0]))
        loose = any(item.kind == "area" for item in solid) and len(rows) > 1
        chart.between = bool(bars) or len(rows) == 1 or not (match(tight) or (loose and not match(wide)))
        span = wide if chart.between else tight
        self.fits = match(span)
        if self.fits:
            span = ends
        l, t, r, b = self.axis.rect
        low, high = sorted(span)
        chart.plot = (l, low, r, high) if c else (low, t, high, b)
        ticks = {round(v, 3): i for i, v in scale.major}
        chart.names = []
        for v in rows:
            index = next((i for k, i in ticks.items() if abs(k - v) < 0.01 * step), None)
            words = self.axis.texts(f"text-{scale.name}-{index}") if index is not None else None
            label = self.axis.label(words) if words else None
            value = scale.value(v)
            known = scale.names[round(value)] if scale.names else f"{value:.10g}"
            between = min(abs(v - k) for k in names) > 0.01 * step
            chart.names.append(label.text if label else "" if between else known)

    def gaps(self):
        """Lines run from category to category, and what they do where one has no value."""
        chart, holes, breaks = self.chart, False, False
        for item in self.series:
            rows = [self.row(p[1 - chart.along]) if p else None for p in item.totals]
            real = [r for r in rows if r is not None]
            if item.kind == "bar":
                continue
            if real != sorted(set(real)):
                raise Unlike("order of the points")
            missing = len(real) < real[-1] - real[0] + 1
            if missing and (item.kind == "area" or chart.kind == "either"):
                raise Unlike("missing values")
            breaks |= None in rows[rows.index(real[0]) : len(rows) - rows[::-1].index(real[-1])]
            holes |= missing and None not in rows
        if holes and breaks:
            raise Unlike("gaps")
        chart.blanks = "span" if holes else "gap"

    def row(self, inner):
        return min(range(len(self.chart.rows)), key=lambda i: abs(self.chart.rows[i] - inner))

    def foot(self, solid):
        """Bars and areas grow from where the category axis crosses."""
        scale = self.scales[self.chart.along]
        places = [scale.at(item.base) for item in solid if item.base is not None]
        if self.axis.stacked is not None:
            places = [scale.clip(scale.place(0 if scale.base else scale.inner(0)))] if solid else []
        if places and max(places) - min(places) > NEAR:
            raise Unlike("bases")
        return places[0] if places else None

    def slots(self, bars):
        """Gap and overlap, from the width of the bars and their distance."""
        chart = self.chart
        width = sum(item.width for item in bars) / len(bars)
        shifts = [item.offset for item in bars]
        if any(abs(item.width - width) > NEAR for item in bars) or width <= 0:
            raise Unlike("widths")
        if self.axis.stacked is not None:
            room = self.step / width - 1
            if any(abs(s) > NEAR for s in shifts) or not -0.02 <= room <= WIDEST + SPARE:
                raise Unlike("stacked bars")
            chart.gap, chart.overlap = self.percent(room), 100
            return
        steps = sorted(b - a for a, b in zip(sorted(shifts), sorted(shifts)[1:]))
        count = len(bars)
        if max(shifts) - min(shifts) <= NEAR:
            # Series that take turns, all in the middle or all beside it.
            middle = sum(shifts) / count
            if abs(middle) <= NEAR:
                chart.overlap = 100
                room = self.step / width - 1
                if room <= WIDEST + SPARE or count > 1:
                    if not -0.02 <= room <= WIDEST + SPARE:
                        raise Unlike("narrow bars")
                    chart.gap = self.percent(room)
                    return
                step = 2 * width
            elif count > 1:
                raise Unlike("shifted bars")
            else:
                step = 2 * abs(middle)
        else:
            step = steps[0]
            if step <= NEAR or steps[-1] - step > NEAR:
                raise Unlike("uneven bars")
        chart.series = sorted(chart.series, key=lambda s: (s.kind != "bar", s.offset))
        # Slots without bars on both sides, until the cluster is centered and wide enough.
        first = min(shifts) / step
        for total in range(count, count + 9):
            before = first + (total - 1) / 2
            if abs(before - round(before)) * step > NEAR or not 0 <= round(before) <= total - count:
                continue
            overlap = 1 - step / width
            room = self.step / width - (total - (total - 1) * overlap)
            if -1.005 <= overlap <= 1 and -0.02 <= room <= WIDEST + SPARE:
                chart.overlap = max(-100, min(100, round(100 * overlap)))
                chart.gap = self.percent(room)
                chart.flanks = round(before), total - count - round(before)
                return
        raise Unlike("narrow bars")

    @staticmethod
    def percent(room):
        return max(0, min(100 * WIDEST, round(100 * room)))

    def stack(self, solid):
        """The values of a stack must add up to what TeX painted."""
        if self.axis.stacked is None:
            return
        d = self.chart.along
        if self.axis.stacked != d or len({item.kind for item in self.series}) > 1 or self.scales[d].base:
            raise Unlike("stack")
        scale, sums = self.scales[d], {}
        kind = solid[0].kind if solid else None
        if kind is None:
            raise Unlike("stacked lines")
        for a, b in zip(self.chart.series, self.chart.series[1:]):
            # pgfplots may paint the first one last. PowerPoint always goes up the stack.
            colors = [item.stroke and item.stroke.color for item in (a, b)]
            if a.order > b.order and b.stroke and b.stroke.width > 1 and colors[0] != colors[1]:
                raise Unlike("order of the outlines")
        for item in self.chart.series:
            under = []
            for i, point in enumerate(item.points):
                if point is None:
                    raise Unlike("stack")
                row, value = self.row(item.totals[i][1 - d]), point[d]
                sign = value < 0 and kind == "bar"
                low = sums.get((row, sign), 0)
                sums[row, sign] = low + value
                under.append((self.position(self.chart.rows[row]), scale.clip(scale.at(low))))
                if not abs(scale.at(low + value) - scale.place(item.totals[i][d])) <= NEAR:
                    raise Unlike("stack")
                if kind == "bar" and abs(scale.clip(scale.at(low)) - item.bars[i][0]) > 2 * NEAR:
                    raise Unlike("stack")
            if kind == "area" and any(min(math.dist(p, u) for u in under) > 1 for p in item.edge):
                raise Unlike("stack")

    # ---- lines and numbers of the axes ---------------------------------
    def straight(self, op, d):
        """Page coordinates of lines that cross the whole plot area, or None."""
        if op.fill is not None or op.stroke is None:
            return None
        scale, slack = self.scales[d], NEAR + op.stroke.width
        places = []
        for points, closed, curved in pieces(op):
            if closed or curved or len(points) != 2 or abs(points[0][1 - d] - points[1][1 - d]) > 0.05:
                return None
            ends = sorted(p[d] for p in points)
            if any(abs(a - b) > slack for a, b in zip(ends, sorted((scale.start, scale.end)))):
                return None
            places.append(points[0][1 - d])
        return places

    def outline(self):
        """The lines of the axes, the frame and the background of the plot area."""
        chart, axis = self.chart, self.axis
        edges = self.scales[1 - chart.along]
        for d, side in enumerate(chart.sides):
            other = self.scales[1 - d]
            ops = axis.drawings("line-" + self.scales[d].name)
            places = [p for op in ops for p in self.straight(op, d) or (None,)]
            side.cross = self.base if d != chart.along and self.base is not None else other.start
            free = self.base is None or d == chart.along or chart.kind == "scatter"
            if len(ops) != 1 or len(places) != 1 or places[0] is None or not self.fits:
                continue
            if chart.kind == "category" and d == chart.along:
                side.end = abs(places[0] - edges.end) <= NEAR
                if not side.end and abs(places[0] - edges.start) > NEAR:
                    continue
            elif not free and abs(places[0] - side.cross) > NEAR:
                continue
            side.line, side.cross = ops[0].stroke, places[0]
            self.used += ops
        near = lambda a, b: all(abs(x - y) < NEAR for x, y in zip(a, b))
        frame = axis.drawings("line-box")
        if self.fits and len(frame) == 1 and frame[0].stroke and frame[0].fill is None:
            if near(frame[0].path.bounds, axis.rect) and [len(k[0]) for k in pieces(frame[0])] == [4]:
                chart.border = frame[0].stroke
                self.used += frame
        back = axis.drawings("back")
        if self.fits and len(back) == 1 and isinstance(back[0].fill, tuple) and near(back[0].path.bounds, axis.rect):
            if len(pieces(back[0])[0][0]) == 4 and not back[0].stroke:
                chart.back = back[0].fill
                self.used += back

    def ticks(self, d):
        """Page coordinates of the visible major ticks."""
        scale = self.scales[d]
        return [scale.place(v) for _, v in scale.major if scale.sees(scale.place(v), 0.1)]

    def regular(self, d):
        """The major unit if PowerPoint would put its ticks in the same places."""
        scale = self.scales[d]
        slack = 1e-3 * (scale.high - scale.low)
        places = [v for _, v in scale.major if scale.low - slack <= v <= scale.high + slack]
        if len(places) < 2:
            return None
        step = (places[-1] - places[0]) / (len(places) - 1)
        near = NEAR * (scale.high - scale.low) / abs(scale.end - scale.start)
        if step <= 0 or abs(places[0] - scale.low) > near or places[-1] + step < scale.high + near:
            return None
        if any(abs(places[0] + i * step - v) > near for i, v in enumerate(places)):
            return None
        if not scale.base:
            return tidy(step / 10.0**scale.power, 6)
        unit = scale.base**step
        return round(unit) if abs(unit - round(unit)) < 0.01 * unit and unit > 1.5 else None

    def numbers(self):
        """Tick labels and tick marks."""
        chart, axis = self.chart, self.axis
        for d, side in enumerate(chart.sides):
            scale, valued = self.scales[d], chart.kind == "scatter" or d == chart.along
            labels = []
            for index, inner in scale.major:
                if ops := axis.texts(f"text-{scale.name}-{index}"):
                    labels.append((inner, axis.label(ops), ops))
            side.unit = self.regular(d) if valued else None
            self.dashes(d, side, valued)
            if not labels or any(k is None or k.look is None or k.angle for _, k, _ in labels):
                continue
            drawn = any(axis.drawings(p) for p in axis.parts if p.startswith(f"text-{scale.name}-"))
            if drawn or len({k.look.key for _, k, _ in labels}) != 1:
                continue
            place = self.beside(d, side, labels, valued)
            if place is None:
                continue
            wide = max(k.box[2] - k.box[0] for _, k, _ in labels) if d == 0 else 0
            if valued:
                slack = 0 if scale.base else 3e-4 * (scale.value(scale.high) - scale.value(scale.low))
                found = pattern([scale.value(v) for v, *_ in labels], [k.text for _, k, _ in labels], slack)
                ticks = self.ticks(d)
                if side.unit is None or not self.fits or found is None or len(labels) != len(ticks):
                    continue
                if wide > 0.98 * abs(ticks[1] - ticks[0]):
                    continue
                side.format = found
                labels[0][1].look.count()
            else:
                rows = [self.row(v) for v, *_ in labels]
                skip = rows[1] - rows[0] if len(rows) > 1 else 1
                away = (self.position(chart.rows[r]) - self.position(v) for r, (v, *_) in zip(rows, labels))
                exact = all(abs(a) < NEAR for a in away)
                if not exact or skip < 1 or rows != list(range(0, len(chart.rows), skip)):
                    continue
                if wide > 0.98 * self.step * skip:
                    continue
                side.skip = skip
            side.look, side.place = labels[0][1].look, place
            self.used += [op for *_, ops in labels for op in ops]

    def outward(self, d, place):
        """The direction on the page in which an axis at this place has its numbers."""
        other = self.scales[1 - d]
        if min(abs(place - other.start), abs(place - other.end)) > NEAR:
            place = other.start
        return 1 if place > (other.start + other.end) / 2 else -1

    def beside(self, d, side, labels, valued):
        """On which side of the plot the numbers stand."""
        scale, other = self.scales[d], self.scales[1 - d]
        size = labels[0][1].look.size
        if any(abs(label.center[d] - scale.place(inner)) > 0.35 * size + 1 for inner, label, _ in labels):
            return None
        low, high = min(k.box[1 - d] for _, k, _ in labels), max(k.box[3 - d] for _, k, _ in labels)
        found = []
        for name, edge in (("nextTo", side.cross), ("low", other.start), ("high", other.end)):
            space = low - edge if self.outward(d, edge) > 0 else edge - high
            if -1.5 <= space <= 1.6 * size:
                found.append((round(space, 1), name))
        if not found:
            return None
        space, place = min(found, key=lambda k: k[0])
        edge = {"nextTo": side.cross, "low": other.start, "high": other.end}[place]
        out = self.outward(d, edge)
        if d:
            near, far = BESIDE, (high - low) / size
        else:
            up, down, extra = reach(labels[0][1].look)
            near, far = BELOW, (up + down) / 2
            if extra:
                near = 0.175 + (up + down) / 2 + extra * any(k.look.asian for _, k, _ in labels)
            space = abs(labels[0][1].lines[0].v - edge - (up - down) / 2 * size)
        if not valued:
            side.apart = max(0, min(1000, round(100 * (space / size - near) / OFFSET)))
        side.span = edge, edge + out * (near + OFFSET * side.apart / 100 + far) * size
        return place

    def dashes(self, d, side, valued):
        """Tick marks. Those on both sides of the plot stay lines."""
        axis, scale = self.axis, self.scales[d]
        ops = axis.drawings("tick-" + scale.name)
        strokes = [(op, [points for points, *_ in pieces(op)]) for op in ops if op.stroke and op.fill is None]
        flat = [op for op, parts in strokes if all(len(p) < 2 or math.dist(p[0], p[-1]) < 0.01 for p in parts)]
        self.used += flat
        rest = [(op, parts) for op, parts in strokes if not any(op is f for f in flat)]
        if len(rest) != 1 or side.line is None or not valued or side.unit is None or not self.fits:
            return
        op, parts = rest[0]
        places, inside, outside = [], set(), set()
        for points in parts:
            if len(points) != 2 or abs(points[0][d] - points[1][d]) > 0.05:
                return
            places.append(points[0][d])
            for p in points:
                way = (side.cross - p[1 - d]) * self.outward(d, side.cross)
                if abs(way) > 8:
                    return
                (inside if way > 0.3 else outside if way < -0.3 else set()).add(round(abs(way), 1))
        ticks = self.ticks(d)
        if len(places) != len(ticks) or any(min(abs(p - k) for k in places) > NEAR for p in ticks):
            return
        side.ticks = "cross" if inside and outside else "in" if inside else "out"
        self.used.append(op)

    def grids(self):
        chart = self.chart
        for d, side in enumerate(chart.sides):
            scale = self.scales[d]
            valued = chart.kind == "scatter" or d == chart.along
            if not self.fits:
                continue
            for op in self.axis.drawings("grid-" + scale.name):
                places = self.straight(op, 1 - d)
                if not places:
                    continue
                if valued and side.unit is not None:
                    major = self.ticks(d)
                elif not valued and not chart.between:
                    major = [self.position(v) for v in chart.rows]
                else:
                    continue
                if self.covers(major, places, d, op):
                    side.grid = op.stroke
                    self.used.append(op)
                    continue
                count = self.fraction(scale, major, places) if valued and not scale.base else 0
                if count:
                    side.minor, side.fine = tidy(side.unit / count, 6), op.stroke
                    self.used.append(op)
        if chart.border and any(side.grid or side.fine for side in chart.sides):
            # PowerPoint paints the outermost grid lines over the border.
            chart.border, chart.cover = None, self.axis.drawings("line-box")

    def covers(self, wanted, places, d, op):
        """Whether the chart's lines are those of TeX. A line under the frame does not show."""
        if any(min(abs(p - w) for w in wanted) > NEAR for p in places):
            return False
        scale = self.scales[d]
        for w in wanted:
            if min(abs(p - w) for p in places) > NEAR:
                cross = self.chart.sides[1 - d]
                hidden = self.chart.border or (cross.line if abs(cross.cross - w) < NEAR else None)
                if min(abs(w - scale.start), abs(w - scale.end)) > NEAR:
                    return False
                if not hidden or hidden.width < 0.9 * op.stroke.width:
                    return False
        return True

    def fraction(self, scale, major, places):
        """Into how many parts the lines between the ticks divide them."""
        step = abs(major[1] - major[0])
        everything = sorted(places + major)
        small = min((b - a for a, b in zip(everything, everything[1:]) if b - a > NEAR), default=0)
        if not small:
            return 0
        count = round(step / small)
        low, high = sorted((scale.start, scale.end))
        wanted = [low + i * step / count for i in range(round((high - low) * count / step) + 1)]
        if count < 2 or any(min(abs(w - k) for k in everything) > NEAR for w in wanted if low + NEAR < w < high - NEAR):
            return 0
        return count

    # ---- words ---------------------------------------------------------
    def words(self):
        """Titles, and the numbers near the points."""
        chart, axis = self.chart, self.axis
        for part, owner in (("title", chart), *(("label-" + s.name, side) for s, side in zip(self.scales, chart.sides))):
            ops = axis.texts(part)
            label = axis.label(ops) if ops and not axis.drawings(part) else None
            if label and len(label.lines) == 1 and round(label.angle) % 90 == 0 and not any(g.hole for g in label.lines[0].glyphs):
                owner.title = label
                self.used += ops
        for item in chart.series:
            item.near = self.near(item)

    def near(self, item):
        """Position and format of the numbers, or None if they stay as texts."""
        labels = item.labels
        d = self.chart.along
        shown = [i for i, p in enumerate(item.points) if p]
        if not labels or any(k is None or k.look is None or k.angle or len(k.lines) != 1 for k in labels.values()):
            return None
        if sorted(labels) != shown or len({k.look.key for k in labels.values()}) != 1 or item.kind == "area":
            return None
        places = Counter()
        for i, label in labels.items():
            x, y = (s.place(v) for s, v in zip(self.scales, item.totals[i]))
            size, middle = label.look.size, label.center
            if item.kind == "bar":
                near, far, low, high = item.bars[i]
                if abs(middle[1 - d] - (low + high) / 2) > 0.2 * size + 1:
                    return None
                way = 1 if (self.scales[d].end > self.scales[d].start) == (item.points[i][d] >= 0) else -1
                edge = (label.box[d] if way > 0 else label.box[d + 2]) - far
                if abs(middle[d] - (near + far) / 2) < 0.2 * size:
                    places["ctr"] += 1
                elif -0.3 * size < way * edge < size:
                    places["outEnd"] += 1
                else:
                    return None
                continue
            dx, dy = middle[0] - x, middle[1] - y
            half = (label.box[2] - label.box[0]) / 2
            if abs(dx) < 0.2 * size + 0.5 and size * 0.3 < abs(dy) < 1.7 * size:
                places["t" if dy < 0 else "b"] += 1
            elif abs(dy) < 0.25 * size and half < abs(dx) < half + 1.5 * size:
                places["r" if dx > 0 else "l"] += 1
            else:
                return None
        found = pattern([item.points[i][d] for i in shown], [labels[i].text for i in shown])
        if len(places) != 1 or found is None or (self.axis.stacked is not None and "outEnd" in places):
            return None
        look = labels[shown[0]].look
        look.count()
        self.used += [op for k in labels.values() for op in k.ops]
        return next(iter(places)), found, look

    def captions(self):
        """The legend, which also names the series."""
        axis = self.axis
        keys = sorted((k for k in axis.parts if k.startswith("key-")), key=lambda k: int(k[4:]))
        words, run, last = [], [], None
        for order, op in axis.parts.get("legend", ()):
            if isinstance(op, Text):
                here = sum(axis.parts[k][0][0] < order for k in keys if axis.parts[k])
                if here != last and run:
                    words.append(run)
                    run = []
                last = here
                run.append(op)
        words += [run] if run else []
        labels = [axis.label(ops) for ops in words]
        order = sorted(self.series, key=lambda s: s.number)
        if keys and len(labels) == len(keys) and None not in labels:
            pairs = list(zip(keys, labels, order))
            if all(self.same(axis.drawings(k), item) for k, _, item in pairs):
                for _, label, item in pairs:
                    item.name = label.text
                self.legend(keys, labels, pairs)
        elif not keys:
            for item in order:
                # A name written at the end of a curve
                ops = axis.texts(f"default-{item.number}")
                label = axis.label(ops) if ops else None
                item.name = label.text if label and len(label.lines) == 1 else ""

    @staticmethod
    def same(ops, item):
        """Whether an entry of the legend shows this series."""
        marks = list(item.marks.values())
        for own, shown in (
            ((item.fill, *(m.fill for m in marks)), [op.fill for op in ops]),
            ((item.stroke, *(m.stroke for m in marks)), [op.stroke for op in ops]),
        ):
            colors = [{v[0] if isinstance(v, tuple) else getattr(v, "color", v) for v in part if v} for part in (own, shown)]
            if colors[0]:
                return bool(colors[1]) and colors[1] <= colors[0]
        return False

    def legend(self, keys, labels, pairs):
        axis = self.axis
        frame = axis.drawings("legend")
        if len(self.series) != len(pairs) or len(frame) > 1 or any(self.chart.flanks):
            return
        if any(k.look is None or len(k.lines) != 1 for k in labels) or len({k.look.key for k in labels}) != 1:
            return
        ops = [op for key in keys for op in axis.drawings(key)]
        box, fill, stroke = enclose([op.path.bounds for op in ops] + [k.box for k in labels]), None, None
        look = labels[0].look
        if frame:
            if not rectangles(frame[0]) or not isinstance(frame[0].fill, (tuple, type(None))):
                return
            box, fill, stroke = frame[0].path.bounds, frame[0].fill, frame[0].stroke
        # PowerPoint leaves out the entries for which it finds no room.
        rows = len({round(k.center[1] / look.size) for k in labels})
        if rows not in (1, len(labels)):
            return
        metrics = [op.span["ascender"] - op.span["descender"] for k in labels for op in k.ops]
        key = 2.6 if any(item.kind == "line" for item in self.series) else 1.6
        widths = [k.box[2] - k.box[0] + key * look.size for k in labels]
        need = max(widths) if rows > 1 else sum(widths), (rows * max(metrics) + 0.3) * look.size
        grow = [max(0, n - (box[i + 2] - box[i])) for i, n in enumerate(need)]
        if frame and max(grow) > (0.5 if stroke else 1.2) * look.size:
            return
        dx, dy = (v / 2 for v in grow)
        self.chart.legend = (box[0] - dx, box[1] - dy, box[2] + dx, box[3] + dy), look, fill, stroke, rows > 1
        self.used += frame + ops + [op for k in labels for op in k.ops]

    def clear(self, side, d):
        """Numbers stand farther from the axis than in TeX. A title gives way to them."""
        (edge, end), label = side.span, side.title
        line, out = label.lines[0], 1 if end > edge else -1
        spots = [back(label.angle, False, u, line.v + k * line.size) for u in line.box[::2] for k in (-0.8, 0.12)]
        near, along = min(out * p[1 - d] for p in spots), [p[d] for p in spots]
        half = sum(reach(side.look)[:2]) / 2 * side.look.size
        if max(along) < self.chart.plot[d] - half or min(along) > self.chart.plot[2 + d] + half:
            return  # beside the end of the axis
        lack = out * end - near + 0.2 * side.look.size
        if near > out * edge and lack > 0:
            label.shift = (out * lack, 0) if d else (0, out * lack)

    def space(self):
        """The chart covers all it paints, with some room for other text settings."""
        chart = self.chart
        gone = {id(op) for op in self.used}
        boxes = [chart.plot, self.axis.rect, *([chart.legend[0]] if chart.legend else [])]
        boxes += [op.box for part in self.axis.parts.values() for _, op in part if id(op) in gone]
        # PowerPoint moves a title that would leave the chart, and shrinks the plot for the sake of the numbers.
        for d, side in enumerate(chart.sides):
            if not side.look or not side.span:
                continue
            edge, end = side.span
            spot = [*chart.plot]
            spot[1 - d], spot[3 - d] = sorted((edge, end))
            if d:
                # It also leaves room for a number at the end of the axis where there is none.
                half = sum(reach(side.look)[:2]) / 2 * side.look.size
                spot[1], spot[3] = spot[1] - half, spot[3] + half
            boxes.append(tuple(spot))
            if side.title:
                self.clear(side, d)
        titles = [chart.title, *(side.title for side in chart.sides)]
        boxes += [title_room(label, self.axis.factor) for label in titles if label]
        l, t, r, b = enclose(boxes)
        chart.box = l - 4, t - 3, r + 4, b + 4


def reach(look):
    """How far the lines of a text setting reach above and below the baseline, in em."""
    face = look.latin or look.asian
    return rise(face.file, face.index)


def title_room(label, factor):
    """The place that PowerPoint gives to a title."""
    line, (side, top), (high, low, _), (dx, dy) = label.lines[0], PADDING, reach(label.look), label.shift
    spots = [
        back(label.angle, False, u, v)
        for u in (line.box[0] - side / factor, line.box[2] + side / factor)
        for v in (line.v - high * line.size - top / factor, line.v + low * line.size)
    ]
    xs, ys = zip(*spots)
    return min(xs) + dx, min(ys) + dy, max(xs) + dx, max(ys) + dy


def enclose(boxes):
    return tuple(f(k[i] for k in boxes) for i, f in enumerate((min, min, max, max)))


def pattern(values, texts, near=None):
    """The number format with which PowerPoint writes the same texts for the values.

    With a tolerance, the texts are more exact than the values.
    """
    parts = [FIGURES.fullmatch(t.strip()) for t in texts]
    if not all(parts) or len({(k[1], k[4]) for k in parts}) != 1:
        return None
    before, after = parts[0][1], parts[0][4]
    digits = {len(k[3].partition(".")[2]) for k in parts}
    minus = next((k[2] for k in parts if k[2]), "-")
    shapes = ["0." + "0" * max(digits) if max(digits) else "0"] if len(digits) == 1 else ["General"]
    if any("," in k[3] for k in parts):
        shapes = [s.replace("0", "#,##0", 1) for s in shapes if s != "General"]
    written = [(-1 if k[2] else 1) * float(k[3].replace(",", "")) for k in parts]
    for factor in (1, 100) if after.startswith("%") else (1,):
        goal = [v * factor for v in values]
        if near is not None:
            if any(abs(a - b) > near * factor + 0.01 * abs(b) * (not near) for a, b in zip(written, goal)):
                continue
            goal = written
        for shape in shapes:
            if all(shown(shape, v) == (k[2] and "-") + k[3] for v, k in zip(goal, parts)):
                tail = after
                if factor == 100:
                    shape, tail = shape + "%", after[1:]
                code = quoted(before) + shape + quoted(tail)
                if minus == "−" or before:
                    code += ";" + quoted(minus + before) + shape + quoted(tail)
                return code
    return None


def shown(shape, value):
    if shape == "General":
        return f"{tidy(value):.10g}"
    places = len(shape.partition(".")[2])
    text = f"{abs(value):{',' if ',' in shape else ''}.{places}f}"
    return ("-" if value < 0 and text.strip("0.,") else "") + text


def quoted(text):
    return '"' + text.replace('"', "") + '"' if text else ""


# ---- the file --------------------------------------------------------------
def c(parent, tag, val=None, **attrs):
    node = ET.SubElement(parent, f"{{{C}}}{tag}")
    if val is not None:
        node.set("val", str(val))
    for key, value in attrs.items():
        node.set(key, str(value))
    return node


def write(chart, slide, writer, ident, name):
    """The p:graphicFrame, with the chart and its workbook as parts of the file."""
    from pptx.opc.constants import CONTENT_TYPE as CT
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.parts.chart import ChartPart

    data = ET.tostring(Book(chart, writer).build(), encoding="UTF-8", xml_declaration=True, standalone=True)
    package = slide.part.package
    part = ChartPart.load(package.next_partname(ChartPart.partname_template), CT.DML_CHART, package, data)
    part.chart_workbook.update_from_xlsx_blob(chart.sheet.blob())
    l, t, r, b = chart.box
    frame = ET.Element(q("graphicFrame"))
    nv = add(frame, "nvGraphicFramePr")
    add(nv, "cNvPr", id=ident, name=name)
    add(add(nv, "cNvGraphicFramePr"), "a:graphicFrameLocks")
    add(nv, "nvPr")
    xf = add(frame, "xfrm")
    add(xf, "a:off", x=writer.emu(l) + writer.origin[0], y=writer.emu(t) + writer.origin[1])
    add(xf, "a:ext", cx=writer.emu(r - l), cy=writer.emu(b - t))
    node = add(add(frame, "a:graphic"), "a:graphicData", uri=C)
    ET.SubElement(node, f"{{{C}}}chart", {q("r:id"): slide.part.relate_to(part, RT.CHART)}, nsmap={"c": C, "r": NS["r"]})
    return frame


class Sheet:
    """The table behind the chart: categories or x in the first column."""

    def __init__(self, chart):
        self.chart = chart
        self.columns = []  # (header, values)
        self.where = {}  # columns of a series, and of its error bars
        if chart.kind == "scatter":
            shared = {tuple(p and p[0] for p in item.points) for item in chart.series}
            for item in chart.series:
                if len(shared) > 1 or not self.columns:
                    self.columns.append(("X", [p and p[0] for p in item.points]))
                    x = len(self.columns) - 1
                self.columns.append((item.name, [p and p[1] for p in item.points]))
                self.where[id(item)] = x, len(self.columns) - 1
        else:
            self.columns.append(("", chart.names))
            self.columns += self.spares(chart.flanks[0])
            bars = [item for item in chart.series if item.kind == "bar"]
            for item in chart.series:
                self.columns.append((item.name, self.spread(item, [p and p[chart.along] for p in item.points])))
                self.where[id(item)] = 0, len(self.columns) - 1
                if bars and item is bars[-1]:
                    self.columns += self.spares(chart.flanks[1])
        for item in chart.series:
            for d, sizes in item.errors.items():
                pairs = [sizes.get(i, (0, 0)) if p else (None, None) for i, p in enumerate(item.points)]
                sides = [self.spread(item, list(k)) for k in zip(*pairs)]
                first = len(self.columns)
                if sides[0] == sides[1]:
                    self.columns.append((f"{item.name} ±", sides[0]))
                    self.where[id(item), d] = first, first
                else:
                    self.columns += [(f"{item.name} −", sides[0]), (f"{item.name} +", sides[1])]
                    self.where[id(item), d] = first, first + 1

    def join(self, other):
        """Append the columns of another table with the same categories."""
        skip = int(self.chart.kind != "scatter")
        shift = len(self.columns) - skip
        self.columns += other.columns[skip:]
        for key, places in other.where.items():
            self.where[key] = tuple(k + shift if k or not skip else 0 for k in places)

    def spread(self, item, values):
        """Values of the points in the rows of their categories."""
        chart = self.chart
        if chart.kind == "scatter":
            return values
        result = [None] * len(chart.rows)
        for i, value in enumerate(values):
            if value is not None:
                row = chart.row(item, i)
                if result[row] is not None:
                    raise Unlike("two values in one category")
                result[row] = value
        return result

    @staticmethod
    def spares(count):
        return [("間隔", []) for _ in range(count)]

    def rows(self):
        """All series have the length of the longest one. LibreOffice insists on it."""
        return max(len(values) for _, values in self.columns)

    @staticmethod
    def letter(column):
        text = ""
        column += 1
        while column:
            column, rest = divmod(column - 1, 26)
            text = chr(65 + rest) + text
        return text

    def head(self, column):
        return f"Sheet1!${self.letter(column)}$1"

    def range(self, column):
        return f"Sheet1!${self.letter(column)}$2:${self.letter(column)}${self.rows() + 1}"

    def blob(self):
        from xlsxwriter import Workbook

        data = io.BytesIO()
        book = Workbook(data, {"in_memory": True})
        page = book.add_worksheet("Sheet1")
        for i, (name, values) in enumerate(self.columns):
            page.write_string(0, i, name)
            for k, value in enumerate(values):
                if isinstance(value, str):
                    page.write_string(k + 1, i, value)
                elif value is not None:
                    page.write_number(k + 1, i, value)
        book.close()
        return data.getvalue()


class Book:
    """The chart part."""

    def __init__(self, chart, writer):
        self.chart, self.sheet, self.writer = chart, chart.sheet, writer
        self.k = writer.factor * 12700
        self.first, self.box = chart, chart.box

    # ---- looks ---------------------------------------------------------
    def shape(self, owner, fill=None, pen=None, tag="spPr"):
        """Colours of a part. What TeX does not paint is switched off."""
        props = c(owner, tag)
        paint = Style()
        if fill:
            paint.fill, paint.fill_alpha = fill[0], min(1, max(0, fill[1]))
        if pen:
            paint.stroke, paint.stroke_alpha = pen.color, min(1, max(0, pen.alpha))
            paint.width = max(pen.width, 1.01 / self.k)
            paint.cap, paint.join, paint.miter = CAPS[pen.cap], JOINS[pen.join], min(1000, max(1, pen.miter))
            dash = pen.dash * (1 + len(pen.dash) % 2)
            paint.dash = tuple(max(v, 0.001 * pen.width) for v in dash)
        if fill or pen:
            write_style(props, paint, self.k)
        if not fill and props.find(q("a:noFill")) is None:
            props.insert(0, ET.Element(q("a:noFill")))
        if not pen and props.find(q("a:ln")) is None:
            add(add(props, "a:ln"), "a:noFill")
        return props

    def font(self, owner, look):
        node = add(
            owner, "a:defRPr", sz=self.writer.points(look.size, 100, 400000),
            b=int(look.bold), i=int(look.italic), u="none", strike="noStrike", kern=0, baseline=0,
        )  # fmt: skip
        color = add(add(node, "a:solidFill"), "a:srgbClr", val=look.color)
        if look.alpha < 0.9995:
            add(color, "a:alpha", val=round(look.alpha * 100000))
        latin = typeface(look.latin or look.asian)
        for script, face in (("latin", latin), ("ea", typeface(look.asian) if look.asian else latin), ("cs", latin)):
            add(node, "a:" + script, typeface=face)

    def text(self, owner, look, turn=None):
        node = c(owner, "txPr")
        add(node, "a:bodyPr", rot=0 if turn is None else turn, vert="horz")
        add(node, "a:lstStyle")
        para = add(node, "a:p")
        self.font(add(para, "a:pPr"), look)
        add(para, "a:endParaRPr", lang="en-US")

    def layout(self, owner, box, inner=False, size=True):
        l, t, r, b = self.box
        node = c(c(owner, "layout"), "manualLayout")
        if inner:
            c(node, "layoutTarget", "inner")
        c(node, "xMode", "edge")
        c(node, "yMode", "edge")
        c(node, "x", f"{(box[0] - l) / (r - l):.6f}")
        c(node, "y", f"{(box[1] - t) / (b - t):.6f}")
        if size:
            c(node, "w", f"{(box[2] - box[0]) / (r - l):.6f}")
            c(node, "h", f"{(box[3] - box[1]) / (b - t):.6f}")

    def title(self, owner, label):
        node = c(owner, "title")
        body = c(c(node, "tx"), "rich")
        add(body, "a:bodyPr", rot=round(label.angle * 60000), vert="horz", wrap="none", lIns=0, tIns=0, rIns=0, bIns=0)
        add(body, "a:lstStyle")
        para = add(body, "a:p")
        add(add(para, "a:pPr"), "a:defRPr", b=0)
        line = label.lines[0]
        for part, text, extra in runs(line, max(0.045 * line.size, 0.12)):
            run = add(para, "a:r")
            self.writer.properties("a:rPr", run, part[0], text, extra, link=False)
            add(run, "a:t").text = text
        self.layout(node, title_room(label, self.writer.factor), size=False)
        c(node, "overlay", 1)

    # ---- structure -----------------------------------------------------
    def build(self):
        chart = self.chart
        root = ET.Element(f"{{{C}}}chartSpace", nsmap={"c": C, "a": NS["a"], "r": NS["r"]})
        c(root, "date1904", 0)
        c(root, "roundedCorners", 0)
        body = c(root, "chart")
        if chart.title:
            self.title(body, chart.title)
        c(body, "autoTitleDeleted", 0 if chart.title else 1)
        area = c(body, "plotArea")
        self.layout(area, chart.plot, inner=True)
        scatter = chart.kind == "scatter"
        self.count = 0
        parts = [(part, (n * 1111 + 1, n * 1111 + 2)) for n, part in enumerate((chart, chart.second), 1) if part]
        if chart.kind == "pie":
            self.pie(area)
            parts = []
        for self.chart, self.axes in parts:
            for kind in ("area", "bar", "line"):
                if members := [s for s in self.chart.series if s.kind == kind]:
                    self.group(area, "scatter" if scatter else kind, members)
        for self.chart, self.axes in parts:
            for d in (1 - chart.along, chart.along):
                self.axis(area, d, scatter or d == chart.along)
        self.chart = chart
        self.shape(area, chart.back, chart.border)
        if chart.legend:
            self.legend(body)
        c(body, "plotVisOnly", 1)
        c(body, "dispBlanksAs", chart.blanks)
        self.shape(root)
        return root

    def group(self, area, kind, members):
        chart = self.chart
        node = c(area, kind + "Chart")
        if kind == "bar":
            c(node, "barDir", "col" if chart.along else "bar")
        if kind == "scatter":
            c(node, "scatterStyle", "lineMarker")
        else:
            stacked = chart.axis.stacked is not None
            c(node, "grouping", "stacked" if stacked else "clustered" if kind == "bar" else "standard")
        c(node, "varyColors", 0)
        spare = [i for i, (name, values) in enumerate(self.sheet.columns) if name and not values]
        for column in spare[: chart.flanks[0]] if kind == "bar" else ():
            self.spare(node, column)
        for item in members:
            self.series(node, kind, item)
        if kind == "bar":
            for column in spare[chart.flanks[0] :]:
                self.spare(node, column)
            c(node, "gapWidth", chart.gap)
            c(node, "overlap", chart.overlap)
        if kind == "line":
            c(node, "marker", 1)
        for ident in self.axes:
            c(node, "axId", ident)

    def pie(self, area):
        node = c(area, "pieChart")
        c(node, "varyColors", 1)
        item = self.chart.series[0]
        ser = c(node, "ser")
        c(ser, "idx", 0)
        c(ser, "order", 0)
        self.words(c(ser, "tx"), self.sheet.head(1), [item.name])
        for i, op in enumerate(item.used):
            dot = c(ser, "dPt")
            c(dot, "idx", i)
            c(dot, "bubble3D", 0)
            self.shape(dot, op.fill, op.stroke)
        self.words(c(ser, "cat"), self.sheet.range(0), self.chart.names)
        self.figures(c(ser, "val"), self.sheet.range(1), self.sheet.columns[1][1])
        c(node, "firstSliceAng", self.chart.turn)

    def spare(self, node, column):
        ser = c(node, "ser")
        c(ser, "idx", self.count)
        c(ser, "order", self.count)
        self.count += 1
        self.words(c(ser, "tx"), self.sheet.head(column), [self.sheet.columns[column][0]])
        self.shape(ser)
        c(ser, "invertIfNegative", 0)
        self.words(c(ser, "cat"), self.sheet.range(0), self.chart.names)
        self.figures(c(ser, "val"), self.sheet.range(column), [])

    def series(self, node, kind, item):
        ser = c(node, "ser")
        c(ser, "idx", self.count)
        c(ser, "order", self.count)
        self.count += 1
        x, y = self.sheet.where[id(item)]
        self.words(c(ser, "tx"), self.sheet.head(y), [item.name])
        line = kind in ("line", "scatter")
        self.shape(ser, None if line else item.fill, item.stroke if item.line else None)
        if line:
            usual = self.marker(ser, item)
        elif kind == "bar":
            c(ser, "invertIfNegative", 0)
        if line:
            for i, point in enumerate(item.points):
                mark = item.marks.get(i)
                if point and (mark.key if mark else None) != usual:
                    dot = c(ser, "dPt")
                    c(dot, "idx", i if kind == "scatter" else self.chart.row(item, i))
                    self.symbol(dot, mark)
                    c(dot, "bubble3D", 0)
                    self.shape(dot, None, item.stroke if item.line else None)
        if item.near:
            self.numbers(ser, item.near)
        for d in sorted(item.errors):
            self.errors(ser, item, d, kind == "scatter")
        rows, values = self.sheet.columns[x][1], self.sheet.columns[y][1]
        if kind == "scatter":
            self.figures(c(ser, "xVal"), self.sheet.range(x), rows)
            self.figures(c(ser, "yVal"), self.sheet.range(y), values)
        else:
            self.words(c(ser, "cat"), self.sheet.range(x), rows)
            self.figures(c(ser, "val"), self.sheet.range(y), values)
        if line:
            c(ser, "smooth", int(item.smooth))

    def errors(self, ser, item, d, both):
        node = c(ser, "errBars")
        if both:
            c(node, "errDir", "xy"[d])
        columns = self.sheet.where[id(item), d]
        c(node, "errBarType", "both")
        c(node, "errValType", "cust")
        c(node, "noEndCap", int(not item.whisker[1]))
        for name, column in zip(("plus", "minus"), reversed(columns)):
            self.figures(c(node, name), self.sheet.range(column), self.sheet.columns[column][1])
        self.shape(node, None, item.whisker[0])

    def marker(self, ser, item):
        """The most frequent mark. Other points get their own."""
        shown = [i for i, p in enumerate(item.points) if p]
        kinds = Counter(item.marks[i].key if i in item.marks else None for i in shown)
        usual = kinds.most_common(1)[0][0] if kinds else None
        self.symbol(ser, next((m for m in item.marks.values() if m.key == usual), None))
        return usual

    def symbol(self, owner, mark):
        node = c(owner, "marker")
        c(node, "symbol", mark.symbol if mark else "none")
        if mark:
            c(node, "size", max(2, min(72, round(mark.size * self.writer.factor))))
            self.shape(node, mark.fill, mark.stroke)

    def numbers(self, ser, near):
        place, code, look = near
        node = c(ser, "dLbls")
        c(node, "numFmt", formatCode=code, sourceLinked=0)
        self.shape(node)
        self.text(node, look)
        c(node, "dLblPos", place)
        for key in ("LegendKey", "Val", "CatName", "SerName", "Percent", "BubbleSize"):
            c(node, "show" + key, int(key == "Val"))

    def words(self, owner, where, words):
        ref = c(owner, "strRef")
        c(ref, "f").text = where
        cache = c(ref, "strCache")
        c(cache, "ptCount", len(words))
        for i, word in enumerate(words):
            if word:
                c(c(cache, "pt", idx=i), "v").text = word

    def figures(self, owner, where, values):
        ref = c(owner, "numRef")
        c(ref, "f").text = where
        cache = c(ref, "numCache")
        c(cache, "formatCode").text = "General"
        c(cache, "ptCount", self.sheet.rows())
        for i, value in enumerate(values):
            if value is not None:
                c(c(cache, "pt", idx=i), "v").text = f"{value:.15g}"

    def axis(self, area, d, valued):
        chart, side = self.chart, self.chart.sides[d]
        scale, other = chart.axis.scales[d], chart.axis.scales[1 - d]
        node = c(area, "valAx" if valued else "catAx")
        first = d == 1 - chart.along
        c(node, "axId", self.axes[not first])
        scaling = c(node, "scaling")
        if valued and scale.base:
            c(scaling, "logBase", 10 if abs(scale.base - math.e) < 1e-9 else round(scale.base))
        c(scaling, "orientation", "maxMin" if scale.reversed else "minMax")
        if valued:
            c(scaling, "max", f"{scale.value(scale.high):.15g}")
            c(scaling, "min", f"{scale.value(scale.low):.15g}")
        c(node, "delete", int(first and chart is not self.first))
        end = side.end or side.place == "high"
        c(node, "axPos", ("t" if end else "b") if d == 0 else ("r" if end else "l"))
        if side.grid:
            self.shape(c(node, "majorGridlines"), None, side.grid)
        if side.fine:
            self.shape(c(node, "minorGridlines"), None, side.fine)
        if side.title:
            self.title(node, side.title)
        c(node, "numFmt", formatCode=side.format, sourceLinked=0)
        c(node, "majorTickMark", side.ticks)
        c(node, "minorTickMark", "none")
        c(node, "tickLblPos", side.place)
        self.shape(node, None, side.line)
        if side.look:
            self.text(node, side.look)
        c(node, "crossAx", self.axes[first])
        if not valued or chart.kind == "scatter":
            c(node, "crossesAt", other.back(side.cross))
        else:
            c(node, "crosses", "max" if side.end else "autoZero")
        if not valued:
            c(node, "auto", 0)
            c(node, "lblAlgn", "ctr")
            c(node, "lblOffset", side.apart)
            if side.skip > 1:
                c(node, "tickLblSkip", side.skip)
            c(node, "noMultiLvlLbl", 1)
            return
        c(node, "crossBetween", "between" if chart.kind == "category" and chart.between else "midCat")
        if side.unit:
            c(node, "majorUnit", side.unit)
        if side.minor:
            c(node, "minorUnit", side.minor)

    def legend(self, body):
        box, look, fill, pen, tall = self.chart.legend
        node = c(body, "legend")
        # At the right, the entries of stacked and lying bars run upwards.
        plain = self.chart.axis.stacked is None and self.chart.along
        c(node, "legendPos", "r" if tall and plain else "b")
        self.layout(node, box)
        c(node, "overlay", 1)
        self.shape(node, fill, pen)
        self.text(node, look)
