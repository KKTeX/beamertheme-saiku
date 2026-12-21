"""Native Office model3d graphic frames and editable saiku meshes."""

import math
import re
from copy import deepcopy

from lxml import etree as ET
from pptx.opc.package import Part

from .common import NS, add, num, q, xml
from .model_glb import decode, pack, require, validate
from .model_turn import find_turn, read_turn
from .render import relfile, resolve, spid

MODEL = "http://schemas.microsoft.com/office/drawing/2017/model3d"
ANIM = "http://schemas.microsoft.com/office/drawing/2018/animation/model3d"
RELATION = "http://schemas.microsoft.com/office/2017/06/relationships/model3d"
CONTENT = "model/gltf.binary"  # Office's OPC spelling
M = "{" + MODEL + "}"
A3 = "{" + ANIM + "}"
EMBED = q("r:embed")


def child(parent, tag, **attrs):
    return ET.SubElement(parent, M + tag, {k: str(v) for k, v in attrs.items()})


def rotation(view):
    return {"a" + axis: round(math.remainder(angle, 360) * 60000) for axis, angle in zip("xyz", view)}


def animation(node, model):
    # MS-ODRAWXML 2.36/2.37. A complete forward/back cycle is one GLB clip.
    extensions = node.find(M + "extLst")
    uris = {}
    if extensions is not None:
        for ext in list(extensions):
            for name in ("embedAnim", "posterFrame"):
                if ext.find(A3 + name) is not None:
                    uris[name] = ext.get("uri")
                    extensions.remove(ext)
                    break
    if not any(model["turn"]) and "deformed" not in model:
        if extensions is not None and not len(extensions):
            node.remove(extensions)
        return
    if extensions is None:
        extensions = ET.Element(M + "extLst", nsmap={"a3danim": ANIM})
        viewport = next(el for el in node if el.tag in (M + "objViewport", M + "winViewport"))
        viewport.addprevious(extensions)
    play = add(extensions, "a:ext", uri=uris.get("embedAnim") or ANIM + "/embedAnim")
    clip = ET.SubElement(play, A3 + "embedAnim", animId="0")
    length = model["duration"] * (2 if model["reverse"] else 1)
    repeat = model["repeat"]
    ET.SubElement(
        clip,
        A3 + "animPr",
        length=num(length * 1000),
        offset=num(model["delay"] * 1000),
        count="indefinite" if isinstance(repeat, str) else str(repeat),
        auto="0" if model["start"] == "click" else "1",
    )
    poster = add(extensions, "a:ext", uri=uris.get("posterFrame") or ANIM + "/posterFrame")
    ET.SubElement(poster, A3 + "posterFrame", animId="0", frame="0")


