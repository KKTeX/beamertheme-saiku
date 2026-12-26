"""Numbers painted on a ball or a square as an automatic numbering of PowerPoint.

PowerPoint writes such a number as one character, ① to ⑳. A small embedded typeface
shows each of them as the painted shape with the number cut out of it, so an item
that is added gets the next one, and those behind it change. PowerPoint takes the
typeface from the first text of the item, see Writer.counted.
"""

import io
from dataclasses import replace
from functools import lru_cache

import numpy as np
import pathops as sk
from fontTools.ttLib import TTLibError

from . import lists
from .drawing_paths import ellipse
from .fonts import open_font
from .trace import Drawing, Text

# Type of the numbering → first character, and how many numbers are a single character
SCHEMES = {"circleNumDbPlain": (0x2460, 20), "arabicPlain": (0x31, 9)}
SCHEME = "circleNumDbPlain"  # change nothing but this to number with another type
FIRST, LAST = SCHEMES[SCHEME]

ALIKE = 40  # of 255: colours so close that one may stand for the other
DIGITS = "0123456789"
FAMILY = "Drawn Number"


def options(bullet):
    """Everything that an automatic number could show as this label."""
    if not bullet or bullet[0].picture:
        return []
    return [(SCHEME, bullet[0].count)] if bullet[0].count else lists.readings("".join(g.char for g in bullet))


def restarts(lines, line):
    """A list that begins right below another one. PowerPoint would go on counting, unless it stands in a box of its own."""
    new, size = options(line.bullet), line.size
    for old in reversed(lines) if new else ():
        if old.starts and abs(old.body - line.body) < 0.3 * size:
            last = options(old.bullet)
            return any(k == kind and n <= v for k, v in last for kind, n in new) and not any((k, v + 1) in new for k, v in last)
        if (old.body if old.starts else old.u0) < line.body - 0.3 * size:
            return False
    return False


# ---- colours -----------------------------------------------------------
def rgb(color):
    return np.frombuffer(bytes.fromhex(color), "uint8").astype(float)


def apart(a, b):
    """Distance of two colours, or of many from one. The eye sees green best."""
    return np.sqrt(((np.asarray(a) - b) ** 2 @ (0.3, 0.59, 0.11)))


def picture(shapes, box, base, points):
    """What the shapes look like on a flat ground: colours, and how much of the ground they cover."""
    from PIL import Image

    data = lists.paint(shapes, box, points / max(box[2] - box[0], box[3] - box[1]))
    with Image.open(io.BytesIO(data)) as im:
        sheet = np.asarray(im.convert("RGBA")).astype(float)
    cover = sheet[..., 3:] / 255
    return sheet[..., :3] * cover + base * (1 - cover), cover[..., 0]


def ground(ops, box):
    """The colour behind the box, None if there is no single one."""
    l, t, r, b = box
    above, base = [], np.full(3, 255.0)
    for op in reversed(ops):
        if isinstance(op, Text) or op.box[0] >= r or op.box[2] <= l or op.box[1] >= b or op.box[3] <= t:
            continue
        fill = op.fill if isinstance(op, Drawing) else None
        if isinstance(fill, tuple) and fill[1] > 0.999 and all(op.path.contains(p) for p in ((l, t), (r, t), (l, b), (r, b))):
            base = rgb(fill[0])
            break
        above.insert(0, op)
    if not above:
        return base
    shown = picture(above, box, base, 16)[0].reshape(-1, 3)  # a picture may be as large as the page
    mean = shown.mean(0)
    return mean if apart(shown, mean).max() < ALIKE else None


