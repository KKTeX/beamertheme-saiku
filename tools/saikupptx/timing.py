"""PresentationML timing tree. All delays below are relative to a click."""

from collections import defaultdict
from itertools import count, pairwise

from lxml import etree as ET

from . import marks
from .changes import ROUGH, native
from .common import FILTERS, NS, OPPOSITE, add, num, point_at, q
from .together import travel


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


def beamer_transition(source):
    """\\transfade, \\transwipe and the like of beamer itself, from the page of the PDF."""
    entry = source.get("/Trans")
    entry = entry.get_object() if entry is not None else {}
    kind = str(entry.get("/S", "/R"))[1:].lower()
    if kind == "split":
        kind += "-in" if entry.get("/M") == "/I" else "-out"
    kind = "dissolve" if kind == "glitter" else kind
    if native(kind, "right") is None:
        return None
    turn = entry.get("/Di", 270 if entry.get("/Dm", "/H") == "/H" and kind in ("split-in", "split-out", "blinds") else 0)
    way = {90: "up", 180: "left", 270: "down"}.get(turn, "right")
    return {"type": kind, "duration": float(entry.get("/D", 1)), "direction": way}


def transition(page):
    t = page["transition"]
    if not t or t["type"] == "none":
        return
    kind, sec = t["type"], t["duration"]
    found = native(kind, t["direction"])
    if not found or kind in ROUGH:
        page["warnings"].append(f"画面切り替え {kind} → {(found or ['fade'])[0].split(':')[-1]}")
    name, attrs = found or ("fade", {})
    space = name.split(":")[0] if ":" in name else "p14"
    # PowerPoint reads exact millisecond durations in the choice. Older
    # readers see a standard transition in the fallback branch.
    alt = ET.Element(q("mc:AlternateContent"), nsmap={k: NS[k] for k in dict.fromkeys(("mc", "p14", "p159", space))})
    speed = transition_speed(sec)
    choice = add(alt, "mc:Choice", Requires=space)
    add(add(choice, "transition", spd=speed, **{"p14:dur": max(1, round(sec * 1000))}), name, **attrs)
    fallback = add(add(alt, "mc:Fallback"), "transition", spd=speed)
    if ":" in name:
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


def stops(e):
    """An effect "until next click" that ends as it began. Held, itself or its
    behaviors, it would freeze halfway (recorded in 16.118)."""
    turns = (e.get("angle") or 0) % 360 == 0 if e.get("emphasis") == "spin" else e.get("emphasis") in ("pulse", "grow-shrink", "none")
    return bool(e.get("loop") and not e.get("ambient") and (e["reverse"] or (turns and not e.get("points") and not e.get("frames"))))


