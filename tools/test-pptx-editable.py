#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "pypdf>=5", "python-pptx>=1.0.2", "latex2mathml>=3.81", "mathml2omml==0.0.2", "regex>=2023.0", "pymupdf>=1.25", "skia-pathops>=0.8", "fonttools>=4.50", "numpy>=1.26", "pillow>=10"]
# ///
"""Export real documents with --editable and check what PowerPoint will offer.

uv run tools/test-pptx-editable.py [case ...]

Every case also checks that no part of a slide became a picture, that no
letter was lost, and that each line keeps its place and does not wrap anew.
"""

import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
import pymupdf
from fontTools.ttLib import TTFont
from saikupptx import connect, counters, exporter, fonts, importer
from saikupptx.charts import Planner
from saikupptx.common import NS, q
from saikupptx.notation import tex_math
from saikupptx.overlay_merge import counted, renumber
from saikupptx.overlay_page import Reader
from lxml import etree as ET
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation

C = "{http://schemas.openxmlformats.org/drawingml/2006/chart}"
TOOLS = Path(__file__).resolve().parent
TESTS = TOOLS.parent / "tests/pptx"


def letters(text):
    """Characters without the spelling that differs between fonts and formats."""
    text = unicodedata.normalize("NFKC", text)
    return Counter(c for c in text if c.isalnum())


def number_of(p):
    """The number that PowerPoint itself writes before the paragraph."""
    auto = p.find("a:pPr/a:buAutoNum", NS)
    if auto is None or not auto.get("type").startswith(("arabic", "circleNum")):
        return ""
    body = p.getparent().findall(q("a:p"))
    return str(counted(body)[body.index(p)])


def plain(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text) if c.isalnum())


def items(name):
    """(level, label, text) of every item in a source, as far as its first paragraph goes."""
    text = re.sub(r"(?<!\\)%.*", "", (TESTS / name).read_text())
    text = re.sub(r"\$[^$]*\$", " ", text)
    found, depth, open_ = [], 0, False
    for part in re.split(r"(\\(?:begin|end)\{\w+\*?\}|\\item\b|\n[ \t]*\n|\\par\b)", text):
        if part == r"\item":
            open_ = True
        elif part.startswith((r"\begin", r"\end")):
            if part[:-1].endswith(("{itemize", "{enumerate", "{description")):
                depth += 1 if part.startswith(r"\begin") else -1
            open_ = False
        elif open_ and part.strip():
            _, given, label, rest = re.fullmatch(r"\s*(<[^>]*>)?\s*(\[([^]]*)\])?(.*)", part, re.S).groups()
            words = re.sub(r"\\textcolor\{\w+\}|\\[A-Za-z]+(?:\[[^]]*\])?|\\\\", " ", rest)
            found.append((depth - 1, plain(label or "") if given else None, plain(words)))
            open_ = False
    return found


def shapes(tree):
    """Every shape once. Of two alternatives PowerPoint shows the first."""
    for node in tree:
        if node.tag == q("mc:AlternateContent"):
            yield from shapes(node.find(q("mc:Choice")))
        elif node.tag == q("grpSp"):
            yield node
            yield from shapes(node)
        elif node.tag in (q("sp"), q("cxnSp"), q("pic"), q("graphicFrame")):
            yield node


class Show:
    """What the audience sees of a slide after some clicks, by its timeline alone."""

    def __init__(self, slide, still=False):
        self.clicks = []
        line = None if still else slide._element.find(".//p:cTn[@nodeType='mainSeq']/p:childTnLst", NS)
        for click in line if line is not None else ():
            effects = [tn for tn in click.iter(q("p:cTn")) if tn.get("presetClass")]
            assert effects[0].get("nodeType") == "clickEffect"
            assert all(tn.get("nodeType") == "withEffect" for tn in effects[1:])
            self.clicks.append([(tn.get("presetClass"), *self.target(tn), tn) for tn in effects])
        # An object is there from the start unless the first thing it does is to enter.
        self.first = {}
        for kind, ident, span, _ in (effect for click in self.clicks for effect in click):
            if kind in ("entr", "exit"):
                self.first.setdefault((ident, span), kind == "exit")

    @staticmethod
    def target(tn):
        aim = tn.find(".//p:spTgt", NS)
        span = aim.find("p:txEl/p:pRg", NS)
        assert span is None or span.get("st") == span.get("end")
        if aim.find(q("p:bg")) is not None:
            return aim.get("spid"), "ground"
        return aim.get("spid"), None if span is None else int(span.get("st"))

    def after(self, count):
        """(who is there, colours, movements as a part of the slide)"""
        there, tones, moves = dict(self.first), {}, {}
        for kind, ident, span, tn in (effect for click in self.clicks[:count] for effect in click):
            if kind == "emph":
                tones[ident, span] = tn.find(".//p:to/a:srgbClr", NS).get("val")
            elif kind == "path":
                moves[ident, span] = [float(v) for v in re.findall(r"-?[\d.]+(?:e-?\d+)?", tn.find(".//p:animMotion", NS).get("path"))[-2:]]
            else:
                assert there[ident, span] != (kind == "entr"), "enters twice"
                there[ident, span] = kind == "entr"
        return there, tones, moves

    def leaves(self, tree, count):
        """(shape without group, paragraphs that show, their colours, movement)"""
        there, tones, moves = self.after(count)
        split = {ident for click in self.clicks for _, ident, span, _ in click if span is not None}

        def walk(nodes, move):
            for node in nodes:
                if node.tag == q("mc:AlternateContent"):
                    node = node.find(q("mc:Choice"))[0]
                prop = node.find("*/" + q("p:cNvPr"))
                if prop is None or not there.get((prop.get("id"), None), True):
                    continue
                here = moves.get((prop.get("id"), None), move)
                if prop.get("id") in split:
                    # PowerPoint does not move such a shape as a whole, but its paragraphs, and what is painted behind them.
                    assert (prop.get("id"), None) not in moves
                    ways = {(ident, span): way for (ident, span), way in moves.items() if ident == prop.get("id")}
                    if ways:
                        spots = [n for n, _ in enumerate(node.iter(q("a:p")))]
                        fills = [n for n in node.find("p:spPr", NS).iter(q("a:solidFill"), q("a:gradFill"))]
                        assert {span for _, span in ways} == {*spots, *(["ground"] if fills else [])}, ways
                        here = next(iter(ways.values()))
                        assert all(way == here for way in ways.values()), ways
                if node.tag == q("grpSp"):
                    yield from walk(node[2:], here)
                    continue
                paras = list(node.iter(q("a:p")))
                ident = prop.get("id")
                rows = [(n, p) for n, p in enumerate(paras) if there.get((ident, n), True)]
                yield node, [(p, tones.get((ident, n), tones.get((ident, None)))) for n, p in rows], here

        yield from walk(tree, (0, 0))


class Export:
    def __init__(self, name, folder, source=None, overlays="clicks"):
        source, deck = source or TESTS / (name + ".tex"), folder / (name + ".pptx")
        self.pdf = folder / (name + ".pdf")
        real = exporter.extract

        def extract(file, work, *args, **options):
            # Typeset once: keep the PDF that the slides are made of.
            result = real(file, work, *args, **options)
            if source.suffix == ".tex":
                shutil.copyfile(work / self.pdf.name, self.pdf)
            self.started = time.monotonic()
            return result

        exporter.extract = extract
        try:
            self.report = exporter.export(source, deck, width=1280, editable=True, overlays=overlays)
        finally:
            exporter.extract = real
        self.seconds = time.monotonic() - self.started
        self.path = deck
        self.deck = Presentation(deck)
        self.slides = list(self.deck.slides)
        # The design of the deck stands in the layouts.
        self.frames = [
            [n for n in shapes(s.slide_layout.shapes._spTree) if n.find(".//" + q("ph")) is None] for s in self.slides
        ]
        self.trees = [frame + list(shapes(s.shapes._spTree)) for frame, s in zip(self.frames, self.slides)]
        self.total = Counter()
        for page in self.report:
            self.total.update({k: v for k, v in page.items() if isinstance(v, int)})

    def tags(self, number, name):
        found = self.slides[number - 1]._element.iter(q(name))
        return [n for n in found if next(n.iterancestors(q("mc:Fallback")), None) is None]

    def texts(self, number):
        """Paragraphs of the slide, whatever object holds them."""
        result = []
        for shape in self.trees[number - 1]:
            if shape.tag != q("grpSp"):
                result += ["".join(t.text or "" for t in p.iter(q("a:t"))) for p in shape.iter(q("a:p"))]
        return [t for t in result if t.strip()]

    def charts(self, slide, leaves):
        frames = [node for node, *_ in leaves if node.find("a:graphic/a:graphicData/" + C + "chart", NS) is not None]
        return [Plot(self, self.slides[slide - 1], frame) for frame in frames]

    def words(self, slide, leaves):
        """All that is written on the slide after some clicks, with the numbers and words of its charts."""
        rows = [p for _, paras, _ in leaves for p, _ in paras]
        texts = ["".join(t.text or "" for t in p.iter(q("a:t"), q("m:t"))) for p in rows]
        return texts + [number_of(p) for p in rows] + [t for chart in self.charts(slide, leaves) for t in chart.texts()]

    def page(self, number):
        """The last page of the PDF that the slide stands for."""
        return max(entry["page"] for entry in self.report if entry["slide"] == number)

    def paragraphs(self):
        """[(level, kind of bullet, label before a tab, text)] of each slide."""
        result = []
        for tree in self.trees:
            rows = []
            for p in (p for shape in tree if shape.tag == q("sp") for p in shape.iter(q("a:p"))):
                props = p.find(q("a:pPr"))
                kinds = [n.tag for n in props if n.tag.split("}")[1] in ("buChar", "buBlip", "buAutoNum")]
                label, tab, text = "".join(t.text or "" for t in p.iter(q("a:t"))).rpartition("\t")
                rows.append((int(props.get("lvl", 0)), kinds[0] if kinds else None, plain(label) if tab else None, plain(text)))
            result.append(rows)
        return result

    def listed(self, source, times=1, skip=()):
        """Every item of the source is a paragraph of its own on its level, as often as it is typeset."""
        have, old = Counter(), (None, Counter())
        for title, rows in zip([*self.titles(), None], [*self.paragraphs(), []]):
            # The overlays of a frame count once.
            count = Counter((level, label if label else None, text) for level, _, label, text in rows)
            if title is not None and title == old[0]:
                old = title, old[1] | count
            else:
                have += old[1]
                old = title, count
        have += old[1]
        want = Counter()
        for level, label, text in items(source):
            want[level, label or None, text] += times
        assert sum(want.values()), source
        for (level, label, text), number in want.items():
            if text in skip or not text:
                continue
            found = sum(n for (l, b, t), n in have.items() if l == level and t == text and (label is None or b in (label, None)))
            assert found == number, (source, level, label, text, found, number, [k for k in have if text in k[2]])

    def titles(self):
        return [s.shapes.title.text_frame.text if s.shapes.title is not None else None for s in self.slides]

    def common(self, pictures=0):
        bad = [w for page in self.report for w in page["warnings"]]
        assert not bad, bad[:5]
        assert self.total["pictures"] == pictures, self.total
        with ZipFile(self.path) as package:
            stored = [name for name in package.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)]
        assert len(stored) == len(self.slides), "a slide that is not shown was stored"
        for number, slide in enumerate(self.slides, 1):
            ids = [e.get("id") for e in slide._element.iter(q("cNvPr")) if next(e.iterancestors(q("mc:Fallback")), None) is None]
            assert len(ids) == len(set(ids)), f"slide {number}: duplicate shape id"
            targets = {e.get("spid") for e in slide._element.iter(q("spTgt"))}
            assert targets <= set(ids), f"slide {number}: animation without an object"
            for group in slide._element.iter(q("grpSp")):
                assert group.find(".//" + q("a:tbl")) is None, "PowerPoint cannot group tables"
                assert group.find(".//" + q("ph")) is None, "PowerPoint cannot group placeholders"
        # The numbers of DrawingML are whole. PowerPoint offers to repair a file with "1700.0".
        for sheet in (*self.slides, *self.deck.slide_layouts, *self.deck.slide_masters):
            for node in sheet._element.iter(q("a:*"), q("p:*")):
                broken = {k: v for k, v in node.attrib.items() if k not in ("name", "descr") and re.fullmatch(r"-?\d+\.\d*", v)}
                assert not broken, (sheet.name, node.tag, broken)

    def steps(self):
        """(page, number of its slide, visible leaves of the slide) for each page of the PDF."""
        for entry in self.report:
            slide = self.slides[entry["slide"] - 1]
            # The animations of saiku itself are on slides with one page.
            show = Show(slide, sum(other["slide"] == entry["slide"] for other in self.report) == 1)
            layout = [(n, [(p, None) for p in n.iter(q("a:p"))], (0, 0)) for n in self.frames[entry["slide"] - 1] if n.tag != q("grpSp")]
            leaves = show.leaves(slide.shapes._spTree, entry["click"])
            yield entry["page"], entry["slide"], [*layout, *leaves]

    def complete(self):
        """All letters of the page are text, apart from formulas and drawn glyphs."""
        with pymupdf.open(self.pdf) as doc:
            assert len(doc) == len(self.report) and max(r["slide"] for r in self.report) == len(self.slides)
            for number, slide, leaves in self.steps():
                want, have = letters(doc[number - 1].get_text()), letters(" ".join(self.words(slide, leaves)))
                lost = sum((want - have).values())
                assert lost <= 0.02 * sum(want.values()), (number, want - have)


