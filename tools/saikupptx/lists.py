"""Items of lists: their labels as native bullets and numbers, and their levels.

TeX paints most bullets. A plain shape becomes a character of a small embedded
typeface, so its colour and size can still be changed. A shaded ball becomes a
picture bullet. PowerPoint sets a picture 0.7 times as high as the first run,
on the baseline, whatever the line spacing (measured on Mac 16.118).
"""

import io
import re

import numpy as np
import pathops as sk
import pymupdf as pdf

from .curves import steps
from .drawing_paths import simplify
from .shading import Gradient
from .trace import Drawing, Photo

PICTURE = 0.7
SIZES = 0.25, 4  # limits of buSzPct
ROMAN = re.compile(r"m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})")
FORM = re.compile(r"([(（]?)([0-9]+|[A-Za-z]+)([.)．）]?)")


# ---- painted bullets ---------------------------------------------------
def union(boxes):
    return tuple(f(b[i] for b in boxes) for i, f in enumerate((min, min, max, max)))


def plain(shapes):
    """(outline, colour) of shapes that one opaque colour paints, else None."""
    path, colors = sk.Path(), set()
    for op in shapes:
        if not isinstance(op, Drawing):
            return None
        if op.fill is not None:
            if not isinstance(op.fill, tuple) or op.fill[1] < 0.999:
                return None
            colors.add(op.fill[0])
            path.addPath(op.path)
        if op.stroke:
            if op.stroke.alpha < 0.999:
                return None
            colors.add(op.stroke.color)
            path.addPath(op.stroke.outline(op.path))
    if len(colors) != 1 or not path.verbs:
        return None
    try:
        path.simplify(fix_winding=True, keep_starting_points=False)
    except sk.PathOpsError:
        return None
    return path, colors.pop()


def likeness(path):
    """The character that stands in where the embedded typeface is missing."""
    l, t, r, b = path.bounds
    w, h = r - l, b - t
    outer = [c for c in path.contours if c.bounds == path.bounds]
    whole = len(list(path.contours)) == 1
    if w > 2.5 * h:
        return "–"
    area = abs(outer[0].area) / max(1e-9, w * h) if outer else 1
    shape = simplify([(op, *((round(x, 4), round(y, 4)) for x, y in pts)) for op, *pts in steps(outer[0])]) if outer else []
    corners = [pts[-1] for _, *pts in steps(outer[0]) if pts] if outer else []
    if len(set(corners)) in (3, 4) and area < 0.6 and all(s[0] in "MLZ" for s in shape):
        middle = [x for x, _ in corners if l + 0.2 * w < x < r - 0.2 * w]
        if middle:
            return "◆" if whole else "◇"
        return "►" if any(abs(x - r) < 0.01 * w and t + 0.2 * h < y < b - 0.2 * h for x, y in corners) else "◄"
    if area > 0.95:
        return "■" if whole else "□"
    return "•" if whole else "○"


def paint(shapes, box, scale):
    """A small transparent bitmap of the shapes alone."""
    from PIL import Image

    l, t, r, b = box
    size = max(2, round((r - l) * scale)), max(2, round((b - t) * scale))
    sheet = Image.new("RGBA", size)

    def mask(path):
        data = "".join(op + " ".join(f"{v:.4f}" for p in points for v in p) for op, *points in steps(path))
        rule = ' fill-rule="evenodd"' if path.fillType == sk.FillType.EVEN_ODD else ""
        svg = (
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{r - l}" height="{b - t}" '
            f'viewBox="{l} {t} {r - l} {b - t}"><path d="{data}"{rule}/></svg>'
        )
        with pdf.open(stream=svg.encode(), filetype="svg") as doc:
            rect = doc[0].rect
            shot = doc[0].get_pixmap(matrix=pdf.Matrix(size[0] / rect.width, size[1] / rect.height), alpha=True)
        return Image.frombytes("RGBA", (shot.width, shot.height), shot.samples).getchannel("A").resize(size)

    def place(picture, frame):
        x, y, u, v = ((frame[0] - l) * scale, (frame[1] - t) * scale, (frame[2] - l) * scale, (frame[3] - t) * scale)
        whole = Image.new("RGBA", size)
        wide, high = max(1, round(u) - round(x)), max(1, round(v) - round(y))
        whole.paste(picture.resize((wide, high)), (round(x), round(y)))
        return whole

    def lay(picture, cover):
        nonlocal sheet
        if cover is not None:
            alpha = np.asarray(picture.getchannel("A"), "uint16") * np.asarray(cover, "uint16") // 255
            picture.putalpha(Image.fromarray(alpha.astype("uint8")))
        sheet = Image.alpha_composite(sheet, picture)

    def flat(color, alpha):
        return Image.new("RGBA", size, (*bytes.fromhex(color), round(255 * min(1, max(0, alpha)))))

    for op in shapes:
        if isinstance(op, Photo):
            x, y, w, h = op.frame
            picture = Image.open(io.BytesIO(op.data)).convert("RGBA")
            if op.flip:
                picture = picture.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
            if op.alpha < 1:
                picture.putalpha(picture.getchannel("A").point(lambda v, a=op.alpha: round(v * a)))
            lay(place(picture, (x, y, x + w, y + h)), None if op.clip is None else mask(op.clip))
            continue
        if isinstance(op.fill, tuple):
            lay(flat(*op.fill), mask(op.path))
        elif op.fill is not None:
            if isinstance(op.fill, Gradient):
                picture = Image.fromarray(op.fill.render(op.path.bounds, (96, 96)), "RGBA")
            else:
                picture = Image.open(io.BytesIO(op.fill)).convert("RGBA")
            lay(place(picture, op.path.bounds), mask(op.path))
        if op.stroke:
            lay(flat(op.stroke.color, op.stroke.alpha), mask(op.stroke.outline(op.path)))
    out = io.BytesIO()
    sheet.save(out, "PNG")
    return out.getvalue()


