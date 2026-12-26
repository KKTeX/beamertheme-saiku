"""Text that stands in a shape becomes the text of the shape.

A TikZ node, a tcolorbox or a button is painted as an outline and, above it,
some words. PowerPoint keeps both in one object, which is moved, resized and
edited as one. Only a shape with a single text gets it. A frame around several
things stays a frame.
"""

import math
from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import product

import pathops as sk

from .curves import rectangle, steps
from .drawing_paths import KAPPA
from .flow import Block
from .forms import Form, freeform, recognize, snapped
from .trace import Drawing, Stroke

MARGINS = 91440, 45720, 0  # usual margins in EMU, of which the largest that fits is used
CELL = 16  # points, to find the shape around an object
EVEN = 3175  # a quarter of a point from the middle is the middle
KEYS = ("owner", "equation", "figure", "within", "table", "cell")


@dataclass
class Label:
    """A shape together with the text in it."""

    op: Drawing
    text: object  # Block, or the record of a formula
    form: Form
    turn: float = 0
    place: dict | None = None  # settings of the text body
    fixed: bool = False  # keeps the lines that TeX made

    @property
    def figure(self):
        return self.op.figure

    @property
    def box(self):
        return self.op.box


# ---- borders -----------------------------------------------------------
def bordered(ops):
    """A frame is often painted as an area and its outline, or as two areas."""
    result = []
    for op in ops:
        last = result[-1] if result else None
        if isinstance(op, Drawing) and isinstance(last, Drawing) and (joined := border(last, op)):
            result[-1] = joined
        else:
            result.append(op)
    return result


def border(outer, inner):
    if any(getattr(outer, k) != getattr(inner, k) for k in KEYS) or outer.stroke:
        return None
    if inner.label or outer.label or outer.fill is None:
        return None
    if alike(outer, inner):
        if inner.stroke:
            return replace(inner, fill=outer.fill) if inner.fill is None else None
        # A frame without a width is hidden by the area above it.
        return inner if isinstance(inner.fill, tuple) and inner.fill[1] > 0.999 else None
    if inner.stroke or not all(isinstance(op.fill, tuple) and op.fill[1] > 0.999 for op in (outer, inner)):
        return None
    a, b = outer.path.bounds, inner.path.bounds
    rims = [y - x for x, y in zip(a[:2], b[:2])] + [x - y for x, y in zip(a[2:], b[2:])]
    rim = sum(rims) / 4
    if not 0.05 < rim < 8 or max(rims) - min(rims) > 0.05 or outer.fill == inner.fill:
        return None
    forms = recognize(outer.path), recognize(inner.path)
    if any(f is None or f.kind not in ("rect", "roundRect") or f.turn for f in forms):
        return None
    big, small = (f.radius for f in forms)
    if abs(big - small - (rim if big else 0)) > 0.1 or (big and big < rim):
        return None
    box = [x + rim / 2 * (1 if i < 2 else -1) for i, x in enumerate(a)]
    path = rounded_box(*box, big - rim / 2) if big else rectangle(*box)
    values = {k: getattr(inner, k) for k in KEYS}
    return Drawing(**values, path=path, fill=inner.fill, stroke=Stroke(*outer.fill, rim))


def alike(one, two):
    """Whether two areas are the same."""
    if any(abs(a - b) > 0.01 for a, b in zip(one.path.bounds, two.path.bounds)) or not (closed(one) and closed(two)):
        return False
    forms = recognize(one.path), recognize(two.path)
    if all(forms):
        return forms[0].kind == forms[1].kind and abs(forms[0].radius - forms[1].radius) < 0.02
    return snapped(one.path) == snapped(two.path)


def rounded_box(l, t, r, b, radius):
    path = sk.Path()
    k = radius * (1 - KAPPA)
    path.moveTo(l + radius, t)
    path.lineTo(r - radius, t)
    path.cubicTo(r - k, t, r, t + k, r, t + radius)
    path.lineTo(r, b - radius)
    path.cubicTo(r, b - k, r - k, b, r - radius, b)
    path.lineTo(l + radius, b)
    path.cubicTo(l + k, b, l, b - k, l, b - radius)
    path.lineTo(l, t + radius)
    path.cubicTo(l, t + k, l + k, t, l + radius, t)
    path.close()
    return path


