"""Native shapes for what saiku paints around an object: rings, underlines,
traces, sparkles. PowerPoint animates only shapes at the top level of a slide.
A mark is therefore a shape of its own that repeats the later effects of its
object. The geometry comes from marks.mjs in pixels of the preview page."""

import json
import math
from copy import deepcopy
from dataclasses import dataclass, field
from itertools import repeat

from lxml import etree as ET

from .changes import write_change
from .common import NS, add, dump, num, point_at, q, xml
from .drawing_paths import mapped, polygon, write_geometry
from .drawing_style import Style, write_style
from .extras import find_hint, fingerprint, hint_table, portable_fingerprint, sign_hint
from .together import moves, step, together

URI = "{A2C9E1F0-5B7D-4E35-9C46-0D8B7A6E52F1}"
PREFIX = "saiku.mark."
COLORS = ("srgbClr", "schemeClr", "sysClr", "prstClr", "scrgbClr", "hslClr")
SCALE, TURN = "ScaleX ScaleY", "r"


# ---- Colors ----------------------------------------------------------


def shade(kind, color, value):
    """The colors of the player's canvas filters at the end of an emphasis."""
    if kind in ("color", "brush", "color-wave", "color-pulse"):
        return color.lstrip("#").upper()
    if kind == "shimmer":
        return "FFFFFF"
    r, g, b = (int(value[i : i + 2], 16) / 255 for i in (0, 2, 4))
    if kind == "darken":
        rgb = [v * 0.45 for v in (r, g, b)]
    elif kind in ("lighten", "blast"):
        rgb = [v * (3 if kind == "blast" else 2) for v in (r, g, b)]
    elif kind == "contrast":
        rgb = [(v - 0.5) * 3 + 0.5 for v in (r, g, b)]
    elif kind in ("desaturate", "complement"):
        grey = 0.2126 * r + 0.7152 * g + 0.0722 * b
        turned = 0.426 * r + 1.4304 * g + 0.1444 * b
        rgb = [grey] * 3 if kind == "desaturate" else [turned - v for v in (r, g, b)]
    else:
        return value
    return "".join(f"{round(255 * min(1, max(0, v))):02X}" for v in rgb)


def paints(shape):
    return [el for tag in COLORS for el in shape.iter(q("a:" + tag))]


def recolor(shape, kind, color, alpha):
    for run in [*shape.iter(q("a:rPr")), *shape.iter(q("a:endParaRPr"))]:
        if not any(run.find(q("a:" + tag)) is not None for tag in ("solidFill", "gradFill", "noFill")):
            fill = add(run, "a:solidFill")
            add(fill, "a:srgbClr", val="000000")
            run.insert(1 if run.find(q("a:ln")) is not None else 0, fill)
    for el in paints(shape):
        value = shade(kind, color, el.get("val", "")) if el.tag == q("a:srgbClr") else None
        if value is None and kind in ("color", "brush", "color-wave", "color-pulse", "shimmer"):
            value = shade(kind, color, "")
        if value is None:
            continue
        opacity = el.find(q("a:alpha"))
        left = alpha * (int(opacity.get("val")) / 100000 if opacity is not None else 1)
        for child in list(el):
            el.remove(child)
        el.tag = q("a:srgbClr")
        el.attrib.clear()
        el.set("val", value)
        if left < 1:
            add(el, "a:alpha", val=round(left * 100000))


def single_color(shape):
    """The only color of a plain text box or shape, which Office can animate."""
    if shape.tag != q("sp") or any(shape.find(".//" + q("a:" + t)) is not None for t in ("gradFill", "blip")):
        return None
    paint = paints(shape)
    values = {el.get("val") for el in paint}
    if len(values) != 1 or any(el.tag != q("a:srgbClr") for el in paint):
        return None
    return values.pop()


# ---- Shapes ----------------------------------------------------------


def turned(path, angle, sx, sy):
    c, s = math.cos(math.radians(angle)), math.sin(math.radians(angle))
    return mapped(path, lambda x, y: (x * sx * c - y * sy * s, x * sx * s + y * sy * c))


def outline(part):
    """Commands of drawing_paths from the compact lists of marks.mjs."""
    if "ellipse" in part or "rect" in part:
        l, t, r, b = part.get("ellipse") or part["rect"]
        return [("E" if "ellipse" in part else "R", (l, t), (r, b))]
    return [(op, *zip(v[::2], v[1::2])) for op, *v in part["path"]]


def curves(path):
    from .drawing_paths import ellipse

    if path[0][0] not in ("E", "R"):
        return path
    kind, (l, t), (r, b) = path[0]
    return ellipse(l, t, r, b) if kind == "E" else polygon([(l, t), (r, t), (r, b), (l, b)])


def centered(props, x, y):
    """Widen the box until (x, y) is its middle, so that a mark turns and
    grows around the middle of its object."""
    off, ext = props.find("a:xfrm/a:off", NS), props.find("a:xfrm/a:ext", NS)
    outline = props.find(".//" + q("a:path"))
    for axis, size, middle in (("x", "cx", x), ("y", "cy", y)):
        start, length = int(off.get(axis)), int(ext.get(size))
        half = round(max(middle - start, start + length - middle))
        shift = start - round(middle) + half
        off.set(axis, str(round(middle) - half))
        ext.set(size, str(2 * half))
        outline.set("w" if axis == "x" else "h", str(max(1, 2 * half)))
        for point in outline.iter(q("a:pt")):
            point.set(axis, str(int(point.get(axis)) + shift))


