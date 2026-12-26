"""Object-addressed TeX sources for both presentation and in-place OOXML edits."""

import re
from collections import defaultdict
from pathlib import PurePosixPath

from .common import NS, dump, num, q, xml
from .notation import literal, replace_math, tex_math, unliteral
from .office import apply_auxiliary, chart_path, chart_tex, placeholder, write_auxiliary
from .render import relfile, resolve, shape_nodes, spid, text_copy, text_layers

DEFINITIONS = r"""
\newcommand{\saikuTextDef}[2]{\expandafter\def\csname saikuValue#1\endcsname{#2}}
\let\saikuMathDef\saikuTextDef
\let\saikuPathDef\saikuTextDef
\let\saikuNoteDef\saikuTextDef
\let\saikuDataDef\saikuTextDef
\newcommand{\saikuValue}[1]{\csname saikuValue#1\endcsname}
\newcommand{\saikuCR}{\space}
\newcommand{\saikuTab}{\quad}
\newcommand{\saikuNative}[2]{\expandafter\def\csname saikuPage#1\endcsname{#2}}
\input{objects.tex}
\input{layout.tex}
\let\saikuReference\saikuArt
\renewcommand{\saikuArt}[1]{%
  \ifcsname saikuPage#1\endcsname
    \begin{tikzpicture}[x=\saikuunit,y=-\saikuunit,inner sep=0pt,outer sep=0pt]%
      \path[use as bounding box] (0,0) rectangle (960,\saikuSceneHeight);
      \begin{scope}[overlay]\csname saikuPage#1\endcsname\end{scope}
    \end{tikzpicture}%
  \else\saikuReference{#1}\fi}
"""
RECORD = re.compile(r"^\\saiku(Text|Math|Path|Data|Note)Def\{([a-zA-Z0-9]+)\}\{(.*)\}$")
RANGE = r"""\ExplSyntaxOn
\NewExpandableDocumentCommand{\saikuRange}{mmm}
  {\exp_args:Ne \str_range:nnn {\saikuValue{#1}}{#2}{#3}}
\ExplSyntaxOff"""
VALID_COLOR = re.compile("[A-Fa-f0-9]{6}")


def definitions(w, h):
    return r"\newcommand{\saikuSceneHeight}{" + num(960 * h / w) + "}\n" + DEFINITIONS


def primary(el):
    if el.tag == q("mc:AlternateContent"):
        for branch in el:
            if len(branch):
                return branch[0]
    return el


def content(root, kind):
    # Only one branch of mc:AlternateContent is rendered. Do not turn
    # text from the fallback picture into an extra editable run.
    return [e for e in root.iter(q(kind)) if next(e.iterancestors(q("mc:Fallback")), None) is None]


def dims(el, factor):
    xf = el.find("p:spPr/a:xfrm", NS)
    if xf is None:
        xf = el.find("p:xfrm", NS)
    if xf is None:
        return
    origin, ext = xf.find(q("a:off")), xf.find(q("a:ext"))
    if origin is None or ext is None:
        return
    values = tuple(
        int(n.get(a, "0")) * factor for n, a in ((origin, "x"), (origin, "y"), (ext, "cx"), (ext, "cy"))
    )
    if max(map(abs, values)) > 6000 or min(values[2:]) < 0:
        return
    return values


def style(node, default, factor):
    size, bold, italic, color = 18, False, False, "1E2226"
    for fmt in (default, node):
        if fmt is None:
            continue
        size = float(fmt.get("sz", size * 100)) / 100
        bold = str(fmt.get("b", int(bold))) in ("1", "true")
        italic = str(fmt.get("i", int(italic))) in ("1", "true")
        rgb = fmt.find("a:solidFill/a:srgbClr", NS)
        if rgb is not None and VALID_COLOR.fullmatch(rgb.get("val", "")):
            color = rgb.get("val")
    size = max(1, min(size * 12700 * factor, 300))
    return (
        r"\saikufontsize{"
        + num(size)
        + r"}\color[HTML]{"
        + color
        + "}{}"  # \color drops a space behind it
        + (r"\bfseries " if bold else "")
        + (r"\itshape " if italic else "")
    )


