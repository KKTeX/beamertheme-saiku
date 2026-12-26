"""Assemble one editable slide from replayed PDF operators."""

import io
import math
import re
from collections import Counter
from copy import deepcopy

import pathops as sk
import pymupdf as pdf
from lxml import etree as ET
from PIL import Image
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from . import arrows, charts, connect, framed, inscribe, ruler, symbols
from .blend import blend
from .common import NS, add, q
from .curves import inside, rectangular, steps
from .drawing_paths import mapped, write_geometry
from .drawing_style import Style, write_style
from .editable import equation
from .flow import Block, Typesetter, Writer, enclosing
from .forms import freeform, recognize, snapped
from .inscribe import Label
from .omml import COLOR, dress, uncolored
from .shading import Gradient
from .tabular import Table, simple, write
from .tabular import group as tables
from .trace import Cell, Drawing, Photo, Text, hexcolor, profiles, trace

CAPS = ("butt", "round", "rect")
JOINS = ("miter", "round", "bevel")
CLEAR = "FFFFFF", 0
OBJECT = re.compile(rb"/SAIKU1:(?:obj|code:[^\s<>/\[\]()]*)\s*(?:<<\s*>>)?\s*BDC")
FORMULA = re.compile(rb"/SAIKUMath\s*<<[^()]*?>>\s*BDC")
FIGURE = re.compile(rb"/SAIKUFigure\s+BMC")
TABLE = re.compile(rb"/SAIKU(Table|Cell|Text|Label)((?:-\d+)+)\s+BMC")
CHART = re.compile(rb"/SAIKUChart-([\w-]+)\s+BMC")
HEAD = 0.28  # A heading stands on a line above this part of the page. That of ivory is at 0.25.
AHYP = "http://schemas.microsoft.com/office/drawing/2018/hyperlinkcolor"
# Bullets, arrows between words and equation numbers are text, whatever TeX calls them.
EXTENSION = re.compile(r"CMEX|MathExt|LMEX|MSEX|TXEX|PXEX|EXM?\d", re.I)
SYMBOL = re.compile(r"\s*(?:[^\s\w\\]|\\mathrm\{\W\}|\\text\{[^{}]*\}|\\quad)\s*")
LETTERS = re.compile(r"\s*[0-9A-Za-z\u0370-\u03ff.,]{1,3}\s*")


def numbered(source):
    """Name the source objects of each page as optional-content groups.

    Rewriting only the opening operator leaves clips and graphics state alone.
    """
    doc = pdf.open(source)
    groups = {}

    def group(name):
        if name not in groups:
            groups[name] = doc.add_ocg(name)
        return groups[name]

    for page in doc:
        data = page.read_contents()
        if not any(mark in data for mark in (b"/SAIKU1:", b"/SAIKUMath", b"/SAIKUFigure", b"/SAIKUTable", b"/SAIKUChart", b"/SAIKUText")):
            continue
        names = {}

        def label(kind, count):
            key = f"SAIKU{kind}{count}"
            names[key] = group(f"saiku-{kind}-{count}")
            return f"/OC /{key} BDC".encode()

        for kind, pattern in (("object", OBJECT), ("equation", FORMULA), ("figure", FIGURE)):
            total = iter(range(1 << 30))
            data = pattern.sub(lambda _, k=kind, t=total: label(k, next(t)), data)
        data = TABLE.sub(lambda k: label(k[1].decode().lower(), k[2].decode()[1:]), data)
        data = CHART.sub(lambda k: label("chart", k[1].decode()), data)
        page.set_contents(new_stream(doc, data))
        where = resources(doc, page.xref)
        for key, xref in names.items():
            doc.xref_set_key(where, "Properties/" + key, f"{xref} 0 R")
    return doc


def new_stream(doc, data):
    xref = doc.get_new_xref()
    doc.update_object(xref, "<<>>")
    doc.update_stream(xref, data)
    return xref


def resources(doc, xref):
    """The object that owns the page's resource dictionary, made private."""
    kind, value = doc.xref_get_key(xref, "Resources")
    if kind == "xref":
        old = int(value.split()[0])
        copy = doc.get_new_xref()
        doc.update_object(copy, doc.xref_object(old))
        doc.xref_set_key(xref, "Resources", f"{copy} 0 R")
        kind, value = doc.xref_get_key(copy, "Properties")
        if kind == "xref":
            doc.xref_set_key(copy, "Properties", doc.xref_object(int(value.split()[0])))
        return copy
    raise ValueError("page resources")


def screen(shade):
    """Colours of a formula as the page shows them. Four values are CMYK."""
    if len(shade) == 6:
        return shade
    dot = pdf.Pixmap(pdf.csCMYK, pdf.IRect(0, 0, 1, 1))
    dot.set_pixel(0, 0, tuple(bytes.fromhex(shade)))
    with profiles(True):
        return bytes(pdf.Pixmap(pdf.csRGB, dot).pixel(0, 0)).hex().upper()


def tidy(path):
    """Contours that overlap would show holes in Office's even-odd filling."""
    if path.fillType == sk.FillType.EVEN_ODD:
        return path
    boxes = [c.bounds for c in path.contours]
    if len(boxes) < 2:
        return path
    if len(boxes) < 400:
        boxes.sort()
        for i, (l, t, r, b) in enumerate(boxes):
            for x, y, u, v in boxes[i + 1 :]:
                if x >= r:
                    break
                if y < b and v > t:
                    break
            else:
                continue
            break
        else:
            return path
    copy = sk.Path()
    copy.addPath(path)
    try:
        copy.simplify(fix_winding=True, keep_starting_points=False)
    except sk.PathOpsError:
        return path
    return copy


def righted(data, box, form):
    """A picture over a box of the page, as a shape needs it that turns its fill."""
    picture = Image.open(io.BytesIO(data)).convert("RGBA")
    (l, t, r, b), (x, y, u, v) = box, form.box
    k, m = picture.width / (r - l), picture.height / (b - t)
    size = max(1, round((u - x) * k)), max(1, round((v - y) * m))
    p, q = (u - x) / size[0], (v - y) / size[1]
    place = lambda i, j: ((g := form.page(x + i * p, y + j * q))[0] - l, g[1] - t)
    (a, d), (e, f), (g, h) = place(0, 0), place(1, 0), place(0, 1)
    matrix = (e - a) * k, (g - a) * k, a * k, (f - d) * m, (h - d) * m, d * m
    out = io.BytesIO()
    picture.transform(size, Image.Transform.AFFINE, matrix, Image.Resampling.BILINEAR).save(out, "PNG")
    return out.getvalue()


def page_links(page, named=()):
    result = [(rect, None, symbols.SHOW + "lastslideviewed") for rect, name in named if name == "GoBack"]
    for link in page.get_links():
        rect = tuple(link["from"] * page.rotation_matrix)
        if link["kind"] == pdf.LINK_GOTO and link.get("page", -1) >= 0:
            result.append((rect, link["page"], None))
        elif link["kind"] == pdf.LINK_NAMED and str(link.get("page", "")).isdigit():
            result.append((rect, int(link["page"]), None))
        elif link["kind"] == pdf.LINK_URI and re.match(r"(?:https?|mailto|ftp|tel):", link.get("uri", "")):
            result.append((rect, None, link["uri"]))
    return result


