"""PDF fonts → PowerPoint typefaces, their metrics, and fonts embedded in the PPTX.

PowerPoint only embeds TrueType outlines. TeX mostly uses CFF or Type 1, so a
converted copy travels with the deck. Text then keeps its typeface on machines
without TeX, and new characters can still be typed.
"""

import hashlib
import io
import os
import re
import shutil
import struct
import subprocess
import unicodedata
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

import pymupdf as pdf
from fontTools.agl import toUnicode
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont, TTLibError, newTable
from lxml import etree as ET
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI

from .common import add, q

REVISION = "4"
OFFICE = Path("/Applications/Microsoft PowerPoint.app/Contents/Resources/DFonts")
RT_FONT = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/font"
SYMBOL = re.compile(r"CMEX|CMSY|MSAM|MSBM|EUFM|Math|Symbol|wasy|Dingbat|stmary|Awesome|Icon", re.I)
CJK = re.compile("[\u2e80-\ua4cf\uac00-\ud7ff\uf900-\ufaff\ufe30-\ufe4f\uff00-\uffef]|[\U00020000-\U0003ffff]")


# Spaces with which a wrapped line can begin. PowerPoint keeps a no-break space on the line before.
INDENTS = "\u2007\u202f\u2002"
# Bullets that PowerPoint would paint as colour emoji → the plain sign that stands in.
EMOJI = {"▶": "►", "◀": "◄", "▪": "■", "▫": "□", "✔": "✓"}


def normalize(name):
    return re.sub(r"^[A-Z]{6}\+", "", name).replace(" ", "")


@dataclass
class Face:
    """One style of a family as PowerPoint addresses it."""

    family: str
    bold: bool = False
    italic: bool = False
    file: str = ""
    index: int = 0
    # Advances in em by character. Embedded faces use the PDF's own font.
    widths: dict = field(default_factory=dict)
    exact: bool = False
    embeddable: bool = False
    used: set = field(default_factory=set)
    # Character to glyph number, for fonts rebuilt from the PDF
    glyphs: dict = field(default_factory=dict)
    source: object = None
    # A copy whose characters point at other glyphs: "Vertical", "TeX", "Math Italic"
    kind: str = ""

    def width(self, char):
        if char in self.widths:
            return self.widths[char]
        if char == INDENTS[0]:
            return self.width(" ")  # the embedded copy has it with this width
        return 1.0 if CJK.match(char) else 0.5

    @property
    def indent(self):
        """The space for the start of a line. PowerPoint prefers an installed font to our copy, so take one it has."""
        return next((c for c in INDENTS if c in self.widths), INDENTS[0])

    @property
    def typewriter(self):
        """Every letter has the same width."""
        known = [w for c, w in self.widths.items() if "!" <= c <= "~"]
        return len(known) > 2 and max(known) - min(known) < 0.002


def open_font(path, index=0):
    return TTFont(path, fontNumber=index, lazy=True)


@lru_cache(None)
def rise(path, index=0):
    """How far a line reaches above and below its baseline in PowerPoint for Mac, in em.

    Fonts for Japanese get some room above, which comes third.
    """
    try:
        with open_font(path, index) as font:
            line, table, units = font["hhea"], font["OS/2"], font["head"].unitsPerEm
            if not table.ulUnicodeRange2 >> 27 & 1:
                return line.ascent / units, -line.descent / units, 0
            extra = 0.16 * (table.usWinAscent + table.usWinDescent) / units
            return table.usWinAscent / units + extra, table.usWinDescent / units, extra
    except (OSError, TTLibError, KeyError):
        return 0.88, 0.24, 0  # as in rebuilt fonts


def names(font):
    """The four-style family used by Office (name ID 1/2), always in English."""
    table = font["name"]
    get = lambda i: next(
        (
            n.toUnicode()
            for n in sorted(table.names, key=lambda n: (n.platformID != 3, n.langID != 0x409))
            if n.nameID == i and n.langID in (0, 0x409)
        ),
        "",
    )
    return get(1), get(2), get(6)


def advances(font):
    units = font["head"].unitsPerEm
    metrics = font["hmtx"].metrics
    return {chr(code): metrics[g][0] / units for code, g in (font.getBestCmap() or {}).items() if g in metrics}


# Where fonts live when fontconfig is absent
FOLDERS = ("~/Library/Fonts", "/Library/Fonts", "/System/Library/Fonts", "~/.local/share/fonts",
           "/usr/share/fonts", "/usr/local/share/fonts",
           os.environ.get("SystemRoot") and os.environ["SystemRoot"] + "/Fonts",
           os.environ.get("LOCALAPPDATA") and os.environ["LOCALAPPDATA"] + "/Microsoft/Windows/Fonts")  # fmt: skip


