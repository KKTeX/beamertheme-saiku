"""Geometry shared by the SVG, DrawingML and TikZ adapters.

Paths use absolute (command, point, ...) tuples. R and E are shortcuts for
axis-aligned rectangles and ellipses, each given by two opposite corners.
"""

import math
import re

from .common import NS, add, q

NUMBER = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?"
COMMANDS = {"M": "moveTo", "L": "lnTo", "C": "cubicBezTo", "Q": "quadBezTo", "Z": "close"}
ARITY = {"M": 1, "L": 1, "C": 3, "Q": 2, "Z": 0}
KAPPA = 4 * (math.sqrt(2) - 1) / 3


def mapped(path, transform):
    return [(op, *(transform(x, y) for x, y in points)) for op, *points in path]


def box(path):
    x, y = zip(*(point for _, *points in path for point in points))
    return min(x), min(y), max(x), max(y)


def svg_path(data):
    """MuPDF uses compact path data, often without separators or repeated commands."""
    if len(data) > 2_000_000:
        raise ValueError
    tokens = re.findall(NUMBER + r"|[^,\s]", data)
    path = []
    start = current = (0, 0)
    command = None
    index = 0
    while index < len(tokens):
        if tokens[index].isalpha():
            command = tokens[index]
            index += 1
        if not command or (not path and command.upper() != "M"):
            raise ValueError
        op = command.upper()
        n = {"M": 2, "L": 2, "H": 1, "V": 1, "C": 6, "Q": 4, "S": 4, "T": 2, "Z": 0}[op]
        values = [float(t) for t in tokens[index : index + n]]
        if len(values) != n or any(not math.isfinite(v) for v in values):
            raise ValueError
        index += n
        if op == "Z":
            path.append(("Z",))
            current = start
            command = None
            continue
        if command.islower():
            values = [v + current[(i + (op == "V")) % 2] for i, v in enumerate(values)]
        if op in ("H", "V"):
            values = [values[0], current[1]] if op == "H" else [current[0], values[0]]
            op = "L"
        points = list(zip(values[::2], values[1::2]))
        if op in ("S", "T"):
            op = "C" if op == "S" else "Q"
            control = path[-1][-2] if path[-1][0] == op else current
            points.insert(0, tuple(2 * a - b for a, b in zip(current, control)))
        current = points[-1]
        if op == "M":
            start = current
            command = "l" if command == "m" else "L"
            if path and path[-1][0] == "M":
                path.pop()
        path.append((op, *points))
    # TikZ appends a move back to the centre after drawing a circle.
    if path and path[-1][0] == "M":
        path.pop()
    if not any(step[0] in "LCQ" for step in path):
        raise ValueError
    return path


def svg_transform(path, matrix, scale, stroked):
    if matrix is None:
        a, b, c, d, e, f = 1, 0, 0, 1, 0, 0
    else:
        match = re.fullmatch(r"\s*matrix\(([^()]*)\)\s*", matrix)
        if not match:
            raise ValueError
        a, b, c, d, e, f = map(float, re.split(r"[\s,]+", match[1].strip()))
    length = math.hypot(a, b)
    # A single Office pen cannot represent an anisotropic stroke.
    if stroked and (
        not math.isclose(length, math.hypot(c, d), rel_tol=1e-4) or abs(a * c + b * d) > 1e-4 * length**2
    ):
        raise ValueError
    if not all(map(math.isfinite, (a, b, c, d, e, f))) or a * d == b * c:
        raise ValueError
    return mapped(
        path, lambda x, y: ((a * x + c * y + e) * scale, (b * x + d * y + f) * scale)
    ), length * scale


def ellipse(left, top, right, bottom):
    x, y = (left + right) / 2, (top + bottom) / 2
    dx, dy = (right - x) * KAPPA, (bottom - y) * KAPPA
    return [
        ("M", (right, y)),
        ("C", (right, y + dy), (x + dx, bottom), (x, bottom)),
        ("C", (x - dx, bottom), (left, y + dy), (left, y)),
        ("C", (left, y - dy), (x - dx, top), (x, top)),
        ("C", (x + dx, top), (right, y - dy), (right, y)),
        ("Z",),
    ]