def drawn(ident, name, part, center, scale, middle):
    shape = add_shape(ident, name)
    props = add(shape, "spPr")
    path = outline(part)
    if middle:
        path = curves(path)
    write_geometry(props, mapped(path, lambda x, y: (center[0] + x * scale[0], center[1] + y * scale[1])))
    alpha = part.get("alpha", 1)
    line, fill = part.get("line"), part.get("fill")
    write_style(
        props,
        Style(
            fill=fill and fill.lstrip("#"),
            stroke=line and line.lstrip("#"),
            fill_alpha=alpha,
            stroke_alpha=alpha,
            width=part.get("width", 0),
            cap="round",
            join="round",
        ),
        scale[0],
    )
    if middle:
        centered(props, *center)
    return shape


def add_shape(ident, name):
    shape = ET.Element(q("sp"), nsmap={k: NS[k] for k in ("p", "a")})
    nv = add(shape, "nvSpPr")
    add(nv, "cNvPr", id=ident, name=name)
    add(nv, "cNvSpPr")
    add(nv, "nvPr")
    return shape


def duplicate(owner, idents, name, look):
    """A copy of the object in other colors, or None if pictures cannot follow."""
    kind = look["kind"]
    if any(kind not in ("bold", "glow") and node.tag in (q("pic"), q("a:blip")) or "chart" in str(node.tag) for node in owner.iter()):
        return None
    shape = deepcopy(owner)
    known = {}
    for i, nv in enumerate(shape.iter(q("cNvPr"))):
        key = nv.get("id")
        if key not in known:
            known[key] = next(idents)
        nv.set("id", str(known[key]))
        if not i or nv.get("name", "").startswith("!!"):
            nv.set("name", name)
        for link in nv.findall(q("a:hlinkClick")):
            nv.remove(link)
    for ph in list(shape.iter(q("ph"))):
        ph.getparent().remove(ph)
    if kind == "glow":
        shine(shape, look["color"], look["radius"])
    elif kind != "bold":
        recolor(shape, kind, look["color"], look.get("alpha", 1))
    return shape


def shine(shape, color, radius):
    """The "Glow" of Office around every part of a copy."""
    before = {q("a:" + tag) for tag in ("xfrm", "custGeom", "prstGeom", "ln", "noFill", "solidFill", "gradFill", "blipFill", "pattFill", "grpFill")}
    for props in [*shape.iter(q("spPr")), *shape.iter(q("a:rPr"))]:
        bare = props.find(q("a:solidFill")) is None and props.find(q("a:gradFill")) is None
        if props.tag == q("spPr") and bare and props.getparent().tag == q("sp") and props.find("a:ln/a:solidFill", NS) is None:
            continue
        for old in props.findall(q("a:effectLst")):
            props.remove(old)
        light = ET.Element(q("a:effectLst"))
        add(add(add(light, "a:glow", rad=round(radius)), "a:srgbClr", val=color.lstrip("#").upper()), "a:alpha", val=60000)
        props.insert(sum(child.tag in before for child in props), light)


def offsets(shape):
    """The position nodes of a top-level element, in all of its versions."""
    versions = shape.findall("*/*") if shape.tag == q("mc:AlternateContent") else [shape]
    for el in versions:
        for path in ("p:xfrm/a:off", "p:spPr/a:xfrm/a:off", "p:grpSpPr/a:xfrm/a:off"):
            off = el.find(path, NS)
            if off is not None:
                yield off


def frame(shape):
    off = next(offsets(shape), None)
    if off is None:
        return None
    ext = off.getparent().find(q("a:ext"))
    return tuple(int(v) for v in (off.get("x"), off.get("y"), ext.get("cx"), ext.get("cy")))


def move(shape, dx, dy=0):
    for off in offsets(shape):
        off.set("x", str(int(off.get("x")) + round(dx)))
        off.set("y", str(int(off.get("y")) + round(dy)))


def spid(shape):
    nv = shape.find(".//" + q("cNvPr"))
    return None if nv is None else nv.get("id")


# ---- Expansion of the page -------------------------------------------


def finish_time(e):
    return e["at"] + e["duration"] * e.get("repeat", 1) * (2 if e.get("reverse") else 1)


def leaves(e, at=None, effect="disappear"):
    """The owner is gone: a plain "Disappear" on the shape."""
    keep = {k: e.get(k) for k in ("group", "stage", "trigger", "id")}
    return dict(
        keep, kind="exit", effect=effect, at=finish_time(e) if at is None else at, duration=0.001, repeat=1,
        reverse=False, ease="linear", direction="right", finish=None,
    )  # fmt: skip


def after(e, other):
    """Does `other` run at the same time as `e`, or later?"""
    if other.get("trigger") != e.get("trigger"):
        return True
    return step(other) > step(e) or (step(other) == step(e) and other["at"] >= e["at"] - 1e-6)


def pivots(events):
    """Do any of these effects turn or resize the object?"""
    return any(
        e.get("table") or e.get("sway") or e.get("emphasis") in ("spin", "grow", "shrink", "grow-shrink", "vertical-grow", "pulse")
        or e.get("effect") in ("zoom", "faded-zoom") or any(p["angle"] or p["scale"] != 1 for p in e.get("frames") or [])
        for e in events
    )  # fmt: skip