@lru_cache(1)
def installed():
    """PostScript name → (file, index) of fonts PowerPoint can really see.

    Fontconfig can also list the TeX tree, which no Office application reads.
    """
    result = {}
    if shutil.which("fc-list"):
        data = subprocess.run(
            ["fc-list", "--format", "%{postscriptname}|%{file}|%{index}\\n"], capture_output=True, text=True
        ).stdout
        for row in data.splitlines():
            ps, _, rest = row.partition("|")
            path, _, index = rest.rpartition("|")
            if (
                ps
                and index.isdigit()
                and int(index) < 65536
                and "texmf" not in path
                and "/texlive/" not in path
                and path.lower().endswith((".ttf", ".otf", ".ttc", ".otc"))
            ):
                result.setdefault(ps.replace(" ", ""), (path, int(index)))
    if result:
        return result
    for folder in FOLDERS:
        for path in sorted(Path(folder).expanduser().rglob("*")) if folder else ():
            kind = path.suffix.lower()
            if kind not in (".ttf", ".otf", ".ttc", ".otc"):
                continue
            for index in range(24):
                try:
                    with open_font(path, index) as font:
                        result.setdefault(names(font)[2].replace(" ", ""), (str(path), index))
                except (OSError, TTLibError, KeyError, ValueError, AttributeError):
                    break
                if kind in (".ttf", ".otf"):
                    break
    result.pop("", None)
    return result


@lru_cache(1)
def office():
    """Fonts shipped with PowerPoint for Mac, by family. Absent elsewhere."""
    wanted = {"Cambria Math": ("Cambria.ttc", 1), "Consolas": ("Consola.ttf", 0)}
    return {name: (str(OFFICE / f), i) for name, (f, i) in wanted.items() if (OFFICE / f).is_file()}


# Computer Modern Type 1 fonts share their metrics with Latin Modern.
# Computer Modern (Type 1, also as cm-super) → Latin Modern, which has complete OpenType files.
MODERN = {
    "CMR SFRM": ("LMRoman", "Regular", (5, 6, 7, 8, 9, 10, 12, 17)),
    "CMBX SFBX": ("LMRoman", "Bold", (5, 6, 7, 8, 9, 10, 12)),
    "CMTI SFTI": ("LMRoman", "Italic", (7, 8, 9, 10, 12)),
    "CMBXTI SFBI": ("LMRoman", "BoldItalic", (10,)),
    "CMSL SFSL": ("LMRomanSlant", "Regular", (8, 9, 10, 12, 17)),
    "CMBXSL SFBL": ("LMRomanSlant", "Bold", (10,)),
    "CMB SFRB": ("LMRomanDemi", "Regular", (10,)),
    "CMCSC SFCC": ("LMRomanCaps", "Regular", (10,)),
    "CMSS SFSS": ("LMSans", "Regular", (8, 9, 10, 12, 17)),
    "CMSSI SFSI": ("LMSans", "Oblique", (8, 9, 10, 12, 17)),
    "CMSSBX SFSX": ("LMSans", "Bold", (10,)),
    "SFSO": ("LMSans", "BoldOblique", (10,)),
    "CMSSDC SFSSDC": ("LMSansDemiCond", "Regular", (10,)),
    "CMTT SFTT": ("LMMono", "Regular", (8, 9, 10, 12)),
    "CMITT SFIT": ("LMMono", "Italic", (10,)),
    "CMSLTT SFST": ("LMMonoSlant", "Regular", (10,)),
    "CMTCSC SFTC": ("LMMonoCaps", "Regular", (10,)),
}
MODERN = {name: entry for names, entry in MODERN.items() for name in names.split()}


def modern(name):
    found = re.fullmatch(r"([A-Z]+)(\d+)", name)
    if not found or found[1] not in MODERN:
        return None
    family, style, sizes = MODERN[found[1]]
    size = int(found[2]) / (100 if len(found[2]) > 2 else 1)
    return f"{family}{min(sizes, key=lambda n: (abs(n - size), n))}-{style}"


def tex_files(wanted):
    """Look for the complete font in the TeX tree by its PostScript name."""
    if not wanted or not shutil.which("kpsewhich"):
        return {}
    queries = {}
    for name in wanted:
        alias = modern(name) or name
        gyre = re.sub(r"^TeXGyre(\w+)Math-Regular$", lambda k: "texgyre" + k[1].lower() + "-math", name)
        gyre = {"LatinModernMath-Regular": "latinmodern-math"}.get(name, gyre)
        for stem in dict.fromkeys((alias, alias.lower(), gyre, re.sub("Math$", "Math-Regular", name))):
            for ext in (".otf", ".ttf"):
                queries.setdefault(stem + ext, []).append((name, alias))
    out = subprocess.run(["kpsewhich", *queries], capture_output=True, text=True).stdout
    result = {}
    for line in out.splitlines():
        for name, alias in queries.get(Path(line).name, []):
            result.setdefault(name, (line, alias))
    return result


def permitted(font, path):
    """TeX Live only carries free fonts. Elsewhere obey the embedding bits."""
    if "texmf" in str(path) or "/texlive/" in str(path):
        return True
    return "OS/2" in font and (font["OS/2"].fsType & 0x30E) in (0, 8)


SYMBOLS = {
    "floorleft": "⌊", "floorright": "⌋", "ceilingleft": "⌈", "ceilingright": "⌉", "mapsto": "↦",
    "vextendsingle": "⏐", "vextenddouble": "‖", "parenlefttp": "⎛", "parenleftex": "⎜",
    "parenleftbt": "⎝", "parenrighttp": "⎞", "parenrightex": "⎟", "parenrightbt": "⎠",
    "bracketlefttp": "⎡", "bracketleftex": "⎢", "bracketleftbt": "⎣", "bracketrighttp": "⎤",
    "bracketrightex": "⎥", "bracketrightbt": "⎦", "bracelefttp": "⎧", "braceleftmid": "⎨",
    "braceleftbt": "⎩", "braceex": "⎪", "bracerighttp": "⎫", "bracerightmid": "⎬",
    "bracerightbt": "⎭", "angbracketleft": "⟨", "angbracketright": "⟩", "tilde": "˜",
}  # fmt: skip


