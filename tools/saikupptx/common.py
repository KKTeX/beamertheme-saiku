from lxml import etree as ET

NS = {
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "a14": "http://schemas.microsoft.com/office/drawing/2010/main",
    "m": "http://schemas.openxmlformats.org/officeDocument/2006/math",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "mc": "http://schemas.openxmlformats.org/markup-compatibility/2006",
    "p14": "http://schemas.microsoft.com/office/powerpoint/2010/main",
    "p15": "http://schemas.microsoft.com/office/powerpoint/2012/main",
    "p159": "http://schemas.microsoft.com/office/powerpoint/2015/09/main",
    "asvg": "http://schemas.microsoft.com/office/drawing/2016/SVG/main",
    "k": "urn:saiku:pptx:1",
}


def q(tag):
    prefix, local = tag.split(":") if ":" in tag else ("p", tag)
    return f"{{{NS[prefix]}}}{local}"


def add(parent, tag, **attrs):
    return ET.SubElement(
        parent, q(tag), {q(k) if ":" in k else k: str(v) for k, v in attrs.items() if v is not None}
    )


def xml(data):
    root = ET.fromstring(data, ET.XMLParser(resolve_entities=False, no_network=True))
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD is not allowed in OOXML")
    return root


def dump(root):
    return ET.tostring(root, encoding="UTF-8", xml_declaration=True, standalone=True)


def num(n):
    return f"{n:.8f}".rstrip("0").rstrip(".") or "0"


DIRECTION = {"right": "r", "left": "l", "up": "u", "down": "d"}
OPPOSITE = {"right": "left", "left": "right", "up": "down", "down": "up"}
def aim(rel, part):
    """Let a relationship lead to another part. python-pptx remembers the old one once it was read."""
    for name in ("target_part", "target_partname", "target_ref"):
        vars(rel).pop(name, None)
    rel._target = part


TRANSITIONS = {
    "fade": "fade",
    "fade-black": "fade",
    "push": "push",
    "wipe": "wipe",
    "cut": "cut",
    "cover": "cover",
    "uncover": "pull",
    "dissolve": "dissolve",
    "split-in": "split",
    "split-out": "split",
    "blinds": "blinds",
    "checkerboard": "checker",
    "bars": "randomBar",
    "circle": "circle",
    "diamond": "diamond",
    "wheel": "wheel",
    "strips": "strips",
    "random": "random",
    "zoom": "zoom",
    "morph": "p159:morph",
}
FILTERS = {
    "fade": (10, "fade"),
    "wipe": (22, "wipe"),
    "blinds": (3, "blinds(horizontal)"),
    "box": (4, "box(out)"),
    "checkerboard": (5, "checkerboard(across)"),
    "circle": (6, "circle(out)"),
    "diamond": (8, "diamond(out)"),
    "dissolve": (9, "dissolve"),
    "plus": (13, "plus(out)"),
    "bars": (14, "randombar(horizontal)"),
    "split": (16, "barn(inHorizontal)"),
    "strips": (18, "strips(downRight)"),
    "wedge": (20, "wedge"),
    "wheel": (21, "wheel(4)"),
}


def point_at(parent, spid):
    """The target of a behavior. "7.p2" is a paragraph, "7.c0-4" are letters, "7.b" is the shape without its text."""
    key, _, span = str(spid).partition(".")
    target = add(add(parent, "tgtEl"), "spTgt", spid=key)
    if span == "b":
        add(target, "bg")
    elif span.startswith("p"):
        add(add(target, "txEl"), "pRg", st=span[1:], end=span[1:])
    elif span.startswith("c"):
        start, end = span[1:].split("-")
        add(add(target, "txEl"), "charRg", st=start, end=end)
