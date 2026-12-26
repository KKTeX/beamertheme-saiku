#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "pypdf>=5", "python-pptx>=1.0.2", "latex2mathml>=3.81", "mathml2omml==0.0.2", "regex>=2023.0", "pymupdf>=1.25", "fonttools>=4.50", "skia-pathops>=0.8", "numpy>=1.26", "pillow>=10"]
# ///
"""Run from the repository root with uv run tools/test-pptx.py."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from saikupptx.common import NS, add, q, xml
from saikupptx.extras import SOURCE, options
from saikupptx.read_timing import cues, points
from saikupptx.render import read_package
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches
from pypdf import PdfReader

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent


def run(*args):
    subprocess.run([sys.executable, TOOLS / "saiku-pptx.py", *args], check=True)


def compile_tex(file, folder):
    env = os.environ.copy()
    env["TEXINPUTS"] = str(ROOT / "tex") + os.pathsep + env.get("TEXINPUTS", "")
    subprocess.run(
        [
            "latexmk",
            "-lualatex",
            "-interaction=nonstopmode",
            "-halt-on-error",
            "-outdir=" + str(folder),
            file.name,
        ],
        cwd=file.parent,
        env=env,
        check=True,
        stdout=subprocess.PIPE,
    )
    return folder / (file.stem + ".pdf")


def advanced(folder):
    tex = ROOT / "examples/advanced-demo.tex"
    before = compile_tex(tex, folder)
    deck = folder / "advanced.pptx"
    report = folder / "export.json"
    run("export", before, deck, "--strict", "--report", report)
    stats = json.loads(report.read_text())
    assert sum(p["svg"] for p in stats) == 59
    assert sum(p["events"] for p in stats) == 24
    parts, names, w, h = read_package(deck)
    assert (w, h) == (12192000, 6858000)
    assert SOURCE not in parts
    for name in names:
        root = xml(parts[name])
        ids = {el.get("id") for el in root.iter(q("cNvPr"))}
        assert all(el.get("spid") in ids for el in root.iter(q("spTgt")))
        clocks = [n.get("id") for n in root.iter(q("cTn"))]
        assert len(set(clocks)) == len(clocks)
    # Validate actual native markup even if all round-trip extensions are removed.
    root = xml(parts[names[6]])
    paths = [points(m.get("path")) for m in root.iter(q("animMotion"))]
    assert paths[0][-1] == paths[1][0] and paths[1][-1] == paths[2][0]
    assert paths[2][-1] == (0, 0)
    assert abs(paths[1][-1][0] - 0.675) < 0.001
    root.remove(root.find(q("extLst")))
    lines = cues(root, {str(i): "s" + str(i) for i in range(2, 7)}, 9 / 16, [])
    assert len(lines) == 5 and sum("start=click" in line for line in lines) == 3
    assert "move={-648,0}" in lines[2] and "delay=1.18" in lines[-1]
    root = xml(parts[names[5]])
    assert len(root.findall(".//p:cTn[@nodeType='interactiveSeq']", NS)) == 2
    project = folder / "imported"
    run("import", deck, project, "--strict")
    after = compile_tex(project / "main.tex", folder)
    subprocess.run(["node", TOOLS / "test-pptx-frames.mjs", before, after], check=True)
    run("update", project, folder / "copy.pptx", "--strict")
    assert deck.read_bytes() == (folder / "copy.pptx").read_bytes()


def native(folder):
    # Independent fixture. PowerPoint uses both indefinite and onBegin on
    # an automatic first group, and an enclosing par for an after-effect.
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    slide.notes_slide.notes_text_frame.text = "ノートと書式を保持"
    box = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(1), Inches(1), Inches(7), Inches(4))
    box.text = "Introduction\n日本語\nConclusion"
    box.name = r"!!x\input{attack}"
    box.text_frame.paragraphs[0].runs[0].font.bold = True
    timing = add(slide._element, "timing")
    seq = add(add(add(timing, "tnLst"), "seq"), "cTn", id=1, nodeType="mainSeq")
    steps = add(seq, "childTnLst")
    for n in range(3):
        if n < 2:
            step = add(add(steps, "par"), "cTn", id=n + 2)
            conditions = add(step, "stCondLst")
            add(conditions, "cond", delay="indefinite")
            if n == 0:
                add(add(conditions, "cond", evt="onBegin", delay=0), "tn", val=1)
            children = add(step, "childTnLst")
        group = add(add(children, "par"), "cTn", id=n + 10)
        add(add(group, "stCondLst"), "cond", delay=450 if n == 2 else 0)
        effect = add(
            add(add(group, "childTnLst"), "par"),
            "cTn",
            id=n + 20,
            presetClass="entr",
            presetID=10,
            nodeType=["withEffect", "clickEffect", "afterEffect"][n],
        )
        entry = add(add(effect, "childTnLst"), "animEffect", transition="in", filter="fade")
        bh = add(entry, "cBhvr")
        add(bh, "cTn", id=n + 30, dur=[550, 450, 700][n])
        target = add(add(bh, "tgtEl"), "spTgt", spid=box.shape_id)
        add(add(target, "txEl"), "pRg", st=n, end=n)
    file = folder / "native.pptx"
    deck.save(file)
    dest = folder / "native"
    run("import", file, dest, "--strict")
    text = (dest / "main.tex").read_text()
    assert "attack" not in text
    assert "s2.p0}{start=with,in=fade,duration=0.55" in text
    assert "s2.p1}{start=click,in=fade,duration=0.45" in text
    assert "s2.p2}{start=with,in=fade,duration=0.7,ease=linear,delay=0.45" in text
    pdf = PdfReader(dest / "layers.pdf")
    assert len(pdf.pages) == 5
    for p, expected in zip(list(pdf.pages)[2:], box.text.splitlines(), strict=True):
        assert p.extract_text().strip() == expected
    src = dest / "text.json"
    src.write_text(src.read_text().replace("Introduction", "Opening"))
    (dest / "main.tex").write_text(
        text.replace("duration=0.55", "duration=0.9").replace(r"\saikuPlace{0}{0}", r"\saikuPlace{24}{-12}")
    )
    output = folder / "edited.pptx"
    main = (dest / "main.tex").read_bytes()
    run("refresh", dest, "--strict")
    assert (dest / "main.tex").read_bytes() == main
    assert (dest / "original.pptx").read_bytes() == file.read_bytes()
    assert PdfReader(dest / "layers.pdf").pages[2].extract_text().strip() == "Opening"
    report = folder / "retiming.json"
    run("update", dest, output, "--strict", "--report", report)
    assert json.loads(report.read_text())[0]["timing"] == "retimed"
    view = Presentation(output).slides[0]
    assert view.shapes[0].text.startswith("Opening")
    assert view.shapes[0].text_frame.paragraphs[0].runs[0].font.bold
    assert view.shapes[0].left == box.left + round(deck.slide_width * 24 / 960)
    assert view.shapes[0].top == box.top - round(deck.slide_width * 12 / 960)
    with ZipFile(file) as a, ZipFile(output) as b:
        assert [n for n in a.namelist() if a.read(n) != b.read(n)] == ["ppt/slides/slide1.xml"]
        root = xml(b.read("ppt/slides/slide1.xml"))
        assert root.find(".//p:animEffect/p:cBhvr/p:cTn", NS).get("dur") == "900"
        assert [el.get("st") for el in root.findall(".//p:animEffect//p:pRg", NS)] == ["0", "1", "2"]
        assert root.find(".//p:cTn[@id='22'][@nodeType='afterEffect']", NS) is not None


def editable(folder):
    tex = folder / "math.tex"
    tex.write_text(r"""\documentclass{beamer}
