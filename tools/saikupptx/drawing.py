"""Editable MuPDF SVG paths ↔ DrawingML ↔ a small, reversible TikZ grammar."""

import math
import re
from copy import deepcopy

from lxml import etree as ET

from .common import NS, add, num, q
from .drawing_paths import (
    mapped,
    read_geometry,
    ring,
    simplify,
    svg_path,
    svg_transform,
    translate,
    write_geometry,
)
from .drawing_style import (
    ARROWS,
    CAPS,
    JOINS,
    Style,
    checked,
    read_style,
    svg_style,
    write_style,
)

SVG = "{http://www.w3.org/2000/svg}"
INVALID = (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError)
PATH_ATTRIBUTES = {
    "id",
    "d",
    "transform",
    "fill",
    "stroke",
    "fill-rule",
    "opacity",
    "fill-opacity",
    "stroke-opacity",
    "stroke-width",
    "stroke-miterlimit",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-dasharray",
    "stroke-dashoffset",
}


def native_path(element, bounds, scale, shape_id, name):
    """Convert one non-glyph path. SVG coordinates already include the viewBox origin."""
    try:
        if (
            element.tag != SVG + "path"
            or set(element.attrib) - PATH_ATTRIBUTES
            or not 0 < scale < math.inf
            or len(element)
        ):
            return None
        path, pen = svg_transform(
            svg_path(element.get("d")),
            element.get("transform"),
            scale,
            element.get("stroke", "none") != "none",
        )
        paint = svg_style(element, pen)
        if len(path) == 2 and path[1][0] == "L" and not paint.stroke:
            return None
        if paint.fill and element.get("fill-rule") == "evenodd":
            path = ring(path)
        shape = ET.Element(q("sp"), nsmap={"p": NS["p"], "a": NS["a"]})
        nv = add(shape, "nvSpPr")
        add(nv, "cNvPr", id=shape_id, name=name)
        add(nv, "cNvSpPr")
        add(nv, "nvPr")
        props = add(shape, "spPr")
        write_geometry(props, simplify(path) if not paint.dash else path)
        write_style(props, paint)
        return shape
    except INVALID:
        return None


def number(value):
    if not -6000 <= value <= 6000:
        raise ValueError
    return num(value)


def point(p):
    return f"({number(p[0])},{number(p[1])})"


def dimension(value):
    return number(checked(value, 6000)) + r"\saikuunit"


def path_code(path):
    if path[0][0] in ("E", "R"):
        op, (x, y), (u, v) = path[0]
        if op == "R":
            return f"{point((x, y))} rectangle {point((u, v))}"
        rx, ry = (u - x) / 2, (v - y) / 2
        return f"{point((x + rx, y + ry))} ellipse [x radius={dimension(rx)},y radius={dimension(ry)}]"
    chunks = []
    current = start = (0, 0)
    for op, *pts in path:
        if op == "M":
            start = pts[0]
            chunks.append(point(start))
        elif op == "L":
            chunks.append("-- " + point(pts[0]))
        elif op == "Z":
            chunks.append("-- cycle")
        else:
            if op == "Q":
                # TikZ's single control shortcut duplicates the cubic control.
                # Convert a true quadratic exactly instead.
                ctrl, end = pts
                pts = [tuple((a + 2 * b) / 3 for a, b in zip(p, ctrl)) for p in (current, end)] + [end]
            chunks.append(f".. controls {point(pts[0])} and {point(pts[1])} .. {point(pts[2])}")
        current = pts[-1] if pts else start
    return " ".join(chunks)


def style_code(paint, radius):
    if not (paint.fill or paint.stroke):
        raise ValueError
    options = []
    for key, color, alpha in (
        ("fill", paint.fill, paint.fill_alpha),
        ("draw", paint.stroke, paint.stroke_alpha),
    ):
        if color:
            r, g, b = bytes.fromhex(color)
            options.append(f"{key}={{rgb,255:red,{r};green,{g};blue,{b}}}")
            if alpha != 1:
                options.append(f"{key} opacity={number(alpha)}")
    if paint.stroke:
        if paint.width <= 0:
            raise ValueError
        options.append("line width=" + dimension(paint.width))
        if paint.cap != "butt":
            options.append("line cap=" + paint.cap)
        if paint.join != "miter":
            options.append("line join=" + paint.join)
        elif paint.miter != 10:
            options.append("miter limit=" + number(paint.miter))
        if paint.dash:
            if min(paint.dash[1::2]) <= 0:
                raise ValueError
            segments = (("off " if i % 2 else "on ") + dimension(v) for i, v in enumerate(paint.dash))
            options.append("dash pattern=" + " ".join(segments))
        if paint.head != "none" or paint.tail != "none":
            options.append(ARROWS[paint.head].replace(">", "<") + "-" + ARROWS[paint.tail])
    if radius:
        options.append("rounded corners=" + dimension(radius))
    return ",".join(options)


def tikz(shape, scale):
    """Emit one line of TikZ with positive y down. Text is handled by the caller."""
    try:
        if shape.tag not in (q("sp"), q("cxnSp")) or not 0 < scale < math.inf:
            return None
        path, radius, fill, stroke = read_geometry(shape.find(q("spPr")), scale)
        paint = read_style(shape, scale, fill, stroke)
        code = r"\path[" + style_code(paint, radius) + "] " + path_code(path) + ";"
        return code if len(code) <= 100000 else None
    except INVALID:
        return None


