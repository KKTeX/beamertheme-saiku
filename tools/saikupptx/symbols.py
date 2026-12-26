"""Links that lie over drawings, above all the navigation symbols of beamer.

The PDF has a rectangle for each half of each symbol. PowerPoint has actions
such as "next slide". With them the symbols are the same on every slide, so
that a slide layout can hold them as one group.
"""

import math
from copy import deepcopy
from dataclasses import dataclass, field

from lxml import etree as ET
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from .common import NS, q
from .curves import inside, steps
from .drawing_paths import box as path_box
from .drawing_paths import write_geometry
from .inscribe import meet
from .trace import Drawing, Stroke

NAME = "ナビゲーション"
MARGIN = 1  # hyperref makes the rectangles this much larger than the text
SHOW = "ppaction://hlinkshowjump?jump="
TITLES = {
    "previousslide": "前のスライド", "nextslide": "次のスライド", "firstslide": "最初のスライド",
    "lastslide": "最後のスライド", "lastslideviewed": "直前に表示したスライド",
}  # fmt: skip


@dataclass
class Spot:
    """A symbol, or the half of it that has its own link."""

    rect: tuple
    link: int | None
    inks: list = field(default_factory=list)  # (steps, fill, stroke)


@dataclass
class Strip:
    spots: list
    box: tuple
    figure = None


# ---- reading -----------------------------------------------------------
def actions(doc, page):
    """Links to actions of the viewer, as (rectangle, name)."""
    result = []
    for xref, *_ in page.annot_xrefs():
        kind, name = doc.xref_get_key(xref, "A/N")
        where = doc.xref_get_key(xref, "Rect")
        if kind != "name" or where[0] != "array":
            continue
        try:
            x, y, u, v = map(float, where[1].strip("[]").split())
        except ValueError:
            continue
        points = [page_point(page, *p) for p in ((x, y), (u, v))]
        xs, ys = zip(*points)
        result.append(((min(xs), min(ys), max(xs), max(ys)), name.strip("/")))
    return result


def page_point(page, x, y):
    a, b, c, d, e, f = page.transformation_matrix * page.rotation_matrix
    return a * x + c * y + e, b * x + d * y + f


# ---- finding -----------------------------------------------------------
def strips(items, areas, touched):
    """Replace the symbols by strips in the list (index, owner, object).

    areas has (rectangle, link number or None). Links are taken for symbols
    where they touch each other and share a drawing, which no single link
    describes. touched names the links over text.
    """
    result = []
    for members in clusters([rect for rect, _ in areas], -0.1):
        found = [areas[n] for n in members]
        cover = union([rect for rect, _ in found])
        if len(found) < 3 or any(link in touched for _, link in found):
            continue
        cores = [tuple(v + MARGIN * (1 if i < 2 else -1) for i, v in enumerate(rect)) for rect, _ in found]
        drawn, shared, clear = [], False, True
        for spot, (_, owner, item) in enumerate(items):
            box = getattr(item, "box", None) if not isinstance(item, dict) else item["box"]
            box = getattr(item, "page_box", box)
            if box is None or not any(meet(box, core) for core in cores):
                continue
            if isinstance(item, Drawing) and inside(box, cover, 0.5):
                clear &= owner is None and simple(item)
                shared |= sum(meet(box, core) for core in cores) > 1
                drawn.append(spot)
            elif not isinstance(item, Drawing) or item.fill is None:
                clear = False
        if not (shared and clear):
            continue
        spots = [Spot(rect, link) for rect, link in sorted(found, key=lambda a: (round(a[0][1]), a[0][0]))]
        for spot in drawn:
            for ink, (x, y) in pieces(items[spot][2]):
                near = [s for s in spots if s.rect[0] <= x <= s.rect[2] and s.rect[1] <= y <= s.rect[3]] or spots
                min(near, key=lambda s: math.dist((x, y), middle(s.rect))).inks.append(ink)
        items[drawn[0]] = items[drawn[0]][0], None, Strip(spots, cover)
        for spot in reversed(drawn[1:]):
            del items[spot]
        result.append({link for _, link in found})
    return set().union(*result) - {None}


def simple(op):
    return op.label == "" and op.table is None and (op.fill is None or isinstance(op.fill, tuple))


def middle(box):
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def union(boxes):
    return tuple(f(v) for f, v in zip((min, min, max, max), zip(*boxes)))


def clusters(boxes, gap):
    """Numbers of the boxes that are not further apart than gap."""
    left, result = set(range(len(boxes))), []
    while left:
        group = [left.pop()]
        for a in group:
            near = [b for b in left if meet(boxes[a], boxes[b], -gap)]
            left.difference_update(near)
            group += near
        result.append(sorted(group))
    return sorted(result)


def pieces(op):
    """The parts of a drawing that lie apart, with their middles."""
    contours = []
    for step in steps(op.path):
        if step[0] == "M":
            contours.append([])
        contours[-1].append(step)
    boxes = [path_box(c) for c in contours]
    for group in clusters(boxes, 1.2):
        path = [step for n in group for step in contours[n]]
        yield (path, op.fill, op.stroke), middle(union([boxes[n] for n in group]))