@dataclass
class Marks:
    root: object
    page: dict
    ids: dict
    width: int
    height: int
    records: list = field(default_factory=list)

    def __post_init__(self):
        self.tree = self.root.find("p:cSld/p:spTree", NS)
        self.shapes = {spid(el): el for el in self.tree}
        self.last = max((int(nv.get("id")) for nv in self.tree.iter(q("cNvPr"))), default=1)
        self.layers = list(self.page["layers"])
        self.ids = dict(self.ids)
        self.running = {}

    def __iter__(self):
        return self

    def __next__(self):
        self.last += 1
        return self.last

    def place(self, e, marks):
        """Center of the object and size of one preview pixel in EMU."""
        layer = self.page["layers"][e["layer"]]
        x, y, w, h = (
            layer[k] * size / self.page[axis]
            for k, size, axis in (
                ("x", self.width, "w"),
                ("y", self.height, "h"),
                ("w", self.width, "w"),
                ("h", self.height, "h"),
            )
        )
        return (x + w / 2, y + h / 2), (w / marks["size"][0], h / marks["size"][1])

    def add(self, owner, e, part, marks, later, keep):
        center, scale = self.place(e, marks)
        # A trace lies on the slide and moves only with a group around its
        # object. The dark sheet of a spotlight never moves.
        pose = marks["pose"]
        if part.get("still") or part.get("fixed"):
            x, y = (0, 0) if part.get("fixed") else marks["parent"]
            pose = {"x": x, "y": y}
        angle, size = pose.get("angle", 0), pose.get("scale", [1, 1])
        name = f"{PREFIX}{part['role']}.{owner.find('.//' + q('cNvPr')).get('name', '').lstrip('!')}"
        if "copy" in part:
            look = dict(part["copy"])
            if "radius" in look:
                look["radius"] *= scale[1]
            shape = duplicate(owner, self, name, look)
            if shape is None:
                return None
        else:
            if not keep and (angle or size != [1, 1]):
                part = dict(part, path=[[op, *(v for p in pts for v in p)] for op, *pts in turned(curves(outline(part)), angle, *size)])
                part.pop("rect", None)
                part.pop("ellipse", None)
                angle, size = 0, [1, 1]
            grows = any(c["do"] == "scale" for c in part["cues"])
            shape = drawn(next(self), name, part, center, scale, not grows and (angle or size != [1, 1] or pivots(later)))
        layer = dict(self.page["layers"][e["layer"]], virtual=False, shift=[0, 0], pixel=[scale[0] / self.width, scale[1] / self.height])
        if not keep:
            # Helpers of a passing effect wait beside the slide. Thumbnails
            # and prints show the slide alone.
            left = frame(shape)[0]
            aside = self.width + 0.02 * self.width - left
            move(shape, aside)
            layer["shift"] = [-aside / self.width, 0]
        if part.get("top"):
            last = self.tree.find(q("extLst"))
            last.addprevious(shape) if last is not None else self.tree.append(shape)
        elif part.get("front"):
            owner.addnext(shape)
        else:
            owner.addprevious(shape)
        self.layers.append(layer)
        index = len(self.layers) - 1
        self.ids[index] = spid(shape)
        born = {"x": pose["x"] * scale[0] / self.width, "y": pose["y"] * scale[1] / self.height, "angle": angle, "scale": size}
        lead = 0 if passes(e, part)[1] else part["at"] * part["leg"]
        gone = "next-hide" if keep and e.get("finish") == "next-hide" else None
        return dict(leaves(e, e["at"]), kind="mark", finish=gone, layer=index, part=part, born=born, keep=keep, lead=lead,
                    repeat=e["repeat"], reverse=e["reverse"], loop=e.get("loop"), ambient=e.get("ambient"))  # fmt: skip

    def follow(self, mark, e, part, events):
        """The effects of the object that the mark repeats."""
        out = []
        for other in events:
            carried = other.get("carried")
            home = (other.get("original") or {}).get("home") and not other.get("reverse")
            base = {k: v for k, v in other.items() if k not in ("marks", "original")}
            if other is e:
                if moves(e) and not part.get("still"):
                    out.append(dict(base, finish=None))
                continue
            if home and (part.get("still") or part["role"] in LINES):
                out.append(dict(leaves(other, other["at"], "fade"), duration=other["duration"], ease=other["ease"]))
            elif part.get("still") and not carried:
                if other["kind"] == "exit" or other.get("finish") in ("hide", "reset"):
                    out.append(leaves(other))
            elif other["kind"] != "action" or moves(other) or other.get("sway") or not other.get("quiet"):
                out.append(base)
            elif other.get("finish") == "hide":
                out.append(leaves(other))
        return [dict(x, layer=mark["layer"]) for x in out]

    def expand(self, e, events):
        """The events that replace one cue: its marks, then its own motion."""
        marks, out = e.get("marks"), []
        owner = self.shapes.get(str(self.ids[e["layer"]]).partition(".")[0])
        if marks and owner is not None:
            later = [x for x in events if x is e or after(e, x)]
            record = {"owner": spid(owner), "shapes": [], "event": e}
            for part in marks["parts"]:
                native = "copy" in part and recolors(e, part, owner)
                if native:
                    out.append(native if e.get("quiet") else dict(native, original=None, companion=True))
                    continue
                keep = bool(part.get("keep")) and e.get("finish") not in ("hide", "reset")
                mark = self.add(owner, e, part, marks, later, keep)
                if mark is None and e.get("sway"):
                    continue  # The object itself shows the effect.
                if mark is None:
                    self.page["warnings"].append(f"{part['role']} は画像に付けられないため pulse で近似")
                    return [dict(e, marks=None, emphasis="pulse", quiet=False)]
                if not record["shapes"]:
                    # The first mark may start a little after the cue.
                    record["lead"] = round(mark["lead"] * 1000)
                record["shapes"].append(self.ids[mark["layer"]])
                if keep and not part.get("fixed"):
                    self.running[mark["layer"]] = [
                        x for x in events
                        if moves(x) and x is not e and not after(e, x) and (x.get("carried") or not part.get("still"))
                        and not x.get("trigger") and step(x) == step(e) and finish_time(x) > e["at"] + 0.002
                    ]  # fmt: skip
                if keep or (moves(e) and not part.get("fixed")):
                    steps = later if keep else [e]
                    out += [mark, *self.follow(mark, e, part, steps)]
                else:
                    out.append(mark)
            if record["shapes"]:
                self.records.append(record)
        sway = e.get("sway")
        if e.get("quiet") and out and not sway:
            # Only the marks move. They also carry the data for the way back.
            out[0]["original"] = e.get("original")
            if e.get("finish") == "hide":
                out.append(dict(leaves(e), layer=e["layer"]))
            if e.get("finish") == "next-hide":
                out.append(dict(e, marks=None, idle=True, original=None, companion=True))
            return out
        if sway and moves(e):
            return [*out, dict(e, sway=None), dict(e, points=None, frames=None, original=None, companion=True)]
        return [*out, e]

    def timeline(self):
        page, by_layer, events = self.page, {}, []
        for e in page["events"]:
            by_layer.setdefault(e["layer"], []).append(e)
        for e in page["events"]:
            if e["layer"] not in self.ids or e.get("kind") == "turn3d":
                events.append(e)
                continue
            made = [] if e["effect"] == "dim" else self.expand(e, by_layer[e["layer"]])
            events += made + self.strength(e, made)
        events = together(page, self.layers, events, self.running)
        return dict(page, layers=self.layers, events=events), self.ids, self.records


    def strength(self, e, made):
        """The opacity and the colors that an effect leaves on its object."""
        out, before = [], e.get("faded", 1)
        plain = dict(e, marks=None, points=None, frames=None, sway=None, table=None, original=None, companion=True)
        if e.get("tones"):
            owner = self.shapes.get(str(self.ids[e["layer"]]).partition(".")[0])
            if owner is None or single_color(owner) is None:
                self.page["warnings"].append(f"{e['id']} のキーフレームの色は固定")
            else:
                text = any((t.text or "").strip() for t in owner.iter(q("a:t")))
                out.append(dict(plain, kind="tones", finish=None, text=text or owner.find(".//" + q("m:oMath")) is not None))
        end = before
        if e.get("veil"):
            rows = [(t, v * before) for t, v in e["veil"]]
            if e["reverse"]:
                rows = [(t / 2, v) for t, v in rows] + [(1 - t / 2, v) for t, v in rows[-2::-1]]
            alone = {"original": e.get("original"), "companion": False} if e["effect"] == "dim" else {}
            out.append(dict(plain, kind="veil", veil=rows, finish=None, reverse=False, duration=e["duration"] * (1 + e["reverse"]), **alone))
            end = before if e.get("finish") == "reset" else rows[-1][1]
        layers = [e["layer"]]
        if e.get("finish") == "dim":
            end *= 0.3
            layers += [m["layer"] for m in made if m["kind"] == "mark" and m["keep"]]
        if end != before and not e.get("loop"):
            out += [dict(plain, **{k: leaves(e)[k] for k in ("at", "duration", "repeat", "reverse", "finish")},
                         kind="rest", layer=n, rest=end if n == e["layer"] else 0.3) for n in layers]  # fmt: skip
        return out