class Fonts:
    def __init__(self, doc, embed=True, overrides=None):
        self.doc = doc
        self.embed = embed
        self.overrides = overrides or {}
        self.faces = {}
        self.programs = {}
        self.scales = {}
        self.shapes, self.orders, self.tables = {}, {}, {}
        self.refs = {}
        self.variants = {}
        self.bullets = []
        self.numbers = []  # looks of painted numbers, see counters.py
        self.complete = {}
        for number in range(len(doc)):
            for ref, _, _, base, *_ in doc.get_page_fonts(number, full=True):
                self.refs.setdefault(normalize(base), ref)
        self.tex = tex_files([n for n in self.refs if n not in installed() or embed])

    def program(self, name):
        """The font inside the PDF. A trace truncates names at 31 bytes."""
        if name not in self.programs:
            ref = self.refs.get(name)
            if ref is None and len(name) >= 23:
                ref = next((r for n, r in self.refs.items() if n.startswith(name)), None)
            font = None
            if ref is not None:
                try:
                    data = self.doc.extract_font(ref)[3]
                    font = pdf.Font(fontbuffer=data) if data else None
                except (RuntimeError, ValueError):
                    font = None
            self.programs[name] = font
        return self.programs[name]

    def font(self, span):
        """The MuPDF font that drew the span."""
        if "program" not in span:
            found = self.program(normalize(span["font"]))
            span["program"] = found and found.this
        return span["program"]

    def measure(self, span):
        """How many times larger the letters are than the size that the PDF gives for them.

        LuaTeX embeds an OpenType font of 2048 units per em as if it had 1000, and
        makes up for it with half the size.
        """
        font, face = self.font(span), self.face(span["font"], span["flags"])
        if font is None or not face.file:
            return 1
        key = int(font.m_internal.this), face.file
        if key not in self.scales:
            units = 1000
            try:
                with open_font(face.file, face.index) as source:
                    units = source["head"].unitsPerEm
            except (OSError, TTLibError, KeyError):
                pass
            if units == 1000:
                self.scales[key] = 1
            for code, gid, *_ in span["chars"] if units != 1000 else ():
                wide = face.widths.get(chr(code), 0)
                if gid >= 0 and wide > 0.1 and chr(code).isalnum():
                    # Lining figures and the like differ a little from the usual form in width.
                    ratio, whole = font.fz_advance_glyph(gid, 0) / wide, units / 1000
                    self.scales[key] = whole if max(ratio / whole, whole / ratio) < max(ratio, 1 / ratio) else 1
                    break
        return self.scales.get(key, 1)

    def advance(self, span, gid):
        font = self.font(span)
        return 0.5 if font is None or gid < 0 else font.fz_advance_glyph(gid, 0) / span.get("scale", 1)

    def recover(self, span, gid):
        """Characters without a ToUnicode entry often keep a glyph name."""
        font = self.font(span)
        if font is None or not 0 <= gid < font.m_internal.glyph_count:
            return None
        label = font.fz_get_glyph_name2(gid)
        if not label:
            return None
        base = re.sub(r"(?:[bB]igg?|display|text|wider|widest)$", "", label)
        char = SYMBOLS.get(base) or toUnicode(base)
        if len(char) == 1 and 32 <= ord(char) < 0xFFFD and not 0xD800 <= ord(char) <= 0xF8FF:
            return char
        return None

    def outline(self, span, gid):
        """SVG-like steps of one glyph in em units, y up."""
        path, k = self.shape(self.font(span), gid), 1 / span.get("scale", 1)
        return path if path is None or k == 1 else path.transform(k, 0, 0, k, 0, 0)

    @staticmethod
    def shape(font, gid):
        if font is None or gid < 0:
            return None
        from .trace import Walker

        m = pdf.mupdf
        path = m.fz_outline_glyph(font, gid, m.FzMatrix())
        if not path.m_internal:
            return None
        return Walker().read(path.m_internal, m.ll_fz_make_matrix(1, 0, 0, 1, 0, 0))

    def extent(self, font, gid):
        """Bounds of the ink. MuPDF's own answer can be the box of the whole font."""
        path = self.shape(font, gid)
        return path.bounds if path is not None and path.verbs else None

    def blank(self, span, gid):
        """A glyph without any ink."""
        path = self.shape(self.font(span), gid)
        return path is not None and not path.verbs

    def variant(self, face, span, gid, char):
        """A big operator or tall bracket shares its character with a small one."""
        if char.isalnum() or char.isspace() or ord(char) < 128 or CJK.match(char):
            return False
        font = self.font(span)
        if font is None:
            return False
        key = int(font.m_internal.this), gid, char
        if key in self.variants:
            return self.variants[key]
        a = self.extent(font, gid)
        if a is not None:
            a = [v / span.get("scale", 1) for v in a]
        differs = lambda b, limit: b is not None and max(abs(x - y) for x, y in zip(a, b)) > limit
        # Hanging delimiters of TeX's extension fonts would be cut off.
        result = a is not None and (a[1] < -0.5 or a[3] > 1.2)
        if result or a is None:
            pass
        elif face.source:
            if char in face.glyphs:
                other, number = face.glyphs[char]
                result = differs(self.extent(other, number), 0.08)
        elif face.file and face.index == 0:
            if face.file not in self.complete:
                self.complete[face.file] = pdf.Font(fontfile=face.file)
            whole = self.complete[face.file]
            if whole.has_glyph(ord(char)):
                b = self.extent(whole.this, whole.has_glyph(ord(char)))
                result = differs(b, 0.08 if face.exact else 0.3)
        self.variants[key] = result
        return result

    def face(self, raw, flags=0):
        name = normalize(raw)
        if (name, "") not in self.faces:
            face = self.resolve(name, flags)
            if face.embeddable and self.partial(name):
                face = replace(face, family=f"Full {face.family}"[:31])
            self.faces[name, ""] = face
        return self.faces[name, ""]

    def partial(self, name):
        """Whether this computer has the family, but not every style in use.

        PowerPoint then prefers what is installed to what is embedded, and shows
        for example Medium in place of Bold. A name of its own avoids that.
        """
        base = name.partition("-")[0]
        four = re.compile(re.escape(base) + "(-(Regular|(Bold)?(Italic|It|Oblique)?))?")
        if not four.fullmatch(name):
            # Other weights are families of their own in Office. But it takes "Name SemiBold" for a style of "Name".
            return name not in installed() and any(n.partition("-")[0] == base for n in installed())
        here = {n for n in installed() if four.fullmatch(n)}
        return bool(here and {n for n in self.refs if four.fullmatch(n)} - here)

    def dress(self, face, kind):
        """The same typeface with some characters drawn differently.

        PowerPoint for Mac ignores 'vert', draws "\\" as a yen sign on Japanese
        systems, and never looks for mathematical letters in the typeface.
        """
        if not face.embeddable or face.kind == kind:
            return face
        key = face.family, face.bold, face.italic, face.file, face.source, kind
        if key not in self.faces:
            widths, glyphs = face.widths, face.glyphs
            if kind.startswith("Math"):
                # Its letters stand where the ordinary ones were. The rest, such as the space, stays.
                letters, glyphs = alphabet(kind), {}
                widths = {c: w for c, w in widths.items() if ord(c) not in letters}
                widths.update({chr(a): face.widths[chr(b)] for a, b in letters.items() if chr(b) in face.widths})
            self.faces[key] = replace(face, kind=kind, used=set(), widths=dict(widths), glyphs=dict(glyphs))
        return self.faces[key]

    def forms(self, face, span):
        """Character number → OpenType features that give it its form, such as "lnum" for lining figures."""
        if not face.embeddable or not face.file or face.index:
            return {}
        found = {}
        for n, (code, gid, *_) in enumerate(span["chars"]):
            if gid >= 0 and code > 32 and code != 0x5C:
                found[n] = self.form(face, span, gid, code)
        counts = Counter(kind for kinds, _ in found.values() for kind in kinds)
        if not counts:
            return {}
        usual = max(counts, key=lambda kind: (counts[kind], -len(kind)))
        swaps, result = chain(self.features(face), usual), {}
        for n, (kinds, plain) in found.items():
            if usual in kinds or (plain and self.equal(face, plain, swaps.get(plain, plain))):
                result[n] = usual  # letters that the feature leaves alone stay with the figures
            elif kinds:
                result[n] = kinds[0]
        return result

    def equal(self, face, one, two):
        """Whether two glyphs of a font look the same, as an old-style 6 or 8 may."""
        key = face.file, one, two
        if one != two and key not in self.shapes:
            font, order = self.complete[face.file].this, self.order(face)
            a, b = (self.shape(font, order.index(name)) for name in (one, two))
            self.shapes[key] = a is not None and b is not None and max(abs(p - q) for p, q in zip(a.bounds, b.bounds)) < 0.004
        return one == two or self.shapes[key]

    def form(self, face, span, gid, code):
        """The features that lead to this glyph, and the glyph's name if it is the usual one."""
        font = self.font(span)
        key = font and int(font.m_internal.this), gid, code, face.file
        if key in self.shapes:
            return self.shapes[key]
        result = [], ""
        if face.file not in self.complete:
            self.complete[face.file] = pdf.Font(fontfile=face.file)
        whole, scale = self.complete[face.file], span.get("scale", 1)
        usual, here = whole.has_glyph(code), font and self.shape(font, gid)
        if usual and here is not None and here.verbs:
            wide = font.fz_advance_glyph(gid, 0)

            def same(number):
                there = self.shape(whole.this, number)
                return there is not None and len(there.verbs) == len(here.verbs) and max(
                    abs(a / scale - b)
                    for a, b in zip((*here.bounds, wide), (*there.bounds, whole.this.fz_advance_glyph(number, 0)))
                ) < 0.004  # fmt: skip

            if same(usual):
                result = [], self.order(face)[usual]
            elif table := self.features(face):
                name, numbers = self.order(face)[usual], {n: i for i, n in enumerate(self.order(face))}
                kinds = [k for k in table if name in table[k] and same(numbers[table[k][name]])]
                if not kinds:
                    pairs = (f"{a} {b}" for a in table if name in table[a] for b in table if table[a][name] in table[b])
                    kinds = [k for k in pairs if same(numbers[chain(table, k)[name]])][:1]
                result = kinds, ""
        self.shapes[key] = result
        return result

    def order(self, face):
        if face.file not in self.orders:
            with open_font(face.file) as font:
                self.orders[face.file] = font.getGlyphOrder()
        return self.orders[face.file]

    def features(self, face):
        if face.file not in self.tables:
            try:
                with open_font(face.file) as font:
                    self.tables[face.file] = substitutions(font)
            except (OSError, TTLibError, KeyError, AttributeError):
                self.tables[face.file] = {}
        return self.tables[face.file]

    def drawn(self, path, char):
        """A typeface of one character: a shape in em, y up, painted as a bullet."""
        steps = [op for op, _ in path.segments]
        points = [v for _, part in path.segments for p in part for v in p]
        for others, places, face in self.bullets:
            if others == steps and max(abs(a - b) for a, b in zip(places, points)) < 0.008:
                return face
        face = self.stamps(f"Drawn Bullet {len(self.bullets) + 1}", {char: path.bounds[2]}, {char: (path, None)})
        self.bullets.append((steps, points, face))
        return face

    def stamps(self, family, widths, glyphs):
        """A typeface made of paths."""
        face = Face(family, exact=True, embeddable=True, source=family, widths=widths, glyphs=glyphs)
        self.faces[family, "drawn"] = face
        return face

    def resolve(self, name, flags):
        bold = bool(flags & 16) or bool(re.search(r"Bold|Heavy|Black|CMBX|CMB\d|W[6-9]$", name))
        italic = bool(flags & 2) or bool(re.search(r"Italic|Slant|Oblique|CMMI|CMTI|CMSSI|Ital$", name))
        if name in self.overrides:
            return Face(self.overrides[name], bold, italic)
        for path, index, trusted in self.candidates(name):
            try:
                with open_font(path, index) as font:
                    family, style, _ = names(font)
                    if not family:
                        continue
                    allowed = self.embed and permitted(font, path)
                    if not trusted and not allowed:
                        continue
                    return Face(
                        family,
                        "Bold" in style,
                        "Italic" in style or "Oblique" in style,
                        path,
                        index,
                        advances(font),
                        True,
                        allowed,
                    )
            except (OSError, TTLibError, KeyError, ValueError):
                continue
        if self.embed and self.program(name) is not None:
            # No complete copy: rebuild the subset that the PDF already carries.
            family = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name.partition("-")[0]) or name
            style = name.partition("-")[2]
            if style and not re.fullmatch("Regular|Bold|Italic|BoldItalic|Oblique|BoldOblique", style):
                family += " " + style
            return Face(family[:31], bold, italic, exact=True, embeddable=True, source=name)
        family, index = self.substitute(name, bold), 0
        if family in office():
            path, index = office()[family]
        else:
            path = next(
                (p for ps, (p, i) in installed().items() if i == 0 and ps.startswith(family.replace(" ", ""))),
                "",
            )
        face = Face(family, bold and "W6" not in family, italic and "Math" not in family, path, index)
        if path:
            try:
                with open_font(path, index) as font:
                    face.widths = advances(font)
            except (OSError, TTLibError, KeyError):
                pass
        return face

    def candidates(self, name):
        if name in installed():
            yield *installed()[name], True
        if name in self.tex:
            path, _ = self.tex[name]
            yield path, 0, False

    @staticmethod
    def substitute(name, bold):
        if re.search(r"CMEX|CMSY|MSAM|MSBM|Math|STIX|Symbol|CMMI", name):
            return "Cambria Math"
        if re.search("Mono|CMTT|Courier|Inconsolata|Typewriter|Code", name):
            return "Courier New"
        if re.search("Mincho|HiraMin|Ryumin|MinPro|Serif(CJK|JP)|HanSerif", name):
            return "Hiragino Mincho ProN"
        if re.search("Gothic|Goth|HiraKaku|HiraginoSans|KakuGo|Sans(CJK|JP)|HanSans", name):
            return "Hiragino Sans W6" if bold else "Hiragino Sans W3"
        if re.search("Sans|Helvet|Arial|CMSS|SFSS|Gill|Fira|Lato", name):
            return "Arial"
        return "Times New Roman"

    def warnings(self):
        """Typefaces that other machines, or this one, will have to replace."""
        swapped = sorted(
            {f"{name} → {face.family}" for (name, *_), face in self.faces.items() if face.used and not face.exact}
        )
        if swapped:
            yield "代わりの書体を使用: " + "、".join(swapped)

    # ---- embedding ------------------------------------------------------
    def attach(self, deck, charset="common"):
        """Write every used embeddable face into the presentation part."""
        groups = {}
        for face in self.faces.values():
            if face.embeddable and face.used:
                slot = {(0, 0): "regular", (1, 0): "bold", (0, 1): "italic", (1, 1): "boldItalic"}[
                    int(face.bold), int(face.italic)
                ]
                groups.setdefault(typeface(face), {}).setdefault(slot, []).append(face)
        jobs = []
        for family, slots in groups.items():
            for slot, faces in slots.items():
                face = faces[0]
                used = set().union(*(f.used for f in faces))
                if face.source:
                    data = self.rebuild(face, faces, family, slot)
                    jobs.append((family, slot, data))
                else:
                    jobs.append((family, slot, (face.file, face.index, family, slot, frozenset(used), charset, face.kind)))
        pending = [job[2] for job in jobs if isinstance(job[2], tuple)]
        results = {}
        if pending:
            if len(pending) > 1:
                with ProcessPoolExecutor(min(4, os.cpu_count() or 1, len(pending))) as pool:
                    results = dict(zip(pending, pool.map(converted, pending)))
            else:
                results = {pending[0]: converted(pending[0])}
        root = deck.part._element
        listing = ET.Element(q("embeddedFontLst"))
        entries, total = {}, 0
        for number, (family, slot, job) in enumerate(jobs, 1):
            data = results.get(job) if isinstance(job, tuple) else job
            if not data:
                continue
            total += len(data)
            part = Part(
                PackURI(f"/ppt/fonts/font{number}.fntdata"), "application/x-fontdata", deck.part.package, data
            )
            if family not in entries:
                entries[family] = add(listing, "embeddedFont")
                add(entries[family], "font", typeface=family)
            add(entries[family], slot, **{"r:id": deck.part.relate_to(part, RT_FONT)})
        for entry in entries.values():
            order = ["font", "regular", "bold", "italic", "boldItalic"]
            entry[:] = sorted(entry, key=lambda e: order.index(ET.QName(e).localname))
        if len(listing):
            root.find(q("notesSz")).addnext(listing)
            root.set("embedTrueTypeFonts", "1")
            root.set("saveSubsetFonts", "1")
        return {"faces": sum(len(e) - 1 for e in entries.values()), "bytes": total}

    def rebuild(self, face, faces, family, slot):
        """A small TrueType font from the glyph outlines stored in the PDF."""
        glyphs = {char: found for f in faces for char, found in f.glyphs.items() if f.source}
        order = [".notdef", "space"]
        shapes = {name: TTGlyphPen(None).glyph() for name in order}
        cmap, metrics = {32: "space", ord(INDENTS[0]): "space"}, {".notdef": (500, 0), "space": (round(face.width(" ") * 1000), 0)}
        for char, (source, gid) in sorted(glyphs.items(), key=lambda item: item[0]):
            if len(char) != 1 or char == " ":
                continue
            label = f"u{ord(char):05X}"
            pen = TTGlyphPen(None)
            path = source if gid is None else self.shape(source, gid)
            if path is not None:
                path = path.transform(1000, 0, 0, 1000, 0, 10 * lift(face.kind))
                target = Cu2QuPen(pen, max_err=0.6, reverse_direction=True)
                try:
                    path.draw(target)
                except (ValueError, AssertionError):
                    pen = TTGlyphPen(None)
            order.append(label)
            shapes[label] = pen.glyph()
            cmap[ord(char)] = label
            if face.kind == "TeX" and char == "\\":
                cmap[0xA5] = label
            metrics[label] = (round(face.width(char) * 1000), 0)
        build = FontBuilder(1000, isTTF=True)
        build.setupGlyphOrder(order)
        build.setupCharacterMap(cmap)
        build.setupGlyf(shapes)
        glyf = build.font["glyf"]
        build.setupHorizontalMetrics({g: (w, getattr(glyf[g], "xMin", 0)) for g, (w, _) in metrics.items()})
        build.setupHorizontalHeader(ascent=880, descent=-240)
        build.setupNameTable(dict(familyName=family, styleName=STYLE[slot]))
        build.setupOS2(
            sTypoAscender=880, sTypoDescender=-240, usWinAscent=1000, usWinDescent=300,
            usWeightClass=700 if "bold" in slot else 400,
        )  # fmt: skip
        build.setupPost()
        return eot(finish(build.font, family, slot))