def paragraphs(body, refs, factor):
    result = []
    for p in body.findall(q("a:p")):
        default = p.find("a:pPr/a:defRPr", NS)
        spans = []
        for child in p:
            if child.tag == q("a:br"):
                spans.append(r"\newline{}")
                continue
            if child.tag == q("a:pPr") or child.tag == q("a:endParaRPr"):
                continue
            for item in child.iter(q("a:t"), q("m:oMath")):
                if item not in refs:
                    return
                key = refs[item]
                value = (
                    r"\saikuRange{" + key[0] + "}{" + str(key[1]) + "}{" + str(key[2]) + "}"
                    if isinstance(key, tuple)
                    else r"\saikuValue{" + key + "}"
                )
                fmt = child.find(".//a:rPr", NS)
                if item.tag == q("m:oMath"):
                    ext = body.getparent().find("p:spPr/a:xfrm/a:ext", NS)
                    size = int(fmt.get("sz", 1800)) if fmt is not None else 1800
                    display = (
                        ext is not None
                        and int(ext.get("cy", 0)) > size * 127 * 1.8
                        and len(p.findall(".//m:oMath", NS)) == 1
                    )
                    value = "$" + (r"\displaystyle " if display else "") + value + "$"
                elif (
                    item.text
                    and all(0x1D400 <= ord(c) <= 0x1D7FF or c.isdigit() for c in item.text)
                    and not item.text.isdigit()
                ):
                    value = "$" + value + "$"
                if fmt is not None and fmt.find("a:solidFill/*/a:alpha[@val='0']", NS) is not None:
                    value = r"\phantom{" + value + "}"
                if fmt is not None and len(item.text or "") == 1 and abs(extra := int(fmt.get("spc", 0)) * 127 * factor) > 1:
                    value += r"\hspace{" + num(extra) + r"\saikuunit}"  # the room in the frame of a word
                spans.append("{" + style(fmt, default, factor) + value + "}")
        result.append("".join(spans))
    return result


def listed(shape, factor):
    """Bullets and indented paragraphs, which a node of TikZ would lose."""
    for props in shape.iterfind("p:txBody/a:p/a:pPr", NS):
        if any(props.find(q("a:" + kind)) is not None for kind in ("buChar", "buAutoNum", "buBlip")):
            return True
        if props.get("algn", "l") in ("l", "just") and int(props.get("marL", 0)) * factor > 1:
            return True
    return False


def textbox(shape, refs, factor):
    if listed(shape, factor):
        return None  # the layer of the PDF shows them
    body = shape.find(q("txBody"))
    if body is None or not (body.findall(".//a:t", NS) or body.findall(".//m:oMath", NS)):
        return ""
    box = dims(shape, factor)
    line = paragraphs(body, refs, factor)
    if box is None or line is None:
        return None
    bodypr = body.find(q("a:bodyPr"))
    if bodypr is None or bodypr.get("vert", "horz") != "horz":
        return None
    x, y, w, h = box
    left, top, right, bottom = (
        int(bodypr.get(k, d)) * factor
        for k, d in (("lIns", 91440), ("tIns", 45720), ("rIns", 91440), ("bIns", 45720))
    )
    align = shape.find("p:txBody/a:p/a:pPr", NS)
    a = align.get("algn", "l") if align is not None else "l"
    vertical = bodypr.get("anchor", "t")
    x += (w + left - right) / 2 if a == "ctr" else w - right if a == "r" else left
    y += (h + top - bottom) / 2 if vertical == "ctr" else h - bottom if vertical == "b" else top
    anchor = (
        " ".join(
            s
            for s in (
                {"t": "north", "b": "south", "ctr": ""}.get(vertical, "north"),
                {"ctr": "", "r": "east"}.get(a, "west"),
            )
            if s
        )
    ) or "center"
    opts = ["anchor=" + anchor, "align=" + {"ctr": "center", "r": "right"}.get(a, "left")]
    if bodypr.get("wrap") != "none" and w - left - right > 0:
        opts.append("text width=" + num(w - left - right) + r"\saikuunit")
    xf = shape.find("p:spPr/a:xfrm", NS)
    if xf is not None and xf.get("rot"):
        opts.append("rotate=" + num(-int(xf.get("rot")) / 60000))
    return (
        r"\node["
        + ",".join(opts)
        + "] at ("
        + num(x)
        + ","
        + num(y)
        + "){"
        + r"\\".join(s or r"\strut" for s in line)
        + "};"
    )


