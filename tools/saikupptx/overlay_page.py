"""What the pages of one beamer frame show, comparable between them.

A letter is the same on two pages if it looks the same at the same place,
whatever box it was put into. A drawing is the same if everything but its
name and number is the same.
"""

import re
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO

import numpy as np
from lxml import etree as ET
from PIL import Image

from .common import NS, q
from .flow import back
from .fonts import typeface
from .masters import Grid, bounds

EMU = 12700
R = "{" + NS["r"] + "}"
NEAR = 1270  # a tenth of a point: the same place
JITTER = 0.0025  # of the width: a drawing whose bounding box grew by the width of a pen
KIND = re.compile(r"^(?:TeX|Math|Vertical|Bullet \S+) ")
INK = {q("a:" + name) for name in ("solidFill", "gradFill", "blipFill", "pattFill", "grpFill")}
BORDERS = {q("a:" + name) for name in ("lnL", "lnR", "lnT", "lnB", "lnTlToBr", "lnBlToTr")}


class Unsure(ValueError):
    """One slide would not show what the pages show."""


# Whatever a page holds that nobody thought of: its frame stays as many slides as it has pages.
ERRORS = (ValueError, LookupError, AttributeError, TypeError, ArithmeticError)


@dataclass(eq=False)
class Para:
    """A paragraph as it was written, with the letters that it shows."""

    node: object
    block: object
    source: object
    glyphs: list  # (line, index in the line or -1 for a bullet, look, colour, u, v)
    tone: str | None  # the one colour of all of it

    @property
    def content(self):
        return tuple(look for _, _, look, *_ in self.glyphs)


@dataclass(eq=False)
class Row:
    """A row of a table."""

    index: int
    top: int
    look: str
    blank: bool
    paras: list


@dataclass(eq=False)
class Part:
    """One object of a page."""

    step: int
    node: object
    kind: str  # opaque, text, table, group
    look: str = ""  # everything but the place and the letters
    spot: tuple = (0, 0)
    box: tuple = None
    links: tuple = ()
    paras: list = field(default_factory=list)
    rows: list = field(default_factory=list)
    children: list = field(default_factory=list)
    figure: int | None = None
    shift: tuple = (0, 0)  # from the common frame of reference to this page
    motion: tuple = (0, 0)  # the visible part of it
    order: int = 0
    linked: object = None

    @property
    def body(self):
        return choice(self.node)

    @property
    def leaves(self):
        return [leaf for child in self.children for leaf in child.leaves] if self.children else [self]

    def move(self, shift, motion):
        for part in [self, *self.children]:
            part.shift, part.motion = shift, motion
        for child in self.children:
            child.move(shift, motion)


def choice(node):
    return node.find(q("mc:Choice"))[0] if node.tag == q("mc:AlternateContent") else node


def doubles(node):
    """The shape, and its double for programs that do not know native formulas."""
    return [branch[0] for branch in node] if node.tag == q("mc:AlternateContent") else [node]


def look(glyph, picture=None):
    face = glyph.face
    return (
        glyph.char, KIND.sub("", typeface(face)), face.bold, bool(face.italic or glyph.slant), round(glyph.size, 2),
        round(glyph.alpha, 2), bool(glyph.pen), picture,
    )  # fmt: skip