\usepackage{saiku}
\setbeamertemplate{navigation symbols}{}
\begin{document}
\begin{frame}
\saikuanimate[id=title,in=rise]{解の公式}\par
\saikuanimate[id=formula,in=wipe]{$x=\frac{-b\pm\sqrt{b^2-4ac}}{2a}$}\par
\saikuobject{latin}{Editable text}\par
\saikuobject{mixed}{数式 $a^2$}
\end{frame}
\end{document}
""")
    path = folder / "math.pptx"
    report = folder / "math.json"
    run("export", tex, path, "--editable", "--strict", "--report", report)
    data = json.loads(report.read_text())[0]
    assert (data["text"], data["equations"], data["events"]) == (3, 2, 2)
    parts, names, *_ = read_package(path)
    assert SOURCE not in parts
    slide = xml(parts[names[0]])
    # Other programs read a second version of the paragraph that holds a formula.
    seen = [t for t in slide.iter(q("a:t")) if next(t.iterancestors(q("mc:Fallback")), None) is None]
    # A zero width space keeps formulas within a line in text style.
    words = [t.text for t in seen if t.text.strip("\u200b ")]
    assert words == ["解の公式", "Editable text", "数式"], words
    for name in ("m:f", "m:rad", "m:sSup", "m:deg"):
        assert slide.find(".//a14:m//" + name, NS) is not None
    pic = slide.find(".//mc:Fallback/p:pic/p:nvPicPr/p:cNvPr", NS)
    math = slide.find(".//mc:Choice/p:sp/p:nvSpPr/p:cNvPr", NS)
    assert math.get("id") == pic.get("id")
    assert slide.find(f".//p:spTgt[@spid='{math.get('id')}']", NS) is not None
    # Text and formula are one paragraph of one object.
    mixed = slide.find(".//mc:Choice/p:sp/p:nvSpPr/p:cNvPr[@name='!!mixed']/../..", NS)
    assert mixed is not None and mixed.find("p:txBody/a:p/a14:m/m:oMath/m:sSup", NS) is not None

    edit_objects(folder, path)


def edit_objects(folder, path):
    project = folder / "editable"
    run("import", path, project, "--editable", "--strict")
    original = folder / "unchanged.pptx"
    run("update", project, original, "--strict")
    assert original.read_bytes() == path.read_bytes()
    fields = project / "objects.tex"
    source = fields.read_text()
    assert r"\sqrt" in source and r"\frac" in source and r"\saikuTextDef" in source
    fields.write_text(source.replace("数式", "比較").replace("a^{2}", "a^{3}").replace("4ac", "7ac"))
    out = folder / "changed.pptx"
    run("update", project, out, "--strict")
    other = folder / "other"
    run("import", out, other, "--editable", "--strict")
    actual = (other / "objects.tex").read_text()
    assert "比較" in actual and "a^{3}" in actual and "7ac" in actual
    # Fully native slides have no PDF dependency for typesetting.
    assert r"\saikuNative{1}" in (other / "layout.tex").read_text()
    (other / "layers.pdf").rename(other / "reference.pdf")
    assert len(PdfReader(compile_tex(other / "main.tex", folder / "math-build")).pages) == 1
    (other / "objects.tex").write_text(actual.replace("a^{3}", r"\begin{matrix}a & b \\ c & d\end{matrix}"))
    run("update", other, out, "--strict")
    parts, names, *_ = read_package(out)
    assert len(xml(parts[names[0]]).findall(".//m:mr", NS)) == 2
    tex = other / "main.tex"
    tex.write_text(
        tex.read_text().replace(
            r"\end{document}",
            r"""\begin{frame}[plain]
