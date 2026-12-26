"""The mathematics subset of LaTeX → native Office Math.

saiku-math-capture.lua writes formulas in this subset after TeX has expanded every
macro, so only a closed list of commands can appear.
"""

import re
import unicodedata
from copy import deepcopy

from lxml import etree as ET

from .common import NS, q

GREEK = dict(
    zip(
        "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu nu xi pi varpi rho "
        "varrho sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon "
        "Phi Psi Omega".split(),
        "αβγδϵεζηθϑικλμνξπϖρϱσςτυϕφχψωΓΔΘΛΞΠΣΥΦΨΩ",
        strict=True,
    )
)
SIGNS = {
    **GREEK, "times": "×", "div": "÷", "pm": "±", "mp": "∓", "cdot": "⋅", "ast": "∗", "star": "⋆", "circ": "∘",
    "bullet": "∙", "oplus": "⊕", "ominus": "⊖", "otimes": "⊗", "oslash": "⊘", "odot": "⊙", "cup": "∪", "cap": "∩",
    "setminus": "∖", "wedge": "∧", "vee": "∨", "land": "∧", "lor": "∨", "neg": "¬", "lnot": "¬", "leq": "≤",
    "le": "≤", "geq": "≥", "ge": "≥", "neq": "≠", "ne": "≠", "ll": "≪", "gg": "≫", "approx": "≈", "equiv": "≡",
    "sim": "∼", "simeq": "≃", "cong": "≅", "propto": "∝", "prec": "≺", "succ": "≻", "subset": "⊂", "supset": "⊃",
    "subseteq": "⊆", "supseteq": "⊇", "in": "∈", "notin": "∉", "ni": "∋", "perp": "⊥", "parallel": "∥", "mid": "∣",
    "vdash": "⊢", "models": "⊨", "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔",
    "Rightarrow": "⇒", "Leftarrow": "⇐", "Leftrightarrow": "⇔", "iff": "⇔", "mapsto": "↦", "longrightarrow": "⟶",
    "uparrow": "↑", "downarrow": "↓", "infty": "∞", "partial": "∂", "nabla": "∇", "forall": "∀", "exists": "∃",
    "emptyset": "∅", "varnothing": "∅", "ell": "ℓ", "hbar": "ℏ", "Re": "ℜ", "Im": "ℑ", "aleph": "ℵ", "prime": "′",
    "ldots": "…", "dots": "…", "cdots": "⋯", "vdots": "⋮", "ddots": "⋱", "colon": ":", "angle": "∠",
    "triangle": "△", "langle": "⟨", "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "vert": "|", "lvert": "|", "rvert": "|", "Vert": "‖", "lVert": "‖", "rVert": "‖", "lbrace": "{", "rbrace": "}",
    "backslash": "\\", "{": "{", "}": "}", "|": "‖", "%": "%", "#": "#", "&": "&", "$": "$", "_": "_",
    "textbackslash": "\\", "textasciicircum": "^", "textasciitilde": "~",
    ",": "\u2009", ":": "\u2005", ";": "\u2004", " ": " ", "!": "", "quad": "\u2003", "qquad": "\u2003\u2003",
    ">": "\u2005", "enspace": "\u2002", "enskip": "\u2002", "thinspace": "\u2009", "medspace": "\u2005",
    "thickspace": "\u2004", "negthinspace": "", "negmedspace": "", "negthickspace": "",
}  # fmt: skip
NARY = {
    "sum": "∑", "prod": "∏", "coprod": "∐", "int": "∫", "iint": "∬", "iiint": "∭", "oint": "∮", "bigcup": "⋃",
    "bigcap": "⋂", "bigsqcup": "⨆", "biguplus": "⨄", "bigvee": "⋁", "bigwedge": "⋀", "bigodot": "⨀",
    "bigoplus": "⨁", "bigotimes": "⨂",
}  # fmt: skip
INTEGRALS = set("∫∬∭∮")
OPENING, CLOSING = set("([{⟨⌊⌈"), set(")]}⟩⌋⌉")
SCRIPTS = {q("m:sSup"), q("m:sSub"), q("m:sSubSup")}
FUNCTIONS = set(
    "arccos arcsin arctan arg cos cosh cot coth csc deg det dim exp gcd hom inf ker lg lim liminf limsup ln log "
    "max min Pr sec sin sinh sup tan tanh".split()
)
LIMITS = {"lim", "liminf", "limsup", "max", "min", "sup", "inf", "det", "gcd", "Pr"}
ACCENTS = {
    "hat": "̂", "widehat": "̂", "tilde": "̃", "widetilde": "̃", "vec": "⃗", "overrightarrow": "⃗", "dot": "̇",
    "ddot": "̈", "check": "̌", "breve": "̆", "acute": "́", "grave": "̀", "bar": "̅",
}  # fmt: skip
ALPHABETS = {
    "mathbb": "DOUBLE-STRUCK", "mathcal": "SCRIPT", "mathscr": "SCRIPT", "mathfrak": "FRAKTUR",
    "mathsf": "SANS-SERIF", "mathtt": "MONOSPACE",
}  # fmt: skip
MATRICES = {
    "matrix": ("", ""), "pmatrix": ("(", ")"), "bmatrix": ("[", "]"), "Bmatrix": ("{", "}"),
    "vmatrix": ("|", "|"), "Vmatrix": ("‖", "‖"), "cases": ("{", ""), "aligned": ("", ""), "array": ("", ""),
}  # fmt: skip
RELATIONS = set("=<>≤≥≠≪≫≈≡∼≃≅∝≺≻⊂⊃⊆⊇∈∉∋⊥∣⊢⊨→←↔⇒⇐⇔↦⟶,;:")
TOKEN = re.compile(r"\\([A-Za-z]+\*?|.)|([{}^_&'])|(\s+)|(.)", re.DOTALL)


