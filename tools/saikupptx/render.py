"""Render a throwaway copy with one background and one vector page per shape."""

import os
import posixpath
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

import regex
from lxml import etree as ET
from pypdf import PdfReader, PdfWriter
from pypdf.errors import PdfReadError

from .common import NS, add, dump, q, xml

REL = "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship"
OVERRIDE = "{http://schemas.openxmlformats.org/package/2006/content-types}Override"
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
SENTINEL = "0353AF"
STRICT = b"http://purl.oclc.org/ooxml/"
URI_ROOTS = {
    b"presentationml/": b"http://schemas.openxmlformats.org/presentationml/2006/",
    b"drawingml/": b"http://schemas.openxmlformats.org/drawingml/2006/",
    b"officeDocument/": b"http://schemas.openxmlformats.org/officeDocument/2006/",
    b"spreadsheetml/": b"http://schemas.openxmlformats.org/spreadsheetml/2006/",
}


def normalize_strict(parts):
    # Adapt namespace declarations and relationship types in the working copy.
    # Literal text containing a namespace URL must not be changed.
    pattern = re.compile(
        rb"""((?:xmlns(?::[\w.-]+)?|Type)\s*=\s*['"])"""
        + re.escape(STRICT)
        + rb"(presentationml/|drawingml/|officeDocument/|spreadsheetml/)"
    )
    for name, data in parts.items():
        if name.endswith((".rels", ".xml")) and STRICT in data:
            parts[name] = pattern.sub(lambda m: m[1] + URI_ROOTS[m[2]], data)


def relfile(name):
    folder, file = posixpath.split(name)
    return posixpath.join(folder, "_rels", file + ".rels")


def resolve(name, rel):
    return posixpath.normpath(posixpath.join(posixpath.dirname(name), rel.get("Target"))).lstrip("/")


def read_package(src):
    with ZipFile(src) as z:
        if sum(info.file_size for info in z.infolist()) > 512 * 1024 * 1024 or len(z.infolist()) > 20000:
            raise ValueError("PPTX package too large")
        parts = {n: z.read(n) for n in z.namelist()}
    if any(name.lower().endswith("vbaproject.bin") for name in parts):
        raise ValueError("Macro-enabled files are not supported")
    main = "ppt/presentation.xml"
    if main not in parts:
        raise ValueError("ppt/presentation.xml is missing")
    pres = xml(parts[main])
    if pres.tag == "{http://purl.oclc.org/ooxml/presentationml/main}presentation":
        normalize_strict(parts)
        pres = xml(parts[main])
    refs = {
        r.get("Id"): resolve(main, r) for r in xml(parts[relfile(main)]) if r.get("Type") == OFFICE + "slide"
    }
    names = [refs[node.get(q("r:id"))] for node in pres.find(q("sldIdLst"))]
    size = pres.find(q("sldSz"))
    if size is None:
        size = ET.Element(q("sldSz"), cx="9144000", cy="6858000")
        slides = pres.find(q("sldIdLst"))
        if slides is None:
            raise ValueError("Presentation has no slides")
        slides.addnext(size)
        parts[main] = dump(pres)
    w, h = int(size.get("cx")), int(size.get("cy"))
    if not names or not 0 < w <= 51206400 or not 0 < h <= 51206400:
        raise ValueError("Invalid slides or dimensions")
    return parts, names, w, h


def shape_nodes(root):
    tree = root.find(q("cSld") + "/" + q("spTree"))
    return [
        el
        for el in tree
        if el.tag not in (q("nvGrpSpPr"), q("grpSpPr"), q("extLst"))
        and el.find(".//" + q("cNvPr")) is not None
    ]


def spid(el):
    nv = el.find(".//" + q("cNvPr"))
    if nv is None or not nv.get("id", "").isascii() or not nv.get("id", "").isdigit():
        raise ValueError("Invalid PowerPoint shape ID")
    return nv.get("id")