class Plot:
    """A chart as PowerPoint reads it: its texts, its workbook, and where its data come to stand."""

    def __init__(self, export, slide, frame):
        part = slide.part.related_part(frame.find(".//" + C + "chart").get(q("r:id")))
        self.root, self.part = ET.fromstring(part.blob), part
        size = export.deck.slide_width, export.deck.slide_height
        with pymupdf.open(export.pdf) as doc:
            page = doc[0].rect
        xf = frame.find(q("p:xfrm"))
        place = [int(xf.find(q("a:off")).get(k)) for k in "xy"]
        place += [int(xf.find(q("a:ext")).get("c" + k)) for k in "xy"]
        x, y, w, h = (v / size[i % 2] * page[2 + i % 2] for i, v in enumerate(place))
        self.frame = x, y, x + w, y + h
        layout = self.root.find(f".//{C}plotArea/{C}layout/{C}manualLayout")
        assert layout.find(C + "layoutTarget").get("val") == "inner"
        a, b, c, d = (float(layout.find(C + k).get("val")) for k in "xywh")
        self.area = x + a * w, y + b * h, x + (a + c) * w, y + (b + d) * h
        self.kinds = [k for k in self.root.find(f".//{C}plotArea") if k.find(C + "ser") is not None]
        axes = [a for a in self.root.iter(C + "catAx", C + "valAx")]
        self.axes = {self.get(a, "axId"): a for a in axes}

    @staticmethod
    def get(node, path, default=None):
        found = node.find("/".join(C + k for k in path.split("/")))
        return default if found is None else found.get("val")

    @staticmethod
    def column(node, tag):
        """Rows of a series, from the values that are stored for it."""
        data = node.find(f"{C}{tag}")
        cache = next(data.iter(C + "numCache", C + "strCache"))
        rows = [None] * int(cache.find(C + "ptCount").get("val"))
        for point in cache.iter(C + "pt"):
            text = point.find(C + "v").text
            rows[int(point.get("idx"))] = float(text) if cache.tag == C + "numCache" else text
        return rows

    def names(self):
        return [k.tag.removeprefix(C) for k in self.kinds]

    def series(self):
        """Name, categories or x, and values of every series."""
        across, along = ("xVal", "yVal") if self.kinds[0].tag == C + "scatterChart" else ("cat", "val")
        return [
            (self.column(s, "tx")[0], self.column(s, across), self.column(s, along))
            for kind in self.kinds
            for s in kind.iter(C + "ser")
        ]

    def limits(self, axis):
        return tuple(float(self.get(axis, "scaling/" + k, "nan")) for k in ("min", "max"))

    def sheet(self):
        """The workbook: address → content."""
        with ZipFile(io.BytesIO(self.part.chart_workbook.xlsx_part.blob)) as book:
            words = ["".join(t.itertext()) for t in ET.fromstring(book.read("xl/sharedStrings.xml"))]
            page = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
        result = {}
        for cell in page.iter("{*}c"):
            text = cell.find("{*}v").text
            result[cell.get("r")] = words[int(text)] if cell.get("t") == "s" else float(text)
        return result

    def linked(self):
        """Every stored value is in the cell that its formula names."""
        cells = self.sheet()
        for ref in self.root.iter(C + "numRef", C + "strRef"):
            column, row = re.match(r"Sheet1!\$([A-Z]+)\$(\d+)", ref.find(C + "f").text).groups()
            for point in ref.iter(C + "pt"):
                text, cell = point.find(C + "v").text, cells[f"{column}{int(row) + int(point.get('idx'))}"]
                assert (text == cell) if isinstance(cell, str) else abs(float(text) - cell) < 1e-9, (text, cell)

    def texts(self):
        """Words and numbers that the chart shows."""

        def written(code, value):
            code = code.split(";")[-1 if value < 0 and ";" in code else 0]
            words = re.findall('"([^"]*)"', code)
            digits = re.sub('"[^"]*"', "", code)
            text = f"{abs(value):.{len(digits.partition('.')[2])}f}" if "0" in digits else f"{abs(value):g}"
            return text + "".join(words)

        result = ["".join(t.itertext()) for t in self.root.iter(q("a:t"))]
        for axis in self.axes.values():
            if self.get(axis, "tickLblPos") == "none" or self.get(axis, "delete") == "1":
                continue
            if axis.tag == C + "catAx":
                skip = int(self.get(axis, "tickLblSkip", 1))
                result += [k for k in self.series()[0][1][::skip] if k]
                continue
            low, high = self.limits(axis)
            step, code = float(self.get(axis, "majorUnit")), axis.find(C + "numFmt").get("formatCode")
            result += [written(code, low + i * step) for i in range(int((high - low) / step + 1.001))]
        if self.root.find(f".//{C}legend") is not None:
            result += [name for name, *_ in self.series()]
        for kind in self.kinds:
            for one in kind.iter(C + "ser"):
                if (label := one.find(C + "dLbls")) is not None:
                    code = label.find(C + "numFmt").get("formatCode")
                    result += [written(code, v) for v in self.column(one, "val") if v is not None]
        return result

    def spots(self):
        """Corners of the bars and points of the lines, in the units of the PDF."""

        def scale(axis, value):
            low, high = self.limits(axis)
            if base := self.get(axis, "scaling/logBase"):
                low, high, value = (math.log(v, float(base)) for v in (low, high, value))
            return turned(axis, (value - low) / (high - low))

        def turned(axis, part):
            return 1 - part if self.get(axis, "scaling/orientation") == "maxMin" else part

        l, t, r, b = self.area
        result, angle = [], math.radians(90)
        if self.names() == ["pieChart"]:
            angle -= math.radians(int(self.get(self.kinds[0], "firstSliceAng")))
            for value in (values := self.series()[0][2]):
                result.append(((l + r) / 2 + (r - l) / 2 * math.cos(angle), (t + b) / 2 - (b - t) / 2 * math.sin(angle)))
                angle -= math.radians(360 * value / sum(values))
            return result
        for kind in self.kinds:
            first, second = (self.axes[k.get("val")] for k in kind.findall(C + "axId"))
            every = kind.findall(C + "ser")
            lying, stacked = self.get(kind, "barDir") == "bar", self.get(kind, "grouping") == "stacked"
            done = Counter()
            for n, one in enumerate(every):
                if kind.tag == C + "scatterChart":
                    for x, y in zip(self.column(one, "xVal"), self.column(one, "yVal")):
                        if None not in (x, y):
                            result.append((l + (r - l) * scale(first, x), b - (b - t) * scale(second, y)))
                    continue
                values = self.column(one, "val")
                between = self.get(second, "crossBetween") == "between"
                for i, value in enumerate(values):
                    if value is None:
                        continue
                    low, done[i] = done[i] if stacked else 0, value + (done[i] if stacked else 0)
                    heights = [scale(second, v) for v in (low, done[i])]
                    if kind.tag != C + "barChart":
                        place = (i + 0.5) / len(values) if between else i / (len(values) - 1)
                        result.append((l + (r - l) * place, b - (b - t) * heights[1]))
                        continue
                    gap, over = (int(self.get(kind, k)) / 100 for k in ("gapWidth", "overlap"))
                    count = 1 if stacked else len(every)
                    wide = 1 / (count - (count - 1) * over + gap) / len(values)
                    start = i / len(values) + wide * (gap / 2 + (0 if stacked else n * (1 - over)))
                    for part in (turned(first, start), turned(first, start + wide)):
                        for height in heights:
                            spot = (height, part) if lying else (part, height)
                            result.append((l + (r - l) * spot[0], b - (b - t) * spot[1]))
        return result


def columns(folder):
    x = Export("columns", folder)
    x.common()
    x.complete()
    x.listed("columns.tex")
    titles = [s.shapes.title.text_frame.text for s in x.slides if s.shapes.title is not None]
    assert titles[1:] == ["2 段組み", "3 段組み", "multicols", "表", "式と文", "下線と書体"], titles
    # A column of running text is one box whose paragraphs wrap by themselves.
    boxes = [s for s in x.trees[1] if len("".join(t.text or "" for t in s.iter(q("a:t")))) > 200]
    assert len(boxes) == 1 and len(boxes[0].findall(".//a:p", NS)) == 2
    assert boxes[0].find(".//a:bodyPr", NS).get("wrap") == "square" and boxes[0].find(".//a:br", NS) is None
    text = x.texts(2)
    assert any("折り返しのある長い項目は、二行目以降の字下げも保ったまま一つの段落にする" in t for t in text)
    # Items stay together with their indents. The shaded balls of the theme are drawings.
    items = next(s for s in x.trees[1] if "第一の項目" in "".join(t.text or "" for t in s.iter(q("a:t"))))
    margins = [int(p.get("marL")) for p in items.iter(q("a:pPr"))]
    assert len(margins) == 7 and margins[2] == margins[3] > margins[0] == margins[1] == margins[4], margins
    aligns = {p.get("algn") for p in x.tags(3, "a:pPr")}
    assert {"l", "ctr", "r"} <= aligns
    # Tables, equations, links, notes, sections and the slide number are native.
    assert x.total["tables"] == 2
    ruled = x.tags(5, "a:tbl")[1]
    assert len(ruled.findall(q("a:tr"))) == 3 and len(ruled.findall("a:tblGrid/a:gridCol", NS)) == 3
    assert "二行になる長い説明文を入れたセル" in x.texts(5)
    assert len(x.tags(6, "m:oMath")) == 2 and x.tags(6, "m:nary") and x.tags(6, "m:rad")
    rels = x.slides[5].part.rels.values()
    assert any(r.is_external and r.target_ref == "https://example.com/" for r in rels)
    assert any(r.reltype.endswith("/slide") for r in rels)
    assert x.slides[1].notes_slide.notes_text_frame.text == "ここで二つの段の役割を説明する。\n次に箇条書きへ進む。"
    names = re.findall(rb'section name="([^"]*)"', x.deck.part.blob)
    assert [n.decode() for n in names] == ["段組み", "表と式", "結び"], names
    assert all(sum(len(s.findall(".//a:fld", NS)) for s in tree if s.tag == q("sp")) == 1 for tree in x.trees)
    # One design. Slides with one and with two running texts have places for them.
    assert x.total["layouts"] == 1 and all(s.slide_layout.name.startswith("資料のデザイン 1") for s in x.slides[1:])
    bodies(x, {2: 2, 3: 0, 4: 0, 5: 0})


def ornate(folder):
    x = Export("ornate", folder)
    x.common()
    x.complete()
    # Shadings are gradients, drawings are groups, and rotated words are turned text.
    assert len(x.tags(1, "a:gradFill")) >= 2 and len(x.tags(2, "a:gradFill")) >= 4
    # PowerPoint blends colours brighter than PDF. Red to blue needs stops in between.
    ramp = [[c.get("val") for c in g.iter(q("a:srgbClr"))] for g in x.tags(2, "a:gradFill")]
    assert any(len(r) > 4 and r[0].startswith("F") and r[-1].endswith("FF") for r in ramp), ramp
    assert all(any(s.tag == q("grpSp") for s in tree) for tree in x.trees)
    turned = [n for n in x.tags(2, "a:xfrm") if n.get("rot")]
    assert any(abs(int(n.get("rot")) / 60000 - 330) < 0.5 for n in turned)
    assert "回転した文字 30°" in x.texts(2)
    assert len(x.tags(3, "a:custGeom")) + len(x.tags(3, "a:prstGeom")) > 20
    # The frame of the theorem holds one paragraph, not one box per line.
    assert any(t.startswith("飾りのある枠") and t.endswith("separate objects.") for t in x.texts(1))


def craft(folder):
    """Shades made of pieces, turned shades, letters as a window, forms of letters."""
    x = Export("craft", folder)
    x.common()
    # PowerPoint turns a shade together with its shape. On the page the colours run as in TeX.
    found = {}
    for node in shapes(x.slides[0].shapes._spTree):
        shade = node.find("p:spPr/a:gradFill", NS)
        if shade is not None:
            line, rot = shade.find(q("a:lin")), int(node.find("p:spPr/a:xfrm", NS).get("rot", 0)) / 60000
            marks = [(int(g.get("pos")), g[0].get("val")) for g in shade.iter(q("a:gs"))]
            found[round(rot)] = line is not None and round((int(line.get("ang")) / 60000 + rot) % 360), marks[0][1], marks[-1][1]
    near = lambda a, b: max(abs(p - q) for p, q in zip(bytes.fromhex(a), bytes.fromhex(b))) <= 12
    want = {330: (30 - 30, "FF0000", "0000FF"), 40: (90, "FF0000", "0000FF"), 335: (0, "FFFF00", "008000"), 315: (False, "FFFFFF", "FF8000")}
    assert found.keys() == want.keys(), found
    for turn, (way, first, last) in want.items():
        assert found[turn][0] == way and near(found[turn][1], first) and near(found[turn][2], last), (turn, found[turn])
    # The strips are one shade and the ring is one shape. Cells of data stay apart.
    drawn_ = [n for n in shapes(x.slides[1].shapes._spTree) if n.tag == q("sp") and n.find("p:txBody//a:t", NS) is None]
    assert len(drawn_) == 2 + 8 + 10, len(drawn_)
    shade = drawn_[0].find("p:spPr/a:gradFill", NS)
    assert shade is not None and near(next(shade.iter(q("a:srgbClr"))).get("val"), "0000FF")
    ring = drawn_[1].find("p:spPr", NS)
    assert ring.find("a:solidFill/a:srgbClr", NS).get("val") == "008080" and len(list(ring.iter(q("a:moveTo")))) == 2
    # The size of a font does not depend on its units, and features choose the letters.
    looks = {}
    for run in x.slides[2]._element.iter(q("a:r")):
        looks.setdefault(run.find("a:rPr/a:latin", NS).get("typeface"), []).append((run.findtext(q("a:t")), int(run.find(q("a:rPr")).get("sz"))))
    names = {"Playfair Display": "Saiku 1234", "lnum Playfair Display": "Saiku 1234", "smcp Playfair Display": "Saiku", "onum Source Sans 3": "Year 0123456789"}
    names |= {"numr Source Sans 3": "1", "frac Source Sans 3": "/", "dnom Source Sans 3": "2"}
    for name, text in names.items():
        assert "".join(t for t, _ in looks[name]) == text, (name, looks)
        assert all(abs(size - looks["onum Source Sans 3"][0][1]) <= 6 for _, size in looks[name]), looks
    for name, old in (("lnum Playfair Display", False), ("onum Source Sans 3", True)):
        font = embedded(x, name)
        glyphs, table = font.getBestCmap(), font["glyf"]
        assert (table[glyphs[ord("3")]].yMin < -0.05 * font["head"].unitsPerEm) == old, name
    font = embedded(x, "smcp Playfair Display")
    heights = [font["glyf"][font.getBestCmap()[ord(c)]].yMax for c in "ax"]
    assert max(heights) - min(heights) < 0.03 * font["head"].unitsPerEm, heights
    # Spaces that the author wrote, and one shape for the letters of the window
    math = ["".join(t.text for t in m.iter(q("m:t"))) for m in x.tags(3, "m:oMath")]
    assert math[:2] == ["n=3,\u2002m=6", "n=4,\u2003\u2003m=4"], math
    window = [n for n in shapes(x.slides[2].shapes._spTree) if n.find("p:spPr/a:solidFill/a:srgbClr[@val='FF0000']", NS) is not None]
    assert len(window) == 1 and len(list(window[0].iter(q("a:moveTo")))) == 6, len(window)
    # Letters of a mathematical alphabet keep the space of their font.
    plain_ = fonts.Face("Some Math", file="some.otf", embeddable=True, widths={" ": 0.25, "a": 0.5, "\U0001d44e": 0.53})
    with pymupdf.open(x.pdf) as doc:
        dressed = fonts.Fonts(doc).dress(plain_, "Math Italic")
    assert (dressed.width(" "), dressed.width("a")) == (0.25, 0.53)


def vertical(folder):
    x = Export("vertical", folder)
    x.common()
    x.complete()
    upright = [b for b in x.tags(1, "a:bodyPr") if b.get("vert") == "eaVert"]
    assert len(upright) == 1
    text = ["".join(t.text for t in p.iter(q("a:t"))) for p in upright[0].getparent().iter(q("a:p"))]
    assert text[0].startswith("春はあけぼの。") and text[1].startswith("夏は夜。")
    turns = sorted(round(int(n.get("rot", 0)) / 60000) for n in x.tags(1, "a:xfrm") if n.get("rot"))
    assert turns == [90, 270, 345], turns


def flashy(folder):
    x = Export("flashy", folder)
    x.common()
    x.complete()
    x.listed("flashy.tex")
    assert x.total["events"] == 14, x.total
    assert all(s._element.find(".//p:timing", NS) is not None for s in x.slides[:2])
    assert x.tags(2, "p:animMotion") and x.tags(2, "p:animRot")
    # PowerPoint never shows the exit of an object whose entrance holds its filter.
    clocks = [n.find("p:cBhvr/p:cTn", NS) for i in (1, 2) for n in x.tags(i, "p:animEffect")]
    assert clocks and not [c for c in clocks if c.get("fill")]
    # The three steps of a list are one slide with two clicks.
    assert len(x.slides) == len(x.report) - 2 and len(x.tags(3, "a:buChar")) == 3
    assert [[e[0] for e in click] for click in Show(x.slides[2]).clicks] == [["entr"], ["entr"]]
    # What moves as one is one object named for Morph, and can still be edited inside.
    names = {n.get("name"): n for n in x.tags(1, "p:cNvPr")}
    frame = names["!!box"].getparent().getparent()
    assert frame.tag == q("grpSp") and "枠と文章を一つの動きにまとめる。" in "".join(t.text for t in frame.iter(q("a:t")))
    assert len([n for n in names if n.startswith("!!gem")]) == 8
    assert sum(b"morph" in ET.tostring(s._element) for s in x.slides) >= 1


def classic(folder):
    # The same deck through pdfLaTeX (Type 1 fonts, no structure) and from its source.
    subprocess.run(
        ["latexmk", "-pdf", "-interaction=batchmode", "-outdir=" + str(folder), TESTS / "classic.tex"],
        check=True, capture_output=True,
    )  # fmt: skip
    plain = Export("classic", folder, folder / "classic.pdf")
    rich = Export("classic", folder)
    for x in (plain, rich):
        x.common()
        x.complete()
        assert x.titles() == ["Classic pdfLATEX deck", "Lists and blocks", "Table and figure"], x.titles()
        x.listed("classic.tex")
        assert "Second — item with “quotes” and fi ffl ligatures" in x.texts(2), x.texts(2)
        assert "First item with red and bold text that is long enough to wrap onto a second line of the frame" in x.texts(2)
        # Header, footer and navigation bar are changed once for the whole deck.
        frame = x.slides[1].slide_layout
        assert x.total["layouts"] == 1 and all(s.slide_layout.name.startswith("資料のデザイン 1") for s in x.slides)
        bodies(x, {1: 0, 2: 1, 3: 0})
        shared = [e for s in frame.shapes for e in shapes([s._element]) if not s.is_placeholder]
        assert len(shared) > 8 and "2026-12-22" in ["".join(t.text for t in e.iter(q("a:t"))) for e in shared]
        assert frame._element.find(".//" + q("a:fld") + "[@type='slidenum']/../..") is not None
        assert next(s for s in frame.placeholders if s.placeholder_format.type == 1).width > 0.9 * x.deck.slide_width
    assert rich.total["tables"] == 1 and rich.total["equations"] == 3, rich.total
    # \tfrac stays small in a display.
    assert [n.get(q("m:val")) for n in rich.tags(3, "m:argSz")] == ["-1", "-1"]


