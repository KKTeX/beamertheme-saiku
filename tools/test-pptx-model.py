#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "pypdf>=5", "python-pptx>=1.0.2", "latex2mathml>=3.81", "mathml2omml==0.0.2", "regex>=2023.0", "pymupdf>=1.25", "fonttools>=4.50", "skia-pathops>=0.8", "numpy>=1.26", "pillow>=10"]
# ///
"""uv run tools/test-pptx-model.py, from the repository root."""

import itertools
import math
import struct
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from saikupptx.common import NS, dump, xml
from saikupptx.exporter import export, extract
from saikupptx.importer import convert, document, model, update
from saikupptx.model import A3, EMBED, MODEL, RELATION, M, model_of
from saikupptx.model_glb import decode, from_scene, pack, read_rows, unpack, validate
from saikupptx.render import read_package, relfile, resolve, shape_nodes
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]


def unpack_slide(parts, name):
    root = xml(parts[name])
    (shape,) = [s for s in shape_nodes(root) if model_of(s) is not None]
    frame = shape.find("mc:Choice/p:graphicFrame", NS)
    pic = shape.find("mc:Fallback/p:pic", NS)
    assert frame.find("a:graphic/a:graphicData", NS).get("uri") == MODEL
    assert frame.find(".//p:cNvPr", NS).attrib == pic.find(".//p:cNvPr", NS).attrib
    assert root.find(".//p:animScale", NS) is None
    for tag in ("off", "ext"):
        assert frame.find("p:xfrm/a:" + tag, NS).attrib == pic.find("p:spPr/a:xfrm/a:" + tag, NS).attrib
    node = model_of(shape)
    assert node.find(M + "spPr/a:xfrm/a:off", NS).attrib == {"x": "0", "y": "0"}
    image = pic.find("p:blipFill/a:blip", NS).get(EMBED)
    assert node.find(M + "raster/" + M + "blip").get(EMBED) == image
    rels = {r.get("Id"): r for r in xml(parts[relfile(name)])}
    relation = rels[node.get(EMBED)]
    assert relation.get("Type") == RELATION
    png = parts[resolve(name, rels[image])]
    with Image.open(BytesIO(png)) as bitmap:
        low, high = bitmap.convert("RGBA").getchannel("A").getextrema()
        assert bitmap.format == "PNG" and low == 0 and high == 255
    pos = tuple(int(frame.find("p:xfrm/a:off", NS).get(k)) for k in "xy")
    return node, parts[resolve(name, relation)], png, pos