def simplify(path):
    """Recognize closed basic shapes without fitting arbitrary splines."""
    ops = "".join(item[0] for item in path)
    if ops not in ("MLLLZ", "MLLLLZ", "MCCCCZ"):
        return path
    l, t, r, b = box(path)
    if l == r or t == b:
        return path
    if ops == "MCCCCZ":
        reference = ellipse(l, t, r, b)
        # Either winding and any of the four starting points are legal.
        points = [p for _, *pts in path for p in pts]
        expected = [p for _, *pts in reference for p in pts][:-1]
        tolerance = 0.0002 * min(r - l, b - t)
        if any(
            all(math.dist(p, expected[(start + step * i) % 12]) <= tolerance for i, p in enumerate(points))
            for step in (-1, 1)
            for start in range(0, 12, 3)
        ):
            return [("E", (l, t), (r, b))]
    else:
        corners = [item[1] for item in path[:4]]
        if (
            set(corners) == {(l, t), (r, t), (r, b), (l, b)}
            and (ops == "MLLLZ" or path[4][1] == corners[0])
            and all(x == u or y == v for (x, y), (u, v) in zip(corners, corners[1:] + corners[:1]))
        ):
            return [("R", (l, t), (r, b))]
    return path


def ring(path):
    """Use opposite windings for two concentric SVG even-odd ellipses."""
    starts = [i for i, step in enumerate(path) if step[0] == "M"]
    if len(starts) == 1:
        return path
    if len(starts) != 2:
        raise ValueError
    parts = [path[: starts[1]], path[starts[1] :]]
    if any(simplify(p)[0][0] != "E" for p in parts):
        raise ValueError
    outer, inner = sorted(map(box, parts))
    l, t, r, b = outer
    x, y, u, v = inner
    if not (l < x < u < r and t < y < v < b and abs(l + r - x - u) < 1 and abs(t + b - y - v) < 1):
        raise ValueError
    return ellipse(*outer) + ellipse(x, v, u, y)


def translate(props, before, after, scale):
    """Preserve preset handles, rotation, guide formulas and text for pure translations."""
    if [step[0] for step in before] != [step[0] for step in after]:
        return False
    dx, dy = (round((b - a) / scale) for a, b in zip(before[0][1], after[0][1]))
    for old, new in zip(before, after):
        for (x, y), (u, v) in zip(old[1:], new[1:]):
            if round((u - x) / scale) != dx or round((v - y) / scale) != dy:
                return False
    off = props.find("a:xfrm/a:off", NS)
    for key, delta in (("x", dx), ("y", dy)):
        pos = int(off.get(key)) + delta
        if abs(pos) > 2**31 - 1:
            raise ValueError
        off.set(key, str(pos))
    return True


def write_geometry(props, path, radius=0):
    """Replace only xfrm and geometry. Input coordinates and radius are in EMU."""
    path = mapped(path, lambda x, y: (round(x), round(y)))
    l, t, r, b = box(path)
    w, h = r - l, b - t
    if max(map(abs, (l, t, r, b))) > 2**31 - 1 or not (w or h) or (path[0][0] in ("E", "R") and not w * h):
        raise ValueError
    for tag in ("a:xfrm", "a:custGeom", "a:prstGeom"):
        old = props.find(q(tag))
        if old is not None:
            props.remove(old)
    xf = add(props, "a:xfrm")
    add(xf, "a:off", x=l, y=t)
    add(xf, "a:ext", cx=w, cy=h)
    preset = {"E": "ellipse", "R": "roundRect" if radius else "rect"}.get(path[0][0])
    if len(path) == 2 and path[1][0] == "L":
        preset = "line"
        if path[0][1][0] > l:
            xf.set("flipH", "1")
        if path[0][1][1] > t:
            xf.set("flipV", "1")
    if preset:
        geom = add(props, "a:prstGeom", prst=preset)
        guides = add(geom, "a:avLst")
        if radius:
            if not 0 < radius <= min(w, h) / 2 + 0.5:
                raise ValueError
            add(guides, "a:gd", name="adj", fmla=f"val {round(100000 * radius / min(w, h))}")
    else:
        geom = add(props, "a:custGeom")
        for tag in ("avLst", "gdLst", "ahLst", "cxnLst"):
            add(geom, "a:" + tag)
        add(geom, "a:rect", l="l", t="t", r="r", b="b")
        out = add(add(geom, "a:pathLst"), "a:path", w=max(1, w), h=max(1, h))
        for op, *points in path:
            item = add(out, "a:" + COMMANDS[op])
            for x, y in points:
                add(item, "a:pt", x=x - l, y=y - t)
    props.insert(0, xf)
    props.insert(1, geom)