def character_ranges(p, targets):
    """Return inclusive UTF-16 ranges, as used by Office's charRg."""
    if any(child.tag not in (q("a:r"), q("a:pPr"), q("a:endParaRPr")) for child in p):
        return []
    text = "".join(t.text or "" for t in p.findall("a:r/a:t", NS))
    if not text or len(text) > 8192:
        return []
    offsets = [0]
    for c in text:
        offsets.append(offsets[-1] + (2 if ord(c) > 0xFFFF else 1))
    spans, modes = set(), set()
    for target in targets:
        effect = next(target.iterancestors(q("cTn")), None)
        it = effect.find(q("iterate")) if effect is not None else None
        span = target.find("p:txEl/p:charRg", NS)
        if it is not None and it.get("type") in ("lt", "wd") and span is None:
            modes.add(it.get("type"))
        elif span is not None and it is None:
            start, end = span.get("st", ""), span.get("end", "")
            if not start.isdigit() or not end.isdigit():
                return []
            a, b = int(start), int(end)
            if a > b or a not in offsets or b + 1 not in offsets:
                return []
            spans.add((a, b))
        else:
            return []
    if len(modes) > 1 or (modes and spans):
        return []
    if modes:
        # Preserve combining marks, variation selectors and emoji clusters.
        pattern = r"\X" if "lt" in modes else r"\S+"
        spans = {
            (offsets[m.start()], offsets[m.end()] - 1)
            for m in regex.finditer(pattern, text)
            if not m[0].isspace()
        }
    ordered = sorted(spans)
    if len(ordered) > 128 or any(a[1] >= b[0] for a, b in pairwise(ordered)):
        return []
    return ordered


def text_layers(root):
    """Plan isolated text pages once per shape, in the original paint order."""
    result = {}
    for shape in shape_nodes(root):
        key = spid(shape)
        paras = shape.findall("p:txBody/a:p", NS)
        targets = root.findall(f".//p:cBhvr/p:tgtEl/p:spTgt[@spid='{key}']", NS)
        if not targets or not paras or len(paras) > 128:
            continue
        if len(paras) == 1:
            if spans := character_ranges(paras[0], targets):
                result[key] = spans
            continue
        selected = set()
        for target in targets:
            span = target.find("p:txEl/p:pRg", NS)
            if span is None or span.get("st") != span.get("end") or not span.get("st", "").isdigit():
                break
            index = int(span.get("st"))
            if index >= len(paras):
                break
            selected.add(index)
        else:
            result[key] = sorted(selected)
    return result


def hide_run(r):
    style = r.find(q("a:rPr"))
    if style is None:
        style = ET.Element(q("a:rPr"))
        r.insert(0, style)
    for node in list(style):
        if node.tag in {
            q("a:" + k)
            for k in ("noFill", "solidFill", "gradFill", "pattFill", "blipFill", "ln", "effectLst")
        }:
            style.remove(node)
    fill = ET.Element(q("a:solidFill"))
    style.insert(0, fill)
    add(add(fill, "a:srgbClr", val="000000"), "a:alpha", val=0)


def slice_text(shape, selected, visible):
    # Split at range boundaries, keeping all advances and run formatting.
    # Even when a word crosses a bold/italic boundary it gets one layer.
    p = shape.find("p:txBody/a:p", NS)
    spans = [visible] if visible is not None else selected
    boundaries = {n for a, b in spans for n in (a, b + 1)}
    offset = 0
    for run in p.findall(q("a:r")):
        t = run.find(q("a:t"))
        if t is None or not t.text:
            continue
        raw = t.text.encode("utf-16-le")
        end = offset + len(raw) // 2
        breaks = [offset, *sorted(n for n in boundaries if offset < n < end), end]
        for a, b in pairwise(breaks):
            piece = deepcopy(run)
            piece.find(q("a:t")).text = raw[(a - offset) * 2 : (b - offset) * 2].decode("utf-16-le")
            if any(lo <= a <= hi for lo, hi in spans) == (visible is None):
                hide_run(piece)
            run.addprevious(piece)
        p.remove(run)
        offset = end
    if visible is not None:
        # Bullet stays with the background and should not be duplicated.
        hide_bullet(p)


def hide_bullet(p):
    p_pr = p.find(q("a:pPr"))
    if p_pr is None:
        p_pr = ET.Element(q("a:pPr"))
        p.insert(0, p_pr)
    for child in list(p_pr):
        if child.tag in (q("a:buClr"), q("a:buClrTx")):
            p_pr.remove(child)
    color = ET.Element(q("a:buClr"))
    pos = sum(c.tag in (q("a:lnSpc"), q("a:spcBef"), q("a:spcAft")) for c in p_pr)
    p_pr.insert(pos, color)
    add(add(color, "a:srgbClr", val="000000"), "a:alpha", val=0)


def text_copy(source, selected, visible=None):
    shape = deepcopy(source)
    if visible is not None:
        props = shape.find(q("spPr"))
        for node in list(props):
            if node.tag not in (q("a:xfrm"), q("a:prstGeom"), q("a:custGeom")):
                props.remove(node)
        add(props, "a:noFill")
        add(add(props, "a:ln"), "a:noFill")
        add(props, "a:effectLst")
    if isinstance(selected[0], tuple):
        slice_text(shape, selected, visible)
        return shape
    for index, p in enumerate(shape.findall("p:txBody/a:p", NS)):
        if (visible is None and index not in selected) or index == visible:
            continue
        # Keep runs, typefaces and metrics, including line wrapping.
        # Transparent text and bullet colors leave a hole at the same y.
        for r in p.findall("a:r", NS) + p.findall("a:fld", NS):
            hide_run(r)
        hide_bullet(p)
    return shape


