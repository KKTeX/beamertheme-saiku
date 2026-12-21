#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "python-pptx>=1.0.2"]
# ///
"""Standalone SVG / DrawingML / TikZ regression checks. No PowerPoint required."""

import argparse
import re
import subprocess
import unittest
from collections import Counter
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from saikupptx.common import NS, add, q
from saikupptx.drawing import SVG, apply_tikz, native_path, tikz
from lxml import etree as ET
from pptx import Presentation
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE

UNIT = 12700
SCALE = 1 / UNIT
BOUND = (8, 5, 200, 100)
ROOT = Path(__file__).resolve().parents[1]


def native(d, **attrs):
    el = ET.Element(SVG + "path", d=d, attrib={k.replace("_", "-"): v for k, v in attrs.items()})
    return native_path(el, BOUND, UNIT, 42, "a & b")


def line(geom):
    return geom.find("p:spPr/a:ln", NS)


def preset(geom):
    return geom.find("p:spPr/a:prstGeom", NS).get("prst")


class DrawingTests(unittest.TestCase):
    def test_absolute_placement_and_edit(self):
        shape = native(
            "M2 3H32V13H2Z",
            transform="matrix(2,0,0,-2,10,60)",
            fill="#123456",
            fill_opacity=".25",
            stroke="#abc",
            stroke_width="1.5",
        )
        self.assertEqual(preset(shape), "rect")
        identity = shape.find("p:nvSpPr/p:cNvPr", NS)
        self.assertEqual((identity.get("id"), identity.get("name")), ("42", "a & b"))
        code = tikz(shape, SCALE)
        self.assertIn("(14,34) rectangle (74,54)", code)
        self.assertIn("fill opacity=0.25", code)
        self.assertIn(r"line width=3\saikuunit", code)
        edit = code.replace("(14,34)", "(12,28)").replace("red,18;", "red,201;")
        edit = edit.replace("opacity=0.25", "opacity=0.6").replace("width=3", "width=4")
        self.assertTrue(apply_tikz(shape, code, edit, SCALE))
        self.assertEqual(tikz(shape, SCALE), edit)
        self.assertEqual(shape.find(".//a:ext", NS).get("cx"), str(62 * UNIT))
        self.assertEqual(line(shape).get("w"), str(4 * UNIT))
        self.assertEqual(shape.find(".//a:srgbClr", NS).get("val"), "C93456")
        self.assertEqual(shape.find(".//a:alpha", NS).get("val"), "60000")

    def test_freeform(self):
        shape = native(
            "m4 10 5 0c1-3 5-3 6 0s4 3 5 0z M2 10q3 6 6 0t6 0",
            fill="#f80",
            stroke="#124",
            stroke_width="2",
            stroke_dasharray="4,2",
            stroke_linecap="round",
            stroke_opacity=".75",
            stroke_linejoin="bevel",
        )
        self.assertEqual(len(shape.findall(".//a:moveTo", NS)), 2)
        self.assertEqual(len(shape.findall(".//a:quadBezTo", NS)), 2)
        self.assertEqual(len(shape.findall(".//a:cubicBezTo", NS)), 2)
        code = tikz(shape, SCALE)
        self.assertIn("(10,7) and (14,7) .. (15,10)", code)
        self.assertIn("(4,14) and (6,14) .. (8,10)", code)
        self.assertIn(r"dash pattern=on 4\saikuunit off 2\saikuunit", code)
        edit = code.replace("(10,7)", "(-2,4)").replace("off 2", "off 5").replace("bevel", "round")
        self.assertTrue(apply_tikz(shape, code, edit, SCALE))
        self.assertEqual(tikz(shape, SCALE), edit)
        self.assertEqual(len(shape.findall(".//a:cubicBezTo", NS)), 4)
        self.assertEqual(shape.find(".//a:ds", NS).get("sp"), "250000")
        self.assertEqual(shape.find(".//a:off", NS).get("x"), str(-2 * UNIT))

    def test_numeric_arc_and_local_units(self):
        shape = native("M10 10H30V20", stroke="#231", fill="none")
        path = shape.find(".//a:path", NS)
        path.clear()
        path.set("w", "100")
        path.set("h", "100")
        add(add(path, "a:moveTo"), "a:pt", x=100, y=0)
        add(path, "a:arcTo", wR=100, hR=100, stAng=0, swAng=5400000)
        code = tikz(shape, SCALE)
        self.assertIn("(30,10) .. controls", code)
        self.assertTrue(code.endswith(".. (10,20);"))
        self.assertTrue(apply_tikz(shape, code, code.replace("(10,20)", "(12,22)"), SCALE))
        self.assertTrue(tikz(shape, SCALE).endswith(".. (12,22);"))

    def test_connector(self):
        p = Presentation()
        slide = p.slides.add_slide(p.slide_layouts[6])
        shape = slide.shapes.add_connector(
            MSO_CONNECTOR.STRAIGHT, UNIT * 50, UNIT * 10, UNIT * 5, UNIT * 10
        )._element
        pen = add(shape.find(q("spPr")), "a:ln", w=UNIT)
        add(pen, "a:headEnd", type="arrow")
        add(pen, "a:tailEnd", type="triangle", w="lg")
        code = tikz(shape, SCALE)
        self.assertIn("<-latex] (50,10) -- (5,10)", code)
        edit = code.replace("<-latex", "-stealth").replace("(5,10)", "(12,30)")
        self.assertTrue(apply_tikz(shape, code, edit, SCALE))
        self.assertEqual(tikz(shape, SCALE), edit)
        self.assertEqual(line(shape).find(q("a:tailEnd")).get("w"), "lg")
        self.assertEqual(shape.tag, q("cxnSp"))
        self.assertEqual(preset(shape), "line")

    def test_presets(self):
        p = Presentation()
        slide = p.slides.add_slide(p.slide_layouts[6])
        for kind, token in [
            (MSO_SHAPE.DIAMOND, "-- cycle"),
            (MSO_SHAPE.OVAL, "ellipse"),
            (MSO_SHAPE.ROUNDED_RECTANGLE, "rounded corners"),
            (MSO_SHAPE.ISOSCELES_TRIANGLE, "-- cycle"),
            (MSO_SHAPE.DOWN_ARROW, "-- cycle"),
        ]:
            shape = slide.shapes.add_shape(kind, 0, 0, UNIT * 100, UNIT * 50)._element
            code = tikz(shape, SCALE)
            self.assertIn(token, code)
            edit = code.replace("red,79;", "red,99;")
            if kind == MSO_SHAPE.OVAL:
                edit = edit.replace("x radius=50", "x radius=45")
            self.assertTrue(apply_tikz(shape, code, edit, SCALE))
            self.assertEqual(tikz(shape, SCALE), edit)
        # Reopen a real package with the modified shapes.
        data = BytesIO()
        p.save(data)
        self.assertEqual(len(Presentation(data).slides[0].shapes), 5)

    def test_rotation_and_preservation(self):
        shape = native("M0 0H40V20H0Z", fill="#345")
        shape.find(".//a:xfrm", NS).set("rot", str(90 * 60000))
        add(add(add(shape, "txBody"), "a:p"), "a:r")
        old = tikz(shape, SCALE)
        self.assertIn("(10,-10) rectangle (30,30)", old)
        initial = ET.tostring(shape)
        self.assertTrue(apply_tikz(shape, old, old, SCALE))
        self.assertEqual(initial, ET.tostring(shape))
        edit = old.replace("red,51;", "red,101;")
        self.assertTrue(apply_tikz(shape, old, edit, SCALE))
        self.assertEqual(ET.tostring(shape), initial.replace(b"334455", b"654455"))
        moved = edit.replace("(10,-10)", "(15,10)").replace("(30,30)", "(35,50)")
        self.assertTrue(apply_tikz(shape, edit, moved, SCALE))
        self.assertEqual(tikz(shape, SCALE), moved)
        self.assertEqual(shape.find(".//a:xfrm", NS).get("rot"), str(90 * 60000))

    def test_theme_and_per_path_fill(self):
        p = Presentation()
        slide = p.slides.add_slide(p.slide_layouts[6])
        shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, UNIT * 30, UNIT * 15)._element
        code = tikz(shape, SCALE)
        edit = code.replace("red,79;", "red,123;", 1)
        self.assertTrue(apply_tikz(shape, code, edit, SCALE))
        self.assertIsNone(line(shape))  # The outline is still inherited.
        self.assertEqual(tikz(shape, SCALE), edit)
        shape = native("M0 0H5V10Z", fill="#123", stroke="#456")
        shape.find(".//a:path", NS).set("fill", "none")
        code = tikz(shape, SCALE)
        self.assertNotIn("fill=", code)
        edit = code.replace("draw=", "fill={rgb,255:red,64;green,88;blue,17},draw=")
        self.assertTrue(apply_tikz(shape, code, edit, SCALE))
        self.assertEqual(tikz(shape, SCALE), edit)

    def test_unsafe_or_unsupported(self):
        for d, attrs in [
            ("M1 1", {}),
            ("M0 0 X1 1", {}),
            ("M0 0L1 2", {"fill": "url(#f)"}),
            ("M0 0H4", {"data_text": "A"}),
            ("M0 0H4", {"stroke": "#ffe", "transform": "matrix(2,0,0,1,1,1)"}),
            ("M0 0 L1e999 0", {}),
            ("M2 2Q0 0 1", {}),
        ]:
            self.assertIsNone(native(d, **attrs))
        shape = native("M0 0L5 10L10 0Z", fill="#123", stroke="#ffc")
        before = tikz(shape, SCALE)
        original = ET.tostring(shape)
        for bad in [
            before + r"\input{file}",
            before.replace("red,17;", "red,256;"),
            before.replace("(0,0)", "(0,1+2)"),
            before.replace("line width=", "line width=-"),
            before.replace("-- cycle", "node {abc}"),
            before.replace("draw=", "unknown="),
        ]:
            self.assertFalse(apply_tikz(shape, before, bad, SCALE))
            self.assertEqual(ET.tostring(shape), original)
        for tag, attr in [("pt", "x"), ("srgbClr", "val"), ("ln", "cap"), ("off", "x"), ("ext", "cx")]:
            invalid = deepcopy(shape)
            invalid.find(".//a:" + tag, NS).set(attr, r"0};\input{file}%")
            self.assertIsNone(tikz(invalid, SCALE))
        add(line(shape), "a:tailEnd", type=r">\input{file}")
        self.assertIsNone(tikz(shape, SCALE))