# ---- which text belongs to which shape ---------------------------------
def box_of(item):
    if isinstance(item, dict):
        return item["box"]
    if isinstance(item, Block):
        return item.page_box
    return getattr(item, "box", None)


def size_of(text):
    return 10 if isinstance(text, dict) else text.lines[0].size


def closed(op):
    if not isinstance(op, Drawing) or op.label in ("Glyph", "Pattern", "Picture") or op.bundle is not None:
        return False
    try:
        path = steps(op.path)
    except ValueError:
        return False
    # What is filled without a line needs no last side.
    whole = path and (path[-1][0] == "Z" or (op.fill is not None and op.stroke is None))
    return whole and len(path) > 3 and sum(step[0] == "M" for step in path) == 1


def holds(shape, box, slack):
    return shape[0] <= box[0] + slack and shape[1] <= box[1] + 2 * slack and shape[2] >= box[2] - slack and shape[3] >= box[3] - 2 * slack


def meet(a, b, slack=0.3):
    return min(a[2], b[2]) - max(a[0], b[0]) > slack and min(a[3], b[3]) - max(a[1], b[1]) > slack


def labels(items, page, keep, settle):
    """Join the shapes and their texts in the list (index, owner, object).

    The objects in keep, such as the title, stay as they are. settle finds the
    place of a text in its shape and says whether there is one.
    """
    kept = {id(k) for k in keep}
    area = (page[2] - page[0]) * (page[3] - page[1])
    cells, own = defaultdict(list), {}  # shapes by the places they cover, and what is in them
    boxes = [box_of(item) for _, _, item in items]
    for order, (_, owner, item) in enumerate(items):
        box = boxes[order]
        if box is None:
            # A table covers more than the shape in which it stands.
            cells.clear()
            continue
        text = isinstance(item, (dict, Block))
        slack = 0.1 * size_of(item) if text else 0.5
        spot = int((box[0] + box[2]) / 2 // CELL), int((box[1] + box[3]) / 2 // CELL)
        home = next((n for n in reversed(cells.get(spot, ())) if holds(boxes[n], box, slack)), None)
        if home is not None:
            own.setdefault(home, []).append(order)
        # A bar at the edge of the page belongs to its design, and the words in it change.
        edge = box[0] < page[0] + 1 or box[1] < page[1] + 1 or box[2] > page[2] - 1 or box[3] > page[3] - 1
        if closed(item) and not edge and extent(box) < 0.5 * area:
            l, t, r, b = (int(v // CELL) for v in box)
            for spot in product(range(l, r + 1), range(t, b + 1)):
                cells[spot].append(order)
    gone = set()
    for home, inner in own.items():
        _, owner, shape = items[home]
        texts = [n for n in inner if isinstance(items[n][2], (dict, Block))]
        if len(texts) != 1:
            continue
        spot = texts[0]
        if not alone(boxes[home], boxes[spot], [(boxes[n], items[n][2], n in own) for n in inner if n != spot]):
            continue
        _, who, text = items[spot]
        if who != owner or id(text) in kept or cell(text) is not None or any(
            meet(boxes[n], boxes[spot]) for n in range(home + 1, spot) if not isinstance(items[n][2], (dict, Block))
        ):  # fmt: skip
            continue
        turn = 0 if isinstance(text, dict) else text.angle
        label = Label(shape, text, recognize(shape.path, turn) or freeform(shape.path, turn), turn)
        if settle(label):
            items[home] = items[home][0], owner, label
            gone.add(spot)
    items[:] = [item for n, item in enumerate(items) if n not in gone]


def extent(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def alone(shape, text, rest):
    """Whether a text is what the shape is about. rest has (box, object, whether it has texts itself)."""
    space = 0
    for box, item, holder in rest:
        apart = box[1] >= text[3] - 1 or box[3] <= text[1] + 1
        if isinstance(item, Drawing) and closed(item) and apart and box[2] - box[0] > 0.85 * (shape[2] - shape[0]):
            continue  # the title of a box stands above the area of its body
        if holder or not isinstance(item, Drawing):
            return False
        space += extent(box)
    return len(rest) < 5 and space < 0.3 * extent(shape)


def cell(text):
    return text["ops"][0].cell if isinstance(text, dict) else text.tag[2]


# ---- where the text goes -----------------------------------------------
def place(inner, frame, size, align, wrapped, lines=1, vertical=False, free=False):
    """Settings of the text body for text in this place, or None.

    inner is the area that the shape gives to its text and frame the place of
    the text, both in EMU and upright: left, top, right, bottom. A freeform
    (free) can give its text more room than it has itself.
    """
    if vertical:
        # Lines run downwards and follow each other to the left.
        turned = [(t, -r, b, -l) for l, t, r, b in (inner, frame)]
        found = place(*turned, size, align, wrapped, lines)
        if found:
            keys = ("lIns", "tIns", "rIns", "bIns")
            found.update(zip(("tIns", "rIns", "bIns", "lIns"), [found[k] for k in keys]))
        return found
    (l, t, r, b), (x, y, u, v) = inner, frame
    dx, dy = (x + u - l - r) / 2, (y + v - t - b) / 2
    dx = dx if abs(dx) > EVEN else 0
    spare = r - l - (u - x)
    margin = lambda room: next((m for m in MARGINS if m <= room), 0)
    if align == "ctr":
        if abs(dx) > 0.5 * size:
            return None
        room = spare / 2 - abs(dx)
        side = max(0, room) if wrapped else margin(room)
        left, right = side + max(0, 2 * dx), side + max(0, -2 * dx)
    else:
        near, room = (r - u, x - l) if align == "r" else (x - l, r - u)
        if not -0.05 * size <= near <= 4 * size:
            return None
        left, right = max(0, near), max(0, room) if wrapped else margin(room)
        left, right = (right, left) if align == "r" else (left, right)
    wrap = room >= (-0.002 * (u - x) if wrapped else 0)
    if wrapped and not wrap:
        return None
    high, tall = v - y, b - t
    result = {"align": align, "wrap": "square" if wrap else "none", "lIns": left, "rIns": right}
    above, below = y - t, b - v
    if free and align != "ctr" and -0.6 * size < above < 0:
        result["rise"], above, tall, dy = -above, 0, tall - above, dy - above / 2
    single = lines == 1 and tall < 2.6 * high
    if abs(dy) < 0.6 * size and (align == "ctr" or single or above < 0):
        room = tall - high - 2 * abs(dy)
        fit = wrap and 0 <= room < 2.4 * size
        side = room / 2 if fit else margin(min(room / 2, MARGINS[1]))
        return result | {"anchor": "ctr", "tIns": side + max(0, 2 * dy), "bIns": side + max(0, -2 * dy), "fit": fit}
    if 0 <= above < 3 * size:
        fit = wrap and 0 <= below < 2 * size
        return result | {"anchor": "t", "tIns": above, "bIns": below if fit else margin(min(below, MARGINS[1])), "fit": fit}
    if 0 <= below < 2 * size:
        return result | {"anchor": "b", "tIns": margin(min(above, MARGINS[1])), "bIns": below, "fit": False}
    return None


def upright(frame, middle):
    """A turned frame (left, top, width, height, degrees) seen from its shape, which is turned alike."""
    x, y, w, h, turn = frame
    a = math.radians(turn)
    dx, dy = x + w / 2 - middle[0], y + h / 2 - middle[1]
    cx = middle[0] + dx * math.cos(a) + dy * math.sin(a)
    cy = middle[1] - dx * math.sin(a) + dy * math.cos(a)
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def centre(block, form):
    """A line in the middle of its shape is centred there, and stays so when edited."""
    if block.wrap or block.vertical or len(block.paragraphs) != 1 or block.lines[0].bullet:
        return
    para, line = block.paragraphs[0], block.lines[0]
    a = math.radians(block.angle)
    x, y = form.middle
    middle = x * math.cos(a) + y * math.sin(a)
    if para.align == "l" and abs((line.left + line.u1) / 2 - middle) < 0.06 * line.size + 0.3:
        para.align = "ctr"
        block.left -= block.room / 2
        block.room = 0