def write_package(dest, parts):
    with ZipFile(dest, "w", compression=ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)


def clean_rels(data):
    rels = xml(data)
    for rel in list(rels):
        if (
            rel.get("TargetMode") == "External"
            or ":" in rel.get("Target", "")
            or rel.get("Type", "").split("/")[-1]
            in ("oleObject", "control", "video", "audio", "media", "package")
        ):
            rels.remove(rel)
    return dump(rels)


def isolated_shapes(root):
    split = text_layers(root)
    for shape in shape_nodes(root):
        selected = split.get(spid(shape))
        if not selected:
            yield shape
            continue
        yield text_copy(shape, selected)
        for part in selected:
            yield text_copy(shape, selected, part)


def spell_numbers(root):
    """Automatic numbers as LibreOffice shows them: from the typeface of the text, and
    beginning anew at every paragraph that tells where its list began."""
    from .counters import FAMILY, SCHEMES
    from .overlay_merge import counted

    for body in root.iter(q("txBody"), q("a:txBody")):
        paragraphs = body.findall(q("a:p"))
        for p, n in zip(paragraphs, counted(paragraphs)):
            auto, font = p.find("a:pPr/a:buAutoNum", NS), p.find("a:pPr/a:buFont", NS)
            if auto is None:
                continue
            first, last = SCHEMES.get(auto.get("type"), (0, 0))
            if n <= last and font is not None and font.get("typeface", "").startswith(FAMILY):
                font.addnext(ET.Element(q("a:buChar"), char=chr(first + n - 1)))
                auto.getparent().remove(auto)
            elif auto.get("startAt"):
                auto.set("startAt", str(n))


def render_copy(parts, names, dest, flat=()):
    # Preserve slide order for master fields such as slide numbers. Append
    # isolated objects with the source slide's layout, theme and resources.
    copy = {k: clean_rels(v) if k.endswith(".rels") else v for k, v in parts.items()}
    main = "ppt/presentation.xml"
    pres, rels = xml(copy[main]), xml(copy[relfile(main)])
    types = xml(copy["[Content_Types].xml"])
    ids = pres.find(q("sldIdLst"))
    wanted = set(names)
    included = {
        rel.get("Id") for rel in rels if rel.get("Type") == OFFICE + "slide" and resolve(main, rel) in wanted
    }
    for el in list(ids):
        if el.get(q("r:id")) not in included:
            ids.remove(el)
    first = max(int(el.get("id")) for el in ids) + 1
    index = len(names)
    for name in names:
        root = xml(copy[name])
        root.set("show", "1")
        spell_numbers(root)
        for el in list(root):
            if el.tag in (q("timing"), q("transition"), q("mc:AlternateContent")):
                root.remove(el)
        if name in flat:
            copy[name] = dump(root)
            continue
        source = xml(parts[name])
        spell_numbers(source)
        isolated = isolated_shapes(source)
        slide = root.find(q("cSld"))
        tree = slide.find(q("spTree"))
        shapes = shape_nodes(root)
        for el in shapes:
            tree.remove(el)
        copy[name] = dump(root)
        root.set("showMasterSp", "0")
        bg = slide.find(q("bg"))
        if bg is not None:
            slide.remove(bg)
        bg = ET.Element(q("bg"))
        slide.insert(0, bg)
        add(add(add(bg, "bgPr"), "a:solidFill"), "a:srgbClr", val=SENTINEL)
        for shape in isolated:
            index += 1
            if index > 4096:
                raise ValueError("Too many layers for a single import")
            key = f"saikuLayer{index}"
            path = f"ppt/slides/{key}.xml"
            if path in copy or any(r.get("Id") == key for r in rels):
                raise ValueError("Layer name collision")
            tree.append(shape)
            copy[path] = dump(root)
            tree.remove(shape)
            if relfile(name) in copy:
                copy[relfile(path)] = copy[relfile(name)]
            add(ids, "sldId", id=first + index, **{"r:id": key})
            ET.SubElement(rels, REL, Id=key, Type=OFFICE + "slide", Target=path[4:])
            ET.SubElement(
                types,
                OVERRIDE,
                PartName="/" + path,
                ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml",
            )
    copy[main], copy[relfile(main)], copy["[Content_Types].xml"] = dump(pres), dump(rels), dump(types)
    write_package(dest, copy)
    return index