def demo(files, tex):
    """Optionally check real prebuilt demo PDFs using a private scratch folder."""
    with TemporaryDirectory(dir=ROOT / "build/tests/pptx-drawing") as tmp:
        folder = Path(tmp)
        commands = []
        for source in files:
            counts = Counter()
            subprocess.run(
                ["mutool", "draw", "-q", "-F", "svg", "-o", str(folder / "page-%d.svg"), str(source)],
                check=True,
            )
            for page in sorted(folder.glob("page-*.svg")):
                root = ET.parse(page, ET.XMLParser(resolve_entities=False, no_network=True)).getroot()
                bounds = tuple(map(float, root.get("viewBox").split()))
                for i, el in enumerate(root.iter(SVG + "path"), 2):
                    if el.get("id") or any(
                        parent.tag in (SVG + "defs", SVG + "clipPath") for parent in el.iterancestors()
                    ):
                        continue
                    shape = native_path(el, bounds, 960 * UNIT / bounds[2], i, "path")
                    assert shape is not None, (source, page.name, i, el.get("d")[:80])
                    code = tikz(shape, SCALE)
                    assert code, (source, page.name, i)
                    edit = re.sub(r"red,([0-9]+)", lambda m: f"red,{255 - int(m[1])}", code)
                    assert edit != code and apply_tikz(shape, code, edit, SCALE), (source, page.name, i)
                    assert tikz(shape, SCALE) == edit, (source, page.name, i)
                    counts[preset(shape) if shape.find(".//a:prstGeom", NS) is not None else "custom"] += 1
                    commands.append(code)
                page.unlink()
            assert counts, source
            print(source.name, sum(counts.values()), dict(counts))
        if tex:
            commands += [
                r"\path[draw={rgb,255:red,55;green,13;blue,88},line width=1\saikuunit,<-latex] (0,0) -- (15,14);",
                r"\path[draw={rgb,255:red,0;green,0;blue,0},line width=1\saikuunit,-stealth] (0,0) -- (40,14);",
            ]
            doc = [
                r"\documentclass{article}\usepackage{tikz}",
                r"\newdimen\saikuunit\saikuunit=.4bp",
                r"\begin{document}\begin{tikzpicture}[x=\saikuunit,y=-\saikuunit]",
            ]
            doc += [r"\def\saikuPath{" + code + r"}\saikuPath" for code in commands]
            doc.append(r"\end{tikzpicture}\end{document}")
            (folder / "paths.tex").write_text("\n".join(doc), encoding="ascii")
            subprocess.run(
                ["lualatex", "-halt-on-error", "-interaction=batchmode", "-no-shell-escape", "paths.tex"],
                cwd=folder,
                check=True,
            )
            print("LuaLaTeX OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", nargs="*", type=Path)
    parser.add_argument("--tex", action="store_true", help="also typeset the extracted drawings")
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(DrawingTests)
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise SystemExit(1)
    if args.pdf or args.tex:
        (ROOT / "build/tests/pptx-drawing").mkdir(parents=True, exist_ok=True)
        demo(args.pdf, args.tex)
