"""Translate Office Math and text into inert, editable LaTeX source."""

import re
import unicodedata
from copy import deepcopy

from lxml import etree as ET

from .common import NS, add, q
from .editable import equation
from .omml import FUNCTIONS, dress

ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "#": r"\#",
    "%": r"\%",
    "&": r"\&",
    "$": r"\$",
    "_": r"\_",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
    "\n": r"\newline{}",
    "\r": r"\saikuCR{}",
    "\t": r"\saikuTab{}",
}
INVERSE = {val: key for key, val in ESCAPES.items()}
TOKENS = re.compile("|".join(map(re.escape, INVERSE)))


def literal(text):
    # A PowerPoint run is always data, even when it looks like a TeX command.
    return "".join(ESCAPES.get(c, c) for c in text)


def unliteral(text):
    return TOKENS.sub(lambda m: INVERSE[m[0]], text)


OPERATORS = {
    "−": "-",
    "×": r"\times ",
    "±": r"\pm ",
    "∓": r"\mp ",
    "≤": r"\leq ",
    "≥": r"\geq ",
    "≠": r"\ne ",
    "≈": r"\approx ",
    "∞": r"\infty ",
    "÷": r"\div ",
    "⋅": r"\cdot ",
    "∫": r"\int ",
    "∬": r"\iint ",
    "∭": r"\iiint ",
    "∮": r"\oint ",
    "∑": r"\sum ",
    "∏": r"\prod ",
    "⋃": r"\bigcup ",
    "⋂": r"\bigcap ",
    "∈": r"\in ",
    "∉": r"\notin ",
    "∂": r"\partial ",
    "∇": r"\nabla ",
    "→": r"\to ",
    "⇒": r"\Rightarrow ",
    "↔": r"\leftrightarrow ",
    "∝": r"\propto ",
    "\u2061": "",
    "\u2062": "",
    "\u2063": "",
    "\u200b": "",
    "′": "'",
    "\xa0": r"\mkern4mu ",
    "\u205f": "",  # stands around a multiplication sign, where TeX has its own
    "\u2009": r"\,",
    "\u2005": r"\:",
    "\u2004": r"\;",
    "\u2002": r"\enspace ",
    "\u2003": r"\quad ",
}
for chars, names in [
    (
        "αβγδεζηθικλμνξπρστυφχψω",
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi pi rho sigma tau upsilon phi chi psi omega",
    ),
    ("ΓΔΘΛΞΠΣΥΦΨΩ", "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega"),
]:
    OPERATORS.update({c: "\\" + n + " " for c, n in zip(chars, names.split(), strict=True)})


def math_text(text):
    result = []
    for ch in text:
        if 0x1D400 <= ord(ch) <= 0x1D7FF:
            ch = unicodedata.normalize("NFKC", ch)
        if ch in OPERATORS:
            result.append(OPERATORS[ch])
        elif ch in ESCAPES or ord(ch) > 0x2FFF:
            result.append(r"\text{" + literal(ch) + "}")
        else:
            result.append(ch)
    return "".join(result)


BRACES = {r"\underbrac": "low", r"\overbrace": "upp"}


def split(run):
    return run.find("m:rPr/m:nor", NS) is None and "&" in "".join(t.text or "" for t in run.iterfind("m:t", NS))


def cells(line):
    """The parts of one line of an equation array, with a mark for each "&"."""
    for item in line:
        if item.tag != q("m:r") or not split(item):
            yield item
            continue
        for i, text in enumerate("".join(t.text or "" for t in item.iterfind("m:t", NS)).split("&")):
            if i:
                yield ET.Element("align")
            if text:
                part = deepcopy(item)
                for t in part.findall(q("m:t"))[1:]:
                    part.remove(t)
                part.find(q("m:t")).text = text
                yield part