def large(folder):
    x = Export("large", folder)
    x.common()
    x.listed("large.tex", 60)
    assert len(x.slides) == 240 and x.total["tables"] == 60
    assert all(s.shapes.title is not None for s in x.slides)
    names = re.findall(rb'section name="([^"]*)"', x.deck.part.blob)
    assert len(names) == 10
    assert all(sum(len(s.findall(".//a:fld", NS)) for s in tree if s.tag == q("sp")) == 1 for tree in x.trees)
    assert x.total["layouts"] >= 1
    assert x.path.stat().st_size < 12e6, x.path.stat().st_size
    print(f"  240 slides in {x.seconds:.0f} s, {x.path.stat().st_size / 1e6:.1f} MB")


def formulas(folder):
    """The same formulas in TeX's own fonts and in an OpenType mathematics font."""
    for name in ("math-cm", "math-unicode"):
        x = Export(name, folder)
        x.common()
        assert [len(x.tags(n, "m:oMath")) for n in (1, 2)] == [6, 4], name
        for kind, count in (("nary", 3), ("rad", 2), ("f", 4), ("limLow", 1), ("d", 2)):
            assert len(x.tags(1, "m:" + kind)) >= count, (name, kind)
        for kind in ("m", "acc", "groupChr", "phant", "d", "nary", "func"):
            assert x.tags(2, "m:" + kind), (name, kind)
        # A formula inside a sentence is part of the paragraph and keeps its small operators.
        words = next(p for p in x.tags(1, "a:p") if "in a sentence" in "".join(t.text or "" for t in p.iter(q("a:t"))))
        order = ["m" if n.tag == q("a14:m") else n.findtext(q("a:t")).strip() for n in words if n.tag in (q("a:r"), q("a14:m"))]
        assert [o for o in order if o] == ["Inline", "m", "and", "m", "in a sentence."], order
        assert len(x.tags(1, "m:oMathPara")) == 4, name
        notes = [s.notes_slide.notes_text_frame.text if s.has_notes_slide else "" for s in x.slides]
        assert notes[0].endswith("A note written after the frame.") and notes[1].count("•") == 2
        # The two steps of the last frame are one slide, and so are their notes.
        assert len(notes) == 3 and notes[2] == "Only on the second step."


def lists(folder):
    """Painted labels: shaded balls, squares, and the dots, dashes and two-digit numbers of a look."""
    for name, kind, count in (("lists-madrid", "buBlip", 29), ("lists-berlin", "buChar", 31), ("lists-ivory", "buChar", 31)):
        x = Export(name, folder)
        x.common()
        x.listed("lists-body.tex")
        rows = x.paragraphs()
        kinds = {t: (k or "").split("}")[-1] for page in rows for _, k, _, t in page}
        assert list(kinds.values()).count(kind) == count, (name, kinds)
        # A formula, more paragraphs, a line broken by hand and words for a label.
        long = [p for p in x.tags(2, "a:p") if p.find("a:pPr", NS).get("marL") != "0"]
        texts = [plain("".join(t.text or "" for t in p.iter(q("a:t")))) for p in long]
        assert texts[2:] == ["Aformulainthemiddleandattheend", "Secondparagraphofthethirditem", "", "Brokenherebyhand"], texts
        assert len(long[2].findall(q("a14:m"))) == 2 and len(long[4].findall(q("a14:m"))) == 1
        assert long[5].find(q("a:br")) is not None and long[3].find("a:pPr/a:buNone", NS) is not None
        edge = {int(p.find("a:pPr", NS).get("marL")) for p in long}
        assert max(edge) - min(edge) < 3000, edge
        term = next(p for p in x.tags(3, "a:p") if "The meaning" in "".join(t.text or "" for t in p.iter(q("a:t"))))
        props = term.find("a:pPr", NS)
        assert props.find("a:tabLst/a:tab", NS).get("pos") == props.get("marL") and int(props.get("indent")) < 0
        # Nothing of a painted bullet is left beside the text.
        for number in (2, 4, 6, 8, 11):
            slide = x.slides[number - 1]
            texts = [frame(n) for n in holders(slide).values()]
            small = [b for n in slide._element.iter(q("sp"), q("pic")) if (b := frame(n)) and max(b[2] - b[0], b[3] - b[1]) < 200000]
            marks = [b for b in small if any(t[0] - 9e5 < b[0] < t[2] and t[1] < (b[1] + b[3]) / 2 < t[3] for t in texts)]
            assert texts and not marks, (name, number, marks)
        for number in (1, 2, 6, 11) if name == "lists-ivory" else (1, 2, 6, 8, 11):
            position(x, number)
        # The blocks of ivory have no frame, so what they hold is running text.
        bodies(x, {1: 1, 2: 1, 3: 1, 4: 2, 5: int(name == "lists-ivory"), 6: 1, 7: 1, 8: 1, 9: 1, 10: 1})
        assert sentences(holders(x.slides[9])[1]) == FRAMED and backed(x, 10) == ["framed"] * 2, name
        # One numbering for each list: a new item changes the numbers behind it.
        numbers = [(n.getparent().get("lvl", "0"), n.get("type"), n.get("startAt")) for n in x.tags(9, "a:buAutoNum")]
        main, inner = ("0", "arabicPeriod", None), ("1", "alphaLcParenBoth", None)
        assert numbers == [main, main, inner, inner, main], (name, numbers)
        numerals(x, name != "lists-ivory")  # its own numbers are "01" without any shape
    # The page alone tells as much, but for formulas and lines broken by hand.
    x = Export("lists-madrid", folder, folder / "lists-madrid.pdf")
    x.common()
    x.listed("lists-body.tex", skip=("Aformulainthemiddleandattheend", "Brokenherebyhand"))
    bodies(x, {4: 2, 5: 0, 6: 1, 7: 1, 8: 1, 9: 1, 10: 1})
    numerals(x, True)
    position(x, 11)
    taken_back(folder, x)
    # The other type of numbering has one character for each number up to 9. What goes beyond stays painted.
    known = counters.SCHEME, counters.FIRST, counters.LAST
    try:
        counters.SCHEME = "arabicPlain"
        counters.FIRST, counters.LAST = counters.SCHEMES[counters.SCHEME]
        y = Export("digits", folder, shutil.copy(folder / "lists-madrid.pdf", folder / "digits.pdf"))
    finally:
        counters.SCHEME, counters.FIRST, counters.LAST = known
    assert [n.get("type") for n in y.tags(8, "a:buAutoNum")] == ["arabicPlain"] * 5
    assert [n for p in y.tags(11, "a:p") if (n := number_of(p))] == ["1", "1", "2", "2", "1"], y.texts(11)
    assert {"1", "9", "10", "12"} <= set(y.texts(11)), y.texts(11)
    position(y, 8)


def numerals(x, main):
    """Numbers on a shape are one numbering for each list, and nothing of them is left on the slide."""
    kind = counters.SCHEME
    for number, wanted in ((8, [("0", None)] * 2 + [("1", None)] * 2 + [("0", None)] if main else []), (11, [
        *[("0", None)] * 13, *[("1", None)] * 2, ("0", None), *[("0", "9")] * 2, ("0", None),
    ])):  # fmt: skip
        found = [(n.getparent().get("lvl", "0"), n.get("startAt")) for n in x.tags(number, "a:buAutoNum") if n.get("type") == kind]
        assert found == wanted, (x.path, number, found)
        assert not main or not [t for t in x.texts(number) if re.fullmatch(r"[\d\s]+", t) and int(t) != number], (x.path, x.texts(number))
    # What PowerPoint counts is what TeX has painted. Of two lists without a word between them, each begins with 1.
    shown = [n for p in x.tags(11, "a:p") if (n := number_of(p))]
    assert shown == [*map(str, range(1, 13)), "1", "1", "2", "2", "9", "10", "1"], (x.path, shown)
    # A number for which there is no character, a letter, and a number that is not as white as the slide: as painted.
    assert not [n for n in x.tags(12, "a:buAutoNum") if n.get("type") == kind]
    assert {"20", "21", "I", "II", "1", "2"} <= set(x.texts(12)), x.texts(12)
    # PowerPoint writes ① in the East Asian font of the first text, and bold if that is bold.
    for p in (n.getparent().getparent() for k in (8, 11) for n in x.tags(k, "a:buAutoNum") if n.get("type") == kind):
        first, name = p.find("a:r/a:rPr", NS), p.find("a:pPr/a:buFont", NS).get("typeface")
        assert p[1].tag == q("a:r") and first.find(q("a:ea")).get("typeface") == name and first.get("b") == first.get("i") == "0"
    # The typeface has all numbers, also those that the slides do not use.
    faces = {n.get("typeface") for k in range(1, len(x.slides) + 1) for n in x.tags(k, "a:buFont")}
    assert len(stamped := [f for f in faces if f.startswith(counters.FAMILY)]) in (3, 4, 5), faces
    for family in stamped:
        font = embedded(x, family)
        cmap, glyf = font.getBestCmap(), font["glyf"]
        names = [cmap[0x2460 + n] for n in range(20)]
        shapes_ = [glyf[n].getCoordinates(glyf)[0] for n in names]
        assert len({tuple(s) for s in shapes_}) == 20 and len({font["hmtx"][n] for n in names}) == 1, family
        assert len({(glyf[n].xMin, glyf[n].yMin, glyf[n].xMax, glyf[n].yMax) for n in names}) == 1, family
        assert all(glyf[cmap[ord(c)]].numberOfContours > 0 for c in "0123456789"), family


def embedded(x, family):
    """A typeface that travels with the deck."""
    root = x.deck.part._element
    entry = next(n for n in root.iter(q("embeddedFont")) if n.find(q("font")).get("typeface") == family)
    data = x.deck.part.related_part((entry.find(q("regular")) if entry.find(q("regular")) is not None else entry[1]).get(q("r:id"))).blob
    return TTFont(BytesIO(data[-int.from_bytes(data[4:8], "little") :]))


FRAMED = ["framed and the rest of it", "Whole", "Before framed and behind it"]


def bare(source, target):
    """The PDF without the marks of the exporter, as from any other run of TeX."""
    with pymupdf.open(source) as doc:
        for page in doc:
            data = re.sub(rb"/SAIKU[^\s/]*\s+BMC", b"/Span BMC", page.read_contents())
            assert b"/SAIKU" not in data
            stream = doc.get_new_xref()
            doc.update_object(stream, "<<>>")
            doc.update_stream(stream, data)
            page.set_contents(stream)
        doc.save(target)
    return target


def sentences(node):
    """The paragraphs of an object with single spaces."""
    return [" ".join("".join(t.text or "" for t in p.iter(q("a:t"))).split()) for p in node.iter(q("a:p"))]


def backed(x, number, before=0):
    """Words in small frames on the page. Each frame is one shape at its place, below the text that has the words."""
    with pymupdf.open(x.pdf) as doc:
        page = doc[x.page(number) - before - 1]
        scale = x.deck.slide_width / 12700 / page.rect.width
        areas = []
        for d in page.get_drawings():
            pen = (d["width"] or 0) / 2 if "s" in d["type"] else 0
            l, t, r, b = (v + s * pen for v, s in zip(d["rect"], (-1, -1, 1, 1)))
            if 4 * scale < max(r - l, b - t) * scale < 200:
                areas.append([l, t, r, b])
        chars = [c for b in page.get_text("rawdict")["blocks"] for k in b.get("lines", ()) for s in k["spans"] for c in s["chars"]]
    boxes = []
    for l, t, r, b in areas:
        # What overlaps is one frame: four rules, or a line around an area.
        near = [k for k in boxes if k[0] < r and l < k[2] and k[1] < b and t < k[3]]
        boxes = [k for k in boxes if k not in near] + [[*map(min, *near, (l, t, r, b), (l, t, r, b))][:2] + [*map(max, *near, (l, t, r, b), (l, t, r, b))][2:]]
    objects, found = list(shapes(x.slides[number - 1].shapes._spTree)), []
    for l, t, r, b in sorted(boxes, key=lambda k: (round((k[1] + k[3]) / 16), k[0])):
        held = [c["c"] for c in chars if l < (c["bbox"][0] + c["bbox"][2]) / 2 < r and t < c["origin"][1] - 2 < b]
        if not "".join(held).strip():
            continue
        text = " ".join("".join(held).split())
        want, same = [v * scale for v in (l, t, r, b)], []
        for n, shape in enumerate(objects):
            if shape.tag == q("sp") and not words(shape).strip():
                line = shape.find("p:spPr/a:ln", NS)
                pen = int(line.get("w")) / 2 if line is not None and line.find(q("a:solidFill")) is not None else 0
                box = [(v + s * pen) / 12700 for v, s in zip(place(shape), (-1, -1, 1, 1))]
                if max(abs(a - b) for a, b in zip(box, want)) < 0.5:
                    same.append(n)
        assert len(same) == 1, (x.path.name, number, text, want, same)
        x0, y0, x1, y1 = (v * 12700 for v in want)
        over = [
            n for n, shape in enumerate(objects) if text in " ".join(sentences(shape)) and shape.tag == q("sp")
            and (k := place(shape))[0] < x0 + 3e4 and k[2] > x1 - 1e5 and k[1] < (y0 + y1) / 2 < k[3]
        ]  # fmt: skip
        assert len(over) == 1 and over[0] > same[0], (x.path.name, number, text, over, same)
        found.append(text)
    return found


def typefaces(x):
    """{(typeface, bold, italic): font} as they are embedded."""
    result = {}
    for entry in x.deck.part._element.iter(q("p:embeddedFont")):
        name = entry.find(q("p:font")).get("typeface")
        for style, key in (("regular", (0, 0)), ("bold", (1, 0)), ("italic", (0, 1)), ("boldItalic", (1, 1))):
            if (one := entry.find(q("p:" + style))) is not None:
                data = x.deck.part.related_part(one.get(q("r:id"))).blob
                font = TTFont(BytesIO(data[-int.from_bytes(data[4:8], "little") :]))
                result[(name, *key)] = font.getBestCmap(), font["hmtx"], font["head"].unitsPerEm
    return result