def painted(shapes, paper):
    """(outline, colour) of a label in one flat colour. A shading in one hue becomes its mean."""
    first = shapes[0]
    if isinstance(first, Drawing) and isinstance(first.fill, tuple) and apart(rgb(first.fill[0]), paper) < ALIKE / 4:
        shapes = [replace(first, fill=None), *shapes[1:]]  # a circle filled with paper is a ring
    if made := lists.plain(shapes):
        return made
    if len(shapes) != 1 or not isinstance(shapes[0], Drawing) or shapes[0].fill is None or shapes[0].stroke:
        return None
    path = shapes[0].path
    l, t, r, b = path.bounds
    shown, cover = picture(shapes, path.bounds, paper, 160)
    # Beamer's balls are squares that fade into the paper. They end where half of the colour is gone.
    far = apart(shown, paper)
    seen = (cover > 0.5) & (far > 0.5 * np.median(far[cover > 0.5]))
    if far.max() < ALIKE or not seen.any():
        return None
    mean = shown[seen].mean(0)
    tint = shown[seen] - shown[seen].mean(1, keepdims=True)
    hue = tint.mean(0)
    hue = hue / max(1e-9, np.linalg.norm(hue))
    if np.linalg.norm(tint - (tint @ hue)[:, None] * hue, axis=1).mean() > ALIKE / 3:
        return None  # several colours
    rows, columns = np.flatnonzero(seen.any(1)), np.flatnonzero(seen.any(0))
    high, wide = seen.shape
    x, u = (l + (r - l) * v / wide for v in (columns[0], columns[-1] + 1))
    y, w = (t + (b - t) * v / high for v in (rows[0], rows[-1] + 1))
    # A bright spot belongs to the ball, so every row counts from end to end.
    filled = np.maximum.accumulate(seen, 1) & np.maximum.accumulate(seen[:, ::-1], 1)[:, ::-1]
    share = filled.sum() / (np.ptp(columns) + 1) / (np.ptp(rows) + 1)
    color = bytes(int(round(v)) for v in mean).hex().upper()
    if abs(share - np.pi / 4) < 0.03:
        path = sk.Path()
        for op, *points in ellipse(x, y, u, w):
            {"M": path.moveTo, "C": path.cubicTo, "Z": path.close}[op](*(v for p in points for v in p))
        return path, color
    if abs(share - abs(path.area) / ((r - l) * (b - t))) > 0.05:
        return None
    k, m = (u - x) / (r - l), (w - y) / (b - t)
    return path.transform(k, 0, 0, m, x - k * l, y - m * t), color


# ---- digits ------------------------------------------------------------
@lru_cache(None)
def styles(path, index):
    """The digits of a font file, as they are and in its other styles such as old figures: [{digit: (outline, advance)}]"""
    try:
        with open_font(path, index) as font:
            best, units, source = font.getBestCmap() or {}, font["head"].unitsPerEm, font.getGlyphSet()
            swaps = []
            for lookup in font["GSUB"].table.LookupList.Lookup if "GSUB" in font and font["GSUB"].table.LookupList else ():
                for sub in lookup.SubTable:
                    swaps.append(getattr(getattr(sub, "ExtSubTable", sub), "mapping", {}))
            sets = [tuple(best[ord(c)] for c in DIGITS)]
            for _ in range(2):  # such as old figures that are all of the same width
                for names in list(sets):
                    changed = (tuple(m[g] if isinstance(m.get(g), str) else g for g in names) for m in swaps)
                    sets += [names for names in dict.fromkeys(changed) if names not in sets]
            result = []
            for names in sets[:200]:
                result.append({})
                for char, name in zip(DIGITS, names):
                    outline = sk.Path()
                    source[name].draw(outline.getPen(glyphSet=source))
                    k = 1 / units
                    result[-1][char] = outline.transform(k, 0, 0, k, 0, 0), source[name].width / units
            return result
    except (OSError, TTLibError, KeyError, ValueError, AttributeError, sk.PathOpsError):
        return []


def digits(fonts, face, spans):
    """Outline and advance of all ten digits, drawn as the ones of the label. None if some are nowhere to be found."""
    label = {chr(code): (span, gid) for span in spans for code, gid, *_ in span["chars"] if gid >= 0 and chr(code) in DIGITS}
    seen = {c: (fonts.outline(*place), fonts.advance(*place)) for c, place in label.items()}
    if not seen or any(outline is None or not outline.verbs for outline, _ in seen.values()):
        return None

    def same(a, b):
        return max(abs(v - w) for v, w in zip((*a[0].bounds, a[1]), (*b[0].bounds, b[1]))) < 0.02

    for style in styles(face.file, face.index) if face.file else ():
        if all(same(seen[c], style[c]) for c in seen):
            return {**style, **seen}
    # The PDF holds what the document uses, perhaps all of them.
    span = spans[0]
    font = fonts.font(span)
    names = {fonts.recover(span, gid): gid for gid in range(min(1000, font.m_internal.glyph_count))}
    if not set(DIGITS) <= set(names):
        return None
    whole = {c: (fonts.outline(span, names[c]), fonts.advance(span, names[c])) for c in DIGITS}
    return {**whole, **seen} if all(same(seen[c], whole[c]) for c in seen) else None


# ---- the typeface ------------------------------------------------------
def written(style, number, size, centre, foot, limit):
    """The number in em of the item, as TeX would centre it, but never wider than the shape."""
    path, x = sk.Path(), 0
    for char in str(number):
        outline, advance = style[char]
        path.addPath(outline.transform(size, 0, 0, size, size * x, foot))
        x += advance
    l, _, r, _ = path.bounds
    k = min(1, limit / (r - l))
    return path.transform(k, 0, 0, 1, centre - k * size * x / 2, 0)


def stamped(shape, number, hollow):
    """The shape without the number, or with it where the number stands on nothing."""
    big = [path.transform(1000, 0, 0, 1000, 0, 0) for path in (shape, number)]
    path = sk.op(*big, sk.PathOp.UNION if hollow else sk.PathOp.DIFFERENCE)
    path.simplify(fix_winding=True, keep_starting_points=False)
    return path.transform(0.001, 0, 0, 0.001, 0, 0)


