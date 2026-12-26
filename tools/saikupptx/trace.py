"""Replay the PDF drawing operators of one page, in paint order.

Every mark becomes a Drawing (path with a native paint), a Photo (bitmap with
its crop) or a Text span. Nothing here renders a whole page, so one difficult
operator never turns the objects around it into a picture.
"""

import ctypes
import io
import math
import re
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import cached_property
from typing import NamedTuple

import numpy as np
import pathops as sk
import pymupdf as pdf

from .curves import clip_strokes, inside, intersect, rectangle, rectangular
from .shading import fit

m = pdf.mupdf
OWNER = re.compile(r"saiku-object-(\d+)")
EQUATION = re.compile(r"saiku-equation-(\d+)")
FIGURE = re.compile(r"saiku-figure-(\d+)")
TABLE = re.compile(r"saiku-table-(\d+)")
# Table, row, column and the number of columns it spans
CELL = re.compile(r"saiku-cell-(\d+)-(\d+)-(\d+)-(\d+)")
# Paragraph, part between forced line breaks, list item and its level, box and the one around it. No item is 0.
PARAGRAPH = re.compile("saiku-text" + r"-(\d+)" * 6)
MARK = re.compile(r"saiku-label-(\d+)-\d+")
# Number of the plot axis, and which part of it
CHART = re.compile(r"saiku-chart-(\d+)-([\w-]+)")


@dataclass
class Stroke:
    color: str
    alpha: float
    width: float
    cap: int = 0
    join: int = 0
    miter: float = 10
    dash: tuple = ()
    phase: float = 0

    def outline(self, path):
        """The painted area of the pen. Only used where no Office pen matches."""
        p = sk.Path()
        p.addPath(path)
        dash = self.dash * (1 + len(self.dash) % 2)
        p.stroke(
            self.width,
            sk.LineCap(self.cap),
            sk.LineJoin(self.join),
            self.miter,
            list(dash) or None,
            self.phase,
        )
        p.convertConicsToQuads(0.01)
        return p


class Source(NamedTuple):
    """What TeX knows about a letter."""

    paragraph: int = 0  # 0: not in a paragraph
    part: int = 0  # between forced line breaks
    item: int = 0  # 0: not in a list
    level: int = 0
    box: int = 0  # the line or box in which it is set
    around: int = 0  # the next one outside that has letters of its own


@dataclass
class Mark:
    owner: int | None = None
    equation: int | None = None
    figure: int | None = None
    within: tuple = ()
    table: int | None = None
    cell: tuple | None = None
    source: "Source | None" = None
    mark: int | None = None  # the item that has this as its label
    chart: tuple | None = field(default=None, kw_only=True)


@dataclass
class Drawing(Mark):
    path: sk.Path = None
    # (rgb, alpha), a shading.Gradient, or PNG bytes stretched over the bounds
    fill: object = None
    stroke: Stroke | None = None
    label: str = ""
    # Line ends (type, w, len), and a number shared by a line and the drawn tips on it
    head: tuple | None = None
    tail: tuple | None = None
    bundle: int | None = None
    # A connect.Wire if the line is a connector, and the places where others touch a freeform
    wire: object = None
    sites: list = field(default_factory=list)

    @property
    def box(self):
        x, y, r, b = self.path.bounds
        pad = self.stroke.width / 2 if self.stroke else 0
        return x - pad, y - pad, r + pad, b + pad


@dataclass
class Photo(Mark):
    data: bytes = b""
    # The full bitmap in page units before cropping: left, top, width, height
    frame: tuple = ()
    angle: float = 0
    flip: bool = False
    clip: sk.Path | None = None
    alpha: float = 1

    @property
    def box(self):
        if self.clip is not None:
            return self.clip.bounds
        x, y, w, h = self.frame
        cx, cy = x + w / 2, y + h / 2
        c, s = abs(math.cos(math.radians(self.angle))), abs(math.sin(math.radians(self.angle)))
        dx, dy = (w * c + h * s) / 2, (w * s + h * c) / 2
        return cx - dx, cy - dy, cx + dx, cy + dy


