"""Resolve inherited slide objects, speaker notes, and chart data."""

import io
import math
import re
from copy import deepcopy
from zipfile import ZipFile

from lxml import etree as ET

from .common import NS, dump, num, q, xml
from .notation import literal, unliteral
from .render import relfile, resolve, shape_nodes, write_package

C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
X = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def theme(parts, name):
    """Theme part of a slide."""
    for kind in ("slideLayout", "slideMaster", "theme"):
        name = related(parts, name, kind)
        if name is None:
            return None
    return xml(parts[name])


def related(parts, name, kind, rid=None):
    key = relfile(name)
    if key in parts:
        for r in xml(parts[key]):
            if (
                r.get("TargetMode") != "External"
                and r.get("Type", "").endswith("/" + kind)
                and (not rid or r.get("Id") == rid)
            ):
                p = resolve(name, r)
                if p in parts:
                    return p


def placeholder(parts, name, shape, formatting=False):
    """Materialize inherited geometry in a copy or on a moved placeholder."""
    ph = shape.find("p:nvSpPr/p:nvPr/p:ph", NS)
    sp = shape.find(q("spPr"))
    if ph is None or sp is None:
        return
    ancestors = []
    role = ph.get("type", "obj")
    layout = related(parts, name, "slideLayout")
    master = related(parts, layout, "slideMaster") if layout else None
    for path in (layout, master):
        if not path:
            continue
        for candidate in shape_nodes(xml(parts[path])):
            tag = candidate.find("p:nvSpPr/p:nvPr/p:ph", NS)
            if tag is None:
                continue
            if path == layout:
                if ph.get("idx", "0") != tag.get("idx", "0"):
                    continue
                role = tag.get("type", role)
            elif tag.get("type", "obj") != {"ctrTitle": "title", "obj": "body", "subTitle": "body"}.get(
                role, role
            ):
                continue
            ancestors.append(candidate)
            break
    for source in ancestors:
        xf = source.find("p:spPr/a:xfrm", NS)
        if xf is not None and sp.find(q("a:xfrm")) is None:
            sp.insert(0, deepcopy(xf))
    if not formatting or not master:
        return
    style = "titleStyle" if role in ("title", "ctrTitle") else "bodyStyle"
    base = xml(parts[master]).find("p:txStyles/p:" + style, NS)
    body = shape.find(q("txBody"))
    if body is None:
        return
    settings = body.find(q("a:bodyPr"))
    if settings is not None:
        for parent in ancestors:
            parent_body = parent.find("p:txBody/a:bodyPr", NS)
            if parent_body is not None:
                for k, v in parent_body.attrib.items():
                    if k not in settings.attrib:
                        settings.set(k, v)
    for para in body.findall(q("a:p")):
        props = para.find(q("a:pPr"))
        if props is None:
            props = ET.Element(q("a:pPr"))
            para.insert(0, props)
        level = props.get("lvl", "0")
        if not level.isdigit() or not 0 <= int(level) <= 8:
            continue
        key = q("a:lvl" + str(int(level) + 1) + "pPr")
        choices = [p.find("p:txBody/a:lstStyle/" + key, NS) for p in [shape, *ancestors]]
        if base is not None:
            choices.append(base.find(key))
        for source in choices:
            if source is None:
                continue
            if "algn" in source.attrib and "algn" not in props.attrib:
                props.set("algn", source.get("algn"))
            fmt = source.find(q("a:defRPr"))
            if fmt is not None:
                default = props.find(q("a:defRPr"))
                if default is None:
                    props.append(deepcopy(fmt))
                elif fmt.get("sz") and not default.get("sz"):
                    default.set("sz", fmt.get("sz"))


def chart_path(parts, name, el):
    chart = el.find(".//" + C + "chart")
    if chart is not None:
        return related(parts, name, "chart", chart.get(q("r:id")))


def points(series, kind):
    node = series.find(C + kind)
    if node is None:
        return []
    return [
        (int(pt.get("idx")), pt.find(C + "v"))
        for pt in node.iter(C + "pt")
        if pt.get("idx", "").isdigit() and pt.find(C + "v") is not None
    ]