def table(shape, refs, factor):
    tbl = shape.find(".//a:tbl", NS)
    box = dims(shape, factor)
    if tbl is None or box is None:
        return
    x, y, _, _ = box
    widths = [int(col.get("w")) * factor for col in tbl.findall("a:tblGrid/a:gridCol", NS)]
    rows = tbl.findall(q("a:tr"))
    if not widths or len(widths) > 60 or any(not 4 < w <= 2000 for w in widths):
        return
    spec = "|".join("p{" + num(w - 4) + r"\saikuunit}" for w in widths)
    lines = []
    for row in rows:
        cells = []
        for cell in row.findall(q("a:tc")):
            if any(k in cell.attrib for k in ("hMerge", "vMerge", "gridSpan", "rowSpan")):
                return
            body = cell.find(q("a:txBody"))
            if body is None or (p := paragraphs(body, refs, factor)) is None:
                return
            cells.append(r"\newline{}".join(p))
        if len(cells) != len(widths):
            return
        lines.append(" & ".join(cells))
    return (
        r"\node[anchor=north west] at ("
        + num(x)
        + ","
        + num(y)
        + r"){\setlength{\tabcolsep}{2\saikuunit}"
        + r"\begin{tabular}{|"
        + spec
        + r"|}\hline "
        + r"\\\hline ".join(lines)
        + r"\\\hline\end{tabular}};"
    )


def image_refs(parts, names):
    """Expose original media without using archive paths as filenames."""
    files = {}
    refs = {}
    for name in names:
        if relfile(name) not in parts:
            continue
        for rel in xml(parts[relfile(name)]):
            if not rel.get("Type", "").endswith("/image") or rel.get("TargetMode") == "External":
                continue
            target = resolve(name, rel)
            suffix = PurePosixPath(target).suffix.lower()
            if target not in parts or suffix not in (
                ".png",
                ".jpg",
                ".jpeg",
                ".gif",
                ".svg",
                ".emf",
                ".wmf",
                ".tiff",
                ".webp",
            ):
                continue
            key = files.setdefault(target, f"assets/image{len(files) + 1:04d}{suffix}")
            refs[name, rel.get("Id")] = key
    return files, refs


def picture(shape, name, images, factor):
    box = dims(shape, factor)
    blip = shape.find("p:blipFill/a:blip", NS)
    if box is None or blip is None or shape.find("p:blipFill/a:srcRect", NS) is not None:
        return
    file = images.get((name, blip.get(q("r:embed"))), "")
    if not file.endswith((".png", ".jpg", ".jpeg")) or blip.find(".//asvg:svgBlip", NS) is not None:
        return
    x, y, w, h = box
    if min(w, h) <= 0:
        return
    return (
        r"\node[anchor=north west] at ("
        + num(x)
        + ","
        + num(y)
        + r"){\includegraphics[width="
        + num(w)
        + r"\saikuunit,height="
        + num(h)
        + r"\saikuunit]{"
        + file
        + "}};"
    )


def shapes(el):
    if el.tag == q("grpSp"):
        for child in el:
            if child.tag not in (q("nvGrpSpPr"), q("grpSpPr"), q("extLst")):
                yield from shapes(primary(child))
    else:
        yield el


