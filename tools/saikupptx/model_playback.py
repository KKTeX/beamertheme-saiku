"""Optional animated preview in front of a hidden, editable Office 3D model."""

import itertools
import json
import math
import re
import subprocess
from copy import deepcopy
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from PIL import GifImagePlugin, Image
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part

from .common import NS, dump, q, xml
from .model import EMBED, RELATION, M, frame_of, model_of, read_model
from .model_glb import phase, validate
from .model_turn import needs_click
from .model_update import references, replace_asset
from .render import OFFICE, relfile, resolve, shape_nodes, spid

PREFIX = "saiku.3d.source."
FPS = 30
MAX_STEPS = 3600
TRANSPARENT = 255


def schedule(model):
    # GIF time units are 10 ms. Round absolute times so every 3rd frame
    # starts on an exact 100 ms boundary and the total never accumulates drift.
    legs = 2 if model["reverse"] else 1
    seconds = model["duration"]
    steps = min(MAX_STEPS // legs, max(1, math.ceil(seconds * FPS - 1e-8)))
    forward = [phase(i / steps, model["ease"]) for i in range(steps + 1)]
    phases = forward + (forward[-2::-1] if legs == 2 else [])
    ticks = [round(i * seconds * 100 / steps) for i in range(steps * legs + 1)]
    durations = [max(2, b - a) * 10 for a, b in itertools.pairwise(ticks)]
    delay = round(model["delay"] * 100) * 10
    if isinstance(model["repeat"], int):
        # Finite GIFs keep the last rendered image when playback ends.
        durations.append(30)
        if model.get("finish") == "reset":
            phases[-1] = 0
    else:
        phases.pop()  # the next cycle starts at t=0, without an extra hold
    while delay > 600000:
        phases.insert(0, 0)
        durations.insert(0, 600000)
        delay -= 600000
    durations[0] += delay
    return phases, durations


def indexed(png):
    # Reserve an index for transparency even when one of the faces is black.
    # Use unpremultiplied RGB, keeping edges free of a white/black matte.
    with Image.open(png) as image:
        alpha = image.getchannel("A").point([255] * 128 + [0] * 128)
        result = image.convert("RGB").quantize(colors=255, dither=Image.Dither.NONE)
        palette = result.getpalette()
        result.putpalette(palette + [0] * (768 - len(palette)))
        result.paste(TRANSPARENT, mask=alpha)
        return result


def animated_gif(layer):
    model = validate(layer["model"])
    scale = min(1, 960 / max(layer["w"], layer["h"]))
    w, h = (max(1, round(layer[k] * scale)) for k in ("w", "h"))
    phases, durations = schedule(model)
    params = {"model": model, "w": w, "h": h, "phases": phases}
    stream = BytesIO()
    repeat = model["repeat"]
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        subprocess.run(
            ["node", str(Path(__file__).with_suffix(".mjs")), tmp],
            input=json.dumps(params, allow_nan=False).encode(),
            check=True,
        )
        # Stream full frames instead of Pillow's delta optimizer. Each frame
        # restores the transparent background before the next pose, so old
        # silhouettes cannot show through. Only one decoded PNG is held at a time.
        for i, ms in enumerate(durations):
            frame = indexed(folder / f"{i}.png")
            if not i:
                info = {"transparency": TRANSPARENT, "background": TRANSPARENT, "optimize": False}
                if repeat != 1:
                    info["loop"] = repeat - 1 if isinstance(repeat, int) else 0
                header, _ = GifImagePlugin.getheader(frame, info=info)
                stream.writelines(header)
            final = i + 1 == len(durations) and repeat == 1
            stream.writelines(
                GifImagePlugin.getdata(
                    frame,
                    duration=ms,
                    transparency=TRANSPARENT,
                    disposal=1 if final else 2,
                    include_color_table=i > 0,
                )
            )
    stream.write(b";")
    return stream.getvalue()


def switch(native, ident, name, hidden):
    for nv in native.iter(q("cNvPr")):
        nv.set("id", str(ident))
        nv.set("name", name)
        if hidden:
            nv.set("hidden", "1")
        else:
            nv.attrib.pop("hidden", None)


def attach_playback(slide, shape, layer, warnings):
    """After attach_model, retain the original timing target ID on the visible GIF."""
    model = layer["model"]
    if not any(model["turn"]) and not model.get("deformed"):
        return
    pic = shape._element
    native = next(pic.iterancestors(q("mc:AlternateContent")), None)
    if native is None or model_of(native) is None:
        raise ValueError("Expected an attached Office 3D model")
    if model.get("delay") and model.get("repeat", 1) != 1:
        warnings.append("3D GIF の開始待ちは各ループの先頭にも入ります")
    if model["duration"] * (2 if model.get("reverse") else 1) * FPS > MAX_STEPS:
        warnings.append("長い 3D GIF は周期全体を維持して 3600 区間に間引き")
    data = animated_gif(layer)
    package = slide.part.package
    part = Part(package.next_partname("/ppt/media/saikuPlayback%d.gif"), "image/gif", package, data)
    rid = slide.part.relate_to(part, RT.IMAGE)
    front = deepcopy(pic)
    front.find("p:blipFill/a:blip", NS).set(EMBED, rid)
    identifier = max(int(n.get("id")) for n in slide._element.iter(q("cNvPr"))) + 1
    switch(native, identifier, PREFIX + spid(front), True)
    native.addnext(front)


@dataclass
class Playback:
    slide: str
    native_id: str
    front: object
    glb: bytes
    size: tuple


def asset(parts, name, rels, rid, kind):
    rel = rels.get(rid)
    if rel is None or rel.get("Type") != kind or rel.get("TargetMode", "Internal") != "Internal":
        return None
    return parts.get(resolve(name, rel))


def align(native, front, reading):
    frame = frame_of(native).find("p:xfrm", NS)
    pic = front.find("p:spPr/a:xfrm", NS)
    fallback = native.find("mc:Fallback/p:pic/p:spPr/a:xfrm", NS)
    local = model_of(native).find(M + "spPr/a:xfrm", NS)
    for tag in ("a:off", "a:ext"):
        source = (pic if reading else frame).find(q(tag))
        for target in (frame, pic, fallback, local if tag == "a:ext" else None):
            if target is not None and (coord := target.find(q(tag))) is not None:
                coord.attrib.update(dict(source.attrib))


def detach_playback(parts, names):
    """Collapse recognized pairs in the working copy, leaving the input archive untouched."""
    records = []
    for name in names:
        if PREFIX.encode() not in parts[name] or relfile(name) not in parts:
            continue
        root = xml(parts[name])
        shapes = {spid(el): el for el in shape_nodes(root)}
        rels = {rel.get("Id"): rel for rel in xml(parts[relfile(name)])}
        changed = False
        for native in list(shapes.values()):
            node = model_of(native)
            if node is None:
                continue
            nv = native.find(".//p:cNvPr", NS)
            match = re.fullmatch(re.escape(PREFIX) + r"([0-9]+)", nv.get("name", ""))
            if not match or nv.get("hidden") not in ("1", "true"):
                continue
            front = shapes.get(match[1])
            if front is None or front.tag != q("pic") or front.getparent() is None:
                continue
            blip = front.find("p:blipFill/a:blip", NS)
            if blip is None:
                continue
            data = asset(parts, name, rels, blip.get(EMBED), OFFICE + "image")
            glb = asset(parts, name, rels, node.get(EMBED), RELATION)
            if not data or not data.startswith(b"GIF89a") or not glb:
                continue
            # Only need the logical screen size. Do not decode an imported GIF.
            size = (int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little"))
            if not all(size) or any(
                el.find(p, NS) is None
                for el, p in (
                    (frame_of(native), "p:xfrm/a:off"),
                    (frame_of(native), "p:xfrm/a:ext"),
                    (front, "p:spPr/a:xfrm/a:off"),
                    (front, "p:spPr/a:xfrm/a:ext"),
                )
            ):
                continue
            records.append(Playback(name, spid(native), front, glb, size))
            align(native, front, True)
            switch(native, spid(front), front.find(".//p:cNvPr", NS).get("name", ""), False)
            front.getparent().remove(front)
            changed = True
        if changed:
            parts[name] = dump(root)
    return records


def restore_playback(parts, records, warnings=None):
    """Reattach GIFs on update. Only render a new GIF if the GLB changed."""
    counts = None
    for record in records:
        name, front = record.slide, record.front
        root = xml(parts[name])
        native = next(el for el in shape_nodes(root) if spid(el) == spid(front))
        node = model_of(native)
        rels = {rel.get("Id"): rel for rel in xml(parts[relfile(name)])}
        glb = asset(parts, name, rels, node.get(EMBED), RELATION)
        align(native, front, False)
        switch(native, record.native_id, PREFIX + spid(front), True)
        native.addnext(front)
        if glb != record.glb:
            model = read_model(parts, name, node, [], spid(front))
            if needs_click(model) and warnings is not None:
                warnings[name].append(
                    "3D の GIF はスライド表示時に再生が始まります。クリックと同期できません。"
                    "回転のみなら export で 3D 効果に切り替えられます"
                )
            w, h = record.size
            gif = animated_gif({"model": model, "w": w, "h": h})
            if counts is None:
                counts = references(parts)
            blip = front.find("p:blipFill/a:blip", NS)
            replace_asset(parts, counts, name, root, [blip], "gif", OFFICE + "image", "image/gif", gif)
        parts[name] = dump(root)