追加の式は $y=2x+3$ です。
\saikuanimate[id=new,in=fade]{確認}
\end{frame}
\end{document}""",
        )
    )
    run("update", other, out, "--strict")
    added, pages, *_ = read_package(out)
    assert len(pages) == 2 and added[names[0]] == parts[names[0]]
    root = xml(added[pages[1]])
    assert root.find(".//p:animEffect", NS) is not None
    assert root.find(".//m:oMath", NS) is not None
    assert "確認" in [el.text for el in root.iter(q("a:t"))]


def office(folder):
    import re
    from io import BytesIO

    from saikupptx.office import X
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE

    p = Presentation()
    s = p.slides.add_slide(p.slide_layouts[1])
    s.shapes.title.text = "一次関数とグラフ"
    s.placeholders[1].text = "傾きと切片\n文字 & 記号 30% #1"
    s.notes_slide.notes_text_frame.text = "導入で例を説明"
    s = p.slides.add_slide(p.slide_layouts[6])
    table = s.shapes.add_table(3, 2, Inches(0.5), Inches(1), Inches(3.5), Inches(3)).table
    for i, (a, b) in enumerate([("年度", "値"), ("2024年", "32"), ("2025年", "51")]):
        for j, label in enumerate((a, b)):
            table.cell(i, j).text = label
    data = CategoryChartData()
    data.categories = ["2024", "2025"]
    data.add_series("A", (32, 51))
    data.add_series("B", (23, 31))
    s.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(4.5), Inches(1), Inches(5), Inches(4), data)
    f = s.shapes.add_shape(MSO_SHAPE.OVAL, Inches(0.5), Inches(4.4), Inches(1.2), Inches(1.2))
    f.fill.solid()
    f.fill.fore_color.rgb = RGBColor(30, 130, 202)
    f.line.fill.background()
    src = folder / "office.pptx"
    p.save(src)
    project = folder / "office"
    run("import", src, project, "--strict", "--editable")
    fields = project / "objects.tex"
    assert r"文字 \& 記号 30\% \#1" in fields.read_text()
    fields.write_text(
        fields.read_text()
        .replace("{51}", "{72}")
        .replace("一次関数", "関数")
        .replace("導入で例を説明", "導入の例を更新")
        .replace("green,130", "green,185")
    )
    tex = project / "main.tex"
    source = tex.read_text().replace(r"\saikuPlace{0}{0}", r"\saikuPlace{18}{0}", 1)
    frames = re.findall(r"^\\begin\{frame\}.*?^\\end\{frame\}", source, re.MULTILINE | re.DOTALL)
    tex.write_text(source.replace("\n\n".join(frames), "\n\n".join(reversed(frames))))
    layout = (project / "layout.tex").read_text()
    assert r"\begin{axis}" in layout and r"\begin{tabular}" in layout
    assert len(PdfReader(compile_tex(tex, folder / "office-build")).pages) == 2
    out = folder / "updated-office.pptx"
    run("update", project, out, "--strict")
    deck = Presentation(out)
    slide = deck.slides[0]
    assert slide.shapes[0].table.cell(2, 1).text == "72"
    assert slide.shapes[1].chart.series[0].values[1] == 72
    assert slide.shapes[2].fill.fore_color.rgb == RGBColor(30, 185, 202)
    assert deck.slides[1].shapes.title.text == "関数とグラフ"
    assert deck.slides[1].shapes.title.left == p.slides[0].shapes.title.left + round(18 * p.slide_width / 960)
    assert deck.slides[1].notes_slide.notes_text_frame.text == "導入の例を更新"
    with ZipFile(out) as archive:
        book = next(n for n in archive.namelist() if n.endswith(".xlsx"))
        with ZipFile(BytesIO(archive.read(book))) as data:
            root = xml(data.read("xl/worksheets/sheet1.xml"))
            assert root.find(".//" + X + "c[@r='B3']/" + X + "v").text == "72"
    parts, names, *_ = read_package(out)
    tex.write_text(
        tex.read_text().replace(
            frames[0],
            frames[0].replace(
                r"\end{tikzpicture}",
                r"\node at (current page.center) {追加の式 $z=2x+1$};" + "\n" + r"\end{tikzpicture}",
            ),
        )
    )
    run("update", project, out, "--rebuild-slide", "1", "--strict")
    changed, order, *_ = read_package(out)
    assert names == order and changed[names[0]] == parts[names[0]]
    assert xml(changed[names[1]]).find(".//m:oMath", NS) is not None
    assert Presentation(out).slides[1].notes_slide.notes_text_frame.text == "導入の例を更新"
    tex.write_text(source.replace(frames[1], ""))
    run("update", project, out, "--strict")
    deck = Presentation(out)
    assert len(deck.slides) == 1 and deck.slides[0].notes_slide.notes_text_frame.text == "導入の例を更新"
    assert not any(n.endswith(".xlsx") for n in read_package(out)[0])


def resilience(folder):
    from unittest.mock import patch

    import pymupdf
    from saikupptx.importer import convert, refresh
    from saikupptx.render import STRICT, URI_ROOTS, write_package

    src = folder / "strict.pptx"
    parts, _names, *_ = read_package(folder / "math.pptx")
    for name in parts:
        if name.endswith((".xml", ".rels")):
            for short, long in URI_ROOTS.items():
                parts[name] = parts[name].replace(long, STRICT + short)
    write_package(src, parts)
    project = folder / "rescue"
    with patch.dict(os.environ, SOFFICE=str(folder / "missing")):
        report = convert(src, project, False, True)
        assert report[0]["warnings"] and report[0]["events"] == 2
        layers = PdfReader(project / "layers.pdf")
        assert len(layers.pages) == 1 + report[0]["layers"]
        data = json.loads((project / "text.json").read_text())
        next(iter(data[0].values()))[0] = "更新"
        (project / "text.json").write_text(json.dumps(data))
        refresh(project, False)
        assert "更新" in (project / "objects.tex").read_text()
        next(iter(data[0].values()))[0] = "再編集"
        (project / "text.json").write_text(json.dumps(data))
        refresh(project, False)
        obj = project / "objects.tex"
        assert "再編集" in obj.read_text()
        obj.write_text(obj.read_text().replace("再編集", "三回目"))
        refresh(project, False)
        assert "三回目" in (project / "text.json").read_text()
        obj.write_text(obj.read_text().replace("三回目", "TeX 側"))
        (project / "text.json").write_text(json.dumps(data))
        try:
            refresh(project, False)
        except ValueError as exc:
            assert "Conflicting edits" in str(exc)
        else:
            raise AssertionError("conflicting changes were silently overwritten")
        try:
            convert(src, folder / "must-fail", True, True)
        except ValueError:
            assert not (folder / "must-fail").exists()
        else:
            raise AssertionError("strict accepted approximate rendering")
    pdf = folder / "mixed.pdf"
    with pymupdf.open() as doc:
        for w, h in [(720, 405), (405, 720)]:
            page = doc.new_page(width=w, height=h)
            page.insert_text((36, 60), "Hello")
            page.draw_rect((60, 90, 210, 240), fill=(1, 0, 0))
        doc.save(pdf)
    out = folder / "mixed.pptx"
    run("export", pdf, out, "--editable")
    pres = Presentation(out)
    assert len(pres.slides) == 2
    assert any(shape.has_text_frame and shape.text == "Hello" for shape in pres.slides[1].shapes)
    assert all(shape.left >= pres.slide_width * 0.34 - 10 for shape in pres.slides[1].shapes)
    # Simulate a machine without Node.js, Chromium, or the mutool executable.
    from saikupptx.exporter import export

    with patch.dict(os.environ, PATH=""):
        report = export(pdf, folder / "no-browser.pptx", 960, editable=True)
    assert all(record["warnings"] and record["text"] == 1 and record["paths"] >= 1 for record in report)


def word_builds(folder):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    timing = add(slide._element, "timing")
    seq = add(add(add(timing, "tnLst"), "seq"), "cTn", id=1, nodeType="mainSeq")
    steps = add(seq, "childTnLst")
    for i, (mode, text) in enumerate([("lt", "放物線の式"), ("wd", "Read one word")]):
        box = slide.shapes.add_textbox(Inches(1), Inches(1 + i), Inches(7), Inches(1))
        box.text = text
        if i:
            p = box.text_frame.paragraphs[0]
            p.runs[0].text = "Read o"
            p.add_run().text = "ne word"
            p.runs[1].font.bold = True
        step = add(add(steps, "par"), "cTn", id=2 + i)
        add(add(step, "stCondLst"), "cond", delay="indefinite")
        effect = add(
            add(add(step, "childTnLst"), "par"),
            "cTn",
            id=5 + i,
            presetClass="entr",
            presetID=10,
            nodeType="clickEffect",
        )
        add(add(effect, "iterate", type=mode, backwards=i), "tmPct", val=10000)
        bh = add(add(add(effect, "childTnLst"), "animEffect", transition="in", filter="fade"), "cBhvr")
        add(bh, "cTn", id=7 + i, dur=600 if not i else 450)
        add(add(bh, "tgtEl"), "spTgt", spid=box.shape_id)
    path = folder / "words.pptx"
    deck.save(path)
    project = folder / "words"
    run("import", path, project, "--strict", "--editable")
    layout = (project / "layout.tex").read_text()
    assert r"\saikuRange{" in layout and r"\phantom{" in layout
    assert layout.count(r"\saikuNative{") == 11
    text = PdfReader(compile_tex(project / "main.tex", folder / "word-build")).pages[0].extract_text()
    assert all(text.count(c) == 1 for c in "放物線の式")
    assert "Readoneword" in "".join(text.split())
    lines = (project / "main.tex").read_text()
    assert lines.count(r"\saikuplay{") == 8 and lines.count("start=click") == 2
    assert "s2.c4-4}{start=with,in=fade,duration=0.6,ease=linear,delay=0.24" in lines
    words_id = "s" + str(box.shape_id)
    assert words_id + ".c9-12}{start=click" in lines
    assert words_id + ".c0-3}{start=with,in=fade,duration=0.45,ease=linear,delay=0.09" in lines
    layers = [p.extract_text().strip() for p in PdfReader(project / "layers.pdf").pages]
    assert layers[2:7] == list("放物線の式") and layers[-3:] == ["Read", "one", "word"], layers
    (project / "main.tex").write_text(lines.replace("duration=0.6,", "duration=0.9,"))
    out = folder / "words-retimed.pptx"
    run("update", project, out, "--strict")
    slide = xml(read_package(out)[0]["ppt/slides/slide1.xml"])
    assert slide.find(".//p:iterate[@type='lt']/p:tmAbs[@val='60']", NS) is not None
    assert slide.find(".//p:iterate[@type='wd'][@backwards='1']/p:tmPct[@val='10000']", NS) is not None
    assert slide.find(".//p:cTn[@id='7'][@dur='900']", NS) is not None


def controls(folder):
    tex = folder / "effects.tex"
    tex.write_text(r"""\documentclass{beamer}
