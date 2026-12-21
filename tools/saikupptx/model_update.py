"""Patch the bounded subset of generated TeX that describes a 3D object."""

import json
import posixpath
import re
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from lxml import etree as ET

from .common import NS, dump, q, xml
from .model import (
    A3,
    CONTENT,
    EMBED,
    RELATION,
    M,
    animation,
    frame_of,
    model_of,
    rotation,
    shift_model,
)
from .model_glb import pack, require, validate
from .render import OFFICE, OVERRIDE, REL, relfile, resolve, shape_nodes, spid

# The original, generated block determines the slide, shape and PDF page.
# Never interpret a TeX expression, filename, identifier or hyperlink as data.
BLOCK = re.compile(
    r"^\\node\[xshift=(-?[0-9.]+)\\saikuunit,yshift=(-?[0-9.]+)\\saikuunit\]"
    r" at \(current page.north west\) \{% saiku3d ([0-9]+)\n"
    r"\\saikumodel\[([^\]\\]+)\]\{([\w.-]+)\}\s*"
    r"\{([^{}\\]+)\}\s*\{([^{}\\]+)\}\s*\{\\saikuArt\{([0-9]+)\}\}\};$",
    re.MULTILINE,
)
OPTION = re.compile(r"([a-z-]+)(?:=(\{[^{}]*\}|[^,{}]+))?(?:,|$)")


def options(raw):
    raw = "".join(raw.split())
    result = {}
    while raw:
        opt = OPTION.match(raw)
        require(opt and opt[1] not in result)
        result[opt[1]] = opt[2]
        raw = raw[opt.end() :]
    return result


def parse(block):
    def coords(value):
        return [[float(x) for x in v.split("/")] for v in value.split(",")]

    def angles(value):
        return [float(x) for x in value.strip("{}").split(",")]

    opts = options(block[4])
    model = {
        "vertices": coords(block[6]),
        "faces": [[int(i) - 1 for i in f.split("/")] for f in block[7].split(",")],
        "turn": angles(opts.pop("turn", "0,360,0")),
        "view": angles(opts.pop("view", "-20,25,0")),
        "color": "#" + opts.pop("color", "F29B32"),
        "duration": float(opts.pop("duration", "4")),
        "start": opts.pop("start", "with"),
        "delay": float(opts.pop("delay", "0")),
    }
    repeat = opts.pop("repeat", "1")
    model["repeat"] = int(repeat) if repeat.isdigit() else repeat
    if "reverse" in opts:
        value = opts.pop("reverse")
        require(value in (None, "true", "false"))
        model["reverse"] = value != "false"
    if "trigger" in opts:
        model["trigger"] = opts.pop("trigger")
    if "finish" in opts:
        model["finish"] = opts.pop("finish")
    if "target-vertices" in opts:
        model["deformed"] = coords(opts.pop("target-vertices").strip("{}"))
    if "bezier" in opts:
        model["ease"] = angles(opts.pop("bezier"))
    else:
        model["ease"] = opts.pop("ease", "linear")
    opts.pop("jump", None)
    require(not opts)
    return validate(model)


def references(parts):
    # A raster or GLB may be shared by multiple slides or shapes.
    counts = Counter()
    for path, data in parts.items():
        if not path.endswith(".rels"):
            continue
        folder, file = posixpath.split(path)
        source = posixpath.join(posixpath.dirname(folder), file[:-5])
        for r in xml(data):
            if r.get("TargetMode") != "External" and r.get("Target"):
                counts[resolve(source, r)] += 1
    return counts


def replace_asset(parts, counts, name, root, elements, extension, kind, content_type, payload):
    rels = xml(parts[relfile(name)])
    ids = {el.get(EMBED) for el in elements}
    rel = next(
        (
            r
            for r in rels
            if r.get("Id") in ids and r.get("Type") == kind and r.get("TargetMode", "Internal") == "Internal"
        ),
        None,
    )
    if rel is not None:
        path = resolve(name, rel)
        # Never overwrite an unrelated package part selected by an input path.
        if (
            len(ids) == 1
            and path in parts
            and counts[path] == 1
            and re.fullmatch(r"ppt/media/[^/]+\." + extension, path)
            and sum(el.get(EMBED) in ids for el in root.iter()) == len(elements)
        ):
            parts[path] = payload
            return
    idx = 1
    while f"ppt/media/saikuModel{idx}.{extension}" in parts:
        idx += 1
    path = f"ppt/media/saikuModel{idx}.{extension}"
    rid = f"saiku{extension}{idx}"
    while any(r.get("Id") == rid for r in rels):
        rid += "a"
    ET.SubElement(
        rels,
        REL,
        Id=rid,
        Type=kind,
        Target=posixpath.relpath(path, posixpath.dirname(name)),
    )
    for el in elements:
        el.set(EMBED, rid)
    types = xml(parts["[Content_Types].xml"])
    ET.SubElement(types, OVERRIDE, PartName="/" + path, ContentType=content_type)
    parts["[Content_Types].xml"] = dump(types)
    parts[relfile(name)] = dump(rels)
    parts[path] = payload