STYLE = {"regular": "Regular", "bold": "Bold", "italic": "Italic", "boldItalic": "Bold Italic"}


# Features that exchange one letter for another at the author's wish. Those for
# vertical text, languages and joined letters are left out.
FEATURES = re.compile(
    r"lnum|onum|tnum|pnum|zero|smcp|c2sc|pcap|c2pc|unic|case|titl|swsh|cswh|salt|hist|sups|sinf|subs|ordn|numr|dnom|ss\d\d|cv\d\d"
    r"|jp\d\d|nlck|trad|expt|hojo|hkna|ruby|pwid|hwid|fwid|twid|qwid|ital"
)
FORMS = re.compile(r"[a-z][a-z0-9]{3}(?: [a-z][a-z0-9]{3})*")


def substitutions(font):
    """Feature → {glyph: the glyph it gives}, the well-known features first."""
    found = {}
    if "GSUB" not in font or not font["GSUB"].table.FeatureList:
        return found
    table = font["GSUB"].table
    for record in table.FeatureList.FeatureRecord:
        if not FEATURES.fullmatch(record.FeatureTag):
            continue
        swaps = found.setdefault(record.FeatureTag, {})
        for number in record.Feature.LookupListIndex:
            for sub in table.LookupList.Lookup[number].SubTable:
                sub = getattr(sub, "ExtSubTable", sub)
                if sub.LookupType == 1:
                    pairs = sub.mapping.items()
                elif sub.LookupType == 3:
                    pairs = ((a, others[0]) for a, others in sub.alternates.items() if others)
                else:
                    continue
                for a, b in pairs:
                    swaps.setdefault(a, b)
    letters = font.getBestCmap()
    if 0x2F in letters and 0x2044 in letters:
        found["frac"] = {letters[0x2F]: letters[0x2044]}  # in the font itself this depends on the digits
    order = FEATURES.pattern.split("|")
    return dict(sorted(found.items(), key=lambda item: order.index(item[0]) if item[0] in order else len(order)))


