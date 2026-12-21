import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from lxml import etree as ET
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .common import NS, add, q
from .compose import compose, glyphs
from .editable import capture, make_editable, prepare
from .extras import embed_source, write_hints
from .timing import Timing, transition
from .vector import vectors

TOOLS = Path(__file__).resolve().parents[1]


def static_layers(source, folder, width):
    """Independent fallback if the browser or viewer cannot read a PDF."""
    pages = []
    with pymupdf.open(source) as doc:
        for i, src in enumerate(doc):
            w, h = src.rect.width, src.rect.height
            scale = min(width / w, 8192 / max(w, h))
            src.get_pixmap(matrix=pymupdf.Matrix(scale, scale)).save(folder / f"{i}-0.png")
            layer = {"x": 0, "y": 0, "w": w * scale, "h": h * scale, "animated": False}
            pages.append(
                {
                    "w": w * scale,
                    "h": h * scale,
                    "layers": [layer],
                    "events": [],
                    "transition": None,
                    "warnings": ["ブラウザーで分離できないため静止画として読み込み"],
                }
            )
    return pages


def extract(source, folder, width, editable=False, *, allow_static=False):
    typeset = source.suffix.lower() == ".tex"
    if source.suffix.lower() == ".tex":
        # Only an explicitly supplied local .tex file is ever compiled.
        env = os.environ.copy()
        env["TEXINPUTS"] = os.pathsep.join(
            [str(folder), str(TOOLS.parent / "tex"), str(TOOLS.parent), env.get("TEXINPUTS", "")]
        )
        process = subprocess.run(
            [
                "latexmk",
                "-lualatex",
                "-interaction=nonstopmode",
                "-halt-on-error",
                "-no-shell-escape",
                *(prepare(folder) if editable else []),
                "-outdir=" + str(folder),
                "./" + source.name,
            ],
            cwd=source.parent,
            check=False,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        if process.returncode:
            raise ValueError(process.stdout[-2500:].decode("utf8", "replace"))
        source = folder / (source.stem + ".pdf")
    if source.suffix.lower() != ".pdf":
        raise ValueError("Expected a saiku PDF or TeX file")
    try:
        subprocess.run(
            ["node", str(TOOLS / "pptx-layers.mjs"), str(source), str(folder), str(width)], check=True
        )
        pages = json.loads((folder / "slides.json").read_text())
    except (OSError, subprocess.CalledProcessError, json.JSONDecodeError):
        if not allow_static:
            raise
        pages = static_layers(source, folder, width)
    if not pages:
        raise ValueError("PDF has no pages")
    try:
        reader = PdfReader(source)
        if len(reader.pages) != len(pages):
            raise ValueError("PDF readers disagree on the number of pages")
    except (ValueError, PdfReadError, KeyError, TypeError):
        if not allow_static:
            raise
        for page in pages:
            page["warnings"].append("PDF の構造を読み取れないため PNG で保持")
        return None, pages
    if editable:
        with pymupdf.open(source) as doc:
            for index, page in enumerate(pages):
                try:
                    page["glyphs"] = glyphs(doc[index])
                except (ValueError, RuntimeError, IndexError, KeyError):
                    page["glyphs"] = {}
                    page["warnings"].append("文字位置を特定できない部分は図として保持")
    # The preview canvas is padded to whole pixels, not the actual paper
    # height. Use the MediaBox dimensions for placements and aspect ratio.
    for page, pdf in zip(pages, reader.pages, strict=True):
        if editable and typeset:
            try:
                capture(pdf, page)
            except (ValueError, KeyError, TypeError, AttributeError, IndexError, PdfReadError):
                page["warnings"].append("数式の原稿を特定できない部分は図として保持")
        w, h = float(pdf.cropbox.width), float(pdf.cropbox.height)
        if pdf.rotation % 180:
            w, h = h, w
        scale = min(width / w, 8192 / max(w, h))
        adjustment = (page["h"] / page["w"]) / (h / w)
        for event in page["events"]:
            for point in event.get("points", []):
                point[1] *= adjustment
            for frame in event.get("frames", []):
                frame["y"] *= adjustment
        page.update(w=w * scale, h=h * scale)
    return reader, pages


def picture_svg(slide, shape, data):
    svg, label = data
    package = slide.part.package
    part = Part(package.next_partname("/ppt/media/vector%d.svg"), "image/svg+xml", package, svg)
    rel = slide.part.relate_to(part, RT.IMAGE)
    blip = shape._element.find(".//" + q("a:blip"))
    ext = add(add(blip, "a:extLst"), "a:ext", uri="{96DAC541-7B7A-43D3-8B79-37D633B846F1}")
    ET.SubElement(ext, q("asvg:svgBlip"), {q("r:embed"): rel}, nsmap={"asvg": NS["asvg"]})
    if label:
        shape._element.find(".//" + q("cNvPr")).set("descr", label)


def position(box, page, width, height):
    coords = [
        round(box[name] * size / page[axis])
        for name, size, axis in [("x", width, "w"), ("y", height, "h"), ("w", width, "w"), ("h", height, "h")]
    ]
    return coords


def fit(page, width, height):
    """Center differently-sized pages without stretching glyphs or motion."""
    r = (page["h"] / page["w"]) / (height / width)
    if abs(r - 1) < 0.0001:
        return 1
    sx, sy = min(1, 1 / r), min(1, r)
    page["warnings"].append("縦横比を保ち、スライドの中央に余白付きで配置")
    page["origin"] = (round((1 - sx) * width / 2), round((1 - sy) * height / 2))
    for item in page["layers"] + page.get("links", []):
        for axis, size, ratio in (("x", "w", sx), ("y", "h", sy)):
            item[axis] = item[axis] * ratio + page[size] * (1 - ratio) / 2
            item[size] *= ratio
    for event in page["events"]:
        for pt in event.get("points", []):
            pt[0] *= sx
            pt[1] *= sy
        for frame in event.get("frames", []):
            frame["x"] *= sx
            frame["y"] *= sy
    return sx


def export(
    source,
    dest,
    width,
    png_only=False,
    strict=False,
    include_source=False,
    editable=False,
    *,
    canvas=None,
    selected=None,
    model_playback="auto",
):
    if editable and png_only:
        raise ValueError("--editable requires SVG generation")
    deck = Presentation()
    if include_source:
        embed_source(deck, source)
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        reader, pages = extract(source, folder, width, editable, allow_static=not strict)
        svg = [None] * len(pages) if png_only or reader is None else vectors(reader, pages, folder)
        ratio = pages[0]["h"] / pages[0]["w"]
        # Snap the small PDF rounding error of the common formats.
        ratio = next((r for r in (9 / 16, 3 / 4, 10 / 16, 1) if abs(ratio - r) < 0.00001), ratio)
        deck.slide_width = W = canvas[0] if canvas else min(51206400, max(914400, round(6858000 / ratio)))
        deck.slide_height = H = canvas[1] if canvas else min(51206400, max(914400, round(W * ratio)))
        size_type = {(16, 9): "screen16x9", (4, 3): "screen4x3", (16, 10): "screen16x10"}
        deck._element.find(q("sldSz")).set(
            "type", next((name for (x, y), name in size_type.items() if W * y == H * x), "custom")
        )
        slides = [deck.slides.add_slide(deck.slide_layouts[6]) for _ in pages]
        report = []
        for n, (slide, page, images) in enumerate(zip(slides, pages, svg)):
            if selected is not None and n not in selected:
                report.append({"page": n + 1, "warnings": []})
                continue
            sx = fit(page, W, H)
            if editable and images:
                pdf = reader.pages[n]
                extent = pdf.cropbox.height if pdf.rotation % 180 else pdf.cropbox.width
                factor = W * sx / 12700 / float(extent)
            ids = {}
            vector_count = 0
            native = {"text": 0, "equations": 0, "paths": 0, "pictures": 0}
            converted = 0
            for i, layer in enumerate(page["layers"]):
                if layer.get("virtual"):
                    page["warnings"].append(f"{layer['id']} の親の動作を子に展開")
                    continue
                shape = slide.shapes.add_picture(str(folder / f"{n}-{i}.png"), *position(layer, page, W, H))
                ids[i] = shape.shape_id
                name = layer.get("id")
                shape.name = "!!" + name if name else f"saiku.{n + 1}.{i + 1}"
                jump = layer.get("jump")
                if isinstance(jump, int) and 0 <= jump < len(slides):
                    shape.click_action.target_slide = slides[jump]
                elif jump == "return":
                    add(
                        shape._element.find(".//" + q("cNvPr")),
                        "a:hlinkClick",
                        action="ppaction://hlinkshowjump?jump=lastslideviewed",
                        **{"r:id": ""},
                    )
                if layer.get("model"):
                    from .model import A3, attach_model
                    from .model_turn import needs_click, prefers_movie, schedule

                    try:
                        attach_model(slide, shape, layer, page["warnings"])
                    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as exc:
                        page["warnings"].append(f"{shape.name} の 3D を静止画で保持 ({type(exc).__name__})")
                        continue
                    native["models"] = native.get("models", 0) + 1
                    model = layer["model"]
                    rendered = prefers_movie(model, model_playback)
                    if rendered and needs_click(model):
                        rendered = False
                        if not model.get("deformed"):
                            page["warnings"].append(f"{name} のクリック制御を優先して 3D 回転で近似")
                    if rendered:
                        from .model_playback import attach_playback

                        try:
                            attach_playback(slide, shape, layer, page["warnings"])
                        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
                            page["warnings"].append(
                                f"{name} の互換描画失敗。3D モデルで保持 ({type(exc).__name__})"
                            )
                            rendered = False
                    if rendered:
                        native["renderedModels"] = native.get("renderedModels", 0) + 1
                    elif any(model["turn"]):
                        # One clock owns playback. Don't autoplay the GLB clip
                        # on top of an editable native Turntable.
                        clip = shape._element.getparent().getparent().find(".//" + A3 + "animPr")
                        if clip is not None:
                            clip.set("auto", "0")
                        schedule(page, i)
                        native["turntables"] = native.get("turntables", 0) + 1
                    if not rendered and model.get("deformed"):
                        reason = (
                            "クリックと頂点変形を同期できません。変形を見せる場合は自動開始を指定"
                            if needs_click(model)
                            else "頂点変形を再生するには --model-playback auto を推奨"
                        )
                        page["warnings"].append(f"{name} の頂点変形は GLB 内に保持。{reason}")
                    elif not rendered and prefers_movie(model, "auto") and model_playback == "native":
                        page["warnings"].append(f"{name} の速度曲線または回転軸を 3D 効果で近似")
                    continue
                if layer.get("editable") and images and images[i]:
                    kind = make_editable(
                        shape._element, images[i], layer["editable"], factor, page["warnings"]
                    )
                    if kind:
                        native[kind] += 1
                    if kind == "text":
                        # The native textbox replaced the picture. A repeated
                        # glyph can still be referenced by another shape.
                        rel = shape._element.find(".//a:blip", NS).get(q("r:embed"))
                        if not any(b.get(q("r:embed")) == rel for b in slide._element.iter(q("a:blip"))):
                            slide.part.drop_rel(rel)
                        converted += 1
                        continue
                    if kind == "equations":
                        picture_svg(slide, shape, images[i])
                        vector_count += 1
                        continue
                if editable and images and images[i]:
                    try:
                        stats = compose(
                            slide,
                            shape._element,
                            images[i],
                            page,
                            factor,
                            picture_svg,
                            layer["animated"] or layer.get("jump") is not None,
                        )
                    except (
                        ValueError,
                        RuntimeError,
                        AttributeError,
                        KeyError,
                        TypeError,
                        ArithmeticError,
                        IndexError,
                        OSError,
                    ) as exc:
                        stats = None
                        page["warnings"].append(
                            f"{shape.name} の分離に失敗、図として保持 ({type(exc).__name__})"
                        )
                    if stats:
                        for key, total in stats.items():
                            native[key] += total
                        converted += 1
                        rel = shape._element.find(".//a:blip", NS).get(q("r:embed"))
                        if not any(b.get(q("r:embed")) == rel for b in slide._element.iter(q("a:blip"))):
                            slide.part.drop_rel(rel)
                        continue
                if images and images[i]:
                    picture_svg(slide, shape, images[i])
                    vector_count += 1
            for link in page.get("links", []):
                shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *position(link, page, W, H))
                shape.name = "saiku.internal-link"
                shape.fill.solid()
                shape.fill.fore_color.rgb = RGBColor(255, 255, 255)
                add(shape._element.find(".//" + q("a:srgbClr")), "a:alpha", val=0)
                shape.line.fill.background()
                shape.click_action.target_slide = slides[link["index"]]
            # Virtual groups have no pixels. Apply their motion to their
            # descendants while keeping interleaved paint order.
            for i, layer in enumerate(page["layers"]):
                if layer.get("virtual"):
                    children = [j for j, l in enumerate(page["layers"]) if l.get("parent") == i]
                    page["events"] = [
                        dict(e, layer=j)
                        for e in page["events"]
                        for j in (children if e["layer"] == i else [e["layer"]])
                    ]
            try:
                change = transition(page)
                if change is not None:
                    slide._element.append(change)
            except (ValueError, KeyError, IndexError, TypeError, ArithmeticError):
                page["warnings"].append("画面切り替えを省略")
            try:
                timing = Timing(page, ids)
                tree = timing.build()
                if tree is not None:
                    slide._element.append(tree)
                write_hints(slide._element, timing.hints)
            except (ValueError, KeyError, IndexError, TypeError, ArithmeticError, StopIteration) as exc:
                page["warnings"].append(f"アニメーションの一部を再現できません ({type(exc).__name__})")
                if slide._element.find(q("timing")) is None:
                    page["events"] = []
            missing = len(ids) - vector_count - converted - native.get("models", 0)
            if missing and not png_only:
                page["warnings"].append(f"{missing} レイヤーは PNG のみ")
            report.append(
                {
                    "page": n + 1,
                    "layers": len(ids),
                    "svg": vector_count,
                    "events": len(page["events"]),
                    **(
                        native
                        if editable
                        else {
                            key: native[key]
                            for key in ("models", "renderedModels", "turntables")
                            if key in native
                        }
                    ),
                    "warnings": list(dict.fromkeys(page["warnings"])),
                }
            )
        check(report, strict)
        deck.save(dest)
        return report


def check(report, strict):
    warnings = [f"p.{r['page']} {w}" for r in report for w in r["warnings"]]
    if strict and warnings:
        raise ValueError("\n".join(warnings))
