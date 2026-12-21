# /// script
# requires-python = ">=3.10"
# dependencies = ["pillow>=10"]
# ///
"""Validate the measurement fixture and normalize its slide-size label only."""

import json
import math
import posixpath
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PIL import Image

ref = json.loads(Path("reference.json").read_text())
markers = ref["markers"]
bounds = {}
prev_bottom = 0
for name, m in markers.items():
    assert m["width"] >= 28 and m["height"] >= 14
    edges = []
    for i, s in enumerate(m["samples"]):
        assert s["t"] == i / 50
        angle = math.radians(s["angle"])
        co, si = abs(math.cos(angle)), abs(math.sin(angle))
        dx = (m["width"] * co + m["height"] * si) * s["scale"] / 2
        dy = (m["width"] * si + m["height"] * co) * s["scale"] / 2
        edges.append([s["x"] - dx, s["y"] - dy, s["x"] + dx, s["y"] + dy])
    left, top = min(r[0] for r in edges), min(r[1] for r in edges)
    right, bottom = max(r[2] for r in edges), max(r[3] for r in edges)
    assert 32 < left < right < 928 and 32 < top < bottom < 508
    assert top > prev_bottom, (name, top, prev_bottom)
    prev_bottom = bottom
    bounds[name] = [round(v, 3) for v in (left, top, right, bottom)]
with ZipFile("work/raw.pptx") as z:
    pres = z.read("ppt/presentation.xml")
    p = ET.fromstring(pres)
    size = p.find("{*}sldSz")
    assert [int(size.get(k)) for k in ("cx", "cy")] == ref["pptxEmu"]
    assert len(p.find("{*}sldIdLst")) == 1
    s = ET.fromstring(z.read("ppt/slides/slide1.xml"))
    rel = ET.fromstring(z.read("ppt/slides/_rels/slide1.xml.rels"))
    media = {r.get("Id"): posixpath.normpath("ppt/slides/" + r.get("Target")) for r in rel}
    ids = {}
    for pic in s.findall(".//{*}pic"):
        el = pic.find(".//{*}cNvPr")
        if not el.get("name").startswith("!!"):
            continue
        name = ids[el.get("id")] = el.get("name")[2:]
        m = markers[name]
        rid = pic.find(".//{*}blip").get(
            "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
        )
        im = Image.open(BytesIO(z.read(media[rid]))).convert("RGB")
        for x, color in ((-8, (0, 0, 0)), (0, tuple(m["rgb"])), (8, (255, 255, 255))):
            assert im.getpixel((im.width // 2 + x * 4, im.height // 2)) == color, name
        pos = pic.find(".//{*}xfrm/{*}off")
        dim = pic.find(".//{*}xfrm/{*}ext")
        for k in ("x", "y"):
            center = (int(pos.get(k)) + int(dim.get("c" + k)) / 2) / 12700
            assert abs(center - m["samples"][0][k]) < 0.001
    assert set(ids.values()) == set(markers)
    nodes = s.findall(".//{*}cTn[@presetClass]")
    assert len(nodes) == 7
    assert s.find(".//{*}cond[@evt='onBegin'][@delay='0']") is not None
    durations = {}
    for n in nodes:
        assert n.get("nodeType") == "withEffect" and n.find("{*}stCondLst/{*}cond").get("delay") == "0"
        name = ids[n.find(".//{*}spTgt").get("spid")]
        for child in n.find("{*}childTnLst"):
            tag = child.tag.split("}")[-1]
            clock = child.find("{*}cBhvr/{*}cTn")
            cond = clock.find("{*}stCondLst/{*}cond")
            t = int(cond.get("delay")) if cond is not None else 0
            times = durations.setdefault(name, {})
            assert t == times.get(tag, 0)
            times[tag] = t + int(clock.get("dur"))
    assert len(durations) == 7 and all(set(v.values()) == {3000} for v in durations.values())
    # Correct the default template's stale 4:3 descriptor. No slide edits.
    if size.get("type") == "screen4x3":
        old = b'<p:sldSz cx="12192000" cy="6858000" type="screen4x3"'
        pres = pres.replace(old, old.replace(b"screen4x3", b"screen16x9"), 1)
    with ZipFile("motion-ref.pptx", "w") as dst:
        for info in z.infolist():
            dst.writestr(info, pres if info.filename == "ppt/presentation.xml" else z.read(info))
with ZipFile("motion-ref.pptx") as z, ZipFile("work/raw.pptx") as src:
    assert z.testzip() is None
    assert z.read("ppt/slides/slide1.xml") == src.read("ppt/slides/slide1.xml")
    assert ET.fromstring(z.read("ppt/presentation.xml")).find("{*}sldSz").get("type") == "screen16x9"
Path("work/verified.json").write_text(json.dumps({"bounds": bounds, "durationMs": durations}, indent=2))
print("PASS 16:9, seven colors & direction marks, simultaneous 3000 ms, disjoint bounds", bounds)