def check_clip(data, page):
    doc, body = unpack(data)
    clip = doc["animations"][0]
    rows = {}
    for ch in clip["channels"]:
        path = ch["target"]["path"]
        sampler = clip["samplers"][ch["sampler"]]
        times = read_rows(doc, body, sampler["input"], "SCALAR", 1000)
        assert times[0] == (0,) and times[-1] == (6,)
        rows[path] = read_rows(doc, body, sampler["output"], "VEC4" if path == "rotation" else "SCALAR", 1000)
    quats = rows["rotation"]
    assert all(abs(math.hypot(*q) - 1) < 1e-6 for q in quats)
    assert all(sum(x * y for x, y in zip(a, b)) > 0.999 for a, b in itertools.pairwise(quats))
    if page == 0:
        assert abs(quats[len(quats) // 2][-1]) < 0.01  # half a turn, not a static 360°
    else:
        weights = rows["weights"]
        assert weights[0] == weights[-1] == (0,) and weights[len(weights) // 2] == (1,)
        assert quats[0] == quats[-1]
        # The second scene is the same motion expressed through node scale.
        alternate = doc["animations"][1]
        assert [ch["target"]["path"] for ch in alternate["channels"]] == ["rotation", "scale"]
        scales = read_rows(doc, body, alternate["samplers"][1]["output"], "VEC3", 1000)
        assert all(
            math.dist(scale, (1, 1 - (1 - 0.22 / 1.25) * weight[0], 1)) < 1e-6
            for scale, weight in zip(scales, weights, strict=True)
        )
        scaled = from_scene(doc | {"animations": [alternate]}, body, [-20, 25, 0])
        assert abs(scaled["deformed"][4][1] - 0.22 / 1.25) < 1e-6
    approx = from_scene(doc, body, [-20, 25, 0])
    turn = [[30, 360, 0], [0, 110, 0]][page]
    assert math.dist(approx["turn"], turn) < 0.0001
    assert approx["reverse"] == bool(page)
    saved, exact = decode(data, [-20, 25, 0])
    assert exact and saved["turn"] == turn
    if page:
        assert saved["deformed"][4] == [0, 0.22, 0]
    # Simulate a changed native buffer with stale saiku metadata.
    changed = bytearray(data)
    struct.pack_into("<f", changed, len(data) - len(body), 0.625)
    revised, exact = decode(changed, [-20, 25, 0])
    assert not exact and revised["vertices"][0][0] == 0.625


def check_mesh():
    mesh = validate(
        {
            "vertices": [[0, 0, 0], [0, 1, 0], [1, 1, 0], [1, 0, 0]],
            "faces": [[0, 1, 2, 3]],
            "view": [0, 0, 0],
            "turn": [0, 0, 180],
            "duration": 2.5,
            "reverse": True,
            "repeat": "until-end",
            "ease": [0.5, 0, 0.6, 1],
            "color": "#7FA274",
        }
    )
    data = pack(mesh)
    assert decode(data, mesh["view"]) == (mesh, True)
    doc, body = unpack(data)
    assert len(from_scene(doc, body, [0, 0, 0])["faces"]) == 2
    for bad in (
        {"color": r"\input{bad}"},
        {"faces": [[0, 1, 4]]},
        {"turn": [0, 0, math.inf]},
        {"deformed": [[0, 0, 0]]},
        {"trigger": r"\input{bad}"},
    ):
        try:
            validate(mesh | bad)
        except ValueError:
            continue
        raise AssertionError(bad)


def run(folder):
    src = ROOT / "examples/model-demo.tex"
    deck = folder / "demo.pptx"
    project = folder / "project"
    report = export(src, deck, 1600, strict=True)
    assert report[0]["turntables"] == 1 and report[0]["events"] == 1
    assert report[1]["renderedModels"] == 1 and report[1]["events"] == 0
    parts, names, w, h = read_package(deck)
    assert len(names) == 2 and "customXml/saiku.xml" not in parts
    assert xml(parts["ppt/presentation.xml"]).find("p:sldSz", NS).get("type") == "screen16x9"
    first = xml(parts[names[0]])
    assert first.find(".//" + A3 + "animPr").get("auto") == "0"
    assert [el.text for el in first.findall(".//p:animRot/p:cBhvr/p:attrNameLst/p:attrName", NS)] == [
        "3d.object.rotation.x",
        "3d.view.rotation.y",
    ]
    assert len(first.findall(".//" + M + "dirLight")) == 2
    assert xml(parts[names[1]]).find(".//p:animRot", NS) is None
    assert len([n for n in parts if n.endswith(".gif")]) == 1
    before = [unpack_slide(parts, name) for name in names]
    for i, (node, data, _, _) in enumerate(before):
        assert node.find(".//" + A3 + "animPr").get("length") == "6000"
        check_clip(data, i)
    convert(deck, project, True)
    tex = project / "main.tex"
    original = tex.read_text()
    assert original.count(r"\saikumodel[") == 2 and "target-vertices=" in original
    update(project, folder / "unchanged.pptx", True)
    assert deck.read_bytes() == (folder / "unchanged.pptx").read_bytes()

    # A GIF starts on slide entry even when hidden in PowerPoint. Never
    # silently accept a click-driven deformation in strict update mode.
    tex.write_text(original.replace("duration=3,reverse", "duration=3,reverse,start=click"))
    try:
        update(project, folder / "unsupported-click.pptx", True)
    except ValueError as e:
        assert "クリック" in str(e), str(e)
    else:
        raise AssertionError("Expected a warning for click-controlled GIF playback")
    tex.write_text(original)

    # Exercise the actual LuaLaTeX, PDF.js and viewer path on the generated project.
    work = folder / "layers"
    work.mkdir()
    _, pages = extract(tex, work, 1600)
    for idx, p in enumerate(pages):
        (layer,) = [l for l in p["layers"] if "model" in l]
        assert pack(validate(layer["model"])) == before[idx][1]
        assert math.dist((layer["x"], layer["y"]), [v * 1600 / w for v in before[idx][3]]) < 2
    subprocess.run(["node", ROOT / "tools/test-pptx-model.mjs", work / "main.pdf"], check=True)
    rebuilt = folder / "rebuilt.pptx"
    export(work / "main.pdf", rebuilt, 1600, png_only=True, strict=True)
    parts2, names2, _, _ = read_package(rebuilt)
    assert [unpack_slide(parts2, s)[1] for s in names2] == [item[1] for item in before]

    # Editing the duration in the Office animation pane overrides the GLB clock.
    root = xml(parts[names[0]])
    for behavior in root.findall(".//p:animRot/p:cBhvr/p:cTn", NS):
        behavior.set("dur", "4000")
    sheets, _, report = model(parts | {names[0]: dump(root)}, names, w, h)
    imported = document(sheets, w, h)
    assert "duration=4]" in imported and "start=click" not in imported
    assert not report[0]["warnings"]

    # Editing TeX must update the native behaviors and keep clip autoplay off.
    tex.write_text(
        original.replace("duration=6", "duration=5,start=click,repeat=until-click,delay=0.2").replace(
            "turn={30,360,0}", "turn={0,-180,0}"
        )
    )
    native = folder / "turntable.pptx"
    update(project, native, True)
    revised_parts, _, _, _ = read_package(native)
    root = xml(revised_parts[names[0]])
    (rot,) = root.findall(".//p:animRot", NS)
    assert rot.get("by") == "-10800000" and rot.find("p:cBhvr/p:cTn", NS).get("dur") == "5000"
    assert root.find(".//" + A3 + "animPr").get("auto") == "0"
    assert root.find(".//p:cTn[@nodeType='clickEffect']/p:endCondLst/p:cond[@evt='onNext']", NS) is not None
    sheets, _, _ = model(revised_parts, names, w, h)
    assert "duration=5,repeat=until-click,start=click,delay=0.2" in document(sheets, w, h)
    tex.write_text(original)

    # Simulate native Office edits without opening PowerPoint.
    root = xml(parts[names[0]])
    root.find(".//" + M + "rot").set("ax", "1800000")
    props = root.find(".//" + A3 + "animPr")
    props.set("length", "2.5s")
    props.set("count", "3")
    changed = parts | {names[0]: dump(root)}
    sheets, _, report = model(changed, names, w, h)
    imported = document(sheets, w, h)
    assert "view={30,25,0}" in imported and "duration=2.5,repeat=3" in imported
    assert not report[0]["warnings"]
    rid = root.find(".//" + M + "model3d").get(EMBED)
    rels = xml(parts[relfile(names[0])])
    link = next(r for r in rels if r.get("Id") == rid)
    link.set("TargetMode", "External")
    link.set("Target", "https://example.invalid/model.glb")
    bad = parts | {relfile(names[0]): dump(rels)}
    sheets, _, report = model(bad, names, w, h)
    assert report[0]["warnings"] and document(sheets, w, h).count(r"\saikumodel[") == 1

    # Change just one model: geometry, timing, material, view, placement, and preview.
    revised = original.replace("0.22", "0.4").replace("2D75B9", "A53447").replace("duration=3", "duration=2")
    revised = revised.replace("turn={0,110,0}", "turn={0,-90,0}")
    first, second = revised.rsplit(r"\node[xshift=0", 1)
    second = second.replace("0/1.25/0", "0/1.35/0")
    tex.write_text(first + r"\node[xshift=12" + second.replace("view={-20,25,0}", "view={5,25,0}"))
    output = folder / "revised.pptx"
    update(project, output, True)
    result, slides, _, _ = read_package(output)
    assert parts[names[0]] == result[slides[0]]
    for i, s in enumerate(slides):
        node, data, png, pos = unpack_slide(result, s)
        assert pos == (before[i][3][0] + round(i * 12 * w / 960), before[i][3][1])
        if i == 0:
            assert (data, png) == before[0][1:3]
        else:
            assert png != before[i][2] and node.find(".//" + A3 + "animPr").get("length") == "4000"
            mesh, exact = decode(data, [5, 25, 0])
            assert exact and mesh["deformed"][4][1] == 0.4 and mesh["vertices"][4][1] == 1.35
            assert mesh["turn"] == [0, -90, 0] and mesh["color"] == "#A53447"
    sheets, _, _ = model(result, slides, w, h)
    assert "view={5,25,0},turn={0,-90,0}" in document(sheets, w, h)
    tex.write_text(original.replace("1/2/5", "1/2/99"))
    try:
        update(project, folder / "invalid.pptx", False)
    except ValueError:
        return
    raise AssertionError("Invalid mesh was accepted")


if __name__ == "__main__":
    check_mesh()
    base = ROOT / "build/tests/pptx-model"
    base.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=base) as tmp:
        run(Path(tmp))
    print("PASS model-demo TeX ↔ GLB, previews, rotation, deformation, edits and fallback")
