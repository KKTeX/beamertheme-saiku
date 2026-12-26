"""Pies of the package pgf-pie, checked against their values like the plots."""

import math
import re

from .plots import Series, Unlike, number, pieces
from .trace import Drawing


def words(source):
    """The plain text of a label written in TeX."""
    text = re.sub(r"\\[A-Za-z]+\s*|\\\\|[{}$~]", " ", source).replace("\\", "")
    return re.sub(r"\s+", " ", text).strip()


def apart(a, b):
    """Difference of two directions in degrees."""
    return abs((a - b + 180) % 360 - 180)


def pie(facts, ops):
    """(circle, direction of the first slice, names, series), with the slices clockwise."""
    drawn, slices = {}, []
    for order, op in ops:
        if isinstance(op, Drawing) and op.chart[1].startswith("slice-"):
            drawn.setdefault(op.chart[1], (order, op))
    while (key := f"slice-{len(slices)}") in facts:
        value = number(facts[key])
        if not value or value < 0 or key not in drawn or not isinstance(drawn[key][1].fill, tuple):
            raise Unlike("slice")
        slices.append((value, words(facts.get("name-" + key, "")), *drawn[key]))
    total = sum(value for value, *_ in slices)
    circle, ends, ways = None, [], set()
    for value, _, _, op in slices:
        (center, *arc), closed, curved = pieces(op)[0]
        if len(pieces(op)) != 1 or not closed or not curved or len(arc) < 2:
            raise Unlike("slice")
        circle = circle or (*center, math.dist(center, arc[0]))
        if any(max(abs(a - b) for a, b in zip(circle, (*center, math.dist(center, p)))) > 0.1 for p in arc):
            raise Unlike("circle")
        angles = [math.degrees(math.atan2(center[1] - y, x - center[0])) for x, y in arc]
        ways.add(1 if (angles[1] - angles[0]) % 360 < 180 else -1)
        if len(ways) > 1 or apart(max(ways) * (angles[-1] - angles[0]), value / total * 360) > 0.3:
            raise Unlike("angle")
        if ends and apart(ends[-1], angles[0]) > 0.1:
            raise Unlike("gap")
        ends += [angles[0], angles[-1]]
    if not slices or apart(ends[0], ends[-1]) > 0.1:
        raise Unlike("not a whole pie")
    start = (90 - (ends[-1] if 1 in ways else ends[0])) % 360
    if abs(start - round(start)) > 0.1:
        raise Unlike("rotation")
    if 1 in ways:
        slices.reverse()
    points = [(i, value) for i, (value, *_) in enumerate(slices)]
    item = Series(0, "pie", points, min(k[2] for k in slices), totals=points, used=[op for *_, op in slices])
    x, y, radius = circle
    return (x - radius, y - radius, x + radius, y + radius), round(start) % 360, [k[1] for k in slices], item