@dataclass
class Text(Mark):
    span: dict = field(default_factory=dict)
    # Column vectors of the text matrix: along the line, and towards the top
    along: tuple = (1, 0)
    up: tuple = (0, -1)

    @property
    def box(self):
        return tuple(self.span["bbox"])


@dataclass
class Cell(Mark):
    """The place of one table cell on the page."""

    rect: tuple = (0, 0, 0, 0)
    key: tuple = ()
    nested: bool = False


@dataclass
class Area(Mark):
    """The place of the plot area of one axis on the page."""

    rect: tuple = (0, 0, 0, 0)
    straight: bool = True


class Walker(m.FzPathWalker2):
    def __init__(self):
        super().__init__()
        self.use_virtual_moveto()
        self.use_virtual_lineto()
        self.use_virtual_curveto()
        self.use_virtual_closepath()

    def moveto(self, ctx, x, y):
        self.path.moveTo(x, y)

    def lineto(self, ctx, x, y):
        self.path.lineTo(x, y)

    def curveto(self, ctx, *points):
        self.path.cubicTo(*points)

    def closepath(self, ctx):
        self.path.close()

    def read(self, path, mat, even_odd=False):
        self.path = sk.Path()
        m.fz_walk_path(m.FzPath(m.ll_fz_keep_path(path)), self, self.m_internal)
        if even_odd:
            self.path.fillType = sk.FillType.EVEN_ODD
        return self.path.transform(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f)


def text_items(span):
    """The bindings expose only the first glyph of the C array."""
    first = span.items
    names = [n for n in ("x", "y", "adv", "gid", "ucs", "cid") if hasattr(first, n)]
    kinds = {"x": ctypes.c_float, "y": ctypes.c_float, "adv": ctypes.c_float}
    record = type(
        "Item", (ctypes.Structure,), {"_fields_": [(n, kinds.get(n, ctypes.c_int)) for n in names]}
    )
    items = (record * span.len).from_address(int(first.this))
    if span.len and any(getattr(items[0], n) != getattr(first, n) for n in names):
        return []
    return items


def hexcolor(rgb):
    if isinstance(rgb, (int, float)):
        rgb = [rgb]
    if len(rgb) == 1:
        rgb = list(rgb) * 3
    return "".join(f"{min(255, max(0, round(x * 255))):02X}" for x in rgb[:3])


def encode(rgba):
    out = io.BytesIO()
    from PIL import Image

    Image.fromarray(rgba, "RGBA").save(out, "PNG", optimize=False, compress_level=6)
    return out.getvalue()


class Canvas:
    """A small transparent bitmap covering only the given page rectangle."""

    def __init__(self, box, limit, gray=False):
        self.box = x, y, r, b = box
        w, h = max(0.01, r - x), max(0.01, b - y)
        scale = limit / max(w, h)
        self.size = max(2, round(w * scale)), max(2, round(h * scale))
        self.px = pdf.Pixmap(pdf.csRGB, (0, 0, *self.size), True)
        self.px.clear_with()
        sx, sy = self.size[0] / w, self.size[1] / h
        self.dev = m.fz_new_draw_device(m.FzMatrix(sx, 0, 0, sy, -x * sx, -y * sy), self.px.this)

    def play(self, name, args):
        getattr(m, "ll_fz_" + name)(self.dev.m_internal, *args)

    def finish(self):
        m.fz_close_device(self.dev)
        w, h = self.size
        raw = np.frombuffer(self.px.samples, dtype="uint8").reshape(h, w, 4).copy()
        alpha = raw[:, :, 3:].astype("float32")
        raw[:, :, :3] = np.minimum(255, np.rint(raw[:, :, :3] * 255.0 / np.maximum(alpha, 1)))
        return raw