class Timing:
    def __init__(self, page, shapes):
        self.page = page
        self.shapes = shapes
        self.ids = count(1)
        self.hints = []
        self.companions = []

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
                blocks, first = add(click, "childTnLst"), True
                # Beside an endless effect, the next click would freeze the others
                # of its block halfway (recorded in 16.118). It gets its own block.
                endless = [e for e in events if e.get("loop") and e.get("ambient")]
                for some in [e for e in events if e not in endless], endless:
                    if not some:
                        continue
                    block = self.node(add(blocks, "par"), fill="hold")
                    condition(block, 0)
                    effects = add(block, "childTnLst")
                    for e in some:
                        self.effect(effects, e, bool(group and first))
                        first = False
            if key and len(channels[key]) > 1:
                condition(seq, 0, "onClick", target, "nextCondLst")
        return timing

    def start(self, e, layer):
        """Paths are relative to the place in the file, not to the last one."""
        x, y = layer.get("shift", (0, 0))
        if e["kind"] != "action" and (base := e.get("base")):
            x += base["x"] * layer["w"] / self.page["w"]
            y += base["y"] * layer["h"] / self.page["h"]
        return x, y

    def hide_next(self, tn, spid):
        """After the animation: "Hide on Next Mouse Click"."""
        change = add(add(tn, "subTnLst"), "set")
        common = add(change, "cBhvr", override="childStyle")
        add(common, "cTn", dur=1, fill="hold", display=0, masterRel="nextClick", afterEffect=1)
        point_at(common, spid)
        add(add(common, "attrNameLst"), "attrName").text = "style.visibility"
        add(add(change, "to"), "strVal", val="hidden")

    def effect(self, parent, e, click):
        if e["kind"] == "turn3d":
            from .model_turn import write_turn

            return write_turn(self, parent, e, click)
        tn = marks.write(self, parent, e, click)
        if tn is None:
            tn = self.native(parent, e, click)
        if e.get("finish") == "next-hide":
            self.hide_next(tn, self.shapes[e["layer"]])

    def native(self, parent, e, click):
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
            fill="remove" if e.get("finish") == "reset" or stops(e) else "hold",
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
            # A held filter keeps every later exit of the same object from being seen.
            held = None if tag == "animEffect" or stops(e) else "hold"
            clock = self.node(common, dur=max(1, ms), fill=held, autoRev=1 if bounce else None)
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
            point_at(common, spid)
            if attrs:
                names = add(common, "attrNameLst")
                for attr in attrs:
                    add(names, "attrName").text = attr
            return effect

        def visible(show, delay):
            change = behavior("set", ["style.visibility"], 1, delay)
            add(add(change, "to"), "strVal", val="visible" if show else "hidden")

        def motion(points, **kwargs):
            x, y = self.start(e, layer)
            points = [(a + x, b + y) for a, b in points]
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
            if name == "fly":
                sides = {"left": (2, 8), "right": (8, 2), "up": (4, 1), "down": (1, 4)}
                tn.set("presetSubtype", str(sum(v[not enter] for k, v in sides.items() if k in e["direction"])))
            away = travel(e, layer, self.page)
            if away:
                motion([away, [0, 0]] if enter else [[0, 0], away])
            if name not in ("appear", "disappear", "zoom", "fly"):
                if name not in FILTERS and name not in ("rise", "sink", "float", "faded-zoom") and not e.get("filter"):
                    self.page["warnings"].append(f"{name} → fade")
                    tn.set("presetID", "10")
                filt = FILTERS.get(name, (10, "fade"))[1]
                if e.get("filter"):
                    preset, subtype, filt = e["filter"]
                    tn.set("presetID", str(preset))
                    tn.set("presetSubtype", str(subtype))
                elif name == "wipe":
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
                # "From" and "to" would replace what earlier effects have turned or
                # resized. Differences add up, also with an effect at the same time.
                turned, size = 0, 1

                def turn_to(angle, **span):
                    nonlocal turned
                    by, turned = round(angle * 60000) - turned, round(angle * 60000)
                    behavior("animRot", ["r"], **span, by=by)

                def grow_to(value, **span):
                    nonlocal size
                    by = max(1, round(value / size * 100000)) / 100000
                    size *= by
                    scale(by, **span)

                if frames[0]["angle"]:
                    turn_to(frames[0]["angle"], ms=1)
                if frames[0]["scale"] != 1:
                    grow_to(frames[0]["scale"], ms=1)
                for a, b in pairwise(frames):
                    start, end = (round(p["t"] / frames[-1]["t"] * duration) for p in (a, b))
                    if start == end:
                        continue
                    span = {"ms": end - start, "delay": start}
                    if translates or not (rotate or resize):
                        motion([(p["x"], p["y"]) for p in (a, b)], **span)
                    if rotate:
                        turn_to(b["angle"], **span)
                    if resize:
                        grow_to(b["scale"], **span)
            if emph == "spin":
                behavior("animRot", ["r"], by=round(e["angle"] * 60000))
            elif emph in ("grow", "shrink", "vertical-grow"):
                scale(
                    1 if emph == "vertical-grow" else 1 / e["scale"] if emph == "shrink" else e["scale"],
                    e["scale"] if emph == "vertical-grow" else None,
                )
            elif name == "count":
                scale(1)  # The number rests, but its step still counts.
            elif emph != "none" or not len(children):
                if emph not in ("pulse", "grow-shrink"):
                    self.page["warnings"].append(f"{emph if emph != 'none' else name} → pulse")
                scale(e["scale"] if emph == "grow-shrink" else 1.14, ms=round(duration / 2), bounce=True)
        if e.get("finish") == "hide":
            visible(False, duration - 1)
        if e.get("original"):
            self.hints.append((tn, e["original"]))
        if e.get("companion"):
            self.companions.append(tn)
        return tn