def attach_model(slide, shape, layer, warnings):
    """Replace the picture in place, reusing its identity, links and raster."""
    model = validate(layer["model"])
    if model.get("finish") not in (None, "keep"):
        warnings.append(f"{layer.get('id')} の 3D 終了後の表示指定は TeX に保存")
    package = slide.part.package
    part = Part(package.next_partname("/ppt/media/model3d%d.glb"), CONTENT, package, pack(model))
    relation = slide.part.relate_to(part, RELATION)
    pic = shape._element
    image = pic.find("p:blipFill/a:blip", NS).get(EMBED)
    alt = ET.Element(q("mc:AlternateContent"), nsmap={"mc": NS["mc"]})
    pic.addprevious(alt)
    choice = ET.SubElement(alt, q("mc:Choice"), nsmap={"am3d": MODEL}, Requires="am3d")
    frame = add(choice, "graphicFrame")
    props = add(frame, "nvGraphicFramePr")
    props.append(deepcopy(pic.find("p:nvPicPr/p:cNvPr", NS)))
    add(add(props, "cNvGraphicFramePr"), "a:graphicFrameLocks")
    add(props, "nvPr")
    transform = deepcopy(pic.find("p:spPr/a:xfrm", NS))
    transform.tag = q("xfrm")
    frame.append(transform)
    graphic = add(add(frame, "a:graphic"), "a:graphicData", uri=MODEL)
    node = child(graphic, "model3d", **{EMBED: relation})
    local = child(node, "spPr")
    xfrm = add(local, "a:xfrm")
    add(xfrm, "a:off", x=0, y=0)
    add(xfrm, "a:ext", cx=shape.width, cy=shape.height)
    add(add(local, "a:prstGeom", prst="rect"), "a:avLst")
    # Match drawModel: unit sphere, camera at z=4, focal length 1.8 viewports.
    # A normalized radius of 0.5 metres corresponds to 18,000,000 EMU.
    camera = child(node, "camera")
    child(camera, "pos", x=0, y=0, z=72000000)
    child(camera, "up", dx=0, dy=36000000, dz=0)
    child(camera, "lookAt", x=0, y=0, z=0)
    child(camera, "perspective", fov=round(math.degrees(2 * math.atan(1 / 3.6)) * 60000))
    trans = child(node, "trans")
    child(trans, "meterPerModelUnit", n=500000, d=1000000)
    child(trans, "preTrans", dx=0, dy=0, dz=0)
    scale = child(trans, "scale")
    for axis in "xyz":
        child(scale, "s" + axis, n=1, d=1)
    child(trans, "rot", **rotation(model["view"]))
    child(trans, "postTrans", dx=0, dy=0, dz=0)
    raster = child(node, "raster", rName="saiku", rVer="1.0")
    child(raster, "blip", **{EMBED: image})
    child(node, "objViewport", viewportSz=min(shape.width, shape.height))
    # drawModel shades both sides with abs(dot(normal, light)). Office's
    # linear-light renderer needs opposing sources and much less ambient
    # light than the sRGB canvas. Calibrated against the Mac slide show.
    for kind, value, side in (("ambientLight", 35, 0), ("dirLight", 1400, 1), ("dirLight", 1400, -1)):
        light = child(node, kind, **({"angularRad": 0} if kind == "dirLight" else {}))
        add(child(light, "clr"), "a:scrgbClr", r=100000, g=100000, b=100000)
        child(light, "illuminance", n=value, d=1000)
        if side:
            child(light, "pos", x=-14400000 * side, y=23040000 * side, z=23400000 * side)
            child(light, "lookAt", x=0, y=0, z=0)
    animation(node, model)
    add(alt, "mc:Fallback").append(pic)


def frame_of(shape):
    if shape.tag == q("graphicFrame"):
        return shape
    return shape.find("mc:Choice/p:graphicFrame", NS)


def model_of(shape):
    frame = frame_of(shape)
    if frame is not None:
        return frame.find("a:graphic/a:graphicData/" + M + "model3d", NS)


def shift_model(alternative, dx, dy):
    if alternative.tag != q("graphicFrame") or model_of(alternative) is None:
        return False
    off = alternative.find("p:xfrm/a:off", NS)
    for key, delta in zip("xy", (dx, dy)):
        off.set(key, str(int(off.get(key)) + delta))
    return True


def seconds(token):
    value, suffix = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)(h|min|s|ms|µs|ns)?", token).groups()
    return float(value) * {"h": 3600, "min": 60, "s": 1, "ms": 0.001, "µs": 1e-6, "ns": 1e-9}[suffix or "ms"]


def read_model(parts, name, node, warnings, ident):
    rid = node.get(EMBED)
    require(rid and not node.get(q("r:link")))
    rel = next(r for r in xml(parts[relfile(name)]) if r.get("Id") == rid)
    require(rel.get("Type") == RELATION and rel.get("TargetMode", "Internal") == "Internal")
    target = resolve(name, rel)
    rot = node.find(M + "trans/" + M + "rot")
    view = [int(rot.get("a" + a, "0")) / 60000 if rot is not None else 0 for a in "xyz"]
    model, exact = decode(parts[target], view)
    baseline = model.copy()
    if not exact:
        warnings.append(f"{ident} の GLB は単色メッシュに変換し、投影・照明・動きを近似")
    props = node.find(".//" + A3 + "embedAnim/" + A3 + "animPr")
    if props is not None:
        duration = seconds(props.get("length")) / (2 if model["reverse"] else 1)
        if not math.isclose(model["duration"], duration, abs_tol=1e-8):
            model["duration"] = duration
        model["delay"] = seconds(props.get("offset", "0"))
        count = props.get("count", "1")
        if count == "0":
            model["turn"] = [0, 0, 0]
            model.pop("deformed", None)
        elif count != "indefinite":
            model["repeat"] = int(count)
        elif not isinstance(model["repeat"], str):
            model["repeat"] = "until-end"
        if props.get("auto") in ("false", "0"):
            model["start"] = "click"
        elif model["start"] == "click":
            model["start"] = "with"
            model.pop("trigger", None)
        if any(seconds(props.get(k, "0")) for k in ("st", "end")):
            warnings.append(f"{ident} の 3D シーンのトリミングは元の PPTX で保持")
    frame = next(node.iterancestors(q("graphicFrame")), None)
    if frame is not None:
        native = find_turn(frame.getroottree().getroot(), spid(frame))
        if native is not None:
            read_turn(native, model, baseline)
    return validate(model)


