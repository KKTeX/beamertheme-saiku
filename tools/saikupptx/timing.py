"""PresentationML timing tree. All delays below are relative to a click."""

from collections import defaultdict
from itertools import count, pairwise

from lxml import etree as ET

from .common import DIRECTION, FILTERS, NS, OPPOSITE, TRANSITIONS, add, num, q


def transition_speed(sec):
    return "fast" if sec < 0.75 else "med" if sec < 1.5 else "slow"


def retime_morph(root, page):
    """Preserve the native object/word/character match, advance and sound
    settings if a project edits the duration of an existing Morph."""
    t = page.get("transition")
    if not t or t["type"] != "morph":
        return False
    morphs = root.findall(".//p:transition/p159:morph", NS)
    if not morphs:
        return False
    sec = t["duration"]
    for morph in morphs:
        node = morph.getparent()
        node.set(q("p14:dur"), str(max(1, round(sec * 1000))))
        node.set("spd", transition_speed(sec))
        parent = node.getparent()
        if parent.tag == q("mc:Choice"):
            for fallback in parent.getparent().findall("mc:Fallback/p:transition", NS):
                fallback.set("spd", transition_speed(sec))
                if q("p14:dur") in fallback.attrib:
                    fallback.set(q("p14:dur"), node.get(q("p14:dur")))
    return True


def transition(page):
    t = page["transition"]
    if not t or t["type"] == "none":
        return
    kind, sec = t["type"], t["duration"]
    name = TRANSITIONS.get(kind)
    if not name:
        page["warnings"].append(f"画面切り替え {kind} → fade")
        name = "fade"
    attrs = {}
    if name in ("wipe", "push", "cover", "pull"):
        attrs["dir"] = DIRECTION[t["direction"]]
    elif name in ("blinds", "checker", "randomBar"):
        attrs["dir"] = "horz" if t["direction"] in ("right", "left") else "vert"
    elif name == "split":
        attrs.update(dir=kind[6:], orient="horz" if t["direction"] in ("right", "left") else "vert")
    elif kind == "fade-black":
        attrs["thruBlk"] = 1
    elif kind == "morph":
        attrs["option"] = "byObject"
    # PowerPoint reads exact millisecond durations in the choice. Older
    # readers see a standard transition in the fallback branch.
    alt = ET.Element(q("mc:AlternateContent"), nsmap={k: NS[k] for k in ("mc", "p14", "p159")})
    speed = transition_speed(sec)
    choice = add(alt, "mc:Choice", Requires="p159" if kind == "morph" else "p14")
    add(add(choice, "transition", spd=speed, **{"p14:dur": max(1, round(sec * 1000))}), name, **attrs)
    fallback = add(add(alt, "mc:Fallback"), "transition", spd=speed)
    if kind == "morph":
        add(fallback, "fade")
    else:
        add(fallback, name, **attrs)
    return alt


def condition(node, delay, evt=None, shape=None, tag="stCondLst"):
    cond = add(add(node, tag), "cond", delay=delay, evt=evt)
    if evt:
        target = add(cond, "tgtEl")
        if shape is None:
            add(target, "sldTgt")
        else:
            add(target, "spTgt", spid=shape)


def motion_path(points):
    return " ".join(("L" if i else "M") + f" {num(x)} {num(y)}" for i, (x, y) in enumerate(points)) + " E"