def letters_in_place(x, number, limit=2):
    """Every letter of the running lines stands where it stands on the page. The lines break where they do there.

    The limit is in points of the slide. A long word without any frame comes close to it.
    """
    faces = typefaces(x)
    with pymupdf.open(x.pdf) as doc:
        page = doc[x.page(number) - 1]
        scale = x.deck.slide_width / 12700 / page.rect.width
        lines = [[c for s in k["spans"] for c in s["chars"]] for b in page.get_text("rawdict")["blocks"] for k in b.get("lines", ())]
    lines = sorted(((k[0]["origin"][1] * scale, k[0]["origin"][0], k) for k in lines), key=lambda k: k[:2])
    rows = np.cumsum([b[0] - a[0] > 3 for a, b in zip([lines[0], *lines], lines)])
    chars = []
    for row, (*_, line) in sorted(zip(rows, lines), key=lambda k: (k[0], k[1][1])):
        for last, c in zip([line[0], *line], line):
            # The second letter of a ligature has no place of its own.
            chars.append((int(row), None if last["c"] == "f" and c["c"] in "fil" else c["origin"][0] * scale, c["c"]))
    chars = [c for c in chars if not c[2].isspace()]
    text, count = "".join(c for *_, c in chars), 0
    for shape in shapes(x.slides[number - 1].shapes._spTree):
        body = shape.find(q("p:txBody"))
        if body is None or body.find(q("a:bodyPr")).get("lIns", "0") != "0" or shape.find("p:spPr/a:ln/a:solidFill", NS) is not None or shape.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None:
            continue
        left, _, right, _ = (v / 12700 for v in place(shape))
        for p in body.findall(q("a:p")):
            props = p.find(q("a:pPr"))
            here = text.find("".join("".join(t.text for t in p.iter(q("a:t"))).split()))
            assert here >= 0, (number, sentences(p.getparent()))
            margin = left + int(props.get("marL")) / 12700
            lines, at, tail = [[]], 0, 0  # tail: the width behind the last place where a line can break
            for run in p.iter(q("a:r"), q("a:br")):
                if run.tag == q("a:br"):
                    at = tail = 0
                    continue
                rpr = run.find(q("a:rPr"))
                size, extra = int(rpr.get("sz")) / 100, int(rpr.get("spc", 0)) / 100
                for c in run.findtext(q("a:t")):
                    name = rpr.find(q("a:ea" if ord(c) > 0x2E7F else "a:latin")).get("typeface")
                    cmap, metrics, units = faces[name, int(rpr.get("b")), int(rpr.get("i"))]
                    width = metrics[cmap[ord(c)]][0] / units * size + extra
                    if not c.isspace():
                        row, u, sign = chars[here]
                        assert sign == c, (number, sign, c)
                        if lines[-1] and row > lines[-1][-1][0]:
                            lines.append([])
                            at = tail
                        lines[-1].append((row, u, at, at + width, c))
                        here += 1
                    at += width
                    tail = 0 if c == " " or ord(c) > 0x2E7F else tail + width
            for line in lines:
                first = margin if props.get("algn") == "l" else (left + right - line[-1][3]) / 2
                off = max((abs(first + at - u), c) for _, u, at, _, c in line if u is not None)
                assert off[0] < limit, (x.path.name, number, "".join(c for *_, c in line), off)
                count += len(line)
    return count


def framed(folder):
    """A word in a frame is a word of its sentence, and the frame is a shape behind the text."""
    x = Export("framed", folder)
    x.common()
    x.complete()
    same_pictures(x, Export("framed", folder, overlays="slides"))
    pages = {
        1: [
            "First word of an item", "A plain item", "A word between two others", "The last word is painted",
            "Press Ctrl+C and then Ctrl+V to copy",
            "A long item that is broken over two lines, since it goes on and on until the word node stands in the second line of it, and more follows",
            "Nested with a marked phrase in it",
        ],
        2: [
            "A paragraph with one frame that is long enough for a second line, so that another one can stand there and the words behind it are not cut off.",
            "Start of a paragraph, (x) in brackets and a link to follow.", "この文では枠の中の語と目立つ語を続けて読む。",
            "Centred text of two lines with a frame Left and in the middle of the line below",
        ],
        3: ["Text of a block with framed words.", "In a box, Esc leaves it", "Another item", "Use A here"],
        5: ["Start with one frame", "Go on with two and three", "Four ends it", "A line that moves all up."],
        6: ["Start of a line that is long enough to go on in the next line of the same paragraph, where more stands", "and then stays."],
    }  # fmt: skip
    inside = {
        1: ["First", "between", "painted", "Ctrl", "C", "Ctrl", "V", "node", "more", "a marked phrase"],
        2: ["one", "another", "Start", "x", "link", "枠", "目立つ語", "a frame", "Left"],
        3: ["framed", "Esc", "A"], 5: ["one", "two", "three", "Four"], 6: ["Start", "more"],
    }  # fmt: skip
    # The marks of TeX tell which words are in a line. The page alone tells it by the distances.
    alone = Export("framed-bare", folder, bare(x.pdf, folder / "framed-bare.pdf"))
    alone.common()
    for y in (x, alone):
        assert len(y.slides) == 6
        for number, wanted in pages.items():
            have = [k for shape in shapes(y.slides[number - 1].shapes._spTree) if shape.tag == q("sp") for k in sentences(shape)]
            # Without marks, a table without vertical rules can lose its columns.
            assert all(have.count(k) == 1 for k in wanted if y is x or k != "Use A here"), (y.path.name, number, have)
            # On the last page of the steps, all of it has moved.
            assert sorted(backed(y, number, int(number == 5))) == sorted(inside[number]), (y.path.name, number)
            assert letters_in_place(y, number) > 40
        bodies(y, {1: 1, 2: 1, 5: 1})
        for number, levels in ((1, "0000001"), (5, "0000")):
            body = [p.find(q("a:pPr")) for p in holders(y.slides[number - 1])[1].iter(q("a:p"))]
            assert "".join(k.get("lvl", "0") for k in body) == levels
            edge = [int(k.get("marL")) for k in body if k.get("lvl", "0") == "0" and k.find(q("a:buNone")) is None]
            assert max(edge) - min(edge) < 3000, edge
        # PowerPoint would keep a no-break space, and the word behind it, on the line before.
        texts = [k.text or "" for page in range(1, 7) for k in y.tags(page, "a:t")]
        assert "\u2007" in texts and not any("\xa0" in k for k in texts)
        # Only the word has the link.
        assert [run.findtext(q("a:t")) for run in y.tags(2, "a:r") if run.find("a:rPr/a:hlinkClick", NS) is not None] == ["link"]
        # What is in no line keeps its text, and the arrows find it.
        boxes = {words(k): k.find("p:nvSpPr/p:cNvPr", NS).get("id") for k in y.tags(4, "p:sp") if k.find("p:spPr/a:ln/a:solidFill", NS) is not None}
        assert {"Row", "of", "frames", "Go", "Model", "Output"} <= {*boxes} and (y is not x or "Input" in boxes), boxes
        assert [k.get("id") for k in y.tags(4, "a:endCxn")] == [boxes["Model"], boxes["Output"]]
        # Each frame comes with its paragraph, and later moves with it.
        clicks = Show(y.slides[4]).clicks
        assert [Counter(kind for kind, *_ in click) for click in clicks] == [{"entr": 3}, {"entr": 2}, {"entr": 1, "path": 8}], clicks  # four of each
        assert [Counter(kind for kind, *_ in click) for click in Show(y.slides[5]).clicks] == [{"entr": 1}]
    # Three slides have the same sentence. The frames stay with it, where a layout would take other equal shapes.
    head = (TESTS / "framed.tex").read_text("utf-8").split(r"\begin{document}")[0]
    same = "".join(rf"\begin{{frame}}{{{k}}}\begin{{itemize}}\item A \fbox{{framed}} word\end{{itemize}}\end{{frame}}" for k in ("One", "Two", "Three"))
    (folder / "framed-same.tex").write_text(head + r"\begin{document}" + same + r"\end{document}", "utf-8")
    three = Export("framed-same", folder, folder / "framed-same.tex")
    assert [backed(three, n) for n in (1, 2, 3)] == [["framed"]] * 3
    with pymupdf.open(imported(folder / "framed-back", x) / "main.pdf") as back:
        texts = [" ".join(page.get_text().split()) for page in back]
    assert "The last word is painted" in texts[0] and "A paragraph with one frame that is" in texts[1], texts


def frame(node):
    """Edges of a shape on its slide, None without a place of its own."""
    box = node.find("p:spPr/a:xfrm", NS)
    if box is None:
        return None
    x, y, w, h = (int(box.find(q("a:" + n)).get(k)) for n, k in (("off", "x"), ("off", "y"), ("ext", "cx"), ("ext", "cy")))
    return x, y, x + w, y + h


def holders(slide):
    """{number: object} of the running texts of a slide."""
    found = {n: n.find("p:nvSpPr/p:nvPr/p:ph[@idx]", NS) for n in shapes(slide.shapes._spTree) if n.tag == q("sp")}
    return {int(ph.get("idx")): n for n, ph in found.items() if ph is not None}


def position(x, number):
    """Bullets stand where TeX has painted them, whether as text, as a path or as a shading.

    PowerPoint sets a picture 0.7 times as high as the text, with its foot on the
    baseline. LibreOffice centres it in the line, so its pictures prove nothing.
    """
    zoom, count = 8, 0
    slide = x.slides[number - 1]
    with pymupdf.open(x.pdf) as doc:
        page = doc[x.page(number) - 1]
        scale = x.deck.slide_width / 12700 / page.rect.width
        spans = [s for b in page.get_text("dict")["blocks"] for k in b.get("lines", []) for s in k["spans"]]
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
    paper = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.stride)[:, : pix.w].astype(int)
    body = holders(slide)[1]
    start = int(body.find("p:spPr/a:xfrm/a:off", NS).get("x"))
    for p in body.iter(q("a:p")):
        props, text = p.find(q("a:pPr")), "".join(t.text or "" for t in p.iter(q("a:t"))).split()
        if props.find(q("a:buNone")) is not None or not text:
            continue
        edge = (start + int(props.get("marL"))) / 12700 / scale
        left = edge + int(props.get("indent")) / 12700 / scale
        span = next((s for s in spans if s["text"].startswith(text[0]) and abs(s["origin"][0] - edge) < 3), None)
        if span is None:
            continue  # it begins with a formula
        spans.remove(span)  # the next item can begin with the same word
        size, foot = span["size"], span["origin"][1]
        x0, y0 = int((left - 4) * zoom), int((foot - 0.95 * size) * zoom)
        l, t, r, b = ink(paper[y0 : int((foot + 0.3 * size) * zoom), x0 : int((span["origin"][0] - 1) * zoom)])
        found = [(x0 + l) / zoom, (y0 + t) / zoom, (x0 + r) / zoom, (y0 + b) / zoom]
        face = props.find(q("a:buFont"))
        typed = face is not None and not face.get("typeface").startswith("Drawn")
        assert abs(found[0] - left) < (1 if typed else 0.3), (x.path, text, found, left)  # a letter has a bearing
        if (mark := props.find("a:buBlip/a:blip", NS)) is not None:
            with Image.open(BytesIO(slide.part.related_part(mark.get(q("r:embed"))).blob)) as im:
                sheet = Image.new("RGBA", im.size, "white")
                sheet.alpha_composite(im.convert("RGBA"))
            high = 0.7 * size * int(props.find(q("a:buSzPct")).get("val")) / 100000
            k = high / sheet.height
            l, t, r, b = ink(np.asarray(sheet.convert("L")).astype(int))
            shown = [left + l * k, foot - high + t * k, left + r * k, foot - high + b * k]
            assert max(abs(v - w) for v, w in zip(found, shown)) < 0.3, (x.path, text, found, shown)
        if (auto := props.find(q("a:buAutoNum"))) is not None and face.get("typeface").startswith(counters.FAMILY):
            # The character that PowerPoint writes, painted over the page.
            font = embedded(x, face.get("typeface"))
            sign = chr(counters.SCHEMES[auto.get("type")][0] + int(number_of(p)) - 1)
            whole = font["glyf"][font.getBestCmap()[ord(sign)]]
            shown = [left + whole.xMin * size / 1000, foot - whole.yMax * size / 1000, left + whole.xMax * size / 1000, foot - whole.yMin * size / 1000]
            assert max(abs(v - w) for v, w in zip(found, shown)) < 0.35, (x.path, text, found, shown)
            data = BytesIO()
            font.save(data)
            sheet = Image.new("L", (paper.shape[1], paper.shape[0]))
            pen = ImageDraw.Draw(sheet)
            pen.text((left * zoom, foot * zoom), sign, 255, ImageFont.truetype(BytesIO(data.getvalue()), size * zoom), anchor="ls")
            x1, y1, x2, y2 = (round(v * zoom) for v in found)
            page_, mine = paper[y1:y2, x1:x2], np.asarray(sheet)[y1:y2, x1:x2]
            wrong = ((page_ < 0.6 * page_.max()) != (mine > 127)).mean()
            assert wrong < 0.09, (x.path, text, sign, wrong)
        count += 1
    assert count >= 3, (x.path, number, count)


def ink(area):
    """Edges of what is painted on the ground of the first pixel."""
    painted = abs(area - area[0, 0]) > 40
    rows, columns = np.flatnonzero(painted.any(axis=1)), np.flatnonzero(painted.any(axis=0))
    assert len(rows), "nothing is painted here"
    return columns[0], rows[0], columns[-1] + 1, rows[-1] + 1


def bodies(x, wanted):
    """The running text fills the placeholders of its layout, but looks like nothing of it."""
    for number, count in wanted.items():
        slide = x.slides[number - 1]
        found = holders(slide)
        assert list(found) == list(range(1, count + 1)), (x.path, number, list(found))
        homes = {p.placeholder_format.idx: p for p in slide.slide_layout.placeholders}
        for index, p in found.items():
            body = p.find("p:txBody", NS)
            left = int(p.find("p:spPr/a:xfrm/a:off", NS).get("x"))
            assert body.find("a:bodyPr/a:spAutoFit", NS) is not None
            for props in body.iter(q("a:pPr")):
                assert {"marL", "indent", "algn"} <= set(props.attrib)
                assert all(props.find(q("a:" + n)) is not None for n in ("lnSpc", "spcBef", "spcAft"))
                assert any(props.find(q("a:" + n)) is not None for n in ("buNone", "buChar", "buBlip", "buAutoNum"))
            assert all({"sz", "b", "i"} <= set(r.attrib) for r in body.iter(q("a:rPr")))
            # After "Reset" the text stands below the title, in the type of the deck.
            home = homes[index]
            assert homes[0].top + 0.5 * homes[0].height < home.top and home.top + home.height <= x.deck.slide_height
            assert abs(home.left - left) < 0.06 * x.deck.slide_width, (number, home.left, left)
            styles = home._element.find("p:txBody/a:lstStyle", NS)
            assert [n.tag for n in styles] == [q(f"a:lvl{k}pPr") for k in range(1, 6)]
            sizes = [int(n.find(q("a:defRPr")).get("sz")) for n in styles]
            assert sizes == sorted(sizes, reverse=True) and len(set(sizes)) > 1, sizes


def imported(target, x):
    """The deck as TeX, typeset."""
    subprocess.run(
        [sys.executable, TOOLS / "saiku-pptx.py", "import", x.path, target, "--editable"], check=True, capture_output=True
    )
    env = {**os.environ, "TEXINPUTS": os.pathsep.join((str(TOOLS.parent / "tex"), os.environ.get("TEXINPUTS", "")))}
    subprocess.run(
        ["latexmk", "-lualatex", "-interaction=nonstopmode", "-halt-on-error", "main.tex"],
        cwd=target, env=env, check=True, capture_output=True, stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return target


def taken_back(folder, x):
    """The deck comes back from PowerPoint with every item and its label where they were."""
    target = imported(folder / "imported", x)
    source = (target / "objects.tex").read_text()
    assert "Another nested point" in source and "Second in a box" in source
    with pymupdf.open(x.pdf) as old, pymupdf.open(target / "main.pdf") as new:
        assert len(x.slides) == len(new)
        signs = "\u200b" + "".join(map(chr, range(0x2460, 0x2474)))
        assert "⑫" in new[10].get_text() and "⑩" in new[10].get_text(), new[10].get_text()
        for number, starts in ((1, ("Nested", "Another", "Third")), (4, ("Left", "Right")), (8, ("One", "Inner")), (9, ("Plain",)), (11, ("Round", "Square"))):
            before, after = old[x.page(number) - 1], new[number - 1]
            k, zoom = after.rect.width / before.rect.width, 4
            pix = after.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
            paper = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.stride)[:, : pix.w].astype(int)
            for word in starts:
                was = [w for w in before.get_text("words") if w[4] == word and w[1] > 0.15 * before.rect.height]
                now = [w for w in after.get_text("words", delimiters=signs) if w[4] == word and w[1] > 0.15 * after.rect.height]
                assert was and len(was) == len(now), (number, word, len(was), len(now))
                for a, b in zip(was, now):
                    assert abs(a[0] * k - b[0]) < 2 * k and abs(a[1] * k - b[1]) < 5 * k, (number, word, a, b)
                    ink(paper[int(b[1] * zoom) : int(b[3] * zoom), int((b[0] - 14 * k) * zoom) : int((b[0] - k) * zoom)])