def place(item):
    """Bounds of any object on the page."""
    if isinstance(item, dict):
        return item["box"]
    if isinstance(item, Table):
        return item.xs[0], item.ys[0], item.xs[-1], item.ys[-1]
    return item.page_box if isinstance(item, Block) else item.box


class Composer:
    """Everything painted on one page, ordered and split by animation layer."""

    def __init__(self, slide, page, source, fonts, factor, width, height, slides):
        self.slide = slide
        self.page = page
        self.fonts = fonts
        self.slides = slides
        self.factor = factor
        self.origin = page.get("origin", (0, 0))
        self.size = width, height
        self.stats = Counter()
        self.rels = {}
        self.names = Counter()
        self.figures = 0
        self.warn = lambda text: page["warnings"].append(text)
        self.rect = tuple(source.rect)
        named = symbols.actions(source.parent, source)
        self.links = page_links(source, named)
        self.idle = [rect for rect, name in named if name != "GoBack" and not name.isdigit()]
        self.used_links = set()
        ops = trace(source, self.warn)
        for op in ops:
            if isinstance(op, Text) and (k := fonts.measure(op.span)) != 1:
                op.span.update(size=op.span["size"] * k, scale=k)
                op.along, op.up = (tuple(v * k for v in side) for side in (op.along, op.up))
        self.cells = [op for op in ops if isinstance(op, Cell)]
        ops = [op for op in ops if not isinstance(op, Cell)]
        ops = blend(charts.adopt(ops, page.get("charts") or {}, fonts, factor))
        self.ops = inscribe.bordered(arrows.join(ops, factor))
        self.writer = Writer(factor, self.origin, self.run_link, self.inline, picture=self.bullet_picture)
        self.formula_of = {}
        self.spare = 1000000  # identifiers for the pictures that only other programs read
        self.made = {}  # drawing → its cNvPr, for the connectors
        self.wires = []
        self.arrange()
        self.runs = self.match()

    # ---- arrangement ---------------------------------------------------
    def arrange(self):
        found = framed.find(self.ops)
        self.ops = found.ops
        formulas = self.formulas()
        flow = Typesetter(
            self.ops, self.fonts, self.factor, self.links,
            {n: f["box"] for n, f in formulas.items()}, {
                n: (self.baseline(f), ruler.width(f["math"], self.appearance(f)[0], head=True))
                for n, f in formulas.items() if not f["display"]
            }, found,
        )  # fmt: skip
        flow.head = self.rect[1] + 0.2 * (self.rect[3] - self.rect[1])
        self.formula_of = formulas
        self.flow = flow
        blocks = flow.blocks()
        self.touched = flow.touched
        items = [
            (i, op.owner, op) for i, op in enumerate(self.ops)
            if not isinstance(op, Text) and op.equation not in formulas and id(op) not in flow.taken
        ]  # fmt: skip
        items += [(i, op.owner, op) for i, op in flow.outlines if op.equation not in formulas and id(op) not in flow.taken]
        items += [(f["index"], f["owner"], f) for f in formulas.values()]
        blocks = self.tables(blocks, items)
        # Formulas in the middle of a paragraph are part of it, and move with the words.
        inner = {n for b in blocks for k in b.lines for g in k.glyphs for n, *_ in g.math}
        items = [item for item in items if not (isinstance(item[2], dict) and item[2]["number"] in inner)]
        frames = [op.box for op in self.ops if isinstance(op, Drawing) and op.fill is not None]
        for block in blocks:
            enclosing(block, frames)
            items.append((block.index, block.tag[0], block))
        items.sort(key=lambda item: item[0])
        self.items = items
        self.title = self.find_title(blocks)
        self.bodies = self.find_bodies(blocks)
        areas = [(rect, n) for n, (rect, *_) in enumerate(self.links)] + [(rect, None) for rect in self.idle]
        gone = symbols.strips(items, areas, self.touched)
        inscribe.labels(items, self.rect, [self.title, *self.bodies], self.settle)
        texts = {id(item.op) for _, _, item in items if isinstance(item, Label)}
        words = [inscribe.box_of(item) for _, _, item in items if isinstance(item, (Block, dict))]
        connect.plan(
            [item.op if isinstance(item, Label) else item for _, _, item in items], texts, words, self.page.get("curves") != "shapes"
        )
        self.press(gone)

    def press(self, gone):
        """Find the objects inside the links. Those of one link are kept together, as a button is."""
        self.clicks, self.pressed = {}, {}
        for number in sorted(range(len(self.links)), key=lambda n: inscribe.extent(self.links[n][0])):
            rect, target, uri = self.links[number]
            if number in gone or (uri is None and not 0 <= target < len(self.slides)):
                continue
            spots = [n for n, (_, _, item) in enumerate(self.items) if inside(inscribe.box_of(item) or self.rect, rect, 1.5)]
            for item in (self.items[n][2] for n in spots):
                if not isinstance(item, Block):
                    self.clicks.setdefault(id(item.op if isinstance(item, Label) else item), number)
            _, owners, found = zip(*(self.items[n] for n in spots)) if spots else ((), (), ())
            if len(spots) > 1 and spots[-1] - spots[0] == len(spots) - 1 and len({*owners}) == 1 and not any(map(self.holder, found)):
                figures = {self.figure(item) for item in found} - {None}
                whole = sum(self.figure(item) in figures for _, _, item in self.items) == sum(self.figure(item) in figures for item in found)
                if whole and len(figures) != 1 and not any(id(item) in self.pressed or isinstance(item, Table) for item in found):
                    self.pressed.update((id(item), ("link", number)) for item in found)

    def tables(self, blocks, items):
        """Take the parts of native tables out of the items, and add the tables."""
        if not self.cells:
            return blocks
        # A table cannot be inside a group, so it must be all that moves.
        order = {id(op): i for i, _, op in items}
        drawings = [op for _, _, op in items if not isinstance(op, dict) and op.table is not None]
        formulas = {op.table for _, _, f in items if isinstance(f, dict) for op in f["ops"]}
        for table, paths, words in tables(self.cells, drawings, blocks):
            if table is None or words[0].tag[2][0] in formulas:
                continue
            owner = table.tag[0]
            gone = {id(part) for part in paths + words}
            if {op.owner for op in paths} | {b.tag[0] for b in words} != {owner}:
                # Rows or cells with effects of their own. PowerPoint animates a table only as a whole.
                continue
            if owner is not None and (
                any(who == owner and id(op) not in gone for _, who, op in items)
                or any(b.tag[0] == owner and id(b) not in gone for b in blocks)
            ):
                continue
            table.index = max([order[id(op)] for op in paths] + [b.index for b in words])
            items[:] = [item for item in items if id(item[2]) not in gone]
            items.append((table.index, owner, table))
            blocks = [b for b in blocks if id(b) not in gone]
        return blocks

    def formulas(self):
        """Marked formulas that Office Math can express, with their extent."""
        sources = list(self.page.get("math") or [])
        styles = list(self.page.get("mathStyles") or [])
        result = {}
        parts = {}
        for i, op in enumerate(self.ops):
            for n in op.within:
                parts.setdefault(n, []).append((i, op))
            op.equation = None
        # The two sides of a relation in an aligned display are one equation.
        sides = {}
        for n, members in parts.items():
            cell = members[0][1].cell
            if cell and n < len(sources) and n < len(styles) and styles[n][0] and members[0][1].within[0] == n:
                sides[cell[:3]] = n
        for (t, r, c), n in sides.items():
            follow = sides.get((t, r, c + 1))
            if c % 2 == 0 and follow is not None:
                sources[n] += sources[follow]
                parts[n] += parts.pop(follow)
                styles[n] = True, styles[n][1] or styles[follow][1]
        # Containers come first. What they cover needs no object of its own.
        for n, members in sorted(parts.items()):
            if n >= len(sources) or members[0][1].equation is not None:
                continue
            colored, body = COLOR.sub(lambda k: r"\saikucolor{%s}{" % screen(k[1]), sources[n]), uncolored(sources[n])
            owners = {op.owner for _, op in members}
            alone = not any(
                isinstance(op, Text) and n not in op.within and op.owner in owners
                and abs(op.box[1] - members[0][1].box[1]) < 12
                for op in self.ops
            )  # fmt: skip
            if len(owners) != 1 or SYMBOL.fullmatch(body) or (LETTERS.fullmatch(body) and not alone):
                continue
            shown = n < len(styles) and styles[n][0]
            if members[0][1].cell is not None and not shown and simple(body):
                # Ordinary text in a table cell looks the same and is easier to edit.
                continue
            try:
                display, sans = styles[n] if n < len(styles) else (True, False)
                math_node = equation(colored, display, sans)
            except Exception as err:  # noqa: BLE001 - library errors have no common base
                # Its letters and rules stay editable as ordinary objects.
                self.warn(f"数式を文字と線で保持 ({type(err).__name__})")
                continue
            for _, op in members:
                op.equation = n
            boxes = [op.box for _, op in members]
            result[n] = {
                "number": n,
                "index": max(i for i, _ in members),
                "owner": owners.pop(),
                "box": tuple(f(b[k] for b in boxes) for k, f in enumerate((min, min, max, max))),
                "ops": [op for _, op in members],
                "math": math_node,
                "body": body,
                "shades": set(COLOR.findall(colored)),
                "display": display,
                "points": (self.page.get("mathSizes") or [0] * (n + 1))[n],
                "above": (self.page.get("mathShares") or [-1] * (n + 1))[n],
            }
        return result

    def find_title(self, blocks):
        """The largest heading at the top of the page."""
        height = self.rect[3] - self.rect[1]
        blocks = [b for b in blocks if b.tag[0] is None and not b.angle and not b.vertical]
        sizes = Counter()
        for b in blocks:
            for line in b.lines:
                sizes[round(line.size, 1)] += len(line.glyphs)
        if not sizes:
            return None
        body = sizes.most_common(1)[0][0]
        best = None
        for b in blocks:
            size = b.lines[0].size
            # A heading can be longer than the few words below it.
            other = sizes.copy()
            for line in b.lines:
                other[round(line.size, 1)] -= len(line.glyphs)
            usual, count = other.most_common(1)[0]
            limit = 1.1 * usual if count > 0 else 0.045 * height
            if b.lines[0].v < self.rect[1] + HEAD * height and len(b.lines) <= 3 and size > limit:
                if best is None or size > 1.05 * best.lines[0].size:
                    best = b
        if best is None:
            # A title page or a divider sets its heading elsewhere.
            big = [b for b in blocks if len(b.lines) <= 3 and b.lines[0].size > 1.3 * body and any(map(str.isalnum, b.text))]
            best = max(big, key=lambda b: b.lines[0].size, default=None)
        return best

    def find_bodies(self, blocks):
        """The running text of the slide, one block for each of its columns.

        Labels of drawings, text in boxes and what moves stay free text.
        """
        left, top, right, bottom = self.rect
        wide, high = right - left, bottom - top
        if self.title is None or self.title.lines[0].v > top + HEAD * high:
            return []  # a title page, a divider or a slide of its own kind
        top = self.title.bounds[3]
        area = lambda box: max(0, box[2] - box[0]) * max(0, box[3] - box[1])
        others = [(item, place(item)) for _, _, item in self.items]
        frames = [box for item, box in others if isinstance(item, (Drawing, Photo)) and 0 < area(box) < 0.45 * wide * high]
        found, broken = [], 0
        # A button interrupts its paragraph. Half of a sentence is no text to fill a slide with.
        pieces = Counter(p for b in blocks if not b.label for p in {k.source.paragraph for k in b.lines} if p)
        for block in blocks:
            box = block.bounds
            if (
                block is self.title or block.tag != (None, None, None) or block.label or block.angle or block.vertical
                or box[1] < top or box[1] > self.rect[1] + 0.8 * high or all(k.code for k in block.lines)
                or any(inside(box, frame, 1) for frame in frames)
            ):  # fmt: skip
                continue
            weight = sum(2 if g.cjk else 1 for k in block.lines for g in k.glyphs if g.char.isalnum() or g.hole)
            items = sum(k.starts or bool(k.item) for k in block.lines)
            if any(pieces[k.source.paragraph] > 1 for k in block.lines):
                broken += weight
            elif weight >= 40 or items:
                found.append((weight + 40 * bool(items), block))
        found.sort(key=lambda entry: -entry[0])
        bodies, whole = [], 0
        for weight, block in found:
            l, t, r, b = block.bounds
            if weight >= 0.15 * found[0][0] and all(
                (r < x or l > u) and min(b, w) - max(t, y) > -0.1 * high for x, y, u, w in (k.bounds for k in bodies)
            ):
                bodies.append(block)
                whole += weight
        if len(bodies) > 2 or broken > whole:
            return []
        bodies.sort(key=lambda block: block.left)
        for block in bodies:
            # Short items have room up to the margin or to the next object.
            if block.wrap or any(p.align != "l" for p in block.paragraphs):
                continue
            l, t, r, b = block.bounds
            size = block.lines[0].size
            limit = right - (min(k.left for k in [*bodies, self.title]) - left)
            near = [x for item, (x, y, u, w) in others if x > r and y < b and w > t]
            limit = min([limit, *(x - size for x in near)])
            if limit > block.left + block.width:
                block.width, block.wrap, block.room = limit - block.left, True, 0
        return bodies

    def holder(self, item):
        """The attributes of the placeholder that this text fills."""
        if item is self.title:
            return {"type": "title"}
        number = next((n for n, body in enumerate(self.bodies, 1) if body is item), None)
        return number and {"idx": number}

    def match(self):
        """Pair my runs of equal ownership with the layers seen by PDF.js."""
        runs = []
        for i, op in enumerate(self.ops):
            if not runs or runs[-1]["owner"] != op.owner:
                runs.append({"owner": op.owner, "start": i, "box": list(op.box), "layer": None})
            run = runs[-1]
            run["end"] = i
            run["box"] = [f(a, b) for f, a, b in zip((min, min, max, max), run["box"], op.box)]
        layers = [(i, l) for i, l in enumerate(self.page["layers"]) if not l.get("virtual")]
        sx = (self.rect[2] - self.rect[0]) / self.page["w"]
        n, k = len(runs), len(layers)

        def cost(run, layer):
            if (run["owner"] is not None) != bool(layer["animated"]):
                return 99
            x, y, w, h = (layer[key] * sx for key in ("x", "y", "w", "h"))
            seen = x, y, x + w, y + h
            box = [max(run["box"][0], 0), max(run["box"][1], 0), min(run["box"][2], self.rect[2]), min(run["box"][3], self.rect[3])]
            return min(1.5, sum(abs(a - b) for a, b in zip(seen, box)) / 100)

        table = [[0.0] * (k + 1) for _ in range(n + 1)]
        for a in range(n + 1):
            for b in range(k + 1):
                if a or b:
                    options = []
                    if a:
                        options.append(table[a - 1][b] + 1)
                    if b:
                        options.append(table[a][b - 1] + 1)
                    if a and b:
                        options.append(table[a - 1][b - 1] + cost(runs[a - 1], layers[b - 1][1]))
                    table[a][b] = min(options)
        a, b = n, k
        while a and b:
            if table[a][b] == table[a - 1][b - 1] + cost(runs[a - 1], layers[b - 1][1]):
                runs[a - 1]["layer"] = layers[b - 1][0]
                a, b = a - 1, b - 1
            elif table[a][b] == table[a - 1][b] + 1:
                a -= 1
            else:
                b -= 1
        # A run without a layer had no visible pixels. Keep it beside its owner.
        for i, run in enumerate(runs):
            if run["layer"] is None:
                near = [r for r in runs if r["layer"] is not None and r["owner"] == run["owner"]]
                if near:
                    run["layer"] = min(near, key=lambda r: abs(r["start"] - run["start"]))["layer"]
        self.by_layer = {}
        for item in self.items:
            index = item[0]
            for run in runs:
                if run["start"] <= index <= run["end"] and run["layer"] is not None:
                    self.by_layer.setdefault(run["layer"], []).append(item)
        return runs

    # ---- output --------------------------------------------------------
    def next_id(self):
        ids = [int(v) for v in self.slide._element.xpath("//@id") if v.isdigit()]
        return max([1, *ids]) + 1

    def fresh(self):
        """The next identifier for an object of the layer that is being written."""
        self.last += 1
        return self.last

    def layer(self, number, shape_name, animated, box, jump=None):
        """Append the objects of one layer. Returns the id that owns its motion."""
        items = self.by_layer.get(number)
        if not items:
            return None
        ident = self.next_id()
        group = animated or jump is not None
        elements = []
        tree = self.slide.shapes._spTree
        self.last = ident if group else ident - 1
        figures, held, joined = [], None, False
        for _, _, item in items:
            before = self.last
            element = self.element(item, self.fresh(), shape_name)
            if element is None:
                self.last = before
                continue
            figure = self.figure(item)
            if figure is None or not figures or figures[-1][0] != figure:
                figures.append((figure, []))
            bundle = self.pressed.get(id(item), getattr(item, "bundle", None))
            if bundle is not None and bundle == held:
                # A line and its drawn tip move together, and so do the parts of a button.
                if figure is None:
                    figures.pop()
                parts = [figures[-1][1].pop(), element]
                if joined:
                    parts = [*parts[0][2:], element]
                else:
                    whole, name = self.fresh(), self.name("Button" if id(item) in self.pressed else "Arrow")
                element, joined = self.group(parts, whole, name), True
            else:
                held, joined = bundle, False
            figures[-1][1].append(element)
        if not figures:
            return None
        if len(figures) == 1 and group:
            elements = figures[0][1]
        else:
            for figure, parts in figures:
                if figure is not None and len(parts) > 1:
                    self.figures += 1
                    parts = [self.group(parts, self.fresh(), f"図 {self.figures}")]
                elements += parts
        if not group:
            tree.extend(elements)
            return ident
        if len(elements) == 1:
            whole = elements[0].tag == q("grpSp")
            for old in [elements[0].find(".//" + q("cNvPr"))] if whole else elements[0].iter(q("cNvPr")):
                old.set("id", str(ident))
                old.set("name", shape_name)
            tree.append(elements[0])
            self.jump(elements[0], jump)
            return ident
        node = self.group(elements, ident, shape_name, box)
        tree.append(node)
        for element in elements:
            self.jump(element, jump)
        self.jump(node, jump)
        return ident

    def figure(self, item):
        """Number of the drawing that contains the object."""
        if isinstance(item, Table) or id(item) in self.pressed or self.holder(item):
            # Neither a placeholder nor a table can be inside a group. A button is one already.
            return None
        if isinstance(item, dict):
            return item["ops"][0].figure
        return item.tag[1] if isinstance(item, Block) else item.figure

    @staticmethod
    def group(elements, ident, name, box=None):
        if box is None:
            frames = []
            for element in elements:
                xf = next(element.iter(q("a:xfrm"), q("p:xfrm")))
                off, ext = xf.find(q("a:off")), xf.find(q("a:ext"))
                x, y, w, h = int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))
                if turn := math.radians(int(xf.get("rot", 0)) / 60000):
                    c, s = abs(math.cos(turn)), abs(math.sin(turn))
                    x, y, w, h = x + w / 2, y + h / 2, w * c + h * s, w * s + h * c
                    x, y = x - w / 2, y - h / 2
                frames.append((x, y, x + w, y + h))
            l, t, r, b = (f(v) for f, v in zip((min, min, max, max), zip(*frames)))
            box = round(l), round(t), max(1, round(r - l)), max(1, round(b - t))
        node = ET.Element(q("grpSp"))
        nv = add(node, "nvGrpSpPr")
        add(nv, "cNvPr", id=ident, name=name)
        add(nv, "cNvGrpSpPr")
        add(nv, "nvPr")
        xf = add(add(node, "grpSpPr"), "a:xfrm")
        for tag, x, y in (("off", 0, 1), ("ext", 2, 3), ("chOff", 0, 1), ("chExt", 2, 3)):
            keys = ("x", "y") if "ff" in tag else ("cx", "cy")
            add(xf, "a:" + tag, **{keys[0]: box[x], keys[1]: box[y]})
        node.extend(elements)
        return node

    def jump(self, element, jump):
        if jump is None:
            return
        prop = element.find(".//" + q("cNvPr"))
        if jump == "return":
            add(prop, "a:hlinkClick", action="ppaction://hlinkshowjump?jump=lastslideviewed", **{"r:id": ""})
        elif isinstance(jump, int) and 0 <= jump < len(self.slides):
            add(prop, "a:hlinkClick", action="ppaction://hlinksldjump", **{"r:id": self.relate(jump, None)})

    def relate(self, target, uri):
        key = target, uri
        if key not in self.rels:
            part = self.slide.part
            self.rels[key] = (
                part.relate_to(uri, RT.HYPERLINK, is_external=True)
                if uri
                else part.relate_to(self.slides[target].part, RT.SLIDE)
            )
        return self.rels[key]

    def hyperlink(self, number, owner):
        _, target, uri = self.links[number]
        if uri is None and not 0 <= target < len(self.slides):
            return None
        if uri and uri.startswith(symbols.SHOW):
            self.used_links.add(number)
            return add(owner, "a:hlinkClick", action=uri, **{"r:id": ""})
        same = (i for i in self.touched if self.links[i][1:] == (target, uri))
        self.used_links.update({number, *same})
        return add(
            owner, "a:hlinkClick", action=None if uri else "ppaction://hlinksldjump",
            **{"r:id": self.relate(target, uri)},
        )  # fmt: skip

    def run_link(self, number, rpr):
        """Keep the author's colour instead of the theme's hyperlink colour."""
        node = self.hyperlink(number, rpr)
        if node is not None:
            ext = add(add(node, "a:extLst"), "a:ext", uri="{A12FA001-AC4F-418D-AE19-62706E023703}")
            ET.SubElement(ext, f"{{{AHYP}}}hlinkClr", {"val": "tx"}, nsmap={"ahyp": AHYP})

    def name(self, kind):
        self.names[kind] += 1
        return f"{kind} {self.names[kind]}"

    def element(self, item, ident, prefix):
        if isinstance(item, dict):
            node = self.formula(item, ident)
            for prop in node.iter(q("cNvPr")) if id(item) in self.clicks else ():
                self.hyperlink(self.clicks[id(item)], prop)
            return node
        if isinstance(item, symbols.Strip):
            return self.navigation(item, ident)
        if isinstance(item, Table):
            self.stats["tables"] += 1
            return write(item, self.writer, ident, self.name("表"))
        if isinstance(item, charts.Chart):
            self.stats["charts"] += 1
            return charts.write(item, self.slide, self.writer, ident, self.name("グラフ"))
        try:
            if isinstance(item, Label):
                return self.label(item, ident)
            if isinstance(item, Photo):
                return self.photo(item, ident)
            if isinstance(item, Drawing):
                return self.drawing(item, ident)
        except (ValueError, ArithmeticError, KeyError, sk.PathOpsError, OSError) as err:
            self.warn(f"描画の一部を省略 ({type(err).__name__})")
            return None
        return self.words(item, ident)

    def words(self, item, ident, home=None):
        """A text box, or the shape that contains the text."""
        links = {g.link for line in item.lines for g in line.glyphs if not g.hole}
        whole = links.pop() if len(links) == 1 and None not in links else None
        if whole is not None:
            # A button or a navigation entry. No underline is added to it.
            for line in item.lines:
                for g in line.glyphs + line.bullet:
                    g.link = None
        label = re.sub(r"\s+", " ", item.text).strip()[:32]
        shape = self.writer.shape(item, ident, label, self.holder(item))
        if home is not None:
            shape = home(shape)
        if whole is not None:
            prop = shape.find(".//" + q("cNvPr"))
            if prop.find(q("a:hlinkClick")) is None:
                self.hyperlink(whole, prop)
            fit = shape.find(".//" + q("a:spAutoFit"))
            if not item.wrap and fit is not None:
                # LibreOffice wraps a linked box that fits itself to its text.
                fit.getparent().remove(fit)
        self.stats["text"] += 1
        numbers = [n for line in item.lines for g in line.glyphs for n, *_ in g.math]
        return self.mixed(item, shape, ident, label, numbers, home) if numbers else shape

    def inline(self, number):
        item = self.formula_of[number]
        size, color = self.appearance(item)
        node = item["math"]
        # The width is for the size that the file can store.
        wide = ruler.width(node, size)
        dress(node, self.format(ET.Element(q("a:r")), "a:rPr", size, color))
        self.stats["equations"] += 1
        return node, wide

    def mixed(self, block, shape, ident, label, numbers, home=None):
        """Programs without Office Math get the words with drawings between them."""
        plain = Writer(self.factor, self.origin, fixed=True, picture=self.bullet_picture).shape(block, ident, label)
        plain = home(plain) if home else plain
        pictures = []
        for number in numbers:
            item = self.formula_of[number]
            frame = ET.Element(q("a:xfrm"))
            l, t, r, b = item["box"]
            (x, y), (w, h) = self.scaled([("M", (l, t))])[0][1], ((r - l) * self.factor * 12700, (b - t) * self.factor * 12700)
            add(frame, "a:off", x=round(x), y=round(y))
            add(frame, "a:ext", cx=max(1, round(w)), cy=max(1, round(h)))
            self.spare += 1
            pictures.append(self.fallback(item, self.spare, self.name("Equation"), frame))
        alt = ET.Element(q("mc:AlternateContent"), nsmap={key: NS[key] for key in ("a14", "m", "mc")})
        add(alt, "mc:Choice", Requires="a14").append(shape)
        add(alt, "mc:Fallback").extend([plain, *pictures])
        return alt

    def bullet_picture(self, data):
        return self.slide.part.get_or_add_image_part(io.BytesIO(data))[1]

    def scaled(self, path):
        k, (dx, dy) = self.factor * 12700, self.origin
        return mapped(path, lambda x, y: (x * k + dx, y * k + dy))

    def geometry(self, props, path, turn=None, sites=()):
        """Write the shape of a path, turned as the text in it. Returns a name and the form."""
        form = recognize(path, turn)
        if form is None:
            form = freeform(path, turn or 0)
            basic = snapped(form.path)
            write_geometry(props, self.scaled(basic))
            if form.turn:
                props.find(q("a:xfrm")).set("rot", str(round(form.turn * 60000) % 21600000))
            connect.write_sites(props, [self.scaled([("M", form.local(*p))])[0][1] for p in sites])
            return "Line" if len(basic) == 2 and basic[1][0] == "L" else "Path", form
        l, t, r, b = form.box
        corners = (l, t), (r, b)
        write_geometry(props, self.scaled([("E" if form.kind == "ellipse" else "R", *corners)]), form.radius * self.factor * 12700)
        if form.kind == "diamond":
            props.find(q("a:prstGeom")).set("prst", "diamond")
        if form.turn:
            props.find(q("a:xfrm")).set("rot", str(round(form.turn * 60000) % 21600000))
        return {"rect": "Rectangle", "ellipse": "Ellipse", "diamond": "Diamond"}.get(form.kind, "Rounded rectangle"), form

    def picture_fill(self, owner, data):
        _, rel = self.slide.part.get_or_add_image_part(io.BytesIO(data))
        node = add(owner, "a:blipFill", dpi=0, rotWithShape=1)
        add(node, "a:blip", **{"r:embed": rel})
        add(add(node, "a:stretch"), "a:fillRect")
        return node

    def drawing(self, op, ident, turn=None):
        path, pen = op.path, op.stroke
        if op.fill is not None:
            path = tidy(path)
        l, t, r, b = path.bounds
        k = self.factor * 12700
        if pen and op.fill is None and max(r - l, b - t) * k < 1:
            path, pen, fill = pen.outline(path), None, (pen.color, pen.alpha)
        else:
            fill = op.fill
        wire = op.wire if pen else None
        shape = ET.Element(q("cxnSp" if wire else "sp"))
        nv = add(shape, "nvCxnSpPr" if wire else "nvSpPr")
        prop = self.made[id(op)] = add(nv, "cNvPr", id=ident, name="")
        joints = add(nv, "cNvCxnSpPr" if wire else "cNvSpPr")
        add(nv, "nvPr")
        if wire:
            props = connect.write(shape, wire, self.scaled)
            self.wires.append((wire, joints))
            kind = "Line" if wire.preset == "line" else "Connector"
        else:
            props = add(shape, "spPr")
            if turn is None and isinstance(fill, bytes):
                turn = 0  # a picture would turn with the shape
            kind, form = self.geometry(props, path, turn, op.sites)
            if form.turn and isinstance(fill, Gradient):
                fill = fill.turned(path.bounds, form.box, form.turn)
            elif form.turn and isinstance(fill, bytes):
                fill = righted(fill, path.bounds, form)
        number = self.clicks.get(id(op))
        if number is not None and fill is None and inscribe.closed(op):
            fill = CLEAR  # else only the outline could be clicked
        self.paint(props, fill, pen)
        if fill is not None and not isinstance(fill, tuple):
            old = props.find(q("a:solidFill"))
            node = fill.write(props) if isinstance(fill, Gradient) else self.picture_fill(props, fill)
            old.addprevious(node)
            props.remove(old)
        for side in ("head", "tail"):
            if pen and (tip := getattr(op, side)):
                kind_, wide, long = tip
                add(props.find(q("a:ln")), f"a:{side}End", type=kind_, w=wide, len=long)
        # The slide layouts know the frame of a word by its name.
        prop.set("name", self.name(framed.NAME if id(op) in self.flow.behind else op.label if op.label in ("Pattern", "Glyph") else kind))
        if number is not None:
            self.hyperlink(number, prop)
        self.stats["paths"] += 1
        return shape

    def paint(self, props, fill, pen):
        k = self.factor * 12700
        paint = Style()
        if fill is not None:
            paint.fill, paint.fill_alpha = fill if isinstance(fill, tuple) else ("000000", 1)
            paint.fill_alpha = min(1, max(0, paint.fill_alpha))
        if pen:
            paint.stroke, paint.stroke_alpha = pen.color, min(1, max(0, pen.alpha))
            paint.width = max(pen.width, 1.01 / k)
            paint.cap, paint.join = CAPS[pen.cap], JOINS[pen.join]
            paint.miter = min(1000, max(1, pen.miter))
            dash = pen.dash * (1 + len(pen.dash) % 2)
            paint.dash = tuple(max(v, 0.001 * pen.width) for v in dash)
        write_style(props, paint, k)
        if pen is None and props.find(q("a:ln")) is None:
            add(add(props, "a:ln"), "a:noFill")

    def navigation(self, strip, ident):
        """The navigation symbols, each with the area around it that can be clicked."""
        nodes = []
        for spot in strip.spots:
            looks = {}
            for path, fill, pen in map(symbols.outlined if spot.link is not None else tuple, spot.inks):
                key = fill, (pen.color, pen.alpha, pen.width, pen.cap, pen.join) if pen else None
                looks.setdefault(key, [[], fill, pen])[0].extend(path)
            looks, name = [*looks.values()], "記号"
            if spot.link is not None:
                name = symbols.TITLES.get((self.links[spot.link][2] or "").removeprefix(symbols.SHOW), "リンク")
                # The area is part of a symbol without filling.
                looks.sort(key=lambda look: look[1] is not None)
                if not looks or looks[0][1] is not None:
                    looks.insert(0, [[], None, None])
            for n, (path, fill, pen) in enumerate(looks):
                shape = ET.Element(q("sp"))
                nv = add(shape, "nvSpPr")
                prop = add(nv, "cNvPr", id=self.fresh(), name=name)
                add(nv, "cNvSpPr")
                add(nv, "nvPr")
                props = add(shape, "spPr")
                if spot.link is None or n:
                    write_geometry(props, self.scaled(path))
                else:
                    symbols.area(props, spot.rect, path, self.scaled)
                    fill = CLEAR
                self.paint(props, fill, pen)
                if spot.link is not None:
                    self.hyperlink(spot.link, prop)
                nodes.append(shape)
        self.stats["paths"] += len(nodes)
        return self.group(nodes, ident, symbols.NAME)

    # ---- text in shapes --------------------------------------------------
    def settle(self, label):
        """Find the margins with which the text keeps its place in the shape."""
        text, form = label.text, label.form
        k = self.factor * 12700
        point = lambda x, y: self.scaled([("M", (x, y))])[0][1]
        if isinstance(text, dict):
            size, (l, _, r, _), start, pitch = self.slot(text)
            centred = abs((l + r) / 2 - form.middle[0]) < 0.06 * size + 0.3
            align, wrapped, vertical, lines = "ctr" if centred else "l", False, False, 1
            # Cambria Math is wider than the fonts of TeX.
            spare = 0.06 * (r - l) if centred else 0
            (x, y), lead = point(l - spare, start), self.lead(text, not centred) / 2
            frame = x + lead, y, (r - l + 2 * spare) * k, pitch * 12700, 0
        else:
            inscribe.centre(text, form)
            size, vertical, lines = text.lines[0].size, text.vertical, len(text.lines)
            aligns = {"l" if p.align == "just" else p.align for p in text.paragraphs}
            align, wrapped = aligns.pop() if len(aligns) == 1 else "l", text.wrap or bool(aligns)
            *frame, turn = self.writer.frame(text)
            frame = *frame, (turn or 0) / 60000
            if not wrapped and not vertical:
                # The shape itself gives room to a line that comes out a little longer.
                x, y, w, h, turn = frame
                need = min(w, k * (max(line.need for line in text.lines) * 1.04 + 0.2 * size))
                x += {"ctr": (w - need) / 2, "r": w - need}.get(align, 0)
                frame = x, y, need, h, turn
        frame = inscribe.upright(frame, point(*form.middle))
        l, t, r, b = form.inner
        inner = *point(l, t), *point(r, b)
        settings = size * k, align, wrapped, lines, vertical, form.kind == "path"
        label.place = inscribe.place(inner, frame, *settings)
        if label.place is None and wrapped and align == "ctr" and not vertical:
            # Words that PowerPoint would wrap in a circle stay in the lines that TeX made.
            label.fixed = True
            middle = (frame[0] + frame[2]) / 2
            wide = (max(line.width for line in text.lines) * 1.04 + 0.4 * size) * k / 2
            frame = middle - wide, frame[1], middle + wide, frame[3]
            label.place = inscribe.place(inner, frame, size * k, align, False, lines)
        if label.place and (form.kind in ("ellipse", "diamond") or "rise" in label.place):
            label.place["fit"] = False  # only a plain box grows with its text in a foreseeable way
        return label.place is not None

    def label(self, item, ident):
        """One object from a shape and the text in it."""
        text, place = item.text, item.place
        # Text that is upright stays so in a turned shape.
        drawn = self.drawing(item.op, ident, item.turn)

        def home(shape, words=True):
            """Move the text body of a text box into the shape."""
            node, body = deepcopy(drawn), shape.find(q("txBody"))
            if not words:
                return node
            settings = body.find(q("a:bodyPr"))
            for key in ("wrap", "anchor"):
                settings.set(key, place[key])
            for key in ("lIns", "tIns", "rIns", "bIns"):
                settings.set(key, str(round(place[key])))
            settings[:] = []
            if place["fit"]:
                add(settings, "a:spAutoFit")
            if place.get("rise"):
                # The text begins a little above the shape, whatever its size will be.
                high = node.find(".//" + q("a:ext")).get("cy")
                add(node.find(".//" + q("a:gdLst")), "a:gd", name="textTop", fmla=f"*/ {-round(place['rise'])} h {high}")
                node.find(".//" + q("a:rect")).set("t", "textTop")
            node.append(body)
            node.find(".//" + q("cNvPr")).set("name", shape.find(".//" + q("cNvPr")).get("name"))
            return node

        if isinstance(text, dict):
            result = self.formula(text, ident, item, home)
        else:
            old = self.writer.fixed
            self.writer.fixed = old or item.fixed
            try:
                result = self.words(text, ident, home)
            finally:
                self.writer.fixed = old
        # Of two alternatives PowerPoint shows the first.
        self.made[id(item.op)] = next(result.iter(q("cNvPr")))
        return result

    def photo(self, op, ident):
        x, y, w, h = op.frame
        _, rel = self.slide.part.get_or_add_image_part(io.BytesIO(op.data))
        node = ET.Element(q("pic"))
        nv = add(node, "nvPicPr")
        name = self.name("Picture")
        prop = add(nv, "cNvPr", id=ident, name=name, descr=name)
        if id(op) in self.clicks:
            self.hyperlink(self.clicks[id(op)], prop)
        add(add(nv, "cNvPicPr"), "a:picLocks", noChangeAspect=1)
        add(nv, "nvPr")
        fill = add(node, "blipFill")
        blip = add(fill, "a:blip", **{"r:embed": rel})
        if op.alpha < 0.9995:
            add(blip, "a:alphaModFix", amt=round(op.alpha * 100000))
        props = add(node, "spPr")
        if op.clip is None:
            write_geometry(props, self.scaled([("R", (x, y), (x + w, y + h))]))
        else:
            l, t, r, b = op.clip.bounds
            if not inside((l, t, r, b), (x, y, x + w, y + h), 0.5):
                raise ValueError("clip")
            crop = ((l - x) / w, (t - y) / h, (x + w - r) / w, (y + h - b) / h)
            if op.flip:
                crop = crop[0], crop[3], crop[2], crop[1]
            add(fill, "a:srcRect", **{k: round(100000 * max(0, v)) for k, v in zip("ltrb", crop)})
            if rectangular(op.clip):
                write_geometry(props, self.scaled([("R", (l, t), (r, b))]))
            else:
                self.geometry(props, tidy(op.clip))
        add(add(fill, "a:stretch"), "a:fillRect")
        xf = props.find(q("a:xfrm"))
        if abs(op.angle) > 0.01:
            xf.set("rot", str(round(op.angle * 60000) % 21600000))
        if op.flip:
            xf.set("flipV", "1")
        self.stats["images"] += 1
        return node

    # ---- formulas ------------------------------------------------------
    def preview(self, item):
        """Typeset outline for programs that cannot draw Office Math."""
        l, t, r, b = item["box"]
        root = ET.Element(
            "{http://www.w3.org/2000/svg}svg", nsmap={None: "http://www.w3.org/2000/svg"},
            width=str(r - l), height=str(b - t), viewBox=f"{l} {t} {r - l} {b - t}",
        )  # fmt: skip

        def put(path, color, alpha):
            data = "".join(op + " ".join(f"{v:.4f}" for p in points for v in p) for op, *points in steps(path))
            node = ET.SubElement(root, "{http://www.w3.org/2000/svg}path", d=data, fill="#" + color)
            if alpha < 1:
                node.set("fill-opacity", str(alpha))

        for op in item["ops"]:
            if isinstance(op, Drawing):
                if isinstance(op.fill, tuple):
                    put(op.path, *op.fill)
                if op.stroke:
                    put(op.stroke.outline(op.path), op.stroke.color, op.stroke.alpha)
            elif isinstance(op, Text):
                s = op.span
                for _, gid, (x, y), *_ in s["chars"]:
                    path = self.fonts.outline(s, gid)
                    if path is not None and path.verbs:
                        put(path.transform(*op.along, *op.up, x, y), hexcolor(s["color"]), s["opacity"])
        return ET.tostring(root)

    @staticmethod
    def appearance(item):
        texts = [op for op in item["ops"] if isinstance(op, Text)]
        size = max((op.span["size"] for op in texts), default=10)
        if item["points"] and 1.2 < item["points"] / size < 1.65:
            size = item["points"]
        # Parts of another colour carry it themselves.
        near = lambda a, b: all(abs(x - y) < 3 for x, y in zip(bytes.fromhex(a), bytes.fromhex(b)))
        colors = [hexcolor(op.span["color"]) for op in texts]
        own = [c for c in colors if not any(near(c, s) for s in item["shades"])]
        return size, (own or colors or ["000000"])[0]

    def baseline(self, item):
        """The baseline among those of the letters that is where TeX's height and depth meet."""
        size, _ = self.appearance(item)
        _, top, _, bottom = item["box"]
        near = top + item["above"] * (bottom - top) if item["above"] >= 0 else (top + bottom) / 2 + 0.25 * size
        # Large brackets, roots and operators hang from their own origin.
        lines = [
            char[2][1]
            for op in item["ops"]
            if isinstance(op, Text) and op.span["size"] > 0.85 * size and not op.along[1] and not EXTENSION.search(op.span["font"])
            for char in op.span["chars"]
        ]
        best = min(lines, key=lambda y: abs(y - near), default=near)
        return best if abs(best - near) < 0.4 * size else near

    def format(self, owner, tag, size, color):
        node = add(owner, tag, sz=self.writer.points(size, 100, 400000), b=0, i=0, lang="en-US")
        add(add(node, "a:solidFill"), "a:srgbClr", val=color)
        for script in ("a:latin", "a:ea", "a:cs"):
            add(node, script, typeface="Cambria Math")
        return node

    def flush(self, item):
        """Whether a formula stands at the left edge of other lines. A display in
        the middle does not. Cambria Math is wider, so it matters which side stays."""
        l, t, r, b = item["box"]
        near = 0.08 * self.appearance(item)[0]
        rows = [(f["box"], f) for f in self.formula_of.values() if f is not item]
        rows += [(op.box, op) for op in self.ops if isinstance(op, Text) and op.equation is None]
        for (x, y, _, foot), mark in rows:
            if abs(x - l) < near and (foot <= t + near or y >= b - near):
                # Only the beginning of a line is an edge.
                if not any(m is not mark and h[0] < x - near and x - (foot - y) < h[2] and h[1] < foot and h[3] > y for h, m in rows):
                    return True
        return False

    def slot(self, item):
        """Size, box, upper edge and height in slide points of the line that PowerPoint gives to a formula."""
        size, _ = self.appearance(item)
        l, t, r, b = item["box"]
        l, r = l - 0.5, r + 0.5
        base = self.baseline(item)
        # With exact spacing, PowerPoint puts what is three quarters down the formula,
        # which is the baseline of simple ones, three quarters down the line.
        above, below = max(0.945 * size, base - t + 0.12 * size), max(0.315 * size, b - base + 0.02 * size)
        pitch = max(6, round(1.2 * size * self.factor))
        start = base + 0.75 * below - 0.25 * above - 0.75 * pitch / self.factor
        return size, (l, t, r, b), start, pitch

    def lead(self, item, left):
        """PowerPoint centers a display together with the space that follows it."""
        size, _ = self.appearance(item)
        return round((0.5 if left else 0.22 * size if item["display"] else 0) * self.factor * 12700)

    def formula(self, item, ident, label=None, home=None):
        _, color = self.appearance(item)
        size, (l, t, r, b), start, pitch = self.slot(item)
        t, b = min(t, start), max(b, start + pitch / self.factor)
        ns = {key: NS[key] for key in ("a14", "m", "mc")}
        shape = ET.Element(q("sp"), nsmap=ns)
        nv = add(shape, "nvSpPr")
        name = self.name("Equation")
        add(nv, "cNvPr", id=ident, name=name, descr=item["body"][:255])
        add(nv, "cNvSpPr", txBox=1)
        add(nv, "nvPr")
        props = add(shape, "spPr")
        write_geometry(props, self.scaled([("R", (l, t), (r, b))]))
        inset = round((start - t) * self.factor * 12700)
        add(props, "a:noFill")
        add(add(props, "a:ln"), "a:noFill")
        frame = props.find(q("a:xfrm"))
        text = add(shape, "txBody")
        left = self.flush(item) if label is None else label.place["align"] == "l"
        lead = self.lead(item, left)
        add(add(text, "a:bodyPr", wrap="none", lIns=lead, rIns=0, tIns=inset, bIns=0, anchor="t"), "a:noAutofit")
        add(text, "a:lstStyle")
        para = add(text, "a:p")
        ppr = add(para, "a:pPr", algn="l" if left else "ctr")
        add(add(ppr, "a:lnSpc"), "a:spcPts", val=pitch * 100)
        add(ppr, "a:buNone")

        def fmt(owner, tag):
            return self.format(owner, tag, size, color)

        fmt(ppr, "a:defRPr")
        node = item["math"]
        dress(node, fmt(ET.Element(q("a:r")), "a:rPr"))
        if not item["display"]:
            # A paragraph with nothing but a formula is always set in display style.
            blank = add(para, "a:r")
            fmt(blank, "a:rPr")
            add(blank, "a:t").text = "\u200b"
        zone = add(para, "a14:m")
        # Big operators stay small in the middle of a sentence.
        if item["display"]:
            zone = add(zone, "m:oMathPara")
            if left:
                add(add(zone, "m:oMathParaPr"), "m:jc", **{"m:val": "left"})
        zone.append(node)
        alt = ET.Element(q("mc:AlternateContent"), nsmap=ns)
        add(alt, "mc:Choice", Requires="a14").append(shape if home is None else home(shape))
        other = add(alt, "mc:Fallback")
        if home is not None:
            other.append(home(shape, False))
            self.spare += 1
            ident = self.spare
        other.append(self.fallback(item, ident, name, frame))
        self.stats["equations"] += 1
        return alt

    def fallback(self, item, ident, name, frame):
        from .exporter import picture_svg

        data = self.preview(item)
        with pdf.open(stream=data, filetype="svg") as svg:
            scale = min(5, 2048 / max(1, svg[0].rect.width, svg[0].rect.height))
            png = svg[0].get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=True).tobytes("png")
        shape = self.slide.shapes.add_picture(io.BytesIO(png), 0, 0, 1, 1)
        shape.name = name
        picture_svg(self.slide, shape, (data, item["body"][:255]))
        node = shape._element
        node.getparent().remove(node)
        node.find(".//" + q("cNvPr")).set("id", str(ident))
        old = node.find(".//" + q("a:xfrm"))
        old.getparent().replace(old, deepcopy(frame))
        return node

    def leftover(self, slide):
        """Clickable areas that belong to no single text or shape."""
        connect.link(self.wires, self.made)
        areas = []
        for number, (rect, target, uri) in enumerate(self.links):
            l, t, r, b = rect
            if number in self.used_links or (uri is None and not 0 <= target < len(self.slides)) or min(r - l, b - t) < 0.1:
                continue
            node = ET.Element(q("sp"))
            nv = add(node, "nvSpPr")
            prop = add(nv, "cNvPr", id=self.next_id() + len(areas), name=self.name("リンク"))
            add(nv, "cNvSpPr")
            add(nv, "nvPr")
            props = add(node, "spPr")
            write_geometry(props, self.scaled([("R", (l, t), (r, b))]))
            self.paint(props, CLEAR, None)
            self.hyperlink(number, prop)
            areas.append(node)
        if len(areas) > 1:
            areas = [self.group(areas, self.next_id() + len(areas), "リンク")]
        slide.shapes._spTree.extend(areas)

    def background(self):
        """A plain sheet behind everything belongs to the slide itself."""
        for number in sorted(self.by_layer):
            items = self.by_layer[number]
            if items is not self.by_layer[min(self.by_layer)]:
                return
            chosen = None
            while items and isinstance(items[0][2], Drawing) and items[0][1] is None:
                op = items[0][2]
                l, t, r, b = op.path.bounds
                covers = l <= self.rect[0] + 0.3 and t <= self.rect[1] + 0.3 and r >= self.rect[2] - 0.3 and b >= self.rect[3] - 0.3
                solid = isinstance(op.fill, tuple) and op.fill[1] > 0.999
                if not (covers and rectangular(op.path) and not op.stroke and not any(self.origin)):
                    break
                if not (solid or isinstance(op.fill, Gradient) and inside(op.path.bounds, self.rect, 0.3)):
                    break
                chosen = op
                items.pop(0)
            if chosen is None:
                return
            body = self.slide._element.find(q("cSld"))
            node = ET.Element(q("bg"))
            props = add(node, "bgPr")
            if isinstance(chosen.fill, tuple):
                add(add(props, "a:solidFill"), "a:srgbClr", val=chosen.fill[0])
            else:
                chosen.fill.write(props)
            add(props, "a:effectLst")
            body.insert(0, node)
            self.stats["backgrounds"] += 1
            return