def values(root):
    for i, series in enumerate(root.iter(C + "ser")):
        for key in ("val", "xVal", "yVal", "bubbleSize"):
            node = series.find(C + key)
            if node is None:
                continue
            for j, v in points(series, key):
                if v.text and re.fullmatch(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?", v.text):
                    yield f"s{i}{key}n{j}", v, node, j


def write_auxiliary(parts, names, definitions, report):
    charts = {}
    for i, name in enumerate(names, 1):
        notes = related(parts, name, "notesSlide")
        if notes:
            runs = notes_runs(xml(parts[notes]))
            if runs:
                definitions.append(f"\n% Speaker notes, slide {i}")
                report[i - 1]["noteRuns"] = len(runs)
            for j, t in enumerate(runs):
                definitions.append(
                    r"\saikuNoteDef{p" + str(i) + "n" + str(j) + "}{" + literal(t.text or "") + "}"
                )
        for el in shape_nodes(xml(parts[name])):
            path = chart_path(parts, name, el)
            if not path or path in charts:
                continue
            prefix = f"c{len(charts) + 1}"
            charts[path] = prefix
            definitions.append(f"\n% Chart {prefix}, slide {i}")
            for key, v, _, _ in values(xml(parts[path])):
                definitions.append(r"\saikuDataDef{" + prefix + key + "}{" + v.text + "}")
                r = report[i - 1]
                r["chartValues"] = r.get("chartValues", 0) + 1
    return charts


def notes_runs(root):
    return [
        v
        for shape in shape_nodes(root)
        if shape.find("p:nvSpPr/p:nvPr/p:ph[@type='body']", NS) is not None
        for v in shape.iter(q("a:t"))
    ]


def chart_tex(parts, path, prefix, box):
    if not path or not box:
        return
    root = xml(parts[path])
    plot = root.find(".//" + C + "plotArea")
    if plot is None:
        return
    kinds = [ch for ch in plot if len(ch.findall(C + "ser"))]
    if len(kinds) != 1 or kinds[0].tag not in (C + "barChart", C + "lineChart"):
        return
    kind = kinds[0]
    bars = kind.tag == C + "barChart"
    grouping = kind.find(C + "grouping")
    if grouping is not None and grouping.get("val") not in ("standard", "clustered"):
        return
    if bars and kind.find(C + "barDir").get("val") != "col":
        return
    series = kind.findall(C + "ser")
    cats = [literal(v.text or "") for j, v in points(series[0], "cat")]
    if not 1 <= len(cats) <= 80 or any("{" in s or "}" in s or "," in s for s in cats):
        return
    x, y, w, h = box
    if min(w, h) < 70:
        return
    points_map = {key for key, _, _, _ in values(root)}
    lines = []
    for i, item in enumerate(series):
        entries = [prefix + f"s{i}valn{j}" for j in range(len(cats))]
        if not all(key[len(prefix) :] in points_map for key in entries):
            return
        coords = " ".join("(" + str(j) + r",{\saikuValue{" + key + "}})" for j, key in enumerate(entries))
        lines.append(r"\addplot+ coordinates {" + coords + "};")
    ticks = ",".join(str(j) for j in range(len(cats)))
    labels = ",".join("{" + s + "}" for s in cats)
    opts = [
        ("ybar" if bars else "mark=*"),
        "axis lines=left",
        "enlarge x limits=0.28",
        "xtick={" + ticks + "}",
        "xticklabels={" + labels + "}",
        "width=" + num(w) + r"\saikuunit",
        "height=" + num(h) + r"\saikuunit",
        r"tick label style={font=\scriptsize,inner sep=2pt}",
        "xticklabel style={anchor=north}",
        "yticklabel style={anchor=east}",
    ]
    if bars:
        opts += ["bar width=" + num(min(24, 0.55 * w / (len(series) * len(cats)))) + r"\saikuunit"]
        if all(float(v.text) >= 0 for key, v, _, _ in values(root)):
            opts.append("ymin=0")
    return (
        r"\node[anchor=north west] at ("
        + num(x)
        + ","
        + num(y)
        + r"){\begin{tikzpicture}[every node/.style={}]\begin{axis}["
        + ",".join(opts)
        + "]"
        + "".join(lines)
        + r"\end{axis}\end{tikzpicture}};"
    )


def cell(node, idx):
    formula = node.find(".//" + C + "f")
    if formula is None:
        return
    m = re.fullmatch(
        r"(?:'((?:[^']|'')+)'|([^!]+))!\$?([A-Z]+)\$?([0-9]+)(?::\$?([A-Z]+)\$?([0-9]+))?", formula.text or ""
    )
    if not m:
        raise ValueError("Unsupported workbook range; edit the chart data in PowerPoint")
    col, row = m[3], int(m[4])
    if m[5] and m[5] != col:
        if m[6] != m[4] or len(col) != 1 or ord(col) + idx > ord("Z"):
            raise ValueError("Unsupported workbook range")
        col = chr(ord(col) + idx)
    else:
        row += idx
    return (m[1] or m[2]).replace("''", "'"), col + str(row)


def patch_workbook(data, edits):
    with ZipFile(io.BytesIO(data)) as archive:
        if sum(z.file_size for z in archive.infolist()) > 128 * 1024**2:
            raise ValueError("Embedded workbook too large")
        parts = {k: archive.read(k) for k in archive.namelist()}
    main = "xl/workbook.xml"
    sheets = xml(parts[main])
    docs = {}
    for (sheet, addr), value in edits.items():
        ref = next((n.get(q("r:id")) for n in sheets.iter(X + "sheet") if n.get("name") == sheet), None)
        name = related(parts, main, "worksheet", ref) if ref else None
        if not name:
            raise ValueError("Chart data worksheet not found")
        if name not in docs:
            docs[name] = xml(parts[name])
        c = docs[name].find(".//" + X + "c[@r='" + addr + "']")
        if c is None or c.find(X + "f") is not None or c.get("t", "n") != "n":
            raise ValueError("Cannot replace a formula or non-numeric worksheet cell: " + addr)
        v = c.find(X + "v")
        if v is None:
            v = ET.SubElement(c, X + "v")
        v.text = value
    for name, doc in docs.items():
        parts[name] = dump(doc)
    result = io.BytesIO()
    write_package(result, parts)
    return result.getvalue()


def apply_auxiliary(parts, names, changes):
    modified = False
    charts = {}
    for i, name in enumerate(names, 1):
        notes = related(parts, name, "notesSlide")
        if notes:
            root = xml(parts[notes])
            dirty = False
            for j, t in enumerate(notes_runs(root)):
                k, v = changes.pop(f"p{i}n{j}", (None, None))
                if k != "Note":
                    raise ValueError("Missing note in objects.tex")
                if literal(t.text or "") != v:
                    t.text = unliteral(v)
                    dirty = True
            if dirty:
                parts[notes] = dump(root)
                modified = True
        for shape in shape_nodes(xml(parts[name])):
            path = chart_path(parts, name, shape)
            if not path or path in charts:
                continue
            charts[path] = prefix = f"c{len(charts) + 1}"
            root = xml(parts[path])
            book = related(parts, path, "package")
            cells = {}
            dirty = False
            for key, v, node, j in values(root):
                k, s = changes.pop(prefix + key, (None, None))
                if k != "Data":
                    raise ValueError("Missing chart point in objects.tex")
                if v.text == s:
                    continue
                if not math.isfinite(float(s)):
                    raise ValueError("Not a finite chart value")
                v.text = str(float(s)) if "e" in s.lower() else s
                dirty = True
                if book and (addr := cell(node, j)):
                    cells[addr] = v.text
            if dirty:
                parts[path] = dump(root)
                if cells:
                    parts[book] = patch_workbook(parts[book], cells)
                modified = True
    return modified