def likely(shapes, box):
    """A key that is equal for two copies of one bullet."""
    l, t, *_ = box
    key = []
    for op in shapes:
        fill = getattr(op, "fill", None)
        if isinstance(fill, Gradient):
            fill = fill.kind, round(fill.angle), tuple((round(p, 2), rgb, round(a, 2)) for p, rgb, a in fill.stops)
        elif isinstance(fill, bytes) or isinstance(op, Photo):
            fill = coarse(fill or op.data)
        pen = getattr(op, "stroke", None)
        frame = tuple(round(v - o, 1) for v, o in zip(op.box, (l, t, l, t)))
        key.append((type(op).__name__, fill, pen and (pen.color, round(pen.width, 1), round(pen.alpha, 2)), frame))
    return tuple(round(v - o, 1) for v, o in zip(box, (l, t, l, t))), tuple(key)


def coarse(data):
    """The colours of a bitmap, too rough to notice where on the page it was drawn."""
    from PIL import Image

    with Image.open(io.BytesIO(data)) as im:
        small = np.asarray(im.convert("RGBa").resize((3, 3), Image.Resampling.BOX), "int16")
    return tuple((small.ravel() / 24).round().astype(int).tolist())


# ---- numbers -----------------------------------------------------------
def roman(text):
    """1994 for "mcmxciv", None for other words."""
    if not text or not ROMAN.fullmatch(text):
        return None
    values = [{"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}[c] for c in text]
    return sum(-v if v < max(values[i:]) else v for i, v in enumerate(values))


def readings(text):
    """Everything that an automatic number of Office could show as this text."""
    match = FORM.fullmatch(text)
    if not match:
        return []
    before, body, after = match[1], match[2], match[3]
    if before and after not in (")", "）"):
        return []
    form = "ParenBoth" if before else "Plain" if not after else "ParenR" if after in ")）" else "Period"
    if body.isdigit():
        return [("arabic" + form, int(body))] if body[0] != "0" and len(body) < 4 else []
    if not after or body != body.lower() and body != body.upper():
        return []
    case, low = "Lc" if body == body.lower() else "Uc", body.lower()
    found = [("alpha" + case + form, ord(low) - 96)] if len(low) == 1 else []
    return found + ([("roman" + case + form, roman(low))] if roman(low) else [])


def number(paragraphs, options):
    """Continue one number after another, so that a new item renumbers the rest."""
    state = {}
    for para in paragraphs:
        for level in [k for k in state if k > para.level]:
            del state[level]
        found = options(para.lines[0].bullet)
        last = state.pop(para.level, None)
        if not found:
            continue
        kind, start, count = last or (None, 0, 0)
        if (kind, start + count) in found:
            para.number = kind, start
            state[para.level] = kind, start, count + 1
            continue
        # "i." begins a list more often than it is the ninth letter.
        kind, start = min(found, key=lambda o: (o[1] != 1, o[1] > 3999))
        para.number = kind, start
        state[para.level] = kind, start, 1


# ---- levels ------------------------------------------------------------
def rank(blocks):
    """Levels of lists of which only the page is known, from where their text begins."""
    columns = []  # left, right, edges of the levels
    for block in blocks:
        items = [p.lines[0] for p in block.paragraphs if p.lines[0].starts]
        if not items or block.angle or block.vertical:
            continue
        l, _, r, _ = block.bounds
        near = lambda edges, line: next((n for n, e in enumerate(edges) if abs(e - line.body) < 0.3 * line.size), None)
        edges = next((e for x, u, e in reversed(columns) if l < u and r > x and near(e, items[0]) is not None), [])
        level = None
        for para in block.paragraphs:
            first = para.lines[0]
            place = near(edges, first)
            if first.starts and place is None:
                edges = [e for e in edges if e < first.body] + [first.body]
                place = len(edges) - 1
            level = place if first.starts or level is not None else None  # None: text behind the list
            para.level = min(8, level or 0)
        columns.append((l, r, edges))
