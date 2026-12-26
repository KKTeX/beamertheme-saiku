#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "pypdf>=5", "python-pptx>=1.0.2", "latex2mathml>=3.81", "mathml2omml==0.0.2", "regex>=2023.0", "pymupdf>=1.25", "Pillow>=10", "fonttools>=4.50", "skia-pathops>=0.8", "numpy>=1.26"]
# ///
"""Check GIF playback against the native model-demo canvas without launching Office."""

import argparse
import json
import statistics
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from saikupptx.common import NS, q, xml
from saikupptx.exporter import extract, position
from saikupptx.importer import document, model
from saikupptx.model import EMBED, attach_model, frame_of, model_of, reconcile_models
from saikupptx.model_playback import (
    PREFIX,
    attach_playback,
    detach_playback,
    restore_playback,
)
from saikupptx.render import read_package, relfile, resolve, shape_nodes, spid
from PIL import Image, ImageChops, ImageStat
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]


def fixture(folder, pages, deck):
    """Exercise the two exporter hooks directly. --deck tests the integrated CLI output."""
    presentation = Presentation()
    presentation.slide_width = width = 12192000
    presentation.slide_height = height = 6858000
    for n, page in enumerate(pages):
        slide = presentation.slides.add_slide(presentation.slide_layouts[6])
        for i, layer in enumerate(page["layers"]):
            shape = slide.shapes.add_picture(
                str(folder / f"{n}-{i}.png"), *position(layer, page, width, height)
            )
            if layer.get("model"):
                shape.name = "!!" + layer["id"]
                original = shape.shape_id
                warnings = []
                attach_model(slide, shape, layer, warnings)
                attach_playback(slide, shape, layer, warnings)
                assert not warnings
                assert spid(shape_nodes(slide._element)[-1]) == str(original)
    presentation.save(deck)


def media(parts, name, width):
    shapes = shape_nodes(xml(parts[name]))
    (native,) = [shape for shape in shapes if model_of(shape) is not None]
    gif = shapes[shapes.index(native) + 1]
    assert gif.tag == q("pic")
    assert len(set(map(spid, shapes))) == len(shapes)
    for props in native.iter(q("cNvPr")):
        assert props.get("hidden") == "1" and props.get("name") == PREFIX + spid(gif)
    assert gif.find(".//p:cNvPr", NS).get("hidden") is None
    frame = frame_of(native)
    for tag in ("off", "ext"):
        actual = gif.find("p:spPr/a:xfrm/a:" + tag, NS).attrib
        assert frame.find("p:xfrm/a:" + tag, NS).attrib == actual
        assert native.find("mc:Fallback/p:pic/p:spPr/a:xfrm/a:" + tag, NS).attrib == actual
    off, ext = frame.find("p:xfrm/a:off", NS), frame.find("p:xfrm/a:ext", NS)
    x, y, w, h = (int(v) * 960 / width for v in (off.get("x"), off.get("y"), ext.get("cx"), ext.get("cy")))
    rels = {r.get("Id"): r for r in xml(parts[relfile(name)])}

    def asset(node):
        return parts[resolve(name, rels[node.get(EMBED)])]

    assert asset(model_of(native)).startswith(b"glTF")
    assert asset(native.find("mc:Fallback/p:pic/p:blipFill/a:blip", NS)).startswith(b"\x89PNG")
    data = asset(gif.find("p:blipFill/a:blip", NS))
    assert data.startswith(b"GIF89a")
    return data, (x, y, w, h)


def score(gif, rect, ref, sample):
    x, y, w, h = rect
    projected = gif.convert("RGBA").transform(
        (960, 540),
        Image.Transform.AFFINE,
        (gif.width / w, 0, -x * gif.width / w, 0, gif.height / h, -y * gif.height / h),
        Image.Resampling.BILINEAR,
    )
    actual = projected.getchannel("A").point([0] * 128 + [255] * 128)
    expected = Image.open(ref / sample["mask"]).convert("L")
    common = ImageChops.darker(actual, expected)
    union = ImageChops.lighter(actual, expected)
    iou = common.histogram()[255] / union.histogram()[255]
    assert iou > 0.90, (sample["id"], sample["time_s"], iou)
    right = Image.open(ref / sample["frame"]).convert("RGB")
    errors = ImageStat.Stat(ImageChops.difference(projected.convert("RGB"), right), common)
    return {
        "page": sample["page"],
        "time_s": sample["time_s"],
        "iou": iou,
        "rgb_mae": statistics.mean(errors.mean),
    }


