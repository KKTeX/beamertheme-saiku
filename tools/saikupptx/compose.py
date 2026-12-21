"""Recover native text, formula and vector objects from a mixed PDF layer."""

import io
import re
from collections import Counter
from copy import deepcopy
from itertools import count

import pymupdf as pdf
from lxml import etree as ET

from .common import NS, add, q, xml
from .drawing import native_path
from .editable import make_editable
from .vector import LABEL, SVG

MATRIX = re.compile(r"matrix\(([-+0-9.e]+),0,0,([-+0-9.e]+),([-+0-9.e]+),([-+0-9.e]+)\)")


def glyphs(page):
    # SVG retains paths, transforms and paint order. MuPDF's structured
    # text supplies typeface and advances at those same PDF coordinates.
    result = {}
    for block in page.get_text("rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                for c in span["chars"]:
                    if c.get("synthetic"):
                        continue
                    x, y = c["origin"]
                    result[round(x * 10), round(y * 10)] = (span["font"], c["bbox"][2])
    return result


def glyph(el, index):
    text = el.get("data-text", "")
    matrix = MATRIX.fullmatch(el.get("transform", ""))
    if not matrix or not text or el.tag != SVG + "path":
        return
    size, neg, x, y = map(float, matrix.groups())
    if size <= 0 or abs(neg + size) > 0.001:
        return
    label = index.get((round(x * 10), round(y * 10)))
    if label is None:
        return
    font, end = label
    return text, font, el.get("fill", "#000000"), size, x, y, end


def segments(root, index):
    # A visual line can contain prose, a formula, several font styles
    # and a diagram. Never move text behind a later cover or mask.
    run = []
    previous = None
    for el in root:
        g = glyph(el, index)
        if run and (
            not g
            or g[1:4] != previous[1:4]
            or abs(g[5] - previous[5]) > 0.05
            or not -g[3] * 0.4 <= g[4] - previous[6] <= g[3] * 0.95
        ):
            yield run
            run = []
        if g:
            run.append((el, g))
            previous = g
        else:
            yield el
    if run:
        yield run


def cropped(elements, box):
    x, y, w, h = box
    root = ET.Element(
        SVG + "svg", nsmap={None: SVG[1:-1]}, width=str(w), height=str(h), viewBox=f"{x} {y} {w} {h}"
    )
    for item in elements:
        root.append(deepcopy(item))
    return ET.tostring(root)


def image_box(elements, bounds):
    # Restrict the picture to the component's own ink, including fraction
    # bars, radicals, filled backgrounds and other non-glyph marks.
    x, y = bounds[:2]
    with (
        pdf.open(stream=cropped(elements, bounds), filetype="svg") as svg,
        pdf.open(stream=svg.convert_to_pdf(), filetype="pdf") as doc,
    ):
        rect = pdf.Rect()
        for _, bbox in doc[0].get_bboxlog():
            rect |= pdf.Rect(bbox)
        rect &= doc[0].rect
        if rect.is_empty:
            return bounds
        return x + rect.x0, y + rect.y0, rect.width, rect.height


def png(data):
    with pdf.open(stream=data, filetype="svg") as svg:
        factor = min(5, 2048 / max(1, svg[0].rect.width, svg[0].rect.height))
        return io.BytesIO(svg[0].get_pixmap(matrix=pdf.Matrix(factor, factor), alpha=True).tobytes("png"))


def as_picture(slide, data, pos, ident, name, attach_svg):
    tmp = slide.shapes.add_picture(png(data), *pos)
    tmp.name = name
    tmp._element.find(".//" + q("cNvPr")).set("id", str(ident))
    attach_svg(slide, tmp, (data, ""))
    el = tmp._element
    el.getparent().remove(el)
    return el


def compose(slide, pic, svg, page, factor, attach_svg, group):
    """Build off-tree. Fall back to the intact original if a piece fails."""
    root = xml(svg[0])
    bounds = tuple(map(float, root.get("viewBox").split()))
    scale = factor * 12700
    old = pic.find("p:nvPicPr/p:cNvPr", NS)
    prefix = old.get("name")
    ids = count(slide.shapes._next_shape_id)
    components = []
    stats = Counter()
    warnings = []
    for segment in segments(root, page["glyphs"]):
        pts = None
        ident = next(ids)
        name = prefix + "." + str(len(components) + 1)
        if isinstance(segment, list):
            elements = [p for p, g in segment]
            a, b = segment[0][1], segment[-1][1]
            size, x, y, end = a[3], a[4], a[5], b[6]
            label = ""
            last = None
            for _, item in segment:
                if (
                    last is not None
                    and item[4] - last > size * 0.14
                    and not item[0].isspace()
                    and not label.endswith(" ")
                ):
                    label += " "
                label += item[0]
                last = item[6]
            body = label
            if not label.strip():
                continue
            font = a[1]
            # Text boxes are centered on the glyph's optical vertical center.
            box = (x, y - size * 0.86, max(size * 0.12, end - x), size)
        else:
            path = native_path(segment, bounds, scale, ident, name)
            if path is not None:
                components.append(path)
                stats["paths"] += 1
                continue
            eq = re.fullmatch(r"saiku-equation-(\d+)", segment.get(LABEL, ""))
            body = ("$" + page["math"][int(eq[1])] + "$") if eq and page.get("math") else None
            if eq and page.get("mathSizes"):
                pts = page["mathSizes"][int(eq[1])]
            elements = [segment]
            label = "".join(p.get("data-text", "") for p in segment.iter())
            font = "Cambria Math"
            box = image_box(elements, bounds)
        data = cropped(elements, box)
        pos = [round(v * scale) for v in box]
        if min(pos[2:]) < 1:
            return
        kind = None
        if body:
            # Reuse the isolated-box converter, preserving these per-run
            # transforms rather than the outer animated group's extents.
            staging = ET.Element("staging")
            proxy = add(staging, "pic")
            add(add(proxy, "nvPicPr"), "cNvPr", id=ident, name=name)
            xf = add(add(proxy, "spPr"), "a:xfrm")
            add(xf, "a:off", x=pos[0], y=pos[1])
            add(xf, "a:ext", cx=pos[2], cy=pos[3])
            kind = make_editable(
                proxy,
                (data, label),
                {"body": body, "fonts": {font}, "pts": pts, "literal": True},
                factor,
                warnings,
            )
            if kind == "equations":
                fallback = staging[0].find(q("mc:Fallback"))
                fallback[:] = [as_picture(slide, data, pos, ident, name, attach_svg)]
            if kind:
                components.append(staging[0])
                stats[kind] += 1
        if not kind:
            components.append(as_picture(slide, data, pos, ident, name, attach_svg))
            stats["pictures"] += 1
    if not components or not (stats["text"] or stats["paths"] or stats["equations"]):
        return
    if "origin" in page:
        for component in components:
            for off in component.findall(".//a:xfrm/a:off", NS):
                for key, delta in zip(("x", "y"), page["origin"]):
                    off.set(key, str(int(off.get(key)) + delta))
    if group and len(components) > 1:
        tree = ET.Element(q("grpSp"))
        nv = add(tree, "nvGrpSpPr")
        nv.append(deepcopy(old))
        add(nv, "cNvGrpSpPr")
        add(nv, "nvPr")
        props = add(tree, "grpSpPr")
        xf = deepcopy(pic.find("p:spPr/a:xfrm", NS))
        add(xf, "a:chOff", **xf.find(q("a:off")).attrib)
        add(xf, "a:chExt", **xf.find(q("a:ext")).attrib)
        props.append(xf)
        tree.extend(components)
        pic.getparent().replace(pic, tree)
    else:
        if len(components) == 1:
            for el in components[0].findall(".//p:cNvPr", NS):
                el.getparent().replace(el, deepcopy(old))
        for component in components:
            pic.addprevious(component)
        pic.getparent().remove(pic)
    page["warnings"].extend(warnings)
    return stats
