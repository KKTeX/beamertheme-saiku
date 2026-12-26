"""Solid paint and line styles shared by native shapes and editable TikZ."""

import colorsys
import re
from dataclasses import dataclass, replace

from lxml import etree as ET

from .common import NS, add, q


@dataclass
class Style:
    fill: str | None = None
    stroke: str | None = None
    fill_alpha: float = 1
    stroke_alpha: float = 1
    width: float = 0
    cap: str = "butt"
    join: str = "miter"
    miter: float = 10
    dash: tuple = ()
    head: str = "none"
    tail: str = "none"


CAPS = {"flat": "butt", "rnd": "round", "sq": "rect"}
JOINS = {"miter", "bevel", "round"}
ARROWS = {"none": "", "triangle": "latex", "stealth": "stealth", "arrow": ">"}
DASHES = {
    "solid": (),
    "dot": (1, 3),
    "dash": (4, 3),
    "lgDash": (8, 3),
    "dashDot": (4, 3, 1, 3),
    "lgDashDot": (8, 3, 1, 3),
    "lgDashDotDot": (8, 3, 1, 3, 1, 3),
    "sysDash": (3, 1),
    "sysDot": (1, 1),
    "sysDashDot": (3, 1, 1, 1),
    "sysDashDotDot": (3, 1, 1, 1, 1, 1),
}
# A standalone shape has no theme part. Approximate standard references
# with the Office palette in the python-pptx template.
OFFICE = {
    "accent1": "4F81BD",
    "accent2": "C0504D",
    "accent3": "9BBB59",
    "accent4": "8064A2",
    "accent5": "4BACC6",
    "accent6": "F79646",
    "tx1": "000000",
    "dk1": "000000",
    "tx2": "1F497D",
    "dk2": "1F497D",
    "bg1": "FFFFFF",
    "lt1": "FFFFFF",
    "bg2": "EEECE1",
    "lt2": "EEECE1",
    "hlink": "0000FF",
    "folHlink": "800080",
}
PALETTE = dict(OFFICE)
ALIASES = {"tx1": "dk1", "tx2": "dk2", "bg1": "lt1", "bg2": "lt2"}


def use_theme(root):
    """Resolve scheme colours with this theme, or with the Office one for None."""
    PALETTE.clear()
    PALETTE.update(OFFICE)
    scheme = root.find(".//" + q("a:clrScheme")) if root is not None else None
    for slot in scheme if scheme is not None else []:
        name = str(slot.tag).rpartition("}")[2]
        value = slot[0].get("val" if slot[0].tag == q("a:srgbClr") else "lastClr") if len(slot) else None
        if name in PALETTE and value and re.fullmatch(r"[0-9A-Fa-f]{6}", value):
            PALETTE[name] = value.upper()
    for alias, name in ALIASES.items():
        PALETTE[alias] = PALETTE[name]


def checked(value, maximum=1):
    n = float(value)
    if not 0 <= n <= maximum:
        raise ValueError
    return n


def rgb(value):
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", value):
        raise ValueError
    return value.upper()


def svg_color(value):
    if value == "none":
        return None
    if not value.startswith("#"):
        raise ValueError
    if len(value) == 4:
        return rgb("".join(c * 2 for c in value[1:]))
    return rgb(value[1:])


def svg_style(el, scale):
    paint = Style(fill=svg_color(el.get("fill", "#000000")), stroke=svg_color(el.get("stroke", "none")))
    opacity = checked(el.get("opacity", "1"))
    paint.fill_alpha = opacity * checked(el.get("fill-opacity", "1"))
    paint.stroke_alpha = opacity * checked(el.get("stroke-opacity", "1"))
    if paint.stroke:
        paint.width = float(el.get("stroke-width", "1")) * scale
        paint.cap = {"butt": "butt", "round": "round", "square": "rect"}[el.get("stroke-linecap", "butt")]
        paint.join = el.get("stroke-linejoin", "miter")
        paint.miter = checked(el.get("stroke-miterlimit", "4"), 1000)
        if paint.join not in JOINS or float(el.get("stroke-dashoffset", "0")) != 0:
            raise ValueError
        dash = el.get("stroke-dasharray", "none")
        if dash != "none":
            paint.dash = tuple(float(v) * scale for v in re.split(r"[,\s]+", dash.strip()))
            if len(paint.dash) % 2:
                paint.dash *= 2
    return paint


def color(owner, reference):
    if owner is not None:
        if owner.find(q("a:noFill")) is not None:
            return None, 1
        if any(
            owner.find(q("a:" + tag)) is not None for tag in ("gradFill", "blipFill", "pattFill", "grpFill")
        ):
            raise ValueError
        solid = owner.find(q("a:solidFill"))
    else:
        solid = None
    if solid is None:
        if reference is None or int(reference.get("idx", "0")) == 0:
            return None, 1
        solid = reference
    node = solid[0]
    if node.tag == q("a:srgbClr"):
        value = rgb(node.get("val"))
    elif node.tag == q("a:sysClr"):
        value = rgb(node.get("lastClr"))
    elif node.tag == q("a:schemeClr"):
        value = PALETTE[node.get("val")]
    else:
        raise ValueError
    alpha = 1
    channels = [c / 255 for c in bytes.fromhex(value)]
    for mod in node:
        factor = checked(int(mod.get("val")) / 100000, 100)
        if mod.tag == q("a:alpha"):
            alpha = checked(factor)
        elif mod.tag == q("a:tint"):
            channels = [1 - (1 - c) * factor for c in channels]
        elif mod.tag == q("a:shade"):
            channels = [c * factor for c in channels]
        elif mod.tag in (q("a:lumMod"), q("a:lumOff"), q("a:satMod")):
            h, l, s = colorsys.rgb_to_hls(*channels)
            if mod.tag == q("a:lumMod"):
                l *= factor
            elif mod.tag == q("a:lumOff"):
                l += factor
            else:
                s *= factor
            channels = colorsys.hls_to_rgb(h, min(l, 1), min(s, 1))
        else:
            raise ValueError
    return "".join(f"{round(checked(c) * 255):02X}" for c in channels), alpha


