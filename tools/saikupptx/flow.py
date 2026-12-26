"""Positioned PDF glyphs → lines → paragraphs → native, reflowing text boxes.

All geometry is in a local frame (u along the line, v downwards) so upright,
rotated and vertical text share the same code. PowerPoint puts the first
baseline of a line with exact spacing L at 0.75 L, for every typeface.
"""

import math
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from itertools import groupby

from lxml import etree as ET

from . import counters, lists
from .common import add, q
from .fonts import CJK, EMOJI, INDENTS, plain, typeface
from .trace import Drawing, Source, Text, hexcolor

ROOM = 0.04, 0.4  # spare width of a line that does not wrap, relative to its width and size
RISE = 0.75
CLOSING = set("、。，．,.!?！？:;：；)]}）］｝」』】〉》〕’”ー々ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ・…‥%％°")
OPENING = set("([{（［｛「『【〈《〔‘“")
BULLETS = set("•‣⁃◦∙·▪▫■□●○◆◇▶►▷▸▹◀➢➤✓✔★☆–—∗*⋅▲△▼▽◮")
NUMBER = re.compile(r"[(（]?([0-9]{1,3}|[A-Za-z]|[ivxIVX]{1,5})[.)．）]|([0-9]{1,3})")
# Lines without any word are rows of a formula or a drawing, not running text.
WORDS = re.compile(r"[^\W\d_]{3}|" + CJK.pattern)
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st"}


@dataclass
class Glyph:
    char: str
    u: float
    v: float
    size: float
    natural: float  # advance in the replacement font, page units
    face: object = None
    color: str = "000000"
    alpha: float = 1.0
    slant: bool = False
    pen: float | None = None
    index: int = 0  # position in the paint order
    link: object = None
    shift: float = 0.0  # height of a superscript above the baseline
    hole: bool = False
    math: tuple = ()  # formulas that stand in this hole: (number, left, right, first unbreakable part)
    end: float = 0.0
    source: Source | None = None
    mark: int | None = None  # part of the label of this item
    picture: bytes | None = None  # a painted bullet, so high that ...
    share: float = 1.0  # ... it takes this share of the size of the line
    count: int = 0  # the number that this character shows on a painted shape
    frames: tuple = ()  # the frames around it, from the outer to the inner, see framed.py
    room: float = 0.0  # part of a space that is inside of a frame
    node: int | None = None  # the box that has it for itself

    @property
    def cjk(self):
        return bool(CJK.match(self.char))

    @property
    def style(self):
        return (
            typeface(self.face) if self.face else None,
            self.face.bold if self.face else False,
            (self.face.italic if self.face else False) or self.slant,
            round(self.size, 2),
            self.color,
            round(self.alpha, 3),
            self.pen,
            self.link,
            round(self.shift, 1),
        )


@dataclass
class Line:
    glyphs: list
    angle: float
    vertical: bool
    tag: tuple
    v: float
    bullet: list = field(default_factory=list)
    pieces: list = None
    begins: bool = False  # an item whose label stays an object of its own
    hang: float | None = None  # where the text begins behind a label of words

    @property
    def starts(self):
        """Begins an item of a list."""
        return bool(self.bullet) or self.begins

    @property
    def body(self):
        """Left edge of the text without a label of words."""
        return self.u0 if self.hang is None else self.hang

    @property
    def source(self):
        return next((g.source for g in self.glyphs if g.source), Source())

    @property
    def item(self):
        return self.source.item

    @property
    def u0(self):
        return self.glyphs[0].u

    @property
    def u1(self):
        return self.glyphs[-1].end

    @property
    def left(self):
        return self.bullet[0].u if self.bullet else self.u0

    @property
    def width(self):
        return self.u1 - self.u0

    @property
    def extent(self):
        """The width PowerPoint will give this line."""
        if self.pieces is None:
            self.pieces = runs(self, max(0.045 * self.size, 0.12))
        return sum(g.natural + extra for part, _, extra in self.pieces for g in part)

    @property
    def link(self):
        """The link of a line that is one as a whole."""
        links = {g.link for g in self.glyphs if not g.hole and g.char != " "}
        return links.pop() if len(links) == 1 else None

    @property
    def need(self):
        """The width on the page or in the replacement font, whatever is more."""
        return max(self.u1 - self.left, sum(g.natural for g in self.glyphs) + self.u0 - self.left)

    @property
    def size(self):
        # The style covering most of the line, never a script.
        weights = Counter()
        for g in self.glyphs:
            if not g.shift and not g.hole:
                weights[round(g.size, 2)] += max(g.natural, 0.1)
        return weights.most_common(1)[0][0] if weights else self.glyphs[0].size

    @property
    def code(self):
        """Set in typewriter type from end to end."""
        faces = {id(g.face): g.face for g in self.glyphs if not g.hole and not g.cjk and not g.char.isspace()}
        return bool(faces) and all(f.typewriter for f in faces.values())

    def differs(self, other):
        """Set in another size. Japanese is often scaled to match the Latin letters."""
        sizes = [{}, {}]
        for line, found in zip((self, other), sizes):
            for script in (False, True):
                weights = Counter()
                for g in line.glyphs:
                    if g.cjk == script and not g.shift and not g.hole and g.char != " ":
                        weights[g.size] += 1
                if weights:
                    found[script] = weights.most_common(1)[0][0]
        a, b = sizes
        shared = a.keys() & b.keys()
        if not shared:
            return abs(self.size - other.size) > 0.1 * other.size
        return all(abs(a[k] - b[k]) > 0.03 * b[k] for k in shared)

    @property
    def tall(self):
        return max(g.size * (1.5 if g.shift else 1) for g in self.glyphs)

    @property
    def first(self):
        return min(g.index for g in self.bullet + self.glyphs)

    @property
    def last(self):
        return max(g.index for g in self.bullet + self.glyphs)

    @property
    def box(self):
        return self.left, self.v - 0.85 * self.tall, self.u1, self.v + 0.25 * self.tall

    @property
    def text(self):
        return "".join(g.char for g in self.glyphs)

    def unit(self, office=False):
        """What must fit behind the previous line for it to break later."""
        first = self.glyphs[0]
        if office and first.math and first.math[0][3] is not None:
            return min(first.math[0][3], first.end - first.u)
        if first.hole:
            return first.end - first.u
        end = 0
        for i, g in enumerate(self.glyphs):
            if i and (
                g.char.isspace()
                or g.hole
                or (g.cjk or self.glyphs[i - 1].cjk)
                and g.char not in CLOSING
                and self.glyphs[i - 1].char not in OPENING
            ):
                break
            end = g.end
        return end - first.u


@dataclass
class Paragraph:
    lines: list
    align: str = "l"
    leading: float = 0
    before: float = 0
    # Whole slide points, as set in the file
    pitch: int = 0
    gap: int = 0
    breaks: set = field(default_factory=set)
    tighten: dict = field(default_factory=dict)
    level: int = 0
    number: tuple | None = None  # scheme and first number of an automatic numbering


@dataclass
class Block:
    lines: list
    paragraphs: list = field(default_factory=list)
    left: float = 0
    width: float = 0
    wrap: bool = False
    top: float = 0
    height: float = 0
    room: float = 0  # spare width on the right

    @property
    def angle(self):
        return self.lines[0].angle

    @property
    def vertical(self):
        return self.lines[0].vertical

    @property
    def tag(self):
        return self.lines[0].tag

    @property
    def label(self):
        """The label of an item, kept as an object of its own."""
        return self.lines[0].glyphs[0].mark is not None

    @property
    def index(self):
        return max(line.last for line in self.lines)

    @property
    def first(self):
        return min(line.first for line in self.lines)

    @property
    def text(self):
        return "\n".join(line.text for line in self.lines)

    def settle(self, factor):
        """PowerPoint rounds exact spacing to whole points.

        Aim at the middle of each paragraph so that the rounding of its lines
        neither accumulates nor pushes the paragraphs below.
        """
        last, before = None, 0
        for para in self.paragraphs:
            first, final = para.lines[0].v * factor, para.lines[-1].v * factor
            para.pitch = max(1, round(para.leading * factor))
            extra = (len(para.lines) - 1) * para.pitch
            aim = first - (extra - (final - first)) / 2
            if last is None:
                self.top = (aim - RISE * para.pitch) / factor
                base = aim
            else:
                room = aim - last - (1 - RISE) * before
                para.gap = round(room - RISE * para.pitch)
                if para.gap < 0:
                    if len(para.lines) == 1:
                        para.pitch = max(1, round(room / RISE))
                    para.gap = 0
                base = last + (1 - RISE) * before + para.gap + RISE * para.pitch
            last, before = base + extra, para.pitch
        self.height = sum(len(p.lines) * p.pitch + p.gap for p in self.paragraphs) / factor
        return self

    @property
    def bounds(self):
        boxes = [line.box for line in self.lines]
        return tuple(f(b[i] for b in boxes) for i, f in enumerate((min, min, max, max)))

    @property
    def page_box(self):
        l, t, r, b = self.bounds
        points = [back(self.angle, self.vertical, u, v) for u in (l, r) for v in (t, b)]
        xs, ys = zip(*points)
        return min(xs), min(ys), max(xs), max(ys)


