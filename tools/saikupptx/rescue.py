"""Last-resort page rendering, independent of the Impress import filter."""

import re

from .common import NS, q, xml
from .notation import tex_math
from .render import isolated_shapes, relfile, resolve, shape_nodes


def color(el, default=None):
    if el is None or el.find(q("a:noFill")) is not None:
        return None
    rgb = el.find("a:solidFill/a:srgbClr", NS)
    if rgb is None or not re.fullmatch(r"[0-9a-fA-F]{6}", rgb.get("val", "")):
        return default
    return tuple(c / 255 for c in bytes.fromhex(rgb.get("val")))


def approximate(parts, names, dest, flat):
    import pymupdf as pdf

    from .office import placeholder
    from .overlay_merge import counted

    size = xml(parts["ppt/presentation.xml"]).find(q("sldSz"))
    w, h = (int(size.get(axis)) / 12700 for axis in ("cx", "cy"))
    out = pdf.open()
    font = pdf.Font("japan")

    def write(page, text, rect, pt, rgb, center=False):
        if not text.strip():
            return
        pt = max(2, min(pt, rect.height * 0.9, rect.width * pt / max(1, font.text_length(text, fontsize=pt))))
        x = rect.x0 + (rect.width - font.text_length(text, fontsize=pt)) / 2 if center else rect.x0
        line = pdf.TextWriter(page.rect)
        line.append((x, rect.y0 + (rect.height + pt * 0.68) / 2), text, font=font, fontsize=pt)
        line.write_text(page, color=rgb or (0, 0, 0))

    def layers():
        # The first N pages are backgrounds. All layer numbers in main.tex
        # must stay stable when switching renderers between import and refresh.
        for name in names:
            root = xml(parts[name])
            yield name, root, shape_nodes(root) if name in flat else [], True
        for name in names:
            if name not in flat:
                root = xml(parts[name])
                for shape in isolated_shapes(root):
                    yield name, root, [shape], False

    for name, root, shapes, background in layers():
        page = out.new_page(width=w, height=h)
        bg = color(root.find("p:cSld/p:bg/p:bgPr", NS))
        if background and bg:
            page.draw_rect(page.rect, fill=bg, color=None)
        if not shapes:
            continue
        rels = (
            {
                r.get("Id"): resolve(name, r)
                for r in xml(parts[relfile(name)])
                if r.get("TargetMode") != "External"
            }
            if relfile(name) in parts
            else {}
        )

        def draw(shape, i, sx=1, sy=1, dx=0, dy=0, *, shapes=shapes, rels=rels, page=page):
            if shape.tag == q("mc:AlternateContent"):
                choice = shape.find("mc:Fallback/*", NS)
                shape = choice if choice is not None else shape.find("mc:Choice/*", NS)
                if shape is None:
                    return
            props = shape.find(q("spPr"))
            xf = shape.find("p:grpSpPr/a:xfrm", NS)
            if xf is None:
                xf = shape.find("p:xfrm", NS)
            if xf is None:
                xf = shape.find("p:spPr/a:xfrm", NS)
            if xf is None or xf.find(q("a:off")) is None or xf.find(q("a:ext")) is None:
                height = h / max(1, len(shapes))
                rect = pdf.Rect(24, i * height, w - 24, (i + 1) * height)
            else:
                pos, ext = xf.find(q("a:off")), xf.find(q("a:ext"))
                x, y = dx + sx * int(pos.get("x")) / 12700, dy + sy * int(pos.get("y")) / 12700
                width, height = sx * int(ext.get("cx")) / 12700, sy * int(ext.get("cy")) / 12700
                rect = pdf.Rect(x, y, x + max(0.1, width), y + max(0.1, height))
            if shape.tag == q("grpSp"):
                if xf is not None and xf.find(q("a:chExt")) is not None:
                    co, ce = xf.find(q("a:chOff")), xf.find(q("a:chExt"))
                    sx, sy = (
                        rect.width * 12700 / max(1, int(ce.get("cx"))),
                        rect.height * 12700 / max(1, int(ce.get("cy"))),
                    )
                    dx, dy = rect.x0 - sx * int(co.get("x")) / 12700, rect.y0 - sy * int(co.get("y")) / 12700
                for child in shape:
                    if child.tag not in (q("nvGrpSpPr"), q("grpSpPr")):
                        draw(child, i, sx, sy, dx, dy)
                return
            blip = shape.find(".//a:blip", NS)
            if blip is not None:
                image = parts.get(rels.get(blip.get(q("r:embed"))))
                if image:
                    try:
                        page.insert_image(rect, stream=image, keep_proportion=False)
                        return
                    except (RuntimeError, ValueError):
                        pass
            if props is not None:
                kind = props.find(q("a:prstGeom"))
                kind = kind.get("prst") if kind is not None else "rect"
                fill = color(props)
                ln = props.find(q("a:ln"))
                stroke = color(ln, (0, 0, 0))
                if shape.tag == q("cxnSp") or kind == "line":
                    page.draw_line(rect.tl, rect.br, color=stroke or (0, 0, 0))
                elif fill or stroke:
                    fn = page.draw_oval if kind == "ellipse" else page.draw_rect
                    fn(rect, fill=fill, color=stroke)
            paragraphs = shape.findall(".//a:p", NS)
            for n, (p, count) in enumerate(zip(paragraphs, counted(paragraphs))):
                shown = p.find("a:pPr/a:buClr/*/a:alpha[@val='0']", NS) is None
                chunks = [f"{count}. "] if count and shown else []
                for el in p.iter(q("a:t"), q("m:oMath")):
                    if el.tag == q("a:t"):
                        hidden = el.getparent().find("a:rPr/a:solidFill/*/a:alpha[@val='0']", NS)
                        chunks.append((el.text or "") if hidden is None else " " * len(el.text or ""))
                    else:
                        try:
                            chunks.append(tex_math(el))
                        except ValueError:
                            seen = (t for t in el.iter(q("m:t")) if next(t.iterancestors(q("m:phant")), None) is None)
                            chunks.extend(t.text or "" for t in seen)
                fmt = p.find(".//a:rPr", NS)
                pt = int(fmt.get("sz", 1800)) / 100 if fmt is not None else 18
                step = rect.height / len(paragraphs)
                box = pdf.Rect(rect.x0, rect.y0 + step * n, rect.x1, rect.y0 + step * (n + 1))
                write(
                    page, "".join(chunks), box, pt, color(fmt), p.find("a:pPr[@algn='ctr']", NS) is not None
                )

        for i, shape in enumerate(shapes):
            try:
                placeholder(parts, name, shape)
                draw(shape, i)
            except (TypeError, ValueError, RuntimeError, OverflowError, AttributeError):
                text = " ".join(t.text or "" for t in shape.iter(q("a:t"), q("m:t")))
                write(page, text, pdf.Rect(12, 12 + i * 22, w - 12, 34 + i * 22), 16, None)
    out.subset_fonts()
    out.save(dest, deflate=True, garbage=3)
    out.close()