def transparent(page):
    # Don't key pixels by color: suppress the leading background paint
    # operators, including the solid page painted by Impress itself. Preserve
    # later white, translucent or sentinel-colored artwork and clip paths.
    stream = page.get_contents()
    ops = stream.operations
    marker = False
    for i, (args, op) in enumerate(ops):
        if op == b"rg":
            marker = bytes(round(float(c) * 255) for c in args).hex().upper() == SENTINEL
        elif op in (b"f", b"f*", b"F"):
            ops[i] = ([], b"n")
            if marker:
                stream.operations = ops
                page.replace_contents(stream)
                return
        elif op in (b"BT", b"Do", b"sh"):
            break
    raise ValueError("LibreOffice did not isolate the layer background")


def _render(parts, names, dest, flat):
    soffice = os.environ.get("SOFFICE") or shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice and Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").is_file():
        soffice = "/Applications/LibreOffice.app/Contents/MacOS/soffice"
    if not soffice:
        raise ValueError("Install LibreOffice or set SOFFICE")
    with TemporaryDirectory() as temp:
        folder = Path(temp).resolve()
        source = folder / "layers.pptx"
        count = render_copy(parts, names, source, flat)
        env = os.environ.copy()
        # Some headless builds ship without a functioning fontconfig search
        # path on macOS. Use the system font configuration only in this child.
        if sys.platform == "darwin" and "FONTCONFIG_FILE" not in env:
            for config in ("/opt/homebrew/etc/fonts/fonts.conf", "/usr/local/etc/fonts/fonts.conf"):
                if Path(config).is_file():
                    env["FONTCONFIG_FILE"] = config
                    break
        subprocess.run(
            [
                soffice,
                "-env:UserInstallation=" + (folder / "profile").as_uri(),
                "--headless",
                "--norestore",
                "--convert-to",
                (
                    'pdf:impress_pdf_Export:{"UseLosslessCompression":{"type":"boolean","value":"true"},'
                    '"ReduceImageResolution":{"type":"boolean","value":"false"}}'
                ),
                "--outdir",
                str(folder),
                str(source),
            ],
            env=env,
            check=True,
            timeout=240,
            stdout=subprocess.PIPE,
        )
        reader = PdfReader(folder / "layers.pdf")
        if len(reader.pages) != count:
            raise ValueError(f"Expected {count} layers but got {len(reader.pages)}")
        out = PdfWriter()
        for i, src in enumerate(reader.pages):
            p = out.add_page(src, excluded_keys=["/Annots", "/AA", "/Trans", "/Dur"])
            if i >= len(names):
                transparent(p)
        out.write(dest)


def render(parts, names, dest, *, flat=(), strict=False, approximate_pages=None):
    """Keep good layers and slide order when one import filter fails.

    Retry smaller groups, then a complete page. A final local renderer
    recovers common text, pictures and shapes if Impress cannot load it.
    """
    from .rescue import approximate

    flat = set(flat)
    if approximate_pages is None:
        approximate_pages = set()
    available = (
        os.environ.get("SOFFICE")
        or shutil.which("soffice")
        or shutil.which("libreoffice")
        or Path("/Applications/LibreOffice.app/Contents/MacOS/soffice").is_file()
    )
    if not available or (isinstance(available, str) and not shutil.which(available)):
        if strict:
            raise ValueError("Install LibreOffice or set SOFFICE for strict import")
        approximate(parts, names, dest, flat)
        approximate_pages.update(names)
        return flat
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        batches = []

        def run(group):
            path = folder / f"{len(batches)}.pdf"
            try:
                _render(parts, group, path, flat)
            except (
                ValueError,
                RuntimeError,
                OSError,
                subprocess.SubprocessError,
                KeyError,
                IndexError,
                TypeError,
                AttributeError,
                OverflowError,
                PdfReadError,
                ET.XMLSyntaxError,
            ) as exc:
                if len(group) > 1:
                    middle = len(group) // 2
                    run(group[:middle])
                    run(group[middle:])
                    return
                if strict:
                    raise ValueError(f"Layer rendering failed for {group[0]}: {exc}") from exc
                try:
                    approximate(parts, group, path, flat)
                except (ValueError, TypeError, AttributeError, KeyError, RuntimeError, IndexError):
                    if group[0] in flat:
                        raise
                    flat.add(group[0])
                    run(group)
                    return
                approximate_pages.update(group)
            batches.append((path, len(group)))

        run(names)
        if len(batches) == 1:
            shutil.copyfile(batches[0][0], dest)
        else:
            out = PdfWriter()
            docs = [(PdfReader(path), count) for path, count in batches]
            for background in (True, False):
                for doc, count in docs:
                    for i, p in enumerate(doc.pages):
                        if (i < count) == background:
                            out.add_page(p)
            out.write(dest)
    return flat