def code(folder):
    # Ligatures of a typeface for code turn back into the characters that were typed.
    x = Export("code", folder)
    x.common()
    lines = ["".join(t.text for t in p.iter(q("a:t"))) for p in x.tags(1, "a:p")]
    assert lines == [
        "Code", "rectangle ++(6,-6);}}", "a --> b != c === d", "build.sh --render -- end",
        "### www x >= y <= z :: w", "Office offers – a waffle — “quotes”.",
    ], lines  # fmt: skip
    # A family of which this computer lacks a style in use gets a name of its own.
    found, some = fonts.installed, fonts.Fonts(pymupdf.open())
    try:
        fonts.installed = lambda: {"Demo-Regular": ("", 0), "Demo-Medium": ("", 0), "Whole-Regular": ("", 0), "Whole-Bold": ("", 0)}
        some.refs = dict.fromkeys(("Demo-Regular", "Demo-Bold", "Demo-Medium", "Demo-SemiBold", "Whole-Regular", "Whole-Bold", "Absent-Bold"), 0)
        assert [n for n in some.refs if some.partial(n)] == ["Demo-Regular", "Demo-Bold", "Demo-SemiBold"]
    finally:
        fonts.installed = found


def inline(folder):
    x = Export("inline", folder)
    x.common()
    x.complete()
    x.listed("inline.tex")
    assert [len(x.tags(n, "m:oMath")) for n in (1, 2, 3, 4, 5)] == [14, 8, 6, 1, 3]
    # Every formula stands between its words: none is left in a box of its own.
    for number in (1, 2):
        for zone in x.tags(number, "a14:m"):
            body = next(zone.iterancestors(q("txBody")))
            assert len(zone) == 1 and any(len((t.text or "").strip()) > 1 for t in body.iter(q("a:t")))
    title = next(s for s in x.trees[0] if s.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None)
    assert title.find(".//m:sSup", NS) is not None
    # An item with nothing but a formula is an item, set in text style.
    items = [p for p in x.tags(1, "a:p") if p.find("a:pPr/a:buChar", NS) is not None]
    assert len(items) == 3 and "ℝ" in "".join(t.text for t in items[1].iter(q("m:t")))
    assert items[1].findtext("a:r/a:t", namespaces=NS) == "\u200b"
    body = next(p for p in x.tags(2, "a:p") if p.find("a14:m", NS) is not None and p.find("a:pPr[@algn='l']", NS) is not None)
    assert body.find("a:br", NS) is None


    # \textcolor and \mathbf reach the letters of a formula, also inside a fraction.
    seen = [
        ("".join(t.text for t in r.iter(q("m:t"))), r.find(".//a:srgbClr", NS).get("val"), r.find("m:rPr/m:sty[@m:val='b']", NS) is not None)
        for r in x.tags(3, "m:r")
    ]  # fmt: skip
    for part in (("不足", "0000FF", False), ("合計", "FF0000", False), ("4100", "FF0000", True), ("+2", "FF0000", False),
                 ("a", "FF0000", False), ("+b", "000000", False), ("x+", "008080", False), ("y", "FF0000", False)):  # fmt: skip
        assert part in seen, (part, seen)
    # PowerPoint leaves no space around "×" by itself, and a thin space stays one in large type.
    signs = ["".join(f.itertext()) for f in x.tags(3, "m:oMath")]
    assert {"3\u205f×\u205f2/3=+2", "100\u2009r", "23×4"} <= set(signs), signs
    assert [tex_math(f).replace(" ", "") for f in x.tags(3, "m:oMath") if "3" in "".join(f.itertext())][0].startswith(r"3\times2/3")
    # Columns keep their side with "&", as PowerPoint centres those of a matrix. CMYK looks as in a PDF viewer, and grey stays grey.
    lines = [["".join(t.text for t in e.iter(q("m:t"))) for e in f.findall(q("m:e"))] for f in x.tags(4, "m:eqArr")]
    gap = "\xa0" * 5
    assert lines[0] == [f"&(l+b)2+p2&{gap}&(0≤p)", f"&(l+b)2&{gap}&(p≤-10000)"], lines
    assert [re.sub("\xa0+", " ", k) for k in lines[1]] == ["x& =1+y", "-x+1& =2"] and len(lines) == 2, lines
    assert [e.get(q("m:val")) for e in x.tags(4, "m:mcJc")] == ["center"] * 2
    shades = {"".join(t.text for t in r.iter(q("m:t"), q("a:t"))).strip(): r.find(".//a:srgbClr", NS).get("val") for r in [*x.tags(4, "m:r"), *x.tags(4, "a:r")]}
    assert shades["1+y"] == shades["Cyan in CMYK"] == "00AEEF" and shades["and grey"] == "4D4D4D", shades
    # A formula at the left edge of the text stays there although Cambria Math is wider.
    assert [e.get(q("m:val")) for e in x.tags(5, "m:jc")] == ["left"]
    sides = [p.find("a:pPr", NS).get("algn") for p in x.tags(5, "a:p") if p.find(".//m:oMath", NS) is not None]
    assert sides == ["l", "l", "ctr"], sides
    back = tex_math(x.tags(4, "m:oMath")[0])
    assert back.count(r"\begin{aligned}&") == 1 and r"-x+1&" in back and r"\begin{matrix}" in back, back
    assert not [e for n in (1, 2, 3, 4) for f in x.tags(n, "m:oMath") for e in f.iter() if "shade" in e.attrib]


def tables(folder):
    x = Export("tables", folder)
    x.common()
    x.complete()
    assert [len(x.tags(n, "a:tbl")) for n in (1, 2)] == [4, 4]
    score, merged = x.tags(1, "a:tbl")[2:]
    assert [c.get("gridSpan") for c in score.iter(q("a:tc")) if c.get("gridSpan")] == ["2"]
    assert [c.get("rowSpan") for c in merged.iter(q("a:tc")) if c.get("rowSpan")] == ["2"]
    assert len(merged.findall(q("a:tr"))) == 3
    fills = [c.find("a:tcPr/a:solidFill/a:srgbClr", NS) for c in merged.iter(q("a:tc"))]
    assert Counter(f.get("val") for f in fills if f is not None) == {"CCCCFF": 3, "FFCCCC": 1}
    kinds = [[p.get("algn") for p in row.iter(q("a:pPr")) if p.get("algn")] for row in x.tags(1, "a:tbl")[0].findall(q("a:tr"))]
    assert kinds == [["l", "r", "ctr"]] * 4, kinds
    # The table with a fraction stays separate objects around a native equation.
    assert len(x.tags(2, "m:f")) == 1


LAST_FRAME = """
import fs from "node:fs";
const [module, pdf, out] = process.argv.slice(1);
const { browserForPreview, pdfContext, convert } = await import(module);
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser), pages = await convert(tab, pdf, 1920, true);
  for (const [i, page] of pages.entries()) {
    const url = await tab.evaluate(async (page) => {
      const { preparePage, timeline, paint } = await import("/animation.mjs");
      const plan = timeline(await preparePage(page)), canvas = document.createElement("canvas");
      Object.assign(canvas, { width: page.w, height: page.h });
      const pen = canvas.getContext("2d");
      pen.fillStyle = "#fff";
      pen.fillRect(0, 0, page.w, page.h);
      paint(pen, plan, plan.groups.length - 1, 1000);
      return canvas.toDataURL("image/png");
    }, page);
    fs.writeFileSync(`${out}/last-${i + 1}.png`, Buffer.from(url.split(",")[1], "base64"));
  }
} finally { await browser.close(); }
"""


def last_frames(pdf):
    """The last picture of the saiku player for every page, 2 pixels per point."""
    module = (TOOLS / "animation-preview.mjs").as_uri()
    command = ["node", "--input-type=module", "-e", LAST_FRAME, module, str(pdf), str(pdf.parent)]
    subprocess.run(command, cwd=TOOLS.parent, check=True)
    for path in sorted(pdf.parent.glob("last-*.png")):
        yield np.asarray(Image.open(path).convert("RGB")).astype(int)


def effects(root):
    """(click, milliseconds, node) of all effects of the main sequence."""
    seq = root.find(".//p:cTn[@nodeType='mainSeq']", NS)
    for step, par in enumerate(seq.find(q("childTnLst")) if seq is not None else ()):
        for tn in par.iterfind(".//p:cTn[@presetClass]", NS):
            waits = [c.get("delay", "0") for c in tn.iterfind("p:stCondLst/p:cond", NS)]
            yield step, sum(int(w) for w in waits if w.isdigit()), tn


def settled(root):
    """State of every shape after the whole timeline: visible, offset, scale, turn."""
    rows = []
    for step, at, tn in effects(root):
        back = tn.get("autoRev") == "1" or tn.get("fill") == "remove"
        for el in tn.find(q("childTnLst")):
            clock = el.find("p:cBhvr/p:cTn", NS)
            wait = clock.find("p:stCondLst/p:cond", NS)
            when = at + (int(wait.get("delay")) if wait is not None else 0)
            rows.append((step, when, len(rows), el, back or clock.get("autoRev") == "1"))
    result = {}
    for *_, el, back in sorted(rows, key=lambda row: row[:3]):
        key = el.find(".//" + q("spTgt")).get("spid")
        state = result.setdefault(key, {"visible": True, "x": 0, "y": 0, "sx": 1, "sy": 1, "turn": 0})
        names = [n.text for n in el.iter(q("attrName"))]
        if names == ["style.visibility"]:
            state["visible"] = el.find(".//" + q("strVal")).get("val") == "visible"
        elif back:
            continue
        elif el.tag == q("animMotion"):
            # Paths are relative to the place in the file.
            state["x"], state["y"] = map(float, el.get("path").split()[-3:-1])
        elif el.tag == q("animScale"):
            by, to = el.find(q("by")), el.find(q("to"))
            for axis in "xy":
                value = int((to if by is None else by).get(axis)) / 1e5
                state["s" + axis] = value if by is None else state["s" + axis] * value
        elif el.tag == q("animRot"):
            turn = int(el.get("to")) - int(el.get("from")) if el.get("by") is None else int(el.get("by"))
            state["turn"] += turn / 60000
    return result


def drawn(shape, state, size):
    """Points along the line of a shape on the slide, in points."""
    off, ext = (shape.find("p:spPr/a:xfrm/a:" + k, NS) for k in ("off", "ext"))
    left, top, w, h = (int(v) / 12700 for v in (off.get("x"), off.get("y"), ext.get("cx"), ext.get("cy")))
    result = []
    if shape.find("p:spPr/a:prstGeom[@prst='line']", NS) is not None:
        ends = np.array([[0, 0], [w, h]], float)
        for axis, key in enumerate(("flipH", "flipV")):
            if off.getparent().get(key) == "1":
                ends[:, axis] = ends[::-1, axis].copy()
        result = [ends[0] + (ends[1] - ends[0]) * t for t in np.linspace(0, 1, 400)]
    for path in shape.iterfind("p:spPr/a:custGeom/a:pathLst/a:path", NS):
        kx, ky = w / int(path.get("w")), h / int(path.get("h"))
        pen = start = None
        for command in path:
            row = [np.array([int(p.get("x")) * kx, int(p.get("y")) * ky]) for p in command]
            if command.tag == q("a:moveTo"):
                pen = start = row[0]
                continue
            nodes = [pen, *(row or [start])]
            steps = max(2, int(sum(np.hypot(*(b - a)) for a, b in zip(nodes, nodes[1:])) * 2))
            for t in np.linspace(0, 1, steps):
                now = nodes
                while len(now) > 1:
                    now = [a + (b - a) * t for a, b in zip(now, now[1:])]
                result.append(now[0])
            pen = nodes[-1]
    angle, half = np.radians(state["turn"]), np.array([w, h]) / 2
    turn = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    place = np.array([left, top]) + half + np.array([state["x"], state["y"]]) * size
    return ((np.array(result) - half) * [state["sx"], state["sy"]]) @ turn.T + place


def distance(points, others):
    """Largest way from one of the points to the nearest of the others."""
    return max(np.sqrt(((others - p) ** 2).sum(1).min()) for p in points)


def marks(folder):
    x = Export("marks", folder)
    bad = [w for page in x.report for w in page["warnings"]]
    assert not bad and not x.total["pictures"], (bad, x.total)
    # What the player leaves on each page, by color: brackets, waves, rings,
    # traces. The rest has gone with its object or was only passing by.
    want = [
        {"squiggle": "00685F", "encircle": "7A3FA0", "highlight": "FFDA65"},
        {"encircle": "E5542C", "brackets": "00685F", "underline": "CC2222"},
        {"trace": "E5542C 00685F 2255CC 7A3FA0"},
        {},
        None,
        {"encircle": "E5542C", "trace": "2255CC"},
    ]
    worst = 0
    for number, (slide, frame, kinds) in enumerate(zip(x.slides, last_frames(x.pdf), want), 1):
        root = slide._element
        tree = {n.find(".//" + q("cNvPr")).get("id"): n for n in root.find("p:cSld/p:spTree", NS)[2:]}
        added = {k: n for k, n in tree.items() if n.find(".//" + q("cNvPr")).get("name").startswith("saiku.mark.")}
        state = settled(root)
        # PowerPoint silently ignores a longer time filter.
        assert max((len(n.get("tmFilter", "")) for n in root.iter(q("cTn"))), default=0) <= 255
        first = {}
        for _, _, tn in effects(root):
            first.setdefault(tn.find(".//" + q("spTgt")).get("spid"), tn)
        for key in added:
            # A shape whose first effect is no entrance would be there from the start.
            assert first[key].find("p:childTnLst/p:set/p:to/p:strVal[@val='visible']", NS) is not None, (number, key)
        if kinds is None:
            continue
        left = {}
        for key, shape in added.items():
            if state[key]["visible"]:
                role = shape.find(".//" + q("cNvPr")).get("name").split(".")[2]
                left.setdefault((role, next(shape.iter(q("a:srgbClr"))).get("val")), []).append(key)
        assert set(left) == {(k, c) for k, colors in kinds.items() for c in colors.split()}, (number, left)
        size = np.array([frame.shape[1], frame.shape[0]]) / 2
        for (role, color), keys in left.items():
            if role in ("highlight", "underline"):
                continue
            line = np.concatenate([drawn(added[k], state[k], size) for k in keys])
            width = int(next(added[keys[0]].iter(q("a:ln"))).get("w")) / 12700 * state[keys[0]]["sx"]
            rgb = [int(color[i : i + 2], 16) for i in (0, 2, 4)]
            ys, xs = np.nonzero(np.abs(frame - rgb).sum(2) < 60)
            ink = np.stack([xs + 0.5, ys + 0.5], 1) / 2
            ys, xs = np.nonzero(np.abs(frame - 255).sum(2) > 60)
            # The object may hide a part of its mark.
            covered = np.stack([xs + 0.5, ys + 0.5], 1) / 2
            gap = max(distance(ink, line) - width / 2, distance(line, covered))
            worst = max(worst, gap)
            assert len(ink) > 40 and gap < 1, (number, role, color, gap)
        # Objects that a group and an effect of their own move at the same time.
        for color in ("118833", "AA6611") if number == 6 else ():
            key = next(k for k, n in tree.items() if color in [c.get("val") for c in n.iter(q("a:srgbClr"))])
            off, ext = (tree[key].find("p:spPr/a:xfrm/a:" + k, NS) for k in ("off", "ext"))
            middle = [(int(off.get(a)) + int(ext.get(b)) / 2) / 12700 for a, b in (("x", "cx"), ("y", "cy"))]
            ys, xs = np.nonzero(np.abs(frame - [int(color[i : i + 2], 16) for i in (0, 2, 4)]).sum(2) < 60)
            seen = np.array([xs.mean() + 0.5, ys.mean() + 0.5]) / 2
            gap = np.hypot(*(middle + np.array([state[key]["x"], state[key]["y"]]) * size - seen))
            assert gap < 1, (number, color, gap)
    times = {
        n.find(".//" + q("cNvPr")).get("name").split(".", 3)[-1]: (step, at, int(tn.find(".//p:animEffect//p:cTn", NS).get("dur")))
        for step, at, tn in effects(x.slides[0]._element)
        for n in x.slides[0].shapes._spTree
        if tn.get("presetClass") == "entr" and n.find(".//p:cNvPr[@id='%s']" % tn.find(".//" + q("spTgt")).get("spid"), NS) is not None
    }
    assert times["brack"][1:] == (300, 1000) and times["wavy"][1:] == (600, 1000), times
    print(f"  marks differ from the player by at most {worst:.2f} pt")
    returned(x, folder)