class Timing:
    def __init__(self, page, shapes):
        self.page = page
        self.shapes = shapes
        self.ids = count(1)
        self.hints = []

    def node(self, parent, **attrs):
        return add(parent, "cTn", id=next(self.ids), **attrs)

    def build(self):
        channels = defaultdict(lambda: defaultdict(list))
        for e in self.page["events"]:
            if e["layer"] in self.shapes:
                channels[e.get("trigger")][e.get("group", e.get("stage"))].append(e)
        if not channels:
            return
        timing = ET.Element(q("timing"))
        root = self.node(
            add(add(timing, "tnLst"), "par"), dur="indefinite", restart="never", nodeType="tmRoot"
        )
        children = add(root, "childTnLst")
        for key in sorted(channels, key=lambda k: k is not None):
            seq = add(children, "seq", concurrent=1, nextAc="seek")
            if key:
                target = next(self.shapes[i] for i, l in enumerate(self.page["layers"]) if l.get("id") == key)
                tn = self.node(
                    seq,
                    nodeType="interactiveSeq",
                    restart="whenNotActive",
                    fill="hold",
                    evtFilter="cancelBubble",
                )
                condition(tn, 0, "onClick", target)
            else:
                tn = self.node(seq, nodeType="mainSeq", dur="indefinite")
                condition(seq, 0, "onPrev", tag="prevCondLst")
                condition(seq, 0, "onNext", tag="nextCondLst")
            steps = add(tn, "childTnLst")
            for group, events in sorted(channels[key].items()):
                click = self.node(add(steps, "par"), fill="hold")
                wait = group > (1 if key else 0)
                condition(click, "indefinite" if wait or not key else 0)
                if not key and not wait:
                    auto = add(click.find(q("stCondLst")), "cond", evt="onBegin", delay=0)
                    add(auto, "tn", val=tn.get("id"))
                block = self.node(add(add(click, "childTnLst"), "par"), fill="hold")
                condition(block, 0)
                effects = add(block, "childTnLst")
                for i, e in enumerate(events):
                    self.effect(effects, e, bool(group and not i))
            if key and len(channels[key]) > 1:
                condition(seq, 0, "onClick", target, "nextCondLst")
        return timing

    def effect(self, parent, e, click):
        if e["kind"] == "turn3d":
            from .model_turn import write_turn

            return write_turn(self, parent, e, click)
        layer = self.page["layers"][e["layer"]]
        spid = self.shapes[e["layer"]]
        kind, name = e["kind"], e["effect"]
        action = kind == "action"
        emph = e.get("emphasis")
        frames = e.get("frames") or []
        translates = e.get("points") or any(p["x"] or p["y"] for p in frames)
        klass = {"enter": "entr", "exit": "exit", "action": "path" if translates else "emph"}[kind]
        preset = FILTERS.get(name, ({"fly": 2, "zoom": 23, "rise": 42, "sink": 47}.get(name, 1),))[0]
        if action:
            spin = emph == "spin" or any(p["angle"] for p in frames)
            preset = 0 if klass == "path" else 8 if spin else 6
        duration = max(1, round(e["duration"] * 1000))
        tn = self.node(
            add(parent, "par"),
            presetClass=klass,
            presetID=preset,
            presetSubtype=0,
            nodeType="clickEffect" if click else "withEffect",
            fill="remove" if e.get("finish") == "reset" else "hold",
        )
        if e.get("loop"):
            tn.set("repeatCount", "indefinite")
        elif e["repeat"] > 1:
            tn.set("repeatCount", str(e["repeat"] * 1000))
        if e["reverse"]:
            tn.set("autoRev", "1")
        condition(tn, round(e["at"] * 1000))
        if e.get("loop") and not e.get("ambient"):
            condition(tn, 0, "onNext", tag="endCondLst")
        children = add(tn, "childTnLst")

        def behavior(tag, attrs=(), ms=duration, delay=0, bounce=False, **options):
            effect = add(children, tag, **options)
            common = add(effect, "cBhvr")
            clock = self.node(common, dur=max(1, ms), fill="hold", autoRev=1 if bounce else None)
            if tag != "set":
                ease = e["ease"]
                # Fit t²(3-2t) to a symmetric trapezoidal velocity profile.
                # A paced parabolic arc covers more distance near its ends.
                arc = tag == "animMotion" and (e.get("original") or {}).get("path") == "arc"
                ramp = "16500" if arc else "29200"
                if ease in ("smooth", "in"):
                    clock.set("accel", ramp if ease == "smooth" else "100000")
                if ease in ("smooth", "out"):
                    clock.set("decel", ramp if ease == "smooth" else "100000")
            if delay or tag == "set":
                condition(clock, delay)
            key, _, span = str(spid).partition(".")
            target = add(add(common, "tgtEl"), "spTgt", spid=key)
            if span.startswith("p"):
                add(add(target, "txEl"), "pRg", st=span[1:], end=span[1:])
            elif span.startswith("c"):
                start, end = span[1:].split("-")
                add(add(target, "txEl"), "charRg", st=start, end=end)
            if attrs:
                names = add(common, "attrNameLst")
                for attr in attrs:
                    add(names, "attrName").text = attr
            return effect

        def visible(show, delay):
            change = behavior("set", ["style.visibility"], 1, delay)
            add(add(change, "to"), "strVal", val="visible" if show else "hidden")

        def motion(points, **kwargs):
            behavior(
                "animMotion",
                ["ppt_x", "ppt_y"],
                origin="layout",
                path=motion_path(points),
                pathEditMode="relative",
                **kwargs,
            )

        def scale(value, y=None, start=None, **kwargs):
            change = behavior("animScale", ["ScaleX", "ScaleY"], **kwargs)
            if start is not None:
                add(change, "from", x=round(start * 100000), y=round(start * 100000))
            add(
                change,
                "by" if start is None else "to",
                x=round(value * 100000),
                y=round((value if y is None else y) * 100000),
            )

        if isinstance(e["ease"], list) or e["ease"] == "spring":
            self.page["warnings"].append(f"{e['id']} の速度曲線 → linear")
        if not action:
            enter = kind == "enter"
            if enter:
                visible(True, 0)
            if name in ("zoom", "faded-zoom"):
                small = 0.45 if name == "faded-zoom" else 0
                scale(1 if enter else small, start=small if enter else 1)
            if name in ("fly", "rise", "sink", "float"):
                direction = e["direction"]
                x, y = layer["x"] / self.page["w"], layer["y"] / self.page["h"]
                w, h = layer["w"] / self.page["w"], layer["h"] / self.page["h"]
                dx = int("right" in direction) - int("left" in direction)
                dy = int("down" in direction) - int("up" in direction)
                if name == "fly":
                    sx, sy = (-dx, -dy) if enter else (dx, dy)
                    subtype = {0: 0, -1: 8, 1: 2}[sx] + {0: 0, -1: 1, 1: 4}[sy]
                    tn.set("presetSubtype", str(subtype))
                    away = [
                        (-x - w if (dx > 0) == enter else 1 - x) if dx else 0,
                        (-y - h if (dy > 0) == enter else 1 - y) if dy else 0,
                    ]
                elif name == "float":
                    away = [dx * (-0.06 if enter else 0.06), dy * (-0.1 if enter else 0.1)]
                else:
                    away = [0, 0.16 if name == "rise" else -0.16]
                motion([away, [0, 0]] if enter else [[0, 0], away])
            if name not in ("appear", "disappear", "zoom", "fly"):
                if name not in FILTERS and name not in ("rise", "sink", "float", "faded-zoom"):
                    self.page["warnings"].append(f"{name} → fade")
                    tn.set("presetID", "10")
                filt = FILTERS.get(name, (10, "fade"))[1]
                if name == "wipe":
                    # PowerPoint names the edge where the wipe starts.
                    # saiku names the direction that edge travels.
                    d = OPPOSITE[e["direction"].split("-")[0]]
                    filt = "wipe(" + d + ")"
                    tn.set("presetSubtype", str({"right": 2, "up": 1, "left": 8, "down": 4}[d]))
                behavior("animEffect", transition="in" if enter else "out", filter=filt)
            if not enter:
                visible(False, 0 if name == "disappear" else duration - 1)
        else:
            if e.get("points"):
                motion(e["points"])
            if frames:
                rotate = any(p["angle"] for p in frames)
                resize = any(p["scale"] != 1 for p in frames)
                for a, b in pairwise(frames):
                    start, end = (round(p["t"] / frames[-1]["t"] * duration) for p in (a, b))
                    if start == end:
                        continue
                    span = {"ms": end - start, "delay": start}
                    if translates or not (rotate or resize):
                        motion([(p["x"], p["y"]) for p in (a, b)], **span)
                    if rotate:
                        behavior(
                            "animRot",
                            ["r"],
                            **span,
                            **{"from": round(a["angle"] * 60000), "to": round(b["angle"] * 60000)},
                        )
                    if resize:
                        scale(b["scale"], start=a["scale"], **span)
                if any(p.get("color") or p.get("opacity", 1) != 1 for p in frames):
                    self.page["warnings"].append("キーフレームの色・透明度は固定")
            if emph == "spin":
                behavior("animRot", ["r"], by=round(e["angle"] * 60000))
            elif emph in ("grow", "shrink", "vertical-grow"):
                scale(
                    1 if emph == "vertical-grow" else 1 / e["scale"] if emph == "shrink" else e["scale"],
                    e["scale"] if emph == "vertical-grow" else None,
                )
            elif emph != "none" or not len(children):
                if emph not in ("pulse", "grow-shrink"):
                    self.page["warnings"].append(f"{emph if emph != 'none' else name} → pulse")
                scale(e["scale"] if emph == "grow-shrink" else 1.14, ms=round(duration / 2), bounce=True)
        if e.get("finish") == "hide":
            visible(False, duration - 1)
        elif e.get("finish") in ("next-hide", "dim"):
            self.page["warnings"].append(f"finish={e['finish']} → keep")
        if e.get("original"):
            self.hints.append((tn, e["original"]))