LENGTH = r"\s*(-?[\d.]+)\s*(em|ex|mu|pt|bp|mm|cm)\s*"
GAP = re.compile(r"\\(?:hspace|mspace)\*?\s*\{" + LENGTH + r"\}|\\(?:hskip|mskip|kern|mkern)(?![A-Za-z])" + LENGTH)
EMS = {"em": 1, "ex": 0.43, "mu": 1 / 18, "pt": 0.1, "bp": 0.1, "mm": 0.285, "cm": 2.85}
GAPS = (1, r"\quad "), (0.5, r"\enspace "), (1 / 3, r"\;"), (0.25, r"\:"), (0.17, r"\,")


def gaps(text):
    """Lengths written in a formula, as the spaces that come closest."""

    def spaces(found):
        number, unit = found[1] or found[3], found[2] or found[4]
        try:
            room = min(20, float(number) * EMS[unit])
        except ValueError:
            return found[0]
        result = ""
        for size, name in GAPS:
            while room > size - 0.04:
                room -= size
                result += name
        return result or " "

    return GAP.sub(spaces, text)


class Unsupported(ValueError):
    pass


def m(tag, *children, **values):
    """One element with its property block and argument slots."""
    node = ET.Element(q("m:" + tag))
    if values.pop("props", True):
        block = ET.SubElement(node, q(f"m:{tag}Pr"))
        for key, value in values.items():
            ET.SubElement(block, q("m:" + key)).set(q("m:val"), str(value))
    node.extend(children)
    return node


def slot(tag, children, step=0):
    """An argument. step: how much larger or smaller than usual it is set."""
    node = ET.Element(q("m:" + tag))
    if step:
        ET.SubElement(ET.SubElement(node, q("m:argPr")), q("m:argSz")).set(q("m:val"), str(step))
    node.extend(children)
    return node


