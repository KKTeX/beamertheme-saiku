r"""Words in a frame that stand in a running line.

\fbox, \colorbox, an inline tcbox and a small TikZ node paint a shape around a
word of a sentence. The word stays in its paragraph, and the shape stands behind
the text. A box without words beside it, such as a node of a diagram, a button
or a row of them, keeps its text, see inscribe.py.
"""

from collections import defaultdict
from dataclasses import dataclass, field, replace
from typing import NamedTuple

import numpy as np

from . import lists
from .curves import rectangle, rectangular, steps
from .flow import WORDS
from .inscribe import closed, meet
from .trace import Drawing, Source, Stroke, Text

WORD, LINE = 0.6, 1.6  # farthest neighbour in sizes of the letters, if only the page tells the line and if TeX does
LEVEL = 0.03  # letters of one line differ less in height
NAME = "枠"


class Letter(NamedTuple):
    op: int
    spot: int  # among the characters of its operator
    char: str
    left: float
    right: float
    base: float
    size: float


@dataclass(eq=False)
class Frame:
    box: tuple  # outer edges, as painted
    parts: list  # numbers of the drawings
    own: np.ndarray  # numbers of the letters
    base: float
    size: float
    rules: list = field(default_factory=list)  # (numbers of four lines, the path through their middle, their pen)
    homes: set = field(default_factory=set)  # where TeX has set its letters, and the line around that
    figure: int | None = None

    @property
    def left(self):
        return self.box[0]

    @property
    def right(self):
        return self.box[2]


# ---- what is painted around letters ------------------------------------
def strip(op):
    """(left, top, right, bottom, paint) of a horizontal or vertical rule."""
    l, t, r, b = op.path.bounds
    if op.stroke and op.fill is None:
        if len(op.path.verbs) != 2 or op.stroke.dash or min(r - l, b - t) > 0.01:
            return None
        half, paint = op.stroke.width / 2, (op.stroke.color, op.stroke.alpha)
        return (l, t - half, r, b + half, paint) if r - l > b - t else (l - half, t, r + half, b, paint)
    flat = isinstance(op.fill, tuple) and not op.stroke and min(r - l, b - t) < 4 and rectangular(op.path)
    return (l, t, r, b, op.fill) if flat else None


def ruled(ops):
    r"""(numbers, outer box, (numbers, middle line, pen)) of four rules that make a rectangle, as \fbox draws them."""
    flat, tall = defaultdict(list), defaultdict(list)
    for n, op in enumerate(ops):
        if isinstance(op, Drawing) and op.mark is None and (rule := strip(op)):
            l, t, r, b, paint = rule
            if r - l > 2 * (b - t):
                flat[paint, round(l)].append((n, rule))
            elif b - t > 2 * (r - l):
                tall[paint, round(l)].append((n, rule))
    near = lambda table, paint, x: [e for k in {round(x - 0.3), round(x + 0.3)} for e in table.get((paint, k), ())]
    for entries in flat.values():
        for n, (l, t, r, b, paint) in entries:
            pen, best = b - t, None
            for m, (x, y, u, w, _) in near(flat, paint, l):
                if y > b and abs(x - l) + abs(u - r) < 0.3 and abs(w - y - pen) < 0.1 and (best is None or y < best[1][1]):
                    best = m, (x, y, u, w)
            if best is None:
                continue
            m, (_, y, _, w) = best
            sides = []
            for x in (l, r - pen):
                sides += [
                    k for k, (a, c, d, e, _) in near(tall, paint, x)
                    if abs(a - x) < 0.3 and abs(d - a - pen) < 0.1 and t - 0.3 < c < b + 0.3 and y - 0.3 < e < w + 0.3
                ][:1]  # fmt: skip
            if len(sides) == 2:
                half = pen / 2
                yield [n, m, *sides], (l, t, r, w), (rectangle(l + half, t + half, r - half, w - half), Stroke(*paint, pen))


def shadow(op):
    return op.stroke is None and isinstance(op.fill, tuple) and op.fill[1] < 1


def frames(ops, letters):
    """Shapes that hold letters of one line and nothing else."""
    left, right, base, size = (np.array([getattr(k, name) for k in letters]) for name in ("left", "right", "base", "size"))
    middle, height, most = (left + right) / 2, base - 0.3 * size, 3 * size.max()
    shapes = [
        ([n], op.box, None) for n, op in enumerate(ops)
        if isinstance(op, Drawing) and op.mark is None and 3 < op.box[3] - op.box[1] < most
    ]  # fmt: skip
    found = {}
    for numbers, box, rules in [*shapes, *ruled(ops)]:
        l, t, r, b = box
        own = np.flatnonzero((middle > l) & (middle < r) & (height > t) & (height < b))
        if not len(own) or (rules is None and not closed(ops[numbers[0]])):
            continue
        large = own[size[own] > 0.85 * size[own].max()]
        high, line = size[own].max(), np.median(base[large])
        first = min(letters[n].op for n in own)
        if (
            np.ptp(base[large]) > LEVEL * high or np.abs(base[own] - line).max() > 0.9 * high
            or not (b - t < 3 * high and t < line - 0.35 * high and b > line - 0.05 * high)
            or left[own].min() < l - 0.15 * high or right[own].max() > r + 0.15 * high
            or (rules is None and ops[numbers[0]].fill is not None and numbers[0] > first)
            or len({(ops[k].owner, ops[k].cell) for k in [*numbers, *(letters[n].op for n in own)]}) > 1
        ):  # fmt: skip
            continue
        frame = found.setdefault(own.tobytes(), Frame(box, [], own, float(line), float(high)))
        # A shadow around the same letters takes no room in the line.
        shades = [not k or all(shadow(ops[n]) for n in k) for k in (frame.parts, numbers)]
        if shades[0] and not shades[1]:
            frame.box = box
        elif shades[0] or not shades[1]:
            frame.box = *map(min, frame.box[:2], box[:2]), *map(max, frame.box[2:], box[2:])
        frame.parts += numbers
        frame.rules += [(numbers, *rules)] if rules else []
    return [*found.values()]


