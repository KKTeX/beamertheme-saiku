"""Preserve typeset glyphs and paths as SVG with an independent PNG preview."""

import shutil
import subprocess
from contextlib import ExitStack
from copy import deepcopy

import pymupdf
from lxml import etree as ET
from pypdf import PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject

SVG = "{http://www.w3.org/2000/svg}"
LABEL = "{http://www.inkscape.org/namespaces/inkscape}label"
HREF = "{http://www.w3.org/1999/xlink}href"


def mark_objects(reader, dest):
    # MuPDF maps optional-content groups to SVG groups. Substitute only the
    # opening tag in a temporary PDF so clipping/text and graphics state are
    # shared across object boundaries exactly as in the original stream.
    writer = PdfWriter()
    group = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/OCG"),
                NameObject("/Name"): TextStringObject("saiku-object"),
            }
        )
    )
    writer.root_object[NameObject("/OCProperties")] = DictionaryObject(
        {
            NameObject("/OCGs"): ArrayObject([group]),
            NameObject("/D"): DictionaryObject({NameObject("/Order"): ArrayObject([group])}),
        }
    )
    for src in reader.pages:
        page = writer.add_page(src, excluded_keys=["/Annots"])
        stream = page.get_contents()
        if stream is None:
            continue
        ops = stream.operations
        math = {}
        for i, (args, op) in enumerate(ops):
            if op == b"BDC" and str(args[0]).startswith(("/SAIKU1:obj", "/SAIKU1:code:")):
                ops[i] = ([NameObject("/OC"), NameObject("/SAIKUObject")], b"BDC")
            elif op == b"BDC" and str(args[0]) == "/SAIKUMath":
                key = NameObject("/SAIKUEquation" + str(len(math)))
                label = TextStringObject("saiku-equation-" + str(len(math)))
                item = writer._add_object(
                    DictionaryObject({NameObject("/Type"): NameObject("/OCG"), NameObject("/Name"): label})
                )
                writer.root_object["/OCProperties"]["/OCGs"].append(item)
                writer.root_object["/OCProperties"]["/D"]["/Order"].append(item)
                math[key] = item
                ops[i] = ([NameObject("/OC"), key], b"BDC")
        stream.operations = ops
        page.replace_contents(stream)
        props = page["/Resources"].setdefault(NameObject("/Properties"), DictionaryObject())
        props.get_object()[NameObject("/SAIKUObject")] = group
        props.get_object().update(math)
    writer.write(dest)


def split(svg, page):
    """Use the PDF.js bounds only if both renderers agree on paint order."""
    root = ET.parse(svg, ET.XMLParser(resolve_entities=False, no_network=True)).getroot()
    defs = {el.get("id"): el for el in root.findall(SVG + "defs/*")}
    parts = []
    for el in root:
        if el.tag == SVG + "defs":
            continue
        if el.get(LABEL) == "saiku-object":
            parts.append((True, list(el)))
        elif parts and not parts[-1][0]:
            parts[-1][1].append(el)
        else:
            parts.append((False, [el]))
    if [p[0] for p in parts] != [l["animated"] for l in page["layers"]]:
        raise ValueError("SVG と PDF.js のレイヤー順が一致しません")
    scale = float(root.get("width")) / page["w"]
    result = []
    for (_, children), layer in zip(parts, page["layers"]):
        x, y, w, h = (layer[k] * scale for k in ("x", "y", "w", "h"))
        out = ET.Element(
            SVG + "svg", nsmap={None: SVG[1:-1]}, width=str(w), height=str(h), viewBox=f"{x} {y} {w} {h}"
        )
        # Inline glyph paths. Do not leak glyphs from other layers, or rely
        # on an Office installation resolving font files / SVG <use>.
        for item in children:
            out.append(deepcopy(item))
        text = []
        for use in out.findall(".//" + SVG + "use"):
            glyph = defs.get(use.get(HREF, "")[1:])
            if glyph is None or glyph.tag != SVG + "path":
                raise ValueError("SVG の参照を解決できません")
            text.append(use.get("data-text", ""))
            use.tag = SVG + "path"
            del use.attrib[HREF]
            use.set("d", glyph.get("d", ""))
        if any(
            e.tag not in {SVG + "svg", SVG + "path", SVG + "g", SVG + "image"}
            or any("url(" in v for v in e.attrib.values())
            or (HREF in e.attrib and not e.get(HREF).startswith("data:image/"))
            for e in out.iter()
        ):
            result.append(None)
        else:
            result.append((ET.tostring(out), "".join(text)))
    return result


def vectors(reader, pages, folder):
    try:
        marked = folder / "marked.pdf"
        mark_objects(reader, marked)
    except (ValueError, KeyError, TypeError, IndexError, PdfReadError, RecursionError) as err:
        pages[0]["warnings"].append(f"SVG 作成失敗、PNG を使用 ({err})")
        return [None] * len(pages)
    if shutil.which("mutool"):
        # Keep the pages completed before an error. Retry the others separately.
        try:
            subprocess.run(
                ["mutool", "draw", "-q", "-F", "svg", "-o", str(folder / "s%d.svg"), str(marked)], check=False
            )
        except OSError:
            pass
    results = []
    with ExitStack() as stack:
        doc = None
        for n, page in enumerate(pages, 1):
            file = folder / f"s{n}.svg"
            try:
                if file.is_file():
                    try:
                        results.append(split(file, page))
                        continue
                    except (ValueError, OSError, ET.XMLSyntaxError):
                        pass
                if doc is None:
                    doc = stack.enter_context(pymupdf.open(marked))
                file.write_text(doc[n - 1].get_svg_image(text_as_path=True), encoding="utf8")
                results.append(split(file, page))
            except (ValueError, OSError, ET.XMLSyntaxError, IndexError, RuntimeError, ArithmeticError) as err:
                page["warnings"].append(f"PNG を使用 ({err})")
                results.append(None)
    return results