class Reader:
    """Objects of the slides of one frame, comparable between its pages."""

    def __init__(self, home, slides):
        self.home = home  # slide part → frame
        self.bullets, self.painted = {}, []  # PNG data → number, and what each number looks like
        self.slides = slides
        self.grid = Grid()

    def snap(self, value):
        return self.grid.snap(round(value))

    def page(self, step, slide, composer, frame):
        self.step, self.part, self.frame, self.composer = step, slide.part, frame, composer
        if composer is None:
            raise Unsure("a picture of the page")
        self.scale = composer.factor * EMU
        self.written = composer.writer.written
        parts = [self.read(node) for node in slide._element.find("p:cSld/p:spTree", NS)[2:]]
        return [part for part in parts if part is not None]

    def read(self, node):
        body = choice(node)
        props = body.find("*/" + q("p:cNvPr"))
        box = bounds(node)
        if props is None or box is None:
            raise Unsure("object without a place")
        named = (props.get("name") or "").startswith("!!")
        part = Part(self.step, node, "opaque", spot=box[:2], box=box, links=self.links(body))
        if body.tag == q("grpSp") and not named and props.find(q("a:hlinkClick")) is None and flat(body):
            part.kind = "group"
            part.children = [self.read(child) for child in body[2:] if ET.QName(child).localname != "extLst"]
            return part
        paras = [self.para(p) for p in body.iter(q("a:p"))] if not named else [None]
        if body.tag == q("graphicFrame") and (table := body.find(".//" + q("a:tbl"))) is not None and None not in paras:
            part.kind = "table"
            part.look = " ".join(str(self.snap(int(c.get("w")))) for c in table.find(q("a:tblGrid")))
            self.rows(part, table)
            return part
        if body.tag == q("sp") and paras and None not in paras:
            part.kind, part.paras = "text", paras
            props = body.find(q("spPr"))
            inked = any(child.tag in INK for child in props) or body.find(q("p:style")) is not None
            line = props.find(q("a:ln"))
            inked = inked or (line is not None and any(child.tag in INK for child in line))
            part.look = self.shape(body, words=False) if inked else ""
            return part
        part.look = self.shape(body) + ("" if not named else props.get("name"))
        return part

    def para(self, node):
        """None if somebody else wrote it, unless it is empty."""
        if node not in self.written:
            return None if any(child.tag not in (q("a:pPr"), q("a:endParaRPr")) for child in node) else Para(node, None, None, [], None)
        block, source = self.written[node]
        glyphs, tones = [], set()
        # Whether Font Color reaches a bullet with a colour of its own is not certain.
        plain = not any(ET.QName(n).localname in ("buChar", "buAutoNum", "buBlip") for n in node.iterfind("a:pPr/*", NS))
        for n, line in enumerate(source.lines):
            for i, g in [*((-1, g) for g in line.bullet), *enumerate(line.glyphs)]:
                if g.math:
                    plain = False
                    for number, left, *_ in g.math:
                        item = self.composer.formula_of[number]
                        glyphs.append((n, i, ("$", item["body"]), self.composer.appearance(item)[1], left * self.scale, line.v * self.scale))
                elif not (g.hole or g.char.isspace()):
                    tones.add(g.color)
                    plain = plain and g.alpha > 0.9995 and g.pen is None
                    glyphs.append((n, i, look(g, self.bullet(g)), g.color, g.u * self.scale, g.v * self.scale))
        return Para(node, block, source, glyphs, tones.pop() if plain and len(tones) == 1 else None)

    def bullet(self, glyph):
        """The number of a painted bullet. Rendered at another place it has the same looks, but other bytes."""
        data = getattr(glyph, "picture", None)
        if data is None:
            return None
        if data not in self.bullets:
            small = np.asarray(Image.open(BytesIO(data)).convert("RGBA").resize((24, 24), Image.Resampling.BOX), dtype=float)
            small = small * np.append(small[..., 3:].repeat(3, 2) / 255, np.ones((24, 24, 1)), 2)
            # Half a pixel makes a difference of 1.8, another number in the ball one of 7.
            known = (number for number, other in enumerate(self.painted) if abs(small - other).mean() < 2)
            self.bullets[data] = next(known, len(self.painted))
            if self.bullets[data] == len(self.painted):
                self.painted.append(small)
        return self.bullets[data]

    def rows(self, part, table):
        top = part.spot[1]
        for index, tr in enumerate(table.iter(q("a:tr"))):
            cells, bare = [], True
            for tc in tr.findall(q("a:tc")):
                props = tc.find(q("a:tcPr"))
                spans = [tc.get(k, "") for k in ("gridSpan", "rowSpan", "hMerge", "vMerge")]
                marks = []
                for child in props if props is not None else ():
                    seen = (
                        child.find(q("a:noFill")) is None and len(child) > 0 if child.tag in BORDERS
                        else child.tag in INK
                    )  # fmt: skip
                    if seen:
                        bare = False
                        marks.append(ET.tostring(child, method="c14n").decode())
                cells.append((spans, marks))
            paras = [self.para(p) for p in tr.iter(q("a:p"))]
            blank = bare and not any(p.glyphs for p in paras)
            part.rows.append(Row(index, top, digest(repr(cells)), blank, paras))
            top += int(tr.get("h"))

    def links(self, body):
        found = []
        for click in body.iter(q("a:hlinkClick")):
            rid = click.get(R + "id")
            if not rid:
                found.append(("action", click.get("action")))
                continue
            rel = self.part.rels[rid]
            if rel.is_external:
                found.append(("url", rel.target_ref))
            else:
                # A step to another page of the frame has no place of its own.
                frame = self.home.get(rel.target_part)
                found.append(None if frame == self.frame else ("frame", frame))
        return tuple(found)

    def shape(self, body, words=True):
        """Hash of an object without its place, names and connections."""
        copy = deepcopy(body)
        frame = next(copy.iter(q("a:xfrm"), q("p:xfrm")), None)
        side = 0
        if frame is not None:
            frame.remove(frame.find(q("a:off")))
            side = min(int(v) for v in frame.find(q("a:ext")).attrib.values())
        for node in list(copy.iter()):
            if node.tag == q("p:cNvPr"):
                for name in ("id", "name", "descr"):
                    node.attrib.pop(name, None)
                for ext in node.findall(q("a:extLst")):
                    node.remove(ext)
            elif node.tag in (q("a:hlinkClick"), q("a:stCxn"), q("a:endCxn")):
                node.getparent().remove(node)
                continue
            for name, value in node.attrib.items():
                if name in ("x", "y", "cx", "cy", "w", "h") and value.lstrip("-").isdigit():
                    node.set(name, str(self.snap(int(value))))
                elif name == "fmla" and re.fullmatch(r"val \d+", value):
                    # The radius of a corner is a share of the shorter side.
                    node.set(name, str(self.snap(round(int(value[4:]) * side / 100000))))
                elif name.startswith(R) and value:
                    rel = self.part.rels[value]
                    node.set(name, rel.target_ref if rel.is_external else sha256(rel.target_part.blob).hexdigest())
        if not words:
            for text in copy.findall(q("p:txBody")):
                copy.remove(text)
        return sha256(ET.tostring(copy, method="c14n")).hexdigest()

    # ---- comparison ----
    def ink(self, para, shift, colored=True):
        """The letters of a paragraph at their places."""
        dx, dy = shift
        if para.block is not None and (dx or dy):
            if para.block.vertical:
                dx, dy = dy, -dx
            elif para.block.angle:
                dx, dy = back(-para.block.angle, False, dx, dy)
        way = (para.block.vertical, round(para.block.angle, 1)) if para.block is not None else ()
        return frozenset(
            (mark, color if colored else None, way, self.snap(u - dx), self.snap(v - dy))
            for _, _, mark, color, u, v in para.glyphs
        )

    def key(self, part):
        """Equal for objects that look the same at the same place."""
        dx, dy = part.shift
        spot = self.snap(part.spot[0] - dx), self.snap(part.spot[1] - dy)
        if part.kind == "group":
            return ("group", tuple(self.key(child) for child in part.children))
        if part.kind == "text":
            ink = frozenset().union(*(self.ink(p, part.shift) for p in part.paras))
            return ("text", part.look, spot if part.look else None, ink, part.linked)
        if part.kind == "table":
            return ("table", part.look, spot[0], tuple(self.row(r, part) for r in part.rows if not r.blank), part.linked)
        return ("opaque", part.look, spot, part.linked)

    def row(self, row, part):
        ink = frozenset().union(*(self.ink(p, part.shift) for p in row.paras))
        return self.snap(row.top - part.shift[1]), row.look, ink