def chain(table, kind):
    """The exchanges of several features, one after the other."""
    result = {}
    for tag in kind.split():
        swaps = table.get(tag, {})
        result = {**swaps, **{a: swaps.get(b, b) for a, b in result.items()}}
    return result


def typeface(face):
    # PowerPoint takes "Name Vertical" for a style of an installed "Name".
    return f"{face.kind} {face.family}"[:31] if face.kind else face.family


def lift(kind):
    """Height of a bullet above the baseline, in hundredths of its size."""
    return int(kind.split()[1]) if kind.startswith("Bullet") else 0


def plain(char):
    """A mathematical letter as its alphabet and the ordinary letter."""
    if char == "ℎ":
        return "Math Italic", "h"
    if not 0x1D400 <= ord(char) <= 0x1D7FF:
        return "", char
    words = unicodedata.name(char, "").split()
    cut = next((i for i, w in enumerate(words) if w in ("CAPITAL", "SMALL", "DIGIT", "DOTLESS", "NABLA")), None)
    letter = unicodedata.normalize("NFKC", char)
    if cut is None or words[0] != "MATHEMATICAL" or len(letter) != 1:
        return "", char
    return " ".join(["Math", *(w.title() for w in words[1:cut])]), letter


@lru_cache(None)
def alphabet(kind):
    """Ordinary letter → code point in the mathematical alphabet."""
    found = {}
    for code in [0x210E, *range(0x1D400, 0x1D800)]:
        name, letter = plain(chr(code))
        if name == kind:
            found.setdefault(ord(letter), code)
    return found