def polygon(points):
    return [("M", points[0]), *(("L", p) for p in points[1:]), ("Z",)]


def preset_path(geom, w, h):
    """Return a local path and (for roundRect only) the corner radius."""
    kind = geom.get("prst")
    guides = {}
    for guide in geom.findall("a:avLst/a:gd", NS):
        formula = re.fullmatch(r"val (-?[0-9]+)", guide.get("fmla", ""))
        if not formula:
            raise ValueError
        guides[guide.get("name")] = int(formula[1]) / 100000
    if kind in ("line", "straightConnector1", "lineInv"):
        if kind == "lineInv":
            return [("M", (0, h)), ("L", (w, 0))], 0
        return [("M", (0, 0)), ("L", (w, h))], 0
    if kind in ("rect", "roundRect", "ellipse"):
        radius = 0
        if kind == "roundRect":
            radius = min(w, h) * min(0.5, max(0, guides.get("adj", 0.16667)))
        return [("E" if kind == "ellipse" else "R", (0, 0), (w, h))], radius
    if kind == "donut":
        inset = min(w, h) * min(0.5, max(0, guides.get("adj", 0.25)))
        return ellipse(0, 0, w, h) + ellipse(inset, h - inset, w - inset, inset), 0
    if kind in ("rightArrow", "leftArrow", "downArrow", "upArrow"):
        vertical = kind in ("downArrow", "upArrow")
        width, height = (h, w) if vertical else (w, h)
        base = width - min(width, max(0, guides.get("adj2", 0.5)) * min(w, h))
        inset = height * (1 - min(1, max(0, guides.get("adj1", 0.5)))) / 2
        pts = [
            (0, inset),
            (base, inset),
            (base, 0),
            (width, height / 2),
            (base, height),
            (base, height - inset),
            (0, height - inset),
        ]
        if kind in ("leftArrow", "upArrow"):
            pts = [(width - x, y) for x, y in pts]
        if vertical:
            pts = [(y, x) for x, y in pts]
        return polygon(pts), 0
    if kind == "bentConnector2":
        return [("M", (0, 0)), ("L", (w, 0)), ("L", (w, h))], 0
    if kind == "bentConnector3":
        x = w * guides.get("adj1", 0.5)
        return [("M", (0, 0)), ("L", (x, 0)), ("L", (x, h)), ("L", (w, h))], 0
    if kind in ("bentConnector4", "bentConnector5"):
        x, y, u = (size * guides.get(f"adj{n}", 0.5) for n, size in ((1, w), (2, h), (3, w)))
        ends = [(w, y)] if kind == "bentConnector4" else [(u, y), (u, h)]
        return [("M", (0, 0)), *(("L", p) for p in [(x, 0), (x, y), *ends, (w, h)])], 0
    if kind == "curvedConnector2":
        return [("M", (0, 0)), ("C", (w / 2, 0), (w, h / 2), (w, h))], 0
    if kind == "curvedConnector3":
        x = w * guides.get("adj1", 0.5)
        return [
            ("M", (0, 0)), ("C", (x / 2, 0), (x, h / 4), (x, h / 2)), ("C", (x, 3 * h / 4), ((w + x) / 2, h), (w, h)),
        ], 0  # fmt: skip
    apex = w * min(1, max(0, guides.get("adj", 0.5)))
    points = {
        "triangle": [(0, h), (apex, 0), (w, h)],
        "rtTriangle": [(0, 0), (w, h), (0, h)],
        "diamond": [(0, h / 2), (w / 2, 0), (w, h / 2), (w / 2, h)],
    }
    if kind == "plus":
        a = min(w, h) * min(0.5, max(0, guides.get("adj", 0.25)))
        points[kind] = [
            (0, a),
            (a, a),
            (a, 0),
            (w - a, 0),
            (w - a, a),
            (w, a),
            (w, h - a),
            (w - a, h - a),
            (w - a, h),
            (a, h),
            (a, h - a),
            (0, h - a),
        ]
    return polygon(points[kind]), 0


