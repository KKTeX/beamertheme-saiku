"""Page changes: the PowerPoint transition that looks most like the player's.
Recorded in PowerPoint 16.118 for the names of the p14 and p15 namespaces."""

from .common import DIRECTION, OPPOSITE, TRANSITIONS, add, q

TRAVEL = object()  # the direction in which the pages move
ORIGIN = object()  # the side where the change starts
SIDE = object()  # left or right only
SLATS = object()  # vertical slats for a movement to the left or right
BARS = object()

# Of names with the same element the first one is read back from a foreign
# deck. Decks of this program keep the exact name (see write_change).
NATIVE = {
    "push": ("push", {"dir": TRAVEL}),
    "wipe": ("wipe", {"dir": TRAVEL}),
    "cover": ("cover", {"dir": TRAVEL}),
    "uncover": ("pull", {"dir": TRAVEL}),
    "fade-black": ("fade", {"thruBlk": "1"}),
    "blinds": ("blinds", {"dir": SLATS}),
    "bars": ("randomBar", {"dir": BARS}),
    "checkerboard": ("checker", {"dir": "horz"}),
    "split-in": ("split", {"orient": SLATS, "dir": "in"}),
    "split-out": ("split", {"orient": SLATS, "dir": "out"}),
    "box-in": ("zoom", {"dir": "in"}),
    "box-out": ("zoom", {"dir": "out"}),
    "zipper": ("comb", {"dir": BARS}),
    "rotate": ("newsflash", {}),
    "morph": ("p159:morph", {"option": "byObject"}),
    "zoom": ("p14:flythrough", {}),
    "flash": ("p14:flash", {}),
    "flip": ("p14:flip", {"dir": SIDE}),
    "cube": ("p14:prism", {"dir": TRAVEL}),
    "switch": ("p14:switch", {"dir": SIDE}),
    "gallery": ("p14:gallery", {"dir": SIDE}),
    "doors": ("p14:doors", {"dir": "vert"}),
    "shred": ("p14:shred", {"pattern": "strip", "dir": "in"}),
    "ripple": ("p14:ripple", {}),
    "glitter": ("p14:glitter", {"dir": ORIGIN, "pattern": "diamond"}),
    "honeycomb": ("p14:glitter", {"dir": ORIGIN, "pattern": "hexagon"}),
    "curtain": ("p15:prstTrans", {"prst": "curtains"}),
    "fracture": ("p15:prstTrans", {"prst": "fracture"}),
    "page-curl": ("p15:prstTrans", {"prst": "pageCurlSingle"}),
    # Likenesses among the plain transitions.
    "pan": ("push", {"dir": TRAVEL}),
    "filmstrip": ("push", {"dir": "d"}),
    "fly": ("cover", {"dir": TRAVEL}),
    "reveal": ("pull", {"dir": TRAVEL}),
    "fall": ("pull", {"dir": "d"}),
    "vortex": ("newsflash", {}),
    "wind": ("wipe", {"dir": TRAVEL}),
    "brushstroke": ("wipe", {"dir": TRAVEL}),
    "ink": ("circle", {}),
    "iris": ("circle", {}),
    "rings": ("circle", {}),
    "spiral-wipe": ("wheel", {"spokes": "1"}),
    "halftone": ("dissolve", {}),
    "confetti": ("dissolve", {}),
    "sand": ("p14:glitter", {"dir": "l", "pattern": "diamond"}),
    "accordion": ("split", {"orient": "vert", "dir": "out"}),
    "prism": ("blinds", {"dir": "vert"}),
    "split-flap": ("blinds", {"dir": "horz"}),
}
ROUGH = {"filmstrip", "wind", "brushstroke", "rings", "halftone", "confetti", "sand", "fall"}


def native(kind, direction):
    """Element name and attributes, or None for a name without a relative."""
    if kind not in NATIVE:
        tag = TRANSITIONS.get(kind)
        return tag and (tag, {})
    tag, attrs = NATIVE[kind]
    flat = direction in ("left", "right")
    values = {
        TRAVEL: DIRECTION[direction],
        ORIGIN: DIRECTION[OPPOSITE[direction]],
        SIDE: "l" if direction in ("left", "up") else "r",
        SLATS: "vert" if flat else "horz",
        BARS: "horz" if flat else "vert",
    }
    return tag, {key: values.get(value, value) for key, value in attrs.items()}


# What PowerPoint leaves out when it saves a file.
AXIS = dict.fromkeys(("blinds", "checker", "comb", "randomBar", "doors"), {"dir": "horz"})
DEFAULTS = {
    **AXIS,
    **{k: {"dir": "l"} for k in ("push", "wipe", "cover", "pull", "flip", "prism", "switch", "gallery")},
    "split": {"orient": "horz", "dir": "out"},
    "zoom": {"dir": "out"},
    "fade": {"thruBlk": "0"},
    "wheel": {"spokes": "4"},
    "glitter": {"dir": "l", "pattern": "diamond"},
    "shred": {"dir": "in", "pattern": "strip"},
}


def complete(tag, attrs):
    values = {**DEFAULTS.get(tag.split("}")[-1].split(":")[-1], {}), **attrs}
    return {k: {"true": "1", "false": "0"}.get(v, v) for k, v in values.items()}


def write_change(table, change):
    """The exact name, because several names share one native transition."""
    if change and change["type"] != "none":
        add(table, "k:change", kind=change["type"], direction=change["direction"])


def read_change(root, child):
    """Name and direction of a native transition, or None."""
    current = complete(child.tag, child.attrib)

    def alike(kind, direction):
        found = native(kind, direction)
        if not found or q(found[0]) != child.tag:
            return None
        wanted = complete(*found)
        return sum(1 if current.get(k) == v else -1 for k, v in wanted.items()), len(wanted)

    for saved in root.iter(q("k:change")):
        kind, direction = saved.get("kind"), saved.get("direction")
        if direction in DIRECTION and (score := alike(kind, direction)) and score[0] == score[1]:
            return kind, direction
    names = [*(k for k in TRANSITIONS if k not in NATIVE), *NATIVE]
    choices = [(k, d) for k in names for d in DIRECTION if alike(k, d)]
    return max(choices, key=lambda c: alike(*c)[0]) if choices else None