def update(parts, counts, name, key, model, dx, dy, png):
    root = xml(parts[name])
    shape = next(el for el in shape_nodes(root) if spid(el) == key)
    frame = frame_of(shape)
    node = model_of(shape)
    fallback = shape.find("mc:Fallback/p:pic", NS)
    if dx or dy:
        shift_model(frame, dx, dy)
        if fallback is not None:
            off = fallback.find("p:spPr/a:xfrm/a:off", NS)
            for axis, delta in zip("xy", (dx, dy)):
                off.set(axis, str(int(off.get(axis)) + delta))
    if model is not None:
        replace_asset(parts, counts, name, root, [node], "glb", RELATION, CONTENT, pack(model))
        trans = node.find(M + "trans")
        rot = trans.find(M + "rot")
        if rot is None:
            rot = ET.Element(M + "rot")
            pos = next(
                (i for i, c in enumerate(trans) if c.tag in (M + "postTrans", M + "extLst")),
                len(trans),
            )
            trans.insert(pos, rot)
        rot.attrib.update({k: str(v) for k, v in rotation(model["view"]).items()})
        animation(node, model)
        from .model_turn import revise_turn

        if revise_turn(root, key, model):
            clip = node.find(".//" + A3 + "animPr")
            if clip is not None:
                clip.set("auto", "0")
        if png is not None:
            raster = node.find(M + "raster")
            if raster is None:
                raster = ET.Element(M + "raster")
                pos = next(
                    i
                    for i, c in enumerate(node)
                    if c.tag in (M + "extLst", M + "objViewport", M + "winViewport")
                )
                node.insert(pos, raster)
            raster.set("rName", "saiku")
            raster.set("rVer", "1.0")
            blip = raster.find(M + "blip")
            if blip is None:
                blip = ET.SubElement(raster, M + "blip")
            elements = [blip]
            if fallback is not None:
                elements.append(fallback.find("p:blipFill/a:blip", NS))
            replace_asset(
                parts,
                counts,
                name,
                root,
                elements,
                "png",
                OFFICE + "image",
                "image/png",
                png,
            )
    parts[name] = dump(root)


def reconcile(parts, names, baseline, source):
    if source == baseline:
        return source, False
    width = int(xml(parts["ppt/presentation.xml"]).find(q("sldSz")).get("cx"))
    edits, previews = [], []
    previous = iter(BLOCK.finditer(baseline))

    def compare(new):
        old = next(previous, None)
        require(old and (new[3], new[5], new[8]) == (old[3], old[5], old[8]))
        if new[0] == old[0]:
            return old[0]
        name = names[baseline.count(r"\begin{frame}", 0, old.start()) - 1]
        dx, dy = round(float(new[1]) * width / 960), -round(float(new[2]) * width / 960)
        require(abs(dx) <= 51206400 and abs(dy) <= 51206400)
        require(options(old[4]).get("jump") == options(new[4]).get("jump"))
        before, after = parse(old), parse(new)
        preview = None
        if any(before[k] != after[k] for k in ("view", "vertices", "faces", "color")) or (
            before.get("deformed") != after.get("deformed")
        ):
            shape = next(el for el in shape_nodes(xml(parts[name])) if spid(el) == old[3])
            ext = frame_of(shape).find("p:xfrm/a:ext", NS)
            w, h = int(ext.get("cx")), int(ext.get("cy"))
            require(w > 0 and h > 0)
            preview = len(previews)
            previews.append({"model": after, "w": 1200 * w / max(w, h), "h": 1200 * h / max(w, h)})
        if dx or dy or before != after:
            edits.append((name, old[3], after if before != after else None, dx, dy, preview))
        return old[0]

    try:
        result = BLOCK.sub(compare, source)
        require(next(previous, None) is None)
        if not edits:
            return result, False
        images = []
        if previews:
            with TemporaryDirectory() as tmp:
                script = Path(__file__).resolve().parents[1] / "pptx-layers.mjs"
                subprocess.run(
                    ["node", str(script), "--model-preview", tmp],
                    input=json.dumps(previews, allow_nan=False).encode(),
                    check=True,
                )
                images = [(Path(tmp) / f"{i}.png").read_bytes() for i in range(len(previews))]
        counts = references(parts)
        for *args, index in edits:
            update(parts, counts, *args, images[index] if index is not None else None)
        return result, True
    except (
        KeyError,
        AttributeError,
        TypeError,
        ValueError,
        OverflowError,
        StopIteration,
        IndexError,
    ) as err:
        raise ValueError(
            "Invalid 3D model edit. Keep the generated block, ID and page, or use export."
        ) from err