def check_frames(data, rect, ref, samples):
    gif = Image.open(BytesIO(data))
    assert gif.n_frames == 181 and gif.info["transparency"] == 255 and "loop" not in gif.info
    results = []
    clock = 0
    for frame in range(gif.n_frames):
        gif.seek(frame)
        assert gif.disposal_method == (1 if frame == 180 else 2)
        assert gif.info["duration"] in (30, 40)
        if frame % 3 == 0:
            assert clock == frame // 3 * 100
            results.append(score(gif, rect, ref, samples[frame // 3]))
        clock += gif.info["duration"]
    assert len(results) == 61
    print(
        "page",
        samples[0]["page"],
        "mean IoU",
        round(statistics.mean(s["iou"] for s in results), 5),
        "min",
        round(min(s["iou"] for s in results), 5),
        "mean RGB error",
        round(statistics.mean(s["rgb_mae"] for s in results), 3),
        flush=True,
    )
    assert statistics.mean(r["iou"] for r in results) > 0.97
    assert statistics.mean(r["rgb_mae"] for r in results) < 5
    return results


def check(deck, ref, report):
    parts, names, width, height = read_package(deck)
    assert len(names) == 2
    samples = json.loads((ref / "reference.json").read_text())
    scores = []
    original = [media(parts, name, width) for name in names]
    for i, (data, rect) in enumerate(original, 1):
        scores.extend(check_frames(data, rect, ref, [s for s in samples if s["page"] == i]))
    if report:
        report.write_text(json.dumps(scores, indent=2) + "\n")
    records = detach_playback(parts, names)
    assert len(records) == 2 and not detach_playback(parts, names)
    sheets, _, report = model(parts, names, width, height)
    assert not any(r["warnings"] for r in report)
    tex = document(sheets, width, height)
    assert tex.count(r"\saikumodel[") == 2 and "target-vertices" in tex
    assert all(not s.find(".//p:cNvPr", NS).get("hidden") for n in names for s in shape_nodes(xml(parts[n])))
    # Moving an object must move the hidden model and visible GIF together.
    moved = tex.replace(r"xshift=0\saikuunit", r"xshift=12\saikuunit", 1)
    # A mesh edit must rebuild just its own GIF, including the new timing.
    edited = moved.replace("duration=3,reverse", "duration=1,reverse").replace("0.22", "0.44")
    source, changed = reconcile_models(parts, names, tex, edited)
    assert changed and source == tex
    restore_playback(parts, records)
    first, pos = media(parts, names[0], width)
    second, _ = media(parts, names[1], width)
    assert first == original[0][0] and abs(pos[0] - original[0][1][0] - 12) < 0.01
    assert second != original[1][0] and Image.open(BytesIO(second)).n_frames == 61
    assert len(detach_playback(parts, names)) == 2
    print("PASS native GLBs, hidden fallback, transparent GIFs, timing, endpoints and model updates")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deck", type=Path)
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    base = ROOT / "build/tests/native-pp/model-playback"
    base.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=base) as d:
        folder = Path(d)
        deck = args.deck or folder / "demo.pptx"
        ref = args.reference or folder / "ref"
        if not args.reference or not args.deck:
            _, pages = extract(ROOT / "examples/model-demo.tex", folder, 1920)
        if not args.reference:
            subprocess.run(
                ["node", ROOT / "tools/test-pptx-model-ref.mjs", folder / "model-demo.pdf", ref], check=True
            )
        if not args.deck:
            fixture(folder, pages, deck)
        check(deck, ref, args.report)


if __name__ == "__main__":
    main()