def read_style(shape, scale, fill, stroke):
    props = shape.find(q("spPr"))
    if any(props.find(q("a:" + tag)) is not None for tag in ("sp3d", "scene3d", "effectDag")):
        raise ValueError
    effects = props.find(q("a:effectLst"))
    if effects is not None and len(effects):
        raise ValueError
    paint = Style()
    if fill:
        paint.fill, paint.fill_alpha = color(props, shape.find("p:style/a:fillRef", NS))
    if not stroke:
        return paint
    line = props.find(q("a:ln"))
    ref = shape.find("p:style/a:lnRef", NS)
    paint.stroke, paint.stroke_alpha = color(line, ref)
    if not paint.stroke:
        return paint
    # Approximate widths of theme lines when there is no local override.
    idx = 0 if ref is None else int(ref.get("idx", "0"))
    width = {1: 9525, 2: 25400, 3: 38100}.get(idx, 12700)
    if line is None:
        paint.width = width * scale
        return paint
    if line.get("cmpd", "sng") != "sng":
        raise ValueError
    paint.width = int(line.get("w", width)) * scale
    paint.cap = CAPS[line.get("cap", "flat")]
    for tag in JOINS:
        join = line.find(q("a:" + tag))
        if join is not None:
            paint.join = tag
            if tag == "miter":
                paint.miter = checked(int(join.get("lim", "1000000")) / 100000, 1000)
    preset = line.find(q("a:prstDash"))
    if preset is not None:
        paint.dash = tuple(x * paint.width for x in DASHES[preset.get("val")])
    else:
        paint.dash = tuple(
            int(pair.get(k)) * paint.width / 100000
            for pair in line.findall("a:custDash/a:ds", NS)
            for k in ("d", "sp")
        )
    for end in ("head", "tail"):
        tip = line.find(q("a:" + end + "End"))
        if tip is not None:
            kind = tip.get("type", "none")
            if kind not in ARROWS:
                raise ValueError
            setattr(paint, end, kind)
    return paint


def paint_node(owner, value, alpha, index):
    for tag in ("a:noFill", "a:solidFill"):
        old = owner.find(q(tag))
        if old is not None:
            owner.remove(old)
    node = add(owner, "a:solidFill" if value else "a:noFill")
    if value:
        clr = add(node, "a:srgbClr", val=rgb(value))
        if alpha != 1:
            add(clr, "a:alpha", val=round(checked(alpha) * 100000))
    owner.insert(index, node)


def write_style(props, paint, scale=1, old=None):
    """Only overwrite edited properties. Leave unrelated theme references intact."""
    if not paint.fill and not paint.stroke:
        raise ValueError
    if old is None or (paint.fill, paint.fill_alpha) != (old.fill, old.fill_alpha):
        paint_node(props, paint.fill, paint.fill_alpha, 2)
    if old is not None and replace(old, fill=paint.fill, fill_alpha=paint.fill_alpha) == paint:
        return
    line = props.find(q("a:ln"))
    if line is None:
        line = ET.Element(q("a:ln"))
        props.insert(2 + int(any(props.find(q("a:" + s)) is not None for s in ("noFill", "solidFill"))), line)
    if old is None or (paint.stroke, paint.stroke_alpha) != (old.stroke, old.stroke_alpha):
        paint_node(line, paint.stroke, paint.stroke_alpha, 0)
    if not paint.stroke:
        return
    width = round(paint.width * scale)
    if not 0 < width <= 20116800:
        raise ValueError
    if old is None or paint.width != old.width:
        line.set("w", str(width))
    if old is None or paint.cap != old.cap:
        line.set("cap", {v: k for k, v in CAPS.items()}[paint.cap])
    if old is None or paint.dash != old.dash or (paint.dash and paint.width != old.width):
        for tag in ("a:prstDash", "a:custDash"):
            node = line.find(q(tag))
            if node is not None:
                line.remove(node)
        if paint.dash:
            dash = add(line, "a:custDash")
            ratios = [round(checked(v * scale / width, 20000) * 100000) for v in paint.dash]
            if len(ratios) % 2 or not all(ratios[1::2]):
                raise ValueError
            for d, sp in zip(ratios[::2], ratios[1::2]):
                add(dash, "a:ds", d=d, sp=sp)
    if old is None or (paint.join, paint.miter) != (old.join, old.miter):
        for tag in JOINS:
            node = line.find(q("a:" + tag))
            if node is not None:
                line.remove(node)
        node = add(line, "a:" + paint.join)
        if paint.join == "miter":
            node.set("lim", str(round(paint.miter * 100000)))
    for side in ("head", "tail"):
        kind = getattr(paint, side)
        if kind != ("none" if old is None else getattr(old, side)):
            node = line.find(q("a:" + side + "End"))
            if node is None:
                node = add(line, "a:" + side + "End")
            node.set("type", kind)
    # CT_LineProperties requires dash, join and arrow ends in this order.
    order = [
        "noFill",
        "solidFill",
        "prstDash",
        "custDash",
        "round",
        "bevel",
        "miter",
        "headEnd",
        "tailEnd",
        "extLst",
    ]
    rank = {q("a:" + k): i for i, k in enumerate(order)}
    line[:] = sorted(line, key=lambda node: rank.get(node.tag, len(order)))