LONGEST = 255  # characters of a time filter
LINES = ("encircle", "brackets", "squiggle", "underline", "highlight")


def recolors(e, part, owner):
    """A single text box or shape changes its own color instead of a copy."""
    kind, value = part["role"], single_color(owner)
    text = any((t.text or "").strip() for t in owner.iter(q("a:t")))
    formula = owner.find(".//" + q("m:oMath")) is not None
    if value is None or part["copy"]["kind"] != kind or kind in ("brush", "color-wave", "shimmer") or (kind == "bold" and (formula or not text)):
        return None
    return dict(e, marks=None, kind="recolor", role=kind, value=shade(kind, part["copy"]["color"], value), text=text or formula)


def expand(root, page, ids, width, height):
    """Create the marks of a slide. Returns the page and ids for its timeline."""
    marks = Marks(root, page, ids, width, height)
    known = set(marks.tree)
    try:
        return marks.timeline()
    except (ValueError, KeyError, IndexError, TypeError, ArithmeticError) as exc:
        # Without its timeline a mark would be there from the start.
        for shape in set(marks.tree) - known:
            marks.tree.remove(shape)
        page["warnings"].append(f"印と軌跡を省略 ({type(exc).__name__})")
        return page, ids, []


# ---- Timeline --------------------------------------------------------


def filter_table(rows):
    return ";".join(f"{num(round(t, 3))},{num(round(v, 3))}" for t, v in rows)


def shorter(rows, slack):
    """Leave out what a straight line gives within `slack`."""
    far = [abs(v - a[1] - (b[1] - a[1]) * (t - a[0]) / (b[0] - a[0])) for a, (t, v), b in zip(repeat(rows[0]), rows[1:-1], repeat(rows[-1]))]
    if not far or max(far) <= slack:
        return [rows[0], rows[-1]]
    k = far.index(max(far)) + 1
    return shorter(rows[: k + 1], slack)[:-1] + shorter(rows[k:], slack)


def clocks(rows):
    """PowerPoint ignores a time filter of more than 255 characters and runs
    evenly instead (recorded in 16.118). A curve that needs more is cut where
    the object is back to normal. Returns (start, span, rows) of each piece."""
    best = rows
    for slack in (0, 0.01, 0.02, 0.03, 0.04):
        best = shorter(rows, slack) if slack else rows
        if len(filter_table(best)) <= LONGEST:
            return [(0, 1, best)]
    cuts = [i for i, (_, v) in enumerate(rows) if v < 0.02 and 0 < i < len(rows) - 1]
    if cuts:
        cut = min(cuts, key=lambda i: abs(i - len(rows) / 2))
        out = []
        for part in (rows[: cut + 1], rows[cut:]):
            begin, span = part[0][0], part[-1][0] - part[0][0]
            local = [((t - begin) / span, v) for t, v in part]
            out += [(begin + at * span, size * span, table) for at, size, table in clocks(local)]
        return out
    while len(filter_table(best)) > LONGEST:
        slack += 0.02
        best = shorter(rows, slack)
    return [(0, 1, best)]


