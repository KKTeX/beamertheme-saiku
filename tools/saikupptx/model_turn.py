"""PowerPoint's editable 3D Turntable behavior and its TeX counterpart."""

import math
from itertools import count

from .common import NS, add, q

# drawModel applies X first in object space, then Y and Z in view space.
# With a tilted initial view a view-space X rotation rolls the projected poles.
AXES = ("3d.object.rotation.x", "3d.view.rotation.y", "3d.view.rotation.z")


def needs_click(model):
    # PowerPoint for Mac starts even a hidden animated GIF on slide entry.
    return model.get("start") == "click" or bool(model.get("trigger")) or model.get("repeat") == "until-click"


def prefers_movie(model, mode):
    """Reserve frame playback for motion that a Turntable cannot express."""
    if mode == "native" or not (any(model["turn"]) or "deformed" in model):
        return False
    if mode == "rendered":
        return True
    return (
        "deformed" in model
        or model.get("ease", "linear") != "linear"
        or bool(model["view"][2] and model["turn"][1])
    )


def schedule(page, layer_index):
    layer = page["layers"][layer_index]
    model = layer["model"]
    if not any(model["turn"]):
        return
    clock = layer.get("modelClock", {})
    page["events"].append(
        {
            "kind": "turn3d",
            "layer": layer_index,
            "group": clock.get("group", int(model.get("start") == "click")),
            "trigger": model.get("trigger"),
            "at": model.get("delay", 0),
            "model": model,
        }
    )


def write_axes(tn, spid, model, ids):
    """The actual Office preset uses p:animRot, one behavior per active axis."""
    tn.set("presetID", "37")
    tn.set("presetClass", "emph")
    tn.set("presetSubtype", "128")
    tn.set("fill", "remove" if model.get("finish") == "reset" else "hold")
    for k in ("repeatCount", "autoRev", "accel", "decel"):
        tn.attrib.pop(k, None)
    repeat = model.get("repeat", 1)
    if repeat != 1:
        tn.set("repeatCount", "indefinite" if isinstance(repeat, str) else str(repeat * 1000))
    if model.get("reverse"):
        tn.set("autoRev", "1")
    if model.get("ease") == "smooth":
        tn.set("accel", "29200")
        tn.set("decel", "29200")
    start = tn.find("p:stCondLst/p:cond", NS)
    if start is None:
        start = add(add(tn, "stCondLst"), "cond")
    start.set("delay", str(round(1000 * model.get("delay", 0))))
    children = tn.find(q("childTnLst"))
    if children is None:
        children = add(tn, "childTnLst")
    end = tn.find(q("endCondLst"))
    if repeat == "until-click" and end is None:
        end = add(tn, "endCondLst")
        children.addprevious(end)
        add(add(add(end, "cond", evt="onNext", delay=0), "tgtEl"), "sldTgt")
    elif repeat != "until-click" and end is not None and end.find("p:cond[@evt='onNext']", NS) is not None:
        tn.remove(end)
    old = {axis_name(child): child for child in children}
    children[:] = []
    for name, angle in zip(AXES, model["turn"], strict=True):
        if not angle and (any(model["turn"]) or name != AXES[1]):
            continue
        rot = old.get(name)
        if rot is None:
            rot = add(children, "animRot")
            behavior = add(rot, "cBhvr")
            clock = add(behavior, "cTn", id=next(ids), fill="hold")
            add(add(behavior, "tgtEl"), "spTgt", spid=spid)
            add(add(behavior, "attrNameLst"), "attrName").text = name
        else:
            children.append(rot)
            clock = rot.find("p:cBhvr/p:cTn", NS)
        rot.set("by", str(round(angle * 60000)))
        clock.set("dur", str(max(1, round(model["duration"] * 1000))))


def write_turn(builder, parent, event, click):
    tn = builder.node(add(parent, "par"), nodeType="clickEffect" if click else "withEffect")
    write_axes(tn, builder.shapes[event["layer"]], event["model"], builder.ids)