def digest(text):
    return sha256(text.encode()).hexdigest()


def flat(group):
    """The children have the coordinates of the slide."""
    frame = group.find("p:grpSpPr/a:xfrm", NS)
    if frame is None or set(frame.attrib) & {"rot", "flipH", "flipV"}:
        return False
    places = [tuple(frame.find(q("a:" + tag)).attrib.values()) for tag in ("off", "ext", "chOff", "chExt")]
    return places[0] == places[2] and places[1] == places[3]


# ---- movement between the pages ----------------------------------------
def atoms(part):
    """(what it is, where, weight) of everything that can be found again."""
    if part.kind == "group":
        for child in part.children:
            yield from atoms(child)
        return
    paras = part.paras or [p for row in part.rows for p in row.paras]
    for para in paras:
        rows = defaultdict(list)
        for n, _, mark, _, u, v in para.glyphs:
            rows[n].append((mark, u, v))
        for marks in rows.values():
            place = back(para.block.angle, para.block.vertical, *marks[0][1:])
            yield tuple(m for m, *_ in marks), place, len(marks)
    if not paras or part.look and part.kind == "text":
        yield part.look, part.spot, 2


def close(a, b, reach=NEAR):
    return abs(a[0] - b[0]) < reach and abs(a[1] - b[1]) < reach


def displacement(part, known, taken):
    """How far the part moved from an earlier page. None if it is new."""
    votes, total = Counter(), 0
    for what, spot, weight in atoms(part):
        places = known.get(what, ())
        if any(close(spot, place) for place in places):
            votes[0, 0] += weight
        elif places := [place for place in places if not any(close(place, t) for t in taken[what])]:
            for x, y in places:
                votes[spot[0] - x, spot[1] - y] += weight / len(places)
        else:
            continue
        total += weight
    if not votes:
        return None
    count = lambda d: sum(weight for other, weight in votes.items() if close(d, other))
    best = max(votes, key=lambda d: (count(d), d == (0, 0), votes[d]))
    return best if count(best) >= 0.6 * total else (0, 0)


