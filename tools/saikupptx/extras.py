"""Optional round-trip hints. Never evaluate XML, TeX, or expressions from a deck."""

import base64
import hashlib
import json
import math
import re
from copy import deepcopy

from lxml import etree as ET
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI

from .common import NS, add, dump, num, q, xml

URI = "{51DA59B7-46AB-4C21-A159-1B78E2466196}"
SOURCE = "customXml/saiku.xml"


def embed_source(deck, tex):
    if tex.suffix.lower() != ".tex":
        raise ValueError("--embed-source requires a TeX input")
    root = ET.Element(q("k:source"), nsmap={"k": NS["k"]})
    root.text = base64.b64encode(tex.read_bytes()).decode("ascii")
    part = Part(PackURI("/" + SOURCE), "application/xml", deck.part.package, dump(root))
    deck.part.relate_to(part, RT.CUSTOM_XML)


def extract_source(parts, folder):
    if SOURCE in parts:
        root = xml(parts[SOURCE])
        if root.tag == q("k:source"):
            (folder / "source.tex.txt").write_bytes(base64.b64decode(root.text or "", validate=True))


def fingerprint(element):
    # Match the native tree, including the target, duration, order and path,
    # independent of namespace prefixes, whitespace and attribute order.
    values = [(el.tag, sorted(el.attrib.items()), (el.text or "").strip(), len(el)) for el in element.iter()]
    return hashlib.sha256(json.dumps(values).encode()).hexdigest()


def portable_fingerprint(node):
    """Allow clock renumbering, scheduling edits and uniform time scaling.

    Preserve targets, easing, actual values and the ratio of every interval.
    A change to one leg of a compound effect must invalidate the whole hint.
    """
    tree = deepcopy(node)
    for key in ("nodeType", "grpId", "repeatCount", "autoRev"):
        tree.attrib.pop(key, None)
    start = tree.find(q("stCondLst"))
    if start is not None:
        tree.remove(start)
    times = []
    for clock in tree.iter(q("cTn")):
        clock.attrib.pop("id", None)
        if clock is not tree and clock.getparent().getparent().tag == q("set"):
            continue
        if clock.get("dur", "").isdigit():
            times.append((clock, "dur"))
        cond = clock.find("p:stCondLst/p:cond", NS)
        if cond is not None and cond.get("delay", "").isdigit():
            times.append((cond, "delay"))
    divisor = math.gcd(*(int(el.get(key)) for el, key in times)) or 1
    for el, key in times:
        el.set(key, str(int(el.get(key)) // divisor))
    return fingerprint(tree)


def sign_hint(info, node):
    info.set("signature", fingerprint(node))
    info.set("portable", portable_fingerprint(node))


def write_hints(root, hints):
    previous = root.find("p:extLst", NS)
    if previous is not None:
        for ext in previous.findall("p:ext", NS):
            if ext.get("uri") == URI:
                previous.remove(ext)
        if not len(previous):
            root.remove(previous)
            previous = None
    if not hints:
        return
    ext = add(previous if previous is not None else add(root, "extLst"), "ext", uri=URI)
    table = ET.SubElement(ext, q("k:effects"), nsmap={"k": NS["k"]})
    for node, original in hints:
        info = add(table, "k:effect")
        sign_hint(info, node)
        info.text = json.dumps(original, separators=(",", ":"))


def hint_table(root, *, nodes=False):
    effects = root.findall("p:extLst/p:ext/k:effects/k:effect", NS)
    if not nodes:
        return {el.get("signature"): el.text for el in effects}
    table = {}
    for el in effects:
        table[el.get("signature")] = el
        key = el.get("portable")
        if key:
            # Two distinct original effects can share a native fallback.
            table[("portable", key)] = el if ("portable", key) not in table else None
    return table


def find_hint(table, node):
    if not table:
        return None
    exact = table.get(fingerprint(node))
    return exact if exact is not None else table.get(("portable", portable_fingerprint(node)))


def options(raw, seconds=None):
    # Only numeric fields, known option names, or single ASCII identifiers.
    # All braces and delimiters in the resulting TeX are generated here.
    def atom(v):
        if isinstance(v, (float, int)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= 1e6:
            return num(v)
        if isinstance(v, str) and re.fullmatch(r"[a-zA-Z0-9._-]{1,48}", v):
            return v
        raise ValueError("Invalid animation parameter")

    def values(rows, low, high):
        if not isinstance(rows, list) or not 1 <= len(rows) <= 4096:
            raise ValueError("Invalid animation data")
        if any(not isinstance(row, list) or not low <= len(row) <= high for row in rows):
            raise ValueError("Invalid point")
        return "{" + ",".join("/".join(map(atom, row)) for row in rows) + "}"

    data = json.loads(raw)
    if not isinstance(data, dict):
        raise TypeError("Expected effect parameters")
    ops = []
    for key, v in data.items():
        if v is None or v == "none":
            continue
        if key in ("home", "orient", "smooth", "trace"):
            if v is True:
                ops.append(key)
        elif key == "color":
            if isinstance(v, str) and re.fullmatch("#[0-9A-Fa-f]{6}", v):
                ops.append("color=" + v[1:])
        elif key in ("route", "keyframes"):
            if key == "keyframes" and seconds is not None:
                # The player takes its duration from the last frame.
                if not isinstance(v, list) or not v or not all(isinstance(row, list) and row for row in v):
                    raise ValueError("Invalid keyframes")
                last = v[-1][0]
                if not isinstance(last, (int, float)) or not 0 < last <= 3600:
                    raise ValueError("Invalid keyframe duration")
                for row in v:
                    row[0] = row[0] / last * seconds
            ops.append(key + "=" + (values(v, 2, 2) if key == "route" else values(v, 6, 7)))
        elif (key == "ease" and isinstance(v, list)) or key == "pivot":
            if not isinstance(v, list) or len(v) != (4 if key == "ease" else 2):
                raise ValueError("Invalid control points")
            ops.append(("bezier" if key == "ease" else key) + "={" + ",".join(map(atom, v)) + "}")
        elif key in (
            "in",
            "out",
            "emphasis",
            "direction",
            "path",
            "dx",
            "dy",
            "scale",
            "angle",
            "ease",
            "finish",
            "to",
            "follow",
        ):
            ops.append(key + "=" + atom(v))
    if not any(
        op.startswith(("in=", "out=", "emphasis=", "path=", "route=", "keyframes=", "home")) for op in ops
    ):
        raise ValueError("No effect to restore")
    return ops