def axis_name(rot):
    return rot.findtext("p:cBhvr/p:attrNameLst/p:attrName", None, NS)


def is_turn(tn):
    if tn.get("presetID") != "37" or tn.get("presetClass") != "emph":
        return False
    children = tn.find(q("childTnLst"))
    return (
        children is not None
        and len(children) > 0
        and all(
            r.tag == q("animRot")
            and axis_name(r) in (*AXES, "3d.view.rotation.x", "3d.object.rotation.y", "3d.object.rotation.z")
            and r.get("by") is not None
            and r.find("p:cBhvr/p:cTn", NS) is not None
            for r in children
        )
    )


def find_turn(root, key):
    for tn in root.findall(".//p:cTn[@presetID='37']", NS):
        if is_turn(tn) and {s.get("spid") for s in tn.iter(q("spTgt"))} == {str(key)}:
            return tn


def read_turn(tn, model, baseline):
    """Use the slide clocks when edited in the PowerPoint animation pane."""
    turn = [0, 0, 0]
    times = []
    for child in tn.find(q("childTnLst")):
        turn["xyz".index(axis_name(child)[-1])] += int(child.get("by")) / 60000
        times.append(int(child.find("p:cBhvr/p:cTn", NS).get("dur")) / 1000)
    # Keep the precision of the source if only the Office quantization changed.
    model["turn"] = [
        old if abs(old - new) <= 0.5 / 60000 else new for old, new in zip(baseline["turn"], turn, strict=True)
    ]
    if not math.isclose(max(times), baseline["duration"], abs_tol=0.00051):
        model["duration"] = max(times)
    if tn.get("repeatCount") == "indefinite":
        model["repeat"] = (
            "until-click" if tn.find("p:endCondLst/p:cond[@evt='onNext']", NS) is not None else "until-end"
        )
    else:
        repeat = round(int(tn.get("repeatCount", "1000")) / 1000)
        if repeat != baseline["repeat"]:
            model["repeat"] = repeat
    model["reverse"] = tn.get("autoRev") in ("1", "true")
    # A withEffect can be part of a click group led by another effect.
    step = next(
        (
            a
            for a in tn.iterancestors(q("cTn"))
            if a.find("p:stCondLst/p:cond[@delay='indefinite']", NS) is not None
        ),
        None,
    )
    manual = step is not None and step.find("p:stCondLst/p:cond[@evt='onBegin']", NS) is None
    model["start"] = (
        "click" if manual or tn.get("nodeType") == "clickEffect" or model.get("trigger") else "with"
    )
    delay = tn.find("p:stCondLst/p:cond", NS)
    if delay is not None and delay.get("delay", "").isdigit():
        seconds = int(delay.get("delay")) / 1000
        if not math.isclose(seconds, baseline["delay"], abs_tol=0.00051):
            model["delay"] = seconds


def revise_turn(root, key, model):
    tn = find_turn(root, key)
    if tn is not None:
        ids = count(1 + max(int(c.get("id", "0")) for c in root.iter(q("cTn"))))
        # Standalone Turntable steps can switch between autoplay and click
        # without changing the start condition of any unrelated effect.
        main = next((a for a in tn.iterancestors(q("cTn")) if a.get("nodeType") == "mainSeq"), None)
        if main is not None and len(main.findall(".//p:cTn[@nodeType]", NS)) == 1:
            step = main.find("p:childTnLst/p:par/p:cTn", NS)
            if step is not None:
                conditions = step.find(q("stCondLst"))
                if conditions is not None:
                    auto = conditions.find("p:cond[@evt='onBegin']", NS)
                    if model.get("start") == "click":
                        tn.set("nodeType", "clickEffect")
                        if auto is not None:
                            conditions.remove(auto)
                    else:
                        tn.set("nodeType", "withEffect")
                        if auto is None:
                            add(add(conditions, "cond", evt="onBegin", delay=0), "tn", val=main.get("id"))
        write_axes(tn, key, model, ids)
        return True
    return False