def arrange(parts, known, width):
    """Give every object its shift. Centred frames move as a whole when a line is added."""
    limit = JITTER * width
    taken, weights = defaultdict(list), {}
    for part in parts:
        weights[part] = 0
        for what, spot, weight in atoms(part):
            taken[what].append(spot)
            weights[part] += weight
    moves = {part: displacement(part, known, taken) for part in parts}
    far = {part: m for part, m in moves.items() if m is not None and not close(m, (0, 0), limit)}
    pull = lambda m: sum(weights[part] for part, other in far.items() if close(m, other, limit))
    main = max(far.values(), key=pull, default=(0, 0))
    if pull(main) < 8:
        main = (0, 0)  # the bullet of one item looks like the bullet of the next
    old = [part for part, m in moves.items() if m is not None and part.box[2] - part.box[0] < width / 2]
    for part, move in moves.items():
        if move is None:
            # What is new goes with its neighbour.
            near = min(old, key=lambda other: apart(part.box, other.box), default=None)
            move = main if near in far and close(far[near], main, limit) else (0, 0)
        if close(move, main, limit) and main != (0, 0):
            part.move(move, main)
        elif close(move, (0, 0), limit):
            part.move(move, (0, 0))
        else:
            part.move((0, 0), (0, 0))


def apart(a, b):
    """The distance of two boxes."""
    return max(0, a[0] - b[2], b[0] - a[2]) + max(0, a[1] - b[3], b[1] - a[3])


def remember(parts, known):
    for part in parts:
        dx, dy = part.shift
        for what, (x, y), _ in atoms(part):
            x, y = x - dx, y - dy
            places = known.setdefault(what, [])
            if not any(close((x, y), place) for place in places):
                places.append((x, y))


def furniture(reader, slides, composers, around):
    """What the neighbours of a frame show too."""
    found = set()
    for n in around:
        try:
            parts = reader.page(0, slides[n], composers[n], None)
        except ERRORS:
            continue
        for leaf in (leaf for part in parts for leaf in part.leaves):
            for para in leaf.paras or [p for row in leaf.rows for p in row.paras]:
                found |= reader.ink(para, (0, 0), False)
            if leaf.kind == "opaque":
                found.add(reader.key(leaf))
    return found


def suits(reader, before, after, height, certain, neighbours):
    """Whether the two pages are steps of one picture rather than two pictures."""
    sides = []
    for parts in (before, after):
        lines, shapes = [], {}
        for part in parts:
            title = part.body.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None
            margin = title or part.box[3] < 0.12 * height or part.box[1] > 0.9 * height
            for leaf in part.leaves:
                for para in leaf.paras or [p for row in leaf.rows for p in row.paras]:
                    rows = defaultdict(list)
                    for glyph in para.glyphs:
                        rows[glyph[0]].append(glyph)
                    for glyphs in rows.values():
                        row = Para(para.node, para.block, para.source, glyphs, None)
                        lines.append((reader.ink(row, leaf.shift, False), row.content, margin))
            keys = frozenset(reader.key(leaf) for leaf in part.leaves if leaf.kind == "opaque")
            if keys:
                shapes[keys] = margin
        sides.append((lines, shapes))
    (lines, shapes), (others, follow) = sides
    ink, now = (frozenset().union(*(marks for marks, *_ in side)) for side in (lines, others))
    drawn, draws = (frozenset().union(*side) for side in (shapes, follow))
    gone = [content for marks, content, _ in lines if not marks & now]
    new = [content for marks, content, _ in others if not marks & ink]
    again = sum(len(content) for content in new if content in set(gone))
    if again > max(24, 0.12 * min(len(ink), len(now))):
        return False  # the page was set anew
    # The box around a few lines is made of several shapes.
    lost = len(gone) + sum(not keys & draws for keys in shapes) / 4
    fresh = len(new) + sum(not keys & drawn for keys in follow) / 4
    if certain and min(lost, fresh) < 4:
        return True
    common = neighbours()
    kept = sum(bool(marks & now) and not margin and not marks <= common for marks, _, margin in lines)
    kept += sum(bool(keys & draws) and not margin and not keys <= common for keys, margin in shapes.items())
    return kept > 0 and (min(lost, fresh) < 4 or kept >= 0.5 * min(lost, fresh))