def render_shape(el, name, refs, paths, images, factor):
    if el.tag == q("grpSp"):
        xf = el.find("p:grpSpPr/a:xfrm", NS)
        if xf is None or any(xf.get(k, "0") not in ("0", "false") for k in ("rot", "flipH", "flipV")):
            return
        result = []
        for child in el:
            if child.tag in (q("nvGrpSpPr"), q("grpSpPr"), q("extLst")):
                continue
            code = render_shape(primary(child), name, refs, paths, images, factor)
            if code is None:
                return
            result.append(code)
        # DrawingML child coordinates refer to the group's child viewport.
        off, ext, co, ce = (xf.find(q("a:" + s)) for s in ("off", "ext", "chOff", "chExt"))
        if any(n is None for n in (off, ext, co, ce)):
            return
        sx, sy = (int(ext.get(a)) / max(1, int(ce.get(a))) for a in ("cx", "cy"))
        dx, dy = ((int(off.get(a)) - s * int(co.get(a))) * factor for a, s in (("x", sx), ("y", sy)))
        if max(abs(dx), abs(dy)) > 6000 or not 0 < sx < 100 or not 0 < sy < 100:
            return
        return (
            r"\begin{scope}[shift={("
            + num(dx)
            + ","
            + num(dy)
            + ")},xscale="
            + num(sx)
            + ",yscale="
            + num(sy)
            + r",transform shape]"
            + "".join(result)
            + r"\end{scope}"
        )
    if el.tag == q("pic"):
        return picture(el, name, images, factor)
    if el.tag == q("graphicFrame"):
        return table(el, refs, factor)
    if el.tag not in (q("sp"), q("cxnSp")):
        return
    text = textbox(el, refs, factor)
    if text is None:
        return
    path = paths.get(el)
    if path:
        return r"\saikuValue{" + path + "}" + text
    nv = el.find("p:nvSpPr/p:cNvSpPr", NS)
    props = el.find(q("spPr"))
    if (
        text
        and nv is not None
        and (nv.get("txBox") in ("1", "true") or el.find("p:nvSpPr/p:nvPr/p:ph", NS) is not None)
        and (
            props is None
            or not any(props.find(q("a:" + k)) is not None for k in ("solidFill", "gradFill", "blipFill"))
        )
    ):
        return text


def fields(el, prefix, factor):
    from .drawing import tikz

    for i, t in enumerate(content(el, "a:t")):
        yield "Text", prefix + f"t{i}", literal(t.text or ""), t
    for i, m in enumerate(content(el, "m:oMath")):
        try:
            value = tex_math(m)
        except (ValueError, RecursionError):
            continue
        yield "Math", prefix + f"m{i}", value, m
    for i, shape in enumerate(shapes(el)):
        if shape.tag not in (q("sp"), q("cxnSp")):
            continue
        nv = shape.find("p:nvSpPr/p:cNvSpPr", NS)
        if (
            nv is not None
            and nv.get("txBox") in ("1", "true")
            and shape.find("p:spPr/a:solidFill", NS) is None
        ):
            continue
        code = tikz(shape, factor)
        if code:
            yield "Path", prefix + f"g{i}", " ".join(code.splitlines()), shape


def animated_text(shape, refs, paths, selected, factor):
    """Use the same run boundaries as the PDF layers. All copies reference
    the original editable text, including the part hidden on each build."""
    if not refs or any(t.tag != q("a:t") for t in refs):
        return
    if any(shape.find(".//a:" + kind, NS) is not None for kind in ("buChar", "buAutoNum", "buBlip")):
        return
    runs = content(shape, "a:t")
    result = []
    for visible in [None, *selected]:
        copy = text_copy(shape, selected, visible)
        labels = {}
        pieces = iter(content(copy, "a:t"))
        for run in runs:
            value = run.text or ""
            start = 0
            while True:
                part = next(pieces, None)
                if part is None:
                    return
                end = start + len(part.text or "")
                if not start and end == len(value):
                    labels[part] = refs[run]
                elif end == start or literal(value) != value or value.strip() != value or "  " in value:
                    return
                else:
                    labels[part] = (refs[run], start + 1, end if end < len(value) else -1)
                if end >= len(value):
                    break
                start = end
        if next(pieces, None) is not None:
            return
        text = textbox(copy, labels, factor)
        if not text:
            return
        if visible is None:
            if shape in paths:
                text = r"\saikuValue{" + paths[shape] + "}" + text
            elif shape.find("p:spPr/a:solidFill", NS) is not None:
                return
        result.append(text)
    return result