def tex_math(element):
    """No names/attributes from the input are used as TeX control sequences."""

    def walk(node):
        if node is None or not isinstance(node.tag, str):
            return ""
        tag = ET.QName(node).localname
        if tag.endswith("Pr") or tag in ("argSz", "ctrlPr"):
            return ""

        def get(k):
            return walk(node.find(q("m:" + k)))

        def attr(k, default=""):
            field = node.find("m:" + tag + "Pr/m:" + k, NS)
            return field.get(q("m:val"), default) if field is not None else default

        def combine():
            return "".join(walk(el) for el in node)

        def group(s):
            return "{" + s + "}"

        if tag == "t":
            return math_text(node.text or "")
        if tag == "align":
            return "&"
        if tag == "r":
            text = "".join(t.text or "" for t in node.findall(q("m:t")))
            if node.find("m:rPr/m:nor", NS) is not None:
                return r"\text{" + literal(text) + "}"
            content = math_text(text)
            if node.find("m:rPr/m:sty[@m:val='b']", NS) is not None:
                return r"\mathbf" + group(content)
            if node.find("m:rPr/m:sty[@m:val='p']", NS) is not None and any(c.isalpha() and c.isascii() for c in text):
                if text in FUNCTIONS:
                    return "\\" + text + " "
                if "\xa0" in text:
                    return r"\text" + group(literal(text.replace("\xa0", " ")))
                return r"\mathrm" + group(content)
            return content
        if tag == "phant" and node.find("m:phantPr/m:show[@m:val='0']", NS) is not None:
            return ""  # only room, which TeX finds by itself
        if tag == "f":
            if attr("type") == "noBar":
                return r"\genfrac{}{}{0pt}{}" + group(get("num")) + group(get("den"))
            step = node.find("m:num/m:argPr/m:argSz", NS)
            step = step.get(q("m:val"), "0") if step is not None else "0"
            command = r"\tfrac" if step.startswith("-") else r"\frac" if step == "0" else r"\dfrac"
            return command + group(get("num")) + group(get("den"))
        if tag == "rad":
            index = get("deg")
            return r"\sqrt" + ("[{" + index + "}]" if index else "") + group(get("e"))
        if tag in ("sSup", "sSub", "sSubSup", "sPre", "nary"):
            base = get("e")
            if not base:
                base = "{}"
            if len(base) > 1 and not base.startswith("\\"):
                base = group(base)
            sub, sup = get("sub"), get("sup")
            if tag == "sSup" and sup and not sup.strip("'"):
                return base + sup
            suffix = ("_" + group(sub) if sub else "") + ("^" + group(sup) if sup else "")
            if tag == "nary":
                return math_text(attr("chr", "∫")) + suffix + group(get("e"))
            return "{}" + suffix + base if tag == "sPre" else base + suffix
        if tag == "d":
            left, right = attr("begChr", "("), attr("endChr", ")")
            inner = node.findall("m:e/*", NS)
            if (left, right) == ("(", ")") and len(inner) == 1 and inner[0].find("m:fPr/m:type[@m:val='noBar']", NS) is not None:
                return walk(inner[0]).replace(r"\genfrac{}{}{0pt}{}", r"\binom", 1)
            delimiters = {
                "(": "(",
                ")": ")",
                "[": "[",
                "]": "]",
                "{": r"\{",
                "}": r"\}",
                "|": "|",
                "‖": r"\Vert ",
                "⟨": r"\langle ",
                "⟩": r"\rangle ",
                "": ".",
            }
            mid = math_text(attr("sepChr", "|")).join(walk(e) for e in node.findall(q("m:e")))
            return r"\left" + delimiters.get(left, ".") + mid + r"\right" + delimiters.get(right, ".")
        if tag in ("acc", "bar", "groupChr"):
            symbol = attr("chr")
            cmd = {
                "̂": r"\hat",
                "⃗": r"\vec",
                "̇": r"\dot",
                "̈": r"\ddot",
                "̃": r"\tilde",
                "⏟": r"\underbrace",
                "⏞": r"\overbrace",
            }.get(symbol, r"\underline" if attr("pos") == "bot" else r"\overline")
            return cmd + group(get("e"))
        if tag in ("limLow", "limUpp"):
            base = get("e").strip()
            base = "\\" + base if base in FUNCTIONS else base if base.lstrip("\\") in FUNCTIONS or tag[3:].lower() in BRACES.get(base[:10], "") else group(base)
            return base + ("_" if tag == "limLow" else "^") + group(get("lim"))
        if tag == "eqArr" and any(split(r) for r in node.iterfind("m:e/m:r", NS)):
            # The "&" of an equation array mean the same in amsmath.
            return r"\begin{aligned}" + r" \\ ".join("".join(map(walk, cells(e))) for e in node.findall(q("m:e"))) + r"\end{aligned}"
        if tag in ("m", "eqArr"):
            rows = (
                [" & ".join(walk(e) for e in row.findall(q("m:e"))) for row in node.findall(q("m:mr"))]
                if tag == "m"
                else [walk(e) for e in node.findall(q("m:e"))]
            )
            sides = [
                {"left": "l", "right": "r"}.get(mc.find("m:mcPr/m:mcJc", NS).get(q("m:val")), "c") if mc.find("m:mcPr/m:mcJc", NS) is not None else "c"
                for mc in node.iterfind("m:mPr/m:mcs/m:mc", NS)
                for _ in range(int(mc.find("m:mcPr/m:count", NS).get(q("m:val"), "1")) if mc.find("m:mcPr/m:count", NS) is not None else 1)
            ]  # fmt: skip
            if set(sides) - {"c"}:
                return r"\begin{array}{%s}" % "".join(sides) + r" \\ ".join(rows) + r"\end{array}"
            return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"
        if tag == "func":
            name = get("fName")
            return ("\\" + name + " " if name in FUNCTIONS else name) + get("e")
        if tag not in (
            "oMath",
            "oMathPara",
            "box",
            "e",
            "sub",
            "sup",
            "deg",
            "num",
            "den",
            "lim",
            "fName",
            "mr",
        ):
            raise ValueError("unsupported Office Math structure")
        return combine()

    result = walk(element).strip()
    if not result or len(result) > 16000:
        raise ValueError("unusable equation")
    return result


def replace_math(old, value):
    # Keep font, size and color of the original equation. Never leave a stale
    # preview of the previous formula in the compatibility branch.
    try:
        new = equation(value)
    except Exception as err:
        raise ValueError(
            "Cannot convert edited equation to Office Math. Use export for arbitrary TeX."
        ) from err
    fmt = old.find(".//a:rPr", NS)
    if fmt is not None:
        dress(new, fmt)
    alt = next(old.iterancestors(q("mc:AlternateContent")), None)
    old.getparent().replace(old, new)
    if alt is None:
        return
    fallback = alt.find(q("mc:Fallback"))
    shape = alt.find("mc:Choice/p:sp", NS)
    if shape is None or fallback is None:
        return
    plain = deepcopy(shape)
    for m in plain.findall(".//a14:m", NS):
        run = ET.Element(q("a:r"))
        if fmt is not None:
            run.append(deepcopy(fmt))
        add(run, "a:t").text = " ".join(tex_math(eq) for eq in m.iter(q("m:oMath")))
        m.getparent().replace(m, run)
    fallback[:] = [plain]