class Effect:
    """One effect node with its behaviors. Times are in milliseconds."""

    def __init__(self, timing, parent, layer, e, click, klass, preset, at, cycles=1):
        from .timing import condition, stops

        self.timing, self.layer, self.condition = timing, layer, condition
        self.held = None if stops(e) and e["kind"] != "mark" else "hold"
        self.spid = timing.shapes[e["layer"]]
        self.tn = timing.node(
            add(parent, "par"),
            presetClass=klass,
            presetID=preset[0],
            presetSubtype=preset[1],
            nodeType="clickEffect" if click else "withEffect",
            fill="remove" if (e.get("finish") == "reset" or stops(e)) and e["kind"] != "mark" else "hold",
        )
        if e.get("loop") and cycles:
            self.tn.set("repeatCount", "indefinite")
        elif cycles > 1:
            self.tn.set("repeatCount", str(cycles * 1000))
        condition(self.tn, round(at))
        if e.get("loop") and cycles and not e.get("ambient"):
            condition(self.tn, 0, "onNext", tag="endCondLst")
        self.children = add(self.tn, "childTnLst")

    def behave(self, tag, attrs, ms, delay=0, ease="linear", time=None, bounce=False, clock=True, base=None, **options):
        effect = add(self.children, tag, **options)
        common = add(effect, "cBhvr", **(base or {}))
        tn = self.timing.node(
            common,
            dur=max(1, round(ms)) if clock else "indefinite",
            fill=self.held if clock and tag != "animEffect" else None,
            autoRev=1 if bounce else None,
            tmFilter=filter_table(time) if time else None,
        )
        ramp = {"smooth": "29200", "in": "100000", "out": "100000"}.get(ease)
        if ramp and tag != "set":
            if ease in ("smooth", "in"):
                tn.set("accel", ramp)
            if ease in ("smooth", "out"):
                tn.set("decel", ramp)
        if delay or tag == "set":
            self.condition(tn, round(delay))
        point_at(common, self.spid)
        if attrs:
            names = add(common, "attrNameLst")
            for attr in attrs:
                add(names, "attrName").text = attr
        return effect

    def switch(self, show, delay=0):
        change = self.behave("set", ["style.visibility"], 1, delay)
        add(add(change, "to"), "strVal", val="visible" if show else "hidden")

    def filter(self, way, name, ms, delay=0, time=None, **clock):
        for at, span, rows in clocks(time) if time else [(0, 1, None)]:
            self.behave("animEffect", (), ms * span, delay + ms * at, transition=way, filter=name, time=rows, **clock)

    def opacity(self, rows, ms, delay=0, way="out"):
        """A fade whose clock runs along any curve between 0 and 1."""
        time = [(t, 1 - v if way == "out" else v) for t, v in rows]
        if len(time) == 3 and time[1][1] == time[2][1]:
            # The whole change happens at the start.
            time, ms = [(0, time[0][1]), (1, time[2][1])], ms * time[1][0]
        plain = [tuple(row) for row in time] == [(0, 0), (1, 1)]
        self.filter(way, "fade", ms, delay, time=None if plain else time)

    def motion(self, points, ms, delay=0, **clock):
        from .timing import motion_path

        x, y = self.layer.get("shift", (0, 0))
        path = motion_path([(a + x, b + y) for a, b in points])
        self.behave(
            "animMotion", ["ppt_x", "ppt_y"], ms, delay, origin="layout", path=path, pathEditMode="relative", **clock
        )

    def scale(self, start, end, ms, delay=0, **clock):
        change = self.behave("animScale", SCALE.split(), ms, delay, **clock)
        for tag, value in (("from", start), ("to", end)) if start else (("by", end),):
            add(change, tag, x=round(value[0] * 100000), y=round(value[1] * 100000))

    def turn(self, angle, ms, delay=0, **clock):
        self.behave("animRot", [TURN], ms, delay, by=round(angle * 60000), **clock)

    def table(self, attr, rows, ms, **clock):
        text = isinstance(rows[0][1], str)
        change = self.behave("anim", [attr], ms, calcmode="lin", valueType="num", **clock)
        values = add(change, "tavLst")
        for t, v in rows:
            add(add(add(values, "tav", tm=round(t * 100000)), "val"), "strVal" if text else "fltVal", val=v if text else num(v))


def shifted(name, value):
    return name + ("+" if value >= 0 else "-") + num(abs(value)) if value else name


def write_table(effect, rows, ms, own, layer, page, base, **clock):
    """Position, size and turn as PowerPoint writes them for its entrances."""
    for keys, rest, units in (("xy", 0, "wh"), ("wh", 1, "")):
        if not any(key in rows for key in keys):
            continue
        for key, unit in zip(keys, units or keys):
            name, values = own + "ppt_" + key, []
            for t, v in rows.get(key, [(0, rest), (1, rest)]):
                if units:
                    values.append((t, shifted(name, v * layer[unit] / page[unit])))
                else:
                    values.append((t, name if v == 1 else name + "*" + num(v) if v else "0"))
            effect.table("ppt_" + key, values, ms, **clock)
    if "r" in rows:
        angle = (base or {}).get("angle", 0)
        effect.table("style.rotation" if own else "r", [(t, v + angle) for t, v in rows["r"]], ms, **clock)
    if "k" in rows:
        effect.table("xshear", rows["k"], ms, **clock)