def run(text, style=""):
    node = ET.Element(q("m:r"))
    if style:
        block = ET.SubElement(node, q("m:rPr"))
        if style == "nor":
            ET.SubElement(block, q("m:nor"))
        else:
            ET.SubElement(block, q("m:sty")).set(q("m:val"), style)
    ET.SubElement(node, q("m:t")).text = text
    return node


def dress(root, rpr):
    """Runs, and also brackets, bars and accents, take the format of the formula."""

    def styled(item):
        node, shade = deepcopy(rpr), item.attrib.pop("shade", None)
        if shade:
            for old in node.findall(q("a:solidFill")):
                node.remove(old)
            node.insert(0, node.makeelement(q("a:solidFill")))
            ET.SubElement(node[0], q("a:srgbClr")).set("val", shade)
        return node

    for item in root.iter(q("m:r")):
        item.insert(1 if item.find(q("m:rPr")) is not None else 0, styled(item))
    for item in root.iter():
        name = str(item.tag).rpartition("}")[2]
        if name.endswith("Pr") and name not in ("rPr", "mcPr", "ctrlPr"):
            old = item.find(q("m:ctrlPr"))
            if old is not None:
                item.remove(old)
            ET.SubElement(item, q("m:ctrlPr")).append(styled(item))


def aligned(rows, columns):
    """PowerPoint centres every column of a matrix. Only the lines of an
    equation array have places to align at: before and after every other "&"."""
    if any("&" in (t.text or "") for cells in rows for cell in cells for node in cell for t in node.iter(q("m:t"))):
        return None
    lines = ET.Element(q("m:eqArr"))
    ET.SubElement(lines, q("m:eqArrPr"))
    for cells in rows:
        line, last = [], None
        for n, (gap, side) in enumerate(columns):
            room = "\xa0" * round(float(gap or 0) / SPACE)
            if last is None:
                room = ""
            elif (last, side) != ("r", "l"):
                # This one only ends the column before it.
                line.append(run("&"))
            if room:
                line.append(run(room))
            cell = cells[n] if n < len(cells) else []
            if side == "r":
                line += [*cell, run("&")]
            else:
                line += [*([] if last == "r" else [run("&")]), *cell]
            last = side
        lines.append(slot("e", line))
    return lines


# Width of a no-break space in Cambria Math
SPACE = 0.2205
COLOR = re.compile(r"\\saikucolor\{([0-9A-F]{6}|[0-9A-F]{8})\}\{")


def tint(nodes, shade):
    """Remember the colour until the formula gets its format. Inner colours win."""
    for item in (item for node in nodes for item in node.iter()):
        name = item.tag.rpartition("}")[2]
        if (name == "r" or name.endswith("Pr") and name not in ("rPr", "mcPr")) and "shade" not in item.attrib:
            item.set("shade", shade)
    return nodes


def uncolored(text):
    """The formula as a person would write it, without its colours."""
    while found := COLOR.search(text):
        depth, at = 1, found.end()
        while depth and at < len(text):
            depth += {"{": 1, "}": -1}.get(text[at], 0) if text[at - 1] != "\\" else 0
            at += 1
        text = text[: found.start()] + text[found.end() : at - 1] + text[at:]
    return re.sub(r"(?<=[lcr])@([\d.]+)(?=[lcr])", r"@{\\hspace{\1em}}", text)


def style_of(node):
    if node.tag != q("m:r"):
        return None
    if node.find("m:rPr/m:nor", NS) is not None:
        return "nor"
    found = node.find("m:rPr/m:sty", NS)
    return found.get(q("m:val")) if found is not None else ""


def alphabet(char, name):
    """The letter of a mathematical alphabet as one character."""
    if not char.isascii() or not char.isalnum():
        return char
    kind = "DIGIT " + unicodedata.name(char).split()[-1] if char.isdigit() else (
        ("CAPITAL " if char.isupper() else "SMALL ") + char.upper()
    )  # fmt: skip
    for full in (f"MATHEMATICAL {name} {kind}", f"{name} {kind}", f"BLACK-LETTER {kind}"):
        try:
            return unicodedata.lookup(full)
        except KeyError:
            continue
    return char