# ---- which of them stand in a line -------------------------------------
class Lines:
    """Finds the frames with words of the same line beside them."""

    def __init__(self, ops, letters, found):
        self.ops, self.letters, self.found = ops, letters, found
        self.known = any(op.source for op in ops)
        self.rows = set()  # frames with another one beside them
        self.holders = defaultdict(list)
        self.figures = defaultdict(set)
        for n, k in enumerate(letters):
            self.figures[ops[k.op].figure].add(n)
        for frame in found:
            for n in frame.own:
                self.holders[n].append(frame)
            tags = [self.source(n) for n in frame.own]
            if len({s.paragraph for s in tags}) == 1:
                # The letters at the edge can stand in a further frame inside. A marker leaves them in the line itself.
                frame.homes = {s.box for s in tags} | {s.around for s in tags} - {0}
            frame.figure = self.op(frame.own[0]).figure

    def op(self, n):
        return self.ops[self.letters[n].op]

    def source(self, n):
        return self.op(n).source or Source()

    def choose(self):
        """{frame in a line: the drawing to which that line belongs}"""
        beside = {frame: [*self.beside(frame)] for frame in self.found if frame.homes or not self.known}
        beside = {frame: near for frame, near in beside.items() if near and not self.tied(frame) and (self.known or not self.numbered(frame))}
        chosen = {frame: self.op(n).figure for frame, near in beside.items() for n, other in near if other is None}
        while True:
            # A frame beside such a frame is in the line as well.
            more = {
                frame: chosen[other] for frame, near in beside.items() if frame not in chosen
                for _, other in near if other in chosen
            }  # fmt: skip
            if not more:
                return chosen
            chosen |= more

    def beside(self, frame):
        """(letter, the frame in which that one stands or None) on the left and on the right."""
        own, first, size = set(frame.own.tolist()), self.op(frame.own[0]), frame.size
        # Beside the frame, a script can be raised. The raised letters of a button are not in the line.
        row = [
            n for n, k in enumerate(self.letters)
            if n not in own and abs(k.base - frame.base) < size * (LEVEL if k.size > 0.86 * size else 0.6)
            and (self.ops[k.op].owner, self.ops[k.op].cell) == (first.owner, first.cell)
        ]  # fmt: skip
        for side in (-1, 1):
            edge = side * (frame.left if side < 0 else frame.right)
            starts = {n: side * (self.letters[n].right if side < 0 else self.letters[n].left) for n in row}
            line = sorted((n for n in row if starts[n] > edge - 0.25 * size), key=starts.get)
            text = ""
            for n in line:
                other = max((f for f in self.holders[n] if own.isdisjoint(f.own.tolist())), key=lambda f: f.own.size, default=None)
                start = side * (other.right if side < 0 else other.left) if other else starts[n]
                if other and start - edge < size * LINE:
                    self.rows.add(frame)
                if start - edge > size * (LINE if self.known else WORD):
                    break
                if other or self.known:
                    if self.joined(frame, n):
                        yield n, other
                    break
                # A single sign beside a box is no running text, but there may be more behind it.
                text += self.letters[n].char
                if WORDS.search(text if side > 0 else text[::-1]):
                    yield n, None
                    break
                edge = side * (self.letters[n].left if side < 0 else self.letters[n].right)

    def alone(self, chosen):
        """The other boxes that have their text for themselves: nodes of a drawing and buttons in a row."""
        for frame in self.found:
            drawn = self.known and any(self.ops[n].figure is not None for n in frame.parts)
            if frame not in chosen and (drawn or frame in self.rows and (self.known or not self.numbered(frame))):
                yield frame

    def joined(self, frame, n):
        """Whether TeX has set the letter in the line that contains the frame."""
        op, source = self.op(n), self.source(n)
        same = op.figure == frame.figure is not None
        if self.known and source.box not in frame.homes and (same or source.around not in frame.homes):
            return False
        # A drawing with more than this frame is a diagram, wherever it stands.
        return frame.figure in (None, op.figure) or self.figures[frame.figure] <= set(frame.own.tolist())

    def numbered(self, frame):
        """Whether it is the number of an item, if only the page is known."""
        text = "".join(self.letters[n].char for n in frame.own)
        return bool(lists.readings(text) or len(text) == 1 and not text.isalnum()) and not any(
            -1 < frame.left - k.right < WORD * frame.size and abs(k.base - frame.base) < LEVEL * frame.size for k in self.letters
        )

    def tied(self, frame):
        """Whether a line or an arrow ends at the frame, which makes it a node of a diagram."""
        l, t, r, b = frame.box
        rim = lambda x, y, d: l - d < x < r + d and t - d < y < b + d
        for n, op in enumerate(self.ops):
            if isinstance(op, Drawing) and op.stroke and op.fill is None and n not in frame.parts and meet(op.box, frame.box, -1):
                path = steps(op.path) if not closed(op) else []
                if any(rim(*step[-1], 1) and not rim(*step[-1], -1) for step in path[:1] + path[-1:] if len(step) > 1):
                    return True
        return False