def passes(e, part):
    """How often a mark plays, and whether every pass waits for the others."""
    cycles = 0 if part.get("once") else e["repeat"] * (2 if part.get("twice") and e["reverse"] else 1)
    return cycles, bool(cycles and (cycles > 1 or e.get("loop")))


def write_mark(timing, parent, e, click):
    part, layer = e["part"], timing.page["layers"][e["layer"]]
    leg = part["leg"] * 1000
    cycles, whole = passes(e, part)
    span, start = part["span"] * leg, part["at"] * leg if whole else 0
    effect = Effect(timing, parent, layer, e, click, "entr", part["preset"], (e["at"] + e["lead"]) * 1000, cycles)
    born, px = e["born"], layer["pixel"]
    offset = born["x"], born["y"]
    for cue in part["cues"]:
        at, ms = start + cue["at"] * span, cue["span"] * span
        clock = {k: cue[k] for k in ("ease", "time") if cue.get(k)}
        if cue["do"] == "show":
            effect.switch(True, at)
            if (any(offset) or any(layer["shift"])) and not any(c["do"] == "move" for c in part["cues"]):
                # The first effect of a shape must be its entrance, or it
                # would be visible from the start. So it jumps here.
                effect.motion([(0, 0), offset], 1, at)
            if born["angle"]:
                effect.turn(born["angle"], 1, at)
            if born["scale"] != [1, 1]:
                effect.scale(None, born["scale"], 1, at)
        elif cue["do"] == "filter":
            effect.filter(cue["way"], cue["name"], ms, at, **clock)
        elif cue["do"] == "opacity":
            effect.opacity(cue["time"], ms, at)
        elif cue["do"] == "move":
            points = [(offset[0] + x * px[0], offset[1] + y * px[1]) for x, y in cue["points"]]
            effect.motion(points, ms, at, **clock)
        elif cue["do"] == "table":
            write_table(effect, cue["rows"], ms, "", layer, timing.page, None, delay=at, **clock)
        elif cue["do"] == "scale":
            effect.scale(cue["from"], cue["to"], ms, at, **clock)
    if not e["keep"]:
        effect.switch(False, start + span - 1)
        if whole and start + span < leg:
            # The next pass waits for the end of this one.
            effect.switch(False, leg - 1)
    return effect.tn


def pace(e):
    """Office has no name for a speed curve given by control points."""
    return e["ease"] if isinstance(e["ease"], str) else "linear"


def write_recolor(timing, parent, e, click):
    ms, kind = e["duration"] * 1000, e["role"]
    effect = Effect(timing, parent, {}, e, click, "emph", {"bold": (15, 0)}.get(kind, (3 if e["text"] else 19, 2)), e["at"] * 1000, e["repeat"])
    style = {"base": {"override": "childStyle"}}
    if kind == "bold":
        for at in (ms / 2, ms):  # The second one marks the end for the importer.
            change = effect.behave("set", ["style.fontWeight"], ms, at, clock=False, **style)
            add(add(change, "to"), "strVal", val="bold")
        return effect.tn
    pulse = kind == "color-pulse"
    clock = {"ease": pace(e), "bounce": pulse or e["reverse"]}
    for attr in ["style.color"] if e["text"] else ["fillcolor", "stroke.color"]:
        extra = style if attr == "style.color" else {}
        change = effect.behave("animClr", [attr], ms / 2 if pulse else ms, clrSpc="rgb", dir="cw", **clock, **extra)
        add(add(change, "to"), "a:srgbClr", val=e["value"])
    if not e["text"]:
        add(add(effect.behave("set", ["fill.type"], ms), "to"), "strVal", val="solid")
    if e.get("finish") == "hide":
        effect.switch(False, ms - 1)
    return effect.tn


def write_idle(timing, parent, e, click):
    """The movement is part of a common path. This keeps the cue and its data."""
    effect = Effect(timing, parent, {}, e, click, "emph", (8, 0), e["at"] * 1000, e["repeat"])
    if e["reverse"]:
        effect.tn.set("autoRev", "1")
    effect.turn(0, e["duration"] * 1000)
    if e.get("finish") == "hide":
        effect.switch(False, e["duration"] * 1000 - 1)
    return effect.tn


def hold(effect, value, delay=0):
    """What PowerPoint writes for its "Transparency"."""
    change = effect.behave("set", ["style.opacity"], 1, delay, clock=False, base={"rctx": "PPT"})
    add(add(change, "to"), "strVal", val=num(value))
    effect.behave("animEffect", (), 1, delay, clock=False, base={"rctx": "IE"}, filter="image", prLst=f"opacity: {num(value)}")


def write_strength(timing, parent, e, click):
    """Keyframes that fade or color, and an object that stays dim."""
    kind, ms = e["kind"], e["duration"] * 1000
    preset = (9, 0) if kind != "tones" else (3 if e["text"] else 19, 2)
    effect = Effect(timing, parent, {}, e, click, "emph", preset, e["at"] * 1000, e["repeat"])
    if kind == "rest":
        hold(effect, e["rest"])
    elif kind == "veil":
        effect.opacity(e["veil"], ms)
    else:
        if e["reverse"]:
            effect.tn.set("autoRev", "1")
        style = {"base": {"override": "childStyle"}} if e["text"] else {}
        ease = e["pace"] if isinstance(e["pace"], str) else "linear"
        for start, end, *colors in e["tones"]:
            for attr in ["style.color"] if e["text"] else ["fillcolor", "stroke.color"]:
                change = effect.behave("animClr", [attr], ms * (end - start), ms * start, ease=ease, clrSpc="rgb", dir="cw", **style)
                for tag, value in zip(("from", "to"), colors):
                    add(add(change, tag), "a:srgbClr", val=value)
        if not e["text"]:
            add(add(effect.behave("set", ["fill.type"], ms), "to"), "strVal", val="solid")
    return effect.tn