class Mask:
    def __init__(self, box, luminosity):
        self.box = box.x0, box.y0, box.x1, box.y1
        self.light = luminosity
        self.canvas = Canvas(self.box, 512)

    def finish(self):
        raw = self.canvas.finish()
        alpha = raw[:, :, 3] / 255.0
        self.alpha = (raw[:, :, :3] @ np.array([0.299, 0.587, 0.114])) / 255 * alpha if self.light else alpha

    def sample(self, box, shape):
        """Mask opacity at the pixel centers of another bitmap."""
        x, y, r, b = self.box
        h, w = self.alpha.shape
        rows, cols = shape
        u = box[0] + (np.arange(cols) + 0.5) * (box[2] - box[0]) / cols
        v = box[1] + (np.arange(rows) + 0.5) * (box[3] - box[1]) / rows
        i = np.floor((u - x) / max(1e-9, r - x) * w).astype(int)
        j = np.floor((v - y) / max(1e-9, b - y) * h).astype(int)
        out = self.alpha[np.clip(j, 0, h - 1)][:, np.clip(i, 0, w - 1)].copy()
        out[(j < 0) | (j >= h)] = 0
        out[:, (i < 0) | (i >= w)] = 0
        return out


def zero():
    value = m.new_floats(4)
    for i in range(4):
        m.floats_setitem(value, i, 0.0)
    return value


class ImageMask(Mask):
    """The transparency of a picture. Rendered only if something else uses it."""

    def __init__(self, image, mat, box):
        self.box = box
        self.key = int(image.this)
        self.image = m.FzImage(m.ll_fz_keep_image(image))
        self.mat = m.ll_fz_make_matrix(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f)

    @cached_property
    def alpha(self):
        canvas = Canvas(self.box, 1024)
        image = self.image.m_internal
        params = m.fz_color_params()
        black = m.ll_fz_device_gray()
        canvas.play("fill_image_mask", (image, self.mat, black, zero(), 1.0, params))
        return canvas.finish()[:, :, 3] / 255.0


PAINT = {"fill_path", "stroke_path", "fill_text", "stroke_text", "ignore_text", "fill_shade", "fill_image", "fill_image_mask"}


def masked_calls(cls):
    """While a soft mask is being defined, its drawing goes to a small bitmap."""

    def wrap(name, method):
        def call(self, ctx, *args):
            if not self.masks:
                return method(self, ctx, *args)
            if name in PAINT:
                if "text" in name:
                    self.traces.pop(self.seq, None)
                self.seq += 1
            if name == "begin_mask":
                self.nested += 1
            elif name == "end_mask":
                if not self.nested:
                    return method(self, ctx, *args)
                self.nested -= 1
            if name in ("begin_layer", "end_layer"):
                return None
            return self.masks[-1].canvas.play(name, args)

        return call

    for name in CALLS:
        setattr(cls, name, wrap(name, getattr(cls, name)))
    return cls


CALLS = (
    "fill_path stroke_path clip_path clip_stroke_path pop_clip fill_text stroke_text ignore_text "
    "clip_text clip_stroke_text fill_image fill_image_mask fill_shade clip_image_mask begin_group "
    "end_group begin_mask end_mask begin_tile end_tile begin_layer end_layer"
).split()