def returned(x, folder):
    """The importer sees the objects and the effects of the source, not the marks."""
    parts, names, w, h = importer.read_package(x.path)
    before = dict(parts)
    importer.detach_marks(parts, names)
    source, tex = (TESTS / "marks.tex").read_text(), importer.document(importer.model(parts, names, w, h)[0], w, h)
    lines = " ".join(re.findall(r"\\saikuplay\{\w+\}\{(.*)\}", tex))
    for word in (r"emphasis=[\w-]+", r"\btrace\b", r"path=[\w-]+", r"color=\w{6}", r"\bhome\b", r"out=\w+"):
        want, have = (Counter(re.findall(word, t)) for t in (source.split("\\begin{document}")[1], lines))
        if word.startswith("path"):
            have["path=line"] -= 2  # The move of the group reaches its three members.
        assert +want == +have, (word, want, have)
    assert not any(b'name="saiku.mark.' in parts[name] for name in names)
    # A mark that was changed in PowerPoint stays, and is not drawn a second time.
    root = ET.fromstring(before[names[1]])
    ring = root.find(".//p:cNvPr[@name='saiku.mark.encircle.away']", NS).getparent().getparent()
    ring.find("p:spPr/a:xfrm/a:off", NS).set("x", "0")
    parts = dict(before, **{names[1]: ET.tostring(root)})
    importer.detach_marks(parts, names[1:2])
    assert b'name="saiku.mark.encircle.away"' in parts[names[1]] and b'"encircle"' not in parts[names[1]]
    assert b'name="saiku.mark.brackets.grown"' not in parts[names[1]]
    if os.getenv("SOFFICE") or shutil.which("soffice") or shutil.which("libreoffice"):
        updated(x, folder)


def updated(x, folder):
    """Marks survive an update, and go along with an object that was shifted."""
    importer.convert(x.path, folder / "back", False)
    importer.update(folder / "back", folder / "same.pptx", False)
    for old, new in zip(x.slides, Presentation(folder / "same.pptx").slides):
        assert ET.tostring(old._element) == ET.tostring(new._element)
    main = folder / "back/main.tex"
    main.write_text(re.sub(r"\\saikuPlace\{0\}\{0\}", r"\\saikuPlace{20}{10}", main.read_text(), count=1))
    importer.update(folder / "back", folder / "shifted.pptx", False)
    old, new = (
        {n.find(".//" + q("cNvPr")).get("name"): n.find(".//" + q("a:off")) for n in deck.slides[0].shapes._spTree[2:]}
        for deck in (x.deck, Presentation(folder / "shifted.pptx"))
    )
    way = {k: tuple((int(new[k].get(axis)) - int(old[k].get(axis))) / 12700 for axis in "xy") for k in old}
    assert {k: v for k, v in way.items() if any(v)} == dict.fromkeys(("!!ring", "saiku.mark.encircle.ring"), (20, 10)), way
    # Another effect: the timeline is written anew, with its marks.
    text = main.read_text().replace("emphasis=squiggle", "emphasis=underline")
    main.write_text(text)
    importer.update(folder / "back", folder / "other.pptx", False)
    names = [s.name for s in Presentation(folder / "other.pptx").slides[0].shapes]
    assert sum(n.startswith("saiku.mark.") for n in names) == 6 and "saiku.mark.underline.wavy" in names, names


MOMENTS = """
import fs from "node:fs";
const [module, pdf, out] = process.argv.slice(1);
const { browserForPreview, pdfContext, convert } = await import(module);
const browser = await browserForPreview(), rows = [];
try {
  const tab = await pdfContext(browser), pages = await convert(tab, pdf, 1920, true);
  for (const [i, page] of pages.entries()) {
    const shots = await tab.evaluate(async (page) => {
      const { preparePage, timeline, paint } = await import("/animation.mjs");
      const plan = timeline(await preparePage(page)), canvas = document.createElement("canvas"), shots = [];
      Object.assign(canvas, { width: page.w, height: page.h });
      const pen = canvas.getContext("2d");
      for (const [group, length] of plan.groups.entries())
        for (const time of length ? [0.37 * length, 0.74 * length, 1000] : [1000]) {
          Object.assign(pen, { globalAlpha: 1, fillStyle: "#fff" });
          pen.fillRect(0, 0, page.w, page.h);
          paint(pen, plan, group, time);
          shots.push({ group, time, url: canvas.toDataURL("image/png") });
        }
      return shots;
    }, page);
    for (const { url, ...shot } of shots) {
      fs.writeFileSync(`${out}/moment-${rows.length}.png`, Buffer.from(url.split(",")[1], "base64"));
      rows.push({ page: i, ...shot });
    }
  }
} finally { await browser.close(); }
fs.writeFileSync(`${out}/moments.json`, JSON.stringify(rows));
"""


def moments(pdf):
    """(page, group, seconds, picture) of the player: twice under way and at the end of every step."""
    module = (TOOLS / "animation-preview.mjs").as_uri()
    command = ["node", "--input-type=module", "-e", MOMENTS, module, str(pdf), str(pdf.parent)]
    subprocess.run(command, cwd=TOOLS.parent, check=True)
    for i, row in enumerate(json.loads((pdf.parent / "moments.json").read_text())):
        picture = np.asarray(Image.open(pdf.parent / f"moment-{i}.png").convert("RGB")).astype(float)
        yield row["page"], row["group"], row["time"], picture


def clock(node, ms):
    """How far a behavior is, with the ramps of PowerPoint. None before its start."""
    wait = node.find("p:stCondLst/p:cond", NS)
    ms -= int(wait.get("delay")) if wait is not None else 0
    if ms < 0:
        return None
    if node.get("dur") == "indefinite":
        return 1
    t = min(1, ms / int(node.get("dur")))
    a, d = (int(node.get(k, 0)) / 1e5 for k in ("accel", "decel"))
    rate = 1 / (1 - (a + d) / 2)
    if t < a:
        t = rate * t * t / (2 * a)
    elif t > 1 - d and d:
        t = 1 - rate * (1 - t) ** 2 / (2 * d)
    else:
        t = rate * (t - a / 2)
    if node.get("tmFilter"):
        rows = [tuple(map(float, row.split(","))) for row in node.get("tmFilter").split(";")]
        t = float(np.interp(t, *zip(*rows)))
    return t


def staged(root, group, ms):
    """What PowerPoint shows at a moment, as recorded in 16.118. Turns and sizes "by" add up, the
    last path wins, a fade counts from the full object. An endless effect is left at its start."""
    result, seq = {}, root.find(".//p:cTn[@nodeType='mainSeq']/p:childTnLst", NS)
    first = 0 if len(seq) and seq[0].find("p:cTn/p:stCondLst/p:cond[@evt='onBegin']", NS) is not None else 1
    rows = sorted((step + first, at, n, tn) for n, (step, at, tn) in enumerate(effects(root)))
    for step, at, _, tn in rows:
        key = tn.find(".//" + q("spTgt")).get("spid")
        fresh = {"visible": tn.get("presetClass") != "entr", "x": 0, "y": 0, "size": 1, "turn": 0, "rest": 1, "fade": None, "color": None, "endless": False}
        state = result.setdefault(key, fresh)
        now = math.inf if step < group else ms - at
        if step > group or now < 0:
            continue
        if tn.get("repeatCount") == "indefinite":
            state["endless"] = True
            continue
        assert tn.get("repeatCount") is None and tn.get("autoRev") is None
        for el in tn.find(q("childTnLst")):
            node = el.find("p:cBhvr/p:cTn", NS)
            u = clock(node, now)
            if u is None:
                continue
            if el.tag == q("animMotion"):
                x, y, u_, v_ = (float(v) for v in el.get("path").replace("M", "").replace("L", "").replace("E", "").split())
                state["x"], state["y"] = x + (u_ - x) * u, y + (v_ - y) * u
            elif el.tag == q("animRot"):
                assert el.get("from") is None, "This would replace the turns before."
                state["turn"] += int(el.get("by")) / 60000 * u
            elif el.tag == q("animScale"):
                if el.find(q("by")) is not None:
                    state["size"] *= 1 + (int(el.find(q("by")).get("x")) / 1e5 - 1) * u
                else:
                    a, b = (int(el.find(q(k)).get("x")) / 1e5 for k in ("from", "to"))
                    state["size"] = a + (b - a) * u
            elif el.tag == q("animClr"):
                a, b = (np.array(list(bytes.fromhex(el.find(q(k))[0].get("val")))) for k in ("from", "to"))
                state["color"] = a + (b - a) * u
            elif el.tag == q("animEffect") and el.get("filter") == "image":
                state["rest"] = float(el.get("prLst").split()[1])
            elif el.tag == q("animEffect"):
                state["fade"] = None if u == 1 else u if el.get("transition") == "in" else 1 - u
            elif el.tag == q("set") and el.find(".//" + q("attrName")).text == "style.visibility":
                state["visible"] = el.find(".//" + q("strVal")).get("val") == "visible"
        if step < group and tn.find("p:subTnLst//p:cTn[@masterRel='nextClick']", NS) is not None:
            state["visible"] = False
    for state in result.values():
        state["opacity"] = state["rest"] if state["fade"] is None else state["fade"]
    return result


def bar(picture, color):
    """Center, size and turn of the only rectangle in a color, in 960ths of the page."""
    white = 255 - picture
    share = white @ (255 - color) / ((255 - color) ** 2).sum()
    rest = np.abs(white - share[..., None] * (255 - color)).sum(2)
    near = np.pad((share > 0.5) & (share < 1.3) & (rest < 0.1 * (255 - color).sum()), 2)
    # The rims of the other shapes can blend into this color. They are a pixel wide.
    for grow in (False, True):
        sides = [np.roll(near, way, axis) for axis in (0, 1) for way in (-1, 1)]
        near = np.logical_or.reduce([near, *sides]) if grow else np.logical_and.reduce([near, *sides])
    ys, xs = np.nonzero(near[2:-2, 2:-2])
    if len(xs) < 80:
        return None
    (short, long), ways = np.linalg.eigh(np.cov(xs, ys))
    half = 960 / picture.shape[1]
    turn = math.degrees(math.atan2(ways[1, 1], ways[0, 1]))
    return (xs.mean() + 0.5) * half, (ys.mean() + 0.5) * half, math.sqrt(12 * long) * half, math.sqrt(12 * short) * half, turn


def family(folder):
    """Parents and children, links, colors and opacities, at several moments of every step."""
    x = Export("family", folder)
    warnings = [w for page in x.report for w in page["warnings"]]
    assert not warnings and not x.total["pictures"], (warnings, x.total)
    unit, worst, seen = 960 / x.deck.slide_width, [0, 0, 0], 0
    for page, group, now, picture in moments(x.pdf):
        root = x.slides[page]._element
        states = staged(root, group, now * 1000 if now < 1000 else math.inf)
        for node in root.find("p:cSld/p:spTree", NS):
            props = node.find("p:spPr", NS)
            line = props is not None and props.find("a:ln/a:solidFill/a:srgbClr", NS)
            fill = props is not None and props.find("a:solidFill/a:srgbClr", NS)
            paint = fill if fill is not None and fill is not False else line
            name = node.find(".//" + q("cNvPr"))
            if paint is None or paint is False or name.get("name").startswith("saiku.mark."):
                continue
            still = {"visible": True, "x": 0, "y": 0, "size": 1, "turn": 0, "opacity": 1, "color": None, "endless": False}
            state, own = states.get(name.get("id"), still), np.array(list(bytes.fromhex(paint.get("val"))), float)
            if state["endless"] and now < 1000:
                continue
            color = own if state["color"] is None else state["color"]
            where = (page + 1, group, round(now, 2), name.get("name"))
            if not state["visible"]:
                assert bar(picture, own) is None, where
                continue
            if state["opacity"] < 0.25:
                continue
            found = bar(picture, 255 - (255 - color) * state["opacity"])
            assert found, (where, state)
            off, ext = (props.find("a:xfrm/a:" + k, NS) for k in ("off", "ext"))
            w, h = (int(ext.get(k)) * unit for k in ("cx", "cy"))
            left, top = (int(off.get(k)) * unit for k in "xy")
            want = [left + w / 2 + state["x"] * 960, top + h / 2 + state["y"] * x.deck.slide_height * unit]
            if paint is line:
                h = int(props.find("a:ln", NS).get("w")) * unit
            size = w * state["size"]
            gaps = math.dist(want, found[:2]), abs(size - found[2]), abs((state["turn"] - found[4] + 90) % 180 - 90)
            # On the way, the ramps of PowerPoint are only close to those of the player.
            limit = (1, 1, 1) if now >= 1000 else (3, 3, 2)
            assert all(g < l for g, l in zip(gaps, limit)), (where, gaps, want, found, state)
            worst, seen = [max(a, b) for a, b in zip(worst, gaps)], seen + 1
    assert seen > 60, seen
    print(f"  {seen} poses differ by at most {worst[0]:.2f} and {worst[1]:.2f} of 960, and {worst[2]:.2f} degrees")
    # The steps before the last one are dim, and lines out of focus are pale.
    ends = [light(x, 4, group) for group in range(1, 4)]
    assert ends == [[1, 0, 0], [0.31, 1, 0], [0.31, 0.31, 1]], ends
    # Cells that come one after another stay texts. A table could only come as a whole.
    table = x.slides[4]._element
    assert not x.tags(5, "a:tbl") and Counter(x.texts(5)) == Counter("Name Area Share Left 12 40% Right 18 60%".split()), x.texts(5)
    assert [step for step, _, tn in effects(table) if tn.get("presetClass") == "entr"] == [0] * 3 + [1] * 3 + [2] * 3
    source = folder / "focus.tex"
    source.write_text(FOCUS, "utf-8")
    x = Export("focus", folder, source)
    ends = [light(x, 1, group) for group in range(1, 4)]
    assert ends == [[1, 0.27, 0.27, 0.27], [0.27, 1, 1, 0.27], [0.27, 0.27, 0.27, 1]], ends


FOCUS = r"""\documentclass{beamer}
\usepackage{saiku}
\saikusetup{look=ivory,geometry/paper=16:9}
\begin{document}
\begin{frame}
\begin{codeblock}[title=area.py,focus lines={1|2-3|4},morph code=area]
a, b, c = 3, 4, 6
left = a * b
right = a * c
print(left + right)
\end{codeblock}
\end{frame}
\end{document}
"""


def light(x, number, group):
    """The opacity of all animated texts after a step, 0 for the hidden ones."""
    root = x.slides[number - 1]._element
    states = staged(root, group, math.inf)
    nodes = [n for n in root.find("p:cSld/p:spTree", NS) if n.tag == q("sp") and "".join(t.text or "" for t in n.iter(q("a:t"))).strip()]
    states = [states[i] for i in (n.find(".//" + q("cNvPr")).get("id") for n in nodes) if i in states]
    return [round(s["opacity"], 2) if s["visible"] else 0 for s in states]