def typeface(fonts, shape, style, who, size, centre, foot, hollow):
    """The face for one look. Everything is in em of the item, with the baseline at 0 and the shape beginning at 0."""
    look = (*shape.bounds, abs(shape.area), size, centre, foot)
    for other, places, face in fonts.numbers:
        if other == (who, hollow) and max(abs(a - b) for a, b in zip(places, look)) < 0.012:
            return face
    wide = shape.bounds[2]
    # What comes after the last number is written with ordinary digits.
    glyphs = {char: (outline, None) for char, (outline, _) in style.items()}
    widths = {char: advance for char, (_, advance) in style.items()}
    for n in range(1, LAST + 1):
        char = chr(FIRST + n - 1)
        glyphs[char] = stamped(shape, written(style, n, size, centre, foot, wide - shape.bounds[0]), hollow), None
        widths[char] = wide
    face = fonts.stamps(f"{FAMILY} {len(fonts.numbers) + 1}", widths, glyphs)
    fonts.numbers.append(((who, hollow), look, face))
    return face


# ---- labels ------------------------------------------------------------
def counter(flow, words, shapes, line):
    """The label as one letter, None if it can only stay as it is painted."""
    fonts, glyphs = flow.fonts, words[0].glyphs
    text, g, size = words[0].text, glyphs[0], line.glyphs[0].size
    ops = [op for _, op in shapes]
    if len(words) != 1 or not text.isdecimal() or not text.isascii() or text[0] == "0" or int(text) > LAST:
        return None
    if len({k.style for k in glyphs}) != 1 or g.pen or g.slant or g.alpha < 0.999 or not g.face.embeddable:
        return None
    if line.angle or line.vertical or words[0].angle or any(op.owner != line.tag[0] for op in (*ops, flow.ops[g.index])):
        return None
    l, t, r, b = box = lists.union([op.box for op in ops])
    if max(r - l, b - t) > 2.2 * size or r > line.u0 + 0.1 * size or not line.v - 1.6 * size < b < line.v + 0.5 * size:
        return None
    first = min(i for i, _ in shapes)
    paper = ground(flow.ops[:first], box)
    made = paper is not None and painted(ops, paper)
    if not made:
        return None
    path, color = made
    l, _, r, _ = path.bounds
    # TeX lets a number too wide for its box stick out on the right.
    centre = (g.u + words[0].u1) / 2 if words[0].width < r - l else (l + r) / 2
    hollow = not path.contains((centre, words[0].v - 0.35 * g.size))
    if apart(rgb(g.color), rgb(color) if hollow else paper) > ALIKE:
        return None
    spans = [flow.ops[i].span for i in dict.fromkeys(k.index for k in glyphs)]
    if (style := digits(fonts, g.face, spans)) is None:
        return None
    shape = path.transform(1 / size, 0, 0, -1 / size, -l / size, line.v / size)
    who = g.face.file or g.face.source, g.face.index, tuple(round(style[c][1], 3) for c in DIGITS)
    face = typeface(fonts, shape, style, who, g.size / size, (centre - l) / size, (line.v - words[0].v) / size, hollow)
    return replace(
        g, char=chr(FIRST + int(text) - 1), u=l, v=line.v, size=size, natural=r - l, end=r, face=face, color=color,
        index=max(i for i, _ in shapes), link=None, shift=0.0, mark=None, count=int(text),
    )  # fmt: skip


def adopt(flow, labels):
    """Turn (words, shapes, line of the item) into bullets where possible. Returns the lines that are gone."""
    if not flow.fonts.embed:
        return set()
    runs, open_ = [], {}  # a list is known by where its labels end
    for label in sorted(labels, key=lambda k: k[2].v):
        words, shapes, line = label
        number = words[0].text
        number = int(number) if number.isdecimal() else 0
        edge = line.tag, round(max(op.box[2] for _, op in shapes))
        run = next((open_[tag, x] for tag, x in ((edge[0], edge[1] + d) for d in (0, -1, 1)) if (tag, x) in open_), None)
        if run is None or number != run[-1][0] + 1:
            runs.append(run := [])
        open_[edge] = run
        run.append((number, label))
    gone = set()
    for run in runs:
        if run[-1][0] > LAST:
            continue  # one part of a list would count without the other
        for _, (words, shapes, line) in run:
            try:
                mark = counter(flow, words, shapes, line)
            except (ValueError, RuntimeError, OSError, ArithmeticError, sk.PathOpsError):
                continue
            if mark:
                line.bullet, line.begins = [mark], False
                flow.taken.update(id(op) for _, op in shapes)
                gone.add(id(words[0]))
    return gone