def model_line(parts, name, shape, ident, jump, page, w, h, warnings):
    node = model_of(shape)
    if node is None:
        if shape.find(".//" + M + "model3d") is not None:
            warnings.append(f"{ident} のグループ内 3D は静止画に変換")
        return None
    try:
        model = read_model(parts, name, node, warnings, ident)
    except (
        ValueError,
        KeyError,
        IndexError,
        TypeError,
        AttributeError,
        StopIteration,
        OverflowError,
        RecursionError,
    ):
        warnings.append(f"{ident} の 3D は互換画像を使用。元の PPTX にモデルを保持")
        return None

    def number(x):
        # Vertex payloads are parsed by Number(), outside TeX's fixed point
        # arithmetic. Preserve small details beyond eight decimal places.
        return str(int(x)) if x == int(x) else repr(x)

    def values(points):
        result = ",".join("/".join(number(x) for x in v) for v in points)
        # pdf-layers.mjs caps each hex-encoded payload at 131072 characters.
        # A large external float32 buffer can exceed this in decimal notation.
        if len(result) > 65536:
            for precision in range(9, 0, -1):
                result = ",".join("/".join(format(x, f".{precision}g") for x in v) for v in points)
                if len(result) <= 65536:
                    warnings.append(f"{ident} の頂点を有効数字 {precision} 桁に丸めて PDF に収録")
                    break
        return result

    def angles(key):
        return "{" + ",".join(number(x) for x in model[key]) + "}"

    opts = [
        "view=" + angles("view"),
        "turn=" + angles("turn"),
        "color=" + model["color"][1:],
        "duration=" + num(model["duration"]),
    ]
    if model["reverse"]:
        opts.append("reverse")
    if model["repeat"] != 1:
        opts.append("repeat=" + str(model["repeat"]))
    if model["start"] != "with":
        opts.append("start=" + model["start"])
    if model["delay"]:
        opts.append("delay=" + num(model["delay"]))
    if model.get("trigger"):
        opts.append("trigger=" + model["trigger"])
    if model.get("finish"):
        opts.append("finish=" + model["finish"])
    if isinstance(model["ease"], list):
        opts.append("bezier=" + angles("ease"))
    elif model["ease"] != "linear":
        opts.append("ease=" + model["ease"])
    if "deformed" in model:
        opts.append("target-vertices={" + values(model["deformed"]) + "}")
    faces = ",".join("/".join(str(i + 1) for i in f) for f in model["faces"])
    if len(faces) > 65536:
        warnings.append(f"{ident} の面データが PDF の上限を超えるため互換画像を使用")
        return None
    # As for saikuPlace, the isolated PDF page already contains the absolute
    # frame placement. Its ink bounds set the local mesh viewport.
    return "\n".join(
        [
            r"\node[xshift=0\saikuunit,yshift=-0\saikuunit] at (current page.north west) {% saiku3d " + spid(shape),
            r"\saikumodel[" + ",".join(opts) + jump + "]{" + ident + "}",
            "  {" + values(model["vertices"]) + "}",
            "  {" + faces + "}",
            rf"  {{\saikuArt{{{page}}}}}}};",
        ]
    )


def reconcile_models(parts, names, baseline, source):
    from .model_update import reconcile

    return reconcile(parts, names, baseline, source)