class Parser:
    def __init__(self, text, display):
        self.tokens = []
        for command, mark, space, char in TOKEN.findall(text):
            if command:
                self.tokens.append(("\\", command))
            elif mark:
                self.tokens.append((mark, mark))
            else:
                self.tokens.append((" ", " ") if space else ("", char))
        self.at = 0
        self.display = display

    def peek(self, spaces=False):
        while not spaces and self.at < len(self.tokens) and self.tokens[self.at][0] == " ":
            self.at += 1
        return self.tokens[self.at] if self.at < len(self.tokens) else (None, None)

    def take(self, spaces=False):
        token = self.peek(spaces)
        self.at += 1
        return token

    def expect(self, kind):
        if self.take()[0] != kind:
            raise Unsupported("expected " + kind)

    def words(self):
        """The raw letters of \\text{…}, \\begin{…} and the like."""
        self.expect("{")
        depth, result = 1, []
        while True:
            kind, value = self.take(spaces=True)
            if kind is None:
                raise Unsupported("open group")
            depth += (kind == "{") - (kind == "}")
            if not depth:
                return "".join(result)
            if kind == "\\":
                if value not in SIGNS:
                    raise Unsupported(value)
                result.append(SIGNS[value])
            elif kind not in ("{", "}"):
                result.append(value)

    def argument(self):
        if self.peek()[0] == "{":
            self.take()
            inner = self.sequence()
            self.expect("}")
            return inner
        return self.atom()

    def scripts(self):
        found, primes = {}, ""
        while self.peek()[0] in ("^", "_", "'") or self.peek() in (("\\", "limits"), ("\\", "nolimits")):
            kind, value = self.take()
            if kind == "\\":
                found["limits"] = value == "limits"
            elif kind == "'":
                primes += "′"
            elif kind in found:
                raise Unsupported("double script")
            else:
                found[kind] = self.argument()
        if primes:
            found["^"] = [run(primes), *found.get("^", [])]
        # Office does not make ordinary text smaller in a script.
        for node in (node for key in ("_", "^") for node in found.get(key, [])):
            for text in [t for t in node.iter(q("m:r")) if style_of(t) == "nor"]:
                props = text.find(q("m:rPr"))
                props[:] = [run("", "p")[0][0]]
                text.find(q("m:t")).text = text.findtext(q("m:t")).replace(" ", "\u00a0")
        return found

    def attach(self, base, found):
        low, high = found.get("_"), found.get("^")
        if low is None and high is None:
            return base
        base = base or [run("\u200b")]
        if low is not None and high is not None:
            return [m("sSubSup", slot("e", base), slot("sub", low), slot("sup", high))]
        if low is not None:
            return [m("sSub", slot("e", base), slot("sub", low))]
        return [m("sSup", slot("e", base), slot("sup", high))]

    def operand(self):
        """What a sum or a function applies to. Office wants it inside the operator."""
        result, depth = [], 0
        while True:
            kind, value = self.peek()
            if kind in (None, "}", "&") or (kind == "\\" and value in ("right", "middle", "end", "\\")):
                break
            sign = SIGNS.get(value) if kind == "\\" else value if not kind else None
            if depth <= 0 and (
                sign in RELATIONS
                or sign in CLOSING
                or (result and sign in ("+", "-", "−", "±", "∓", "\u2003", "\u2003\u2003"))
            ):
                break
            for node in (new := self.element()):
                base = node.find(q("m:e")) if node.tag in SCRIPTS else None
                for item in base if base is not None else [node]:
                    text = item.findtext(q("m:t")) if item.tag == q("m:r") else ""
                    depth += sum((c in OPENING) - (c in CLOSING) for c in text)
            result += new
        return join(result)

    def operator(self, sign):
        found = self.scripts()
        low, high = found.get("_"), found.get("^")
        under = found.get("limits", self.display and sign not in INTEGRALS)
        body = self.operand()
        if not body:
            return self.attach([run(sign)], found)
        hidden = {key: 1 for key, part in (("subHide", low), ("supHide", high)) if part is None}
        node = m("nary", chr=sign, limLoc="undOvr" if under else "subSup", **hidden)
        node.extend([slot("sub", low or []), slot("sup", high or []), slot("e", body)])
        return [node]

    def function(self, name, limits):
        found = self.scripts()
        head = [run(name, "p")]
        low = found.get("_")
        if found.get("limits", limits and self.display) and low is not None:
            head = [m("limLow", slot("e", head), slot("lim", low))]
            found.pop("_")
        head = self.attach(head, found)
        body = self.operand()
        return [m("func", slot("fName", head), slot("e", body))] if body else head

    def delimiter(self):
        kind, value = self.take()
        if kind == "" and value in "()[]|/.<>⌊⌋⌈⌉⟨⟩‖↑↓⟦⟧∥":
            return {"<": "⟨", ">": "⟩", ".": "", "∥": "‖"}.get(value, value)
        if kind == "\\" and value in SIGNS and len(SIGNS[value]) == 1:
            return SIGNS[value]
        raise Unsupported("delimiter")

    def fence(self):
        left = self.delimiter()
        parts, middle = [self.sequence()], "|"
        while self.peek() == ("\\", "middle"):
            self.take()
            middle = self.delimiter()
            parts.append(self.sequence())
        if self.take() != ("\\", "right"):
            raise Unsupported("fence")
        right = self.delimiter()
        if left == "{" and not right:
            # Cases read from the left.
            for side in (side for node in parts[0] for side in node.iter(q("m:mcJc"))):
                side.set(q("m:val"), "left")
        if not any(parts) and "" in (left, right):
            # \bigl( and \bigr) are fences around nothing.
            lone = run(left or right)
            if lone[0].text in OPENING or lone[0].text in CLOSING:
                lone.set("side", "left" if lone[0].text in OPENING else "right")
            return [lone]
        return [delimited(left, parts, right, middle)]

    def table(self):
        name = self.words().rstrip("*")
        if name not in MATRICES:
            raise Unsupported(name)
        sides = self.words() if name == "array" else ""
        rows = [[self.sequence()]]
        while True:
            kind, value = self.take()
            if kind == "&":
                rows[-1].append(self.sequence())
            elif (kind, value) == ("\\", "\\"):
                rows.append([self.sequence()])
            elif (kind, value) == ("\\", "end"):
                break
            else:
                raise Unsupported("table")
        if self.words().rstrip("*") != name:
            raise Unsupported("table")
        if not any(rows[-1]):
            rows.pop()
        if not rows:
            raise Unsupported("empty table")
        wide = max(map(len, rows))
        columns = re.findall(r"(?:@([\d.]+))?([lcr])", sides)
        if len(columns) == wide and "c" not in (side for _, side in columns) and (lines := aligned(rows, columns)) is not None:
            return [lines]
        grid = ET.Element(q("m:m"))
        block = ET.SubElement(grid, q("m:mPr"))
        listed = ET.SubElement(block, q("m:mcs"))
        for n in range(wide):
            side = "left" if name == "cases" else ("right" if n % 2 == 0 else "left") if name == "aligned" else "center"
            if len(columns) == wide:
                side = {"l": "left", "r": "right"}.get(columns[n][1], "center")
            props = ET.SubElement(ET.SubElement(listed, q("m:mc")), q("m:mcPr"))
            ET.SubElement(props, q("m:count")).set(q("m:val"), "1")
            ET.SubElement(props, q("m:mcJc")).set(q("m:val"), side)
        for cells in rows:
            row = ET.SubElement(grid, q("m:mr"))
            for n in range(wide):
                row.append(slot("e", cells[n] if n < len(cells) else []))
        left, right = MATRICES[name]
        return [delimited(left, [[grid]], right)] if left or right else [grid]

    def atom(self):
        kind, value = self.take()
        if kind is None or kind in ("}", "^", "_", "&", "'"):
            raise Unsupported("missing argument")
        if kind == "{":
            self.at -= 1
            return self.argument()
        if kind == "":
            if value in NARY.values():
                return self.operator(value)
            return [run(value)]
        if value in NARY:
            return self.operator(NARY[value])
        if value in ("operatorname", "operatorname*"):
            name = self.words()
            return self.function(name, value.endswith("*") or name in LIMITS)
        if value in FUNCTIONS:
            return self.function(value, value in LIMITS)
        if value == "saikucolor":
            shade = self.words()
            return tint(self.argument(), shade)
        if value in ("frac", "dfrac", "tfrac"):
            above, below, step = self.argument(), self.argument(), {"dfrac": 1, "tfrac": -1}.get(value, 0)
            return [m("f", slot("num", above, step), slot("den", below, step))]
        if value == "binom":
            above, below = self.argument(), self.argument()
            return [delimited("(", [[m("f", slot("num", above), slot("den", below), type="noBar")]], ")")]
        if value == "sqrt":
            degree = []
            if self.peek() == ("", "["):
                self.take()
                while self.peek() != ("", "]"):
                    degree += self.element()
                self.take()
            hidden = {} if degree else {"degHide": 1}
            return [m("rad", slot("deg", join(degree)), slot("e", self.argument()), **hidden)]
        if value in ("overline", "underline"):
            return [m("bar", slot("e", self.argument()), pos="top" if value == "overline" else "bot")]
        if value in ("overbrace", "underbrace"):
            top = value == "overbrace"
            brace = m("groupChr", slot("e", self.argument()), chr="⏞" if top else "⏟", pos="top" if top else "bot",
                      vertJc="bot" if top else "top")  # fmt: skip
            found = self.scripts()
            label = found.pop("^" if top else "_", None)
            if label is not None and not top:
                # PowerPoint lets a short label touch the brace. Something high and unseen keeps it off.
                tall = m("f", slot("num", [run("A")]), slot("den", [run("A")]))
                label = [m("phant", slot("e", [tall]), show=0, zeroWid=1, zeroDesc=1), *label]
            if label is not None:
                brace = m("limUpp" if top else "limLow", slot("e", [brace]), slot("lim", label))
            return self.attach([brace], found)
        if value in ACCENTS:
            return [m("acc", slot("e", self.argument()), chr=ACCENTS[value])]
        if value in ("text", "textrm", "textnormal", "mbox"):
            return [run(self.words(), "nor")]
        if value in ("mathrm", "mathup"):
            return restyle(self.argument(), "p")
        if value in ("mathbf", "bm", "boldsymbol", "mathbfit"):
            return restyle(self.argument(), "b" if value == "mathbf" else "bi")
        if value in ("mathit", "mathnormal"):
            return self.argument()
        if value in ALPHABETS:
            inner = self.argument()
            for t in (t for node in inner for t in node.iter(q("m:t"))):
                t.text = "".join(alphabet(c, ALPHABETS[value]) for c in t.text)
            return inner
        if value == "left":
            return self.fence()
        if value == "begin":
            return self.table()
        if value in ("displaystyle", "textstyle", "scriptstyle", "mathstrut"):
            return []
        if value in SIGNS:
            return [run(SIGNS[value])] if SIGNS[value] else []
        raise Unsupported(value)

    def element(self):
        base = self.atom()
        found = self.scripts()
        return self.attach(base, found) if found else base

    def sequence(self):
        result = []
        while True:
            kind, value = self.peek()
            if kind in (None, "}", "&") or (kind == "\\" and value in ("right", "middle", "end", "\\")):
                return join(result)
            result += self.element()