def back(angle, vertical, u, v):
    """Local frame → page."""
    if vertical:
        return -v, u
    a = math.radians(angle)
    return u * math.cos(a) - v * math.sin(a), u * math.sin(a) + v * math.cos(a)


def local(angle, x, y):
    a = math.radians(angle)
    return x * math.cos(a) + y * math.sin(a), -x * math.sin(a) + y * math.cos(a)


def room(last, follow):
    """How much of the gap between two letters is inside of frames."""
    ends = [f.right for f in last.frames if f not in follow.frames]
    starts = [f.left for f in follow.frames if f not in last.frames]
    return max(0.0, max(ends) - last.end if ends else 0) + max(0.0, follow.u - min(starts) if starts else 0)


def overlap(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


class Typesetter:
    def __init__(self, ops, fonts, factor, links=(), equations=(), inline=(), framed=None):
        self.frames, self.behind, self.nodes = framed[1:] if framed else ({}, set(), {})
        self.inline = dict(inline)  # baseline and first unbreakable part of the formulas that can be part of a paragraph
        self.placed = set()
        self.ops = ops
        self.fonts = fonts
        self.factor = factor
        self.links = links
        # Formula number → page box. Their glyphs are set by Office Math.
        self.equations = dict(equations)
        self.outlines = []
        self.taken = set()  # drawings that became bullets
        self.pictures = {}
        self.known = any(op.source for op in ops)  # TeX has named the paragraphs
        self.head = 0  # above this, large words are the title and not a line of the text
        self.origins = {op.equation: op.source for op in ops if op.source and op.equation is not None}
        self.holes = []
        self.framed = {}  # formula number → the frames around it
        self.touched = set()

    # ---- glyphs --------------------------------------------------------
    def outline(self, op, index, chars):
        """Letters without an Office counterpart become ordinary shapes."""
        s = op.span
        size = s["size"]
        for _, gid, (x, y), *_ in chars:
            path = self.fonts.outline(s, gid)
            if path is None or not path.verbs:
                continue
            a, b, c, d = *op.along, *op.up
            path = path.transform(a, b, c, d, x, y) if size else path
            self.outlines.append(
                (
                    index,
                    Drawing(
                        op.owner, op.equation, op.figure, op.within, op.table, op.cell, op.source, op.mark, path,
                        fill=(hexcolor(s["color"]), s["opacity"]), label="Glyph",
                    ),
                )
            )  # fmt: skip

    def link(self, box):
        """A link broken over lines keeps one number."""
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        for number, ((l, t, r, b), *target) in enumerate(self.links):
            if l - 0.5 <= x <= r + 0.5 and t - 0.5 <= y <= b + 0.5:
                self.touched.add(number)
                return next(i for i, (_, *other) in enumerate(self.links) if other == target)
        return None

    def spacers(self, span):
        """Fonts for code draw "--" as an empty cell and a wide glyph.

        The empty one has a character of its own in the PDF, which nobody sees.
        Returns {index of the wide glyph: indices of its empty cells}.
        """
        chars, found, run = span["chars"], {}, []
        if not any(gid < 0 and code != 32 for code, gid, *_ in chars):
            return found
        for n, (code, gid, *_) in enumerate(chars):
            if gid < 0:
                continue
            if not chr(code).isspace() and self.fonts.blank(span, gid):
                run.append(n)
                continue
            if run and n + 1 < len(chars) and chars[n + 1][1] < 0 and chars[n + 1][0] != 32:
                found[n] = run
            run = []
        return found

    def read(self, op, index):
        s = op.span
        (a, b), (c, d) = op.along, op.up
        wide = math.hypot(a, b)
        if wide < 0.01:
            return
        angle = math.degrees(math.atan2(b, a))
        # Height across the line, and how far the letters lean.
        high = (b * c - a * d) / wide
        lean = (a * c + b * d) / wide
        if high < 0.01 or not 0.9 < wide / high < 1.11 or abs(lean / high) > 0.6:
            self.outline(op, index, s["chars"])
            return
        angle = round(angle, 2) + 0.0
        face = self.fonts.face(s["font"], s["flags"])
        color, kind = hexcolor(s["color"]), ""
        forms = self.fonts.forms(face, s)
        spacers = self.spacers(s)
        unseen = {n for run in spacers.values() for n in run}
        for n, (code, gid, (x, y), box) in enumerate(s["chars"]):
            char = chr(code)
            if n in unseen:
                continue
            if gid < 0 and code != 32:
                # A further letter of a ligature. It was read with the first.
                continue
            if code == 0xFFFD or 0xE000 <= code <= 0xF8FF or (code < 32 and code not in (9, 10, 13)):
                char = self.fonts.recover(s, gid)
                if not char:
                    self.outline(op, index, s["chars"][n : n + 1])
                    continue
            if 0x239B <= ord(char) <= 0x23B3 or self.fonts.variant(face, s, gid, char):
                self.outline(op, index, s["chars"][n : n + 1])
                continue
            tail = ""
            for more, follow, *_ in s["chars"][n + 1 :]:
                if follow >= 0 or more == 32:
                    break
                tail += chr(more) if chr(more).isalnum() or 32 < more < 127 else ""
            whole = not tail and char not in LIGATURES
            if whole and (face.source or not face.file):
                # Only the PDF itself knows this typeface.
                face.widths.setdefault(char, self.fonts.advance(s, gid))
            letters, char = plain(char) if face.embeddable else ("", char)
            if letters or char.isalpha():
                kind = letters
            form = forms.get(n, "") if whole and not kind else ""
            drawn = self.fonts.dress(face, kind or form)
            if form:
                drawn.widths[char] = self.fonts.advance(s, gid)
            elif letters:
                drawn.widths.setdefault(char, face.width(chr(code)))
            elif kind:
                drawn.widths.setdefault(char, face.width(char))
            char = " " if char in "\u00a0\t\n\r" else "-" if char == "\u00ad" else char
            advance = self.fonts.advance(s, gid)
            if n in spacers:
                x, y = s["chars"][spacers[n][0]][2]
                advance += sum(self.fonts.advance(s, s["chars"][k][1]) for k in spacers[n])
            u, v = local(angle, x, y)
            if 0x2E80 <= ord(char) <= 0x2FDF:
                char = unicodedata.normalize("NFKC", char)
            parts = LIGATURES.get(char, char) + tail
            shares = [drawn.width(k) for k in parts]
            step = advance * high / (sum(shares) or 1) if not whole else 0
            for part, share in zip(parts, shares):
                yield (
                    angle,
                    Glyph(
                        part, u, v, high, 0, drawn, color, round(s["opacity"], 4),
                        lean / high > 0.08, s.get("pen"), index, self.link(box),
                    ),
                )  # fmt: skip
                u += step * share
            if drawn.source and whole:
                drawn.glyphs.setdefault(char, (self.fonts.font(s), gid))

    def advance(self, g, vertical=False):
        if vertical and (g.cjk or ord(g.char) >= 0x2010):
            return g.size
        return g.face.width(g.char) * g.size

    # ---- lines ---------------------------------------------------------
    def collect(self):
        """Glyphs in paint order, upright columns of kanji recognised first."""
        stream = []
        for index, op in enumerate(self.ops):
            if not isinstance(op, Text):
                continue
            tag = op.owner, op.figure, op.cell
            if op.equation in self.equations:
                self.holes.append((index, tag, self.equations[op.equation], op.equation))
                self.framed.setdefault(op.equation, self.frames.get(id(op), ()))
                stream.append((index, tag, None, None))
                continue
            for angle, g in self.read(op, index):
                g.source, g.mark, g.frames, g.node = op.source, op.mark, self.frames.get(id(op), ()), self.nodes.get(id(op))
                stream.append((index, tag, angle, g))
        columns = self.columns(stream)
        return stream, columns

    def columns(self, stream):
        """LuaTeX-ja places vertical text one upright glyph at a time."""
        found = {}
        run = []

        def close():
            special = any(0xFE10 <= ord(g.char) <= 0xFE4F for _, g in run)
            if len(run) >= 3 or (special and len(run) >= 2):
                for i, g in run:
                    found[i] = True
            run.clear()

        for i, (_, tag, angle, g) in enumerate(stream):
            if g is None or angle != 0 or not (g.cjk or 0xFE10 <= ord(g.char) <= 0xFE4F or g.char in "…―"):
                close()
                continue
            if run:
                j, p = run[-1]
                step = (g.v - p.v) / g.size
                same = abs(g.u - p.u) < 0.1 * g.size and abs(g.size - p.size) < 0.1 * g.size
                if not (same and 0.08 < step < 1.3 and stream[j][1] == tag and j == i - 1):
                    close()
            run.append((i, g))
        close()
        return found

    def lines(self):
        stream, columns = self.collect()
        lines, line = [], None
        holes = list(self.holes)
        for i, (index, tag, angle, g) in enumerate(stream):
            if g is None:
                continue
            vertical = i in columns
            if vertical:
                x, y = g.u, g.v
                g.char = unicodedata.normalize("NFKC", g.char) if ord(g.char) >= 0xFE10 else g.char
                g.face = self.fonts.dress(g.face, "Vertical")
                g.u, g.v = y - 0.88 * g.size, -(x + g.size / 2)
                angle = 0.0
            elif line and line.vertical and abs(angle - 90) < 0.1 and line.tag == tag:
                # Latin words lie on their side within a vertical column.
                x, y = back(angle, False, g.u, g.v)
                if abs(y - line.u1) < 1.2 * g.size and abs(-(x + 0.36 * g.size) - line.v) < 0.35 * g.size:
                    g.u, g.v, angle, vertical = y, line.v, 0.0, True
            g.natural = self.advance(g, vertical)
            g.end = g.u + g.natural
            if line is None or not self.joins(line, g, angle, vertical, tag, holes):
                line = Line([g], angle, vertical, tag, g.v)
                self.lead(line, holes)
                self.indent(line)
                lines.append(line)
        for line in lines:
            if line.glyphs[0].mark is None:
                self.trail(line, holes)
                line.glyphs[-1].end = max([line.glyphs[-1].end, *(f.right for f in line.glyphs[-1].frames)])
        lines = [line for line in lines if line.text.strip()]
        lines = self.labels(lines) if self.known else self.terms(self.painted(lines))
        return self.raised(lines)

    # ---- labels of items -------------------------------------------------
    def labels(self, lines):
        """Give every item the label that TeX has set in a box of its own."""
        found, bodies = {}, {}
        for line in lines:
            if line.glyphs[0].mark is not None:
                found.setdefault(line.glyphs[0].mark, ([], []))[0].append(line)
            elif line.item:
                bodies.setdefault(line.item, line)
        for index, op in [*enumerate(self.ops), *self.outlines]:
            if op.mark is not None and not isinstance(op, Text) and op.equation not in self.equations:
                found.setdefault(op.mark, ([], []))[1].append((index, op))
        gone, painted = set(), []
        for item, (words, shapes) in found.items():
            line = bodies.get(item)
            if line is None and (line := self.formula_line(item, lines)):
                lines.append(line)
            if line is None:
                continue
            if words and shapes:
                line.begins = True
                painted.append((words, shapes, line))
            elif shapes:
                self.bullet_from(shapes, line)
            elif len(words) == 1 and self.beside(words[0], line):
                self.name(words[0], line)
                gone.add(id(words[0]))
        gone |= counters.adopt(self, painted)
        order = sorted((line for line in lines if id(line) not in gone), key=lambda line: line.first)
        return order

    @staticmethod
    def beside(label, line):
        return (
            label.tag == line.tag and label.vertical == line.vertical and abs(label.angle - line.angle) < 0.1
            and label.u1 < line.u0 + 0.3 * line.size and abs(label.v - line.v) < 0.6 * line.size
        )  # fmt: skip

    def name(self, label, line):
        """A typed label is a bullet, a number, or words before a tab."""
        text = label.text
        if (len(text) == 1 and not text.isalnum() and not label.glyphs[0].hole) or lists.readings(text):
            line.bullet = label.glyphs
            if len(text) == 1:
                self.lift(label.glyphs[0], round(100 * (line.v - label.v) / label.glyphs[0].size))
            return
        last = label.glyphs[-1]
        for g in label.glyphs:
            g.shift, g.mark = g.shift or (line.v - g.v if abs(line.v - g.v) > 0.03 * g.size else 0.0), None
        tab = Glyph("\t", last.end, line.v, last.size, line.u0 - last.end, last.face, last.color, last.alpha,
                    index=last.index, end=line.u0, source=last.source)  # fmt: skip
        line.hang = line.u0
        line.glyphs = [*label.glyphs, tab, *line.glyphs]

    def formula_line(self, item, lines):
        """An item with nothing but formulas. The lines around it tell the typeface."""
        found = [h for h in self.holes if self.origins.get(h[3], Source()).item == item and h[3] in self.inline and h[3] not in self.placed]
        near = [k for k in lines if k.item and not k.vertical and not k.angle and k.tag == found[0][1]] if found else []
        near = near or ([k for k in lines if k.tag == found[0][1] and len(k.glyphs) > 2] if found else [])
        if not near:
            return None
        index, tag, _, first = min(found, key=lambda h: h[2][0])
        base = self.inline[first][0]
        row = [h for h in found if abs(self.inline[h[3]][0] - base) < 0.3 * near[0].size]
        model = min(near, key=lambda k: abs(k.v - base)).glyphs[-1]
        l, r = min(h[2][0] for h in row), max(h[2][2] for h in row)
        gap = Glyph(" ", l, base, model.size, 0, model.face, model.color, model.alpha, index=index, hole=True, end=r)
        gap.natural, gap.source = self.advance(gap), self.origins[first]
        gap.math = self.within([(h[3], h[2][0], h[2][2]) for h in row])
        return Line([gap], 0.0, False, tag, base)

    def painted(self, lines):
        """Find the labels of items on a page that only knows shapes."""
        small = [(i, op, op.box) for i, op in [*enumerate(self.ops), *self.outlines] if not isinstance(op, Text)]
        largest = max((line.size for line in lines), default=0)
        others = [box for _, _, box in small]
        small = [e for e in small if 0 < max(e[2][2] - e[2][0], e[2][3] - e[2][1]) < 2 * largest]
        if not small:
            return lines
        result, counted = [], []
        for line in lines:
            result.append(line)
            if line.angle or line.vertical or not re.search(r"[^\W\d_]", line.text):
                continue
            head, label = self.numbered(line, small)
            if head:
                rest = Line(line.glyphs[head:], line.angle, line.vertical, line.tag, line.v, begins=True)
                line.glyphs = line.glyphs[:head]
                line.glyphs[0].mark = -1 - len(result)
                self.trail(line, [])
                while rest.glyphs[0].char == " " and len(rest.glyphs) > 1:
                    rest.glyphs.pop(0)
                result.append(rest)
                counted.append(([line], label, rest))
                continue
            size, edge = line.size, line.u0
            label = [
                (i, op) for i, op, (l, t, r, b) in small
                if edge - 3 * size < l and r < edge - 0.08 * size and max(r - l, b - t) < 1.6 * size
                and max(r - l, b - t) > 0.12 * size and line.v - 0.95 * size < (t + b) / 2 < line.v + 0.15 * size
                and i < line.first and op.owner == line.tag[0]
            ]  # fmt: skip
            if not label:
                continue
            right = max(op.box[2] for _, op in label)
            label = [(i, op) for i, op in label if op.box[2] > right - 1.6 * size]
            l, t, r, b = box = lists.union([op.box for _, op in label])
            if r - l > 1.6 * size or not self.alone(box, {id(op) for _, op in label}, others, small, line, lines):
                continue
            words = [k for k in lines if k is not line and l - 1 < (k.u0 + k.u1) / 2 < r + 1 and t - 1 < k.v < b + 1]
            if words:
                line.begins = True
                counted.append((words, label, line))
            else:
                self.bullet_from(label, line)
        gone = counters.adopt(self, counted)
        return [line for line in result if id(line) not in gone]

    def numbered(self, line, small):
        """How many characters at the start of the line stand on a small shape of their own, and all that is painted there."""
        for count, g in enumerate(line.glyphs[:9]):
            if g.char == " ":
                break
        else:
            return 0, []
        if not count or not lists.readings("".join(g.char for g in line.glyphs[:count])):
            return 0, []
        l, r, v = line.glyphs[0].u, line.glyphs[count - 1].end, line.glyphs[0].v - 0.3 * line.glyphs[0].size
        nearby = line.glyphs[count + 1].u
        for i, op, (x, y, u, w) in small:
            centred = abs(x + u - l - r) < 0.4 * line.size and u - x > 0.6 * (r - l)
            if i < line.first and centred and y < v < w and u < nearby and max(u - x, w - y) < 2.2 * line.size:
                return count, [e[:2] for e in small if e[0] < line.first and overlap(e[2], (x, y, u, w)) > 0]
        return 0, []

    def terms(self, lines):
        """Terms before their explanations: another type, and more than one text that begins at the same place."""
        found = []
        for line in lines:
            if line.angle or line.vertical or line.starts:
                continue
            for n, (a, space, b) in enumerate(zip(line.glyphs, line.glyphs[1:], line.glyphs[2:]), 1):
                if space.char == " " and not space.hole and (a.face is not b.face or a.color != b.color):
                    if b.u - a.end > 0.25 * line.size and WORDS.search(line.text[n + 1 :]):
                        found.append((line, n, b.u))
                    break
        places = [(line, x) for line, _, x in found] + [(line, line.u0) for line in lines if not line.vertical and not line.angle]
        for line, n, x in found:
            size = line.size
            if any(
                k is not line and k.tag == line.tag and abs(u - x) < 0.04 * size and abs(k.v - line.v) < 3 * size
                and not (u > k.u0 and abs(k.u0 - line.u0) < 0.04 * size and k.text[:n] == line.text[:n])
                for k, u in places
            ):  # fmt: skip
                label = line.text[:n]
                if (n == 1 and not label.isalnum()) or lists.readings(label):
                    line.bullet, line.glyphs = line.glyphs[:n], line.glyphs[n + 1 :]
                    if n == 1:
                        self.lift(line.bullet[0], 0)
                else:
                    line.hang, line.begins = x, True
                    line.glyphs[n].char = "\t"
        return lines

    @staticmethod
    def alone(box, own, others, small, line, lines):
        """Neither a tick of an axis nor a sign between words."""
        l, t, r, b = box
        parts = [e[2] for e in small if id(e[1]) in own]
        for other in others:
            if other in parts:
                continue
            x, y, u, w = other
            apart = x > r + 0.3 or u < l - 0.3 or y > b + 0.3 or w < t - 0.3
            behind = x <= l + 0.1 and y <= t + 0.1 and u >= r - 0.1 and w >= b - 0.1
            if not apart and not behind:
                return False
        size = line.size
        return not any(k is not line and abs(k.v - line.v) < 0.5 * size and -0.5 < l - k.u1 < 1.2 * size for k in lines)

    def bullet_from(self, shapes, line):
        """A painted label becomes a character, or a picture if it has several colours."""
        size = line.glyphs[0].size
        ops = [op for _, op in shapes]
        l, t, r, b = lists.union([op.box for op in ops])
        good = not line.angle and not line.vertical and r < line.u0 + 0.1 * size and all(op.owner == line.tag[0] for op in ops)
        if not good or max(r - l, b - t) > 2.2 * size or not line.v - 1.6 * size < b < line.v + 0.3 * size:
            line.begins = True
            return
        mark = Glyph("•", l, line.v, size, r - l, line.glyphs[0].face, end=r, index=max(i for i, _ in shapes))
        if self.fonts.embed and (made := lists.plain(ops)):
            path, mark.color = made
            shape = path.transform(1 / size, 0, 0, -1 / size, -l / size, line.v / size)
            mark.char = lists.likeness(path)
            mark.face = self.fonts.drawn(shape, mark.char)
        elif b < line.v + 0.08 * size:
            foot = max(b, line.v)
            top = min(t, foot - lists.PICTURE * lists.SIZES[0] * size)
            box = l, top, r, foot
            mark.share = (foot - top) / (lists.PICTURE * size)
            key = lists.likely(ops, box)
            try:
                if key not in self.pictures:
                    self.pictures[key] = lists.paint(ops, box, 8 * self.factor)
            except (ValueError, RuntimeError, OSError):
                line.begins = True
                return
            mark.picture = self.pictures[key]
        else:
            line.begins = True
            return
        line.bullet = [mark]
        self.taken.update(id(op) for op in ops)

    def raised(self, lines):
        """Beamer lifts the triangle of an item a little above the baseline."""
        rest = []
        for line in lines:
            mark = line.glyphs[0]
            if len(line.glyphs) == 2 and line.glyphs[1].math and mark.char in BULLETS and not line.vertical:
                # An item with nothing but a formula. The other items tell its typeface.
                gap = line.glyphs[1]
                line.v = gap.v = self.inline[gap.math[0][0]][0]
                self.lift(mark, round(100 * (line.v - mark.v) / mark.size))
                near = [k for k in lines if k.tag == line.tag and k.angle == line.angle and len(k.glyphs) > 2]
                model = min(near, key=lambda k: abs(k.v - line.v), default=line).glyphs[-1]
                gap.face, gap.size, gap.color, gap.alpha = model.face, model.size, model.color, model.alpha
                gap.natural, gap.u = self.advance(gap), gap.math[0][1]
                line.bullet, line.glyphs = [mark], [gap]
                rest.append(line)
                continue
            if len(line.glyphs) > 1 or mark.char not in BULLETS or line.vertical:
                rest.append(line)
                continue
            for item in lines:
                if (
                    item.tag == line.tag and item.angle == line.angle and not item.vertical and not item.bullet
                    and len(item.glyphs) > 1
                    and abs(item.v - line.v) < 0.4 * item.size
                    and 0.1 * item.size < item.u0 - line.u1 < 3 * item.size
                ):  # fmt: skip
                    self.lift(mark, round(100 * (item.v - line.v) / mark.size))
                    item.bullet = [mark]
                    break
            else:
                rest.append(line)
        return rest

    def joins(self, line, g, angle, vertical, tag, holes):
        if line.tag != tag or line.vertical != vertical or abs(line.angle - angle) > 0.3:
            return False
        last = line.glyphs[-1]
        if last.mark != g.mark or last.node != g.node or (last.source and g.source and last.source.item != g.source.item):
            return False
        size = max(last.size, g.size)
        gap = g.u - last.end
        rise = line.v - g.v
        same = abs(rise) <= 0.03 * size
        if last.char + g.char in ("LA", "AT", "TE", "EX") and abs(rise) < 0.35 * size and -0.6 * size < gap < 0:
            # The letters of the TeX logos stay within their word.
            g.shift = 0.0 if same else rise
            line.glyphs.append(g)
            return True
        script = not same and 0.05 * size < abs(rise) < 0.8 * size
        shift = g.shift
        if script and all(k.size < 0.85 * g.size for k in line.glyphs) and gap > -0.1 * size:
            # The line began with a raised mark. Measure from the real baseline.
            for k in line.glyphs:
                k.shift = k.shift or g.v - k.v
            line.v, same = g.v, True
        elif script:
            if g.size > 0.86 * line.size or (gap > 0.35 * g.size and not room(last, g)):
                return False
            shift = rise
        elif not same:
            return False
        # A closing mark and an opening bracket each give up half of their width.
        tight = last.char in "、。，．・」』）］｝〉》】〕" and g.char in "「『（［｛〈《【〔"
        if gap < (-1.12 if tight else -0.62) * size or (gap < -0.2 * size and not (last.cjk or g.cjk)):
            return False
        limit = 1.6 * size
        inner = room(last, g)
        if gap > 0.35 * size and (hole := self.hole(line, last.end, g.u, holes)):
            line.glyphs.append(hole)
        elif gap - inner > limit or self.covered(line, last.index, g.index) or (gap > 0.3 * size and not inner and self.parted(line, g)):
            return False
        else:
            narrow = 0.29 if last.cjk != g.cjk else 0.45 if last.cjk else 0.14
            if last.char == " ":
                last.room = inner
            elif g.char == " " and inner:
                g.u, g.room = last.end, inner  # the letters before keep their spacing
            if gap - inner > narrow * size and last.char != " " and g.char != " ":
                space = Glyph(" ", last.end, line.v, last.size, 0, last.face, last.color, last.alpha,
                              last.slant, last.pen, last.index, last.link if last.link == g.link else None)  # fmt: skip
                space.natural = self.advance(space, vertical)
                space.end, space.source, space.mark, space.room = g.u, last.source, last.mark, inner
                line.glyphs.append(space)
        g.shift = shift
        line.glyphs.append(g)
        return True

    def hole(self, line, start, end, holes):
        """Room for formulas standing between two words."""
        boxes = []
        found = []
        for _, tag, box, number in holes:
            if tag != line.tag or line.vertical or line.angle:
                continue
            l, t, r, b = box
            if t - 2 < line.v and b > line.v - line.size and l > start - line.size and r < end + line.size:
                boxes.append(box)
                found.append((number, l, r))
        size = line.size
        if not boxes:
            return None
        around = [self.around(n, l, r) for n, l, r in found]
        if min(l for l, _ in around) - start > size or end - max(r for _, r in around) > size:
            return None
        last = line.glyphs[-1]
        gap = Glyph(" ", start, line.v, last.size, 0, last.face, last.color, last.alpha, index=last.index, hole=True)
        gap.natural, gap.source = self.advance(gap), last.source
        gap.end = end
        gap.math = self.within(found)
        return gap

    def around(self, number, l, r):
        """The edges of a formula, or those of the frame in which it stands."""
        frames = self.framed.get(number, ())
        return min([l, *(f.left for f in frames)]), max([r, *(f.right for f in frames)])

    def within(self, found):
        """All formulas of a hole go into the paragraph, or none."""
        if any(n not in self.inline or n in self.placed for n, *_ in found):
            return ()
        self.placed.update(n for n, *_ in found)
        return tuple(sorted({(n, l, r, self.inline[n][1]) for n, l, r in found}, key=lambda f: f[1]))

    def lead(self, line, holes):
        first = line.glyphs[0]
        for _, tag, (l, t, r, b), number in holes:
            if (
                tag == line.tag and not line.angle and not line.vertical
                and -0.2 * first.size < first.u - self.around(number, l, r)[1] < 0.6 * first.size
                and t - 2 < line.v and b > line.v - 0.9 * first.size
            ):  # fmt: skip
                gap = Glyph(" ", l, line.v, first.size, 0, first.face, first.color, first.alpha, index=first.index, hole=True)
                gap.natural, gap.source, gap.frames = self.advance(gap), first.source, self.framed.get(number, ())
                gap.end = first.u
                gap.math = self.within([(number, l, r)])
                line.glyphs.insert(0, gap)
                return

    def indent(self, line):
        """A line that begins with a frame begins at its edge, with a space for the room in it."""
        first = line.glyphs[0]
        edge = min((f.left for f in first.frames), default=first.u)
        if first.hole:
            first.u = min(first.u, edge)
        elif first.u - edge > max(0.045 * first.size, 0.12):
            space = replace(first, char=first.face.indent, u=edge, end=first.u, room=first.u - edge, link=None)
            line.glyphs.insert(0, space)

    @staticmethod
    def pad(para):
        """Give the spaces of indent() their form."""
        for i, line in enumerate(para.lines):
            space = line.glyphs[0]
            if space.char not in INDENTS:
                continue
            if i == 0:
                space.char, space.natural = " ", space.face.width(" ") * space.size
                continue
            # Where a line wraps, only this space stays, and not every program can change its width except by its size.
            width, full = space.end - space.u, space.face.width(space.char) * space.size
            count = math.ceil(width / full - 0.02)
            step = width / count
            space.size *= step / full
            space.natural = step
            line.glyphs[:1] = [replace(space, u=space.u + k * step, end=space.u + (k + 1) * step) for k in range(count)]

    def trail(self, line, holes):
        while line.glyphs[-1].char == " " and not line.glyphs[-1].hole and len(line.glyphs) > 1:
            line.glyphs.pop()
        last = line.glyphs[-1]
        for _, tag, (l, t, r, b), number in holes:
            if number in self.placed:
                continue
            if (
                tag == line.tag and not line.angle and not line.vertical and not last.hole
                and -0.2 * last.size < self.around(number, l, r)[0] - last.end < 0.6 * last.size
                and t - 2 < line.v and b > line.v - 0.9 * last.size
            ):  # fmt: skip
                gap = Glyph(" ", last.end, line.v, last.size, 0, last.face, last.color, last.alpha, index=last.index, hole=True)
                gap.natural, gap.source, gap.frames = self.advance(gap), last.source, self.framed.get(number, ())
                gap.end = r
                gap.math = self.within([(number, l, r)])
                line.glyphs.append(gap)
                return

    def parted(self, line, g):
        """Whether the next letter stands in another node than the line so far."""
        if line.tag[1] is None or line.vertical or line.angle:
            return False
        near = [op for op in self.ops[max(0, line.first - 12) : g.index] if isinstance(op, Drawing) and op.figure == line.tag[1]]
        level = line.v - 0.3 * line.size
        boxes = [(l, r) for l, t, r, b in (op.box for op in near) if t < level < b]
        own = [r for l, r in boxes if l < line.u0 + 1 and line.glyphs[-1].end - 1 < r < g.u + 1]
        return any(end < l + 1 and l < g.u + 1 < r for end in own for l, r in boxes)

    def covered(self, line, start, end):
        """Text must not move above something painted over its first half."""
        if end - start < 2:
            return False
        l, t, r, b = line.box
        points = [back(line.angle, line.vertical, u, v) for u in (l, r) for v in (t, b)]
        xs, ys = zip(*points)
        area = min(xs) + 0.5, min(ys) + 0.5, max(xs) - 0.5, max(ys) - 0.5
        for op in self.ops[start + 1 : end]:
            if isinstance(op, Text) or id(op) in self.behind:
                continue
            box = op.box
            if min(box[2] - box[0], box[3] - box[1]) > 0.2 * line.size and overlap(area, box) > 0.04 * line.size**2:
                return True
        return False

    def lift(self, mark, rise):
        """Bullets have no baseline of their own, and PowerPoint paints ▶ as an emoji."""
        other = EMOJI.get(mark.char)
        if rise or other:
            face = self.fonts.dress(mark.face, f"Bullet {rise}")
            if other:
                for table in (face.widths, face.glyphs):
                    if mark.char in table:
                        table[other] = table[mark.char]
                mark.char = other
            mark.face = face

    # ---- blocks --------------------------------------------------------
    def cells(self, lines):
        """Split table rows at gaps that line up with a neighbouring row."""
        gaps = []
        for n, line in enumerate(lines):
            for i, g in enumerate(line.glyphs):
                if g.char == " " and not g.hole and i and g.end - g.u - g.room > 0.85 * line.size:
                    gaps.append((n, i, g.u, g.end))
        cuts = {}
        for n, line in enumerate(lines):
            for i, g in enumerate(line.glyphs[1:-1], 1):
                # A navigation entry beside a number: linking the whole box adds no underline.
                if g.char == " " and not g.hole and g.end - g.u - g.room > 0.5 * line.size:
                    if line.glyphs[i - 1].link != line.glyphs[i + 1].link:
                        cuts.setdefault(n, []).append(i)
        for n, i, u0, u1 in gaps:
            line = lines[n]
            for m, _, a, b in gaps:
                other = lines[m]
                if (
                    m != n and other.angle == line.angle and other.vertical == line.vertical
                    and 0.5 * line.size < abs(other.v - line.v) < 6 * line.size
                    and min(u1, b) - max(u0, a) > 0.45 * line.size
                ):  # fmt: skip
                    cuts.setdefault(n, []).append(i)
                    break
        result = []
        for n, line in enumerate(lines):
            start = 0
            for i in [*sorted(set(cuts.get(n, []))), len(line.glyphs)]:
                if part := line.glyphs[start:i]:
                    bullet = [] if start else line.bullet
                    result.append(Line(part, line.angle, line.vertical, line.tag, line.v, bullet))
                    if not start:
                        result[-1].begins, result[-1].hang = line.begins, line.hang
                start = i + 1
        return result

    def mark(self, line):
        """Separate a bullet or number typed in front of an item."""
        text = line.text
        head, _, rest = text.partition(" ")
        if line.vertical or line.starts or line.item or line.glyphs[0].hole or not (rest.strip() or line.glyphs[-1].math):
            return
        n = len(head)
        space = line.glyphs[n]
        if (space.hole and not space.math) or space.end - space.u < 0.2 * line.size:
            return
        kind = unicodedata.category(head) if n == 1 and not line.glyphs[0].shift and line.glyphs[0].face is not line.glyphs[-1].face else ""
        if kind == "No" and not space.hole:
            # A circled number: words before a tab, as no numbering of Office is sure to look like it.
            line.hang, line.begins, space.char = space.end, True, "\t"
        elif (n == 1 and head in BULLETS) or kind == "So" or (
            NUMBER.fullmatch(head) and head[-1] in ".)．）" and not re.match(r"[a-z]", rest) and len(head) < 5
        ):
            if head[0].isalpha() and head[-1] == "." and len(head) == 2 and head[0].isupper():
                return  # an initial such as "D. Knuth"
            line.bullet = line.glyphs[:n]
            if n == 1:
                self.lift(line.bullet[0], 0)
            if space.math:
                space.u = space.math[0][1]
            line.glyphs = line.glyphs[n + (not space.math) :]
            self.indent(line)

    def attach(self, block, line):
        prev = block.lines[-1]
        if prev.tag != line.tag or prev.vertical != line.vertical or abs(prev.angle - line.angle) > 0.1:
            return False
        first, follow = prev.glyphs[0], line.glyphs[0]
        if first.mark != follow.mark or first.node != follow.node or counters.restarts(block.lines, line):
            return False
        size = max(prev.size, line.size)
        step = line.v - prev.v
        # Items belong together, however far apart they are.
        listed = bool(prev.item and line.item) or (line.starts and any(k.starts for k in block.lines))
        limit = (6 if prev.item and line.item else 3) if listed else 2.1 if line.tag[1] is None else 1.5
        if not 0.8 * min(prev.size, line.size) < step <= limit * size:
            return False
        if min(prev.size, line.size) < 0.7 * size:
            return False
        if block.lines[0].v < self.head and prev.size > 1.12 * line.size and step > 1.15 * prev.size and prev.differs(line):
            return False
        l, _, r, _ = block.bounds
        if listed:
            if line.left > r + 4 * size or line.u1 < l:
                return False
        elif min(r, line.u1) - max(l, line.left) < 0.3 * min(r - l, line.u1 - line.left):
            return False
        if line.left < l - 6 * size or (len(line.text) < 3 and step > 1.5 * size and not line.vertical and not listed):
            return False
        for op in self.ops[prev.last + 1 : line.first]:
            if op.equation in self.equations and (isinstance(op, Text) or op.equation in self.placed) or id(op) in self.taken:
                continue
            if id(op) in self.behind:
                continue
            if op.mark is not None and line.item:
                continue  # the label of an item, however wide it is
            x0, y0, x1, y1 = op.box
            if line.angle or line.vertical:
                return False
            if min(x1 - x0, y1 - y0) < 0.2 * size and any(
                k.u0 - 2 <= x0 and x1 <= k.u1 + 2 and k.v <= (y0 + y1) / 2 <= k.v + 0.4 * size for k in (prev, line)
            ):
                continue
            tiny = max(x1 - x0, y1 - y0) < 1.7 * size and x1 <= line.u0 + 0.1 * size and x0 > line.u0 - 5 * size
            if not (tiny and y0 < line.v and y1 > line.v - 1.2 * size):
                return False
        return True

    def blocks(self):
        lines = self.cells(self.lines())
        blocks = []
        begun = set()
        for line in lines:
            if not line.source.paragraph or line.source.paragraph not in begun:
                # Within a paragraph that TeX has broken, a number is just a number.
                self.mark(line)
            begun.add(line.source.paragraph)
            for block in reversed(blocks[-4:] if line.glyphs[0].mark is not None else [b for b in blocks if not b.label][-4:]):
                if self.attach(block, line):
                    block.lines.append(line)
                    break
            else:
                blocks.append(Block([line]))
        result = []
        for block in blocks:
            self.dress(block)
            result.extend(self.compose(block))
        if not self.known:
            lists.rank(result)
        for block in result:
            lists.number(block.paragraphs, counters.options)
        return result

    def dress(self, block):
        glyphs = [g for line in block.lines for g in line.bullet + line.glyphs if not g.picture and g.char != "\t"]
        codes = {id(g.face) for g in glyphs if g.char == "\\" and not g.face.kind}
        codes -= {id(g.face) for g in glyphs if g.char == "¥"}
        for g in glyphs:
            if id(g.face) in codes:
                g.face = self.fonts.dress(g.face, "TeX")
            g.face.used.add(g.char)
        for line in block.lines:
            # The clickable area reaches a little beyond the words.
            for part in (line.glyphs, line.glyphs[::-1]):
                for g, follow in zip(part, part[1:]):
                    if g.char == " " and follow.link != g.link:
                        g.link = None

    # ---- paragraphs ----------------------------------------------------
    @staticmethod
    def trim(line):
        """TeX lets the empty half of 。 hang out of the measure."""
        last = line.glyphs[-1]
        return 0.5 * last.size if last.char in "、。，．」』）】〉》〕｝］" and last.natural > 0.99 * last.size else 0

    def alignment(self, lines):
        size = lines[0].size
        spread = lambda values: max(values) - min(values)
        lefts = [k.u0 for k in lines]
        if any(k.starts for k in lines) or len(lines) < 2 or spread(lefts) < 0.2 * size:
            return "l"
        if spread([(k.u0 + k.u1 - self.trim(k)) / 2 for k in lines]) < 0.15 * size:
            return "ctr"
        if min(spread([k.u1 for k in lines]), spread([k.u1 - self.trim(k) for k in lines])) < 0.12 * size:
            # A first-line indent on a justified paragraph is not flush right.
            if len(lines) > 2 and spread(lefts[1:]) < 0.2 * size:
                return "l"
            return "r"
        return "l"

    def edge(self, lines):
        """Right edge of text set flush on both sides, else None."""
        gaps, spaces = [], []
        for line in lines:
            pairs = list(zip(line.glyphs, line.glyphs[1:]))
            tight = [b.u - a.u - a.natural for a, b in pairs if a.cjk and b.cjk and not {a.char, b.char} & (CLOSING | OPENING)]
            words = [b.u - a.u - a.room for a, b in pairs if a.char == " " and not a.hole]
            gaps += [sorted(tight)[len(tight) // 2]] if len(tight) > 3 else []
            spaces += [sorted(words)[len(words) // 2]] if len(words) > 2 else []
        size = lines[0].size
        if not any(len(x) > 1 and max(x) - min(x) > limit * size for x, limit in ((gaps, 0.004), (spaces, 0.02))):
            return None
        ends = [(k.u1, k.u1 - self.trim(k)) for k in lines]
        near = lambda value: sum(min(abs(e - value) for e in pair) < 0.04 * size for pair in ends)
        best = max((e for pair in ends for e in pair), key=near)
        return best if near(best) > 1 else None

    def compose(self, block):
        """Paragraph breaks, spacing and the width at which Office wraps alike."""
        lines = block.lines
        align = self.alignment(lines)
        if align in ("ctr", "r") and not block.vertical:
            for line in lines:
                line.glyphs[-1].end -= self.trim(line)
        steps = [b.v - a.v for a, b in zip(lines, lines[1:])]
        base = {}
        for a, step in zip(lines, steps):
            key = round(a.size, 1)
            base[key] = min(base.get(key, 1e9), step)
        right = max(k.u1 for k in lines)
        widest = max(k.width for k in lines)
        edge = self.edge(lines) if align == "l" else None
        paragraphs = [Paragraph([lines[0]], align)]
        edges = [k.body for k in lines if k.starts]
        for prev, line, step in zip(lines, lines[1:], steps):
            para = paragraphs[-1]
            size = prev.size
            gap = 0 if prev.glyphs[-1].cjk or line.glyphs[0].cjk else 0.25 * size
            room = prev.width + gap + line.unit()
            fits = room <= widest - 0.05 * size if align != "l" else prev.u0 + room <= right - 0.05 * size
            usual = base[round(size, 1)]
            told = self.told(para, prev, line, edges)
            start = told if told is not None else (
                line.starts
                or line.differs(prev)
                # Entries of a table of contents lead to different places.
                or None not in (prev.link, line.link) and prev.link != line.link
                or not (WORDS.search(prev.text) or WORDS.search(line.text))
                # The lines of a program are what they are, however well they would fit.
                or all(k.code for k in para.lines)
                or step > min(1.75 * size, max(1.06 * usual, usual + 0.4))
                or (len(para.lines) > 1 and abs(step - (prev.v - para.lines[-2].v)) > 0.04 * size + 0.3)
                or fits
                or (
                    # The first short line below full ones ends a justified paragraph.
                    edge is not None
                    and len(para.lines) > 1
                    and prev.u1 < edge - 0.12 * size
                    and all(k.u1 > edge - 0.04 * size for k in para.lines[:-1])
                )
            )
            if told is None and not start and align == "l":
                body = para.lines[1].u0 if len(para.lines) > 1 else None
                if body is not None:
                    start = abs(line.u0 - body) > 0.55 * size
                else:
                    start = line.u0 - prev.body > 0.55 * size or prev.u0 - line.u0 > 4 * size
            if start:
                paragraphs.append(Paragraph([line], align))
            else:
                para.lines.append(line)
        for para in paragraphs:
            self.settle_label(para)
            para.level = 0 if block.label else min(8, max(0, para.lines[0].source.level - 1))
        # Exact spacing: baselines must be reachable from the previous ones.
        result, group = [], []
        for para in paragraphs:
            rows = para.lines
            if len(rows) > 1:
                para.leading = (rows[-1].v - rows[0].v) / (len(rows) - 1)
            else:
                usual = base.get(round(rows[0].size, 1), 1e9)
                para.leading = min(1.2 * rows[0].size, usual)
            if group:
                last = group[-1]
                step = rows[0].v - last.lines[-1].v
                para.before = step - (1 - RISE) * last.leading - RISE * para.leading
                if para.before < 0 and len(rows) == 1:
                    para.leading += para.before / RISE
                    para.before = 0
                if para.before < -0.1 or para.leading < 0.5 * rows[0].size:
                    result.append(group)
                    group = []
                    para.before = 0
            group.append(para)
        result.append(group)
        return [self.measure(group).settle(self.factor) for group in result]

    @staticmethod
    def told(para, prev, line, edges):
        """Whether a paragraph begins here, if the source or a bullet tells it."""
        a, b = prev.source, line.source
        if line.starts:
            return True
        if a.paragraph and b.paragraph:
            if a.paragraph != b.paragraph:
                return True
            if not a.item:
                return None
            # One spacing serves the whole paragraph. A tall formula can need its own.
            rows = [k.v for k in para.lines] + [line.v]
            pitch = (rows[-1] - rows[0]) / (len(rows) - 1)
            if pitch > 1.9 * max(line.size, prev.size):
                return True
            off = [v - rows[0] - n * pitch for n, v in enumerate(rows)]
            return max(off) - min(off) > 0.5 * line.size
        first = para.lines[0]
        if first.starts:
            return True if abs(line.u0 - first.body) > 0.3 * first.size else None
        if line.u0 < first.u0 - 0.3 * first.size and any(abs(first.u0 - edge) < 0.06 * first.size for edge in edges):
            return True  # an item without a label ends where the text goes back to the left
        return None

    def settle_label(self, para):
        """A label too wide for its column pushes the text to the right of the margin."""
        first = para.lines[0]
        if first.hang is None or len(para.lines) == 1 or abs(para.lines[1].u0 - first.hang) < 0.3 * first.size:
            return
        tab = next(g for g in first.glyphs if g.char == "\t")
        tab.char, first.hang = " ", None
        tab.natural = self.advance(tab)

    def measure(self, paragraphs):
        lines = [k for p in paragraphs for k in p.lines]
        block = Block(lines, paragraphs)
        for para in paragraphs:
            self.pad(para)
            ends = para.lines[0].glyphs[0], para.lines[-1].glyphs[-1]
            if ends[0].hole and not ends[0].math and len(para.lines) == 1 and len(para.lines[0].glyphs) > 1:
                para.lines[0].glyphs.pop(0)
            if ends[1].hole and not ends[1].math and len(para.lines[-1].glyphs) > 1:
                para.lines[-1].glyphs.pop()
        block.wrap = any(len(p.lines) > 1 for p in paragraphs)
        size = lines[0].size
        align = paragraphs[0].align
        if not block.wrap:
            self.release(paragraphs)
        block.left = left = min(k.left for k in lines)
        block.width = max(k.u1 for k in lines) - left
        if not block.wrap:
            # LibreOffice and others wrap a line that fills its box to the last point.
            natural = max(sum(g.natural for g in k.glyphs) for k in lines)
            room = max(0, natural - block.width) + ROOM[0] * block.width + ROOM[1] * size
            block.width += room
            block.left -= {"ctr": room / 2, "r": room}.get(align, 0)
            block.room = room if align == "l" else 0
            return block
        lo, hi = 0, math.inf
        for para in paragraphs:
            self.justify(para)
        self.release(paragraphs)
        for para in paragraphs:
            for i, line in enumerate(para.lines):
                margin = 0 if para.align != "l" and para.align != "just" else line.u0 - left
                lo = max(lo, margin + line.extent)
                if i + 1 < len(para.lines):
                    follow = para.lines[i + 1]
                    gap = 0 if line.glyphs[-1].cjk or follow.glyphs[0].cjk else 0.25 * size
                    hi = min(hi, margin + line.extent + gap + follow.unit(True))
        slack = 0.003 * lo + 0.25
        width = lo + slack
        if width < hi - slack:
            width = min(max(width, block.width + 0.04 * size), hi - slack)
            if all(p.align != "just" for p in paragraphs):
                width = max(width, min((lo + hi) / 2, 1.02 * width + 0.15 * size))
        block.width = width
        for para in paragraphs:
            for i, (line, follow) in enumerate(zip(para.lines, para.lines[1:])):
                if line.source.part != follow.source.part or (follow.glyphs[0].char in INDENTS and line.glyphs[-1].cjk):
                    # Between two kanji, such a space can keep the lines together.
                    para.breaks.add(i)
                margin = 0 if para.align not in ("l", "just") else line.u0 - left
                gap = 0 if line.glyphs[-1].cjk or follow.glyphs[0].cjk else 0.25 * size
                if margin + line.extent + gap + follow.unit(True) <= width + slack / 2:
                    para.breaks.add(i)
        if align == "ctr":
            middle = sum((k.u0 + k.u1) / 2 for k in lines) / len(lines)
            block.left = middle - width / 2
        elif align == "r":
            block.left = max(k.u1 for k in lines) - width
        return block

    @staticmethod
    def release(paragraphs):
        """Behind the last word of a line, the room in its frame only matters where the end of the line has its place."""
        lines = [k for p in paragraphs for k in p.lines]
        if len(lines) == 1 and not lines[0].bullet and lines[0].glyphs[0].room and not lines[0].glyphs[0].hole:
            lines[0].glyphs.pop(0)  # no other line begins at the edge of the frame
        for para in paragraphs:
            alone = len(lines) == 1 or para.align == "l"
            for line in para.lines if alone else para.lines[-1:] if para.align == "just" else ():
                last = line.glyphs[-1]
                if last.frames and not last.hole:
                    last.end = last.u + last.natural

    @staticmethod
    def justify(para):
        """Flush on both sides: let PowerPoint justify after an edit too."""
        rows = para.lines
        if para.align != "l" or len(rows) < 3 or any(k.vertical for k in rows):
            return
        ends = [k.u1 for k in rows[:-1]]
        if max(ends) - min(ends) < 0.06 * rows[0].size:
            para.align = "just"


# ---- DrawingML ---------------------------------------------------------
def spacing(glyphs, tolerance):
    """Fewest pieces whose uniform letter spacing keeps every glyph in place."""
    pieces = []
    start = 0
    while start < len(glyphs):
        low, high = -math.inf, math.inf
        drift, best, chosen = 0.0, start + 1, 0.0
        origin = glyphs[start].u
        natural = 0.0
        for j in range(start, len(glyphs)):
            g = glyphs[j]
            natural += g.natural
            drift = (g.end - origin) - natural
            count = j - start + 1
            if g.char == " " and count > 1 and abs(g.end - g.u - g.natural) > 4 * tolerance:
                break
            a, b = (drift - tolerance) / count, (drift + tolerance) / count
            if max(low, a) > min(high, b) and count > 1:
                break
            low, high = (max(low, a), min(high, b)) if count > 1 else (a, b)
            best = j + 1
            chosen = 0.0 if low <= 0 <= high else (low + high) / 2
        if best == start + 1:
            chosen = glyphs[start].end - glyphs[start].u - glyphs[start].natural
            if abs(chosen) <= tolerance:
                chosen = 0.0
        pieces.append((glyphs[start:best], chosen))
        start = best
    return pieces


def runs(line, tolerance):
    """(style, text, letter spacing) with every glyph near its PDF position."""
    glyphs = line.glyphs
    for g, follow in zip(glyphs, glyphs[1:]):
        g.end = follow.u
    result = []
    drift = 0.0
    for _, part in groupby(glyphs, key=lambda g: (g.style, g.hole)):
        part = list(part)
        # A correction left over from the previous style moves this one back.
        for piece, extra in spacing(part, tolerance):
            result.append([piece, "".join(g.char for g in piece), extra])
            drift += sum(g.end - g.u - g.natural - extra for g in piece)
            if abs(drift) > tolerance and len(piece) > 2:
                result[-1][2] += drift / len(piece)
                drift = 0.0
    return result


class Writer:
    def __init__(self, factor, origin=(0, 0), links=None, formula=None, fixed=False, picture=None):
        self.picture = picture  # (PNG data) → relationship of a picture bullet
        self.fixed = fixed  # break every line where TeX did
        self.formula = formula  # (number) → (Office Math object, width in page units or None)
        self.factor = factor  # slide points per page point
        self.origin = origin
        self.links = links or (lambda number, owner: None)
        self.written = {}  # a:p → (block, paragraph), to recognise the letters on another page

    def emu(self, value):
        return round(value * self.factor * 12700)

    def points(self, value, low=0, high=158400):
        return min(high, max(low, round(value * self.factor * 100)))

    def properties(self, tag, owner, g, text, extra=0.0, link=True):
        size = g.size * (1.5 if g.shift else 1)
        rpr = add(
            owner,
            tag,
            lang="ja-JP" if CJK.search(text) else "en-US",
            sz=self.points(size, 100, 400000),
            b=int(g.face.bold),
            i=int(g.face.italic or g.slant),
            kern=0,
            spc=round(extra * self.factor * 100) or None,
            baseline=round(100000 * g.shift / size) if g.shift else None,
        )
        if rpr.get("lang") == "ja-JP":
            rpr.set("altLang", "en-US")
        if g.pen is not None:
            ln = add(rpr, "a:ln", w=max(1, self.emu(g.pen)))
            self.solid(ln, g)
            add(rpr, "a:noFill")
        else:
            self.solid(rpr, g)
        name = typeface(g.face)
        for script in ("a:latin", "a:ea", "a:cs"):
            add(rpr, script, typeface=name)
        if link and g.link is not None:
            self.links(g.link, rpr)
        return rpr

    @staticmethod
    def solid(owner, g):
        color = add(add(owner, "a:solidFill"), "a:srgbClr", val=g.color)
        if g.alpha < 0.9995:
            add(color, "a:alpha", val=round(g.alpha * 100000))

    def frame(self, block):
        """Upper left corner, size and rotation in EMU."""
        if block.vertical:
            first = block.paragraphs[0]
            size = block.lines[0].size
            pitch = first.pitch / self.factor
            right = -(block.top + RISE * pitch) + pitch - 0.545 * size
            w, h = block.height, block.width
            x, y, rot = right - w, block.left, None
        else:
            w, h = block.width, block.height
            cx, cy = back(block.angle, False, block.left + w / 2, block.top + h / 2)
            x, y, rot = cx - w / 2, cy - h / 2, round(block.angle * 60000) % 21600000 or None
        return (
            self.emu(x) + self.origin[0], self.emu(y) + self.origin[1],
            max(1, self.emu(w)), max(1, self.emu(h)), rot,
        )  # fmt: skip

    def shape(self, block, ident, name, holder=None):
        """holder: the attributes of a placeholder, for the title and the running text."""
        from lxml import etree as ET

        sp = ET.Element(q("sp"))
        nv = add(sp, "nvSpPr")
        add(nv, "cNvPr", id=ident, name=name)
        add(nv, "cNvSpPr", **({} if holder else {"txBox": 1}))
        nvpr = add(nv, "nvPr")
        if holder:
            add(nvpr, "ph", **holder)
        props = add(sp, "spPr")
        x, y, w, h, rot = self.frame(block)
        xf = add(props, "a:xfrm", rot=rot)
        add(xf, "a:off", x=x, y=y)
        add(xf, "a:ext", cx=w, cy=h)
        add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
        add(props, "a:noFill")
        add(add(props, "a:ln"), "a:noFill")
        body = add(sp, "txBody")
        bpr = add(
            body, "a:bodyPr", vert="eaVert" if block.vertical else "horz",
            wrap="square" if block.wrap else "none", lIns=0, tIns=0, rIns=0, bIns=0,
            numCol=1, rtlCol=0, anchor="t", anchorCtr=0,
        )  # fmt: skip
        add(bpr, "a:spAutoFit")
        add(body, "a:lstStyle")
        for para in block.paragraphs:
            self.paragraph(body, block, para)
        return sp

    def paragraph(self, body, block, para):
        node = add(body, "a:p")
        self.written[node] = block, para
        first = para.lines[0]
        margin = indent = 0
        if para.align in ("l", "just"):
            rest = para.lines[1].u0 if len(para.lines) > 1 else first.body
            margin = max(0, rest - block.left)
            indent = (first.bullet[0].u if first.bullet else first.u0) - block.left - margin
            if first.bullet and len(para.lines) == 1:
                margin = first.u0 - block.left
                indent = first.bullet[0].u - first.u0
        ppr = add(
            node, "a:pPr", marL=self.emu(margin), lvl=para.level or None, indent=self.emu(indent) if abs(indent) > 0.05 else 0,
            algn=para.align, defTabSz=914400, eaLnBrk=1, latinLnBrk=0, hangingPunct=0,
        )  # fmt: skip
        add(add(ppr, "a:lnSpc"), "a:spcPts", val=para.pitch * 100)
        add(add(ppr, "a:spcBef"), "a:spcPts", val=para.gap * 100)
        add(add(ppr, "a:spcAft"), "a:spcPts", val=0)
        self.bullet(ppr, first, para.number)
        if first.hang is not None:
            add(add(ppr, "a:tabLst"), "a:tab", pos=self.emu(margin), algn="l")
        size = first.size
        parts, insets = [], {}
        for i, line in enumerate(para.lines):
            line.extent  # noqa: B018 - computes the pieces once
            debt = 0
            if self.formula:
                for g in line.glyphs:
                    if g.math:
                        insets[id(g)], rest = self.inset(g)
                        debt += rest
            # What the spaces beside a formula cannot absorb goes into the letters of a wrapped line.
            count = sum(not g.hole for g in line.glyphs)
            track = min(max(-debt / count, -0.03 * size), 0.03 * size) if count > 4 and len(para.lines) > 1 else 0
            for piece, text, extra in line.pieces:
                parts.append([piece[0], text, extra + track * (not piece[0].hole), piece[0].style, piece[0].hole])
            if i + 1 < len(para.lines):
                last, follow = line.glyphs[-1], next(g for g in para.lines[i + 1].glyphs if g.char not in INDENTS)
                if i in para.breaks or self.fixed:
                    parts.append([last, None, 0, None, False])
                elif last.math and self.formula and not follow.cjk:
                    # Without a space, the formula and the next word would be one word.
                    parts.append([follow if not follow.hole else first.glyphs[0], " ", 0, follow.style, False])
                elif not (last.cjk or follow.cjk) and last.char not in "-‐ ":
                    parts[-1][1] += " "
        merged = []
        for part in parts:
            old = merged[-1] if merged else None
            step = 0.004 * size
            if old and part[1] and old[1] and old[3] == part[3] and not (old[4] or part[4]) and abs(old[2] - part[2]) < step:
                old[1] += part[1]
            else:
                merged.append(part)
        for g, text, extra, _, _ in merged:
            if text is None:
                self.properties("a:rPr", add(node, "a:br"), g, "", link=False)
                continue
            if g.math and self.formula:
                for gap, shape in insets[id(g)]:
                    if gap:
                        self.space(node, g, gap)
                    if shape is not None:
                        add(node, "a14:m").append(shape)
                continue
            run = add(node, "a:r")
            self.properties("a:rPr", run, g, text, extra)
            add(run, "a:t").text = text
        zone = node.find(q("a14:m"))
        if zone is not None and node.find(q("a:r")) is None:
            # Alone in its paragraph, a formula would be set in display style.
            run = add(node, "a:r")
            self.properties("a:rPr", run, first.glyphs[0], "")
            add(run, "a:t").text = "\u200b"
            zone.addprevious(run)
        self.properties("a:endParaRPr", node, para.lines[-1].glyphs[-1], "", link=False)
        if para.number and first.bullet[0].count:
            self.counted(node, first)

    def counted(self, node, line):
        """Give a painted number its typeface.

        PowerPoint ignores the font of the bullet here. It takes that of the first
        text, and for ① the one for East Asian letters.
        """
        name = typeface(line.bullet[0].face)
        runs = node.findall(q("a:r"))
        if len(runs) == len(node) - 2 and all(run.findtext(q("a:t")).isascii() for run in runs):
            # Nothing else needs that font here, and an item added behind this one inherits it.
            for props in (*(run.find(q("a:rPr")) for run in runs), node.find(q("a:endParaRPr"))):
                props.find(q("a:ea")).set("typeface", name)
            if {runs[0].find(q("a:rPr")).get(key) for key in "bi"} == {"0"}:
                return
        # An empty text in front, neither bold nor slanted
        run = ET.Element(q("a:r"))
        node.insert(1, run)
        props = self.properties("a:rPr", run, line.glyphs[0], "", link=False)
        props.set("b", "0")
        props.set("i", "0")
        props.find(q("a:ea")).set("typeface", name)
        add(run, "a:t").text = "\u200b"

    def inset(self, g):
        """Formulas and the spaces beside them, which absorb most of the change of font."""
        least = 0.12 * g.size
        edges = [g.u, *(x for _, left, right, _ in g.math for x in (left, right)), g.end]
        gaps = [b - a if b - a > least else 0 for a, b in zip(edges[::2], edges[1::2])]
        found = [self.formula(number) for number, *_ in g.math]
        debt = sum(0 if width is None else width - (right - left) for (_, width), (_, left, right, _) in zip(found, g.math))
        share = debt / max(1, sum(map(bool, gaps)))
        used = [gap and min(max(gap - share, 0.75 * min(gap, g.natural)), max(gap, 1.25 * g.natural)) for gap in gaps]
        return [*zip(used, [shape for shape, _ in found] + [None])], debt - sum(gaps) + sum(used)

    def space(self, node, g, width):
        run = add(node, "a:r")
        self.properties("a:rPr", run, g, " ", width - g.natural)
        add(run, "a:t").text = " "

    def bullet(self, ppr, line, number=None):
        if not line.bullet or (line.bullet[0].picture and not self.picture):
            add(ppr, "a:buNone")
            return
        g = line.bullet[0]
        size = line.glyphs[0].size
        if g.picture:
            add(ppr, "a:buSzPct", val=round(100000 * g.share))
            add(add(ppr, "a:buBlip"), "a:blip", **{"r:embed": self.picture(g.picture)})
            return
        color = add(add(ppr, "a:buClr"), "a:srgbClr", val=g.color)
        if g.alpha < 0.9995:
            add(color, "a:alpha", val=round(g.alpha * 100000))
        add(ppr, "a:buSzPct", val=min(400000, max(25000, round(100000 * g.size / size))))
        add(ppr, "a:buFont", typeface=typeface(g.face))
        if number:
            kind, start = number
            add(ppr, "a:buAutoNum", type=kind, startAt=start if start != 1 else None)
            return
        add(ppr, "a:buChar", char="".join(k.char for k in line.bullet))


def enclosing(block, drawings):
    """Centre a label in its frame so that it stays there when edited."""
    if block.wrap or block.vertical or block.angle or len(block.paragraphs) != 1 or block.lines[0].starts:
        return
    l, t, r, b = block.bounds
    middle = (l + r) / 2
    best = None
    for box in drawings:
        if box[0] <= l + 0.5 and box[2] >= r - 0.5 and box[1] <= t + 1 and box[3] >= b - 1:
            area = (box[2] - box[0]) * (box[3] - box[1])
            if best is None or area < best[0]:
                best = area, box
    if best and abs((best[1][0] + best[1][2]) / 2 - middle) < 0.06 * block.lines[0].size + 0.3:
        block.paragraphs[0].align = "ctr"
        block.left -= block.room / 2
        block.room = 0