def arc(start, rx, ry, angle, sweep):
    """DrawingML angles measure rays from the centre, not ellipse parameters."""
    if min(rx, ry) <= 0 or abs(sweep) > 21600000:
        raise ValueError

    def parameter(a):
        a = math.radians(a / 60000)
        return math.atan2(rx * math.sin(a), ry * math.cos(a))

    first, last = parameter(angle), parameter(angle + sweep)
    delta = last - first
    if abs(sweep) == 21600000:
        delta = math.copysign(math.tau, sweep)
    elif sweep and delta * sweep < 0:
        delta += math.copysign(math.tau, sweep)
    count = max(1, math.ceil(abs(delta) / (math.pi / 2)))
    dx, dy = start[0] - rx * math.cos(first), start[1] - ry * math.sin(first)

    def point(a, k):
        c, s = math.cos(a), math.sin(a)
        return dx + rx * (c - k * s), dy + ry * (s + k * c)

    k = 4 / 3 * math.tan(delta / (4 * count))
    for i in range(count):
        a, b = first + delta * i / count, first + delta * (i + 1) / count
        yield ("C", point(a, k), point(b, -k), point(b, 0))


def custom_path(geom, w, h):
    """Numeric path coordinates only. Never evaluate DrawingML guide formulas."""
    commands = {q("a:" + tag): op for op, tag in COMMANDS.items()}
    path = []
    modes = set()
    for part in geom.findall("a:pathLst/a:path", NS):
        modes.add((part.get("fill", "norm"), part.get("stroke", "1") not in ("false", "0")))
        sx = w / int(part.get("w")) if "w" in part.attrib else 1
        sy = h / int(part.get("h")) if "h" in part.attrib else 1
        if sx < 0 or sy < 0 or not len(part) or part[0].tag != q("a:moveTo"):
            raise ValueError
        current = start = (0, 0)
        for item in part:
            if item.tag == q("a:arcTo"):
                curves = list(arc(current, *(int(item.get(k)) for k in ("wR", "hR", "stAng", "swAng"))))
                path.extend(mapped(curves, lambda x, y, sx=sx, sy=sy: (x * sx, y * sy)))
                current = curves[-1][-1]
                continue
            op = commands[item.tag]
            pts = [(int(p.get("x")), int(p.get("y"))) for p in item.findall(q("a:pt"))]
            if len(pts) != ARITY[op]:
                raise ValueError
            if op == "M":
                start = pts[0]
            current = pts[-1] if pts else start
            path.append((op, *((x * sx, y * sy) for x, y in pts)))
    if len(modes) != 1 or not any(step[0] in "LCQ" for step in path):
        raise ValueError
    fill, stroke = modes.pop()
    if fill not in ("norm", "none"):
        raise ValueError
    return path, fill == "norm", stroke


def read_geometry(props, scale):
    xf = props.find(q("a:xfrm"))
    origin, size = xf.find(q("a:off")), xf.find(q("a:ext"))
    l, t = int(origin.get("x")), int(origin.get("y"))
    w, h = int(size.get("cx")), int(size.get("cy"))
    if min(w, h) < 0 or not (w or h):
        raise ValueError
    angle = math.radians((int(xf.get("rot", "0")) % 21600000) / 60000)
    c, s = math.cos(angle), math.sin(angle)
    flip_x = xf.get("flipH") in ("1", "true")
    flip_y = xf.get("flipV") in ("1", "true")

    def transform(x, y):
        x, y = (w / 2 - x if flip_x else x - w / 2), (h / 2 - y if flip_y else y - h / 2)
        return (l + w / 2 + c * x - s * y) * scale, (t + h / 2 + s * x + c * y) * scale

    preset = props.find(q("a:prstGeom"))
    if preset is None:
        path, fill, stroke = custom_path(props.find(q("a:custGeom")), w, h)
        radius = 0
    else:
        path, radius = preset_path(preset, w, h)
        stroke = True
        fill = not preset.get("prst").startswith(("line", "straightConnector", "bentConnector", "curvedConnector"))
    if path[0][0] in ("R", "E"):
        if abs(c * s) < 1e-10:
            x, y, u, v = box(mapped(path, transform))
            return [(path[0][0], (x, y), (u, v))], radius * scale, fill, stroke
        if path[0][0] == "E":
            path = ellipse(0, 0, w, h)
        else:
            path = polygon([(0, 0), (w, 0), (w, h), (0, h)])
    return mapped(path, transform), radius * scale, fill, stroke