def write_transparency(timing, parent, e, click):
    """As PowerPoint: a fade to the value, then the value itself."""
    ms, rest = e["duration"] * 1000, 0.35
    effect = Effect(timing, parent, {}, e, click, "emph", (9, 0), e["at"] * 1000, e["repeat"])
    back = e["reverse"]
    rows = [(0, 0), (0.5, 1 - rest), (1, 0)] if back else [(0, 0), (1, 1 - rest)]
    clock = {} if back else {"ease": pace(e)}
    effect.filter("out", "fade", 2 * ms if back else ms, time=rows, **clock)
    if not back:
        hold(effect, rest, ms)
    if e.get("finish") == "hide":
        effect.switch(False, ms - 1)
    return effect.tn


def write_fade_out(timing, parent, e, click):
    """A filter counts from the full object. Start where the object is."""
    effect = Effect(timing, parent, {}, e, click, "exit", (10, 0), e["at"] * 1000, e["repeat"])
    ms = e["duration"] * 1000
    effect.filter("out", "fade", ms, time=[(0, 1 - e["base"]["opacity"]), (1, 1)], ease=pace(e))
    effect.switch(False, ms - 1)
    return effect.tn


def write_motion(timing, parent, e, click):
    """Entrances, exits and emphases that are nothing but a moving picture."""
    page, layer = timing.page, timing.page["layers"][e["layer"]]
    data = e.get("sway") or e["table"]
    ms, rows = e["duration"] * 1000, data["rows"]
    enter, leave = e["kind"] == "enter", e["kind"] == "exit"
    klass = "entr" if enter else "exit" if leave else "emph"
    effect = Effect(timing, parent, layer, e, click, klass, data["preset"], e["at"] * 1000, e["repeat"])
    if e["reverse"]:
        effect.tn.set("autoRev", "1")
    if enter:
        effect.switch(True)
    clock = {k: data[k] for k in ("ease", "time") if data.get(k)}
    write_table(effect, rows, ms, "#" if enter else "", layer, page, e.get("base"), **clock)
    if data.get("filter"):
        effect.filter("in" if enter else "out", data["filter"], ms, **clock)
    if "o" in rows:
        effect.opacity(rows["o"], ms, way="in" if enter else "out")
    if leave:
        effect.switch(False, ms - 1)
    elif e.get("finish") == "hide":
        effect.switch(False, ms - 1)
    return effect.tn


def write(timing, parent, e, click):
    """Write an effect of this module. Returns None for all others."""
    if e["kind"] == "mark":
        tn = write_mark(timing, parent, e, click)
    elif e["kind"] == "recolor":
        tn = write_recolor(timing, parent, e, click)
    elif e["kind"] in ("veil", "rest", "tones"):
        tn = write_strength(timing, parent, e, click)
    elif e.get("idle"):
        tn = write_idle(timing, parent, e, click)
    elif e.get("sway") or e.get("table"):
        tn = write_motion(timing, parent, e, click)
    elif e["kind"] == "exit" and e["effect"] == "fade" and (e.get("base") or {}).get("opacity", 1) < 0.99:
        tn = write_fade_out(timing, parent, e, click)
    elif e.get("emphasis") == "transparency":
        tn = write_transparency(timing, parent, e, click)
    else:
        return None
    if e.get("original"):
        timing.hints.append((tn, e["original"]))
    if e.get("companion"):
        timing.companions.append(tn)
    return tn


# ---- The way back ----------------------------------------------------


def write_records(root, records=(), companions=(), change=None):
    """Remember which shapes belong to which object, for the importer."""
    for ext in root.findall("p:extLst/p:ext", NS):
        if ext.get("uri") == URI:
            parent = ext.getparent()
            parent.remove(ext)
            if not len(parent):
                root.remove(parent)
    plain = not change or change["type"] == "none"
    if not records and not companions and plain:
        return
    lst = root.find(q("extLst"))
    ext = add(lst if lst is not None else add(root, "extLst"), "ext", uri=URI)
    table = ET.SubElement(ext, q("k:marks"), nsmap={"k": NS["k"]})
    shapes = {spid(el): el for el in root.find("p:cSld/p:spTree", NS)}
    for record in records:
        e = record["event"]
        add(
            table,
            "k:mark",
            owner=record["owner"],
            shapes=" ".join(record["shapes"]),
            duration=max(1, round(e["duration"] * 1000)),
            repeat="indefinite" if e.get("loop") else e["repeat"] * 1000,
            reverse=1 if e["reverse"] else None,
            trace=1 if (e.get("original") or {}).get("trace") else None,
            lead=record["lead"] or None,
        ).text = json.dumps(look(shapes, record["owner"], record["shapes"]), separators=(",", ":"))
    for node in companions:
        sign_hint(add(table, "k:companion"), node)
    if not plain:
        write_change(table, change)


def look(shapes, owner, keys):
    """Place next to the object, size and first color of every mark."""
    home = frame(shapes[owner]) or (0, 0, 0, 0)
    rows = []
    for key in keys:
        x, y, w, h = frame(shapes[key])
        paint = next(iter(paints(shapes[key])), None)
        rows.append([x - home[0], y - home[1], w, h, "" if paint is None else paint.get("val")])
    return rows