def backgrounds(path, count):
    """A blank canvas or solid master background needs no PDF in editable mode."""
    import pymupdf

    with pymupdf.open(path) as doc:
        for i in range(count):
            page = doc[i]
            ink = page.get_bboxlog()
            if not ink:
                yield i + 1, (255, 255, 255)
                continue
            if any(kind != "fill-path" for kind, _ in ink):
                continue
            drawings = page.get_drawings()
            if not drawings:
                continue
            item = drawings[-1]
            if item["type"] != "f" or item["fill_opacity"] != 1 or not item["fill"]:
                continue
            if any(abs(a - b) > 0.1 for a, b in zip(item["rect"], page.rect)):
                continue
            lines = item["items"]
            # Some PDF writers use four line operators for the page rectangle.
            if len(lines) == 4 and all(op[0] == "l" for op in lines):
                corners = {
                    tuple(pt) for pt in (item["rect"].tl, item["rect"].tr, item["rect"].br, item["rect"].bl)
                }
                if {tuple(line[1]) for line in lines} != corners or any(
                    a.x != b.x and a.y != b.y for _, a, b in lines
                ):
                    continue
            elif len(lines) != 1 or lines[0][0] != "re":
                continue
            yield i + 1, tuple(round(255 * c) for c in item["fill"])


def write_sources(folder, parts, names, w, sheets, report):
    files, images = image_refs(parts, names)
    if files:
        (folder / "assets").mkdir()
        for name, path in files.items():
            (folder / path).write_bytes(parts[name])
    definitions = ["% Edit the second argument. Keep the key and one definition per line."]
    layout = ["% Generated placement. Edit the content in objects.tex and offsets in main.tex."]
    try:
        for i, (r, g, b) in backgrounds(folder / "layers.pdf", len(names)):
            layout.append(
                r"\saikuNative{"
                + str(i)
                + r"}{\path[fill={rgb,255:red,"
                + str(r)
                + ";green,"
                + str(g)
                + ";blue,"
                + str(b)
                + r"}] (0,0) rectangle (960,\saikuSceneHeight);}"
            )
            report[i - 1]["background"] = "solid"
    except (ValueError, RuntimeError, KeyError, TypeError, IndexError):
        pass  # Keep the reference layer for backgrounds the PDF reader cannot inspect.
    charts = write_auxiliary(parts, names, definitions, report)
    if charts:
        layout.extend([r"\usepackage{pgfplots}", r"\pgfplotsset{compat=1.18}"])
    for slide, name in enumerate(names, 1):
        root = xml(parts[name])
        layers = {key: line for _, key, line in sheets[slide - 1][1]}
        split = text_layers(root)
        definitions.append(f"\n% Slide {slide}")
        stats = defaultdict(int)
        for shape in shape_nodes(root):
            key = spid(shape)
            el = primary(shape)
            refs, paths = {}, {}
            for kind, id_, value, item in fields(el, f"p{slide}s{key}", 960 / w):
                definitions.append(r"\saiku" + kind + "Def{" + id_ + "}{" + value + "}")
                (paths if kind == "Path" else refs)[item] = id_
                stats[kind.lower()] += 1
            line = layers.get(key, "")
            match = re.match(r"\\saikuPlace\{0\}\{0\}\{(\d+)\}", line)
            if not match:
                continue
            count = 1 + len(split.get(key, []))
            try:
                placeholder(parts, name, el, True)
                path = chart_path(parts, name, el)
                if key in split:
                    codes = animated_text(el, refs, paths, split[key], 960 / w)
                elif path:
                    codes = [chart_tex(parts, path, charts.get(path), dims(el, 960 / w))]
                else:
                    codes = [render_shape(el, name, refs, paths, images, 960 / w)]
            except (
                ValueError,
                TypeError,
                OverflowError,
                KeyError,
                RecursionError,
                AttributeError,
                IndexError,
            ):
                codes = None
            if codes and all(codes):
                if RANGE not in layout and any(r"\saikuRange{" in code for code in codes):
                    layout.append(RANGE)
                for index, code in enumerate(codes, int(match[1])):
                    layout.append(r"\saikuNative{" + str(index) + "}{" + code + "}")
                stats["native"] += count
            else:
                stats["reference"] += count
        report[slide - 1]["objects"] = dict(stats)
    (folder / "objects.tex").write_text("\n".join(definitions) + "\n", encoding="utf8")
    (folder / "layout.tex").write_text("\n".join(layout) + "\n", encoding="utf8")