@masked_calls
class Device(m.FzDevice2):
    def __init__(self, page, resolution, warn):
        super().__init__()
        for name in CALLS:
            getattr(self, "use_virtual_" + name)()
        self.walker = Walker()
        self.page = rectangle(*page.rect)
        self.ops = []
        # None means the page itself. Objects may hang over the slide edge.
        self.clips = [None]
        self.lettered = None  # (where we are, letters, the clip below them) right after a clip in the form of letters
        self.groups = [1.0]
        self.masks = []
        self.nested = 0
        self.active = {}
        self.warn = warn
        self.resolution = resolution
        self.traces = defaultdict(list)
        for span in page.get_texttrace():
            self.traces[span["seqno"]].append(span)
        self.seq = 0
        self.tiles = []
        self.names = []
        self.opened = None
        self.framed = None
        self.failure = None

    # ---- structure -----------------------------------------------------
    def begin_layer(self, ctx, name):
        self.names.append(name or "")
        self.opened = CELL.fullmatch(self.names[-1])
        self.framed = CHART.fullmatch(self.names[-1])

    def end_layer(self, ctx):
        if self.names:
            self.names.pop()

    def tags(self):
        result = {}
        for key, pattern in (("owner", OWNER), ("equation", EQUATION), ("figure", FIGURE), ("table", TABLE)):
            # The drawing that contains the others makes the group.
            for name in self.names if key in ("figure", "table") else reversed(self.names):
                if match := pattern.fullmatch(name):
                    result[key] = int(match[1])
                    break
        # A formula in a table or a text inside another formula, outermost first
        result["within"] = tuple(int(k[1]) for k in map(EQUATION.fullmatch, self.names) if k)
        cells = [k for k in map(CELL.fullmatch, self.names) if k]
        result["cell"] = tuple(map(int, cells[0].groups())) if cells else None
        lines = [k for k in map(PARAGRAPH.fullmatch, self.names) if k]
        result["source"] = Source(*map(int, lines[-1].groups())) if lines else None
        marks = [k for k in map(MARK.fullmatch, self.names) if k]
        result["mark"] = int(marks[-1][1]) if marks else None
        parts = [k for k in map(CHART.fullmatch, self.names) if k]
        result["chart"] = (int(parts[-1][1]), parts[-1][2]) if parts else None
        return result

    def emit(self, mark):
        for key, value in self.tags().items():
            setattr(mark, key, value)
        self.ops.append(mark)

    # ---- paths ---------------------------------------------------------
    def color(self, cs, color, alpha):
        return hexcolor(profiled(cs, color)), alpha * self.groups[-1]

    def outside(self, box):
        x, y, r, b = self.page.bounds
        return box[2] < x or box[3] < y or box[0] > r or box[1] > b

    def draw(self, obj):
        self.seq += 1
        clip = self.clips[-1]
        if clip is not None and not clip.verbs:
            return
        for piece in self.clipped(obj, clip):
            if len(piece.path.verbs) < 2 or (not self.tiles and self.outside(piece.box)):
                continue
            l, t, r, b = piece.path.bounds
            if piece.fill is None and not piece.stroke.cap and max(r - l, b - t) < 1e-6:
                # Such a line has no length and no ends. It paints nothing.
                continue
            if self.active and piece.fill is not None:
                self.masked(piece)
                continue
            if self.active:
                piece = Drawing(
                    path=piece.stroke.outline(piece.path), fill=(piece.stroke.color, piece.stroke.alpha)
                )
                self.masked(piece)
                continue
            last = self.ops[-1] if self.ops else None
            if (
                piece.stroke
                and piece.fill is None
                and isinstance(last, Drawing)
                and last.fill is not None
                and not last.stroke
                and last.path == piece.path
                and all(getattr(last, k) == self.tags().get(k) for k in ("owner", "equation", "figure", "chart"))
            ):
                last.stroke = piece.stroke
                continue
            self.emit(piece)

    def clipped(self, obj, clip):
        """Keep live pens and curves wherever the clip does not cut them."""
        if obj.stroke and obj.stroke.phase:
            obj.stroke.phase %= sum(obj.stroke.dash) or 1
        if clip is None or (inside(obj.box, clip.bounds) and rectangular(clip)):
            yield obj
            return
        if self.outside(obj.box):
            return
        if obj.fill is not None:
            yield Drawing(path=intersect(obj.path, clip), fill=obj.fill, label=obj.label)
        if obj.stroke:
            if rectangular(clip) and not (obj.stroke.dash and obj.stroke.phase):
                # A curve leaving a plot area stays an editable curve.
                path = clip_strokes(obj.path, clip.bounds)
                if path is not None and path.verbs:
                    yield Drawing(path=path, stroke=obj.stroke)
                return
            pen = obj.stroke
            yield Drawing(path=intersect(pen.outline(obj.path), clip), fill=(pen.color, pen.alpha))

    def pen(self, state, mat, paint):
        scale = math.sqrt(abs(mat.a * mat.d - mat.b * mat.c))
        width = state.linewidth * scale or 0.25
        dash = tuple(scale * m.floats_getitem(state.dash_list, i) for i in range(state.dash_len))
        if dash and (max(dash) <= 0 or sum(dash) < 1e-4):
            dash = ()
        return Stroke(
            *paint,
            width,
            min(state.start_cap, 2),
            min(state.linejoin, 2),
            state.miterlimit,
            dash,
            state.dash_phase * scale if dash else 0,
        )

    def fill_path(self, ctx, path, even, mat, cs, color, a, params):
        self.draw(Drawing(path=self.walker.read(path, mat, even), fill=self.color(cs, color, a)))

    def stroke_path(self, ctx, path, state, mat, cs, color, a, params):
        paint = self.color(cs, color, a)
        if state.linewidth and (
            abs(math.hypot(mat.a, mat.b) - math.hypot(mat.c, mat.d)) > 0.001
            or abs(mat.a * mat.c + mat.b * mat.d) > 0.001
        ):
            # An Office pen has one width. Outline a pen that a non-uniform
            # transformation makes thicker in one direction.
            identity = m.FzMatrix()
            area = self.pen(state, identity, paint).outline(self.walker.read(path, identity))
            area = area.transform(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f)
            self.draw(Drawing(path=area, fill=paint))
        else:
            self.draw(Drawing(path=self.walker.read(path, mat), stroke=self.pen(state, mat, paint)))

    # ---- clips, groups and masks ---------------------------------------
    def push(self, path):
        self.lettered = None
        self.clips.append(intersect(path, self.clips[-1]))

    def clip_path(self, ctx, path, even, mat, scissor):
        area = self.walker.read(path, mat, even)
        if self.opened:
            # The export hook opens each cell with a clip of its size.
            key = tuple(map(int, self.opened.groups()))
            self.opened = None
            straight = min(abs(mat.a * mat.d), abs(mat.b * mat.c)) < 1e-9 and abs(mat.b) < 1e-6
            self.emit(Cell(rect=area.bounds, key=key, nested=not straight or key != self.tags()["cell"]))
        if self.framed and self.framed[2] == "area":
            self.framed = None
            self.emit(Area(rect=area.bounds, straight=rectangular(area) and mat.a > 0 and mat.d < 0))
        self.push(area)

    def clip_stroke_path(self, ctx, path, state, mat, scissor):
        self.push(self.pen(state, mat, ("", 1)).outline(self.walker.read(path, mat)))

    def clip_text(self, ctx, text, mat, scissor):
        area = sk.Path()
        for font, gid, trm in self.items(text, mat):
            if outline := self.glyph(font, gid, trm):
                area.addPath(outline)
        below = self.clips[-1]
        if self.lettered and self.lettered[0] == (len(self.clips), len(self.ops)):
            # Marks between two letters end the text for the PDF, and nothing would be inside both letters.
            _, letters, below = self.lettered
            area.addPath(letters)
        self.clips.append(intersect(area, below))
        self.lettered = (len(self.clips), len(self.ops)), area, below

    def clip_stroke_text(self, ctx, text, state, mat, scissor):
        self.warn("文字の輪郭線によるクリップを省略")
        self.clips.append(self.clips[-1])

    def clip_image_mask(self, ctx, image, mat, scissor):
        # A picture with transparency arrives as its mask, the picture, a pop.
        self.push(rectangle(0, 0, 1, 1).transform(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f))
        self.active[len(self.clips)] = ImageMask(image, mat, self.clips[-1].bounds)

    def pop_clip(self, ctx):
        if len(self.clips) > 1:
            self.lettered = None
            self.active.pop(len(self.clips), None)
            self.clips.pop()

    def begin_group(self, ctx, box, cs, isolated, knockout, blend, alpha):
        if blend or knockout:
            self.warn("合成モードを通常の重ね合わせで近似")
        self.groups.append(alpha * self.groups[-1])

    def end_group(self, ctx):
        self.groups.pop()

    def begin_mask(self, ctx, box, luminosity, *args):
        self.masks.append(Mask(box, luminosity))

    def end_mask(self, *args):
        mask = self.masks.pop()
        mask.finish()
        self.push(rectangle(*mask.box))
        self.active[len(self.clips)] = mask

    def coverage(self, box, shape):
        alpha = np.ones(shape)
        for mask in self.active.values():
            alpha *= mask.sample(box, shape)
        return alpha

    def masked(self, obj):
        """A soft mask on a flat colour is usually a fade. Keep it as one."""
        box = obj.path.bounds
        w, h = max(0.01, box[2] - box[0]), max(0.01, box[3] - box[1])
        scale = min(self.resolution, 4 * max(w, h)) / max(w, h)
        shape = max(2, round(h * scale)), max(2, round(w * scale))
        alpha = self.coverage(box, shape)
        if isinstance(obj.fill, tuple):
            rgb, opacity = obj.fill
            rgba = np.empty((*shape, 4), "uint8")
            rgba[:, :, :3] = list(bytes.fromhex(rgb))
            rgba[:, :, 3] = np.rint(alpha * opacity * 255)
        elif isinstance(obj.fill, bytes):
            from PIL import Image

            with Image.open(io.BytesIO(obj.fill)) as im:
                rgba = np.array(im.convert("RGBA").resize(shape[::-1]))
            rgba[:, :, 3] = np.rint(rgba[:, :, 3] * alpha)
        else:
            rgba = obj.fill.render(box, shape)
            rgba[:, :, 3] = np.rint(rgba[:, :, 3] * alpha)
        if not rgba[:, :, 3].any():
            return
        self.emit(Drawing(path=obj.path, fill=fit(rgba, box) or encode(rgba), label="Fade"))

    # ---- patterns ------------------------------------------------------
    def begin_tile(self, ctx, area, view, xstep, ystep, mat, *ids):
        # The prototype lies near the origin, often outside the target clip.
        # SWIG's callback arguments expire on return. Store numeric copies.
        def indices(lo, hi, a, b, step):
            return range(math.floor((lo - b) / step) + 1, math.ceil((hi - a) / step))

        xstep, ystep = abs(xstep), abs(ystep)
        xs = indices(area.x0, area.x1, view.x0, view.x1, xstep)
        ys = indices(area.y0, area.y1, view.y0, view.y1, ystep)
        if len(xs) * len(ys) > 200000:
            self.failure = "模様の繰り返しが多すぎます"
            xs = ys = range(0)
        ctm = mat.a, mat.b, mat.c, mat.d, mat.e, mat.f
        self.tiles.append((self.ops, self.clips, xs, ys, xstep, ystep, ctm))
        self.clips = [rectangle(view.x0, view.y0, view.x1, view.y1).transform(*ctm)]
        self.ops = []
        return 0

    def end_tile(self, ctx):
        prototypes = self.ops
        self.ops, self.clips, xs, ys, sx, sy, (a, b, c, d, _, _) = self.tiles.pop()
        for obj in prototypes:
            if not isinstance(obj, Drawing) or isinstance(obj.fill, bytes):
                self.warn("模様の中の文字と画像を省略")
                continue
            path = sk.Path()

            def flush(path, obj):
                for piece in self.clipped(
                    Drawing(path=path, fill=obj.fill, stroke=obj.stroke, label="Pattern"), self.clips[-1]
                ):
                    if piece.path.verbs:
                        self.emit(piece)

            # Tiles of equal paint form one compound path, still editable.
            for j in ys:
                for i in xs:
                    path.addPath(
                        obj.path.transform(1, 0, 0, 1, a * i * sx + c * j * sy, b * i * sx + d * j * sy)
                    )
                    if len(path.verbs) >= 3000:
                        flush(path, obj)
                        path = sk.Path()
            if path.verbs:
                flush(path, obj)

    # ---- text ----------------------------------------------------------
    def items(self, text, mat):
        raw = text.head
        while raw:
            for it in text_items(raw):
                if it.gid >= 0:
                    trm = m.ll_fz_make_matrix(raw.trm.a, raw.trm.b, raw.trm.c, raw.trm.d, it.x, it.y)
                    yield m.FzFont(m.ll_fz_keep_font(raw.font)), it.gid, m.ll_fz_concat(trm, mat)
            raw = raw.next

    def glyph(self, font, gid, trm):
        path = m.fz_outline_glyph(font, gid, m.FzMatrix())
        if not path.m_internal:
            return
        return self.walker.read(path.m_internal, trm)

    def _text(self, text, mat, stroke=None):
        spans = self.traces.pop(self.seq, [])
        raw = text.head
        self.seq += 1
        clip = self.clips[-1]
        for s in spans:
            along, up = (1.0, 0.0), (0.0, -1.0)
            if raw:
                # Subsets of one typeface number their glyphs differently.
                s["program"] = m.FzFont(m.ll_fz_keep_font(raw.font))
                t = m.ll_fz_concat(raw.trm, mat)
                along, up = (t.a, t.b), (t.c, t.d)
                raw = raw.next
            s["opacity"] *= self.groups[-1]
            if clip is not None:
                x, y, r, b = clip.bounds
                chars = [
                    c
                    for c in s["chars"]
                    if c[3][2] >= x and c[3][0] <= r and c[3][3] >= y and c[3][1] <= b
                ]
                if not chars:
                    continue
                s["chars"] = chars
            if self.outside(s["bbox"]) and not self.tiles:
                continue
            if self.active:
                s["opacity"] *= float(self.coverage(s["bbox"], (8, 32)).mean())
                self.warn("マスクのかかった文字を均一な透明度で近似")
            s["pen"] = stroke
            self.emit(Text(span=s, along=along, up=up))

    def fill_text(self, ctx, text, mat, *args):
        self.inked(*args)
        self._text(text, mat)

    def inked(self, cs, color, *_):
        if m.ll_fz_colorspace_n(cs) == 4:
            for span in self.traces.get(self.seq, ()):
                span["color"] = profiled(cs, color)

    def stroke_text(self, ctx, text, state, mat, *args):
        self.inked(*args)
        self._text(text, mat, state.linewidth * math.sqrt(abs(mat.a * mat.d - mat.b * mat.c)))

    def ignore_text(self, *args):
        self.traces.pop(self.seq, None)
        self.seq += 1

    # ---- shadings and bitmaps ------------------------------------------
    def fill_shade(self, ctx, shade, mat, alpha, params):
        self.seq += 1
        args = (shade, mat, alpha * self.groups[-1], params)
        clip = self.clips[-1] if self.clips[-1] is not None else self.page
        if not clip.verbs:
            return
        # A clip built from a rule can lie partly off the slide.
        box = clip.bounds
        if box[2] <= box[0] or box[3] <= box[1] or self.outside(box):
            return
        canvas = Canvas(box, self.resolution)
        canvas.play("fill_shade", args)
        rgba = canvas.finish()
        if self.active:
            rgba[:, :, 3] = np.rint(rgba[:, :, 3] * self.coverage(box, rgba.shape[:2]))
        if rgba[:, :, 3].any():
            self.emit(Drawing(path=clip, fill=fit(rgba, box) or encode(rgba), label="Gradient"))

    def fill_image(self, ctx, image, mat, alpha, params):
        self.seq += 1
        args = (image, mat, alpha * self.groups[-1], params)
        frame = rectangle(0, 0, 1, 1).transform(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f)
        clip, active = self.clips[-1], len(self.active)
        own = self.active.get(len(self.clips))
        if isinstance(own, ImageMask) and image.mask and int(image.mask.this) == own.key:
            clip, active = self.clips[-2], active - 1
        area = intersect(frame, clip)
        if not area.verbs or self.outside(area.bounds):
            return
        w, h = math.hypot(mat.a, mat.b), math.hypot(mat.c, mat.d)
        square = abs(mat.a * mat.c + mat.b * mat.d) < 0.001 * max(1e-9, w * h)
        if min(w, h) < 1e-6:
            return
        cropped = clip is not None and not (rectangular(clip) and inside(frame.bounds, clip.bounds))
        angle = math.degrees(math.atan2(mat.b, mat.a))
        upright = abs(angle) < 0.01
        if square and not active and (upright or not cropped):
            cx, cy = mat.e + (mat.a + mat.c) / 2, mat.f + (mat.b + mat.d) / 2
            self.emit(
                Photo(
                    data=self.bitmap(image),
                    frame=(cx - w / 2, cy - h / 2, w, h),
                    angle=angle,
                    flip=mat.a * mat.d - mat.b * mat.c < 0,
                    clip=area if cropped else None,
                    alpha=args[2],
                )
            )
            return
        self.sampled("fill_image", args, area, max(image.w, image.h))

    def fill_image_mask(self, ctx, image, mat, cs, color, alpha, params):
        self.seq += 1
        args = (image, mat, cs, color, alpha * self.groups[-1], params)
        frame = rectangle(0, 0, 1, 1).transform(mat.a, mat.b, mat.c, mat.d, mat.e, mat.f)
        area = intersect(frame, self.clips[-1])
        if area.verbs and not self.outside(area.bounds):
            self.sampled("fill_image_mask", args, area, max(image.w, image.h))

    def sampled(self, kind, args, area, pixels):
        box = area.bounds
        if box[2] <= box[0] or box[3] <= box[1]:
            return
        canvas = Canvas(box, min(4096, max(64, min(pixels, 4 * self.resolution))))
        canvas.play(kind, args)
        rgba = canvas.finish()
        if self.active:
            rgba[:, :, 3] = np.rint(rgba[:, :, 3] * self.coverage(box, rgba.shape[:2]))
        if rgba[:, :, 3].any():
            self.emit(Drawing(path=area, fill=encode(rgba), label="Picture"))

    def bitmap(self, image):
        """Original JPEG bytes when possible, otherwise a lossless PNG."""
        source = m.FzImage(m.ll_fz_keep_image(image))
        if not image.mask:
            packed = m.ll_fz_compressed_image_buffer(image)
            if packed and packed.params.type == m.FZ_IMAGE_JPEG and image.n in (1, 3):
                raw = m.ll_fz_buffer_extract_copy(packed.buffer)
                if raw[:2] == b"\xff\xd8":
                    return bytes(raw)
        pix = pdf.Pixmap(source.fz_get_unscaled_pixmap_from_image())
        if pix.colorspace is None or pix.colorspace.n != 3:
            with profiles(pix.colorspace is not None and pix.colorspace.n == 4):
                pix = pdf.Pixmap(pdf.csRGB, pix)
        if image.mask:
            hole = m.FzImage(m.ll_fz_keep_image(image.mask))
            alpha = pdf.Pixmap(hole.fz_get_unscaled_pixmap_from_image())
            from PIL import Image

            base = Image.frombytes("RGB" if not pix.alpha else "RGBA", (pix.width, pix.height), pix.samples)
            soft = Image.frombytes("L", (alpha.width, alpha.height), alpha.samples)
            if soft.size != base.size:
                big = max(soft.width, base.width), max(soft.height, base.height)
                base, soft = base.resize(big), soft.resize(big)
            base = base.convert("RGBA")
            base.putalpha(soft)
            out = io.BytesIO()
            base.save(out, "PNG", compress_level=3)
            return out.getvalue()
        return pix.tobytes("png")


@contextmanager
def profiles(on):
    """CMYK looks as in a PDF viewer only through its profile. Greys and
    shadings must not pass through one. They would lose their colour."""
    pdf.TOOLS.set_icc(on)
    try:
        yield
    finally:
        pdf.TOOLS.set_icc(False)


def profiled(cs, color):
    with profiles(m.ll_fz_colorspace_n(cs) == 4):
        return pdf.jm_lineart_color(cs, color)


def trace(page, warn, resolution=768):
    pdf.TOOLS.set_icc(False)
    device = Device(page, resolution, warn)
    try:
        m.fz_run_page(page.this, device, m.FzMatrix(), m.FzCookie())
    finally:
        m.fz_close_device(device)
    if device.failure:
        warn(device.failure)
    for spans in device.traces.values():
        for s in spans:
            if s["type"] != 3:
                s["pen"] = None
                device.ops.append(Text(span=s, along=tuple(v * s["size"] for v in s["dir"])))
    return device.ops
