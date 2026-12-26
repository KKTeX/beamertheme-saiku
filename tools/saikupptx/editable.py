"""Convert isolated TeX boxes to editable DrawingML and Office Math when requested."""

import re
import unicodedata
from copy import deepcopy
from pathlib import Path

from lxml import etree as ET

from . import omml
from .common import NS, add, q, xml
from .fonts import plain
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
% Speaker notes never reach the slide pages. Write them to a private file.
\iow_new:N \g__saiku_note_iow
\tl_new:N \l__saiku_note_tl
\cs_new_protected:Npn \__saiku_note_write:n #1
  {
    \tl_if_blank:VF \l__saiku_note_tl
      {
        \exp_args:NNV \str_set_convert:Nnnn \l__saiku_edit_str \l__saiku_note_tl {} {utf8/hex}
        \iow_now:Nx \g__saiku_note_iow { \int_eval:n {#1} ~ \l__saiku_edit_str }
      }
  }
\cs_new_protected:Npn \__saiku_note_init:
  {
    \cs_if_exist:cT { beamer@outsideframenote }
      {
        \iow_open:Nn \g__saiku_note_iow {saiku-notes.txt}
        \AddToHook{shipout/before}
          {
            \group_begin:
            \tl_clear:N \l__saiku_note_tl
            \cs_if_exist:cT { beamer@notes }
              { \tl_set_eq:Nc \l__saiku_note_tl { beamer@notes } }
            \cs_if_exist:cT { beamer@noteitems }
              { \tl_put_right:Nv \l__saiku_note_tl { beamer@noteitems } }
            \__saiku_note_write:n { \ReadonlyShipoutCounter + 1 }
            \group_end:
          }
        \cs_new_eq:Nc \__saiku_note_outside: { beamer@outsideframenote }
        \exp_args:Nc \DeclareDocumentCommand { beamer@outsideframenote } { d<> O{} +m }
          {
            % beamer comes here itself to typeset the notes inside a frame.
            \str_if_in:nnF {##3} { beamer@atbeginnote }
              {
                \group_begin:
                \tl_set:Nn \l__saiku_note_tl {##3}
                \__saiku_note_write:n { \ReadonlyShipoutCounter }
                \group_end:
              }
            \IfNoValueTF {##1}
              { \__saiku_note_outside: [##2] {##3} }
              { \__saiku_note_outside: <##1> [##2] {##3} }
          }
      }
  }
\AddToHook{begindocument/end}{\__saiku_note_init:}
% One drawing is one group in PowerPoint.
\cs_new_protected:Npn \__saiku_figure_init:
  {
    \cs_if_exist:cT { pgfsys@typesetpicturebox }
      {
        \cs_new_eq:Nc \__saiku_figure:n { pgfsys@typesetpicturebox }
        \cs_gset:cpn { pgfsys@typesetpicturebox } ##1
          {
            \hbox_set:Nn ##1
              {
                \pdfextension literal~page~{ /SAIKUFigure~BMC }
                \box_use_drop:N ##1
                \pdfextension literal~page~{ EMC }
              }
            \__saiku_figure:n {##1}
          }
      }
  }
\AddToHook{begindocument/end}{\__saiku_figure_init:}
\AddToHook{shipout/before}[saiku/tables]{\directlua{saiku_pptx_tables(\number\ShipoutBox)}}
% Every letter carries the number and the level of its list item as an attribute.
\newattribute\l__saiku_item_attr
\int_new:N \g__saiku_item_int
\int_new:N \l__saiku_item_level_int
\bool_new:N \l__saiku_item_bool
\cs_new_protected:Npn \__saiku_label:n #1
  {
    \directlua { saiku_pptx_label(\number\l__saiku_item_attr) }
    \__saiku_label_old:n {#1}
    \pdfextension literal~page~{ EMC }
  }
\cs_new_protected:Npn \__saiku_item_level:
  {
    % A quotation is a list as well, but one without labels.
    \bool_set:Nn \l__saiku_item_bool
      { ! \tl_if_empty_p:c { @itemlabel } || ! \cs_if_eq_p:cc { makelabel } { @mklab } }
    \bool_if:NT \l__saiku_item_bool { \int_incr:N \l__saiku_item_level_int }
  }
\cs_new_protected:Npn \__saiku_item_init:
  {
    \cs_new_eq:Nc \__saiku_list:nn { list }
    \cs_gset_protected:cpn { list } ##1##2 { \__saiku_list:nn {##1} { ##2 \__saiku_item_level: } }
    \cs_new_eq:Nc \__saiku_trivlist: { trivlist }
    \cs_gset_protected:cpn { trivlist } { \bool_set_false:N \l__saiku_item_bool \__saiku_trivlist: }
    \cs_new_eq:Nc \__saiku_item:w { @item }
    \cs_gset:cpn { @item } [##1]
      {
        \bool_if:NT \l__saiku_item_bool
          {
            \int_gincr:N \g__saiku_item_int
            \setattribute \l__saiku_item_attr { \int_eval:n { 16 * \g__saiku_item_int + \int_min:nn { 15 } { \l__saiku_item_level_int } } }
            \cs_if_eq:cNF { makelabel } \__saiku_label:n
              {
                \cs_set_eq:Nc \__saiku_label_old:n { makelabel }
                \cs_set_eq:cN { makelabel } \__saiku_label:n
              }
          }
        \__saiku_item:w [ {##1} ]
      }
    \AddToHook { env/minipage/begin } { \int_zero:N \l__saiku_item_level_int }
    \cs_new_eq:Nc \__saiku_break: { @centercr }
    \cs_gset_protected:cpn { @centercr }
      { \mode_if_horizontal:T { \unskip \directlua { saiku_pptx_break() } } \__saiku_break: }
  }
\AddToHook{begindocument/end}{\__saiku_item_init:}
\AddToHook{shipout/before}[saiku/lines]{\directlua{saiku_pptx_lines(\number\ShipoutBox)}}
\ExplSyntaxOff
\AtBeginDocument{\directlua{dofile(kpse.find_file("saiku-export-math.lua","tex")) dofile(kpse.find_file("saiku-export-table.lua","tex")) dofile(kpse.find_file("saiku-export-chart.lua","tex")) dofile(kpse.find_file("saiku-export-list.lua","tex"))}}
\AddToHook{begindocument/end}{\makeatletter\input{saiku-export-chart.tex}\makeatother}
"""


def prepare(folder):
    (folder / "saiku-pptx-edit.tex").write_text(HOOK, encoding="ascii")
    for name in ("math.lua", "table.lua", "chart.lua", "chart.tex", "list.lua"):
        kind, _, form = name.partition(".")
        (folder / f"saiku-export-{name}").write_bytes(Path(__file__).with_name(f"saiku-{kind}-capture.{form}").read_bytes())
    return ["-jobname=%A", r"-usepretex=\input{saiku-pptx-edit.tex}"]


def capture(pdf, page):
    # Marked-content depth matters: there are many nested metadata tags.
    stack, boxes = [], []
    page["math"] = []
    page["mathSizes"] = []
    page["mathStyles"] = []
    page["mathShares"] = []  # how much of the height is above the baseline
    stream = pdf.get_contents()
    if stream is None:
        return
    for args, op in stream.operations:
        if op in (b"BDC", b"BMC"):
            box = None
            if op == b"BDC" and str(args[0]) == "/SAIKUMath":
                raw = args[1]["/Text"].original_bytes.decode("utf8")
                page["math"].append(letters(raw))
                page["mathSizes"].append(float(args[1].get("/Pts", 0)))
                page["mathStyles"].append(("/Display" in args[1], "/Sans" in args[1]))
                page["mathShares"].append(float(args[1].get("/Above", -1)))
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


def letters(raw):
    """Mathematical alphabets as LaTeX commands. Italic is the default in Office."""
    result = []
    for char in raw:
        kind, letter = plain(char)
        if not kind and unicodedata.normalize("NFKC", char).isalpha() and 0x2100 <= ord(char) < 0x2140:
            letter = unicodedata.normalize("NFKC", char)
            name = unicodedata.name(char)
            kind = next((k for key, k in (("DOUBLE", "Double"), ("SCRIPT", "Script"), ("BLACK", "Fraktur")) if key in name), "")
            if not kind or letter == "l":
                kind, letter = "", char
        command = next(
            (
                command
                for word, command in (
                    ("Double", "mathbb"), ("Script", "mathcal"), ("Fraktur", "mathfrak"), ("Bold Italic", "bm"),
                    ("Bold", "mathbf"), ("Monospace", "mathtt"),
                )
                if word in kind
            ),
            "",
        )  # fmt: skip
        result.append(f"\\{command}{{{letter}}}" if command else letter)
    text = "".join(result).replace("−", "-")
    # Signs that TeX's own fonts put together from pieces
    text = re.sub(r"\\not *([^\\\s{}])", lambda k: unicodedata.normalize("NFC", k[1] + "\u0338"), text)
    text = re.sub(r"\\mapstochar *→", "↦", text)
    text = re.sub(r"\\begin\{matrix\}/\\\\(.)\\end\{matrix\}", lambda k: unicodedata.normalize("NFC", k[1] + "\u0338"), text)
    for pieces, sign in (("-→", "⟶"), ("←-", "⟵"), ("=⇒", "⟹"), ("⇐=", "⟸")):
        text = text.replace(pieces, sign)
    text = text.replace("⋅⋅⋅", "⋯").replace("...", "…").replace("∫∫∫", "∭").replace("∫∫", "∬")
    return re.sub(r"\\mathrm\{[^{}]*\}(?:\\mathrm\{[^{}]*\})+", lambda k: r"\mathrm{" + "".join(re.findall(r"\{(.*?)\}", k[0])) + "}", text)


def equation(body, display=True, sans=False):
    try:
        return omml.build(body, display, sans)
    except omml.Unsupported:
        return library(omml.uncolored(body))


def library(body):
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