def charts(folder):
    """Plots become charts whose data can be changed, in the place and with the look they had."""
    x = Export("charts", folder)
    x.common()
    x.complete()
    steps = [(slide, leaves) for _, slide, leaves in x.steps()]
    found = [x.charts(*step) for step in steps]
    kinds = [[k for chart in page for k in chart.names()] for page in found]
    assert kinds == [
        ["barChart"],
        ["barChart"],
        ["lineChart"],
        ["scatterChart"],
        ["areaChart"],
        ["scatterChart", "barChart"],
        ["barChart", "lineChart"],
        ["pieChart"],
        ["scatterChart"],
        ["scatterChart"],
        [],
        ["scatterChart"],
    ], kinds
    assert x.total["charts"] == 12
    bars, stack, lines, cloud, area, (log, error), twin, slices, *_ = (p[0] if len(p) == 1 else p for p in found)
    fruit = ["りんご", "みかん", "ぶどう", "もも"]
    assert [(k, v) for _, k, v in bars.series()] == [(fruit, [20, 35, 50, 42]), (fruit, [12, 18.5, 33, 25])]
    assert [v for *_, v in stack.series()] == [[40, 55, 20], [35, 25, 50], [25, 20, 30]]
    assert stack.series()[0][1] == ["A", "B", "C"] and Plot.get(stack.kinds[0], "barDir") == "bar"
    assert [name for name, *_ in lines.series()] == ["札幌", "福岡"]
    assert [v for *_, v in lines.series()] == [[-5.5, -3, 4, 11.5, 18, 21], [6, 7, 11, 16, 20, 23]]
    points, root, wave = cloud.series()
    assert list(zip(*points[1:]))[:5] == [(0.5, 0.7), (1.7, 1.4), (2.2, 1.3), (4.1, 2.1), (7, 2.6)]
    assert len(root[1]) == 41 and all(abs(b - a**0.5) < 2e-3 for a, b in zip(*root[1:])), root
    assert [Plot.get(s, "smooth") for s in cloud.kinds[0].iter(C + "ser")] == ["0", "0", "1"]
    assert [v for *_, v in area.series()] == [[1, 3, 4, 5, 4], [2, 2, 3, 3, 6]]
    assert [Plot.get(a, "scaling/logBase") for a in log.axes.values()] == ["10", "10"]
    assert [v for v in log.series()[0][2]] == [50, 5, 0.8, 0.02]
    assert Plot.column(error.root.find(f".//{C}errBars"), "plus") == [0.5, 0.25, 1]
    assert [v for *_, v in twin.series()] == [[10, 20, 30, 15], [0.1, 0.5, 0.3, 0.9]]
    # PowerPoint's slices follow each other clockwise.
    assert slices.series()[0][1:] == (["英語", "数学", "国語"], [20, 30, 50]), slices.series()
    assert Plot.get(slices.kinds[0], "firstSliceAng") == "0"
    # The step of the overlay adds a series: the chart gives way to one with both.
    assert [slide for slide, _ in steps] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 9, 10, 11]
    assert [len(found[n][0].series()) for n in (8, 9)] == [1, 2]
    ranges = [[chart.limits(a) for a in chart.axes.values() if a.tag == C + "valAx"] for chart in (bars, lines, cloud, twin)]
    assert ranges == [[(0, 60)], [(-10, 30)], [(0, 8), (0, 4)], [(0, 40), (0, 1)]], ranges
    fills = [[s.find(f"{C}spPr/a:solidFill/a:srgbClr", NS).get("val") for s in c.kinds[0].iter(C + "ser")] for c in (bars, stack)]
    assert fills == [["2A6F97", "E0A030"], ["2A6F97", "E0A030", "5B8C5A"]], fills
    with pymupdf.open(x.pdf) as doc:
        for number, page in enumerate(found, 1):
            corners = []
            for drawing in doc[number - 1].get_drawings():
                if max(drawing["rect"].width, drawing["rect"].height) < 8:
                    # A mark stands around its point.
                    corners.append((drawing["rect"].tl + drawing["rect"].br) / 2)
                for kind, *points in drawing["items"]:
                    if kind in ("re", "qu"):
                        box = points[0] if kind == "re" else points[0].rect
                        points = [box.tl, box.tr, box.bl, box.br]
                    corners += [p for p in points if isinstance(p, pymupdf.Point)]
            for chart in page:
                chart.linked()
                for spot in chart.spots():
                    away = min(math.dist(spot, p) for p in corners)
                    assert away < 0.7, (number, spot, away)
            # Nothing is written twice, by the chart and beside it.
            want, have = letters(doc[number - 1].get_text()), letters(" ".join(x.words(*steps[number - 1])))
            assert not page or number in (6, 12) or want == have, (number, want - have, have - want)
    # No bar, line or mark is left beside the chart. What else the axis contains lies on top.
    for number in (1, 2, 3, 4, 5, 7, 8, 9):
        colors = {n.get("val") for n in x.tags(number, "a:srgbClr")}
        assert not colors & {"2A6F97", "E0A030", "5B8C5A"}, (number, colors)
    first = next(i for i, s in enumerate(x.trees[0]) if s.tag == q("graphicFrame"))
    assert "過去最高" in [t for s in x.trees[0][first:] for t in s.itertext()]
    assert "FF0000" in {n.get("val") for n in x.tags(1, "a:srgbClr")}
    assert [node.tag for node, *_ in steps[8][1]] == [node.tag for node, *_ in steps[9][1]] == [q("sp"), q("graphicFrame")]
    # Steps, polar and three-dimensional plots and a slice apart stay the drawings they were.
    assert len(x.trees[9]) > 60 and [len(found[n]) for n in (7, 11)] == [1, 1]
    # A title beside the axis gives way to the numbers. One at its end stands where it stood.
    for angle, box, moves in ((-90, (-150, 60, -110, 70), True), (0, (96, 56, 104, 66), False), (0, (70, 40, 78, 50), False)):
        look = SimpleNamespace(size=10, latin=SimpleNamespace(file="none", index=0), asian=None)
        label = SimpleNamespace(angle=angle, shift=(0, 0), lines=[SimpleNamespace(box=box, v=box[3] - 2, size=10)])
        chart = SimpleNamespace(plot=(100, 60, 300, 200))
        Planner.clear(SimpleNamespace(chart=chart), SimpleNamespace(span=(100, 60), title=label, look=look), 1)
        assert (label.shift != (0, 0)) == moves, (angle, box, label.shift)


def overlays(folder):
    """The pages of a frame are one slide, and each click shows the next page."""
    for theme in ("default", "Madrid"):
        source = folder / f"overlays-{theme}.tex"
        text = (TESTS / "overlays.tex").read_text("utf-8")
        source.write_text(text.replace(r"\begin{document}", rf"\usetheme{{{theme}}}\begin{{document}}"), "utf-8")
        x = Export(source.stem, folder, source)
        x.common()
        x.complete()
        apart = Export(source.stem, folder, source, overlays="slides")
        same_pictures(x, apart)
        steps = Counter(r["slide"] for r in x.report)
        assert len(apart.slides) == 42 and [steps[n] for n in sorted(steps)] == [3, 4, 2, 3, 2, 3, 3, 3, 3, 3, 1, 1, 2, 2, 4, 3], steps
        assert all(len(Show(s).clicks) == steps[n] - 1 for n, s in enumerate(x.slides, 1))
        # A list stays one box whose paragraphs appear one by one.
        for number, word, count in ((1, "item", 3), (2, "ne", 5)):
            boxes = [["".join(t.text for t in p.iter(q("a:t"))) for p in b.findall(q("a:p"))] for b in x.tags(number, "p:txBody")]
            assert [len(b) for b in boxes if any(word in t for t in b)] == [count], boxes
        builds = [(b.get("build"), b.get("grpId")) for b in x.tags(1, "p:bldP") if b.get("build")]
        assert builds == [("p", "0")] and len(x.tags(1, "p:pRg")) == 2, builds
        # What stays is there once. What is replaced leaves and comes with the same click.
        assert sum(t.startswith("A sentence that stays.") for t in x.texts(3)) == 1
        assert {e[0] for e in Show(x.slides[2]).clicks[0]} == {"entr", "exit", "path"}
        # A paragraph that turns red as a whole is one paragraph with the effect Font Color.
        assert x.texts(5).count("A whole paragraph in red.") == 1 and x.tags(5, "p:animClr")
        # What appears together is one object, and a table grows by its rows.
        assert all(e[3].find(".//p:pRg", NS) is None for c in Show(x.slides[7]).clicks for e in c)
        assert [len(t.findall(q("a:tr"))) for t in x.tags(9, "a:tbl")] == [2, 1, 1]
        # A centred frame that moves up when a line is added moves as a whole.
        assert len(x.tags(13, "p:animMotion")) >= 1 and x.texts(13).count("moves up") <= 1
        # Links lead to the merged slide, sections begin with it, and notes are joined.
        later = x.slides[13].part
        assert any(not r.is_external and r.target_part is later for r in x.slides[2].part.rels.values())
        assert x.slides[0].notes_slide.notes_text_frame.text == "Say hello.\nThen close."
        listed = ET.fromstring(x.deck.part.blob).findall(".//{*}section")
        assert [(k.get("name"), len(k.findall(".//{*}sldId"))) for k in listed] == [
            ("Lists", 4), ("Colours", 2), ("Objects", 4), ("Apart", 6)
        ]  # fmt: skip
        assert x.slides[13]._element.find(".//p:transition", NS) is not None
    # A finished PDF tells the frames by the labels of its pages.
    y = Export("labels", folder, shutil.copy(folder / "overlays-default.pdf", folder / "labels.pdf"))
    y.common()
    y.complete()
    assert [r["slide"] for r in y.report] == [r["slide"] for r in x.report]
    # An item keeps its number although the one before it has left the box.
    items = [ET.fromstring(f'<a:p xmlns:a="{NS["a"]}"><a:pPr lvl="{k}"><a:buAutoNum type="arabicPeriod"/></a:pPr></a:p>') for k in (0, 0, 1, 0)]
    assert counted(items) == [1, 2, 1, 3]
    renumber(items[1:], [2, 1, 3])
    assert counted(items[1:]) == [2, 1, 3] and items[3].find("a:pPr/a:buAutoNum", NS).get("startAt") == "2"
    # A painted bullet has other bytes at another place. It is the same as long as it looks the same.
    eye = Reader({}, x.slides)
    marks = ball("blue"), ball("blue", shift=4), ball("red"), ball("blue", 1), ball("blue", 7), SimpleNamespace()
    assert marks[0].picture != marks[1].picture and [eye.bullet(mark) for mark in marks] == [0, 0, 1, 2, 3, None]


def ball(color, number=None, shift=0):
    """A painted bullet as the letter of a list."""
    from PIL import Image, ImageDraw

    sheet, data = Image.new("RGBA", (700, 720)), BytesIO()
    pen = ImageDraw.Draw(sheet)
    pen.ellipse((5 + shift, 5, 690 + shift, 710), fill=color)
    if number is not None:
        pen.line([(250, 160), (450, 160), (300, 560)] if number == 7 else [(350, 150), (350, 570)], "white", 70)
    sheet.resize((87, 90), Image.Resampling.BOX).save(data, "PNG")
    return SimpleNamespace(picture=data.getvalue())


def same_pictures(x, apart):
    """After each click everything stands where it stands on the page's own slide."""
    width, height = x.deck.slide_width, x.deck.slide_height

    def picture(leaves):
        words, things = Counter(), []
        for node, paras, move in leaves:
            frame = next(node.iter(q("a:xfrm"), q("p:xfrm")))
            left, top = (int(frame.find(q("a:off")).get(k)) for k in "xy")
            left, top = left + move[0] * width, top + move[1] * height
            size = [int(frame.find(q("a:ext")).get(k)) for k in ("cx", "cy")]
            table = node.find(".//" + q("a:tbl"))
            if table is not None:
                for row in table.findall(q("a:tr")):
                    text = " ".join(t.text or "" for t in row.iter(q("a:t")))
                    if text.strip():
                        things.append((text, left, top, size[0], int(row.get("h"))))
                    top += int(row.get("h"))
                continue
            for p, tone in paras:
                for run in p.iter(q("a:r")):
                    color = run.find("a:rPr/a:solidFill/a:srgbClr", NS)
                    for letter in run.findtext(q("a:t")):
                        if letter.isalnum():
                            words[letter, tone or color.get("val")] += 1
            if node.find(".//" + q("a:t")) is None:
                things.append((node.tag, left, top, *size))
        return words, things

    pairs = zip(x.steps(), apart.steps())
    for (number, slide, leaves), (_, _, others) in pairs:
        (words, things), (want, known) = picture(leaves), picture(others)
        assert words == want, (number, slide, words - want, want - words)
        for what, *place in things:
            near = [k for k in known if k[0] == what and all(abs(a - b) < 0.004 * width for a, b in zip(place, k[1:]))]
            assert near, (number, slide, what, place)
            known.remove(near[0])
        assert not known, (number, slide, known)
    with pymupdf.open(x.pdf) as doc:
        for number, slide, leaves in x.steps():
            lines_in_place(doc[number - 1], number, leaves, width, height)


def lines_in_place(page, number, leaves, width, height):
    """The first word of each paragraph has the baseline and the left end that it has in the PDF."""
    scale = width / 12700 / page.rect.width
    seen = []
    for block in page.get_text("dict")["blocks"]:
        for span in (s for line in block.get("lines", ()) for s in line["spans"]):
            seen.append((letters(span["text"]), span["origin"][0] * scale, span["origin"][1] * scale))
    for node, paras, move in leaves:
        body, frame = node.find(q("p:txBody")), node.find("p:spPr/a:xfrm", NS)
        if body is None or frame is None or frame.get("rot") or len(paras) == 0:
            continue
        inside = body.find(q("a:bodyPr"))
        if inside.get("anchor", "t") != "t" or any(int(inside.get(side, 0)) for side in ("lIns", "tIns")):
            continue  # the text of a shape goes where the shape goes
        shown = {p for p, _ in paras}
        left, top = (int(frame.find(q("a:off")).get(k)) / 12700 for k in "xy")
        left, top = left + move[0] * width / 12700, top + move[1] * height / 12700
        for p in body.findall(q("a:p")):
            props, first = p.find(q("a:pPr")), p.find(q("a:r"))
            pitch, gap = (props.find(f"a:{k}/a:spcPts", NS) if props is not None else None for k in ("lnSpc", "spcBef"))
            if pitch is None or gap is None or first is None:
                break
            pitch, gap = int(pitch.get("val")) / 100, int(gap.get("val")) / 100
            base, lines = top + gap + 0.75 * pitch, 1 + len(p.findall(q("a:br")))
            start = left + (int(props.get("marL", 0)) + int(props.get("indent", 0))) / 12700
            word = letters(first.findtext(q("a:t")).split()[0]) if first.findtext(q("a:t")).strip() else None
            if p in shown and word and props.get("algn", "l") == "l" and p.find(".//m:oMath", NS) is None:
                bullet = any(props.find(q(kind)) is not None for kind in ("a:buChar", "a:buBlip", "a:buAutoNum"))
                at = left + int(props.get("marL", 0)) / 12700 if bullet else start
                room = 10 if first.findtext(q("a:t")).startswith(" ") else 0  # of a frame, see letters_in_place
                near = [s for s in seen if not word - s[0] and -4 < s[1] - at < 4 + room and abs(s[2] - base) < 5]
                assert near, (number, "".join(t.text for t in p.iter(q("a:t"))), at, base)
            if len(body.findall(q("a:p"))) > 1 and node.find(".//a:bodyPr", NS).get("wrap") == "square":
                break  # the number of lines depends on the font
            top += gap + lines * pitch


def words(node):
    return "".join(t.text or "" for t in node.iter(q("a:t")))


def place(node):
    """Left, top, right and bottom of a shape in EMU, before it is turned."""
    off, ext = (next(node.iter(q("a:xfrm"), q("p:xfrm"))).find(q("a:" + k)) for k in ("off", "ext"))
    x, y = int(off.get("x")), int(off.get("y"))
    return x, y, x + int(ext.get("cx")), y + int(ext.get("cy"))


def ends(line):
    """Both ends of a connector. All presets run from one corner to the opposite one."""
    frame = line.find("p:spPr/a:xfrm", NS)
    l, t, r, b = place(line)
    x, y = (l + r) / 2, (t + b) / 2
    turn = math.radians(int(frame.get("rot", 0)) / 60000)
    result = []
    for side in (-1, 1):
        u = side * (r - l) / 2 * (-1 if frame.get("flipH") else 1)
        v = side * (b - t) / 2 * (-1 if frame.get("flipV") else 1)
        result.append((x + u * math.cos(turn) - v * math.sin(turn), y + u * math.sin(turn) + v * math.cos(turn)))
    return result


def site(shape, number):
    """Where PowerPoint attaches a connector."""
    l, t, r, b = place(shape)
    x, y, kind = (l + r) / 2, (t + b) / 2, shape.find("p:spPr/a:prstGeom", NS)
    if kind is None:
        spots = shape.findall("p:spPr/a:custGeom/a:cxnLst/a:cxn/a:pos", NS)
        guides = {g.get("name"): int(g.get("fmla").split()[1]) for g in shape.iter(q("a:gd"))}
        return l + guides[spots[number].get("x")], t + guides[spots[number].get("y")]
    if kind.get("prst") == "ellipse":
        a = math.radians(-90 - 45 * number)
        return x + (r - l) / 2 * math.cos(a), y + (b - t) / 2 * math.sin(a)
    return [(x, t), (l, y), (x, b), (r, y)][number]


