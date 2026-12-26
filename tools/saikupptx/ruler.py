"""How wide PowerPoint sets a formula.

Office Math always uses Cambria Math. A formula inside a paragraph pushes the
words after it, so the space beside it makes up for the difference from TeX.
"""

import unicodedata
from functools import cache
from pathlib import Path

from .common import NS, q
from .omml import CLOSING, INTEGRALS, OPENING, RELATIONS, alphabet

PLACES = (
    "/Applications/Microsoft PowerPoint.app/Contents/Resources/DFonts/Cambria.ttc",
    "/Library/Fonts/Microsoft/Cambria.ttc",
    "C:/Windows/Fonts/cambria.ttc",
)
BINARY = set("+-−±∓÷⋅∗⋆∘∙⊕⊖⊗⊘⊙∪∩∖∧∨")
SCRIPT = 0.73
# Thin, medium and thick space around each kind of symbol, in em.
THIN, MEDIUM, THICK = 3 / 18, 4 / 18, 5 / 18
GREEK = str.maketrans({c: chr(0x1D6FC + i) for i, c in enumerate("αβγδεζηθικλμνξοπρςστυφχψω")})
STYLES = {"b": "BOLD", "bi": "BOLD ITALIC", "": "ITALIC", "i": "ITALIC"}


@cache
def metrics():
    """Advance widths of Cambria Math in em, or None on a computer without Office."""
    from fontTools.ttLib import TTCollection

    for place in PLACES:
        if Path(place).is_file():
            for font in TTCollection(place, lazy=True).fonts:
                if "MATH" in font:
                    scale, table = font["head"].unitsPerEm, font["hmtx"]
                    return {code: table[name][0] / scale for code, name in font.getBestCmap().items()}
    return None


def letters(run):
    """The characters PowerPoint shows for a run."""
    text = run.findtext(q("m:t")) or ""
    props = run.find(q("m:rPr"))
    style = script = ""
    if props is not None:
        if props.find(q("m:nor")) is not None:
            return text
        node, other = props.find(q("m:sty")), props.find(q("m:scr"))
        style = node.get(q("m:val")) if node is not None else ""
        script = other.get(q("m:val")) if other is not None else ""
    result = ""
    for c in text:
        name = STYLES.get(style, "")
        if c.isdigit():
            name = "BOLD" if "b" in style else ""
        if script == "sans-serif":
            name = ("SANS-SERIF " + name).strip()
        if c == "h" and name == "ITALIC":
            result += "ℎ"
        elif c.isascii() and c.isalnum() and name:
            result += alphabet(c, name)
        else:
            result += c.translate(GREEK) if name == "ITALIC" else c
    return result


class Ruler:
    def __init__(self, table):
        self.table = table

    def text(self, text, em):
        return sum(self.table.get(ord(c), 0.5) for c in text if unicodedata.category(c) != "Cf") * em

    def width(self, node, em=1.0, small=False, head=False):
        """Width of a row of objects with the spaces between them.

        head: only up to the first sign after which PowerPoint can break the line.
        """
        atoms = []
        for child in node:
            if child.tag == q("m:r"):
                style = child.find("m:rPr/m:sty", NS)
                shown = letters(child)
                if style is not None and style.get(q("m:val")) == "p" and shown.isalpha() and len(shown) > 1:
                    atoms.append(("op", self.text(shown, em)))
                else:
                    atoms += [(kind(c), self.text(c, em)) for c in shown]
            elif not child.tag.endswith("Pr"):
                atoms.append(self.object(child, em, small))
        total, last = 0.0, None
        for i, (sort, size) in enumerate(atoms):
            follow = atoms[i + 1][0] if i + 1 < len(atoms) else None
            if sort == "bin" and (last in (None, "bin", "rel", "open", "op", "punct") or follow in (None, "rel", "close")):
                sort = "ord"
            total += size + self.gap(last, sort, small) * em
            last = sort
            if head and i and sort in ("bin", "rel", "tight"):
                break
        return total

    @staticmethod
    def gap(a, b, small):
        if a is None or a == "space" or b == "space":
            return 0
        if "op" in (a, b) and not ({a, b} & {"open", "close", "punct"} and "op" == a and b == "open"):
            if {a, b} <= {"op", "ord", "inner"}:
                return THIN
        if small:
            return 0
        if "rel" in (a, b):
            return 0 if a == b or a == "open" or b in ("close", "punct") else THICK
        if "bin" in (a, b):
            return MEDIUM
        return THIN if a == "punct" else 0

    def slot(self, node, tag, em, small=False):
        found = node.find(q("m:" + tag))
        return self.width(found, em, small) if found is not None else 0.0

    def object(self, node, em, small):
        """(kind, width) of a fraction, a root, scripts, …"""
        tag = node.tag.rpartition("}")[2]
        low = em if small == 2 else em * SCRIPT
        deep = 2 if small else 1
        base = lambda: self.slot(node, "e", em, small)  # noqa: E731
        if tag in ("sSup", "sSub", "sSubSup", "sPre"):
            return "ord", base() + max(self.slot(node, k, low, deep) for k in ("sub", "sup")) + 0.0415 * em
        if tag == "phant":
            return "ord", 0.0 if node.find("m:phantPr/m:zeroWid", NS) is not None else base()
        if tag == "f":
            if node.find("m:num/m:argPr/m:argSz[@m:val='1']", NS) is not None:
                low = min(em, low / SCRIPT)
            return "inner", max(self.slot(node, k, low, deep) for k in ("num", "den")) + 0.08 * em
        if tag == "rad":
            degree = self.slot(node, "deg", low * SCRIPT, 2)
            return "ord", self.text("√", em) + base() + (max(0, degree - 0.25 * em) if degree else 0)
        if tag == "d":
            props = node.find(q("m:dPr"))
            values = {k: props.find(q("m:" + k)) for k in ("begChr", "sepChr", "endChr")} if props is not None else {}
            marks = [
                values[k].get(q("m:val"), "") if values.get(k) is not None else usual
                for k, usual in (("begChr", "("), ("sepChr", "|"), ("endChr", ")"))
            ]
            parts = [self.width(e, em, small) for e in node.findall(q("m:e"))]
            return "ord", sum(parts) + self.text(marks[0] + marks[2], em) + (len(parts) - 1) * self.text(marks[1], em)
        if tag == "nary":
            mark = node.find("m:naryPr/m:chr", NS)
            mark = mark.get(q("m:val")) if mark is not None else "∫"
            limits = [self.slot(node, k, low, deep) for k in ("sub", "sup")]
            if mark in INTEGRALS:
                limits[1] += 0.12 * em
            return "op", self.text(mark, em) + max(limits) + (THIN + 0.12) * em + base()
        if tag == "func":
            return "op", self.slot(node, "fName", em, small) + THIN * em + base()
        if tag in ("limLow", "limUpp"):
            return "op", max(base(), self.slot(node, "lim", low, deep))
        if tag in ("acc", "bar", "box", "borderBox", "groupChr", "phant"):
            return "ord", base()
        raise ValueError(tag)


def kind(c):
    if c.isspace() or c == "\u200b":
        return "space"
    if c in ",;":
        return "punct"
    if c in OPENING:
        return "open"
    if c in CLOSING:
        return "close"
    if c == "×":
        return "tight"  # its space is written out
    if c in BINARY:
        return "bin"
    return "rel" if c in RELATIONS else "ord"


def width(node, em, head=False):
    """None if it cannot be told."""
    table = metrics()
    if table is None:
        return None
    try:
        return Ruler(table).width(node, em, head=head)
    except ValueError:
        return None