# The reverse direction is deliberately a parser, never a TeX expansion.
DECIMAL = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
PAIR = re.compile(rf"\(\s*({DECIMAL})\s*,\s*({DECIMAL})\s*\)\s*")
DIM = rf"({DECIMAL})\s*\\saikuunit"
ELLIPSE = re.compile(rf"ellipse\s*\[\s*x radius\s*=\s*{DIM}\s*,\s*y radius\s*=\s*{DIM}\s*\]")
RGB = re.compile(r"\{rgb,255:red,([0-9]{1,3});green,([0-9]{1,3});blue,([0-9]{1,3})\}")
DASH = re.compile(rf"on\s+{DIM}\s+off\s+{DIM}\s*")


def parse_options(options):
    paint = Style()
    radius = 0
    seen = set()
    tokens = re.findall(r"(?:[^,{}]|\{[^{}]*\})+", options)
    if ",".join(tokens) != options:
        raise ValueError
    for token in tokens:
        key, sep, value = token.strip().partition("=")
        key, value = key.strip(), value.strip()
        if key in seen or (not sep and "arrow" in seen):
            raise ValueError
        seen.add(key)
        if key in ("draw", "fill"):
            if value == "none":
                continue
            color = RGB.fullmatch(value.replace(" ", ""))
            channels = bytes(map(int, color.groups()))
            setattr(paint, "stroke" if key == "draw" else "fill", channels.hex().upper())
        elif key in ("fill opacity", "draw opacity", "miter limit"):
            name = {"fill opacity": "fill_alpha", "draw opacity": "stroke_alpha", "miter limit": "miter"}[key]
            setattr(paint, name, checked(re.fullmatch(DECIMAL, value)[0], 1000 if name == "miter" else 1))
        elif key in ("line width", "rounded corners"):
            size = checked(re.fullmatch(DIM, value)[1], 6000)
            if key == "line width":
                paint.width = size
            else:
                radius = size
        elif key == "line cap" and value in CAPS.values():
            paint.cap = value
        elif key == "line join" and value in JOINS:
            paint.join = value
        elif key == "dash pattern":
            pos = 0
            lengths = []
            while pos < len(value):
                m = DASH.match(value, pos)
                lengths.extend(checked(n, 6000) for n in m.groups())
                pos = m.end()
            paint.dash = tuple(lengths)
        elif not sep and re.fullmatch(r"(?:<|stealth|latex)?-(?:>|stealth|latex)?", key):
            seen.add("arrow")
            arrows = {v: k for k, v in ARROWS.items()}
            paint.head, paint.tail = (arrows[x] for x in key.replace("<", ">").split("-"))
        else:
            raise ValueError
    if (not paint.stroke and not paint.fill) or (paint.stroke and paint.width <= 0):
        raise ValueError
    return paint, radius


def parse_path(data):
    pos = 0

    def pair():
        nonlocal pos
        match = PAIR.match(data, pos)
        x, y = map(float, match.groups())
        if max(abs(x), abs(y)) > 6000:
            raise ValueError
        pos = match.end()
        return x, y

    first = pair()
    if data.startswith("rectangle", pos):
        pos = re.compile(r"rectangle\s*").match(data, pos).end()
        last = pair()
        if pos != len(data):
            raise ValueError
        return [("R", first, last)]
    if match := ELLIPSE.fullmatch(data, pos):
        x, y = first
        a, b = (checked(n, 6000) for n in match.groups())
        if min(a, b) <= 0:
            raise ValueError
        return [("E", (x - a, y - b), (x + a, y + b))]
    path = [("M", first)]
    while pos < len(data):
        if data[pos] == "(":
            path.append(("M", pair()))
        elif data.startswith("--", pos):
            pos = re.compile(r"--\s*").match(data, pos).end()
            if data.startswith("cycle", pos):
                pos = re.compile(r"cycle\s*").match(data, pos).end()
                path.append(("Z",))
            else:
                path.append(("L", pair()))
        else:
            pos = re.compile(r"\.\.\s*controls\s*").match(data, pos).end()
            a = pair()
            pos = re.compile(r"and\s*").match(data, pos).end()
            b = pair()
            pos = re.compile(r"\.\.\s*").match(data, pos).end()
            path.append(("C", a, b, pair()))
    if not any(op in ("C", "L") for op, *_ in path):
        raise ValueError
    return path


def parse(code):
    if len(code) > 100000:
        raise ValueError
    match = re.fullmatch(r"\\path\s*\[([^\]]*)\]\s*(.+);", code.strip())
    paint, radius = parse_options(match[1])
    return parse_path(match[2].strip()), paint, radius


def apply_tikz(shape, before, after, scale):
    """Apply a supported edit atomically. scale is the same EMU→TikZ ratio as for tikz()."""
    try:
        if before is None or before != tikz(shape, scale):
            return False
        if after == before:
            return True
        old_path, old, old_radius = parse(before)
        path, paint, radius = parse(after)
        original = shape.find(q("spPr"))
        props = deepcopy(original)
        rebuild = radius != old_radius or (path != old_path and not translate(props, old_path, path, scale))
        if rebuild:
            if radius and path[0][0] != "R":
                return False
            write_geometry(props, mapped(path, lambda x, y: (x / scale, y / scale)), radius / scale)
        # Only materialize styles when replacing geometry with a per-path override.
        override = any(
            p.get("fill") == "none" or p.get("stroke") in ("0", "false") for p in original.iter(q("a:path"))
        )
        if rebuild and override:
            write_style(props, paint, 1 / scale)
        elif paint != old:
            if override:
                # A local a:path switch would otherwise mask the edited color.
                for item in props.iter(q("a:path")):
                    if paint.fill:
                        item.attrib.pop("fill", None)
                    if paint.stroke:
                        item.attrib.pop("stroke", None)
            write_style(props, paint, 1 / scale, old)
        shape.replace(original, props)
        return True
    except INVALID:
        return False