def delimited(left, parts, right, middle="|"):
    node = m("d", begChr=left, **({"sepChr": middle} if len(parts) > 1 else {}), endChr=right)
    node.extend(slot("e", part) for part in parts)
    return node


def restyle(nodes, style):
    for node in nodes:
        for item in node.iter(q("m:r")):
            if style_of(item) in ("", None):
                item.insert(0, run("", style)[0])
    return join(nodes)


def pairs(nodes):
    """\\bigl( … \\bigr) becomes one pair of brackets that Office can stretch."""
    start = next((i for i, node in enumerate(nodes) if node.get("side") == "left"), None)
    if start is None:
        return nodes
    depth = 0
    for i in range(start, len(nodes)):
        node = nodes[i]
        base = node.find(q("m:e")) if node.tag in SCRIPTS else None
        end = base[0] if base is not None and len(base) == 1 else node
        depth += (end.get("side") == "left") - (end.get("side") == "right")
        if depth:
            continue
        inside = join(nodes[start + 1 : i])
        whole = delimited(nodes[start].findtext(q("m:t")), [inside], end.findtext(q("m:t")))
        if "shade" in nodes[start].attrib:
            whole[0].set("shade", nodes[start].get("shade"))
        if base is not None:
            base[:] = [whole]
            whole = node
        return nodes[:start] + [whole] + pairs(nodes[i + 1 :])
    return nodes[: start + 1] + pairs(nodes[start + 1 :])