# ---- writing -----------------------------------------------------------
def outlined(ink):
    """A filled triangle as a thick line around its core. It leaves the filling
    of the shape to the area that can be clicked."""
    path, fill, stroke = ink
    if stroke is None and "".join(step[0] for step in path) in ("MLL", "MLLZ", "MLLLZ"):
        a, b, c = (step[1] for step in path[:3])
        sides = math.dist(b, c), math.dist(c, a), math.dist(a, b)
        area = abs((b[0] - a[0]) * (c[1] - a[1]) - (c[0] - a[0]) * (b[1] - a[1])) / 2
        x, y = (sum(s * p[i] for s, p in zip(sides, (a, b, c))) / sum(sides) for i in (0, 1))
        core = [((px + x) / 2, (py + y) / 2) for px, py in (a, b, c)]
        return [("M", core[0]), ("L", core[1]), ("L", core[2]), ("Z",)], None, Stroke(*fill, 2 * area / sum(sides))
    return ink


def area(props, rect, ink, scaled):
    """The geometry of a drawing, and around it the area that can be clicked."""
    l, t, r, b = rect
    border = [("M", (l, t)), ("L", (r, t)), ("L", (r, b)), ("L", (l, b)), ("Z",)]
    if not ink:
        write_geometry(props, scaled([("R", (l, t), (r, b))]))
        return
    write_geometry(props, scaled(border + ink))
    paths = props.find(q("a:custGeom") + "/" + q("a:pathLst"))
    first = paths[0]
    second = ET.SubElement(paths, first.tag, {**first.attrib, "fill": "none"})
    first.set("stroke", "0")
    second.extend(first[len(border) :])


# ---- finishing the deck --------------------------------------------------
def goal(prop, part, order):
    """Number of the slide to which an object leads, else None."""
    link = prop.find(q("a:hlinkClick"))
    name = link.get(q("r:id")) if link is not None else None
    rel = part.rels[name] if name else None
    return order.get(id(rel.target_part)) if rel is not None and rel.reltype == RT.SLIDE else None


def meaning(number, target, last):
    """What a link to this slide can mean in PowerPoint. None is the slide itself."""
    places = max(0, number - 1), min(last, number + 1), 0, last, number
    return {name for name, place in zip((*list(TITLES)[:4], None), places) if place == target}


def settle(deck):
    """Turn links to neighbours into actions, and part what differs between slides."""
    order = {id(slide.part): n for n, slide in enumerate(deck.slides)}
    rows, groups = {}, []
    for n, slide in enumerate(deck.slides):
        for group in slide._element.iter(q("p:grpSp")):
            if group.find("p:nvGrpSpPr/p:cNvPr", NS).get("name") != NAME:
                continue
            groups.append((slide, group))
            for k, node in enumerate(group[2:]):
                prop = node.find("p:nvSpPr/p:cNvPr", NS)
                target = goal(prop, slide.part, order)
                if target is not None:
                    rows.setdefault((len(group), k), []).append((n, target, node, prop))
    varying = set()
    for members in rows.values():
        common = set.intersection(*(meaning(n, target, len(order) - 1) for n, target, *_ in members))
        name = next((k for k in (*TITLES, None) if k in common), "")
        for n, target, node, prop in members:
            link = prop.find(q("a:hlinkClick"))
            if name:
                link.set("action", SHOW + name)
                link.set(q("r:id"), "")
                prop.set("name", TITLES[name])
            elif name is None or n == target:
                prop.remove(link)
                prop.set("name", "記号")
            if name == "":
                varying.add(node)
    for slide, group in groups:
        part_from(slide, group, [node for node in group[2:] if node in varying])
        tidy_links(slide)


def part_from(slide, group, nodes):
    """Put the nodes into a second group, so that the first is the same on all slides."""
    if nodes and len(nodes) < len(group) - 2:
        other = ET.Element(group.tag)
        other.extend(deepcopy(part) for part in group[:2])
        other.extend(nodes)
        ids = [int(v) for v in slide._element.xpath("//@id") if v.isdigit()]
        other.find("p:nvGrpSpPr/p:cNvPr", NS).set("id", str(max(ids) + 1))
        group.addnext(other)
        fit(other)
        fit(group)


def fit(group):
    frames = []
    for node in group[2:]:
        off, ext = (node.find("p:spPr/a:xfrm/a:" + k, NS) for k in ("off", "ext"))
        x, y = int(off.get("x")), int(off.get("y"))
        frames.append((x, y, x + int(ext.get("cx")), y + int(ext.get("cy"))))
    l, t, r, b = union(frames)
    frame = group.find("p:grpSpPr/a:xfrm", NS)
    for tag in ("off", "chOff"):
        frame.find(q("a:" + tag)).attrib.update({"x": str(l), "y": str(t)})
    for tag in ("ext", "chExt"):
        frame.find(q("a:" + tag)).attrib.update({"cx": str(r - l), "cy": str(b - t)})


def tidy_links(slide):
    """Forget the relationships to slides that no object uses any more."""
    prefix = q("r:id")[:-2]
    used = {value for node in slide._element.iter() for name, value in node.attrib.items() if name.startswith(prefix)}
    for name, rel in list(slide.part.rels.items()):
        if rel.reltype == RT.SLIDE and name not in used:
            slide.part.rels.pop(name)
