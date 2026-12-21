"""Convert isolated TeX boxes to editable DrawingML and Office Math when requested."""

import re
import unicodedata
from copy import deepcopy
from pathlib import Path

from lxml import etree as ET

from .common import NS, add, q, xml
from .vector import SVG

# Only the temporary PDF of an opt-in export gets these marks. Capture the
# exact box at shipout rather than trying to parse or expand a TeX document.
HOOK = r"""
\ExplSyntaxOn
\str_new:N \l__saiku_edit_str
\str_new:N \l__saiku_term_str
\cs_new_protected:Npn \__saiku_edit_init:
  {
    \cs_if_exist:NT \__saiku_fx_box:n
      {
        \cs_new_eq:NN \__saiku_edit_box:n \__saiku_fx_box:n
        \cs_if_exist:NT \__saiku_math_output:nn
          {
            \cs_new_eq:NN \__saiku_edit_term:nn \__saiku_math_output:nn
            \cs_set_protected:Npn \__saiku_math_output:nn ##1##2
              {
                \str_set_convert:Nnnn \l__saiku_term_str {$##2$} {} {utf8/hex}
                \__saiku_edit_term:nn {##1}{##2}
                \str_clear:N \l__saiku_term_str
              }
            \cs_new_eq:NN \__saiku_edit_begin: \__saiku_fx_begin:
            \cs_set_protected:Npn \__saiku_fx_begin:
              {
                \__saiku_edit_begin:
                \str_if_empty:NF \l__saiku_term_str
                  { \pdfextension literal~page~{ /SAIKUEdit~<<~/Text~<\str_use:N\l__saiku_term_str>~>>~DP } }
              }
          }
        \cs_set_protected:Npn \__saiku_fx_box:n ##1
          {
            \__saiku_edit_box:n
              {
                \str_set_convert:Nnnn \l__saiku_edit_str {##1} {} {utf8/hex}
                \pdfextension literal~page~{ /SAIKUEdit~<<~/Text~<\str_use:N\l__saiku_edit_str>~>>~DP }
                ##1
              }
          }
      }
  }
\AddToHook{begindocument/end}{\__saiku_edit_init:}
\ExplSyntaxOff
\AtBeginDocument{\directlua{dofile(kpse.find_file("saiku-export-math.lua","tex"))}}
"""


def prepare(folder):
    (folder / "saiku-pptx-edit.tex").write_text(HOOK, encoding="ascii")
    (folder / "saiku-export-math.lua").write_bytes(Path(__file__).with_name("saiku-math-capture.lua").read_bytes())
    return ["-jobname=%A", r"-usepretex=\input{saiku-pptx-edit.tex}"]


def capture(pdf, page):
    # Marked-content depth matters: there are many nested metadata tags.
    stack, boxes = [], []
    page["math"] = []
    page["mathSizes"] = []
    stream = pdf.get_contents()
    if stream is None:
        return
    for args, op in stream.operations:
        if op in (b"BDC", b"BMC"):
            box = None
            if op == b"BDC" and str(args[0]) == "/SAIKUMath":
                raw = args[1]["/Text"].original_bytes.decode("utf8")
                page["math"].append(unicodedata.normalize("NFKC", raw).replace("−", "-"))
                page["mathSizes"].append(float(args[1].get("/Pts", 0)))
                if stack and stack[-1] is not None:
                    stack[-1]["pts"] = page["mathSizes"][-1]
            if str(args[0]).startswith(("/SAIKU1:obj", "/SAIKU1:code:")):
                box = {"fonts": set()}
                boxes.append(box)
            stack.append(box)
        elif op == b"EMC" and stack:
            stack.pop()
        elif stack and stack[-1] is not None:
            box = stack[-1]
            if op == b"DP" and str(args[0]) == "/SAIKUEdit":
                box["body"] = args[1]["/Text"].original_bytes.decode("utf-8").strip()
            if op == b"Tf":
                font = pdf["/Resources"]["/Font"][args[0]]
                box["fonts"].add(str(font.get("/BaseFont", "")).split("+")[-1].lstrip("/"))
    layers = [l for l in page["layers"] if l["animated"]]
    if len(layers) != len(boxes):
        page["warnings"].append("入れ子の図形を画像のまま保持")
        return
    for layer, box in zip(layers, boxes):
        if box.get("body"):
            layer["editable"] = box


def equation(body):
    from latex2mathml.converter import convert as to_mathml
    from mathml2omml import convert as to_omml

    # Restrict conversion to simple inline math. Unknown TeX commands can
    # otherwise turn into literal names or disappear during conversion.
    # Row and cell separators are meaningful inside LaTeX matrices.
    outside = re.sub(r"\\begin\{([pbBvV]?matrix)\}.*?\\end\{\1\}", "", body, flags=re.DOTALL)
    if len(body) > 4096 or re.search(r"[$%#~]", body) or re.search(r"&|\\\\", outside):
        raise ValueError("unsupported TeX")
    mathml = to_mathml(body)
    if "\\" in mathml:
        raise ValueError("unknown command")
    raw = to_omml(mathml)
    tree = xml(('<root xmlns:m="' + NS["m"] + '">' + raw + "</root>").encode())
    if len(tree) != 1 or tree[0].tag != q("m:oMath") or not tree.findall(".//m:t", NS):
        raise ValueError("empty equation")
    for rad in tree.iter(q("m:rad")):
        if rad.find(q("m:deg")) is None:
            prop = ET.Element(q("m:radPr"))
            add(prop, "m:degHide", **{"m:val": 1})
            rad.insert(0, prop)
            rad.insert(1, ET.Element(q("m:deg")))
    return tree[0]