def join(nodes):
    """Neighbouring letters are one run, as when they are typed in Office."""
    result = []
    for node in pairs(nodes):
        last = result[-1] if result else None
        if "side" in node.attrib or last is not None and "side" in last.attrib:
            # Its partner can still follow on the outside.
            result.append(node)
        elif (
            last is not None and style_of(node) is not None and style_of(node) == style_of(last)
            and node.get("shade") == last.get("shade")
        ):  # fmt: skip
            last.find(q("m:t")).text += node.findtext(q("m:t"))
        else:
            result.append(node)
    return result


def loosen(root, display):
    """PowerPoint leaves space around every binary sign but the multiplication sign."""
    small = [q("m:" + k) for k in ("sub", "sup", "deg", "lim", *(() if display else ("num", "den")))]
    for item in root.iter(q("m:r")):
        t = item.find(q("m:t"))
        if "×" not in t.text or style_of(item) == "nor" or any(n.tag in small for n in item.iterancestors()):
            continue
        near = [n for n in item.getparent() if not n.tag.endswith("Pr")]
        at, letters = near.index(item), t.text
        for i in reversed([i for i, c in enumerate(letters) if c == "×"]):
            before = letters[:i] or "".join(near[at - 1].itertext())[-1:] if i or at else ""
            after = letters[i + 1 :] or ("".join(near[at + 1].itertext()) if at + 1 < len(near) else "")
            if before and after and before[-1] not in BEFORE and after[0] not in AFTER:
                letters = letters[:i] + ROOM + "×" + ROOM + letters[i + 1 :]
        t.text = letters


ROOM = "\u205f"  # four parts of eighteen, as TeX leaves
BEFORE = RELATIONS | OPENING | set("+-−±∓×÷⋅∗")
AFTER = RELATIONS | CLOSING


def build(text, display=True, sans=False):
    parser = Parser(gaps(text), display)
    nodes = parser.sequence()
    if parser.peek()[0] is not None or not nodes:
        raise Unsupported("unbalanced formula")
    root = ET.Element(q("m:oMath"), nsmap={"m": NS["m"]})
    root.extend(nodes)
    for item in root.iter(q("m:r")):
        item.attrib.pop("side", None)
        text = item.findtext(q("m:t"))
        if sans and style_of(item) != "nor" and any(c.isascii() and c.isalnum() for c in text):
            props = item.find(q("m:rPr"))
            if props is None:
                props = ET.Element(q("m:rPr"))
                item.insert(0, props)
            props.insert(0, props.makeelement(q("m:scr"), {q("m:val"): "sans-serif"}))
    loosen(root, display)
    for t in root.iter(q("m:t")):
        if t.text != t.text.strip():
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    return root