def charset_of(kind, used):
    chars = {ord(c) for text in used for c in text}
    if kind == "used":
        return chars
    if kind == "ascii":
        return chars | set(range(0x20, 0x7F))
    chars |= set(range(0x20, 0x7F)) | set(range(0xA0, 0x180)) | set(range(0x2010, 0x2027)) | {0x20AC, 0x2122}
    if any(c >= 0x3000 for c in chars):
        chars |= set(range(0x3000, 0x3100)) | set(range(0xFF01, 0xFF60))
        # JIS X 0208 level 1: enough to retype ordinary Japanese.
        for row in range(0x30, 0x50):
            for cell in range(0x21, 0x7F):
                try:
                    chars.add(ord((b"\x1b$B" + bytes((row, cell)) + b"\x1b(B").decode("iso2022_jp")))
                except (UnicodeDecodeError, TypeError):
                    continue
    return chars


def converted(job):
    """Subset and convert one font. Cached, since a CJK font takes seconds."""
    path, index, family, slot, used, charset, kind = job
    charset = "used" if kind.startswith("Bullet") else "ascii" if kind and kind != "Vertical" and not FORMS.fullmatch(kind) else charset
    chars = sorted(charset_of(charset, used))
    stamp = os.stat(path)
    digest = hashlib.sha256(
        repr((REVISION, path, index, stamp.st_size, stamp.st_mtime_ns, family, slot, chars, kind)).encode()
    ).hexdigest()[:32]
    cache = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "saiku" / "fonts"
    target = cache / (digest + ".fntdata")
    try:
        return target.read_bytes()
    except OSError:
        pass
    try:
        data = eot(convert(path, index, family, slot, chars, kind))
    except (TTLibError, KeyError, ValueError, AssertionError, AttributeError, struct.error):
        return None
    try:
        cache.mkdir(parents=True, exist_ok=True)
        staging = target.with_suffix(f".{os.getpid()}")
        staging.write_bytes(data)
        staging.replace(target)
    except OSError:
        pass
    return data