def same(old, new):
    # Office rounds positions a little when it saves a file.
    return len(old) == len(new) and all(
        a[4] == b[4] and all(abs(u - v) <= 1500 for u, v in zip(a[:4], b[:4])) for a, b in zip(old, new)
    )


def effects_on(root, keys):
    """Effect nodes whose behaviors all belong to the given shapes."""
    for tn in root.findall(".//p:cTn[@presetClass]", NS):
        targets = {t.get("spid") for t in tn.iter(q("spTgt"))}
        if targets and targets <= set(keys):
            yield tn


def drop(tn):
    par = tn.getparent()
    par.getparent().remove(par)


def substitute(tn, owner, record):
    """One plain effect on the object that stands for its marks. The hint
    next to it holds the parameters of the original."""
    node = ET.Element(q("cTn"), attrib=tn.attrib)
    for key in ("tmFilter", "autoRev", "repeatCount"):
        node.attrib.pop(key, None)
    node.attrib.update({"presetClass": "emph", "presetID": "26", "presetSubtype": "0", "fill": "hold"})
    if record.get("reverse"):
        node.set("autoRev", "1")
    if record.get("repeat", "1000") != "1000":
        node.set("repeatCount", record.get("repeat"))
    for tag in ("stCondLst", "endCondLst"):
        if (cond := tn.find(q(tag))) is not None:
            node.append(deepcopy(cond))
    if (cond := node.find("p:stCondLst/p:cond", NS)) is not None and cond.get("delay", "").isdigit():
        cond.set("delay", str(max(0, int(cond.get("delay")) - int(record.get("lead", 0)))))
    common = add(add(add(node, "childTnLst"), "animEffect", transition="out", filter="fade"), "cBhvr")
    add(common, "cTn", id=tn.get("id"), dur=record.get("duration"))
    add(add(common, "tgtEl"), "spTgt", spid=owner)
    tn.getparent().replace(tn, node)
    return node


def detach_marks(parts, names):
    """Take the marks out of the slides, so that an importer sees the
    objects and their original effects. Marks that were edited in PowerPoint
    stay as ordinary shapes. Returns the untouched slides."""
    kept = {}
    for name in names:
        if URI.encode() not in parts[name]:
            continue
        root = xml(parts[name])
        tree = root.find("p:cSld/p:spTree", NS)
        shapes = {spid(el): el for el in tree}
        hints = hint_table(root, nodes=True)
        removed = []
        for record in root.findall(".//" + q("k:mark")):
            owner, keys = record.get("owner"), record.get("shapes", "").split()
            nodes = list(effects_on(root, keys))
            whole = owner in shapes and all(k in shapes and frame(shapes[k]) for k in keys)
            intact = whole and same(json.loads(record.text or "[]"), look(shapes, owner, keys))
            carriers = [(tn, hint) for tn in nodes if (hint := find_hint(hints, tn)) is not None]
            intact = intact and all(any(True for _ in effects_on(root, [k])) for k in keys)
            if not intact:
                # The shapes speak for themselves now.
                for _, hint in carriers:
                    hint.getparent().remove(hint)
                if record.get("trace"):
                    untrace(root, owner)
                continue
            for tn, hint in carriers:
                sign_hint(hint, substitute(tn, owner, record))
            for tn in effects_on(root, keys):
                drop(tn)
            for key in keys:
                tree.remove(shapes[key])
            removed += keys
        signatures = {el.get(k) for el in root.iter(q("k:companion")) for k in ("signature", "portable")}
        for tn in root.findall(".//p:cTn[@presetClass]", NS):
            if fingerprint(tn) in signatures or portable_fingerprint(tn) in signatures:
                drop(tn)
                removed = removed or [""]
        if removed:
            for el in [*root.iter(q("k:mark")), *root.iter(q("k:companion"))]:
                el.getparent().remove(el)
            kept[name] = parts[name]
        parts[name] = dump(root)
    return kept


def untrace(root, owner):
    """The user changed the line, so the player must not draw its own."""
    hints = hint_table(root, nodes=True)
    for tn in effects_on(root, [owner]):
        hint = find_hint(hints, tn)
        if hint is not None and (data := json.loads(hint.text)).pop("trace", None):
            hint.text = json.dumps(data, separators=(",", ":"))


def restore_marks(root, data):
    """Put the marks back after an edit that left the effects alone."""
    before = xml(data)
    old, new = (r.find("p:cSld/p:spTree", NS) for r in (before, root))
    shapes = {spid(el): el for el in new}
    for record in before.iter(q("k:mark")):
        owner = record.get("owner")
        for key in record.get("shapes", "").split():
            source = next((el for el in old if spid(el) == key), None)
            if source is None or key in shapes or owner not in shapes:
                continue
            shape = deepcopy(source)
            home = next(el for el in old if spid(el) == owner)
            (x, y), (u, v) = frame(home)[:2], frame(shapes[owner])[:2]
            move(shape, u - x, v - y)
            texts, words = (list(el.iter(q("a:t"))) for el in (shape, shapes[owner]))
            if len(texts) == len(words):
                for a, b in zip(texts, words):
                    a.text = b.text
            behind = source.getprevious()
            shapes[spid(behind)].addnext(shape) if spid(behind) in shapes else new.insert(2, shape)
            shapes[key] = shape
    for tag in ("timing", "extLst"):
        source, target = before.find(q(tag)), root.find(q(tag))
        if source is None:
            continue
        change = None if target is None or tag == "timing" else target.find(".//" + q("k:change"))
        source = deepcopy(source)
        if change is not None and (table := source.find(".//" + q("k:marks"))) is not None:
            for el in table.findall(q("k:change")):
                table.remove(el)
            table.append(deepcopy(change))
        root.replace(target, source) if target is not None else root.append(source)