def read_sources(src, parts, names, w, current, *, synced=None, sync=None):
    """Merge independent edits; an ambiguous text change is never discarded."""
    from .drawing import apply_tikz

    source = src / "objects.tex"
    if not source.exists():
        return False
    changes = {}
    for n, line in enumerate(source.read_text(encoding="utf8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("%"):
            continue
        m = RECORD.fullmatch(line.strip())
        if not m or m[2] in changes:
            raise ValueError(f"Invalid or duplicate definition in objects.tex line {n}")
        changes[m[2]] = (m[1], m[3])
    modified = apply_auxiliary(parts, names, changes)
    for i, name in enumerate(names):
        root = xml(parts[name])
        dirty = False
        for shape in shape_nodes(root):
            key = spid(shape)
            el = primary(shape)
            positions = {run: j for j, run in enumerate(content(shape, "a:t"))}
            for kind, ident, old, item in list(fields(el, f"p{i + 1}s{key}", 960 / w)):
                if ident not in changes:
                    raise ValueError(f"Missing definition in objects.tex: {ident}")
                k, value = changes.pop(ident)
                if kind != k:
                    raise ValueError(f"Type changed in objects.tex: {ident}")
                if k == "Text":
                    j = positions[item]
                    # After refresh the common ancestor of the two editable
                    # copies can differ from the immutable PPTX original.
                    base = (synced or {}).get(ident, old)
                    other = literal(current[i][key][j])
                    if value != base and other not in (base, value):
                        raise ValueError(f"Conflicting edits in text.json and objects.tex: {ident}")
                    merged = other if value == base else value
                    current[i][key][j] = unliteral(merged)
                    if sync is not None and (merged != old or base != old):
                        sync[ident] = merged
                elif old == value:
                    continue
                elif k == "Math":
                    replace_math(item, value)
                    dirty = True
                else:
                    if not apply_tikz(item, old, value, 960 / w):
                        raise ValueError(f"Use export for arbitrary TikZ edits to {ident}")
                    dirty = True
        if dirty:
            parts[name] = dump(root)
            modified = True
    if changes:
        raise ValueError("Unknown object in objects.tex: " + next(iter(changes)))
    for name, path in image_refs(parts, names)[0].items():
        file = src / path
        if file.is_file() and file.read_bytes() != parts[name]:
            parts[name] = file.read_bytes()
            modified = True
    return modified


def sync_text(source, sync):
    lines = source.splitlines(keepends=True)
    for i, line in enumerate(lines):
        m = RECORD.fullmatch(line.strip())
        if m and m[2] in sync:
            lines[i] = r"\saikuTextDef{" + m[2] + "}{" + sync[m[2]] + "}\n"
    return "".join(lines)