def convert(path, index, family, slot, chars, kind=""):
    from fontTools import subset

    font = TTFont(path, fontNumber=index)
    options = subset.Options()
    options.layout_features = ["vert", "vrt2"]
    options.layout_scripts = ["*"]
    options.name_IDs = ["*"]
    options.notdef_outline = True
    options.glyph_names = False
    options.hinting = False
    options.prune_codepage_ranges = options.prune_unicode_ranges = False
    options.drop_tables += ["GPOS", "BASE", "DSIG", "MATH", "JSTF", "kern", "FFTM"]
    job = subset.Subsetter(options)
    letters = {0xA5: 0x5C} if kind == "TeX" else alphabet(kind) if kind.startswith("Math") else {}
    if kind.startswith("Bullet"):
        letters = {ord(b): ord(a) for a, b in EMOJI.items() if ord(b) in chars}
    if FORMS.fullmatch(kind):
        swaps = chain(substitutions(font), kind)
        for cmap in font["cmap"].tables:
            if cmap.isUnicode():
                cmap.cmap.update({code: swaps[name] for code, name in cmap.cmap.items() if name in swaps})
    job.populate(unicodes=set(chars) | set(letters.values()))
    job.subset(font)
    if kind == "Vertical":
        upright(font)
    if ord(INDENTS[0]) in chars and ord(INDENTS[0]) not in font.getBestCmap():
        letters = {**letters, ord(INDENTS[0]): 0x20}
    if letters:
        best = font.getBestCmap()
        swaps = {code: best[other] for code, other in letters.items() if other in best}
        for cmap in font["cmap"].tables:
            if cmap.isUnicode():
                cmap.cmap.update(swaps)
    if "glyf" not in font:
        truetype(font)
    if rise := lift(kind):
        for glyph in font["glyf"].glyphs.values():
            glyph.expand(font["glyf"])
            if glyph.numberOfContours > 0:
                glyph.coordinates.translate((0, round(rise / 100 * font["head"].unitsPerEm)))
                glyph.recalcBounds(font["glyf"])
    return finish(font, family, slot)