def reached(shape, number, p, k, loop=False):
    """A line meets its shape at the site, or at the side of it. PowerPoint moves it to the site with the shape.

    The ends of a loop take the next sites when a single one is the closest to both.
    """
    l, t, r, b = place(shape)
    if math.dist(site(shape, number), p) < k * 1.1:
        return True
    if shape.find("p:spPr/a:prstGeom", NS) is None:
        return False
    away = lambda n: math.hypot((site(shape, n)[0] - p[0]) / (r - l), (site(shape, n)[1] - p[1]) / (b - t))
    count = 8 if shape.find("p:spPr/a:prstGeom", NS).get("prst") == "ellipse" else 4
    near = l - 4 * k < p[0] < r + 4 * k and t - 4 * k < p[1] < b + 4 * k
    return near and away(number) < sorted(map(away, range(count)))[2 if loop else 0] + 1e-3


def course(line):
    """Points along a curved connector, as PowerPoint defines its presets."""
    frame, shape = line.find("p:spPr/a:xfrm", NS), line.find("p:spPr/a:prstGeom", NS)
    w, h = (int(frame.find("a:ext", NS).get(k)) for k in ("cx", "cy"))
    x, y = (int(frame.find("a:off", NS).get(k)) for k in "xy")
    if shape.get("prst") == "curvedConnector2":
        parts = [[(0, 0), (w / 2, 0), (w, h / 2), (w, h)]]
    else:
        assert shape.get("prst") == "curvedConnector3"
        u = w * int(shape.find("a:avLst/a:gd", NS).get("fmla").split()[1]) / 100000
        parts = [[(0, 0), (u / 2, 0), (u, h / 4), (u, h / 2)], [(u, h / 2), (u, 3 * h / 4), ((w + u) / 2, h), (w, h)]]
    turn, result = math.radians(int(frame.get("rot", 0)) / 60000), []
    for part in parts:
        for p, r in (bezier(part, i / 20) for i in range(21)):
            p, r = (w / 2 - p if frame.get("flipH") else p - w / 2), (h / 2 - r if frame.get("flipV") else r - h / 2)
            result.append((x + w / 2 + p * math.cos(turn) - r * math.sin(turn), y + h / 2 + p * math.sin(turn) + r * math.cos(turn)))
    return result


def bezier(points, t):
    weights = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3
    return tuple(sum(c * v for c, v in zip(weights, axis)) for axis in zip(*points))


def curves(x):
    """Lines that meet the shapes anywhere, curves and loops are connectors, and look much like those of TikZ."""
    joined = lambda line: [line.find("p:nvCxnSpPr/p:cNvCxnSpPr/a:" + side, NS) for side in ("stCxn", "endCxn")]
    # The last arrow of the automaton has corners that no connector can have.
    for number, both, round_, drawn in (6, 5, 0, 0), (7, 7, 7, 0), (8, 8, 4, 1):
        lines = x.tags(number, "cxnSp")
        tips = [s for s in x.trees[number - 1] if s.tag == q("sp") and s.find("p:spPr/a:ln/a:tailEnd", NS) is not None]
        assert len(tips) == drawn, (number, len(tips))
        assert sum(None not in joined(line) for line in lines) == both, (number, [[j is not None for j in joined(line)] for line in lines])
        assert not [line for line in lines if line.find("p:spPr/a:custGeom", NS) is not None], "PowerPoint takes that for a damaged file"
        homes = {n.get("id"): s for s in x.trees[number - 1] for n in s.findall("*/" + q("cNvPr"))}
        with pymupdf.open(x.pdf) as doc:
            page = doc[number - 1]
            k = x.deck.slide_width / page.rect.width
            painted = [[bezier(item[1:], i / 200) for i in range(201)] for d in page.get_drawings() for item in d["items"] if item[0] == "c"]
            labels = [w[:4] for w in page.get_text("words")]
        curved = [line for line in lines if line.find("p:spPr/a:prstGeom", NS).get("prst").startswith("curved")]
        assert len(curved) == round_, (number, len(curved))
        for line in lines:
            for joint, end in zip(joined(line), ends(line) if line not in curved else (course(line)[0], course(line)[-1])):
                loop = len({j.get("id") for j in joined(line) if j is not None}) == 1 and None not in joined(line)
                assert joint is None or reached(homes[joint.get("id")], int(joint.get("idx")), end, k, loop), number
        for line in curved:
            one, two = joined(line)
            assert one.get("id") != two.get("id") or one.get("idx") != two.get("idx"), "a loop on one site vanishes"
            points = [(u / k, v / k) for u, v in course(line)]
            size = max(math.dist(points[0], p) for p in points)
            # TikZ moves the end of the curve back for the tip, and we move it forth again.
            near = min(painted, key=lambda c: math.dist(c[0], points[0]) + math.dist(c[-1], points[-1]))
            away = max(min(math.dist(p, r) for r in near) for p in points)
            assert away < 0.07 * size + 2.5, (number, away, size)
            for l, t, r, b in labels:
                assert not any(l < u < r and t + 2 < v < b - 2 for u, v in points), "a curve through a text"
    kept = [("M", (0, 0)), ("C", (150, 0), (-80, 80), (100, 60))]
    assert connect.curved(kept) is None, "a curve that no connector resembles"
    own = [("M", (0, 0)), ("C", (25, 0), (50, 25), (50, 50)), ("C", (50, 75), (75, 100), (100, 100))]
    assert connect.curved(own) == ("curvedConnector3", (0.5,), 0), "a curve that PowerPoint has drawn"


def diagram(folder):
    """Nodes with their text, arrows and connectors."""
    x = Export("diagram", folder)
    x.common()
    x.complete()
    # The text of each node is in its shape. That of an edge is a text box.
    nodes = {
        1: ["Start", "Read the data", "Valid?", "Repair two lines", "Work", "End", "Output"],
        4: ["Alpha", "Beta", "Mean  of all", "Root", "Left", "Leaf", "Right", "Gamma", "Delta"],
        5: ["Heading", "Body of the titled box.", "With a shadow.", "Turned", "Upright", "Button"],
    }
    homes = {}
    for number, names in nodes.items():
        for name in names:
            found = [s for s in x.trees[number - 1] if s.tag == q("sp") and words(s) == name]
            assert len(found) == 1, (name, len(found))
            homes[name] = found[0]
            assert found[0].find("p:nvSpPr/p:cNvSpPr", NS).get("txBox") is None, name
            assert found[0].find("p:spPr/a:ln/a:solidFill", NS) is not None or found[0].find("p:spPr/a:solidFill", NS) is not None, name
    kinds = {name: (s.find("p:spPr/a:prstGeom", NS).get("prst") if s.find("p:spPr/a:prstGeom", NS) is not None else None) for name, s in homes.items()}
    assert kinds["Start"] == kinds["End"] == "ellipse" and kinds["Valid?"] == "diamond", kinds
    assert kinds["Read the data"] == kinds["Upright"] == "roundRect" and kinds["Alpha"] == kinds["Turned"] == "rect", kinds
    for name in ("no", "yes", "again"):
        box = next(s for s in x.trees[0] if s.tag == q("sp") and words(s) == name)
        assert box.find("p:nvSpPr/p:cNvSpPr", NS).get("txBox") == "1"
    turned = homes["Turned"].find("p:spPr/a:xfrm", NS).get("rot"), homes["Upright"].find("p:spPr/a:xfrm", NS).get("rot")
    assert turned == ("20400000", "16200000"), turned
    long = next(s for s in x.trees[4] if s.tag == q("sp") and words(s).startswith("Text in a box"))
    assert long.find("p:nvSpPr/p:cNvSpPr", NS).get("txBox") is None and long.find(".//a:bodyPr", NS).get("wrap") == "square"
    # A label in the middle stays there when it is edited.
    for name in ("Start", "Work", "Valid?", "Turned"):
        body = homes[name].find("p:txBody/a:bodyPr", NS)
        assert body.get("anchor") == "ctr" and body.get("lIns") == body.get("rIns"), name
        assert {p.get("algn") for p in homes[name].iter(q("a:pPr"))} == {"ctr"}, name
    # The words on both sides of a formula at the end of a line stay apart.
    whole = ["".join(t.text or "" for t in p.iter(q("a:t"), q("m:t"))) for p in x.tags(5, "a:p")]
    assert any("formula a+b inside." in re.sub(r"\s+", " ", text) for text in whole), whole
    # The equation in a circle is its text as well.
    circle = next(e for e in x.tags(4, "m:sSup")).iterancestors(q("sp"))
    assert next(circle).find("p:spPr/a:prstGeom", NS).get("prst") == "ellipse"
    # Connectors name the shapes at their ends and meet them.
    links = {}
    with pymupdf.open(x.pdf) as doc:
        k = x.deck.slide_width / doc[0].rect.width
        for number in (1, 4):
            corners = [p for d in doc[number - 1].get_drawings() for item in d["items"] for p in item[1:] if isinstance(p, pymupdf.Point)]
            shapes_ = {n.get("id"): s for s in x.trees[number - 1] for n in s.findall("*/" + q("cNvPr"))}
            for line in x.tags(number, "cxnSp"):
                joints = [line.find("p:nvCxnSpPr/p:cNvCxnSpPr/a:" + side, NS) for side in ("stCxn", "endCxn")]
                for joint, (u, v) in zip(joints, ends(line)):
                    # The point of a mitred tip reaches a little beyond its corner.
                    assert min(math.dist((u / k, v / k), p) for p in corners) < 1.2, "an end that is not in the PDF"
                    if joint is not None:
                        home = shapes_[joint.get("id")]
                        assert reached(home, int(joint.get("idx")), (u, v), k), (words(home), joint.get("idx"), (u, v))
                names = [j is not None and (words(shapes_[j.get("id")]), int(j.get("idx"))) for j in joints]
                links[tuple(names)] = line
    straight = {
        (("Start", 6), ("Read the data", 1)), (("Read the data", 3), ("Valid?", 1)), (("Valid?", 3), ("Repair two lines", 1)),
        (("Valid?", 2), ("Work", 0)), (("Beta", 2), ("Mean  of all", 0)), (("Left", 2), ("Leaf", 0)),
    }  # fmt: skip
    elbows = {
        (("Repair two lines", 0), ("Read the data", 0)): "bentConnector3", (("End", 4), ("Output", 1)): "bentConnector3",
        (("Start", 4), ("End", 2)): "bentConnector2", (("Root", 2), ("Left", 0)): "bentConnector3",
        (("Root", 2), ("Right", 0)): "bentConnector3", (("Gamma", 2), ("Delta", 2)): "curvedConnector3",
    }  # fmt: skip
    preset = lambda line: line.find("p:spPr/a:prstGeom", NS).get("prst")
    assert all(preset(links[key]) == "straightConnector1" for key in straight), links.keys()
    assert all(preset(links[key]) == kind for key, kind in elbows.items()), links.keys()
    # Lines between other places of the outlines, and curves a little different from those of PowerPoint, follow as well.
    assert not [s for s in x.trees[3] if s.tag == q("sp") and s.find("p:spPr/a:ln/a:tailEnd", NS) is not None]
    curves(x)
    # One line with a native end where PowerPoint has a similar tip, else a group.
    tips = [s for s in x.trees[1] if s.find("p:spPr/a:ln/a:tailEnd", NS) is not None]
    count = Counter(s.find("p:spPr/a:ln/a:tailEnd", NS).get("type") for s in tips)
    assert count == {"arrow": 12, "stealth": 4, "triangle": 8, "oval": 4}, count
    for s in tips:
        # The point of the tip is where TikZ put it, 22 mm from the beginning. A dot has its middle at the end.
        (u, _), (v, _) = ends(s)
        dot = s.find("p:spPr/a:ln/a:tailEnd", NS).get("type") == "oval"
        assert (v - u) / k < 62.4 if dot else abs((v - u) / k - 62.36) < 0.1, (v - u) / k
    groups = [s for s in x.trees[1] if s.tag == q("grpSp") and s.find("p:nvGrpSpPr/p:cNvPr", NS).get("name").startswith("Arrow")]
    assert len(groups) == 20, len(groups)
    both = [s.find("p:spPr/a:ln", NS) for s in x.trees[2] if s.tag != q("grpSp") and s.find("p:spPr/a:ln", NS) is not None]
    assert sum(k.find(q("a:headEnd")) is not None and k.find(q("a:tailEnd")) is not None for k in both) == 2
    assert sum(k.find(q("a:tailEnd")) is not None for k in both) == 9


def navigation(folder):
    """Links stay where they were, on the objects that they belong to."""
    for name in ("madrid", "berlin"):
        x = Export(name, folder)
        x.common()
        x.complete()
        order = {s.part.partname: n for n, s in enumerate(x.slides)}
        last = len(x.slides) - 1
        # Slide of every page, and the first page of every slide
        home = [entry["slide"] - 1 for entry in x.report]
        jumps = {"previousslide": lambda n: max(0, n - 1), "nextslide": lambda n: min(last, n + 1), "firstslide": lambda n: 0, "lastslide": lambda n: last}
        for number, slide in enumerate(x.slides):
            tree = slide.shapes._spTree
            for shape in tree.findall(q("sp")):
                clear = shape.find("p:spPr/a:solidFill/a:srgbClr/a:alpha[@val='0']", NS) is not None
                assert not clear or shape.find("p:spPr/a:ln/a:solidFill", NS) is not None or words(shape), "a loose link area"
            groups = [g for g in tree.findall(q("grpSp")) if g.find("p:nvGrpSpPr/p:cNvPr", NS).get("name") == "ナビゲーション"]
            assert len(groups) <= 1 or not slide.slide_layout.name.startswith("資料のデザイン"), len(groups)
            # Where can one click, and where does it lead?
            spots = []
            for part, shapes_ in ((slide.slide_layout.part, slide.slide_layout.shapes._spTree), (slide.part, tree)):
                for shape in shapes(shapes_):
                    goals = set()
                    for link in shape.iter(q("a:hlinkClick")) if shape.tag != q("grpSp") else ():
                        action = (link.get("action") or "").partition("jump=")[2]
                        rel = part.rels[link.get(q("r:id"))] if link.get(q("r:id")) else None
                        if action in jumps:
                            goals.add(jumps[action](number))
                        elif rel is not None:
                            goals.add(rel.target_ref if rel.is_external else order[rel.target_part.partname])
                    if goals:
                        spots.append((place(shape), goals))
            with pymupdf.open(x.pdf) as doc:
                page = doc[home.index(number)]
                k = x.deck.slide_width / page.rect.width
                for link in page.get_links():
                    goal = link.get("uri") or home[link["page"]]
                    u, v = (k * (link["from"][i] + link["from"][i + 2]) / 2 for i in (0, 1))
                    found = [goals for (l, t, r, b), goals in spots if l <= u <= r and t <= v <= b]
                    assert goal == number or found and goal in found[-1], (name, number + 1, goal, found)
        # The symbols are one group of the layout. Only the parts for sections differ.
        layout = {s.slide_layout.part.partname: s.slide_layout for s in x.slides if s.slide_layout.name.startswith("資料のデザイン")}
        assert layout
        for one in layout.values():
            groups = [g for g in one.shapes._spTree.findall(q("grpSp")) if g.find("p:nvGrpSpPr/p:cNvPr", NS).get("name") == "ナビゲーション"]
            actions = {a.get("action") for g in groups for a in g.iter(q("a:hlinkClick"))}
            assert len(groups) == 1 and {"ppaction://hlinkshowjump?jump=" + k for k in (*jumps, "lastslideviewed")} <= actions, actions


if __name__ == "__main__":
    # Name cases to run only those. Separate processes may run side by side.
    cases = (
        columns, ornate, craft, vertical, flashy, formulas, inline, code, tables, lists, framed, classic, large,
        marks, family, charts, overlays, diagram, navigation,
    )  # fmt: skip
    chosen = [c for c in cases if c.__name__ in sys.argv[1:]] or cases
    with TemporaryDirectory() as tmp:
        for case in chosen:
            case(Path(tmp))
            print("PASS", case.__name__, flush=True)