\usepackage{saiku}
\setbeamertemplate{navigation symbols}{}
\begin{document}
\begin{frame}
\saikuanimate[id=dot,route={12.25/-20.125,50/0},duration=.75,repeat=3,reverse]{AB}
\saikuanimate[id=out,in=fade,out=wipe,start=click,out-start=after,duration=.4]{CD}
\hyperlink{target}{Go}
\end{frame}
\begin{frame}
\hypertarget{target}{Destination}
\end{frame}
\end{document}
""")
    deck = folder / "controls.pptx"
    run("export", tex, deck, "--embed-source", "--strict")
    root = xml(read_package(deck)[0]["ppt/slides/slide1.xml"])
    assert root.find(".//p:cTn[@repeatCount='3000'][@autoRev='1']", NS) is not None
    assert root.find(".//p:animEffect[@transition='out']", NS) is not None
    pts = points(root.find(".//p:animMotion", NS).get("path"))
    assert abs(pts[1][0] * 960 - 12.25) < 0.001
    project = folder / "controls"
    run("import", deck, project, "--strict")
    assert (project / "source.tex.txt").read_bytes() == tex.read_bytes()
    assert "route={12.25/-20.125,50/0}" in (project / "main.tex").read_text()
    link = root.find(".//p:cNvPr[@name='saiku.internal-link']", NS)
    rect = link.getparent().getparent().find("p:spPr/a:xfrm", NS)
    expected = [
        int(node.get(attr)) for node, attrs in zip(rect, [("x", "y"), ("cx", "cy")]) for attr in attrs
    ]
    pdf = PdfReader(compile_tex(project / "main.tex", folder)).pages[0]
    annot = next(a.get_object() for a in pdf["/Annots"] if a.get_object()["/Subtype"] == "/Link")
    left, bottom, right, top = map(float, annot["/Rect"])
    actual = [left, float(pdf.mediabox.height) - top, right - left, top - bottom]
    width = read_package(deck)[2]
    for a, b in zip(actual, expected, strict=True):
        assert abs(a / float(pdf.mediabox.width) - b / width) * 960 < 0.02
    assert len(points("M 0 0 C .1 0 .2 .3 .4 -.2 E")) == 33
    for injection in [r"\input{attack}", "^^5cinput", "fade}%"]:
        try:
            options(json.dumps({"in": injection}))
        except ValueError:
            continue
        raise AssertionError("untrusted TeX accepted")


if __name__ == "__main__":
    # Name cases to run only those. Separate processes may run side by side.
    cases = editable, office, resilience, word_builds, native, controls, advanced
    chosen = [c for c in cases if c.__name__ in sys.argv[1:]] or cases
    with TemporaryDirectory() as tmp:
        for case in chosen:
            case(Path(tmp))
            print("PASS", case.__name__, flush=True)