# ---- the result --------------------------------------------------------
class Found(NamedTuple):
    ops: list  # with the frames as shapes of their own
    frames: dict  # id of a text → the frames around it, from the outer to the inner
    behind: set  # ids of what is painted behind such a text
    nodes: dict  # id of a text → the box that has it for itself


def find(ops):
    letters = [
        Letter(n, i, chr(c), box[0], box[2], y, op.span["size"])
        for n, op in enumerate(ops) if isinstance(op, Text) and op.mark is None and op.along[0] > 0 and abs(op.along[1]) < 1e-3
        for i, (c, gid, (_, y), box) in enumerate(op.span["chars"]) if gid >= 0 and not chr(c).isspace()
    ]  # fmt: skip
    found = frames(ops, letters) if letters else []
    lines = Lines(ops, letters, found)
    chosen = lines.choose()
    nodes = {id(ops[letters[n].op]): k for k, frame in enumerate(lines.alone(chosen)) for n in frame.own}
    inside, behind = defaultdict(lambda: defaultdict(list)), set()  # operator → character → frames
    gone, fresh = set(), {}  # drawings that are part of another one, and new ones before an operator
    for frame in sorted(chosen, key=lambda f: -f.own.size):
        first = min(letters[n].op for n in frame.own)
        for n in frame.own:
            inside[letters[n].op][letters[n].spot].append(frame)
            if len(inside[letters[n].op][letters[n].spot]) == 1:
                ops[letters[n].op].figure = chosen[frame]
        formulas = {ops[letters[n].op].equation for n in frame.own} - {None}
        for op in ops if formulas else ():
            if op.equation in formulas:
                op.figure = chosen[frame]
        for numbers, path, pen in frame.rules:
            low = min(first, *numbers)
            area = [n for n in frame.parts if n not in numbers and ops[n].stroke is None and even(ops[n].path.bounds, path.bounds, pen.width)]
            shape = replace(ops[area[0]] if area else ops[numbers[0]], path=path, stroke=pen, label="")
            shape.fill = ops[area[0]].fill if area else None
            gone |= {*numbers, *area[:1]}
            fresh.setdefault(area[0] if area else low, []).append(shape)
            behind.add(id(shape))
        for n in frame.parts:
            if n > first and n not in gone and ops[n].stroke:
                gone.add(n)  # painted around the word when that was there
                fresh.setdefault(first, []).append(ops[n])
                behind.add(id(ops[n]))
        l, t, r, b = frame.box
        for n in range(min(frame.parts), first):
            if isinstance(ops[n], Drawing):
                x, y, u, v = ops[n].box
                if x > l - 1 and y > t - 1 and u < r + 1 and v < b + 1:
                    behind.add(id(ops[n]))
    result, frames_of = [], {}
    for n, op in enumerate(ops):
        result += fresh.get(n, [])
        if n in gone:
            continue
        for part, holders in split(op, inside[n]) if n in inside else [(op, ())]:
            result.append(part)
            if holders:
                frames_of[id(part)] = holders
    return Found(result, frames_of, behind, nodes)


def even(area, middle, pen):
    """Whether an area fills the inside of four rules."""
    return all(abs(abs(a - m) - pen / 2) < 0.2 for a, m in zip(area, middle))


def split(op, places):
    """The same letters, in pieces that are in the same frames."""
    pieces = []
    for i, char in enumerate(op.span["chars"]):
        # Spaces and the further letters of a ligature follow the letter before them.
        letter = char[1] >= 0 and not chr(char[0]).isspace()
        holders = tuple(places.get(i, ())) if letter or not pieces else pieces[-1][1]
        if not pieces or pieces[-1][1] != holders:
            pieces.append(([], holders))
        pieces[-1][0].append(char)
    if len(pieces) == 1:
        return [(op, pieces[0][1])]
    corners = lambda chars: [f(c[3][k] for c in chars) for k, f in enumerate((min, min, max, max))]
    return [(replace(op, span={**op.span, "chars": chars, "bbox": corners(chars)}), holders) for chars, holders in pieces]