FAMILIES = {
    "HaranoAjiGothic": "Harano Aji Gothic",
    "HaranoAjiMincho": "Harano Aji Mincho",
    "SourceSans3": "Source Sans 3",
    "SourceSerif4": "Source Serif 4",
    "LMRoman10": "Latin Modern Roman",
    "LMSans10": "Latin Modern Sans",
}


def make_editable(pic, svg, box, scale, warnings):
    """Use optical centers of the original picture and its original ID."""
    body = box["body"]
    formula = re.fullmatch(r"\$\s*(?:\\m@th\s*)?([^$]+)\$|\\\((.+)\\\)", body)
    data, label = svg
    root = xml(data)
    if formula is None:
        clean = lambda t: re.sub(r"\s", "", unicodedata.normalize("NFKC", t))
        if (
            (not box.get("literal") and re.search(r"[\\{}$~^_#%&]", body))
            or clean(body) != clean(label)
            or len(box["fonts"]) != 1
            or any(p.get("data-text") is None for p in root)
        ):
            return
    paths = [p for p in root.iter(SVG + "path") if p.get("data-text")]
    colors = {p.get("fill", "#000000") for p in paths}
    if not paths or len(colors) != 1 or not re.fullmatch("#[0-9a-fA-F]{6}", next(iter(colors))):
        return
    matrices = [
        re.fullmatch(
            r"matrix\(([-+0-9.e]+),0,0,([-+0-9.e]+),[-+0-9.e]+,([-+0-9.e]+)\)", p.get("transform", "")
        )
        for p in paths
    ]
    if not all(matrices) or any(abs(float(m[1]) + float(m[2])) > 0.001 for m in matrices):
        return
    if not formula and len({(m[1], m[3]) for m in matrices}) > 1:
        return
    measured = max(float(m[1]) for m in matrices)
    if formula and box.get("pts") and 1.2 < box["pts"] / measured < 1.65:
        measured = box["pts"]
    size = round(100 * scale * measured)
    if not 100 <= size <= 400000:
        return
    if formula:
        try:
            math = equation(formula[1] or formula[2])
        except ImportError:
            raise ValueError("Install latex2mathml and mathml2omml for --editable") from None
        except Exception as err:  # noqa: BLE001 - library errors have no common base
            # The converters have distinct exception types for unsupported
            # notation. Keep TeX's vector image intact in all those cases.
            warnings.append(f"数式を SVG で保持 ({type(err).__name__})")
            return
        family, style = "Cambria Math", ""
    else:
        font, _, style = next(iter(box["fonts"])).partition("-")
        family = FAMILIES.get(font, font)
        if not family:
            return
    ns = {k: NS[k] for k in ("a14", "m", "mc")} if formula else None
    shape = ET.Element(q("sp"), nsmap=ns)
    nv = add(shape, "nvSpPr")
    identity = deepcopy(pic.find("p:nvPicPr/p:cNvPr", NS))
    identity.attrib.pop("descr", None)
    nv.append(identity)
    add(nv, "cNvSpPr", txBox=1)
    add(nv, "nvPr")
    props = add(shape, "spPr")
    props.append(deepcopy(pic.find("p:spPr/a:xfrm", NS)))
    add(add(props, "a:prstGeom", prst="rect"), "a:avLst")
    add(props, "a:noFill")
    add(add(props, "a:ln"), "a:noFill")
    text = add(shape, "txBody")
    add(add(text, "a:bodyPr", wrap="none", lIns=0, rIns=0, tIns=0, bIns=0, anchor="ctr"), "a:noAutofit")
    add(text, "a:lstStyle")
    para = add(text, "a:p")
    ppr = add(para, "a:pPr", algn="ctr")
    add(ppr, "a:buNone")
    fmt = add(
        ppr,
        "a:defRPr",
        sz=size,
        b=int("Bold" in style),
        i=int("Italic" in style),
        lang="ja-JP" if re.search(r"[\u3000-\u9fff]", body) else "en-US",
    )
    add(add(fmt, "a:solidFill"), "a:srgbClr", val=next(iter(colors))[1:].upper())
    for script in ("a:latin", "a:ea", "a:cs"):
        add(fmt, script, typeface=family)
    run_fmt = deepcopy(fmt)
    run_fmt.tag = q("a:rPr")
    parent = pic.getparent()
    if formula:
        for run in math.iter(q("m:r")):
            run.insert(1 if run.find(q("m:rPr")) is not None else 0, deepcopy(run_fmt))
        node = add(add(para, "a14:m"), "m:oMathPara")
        node.append(math)
        alt = ET.Element(q("mc:AlternateContent"), nsmap=ns)
        add(alt, "mc:Choice", Requires="a14").append(shape)
        parent.replace(pic, alt)
        add(alt, "mc:Fallback").append(pic)
        return "equations"
    run = add(para, "a:r")
    run.append(run_fmt)
    add(run, "a:t").text = body
    parent.replace(pic, shape)
    return "text"