def upright(font):
    """PowerPoint for Mac ignores 'vert' except for two bundled fonts.

    Point the characters straight at their vertical forms. The text keeps its
    code points, and the substitution is idempotent on Windows.
    """
    if "GSUB" not in font:
        return
    table = font["GSUB"].table
    swaps = {}
    for tag in ("vrt2", "vert"):
        for record in table.FeatureList.FeatureRecord:
            if record.FeatureTag != tag:
                continue
            for number in record.Feature.LookupListIndex:
                for sub in table.LookupList.Lookup[number].SubTable:
                    sub = getattr(sub, "ExtSubTable", sub)
                    swaps.update(getattr(sub, "mapping", {}))
    for cmap in font["cmap"].tables:
        if hasattr(cmap, "cmap"):
            for code, glyph in cmap.cmap.items():
                if code >= 0x2010 and glyph in swaps:
                    cmap.cmap[code] = swaps[glyph]


def truetype(font):
    order = font.getGlyphOrder()
    source = font.getGlyphSet()
    error = font["head"].unitsPerEm / 1000
    glyphs = {}
    for name in order:
        pen = TTGlyphPen(source)
        source[name].draw(Cu2QuPen(pen, max_err=error, reverse_direction=True))
        glyphs[name] = pen.glyph()
    glyf = newTable("glyf")
    glyf.glyphOrder = order
    glyf.glyphs = glyphs
    font["loca"] = newTable("loca")
    font["glyf"] = glyf
    for tag in ("CFF ", "CFF2", "VORG"):
        if tag in font:
            del font[tag]
    maxp = font["maxp"]
    maxp.tableVersion = 0x00010000
    maxp.maxZones = 1
    for key in (
        "maxTwilightPoints maxStorage maxFunctionDefs maxInstructionDefs maxStackElements "
        "maxSizeOfInstructions maxComponentElements"
    ).split():
        setattr(maxp, key, 0)
    metrics = font["hmtx"]
    for name in order:
        glyphs[name].recalcBounds(glyf)
        metrics[name] = (metrics[name][0], getattr(glyphs[name], "xMin", 0))
    font["post"].formatType = 3.0
    font.sfntVersion = "\x00\x01\x00\x00"


def finish(font, family, slot):
    style = STYLE[slot]
    full = family if slot == "regular" else family + " " + style
    table = font["name"]
    table.names = []
    values = {
        1: family,
        2: style,
        3: full + "; saiku " + REVISION,
        4: full,
        5: "Version 1.0",
        6: re.sub(r"[^A-Za-z0-9-]", "", family) + "-" + style.replace(" ", ""),
    }
    for key, value in values.items():
        table.setName(value, key, 3, 1, 0x409)
        table.setName(value, key, 1, 0, 0)
    os2 = font["OS/2"]
    os2.fsType = 0
    os2.fsSelection &= ~0x61
    os2.fsSelection |= (0x20 if "bold" in slot else 0) | (0x01 if "talic" in slot else 0)
    if slot == "regular":
        os2.fsSelection |= 0x40
    font["head"].macStyle = int("bold" in slot) | 2 * int("talic" in slot)
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def eot(data):
    """Embedded OpenType without compression. This is what .fntdata contains."""
    font = TTFont(io.BytesIO(data))
    os2, table = font["OS/2"], font["name"]
    label = lambda i: (table.getDebugName(i) or "").encode("utf-16-le")
    p = os2.panose
    head = struct.pack("<III", len(data), 0x00020001, 0)
    head += bytes(
        [
            p.bFamilyType, p.bSerifStyle, p.bWeight, p.bProportion, p.bContrast,
            p.bStrokeVariation, p.bArmStyle, p.bLetterForm, p.bMidline, p.bXHeight,
        ]
    )  # fmt: skip
    head += struct.pack("<BBIHH", 1, os2.fsSelection & 1, os2.usWeightClass, 0, 0x504C)
    head += struct.pack(
        "<IIII", os2.ulUnicodeRange1, os2.ulUnicodeRange2, os2.ulUnicodeRange3, os2.ulUnicodeRange4
    )
    head += struct.pack("<II", getattr(os2, "ulCodePageRange1", 1), getattr(os2, "ulCodePageRange2", 0))
    head += struct.pack("<I", font["head"].checkSumAdjustment) + bytes(18)
    for i in (1, 2, 5, 4):
        head += struct.pack("<H", len(label(i))) + label(i) + bytes(2)
    head += struct.pack("<H", 0)
    return struct.pack("<I", len(head) + 4 + len(data)) + head + data
