"""The pages of one beamer frame → one slide whose parts appear with clicks.

Beamer paints every step of a frame on a page of its own. The finished slides
of a frame are laid over each other here: what they share is kept once, and
the timeline shows and hides the rest. Pages that cannot be told exactly by
one slide stay slides of their own.
"""

import re
from collections import Counter, defaultdict
from functools import partial

from lxml import etree as ET
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from .build import Composer
from .common import FILTERS, NS, add, aim, q
from .masters import assign_stock, carry
from .overlay_merge import Merger
from .overlay_page import (
    ERRORS,
    NEAR,
    R,
    Reader,
    arrange,
    choice,
    doubles,
    furniture,
    remember,
    suits,
)
from .timing import Timing

CHART = "http://schemas.openxmlformats.org/drawingml/2006/chart"
NAV = re.compile(r"\\beamer@(framepages|documentpages) ?\{(\d+)\}(?:\{(\d+)\})?")


# ---- frames ------------------------------------------------------------
def frames(reader, nav, total):
    """[(pages of one frame, whether TeX itself said so)]"""
    found = by_nav(nav, total)
    if found:
        return [(pages, True) for pages in found]
    try:
        labels = list(reader.page_labels)
    except Exception:  # noqa: BLE001 - a damaged number tree
        labels = []
    if len(labels) != total:
        return [([n], False) for n in range(total)]
    result = []
    for n, label in enumerate(labels):
        if n and label == labels[n - 1]:
            result[-1].append(n)
        else:
            result.append([n])
    return [(pages, False) for pages in result]


def by_nav(nav, total):
    """Beamer notes the first and the last page of every frame."""
    try:
        text = nav.read_text("utf-8", "replace")
    except OSError:
        return None
    result, used, count = [], 0, None
    for kind, first, last in NAV.findall(text):
        if kind == "documentpages":
            count = int(first)
        elif last:
            first, last = int(first), int(last)
            if first > used + 1:
                # Pages outside every frame
                result += [[n] for n in range(used, first - 1)]
            # The parts of a frame that was broken all start at its first page.
            if last > used:
                result.append(list(range(max(first - 1, used), last)))
                used = last
    if count != total or used > total:
        return None
    return result + [[n] for n in range(used, total)]


# ---- the slide ---------------------------------------------------------
class Steps(Timing):
    """The effects PowerPoint calls Appear, Disappear, Font Color and Lines."""

    def effect(self, parent, e, click):
        if e["kind"] != "tone":
            return super().effect(parent, e, click)
        tn = self.node(
            add(parent, "par"), presetID=3, presetClass="emph", presetSubtype=2, fill="hold",
            nodeType="clickEffect" if click else "withEffect",
        )  # fmt: skip
        add(add(tn, "stCondLst"), "cond", delay=0)
        change = add(add(tn, "childTnLst"), "animClr", clrSpc="rgb", dir="cw")
        common = add(change, "cBhvr", override="childStyle")
        self.node(common, dur=max(1, round(e["duration"] * 1000)), fill="hold")
        ident, _, span = str(self.shapes[e["layer"]]).partition(".p")
        target = add(add(common, "tgtEl"), "spTgt", spid=ident)
        if span:
            add(add(target, "txEl"), "pRg", st=span, end=span)
        add(add(common, "attrNameLst"), "attrName").text = "style.color"
        add(add(change, "to"), "a:srgbClr", val=e["tone"])


def timeline(things, count, size, effects):
    """(p:timing or None, number of clicks before each step)"""
    shapes, events, clicks = {}, [], [0]
    for step in range(1, count):
        gone, come, change = [], [], []
        for thing in things:
            for target, steps, hues in targets(thing):
                if step - 1 in steps and step not in steps:
                    gone.append({"kind": "exit", "target": target})
                elif step in steps and step - 1 not in steps:
                    come.append({"kind": "enter", "target": target})
                if step in steps and hues:
                    before = max((s for s in steps if s < step), default=step)
                    if hues[step] != hues[before]:
                        change.append({"kind": "tone", "target": target, "tone": hues[step]})
            if step in thing.steps:
                before = [s for s in thing.steps if s < step]
                old = thing.motion.get(max(before), (0, 0)) if before else thing.home
                new = thing.motion.get(step, (0, 0))
                if max(abs(a - b) for a, b in zip(old, new)) > NEAR:
                    points = [[(p[0] - thing.home[0]) / size[0], (p[1] - thing.home[1]) / size[1]] for p in (old, new)]
                    # PowerPoint does not move a shape as a whole once its paragraphs appear one by one.
                    parts = [target for target, *_ in targets(thing)]
                    if len(parts) > 1 and painted(thing.node):
                        parts.append(f"{thing.ident}.b")
                    change += [{"kind": "action", "target": part, "points": points, "emphasis": "none"} for part in parts]
        name, duration, way = effects[step]
        clicks.append(clicks[-1] + bool(gone or come or change))
        for event in gone + come + change:
            event["layer"] = shapes.setdefault(event.pop("target"), len(shapes))
            event["effect"] = "disappear" if event["kind"] == "exit" and name == "appear" else name
            events.append(
                dict(event, group=clicks[-1], at=0, duration=duration, direction=way, repeat=1, reverse=False, ease="linear")
            )
    if not events:
        return None, clicks
    page = {"events": events, "layers": [{}] * len(shapes), "w": 1, "h": 1, "warnings": []}
    return Steps(page, {n: target for target, n in shapes.items()}).build(), clicks


def targets(thing):
    """(shape or paragraph, the steps that show it, its colour on each)"""
    tones = thing.tones or ()
    if thing.paras is None or len(set(thing.paras)) == 1 and not any(len(set(t.values())) > 1 for t in tones):
        return [(str(thing.ident), thing.steps, {})]
    if len(thing.paras) == 1:
        return [(str(thing.ident), thing.steps, tones[0])]
    return [(f"{thing.ident}.p{n}", steps, hues) for n, (steps, hues) in enumerate(zip(thing.paras, tones))]


def painted(node):
    """Whether a shape shows more than its text."""
    node = choice(node)
    fills = [q(f"a:{kind}Fill") for kind in ("solid", "grad", "patt", "blip")]
    return any(n.tag in fills for path in ("p:spPr/*", "p:spPr/a:ln/*") for n in node.findall(path, NS))


def builds(tree, nodes):
    """PowerPoint lists the shapes and charts that are animated, and by what they are built."""
    kinds = {
        node.find("*/" + q("p:cNvPr")).get("id"): node for node in map(choice, nodes)
        if node.tag == q("sp") or node.find("a:graphic/a:graphicData[@uri='%s']" % CHART, NS) is not None
    }  # fmt: skip
    entries, turn, groups = {}, Counter(), defaultdict(dict)
    for tn in tree.iter(q("p:cTn")):
        target = tn.find(".//" + q("p:spTgt")) if tn.get("presetClass") else None
        if target is None or (sp := kinds.get(target.get("spid"))) is None:
            continue
        ident, span = target.get("spid"), target.find("p:txEl/p:pRg", NS)
        ground = target.find(q("p:bg")) is not None
        kind = tn.get("presetClass"), span is not None or ground
        which = ident, kind, ground or (span.get("st") if span is not None else None)
        # Each paragraph takes part once in every build of its shape.
        group = groups[ident].setdefault((kind, turn[which]), len(groups[ident]))
        turn[which] += 1
        tn.set("grpId", str(group))
        entries.setdefault((ident, group), [sp, kind[1], False])[2] |= ground
    if not entries:
        return
    listing = ET.Element(q("bldLst"))
    tree.find(q("p:tnLst")).addnext(listing)
    for (ident, group), (sp, paragraphs, ground) in entries.items():
        if sp.tag != q("sp"):
            add(add(listing, "bldGraphic", spid=ident, grpId=group), "bldAsOne")
            continue
        entry = add(listing, "bldP", spid=ident, grpId=group)
        if paragraphs:
            levels = {int(p.get("lvl", 0)) for p in sp.iter(q("a:pPr"))}
            entry.set("build", "p")
            if len(levels) > 1:
                entry.set("bldLvl", str(max(levels) + 1))
            if ground:
                entry.set("animBg", "1")
        elif sp.find("p:nvSpPr/p:cNvSpPr[@txBox]", NS) is None and sp.find("p:nvSpPr/p:nvPr/p:ph", NS) is None:
            entry.set("animBg", "1")


def compose(things, slides, first):
    """The objects as they will stand on the first slide of the frame."""
    slide = slides[first]
    nodes, alias, holders = [], {}, set()
    serial = 1  # the slide itself

    def place(thing):
        nonlocal serial
        node = carry(thing.node, slides[first + thing.part.step].part, slide.part)
        lead_on(thing, node, slides, first)
        move(node, *(a - b for a, b in zip(thing.home, thing.part.shift)))
        fresh = {}
        for prop in node.iter(q("p:cNvPr")):
            old = prop.get("id")
            if old not in fresh:
                serial += 1
                fresh[old] = str(serial)
            prop.set("id", fresh[old])
        body = choice(node)
        thing.ident = int(body.find("*/" + q("p:cNvPr")).get("id"))
        kin = [n.get("id") for n in body.iter(q("p:cNvPr"))]
        for part in thing.parts:
            olds = [n.get("id") for n in part.body.iter(q("p:cNvPr"))]
            for old, new in zip(olds, kin if len(olds) == len(kin) else kin[:1]):
                alias.setdefault((part.step, old), new)
        for link in list(node.iter(q("a:stCxn"), q("a:endCxn"))):
            link.set("id", f"{thing.part.step}/{link.get('id')}")
        for holder in list(node.iter(q("p:ph"))):
            kind = holder.get("type", "body"), holder.get("idx")
            if kind in holders:
                shape = holder.getparent().getparent().getparent()
                holder.getparent().remove(holder)
                if (text := shape.find("p:nvSpPr/p:cNvSpPr", NS)) is not None:
                    text.set("txBox", "1")
            holders.add(kind)
        for double in doubles(node):
            recolor(double, thing)
        return node

    for thing in things:
        if thing.members:
            children = [place(member) for member in thing.members]
            serial += 1
            thing.ident = serial
            nodes.append(Composer.group(children, serial, thing.name))
        else:
            nodes.append(place(thing))
    for node in nodes:
        for link in list(node.iter(q("a:stCxn"), q("a:endCxn"))):
            step, _, old = link.get("id").partition("/")
            if new := alias.get((int(step), old)):
                link.set("id", new)
            else:
                link.getparent().remove(link)
    return nodes


def lead_on(thing, node, slides, first):
    """A symbol such as "next page" leads out of the frame only on some of its pages. That link remains."""
    if thing.part.kind not in ("group", "opaque"):
        return
    clicks = [n for n in choice(node).iter(q("a:hlinkClick"))]
    goals = {part: [link for leaf in part.leaves for link in leaf.links] for part in thing.parts}
    if any(len(links) != len(clicks) for links in goals.values()):
        return
    for n, click in enumerate(clicks):
        if goals[thing.part][n] is None and (part := next((p for p in thing.parts if goals[p][n]), None)):
            link = list(part.body.iter(q("a:hlinkClick")))[n]
            rel = slides[first + part.step].part.rels[link.get(R + "id")]
            click.set(R + "id", slides[first].part.relate_to(rel.target_part, rel.reltype))


def prune(part):
    """Forget the pictures and links of objects that are gone."""
    used = {v for n in part._element.iter() for k, v in n.attrib.items() if k.startswith(R)}
    for rid, rel in list(part.rels.items()):
        if rid not in used and rel.reltype in (RT.IMAGE, RT.SLIDE, RT.HYPERLINK):
            part.rels.pop(rid)


def move(node, dx, dy):
    if abs(dx) < 1 and abs(dy) < 1:
        return
    tops = [node] if node.tag != q("mc:AlternateContent") else [child for branch in node for child in branch]
    for top in tops:
        inner = top.iter(q("a:xfrm"), q("p:xfrm")) if top.tag == q("grpSp") else [next(top.iter(q("a:xfrm"), q("p:xfrm")))]
        for frame in inner:
            for name in ("a:off", "a:chOff"):
                if (spot := frame.find(q(name))) is not None:
                    spot.set("x", str(round(int(spot.get("x")) + dx)))
                    spot.set("y", str(round(int(spot.get("y")) + dy)))


def recolor(body, thing):
    """The colour of the first step that shows a paragraph is its own."""
    for p, hues in zip(body.iter(q("a:p")), thing.tones or ()):
        if hues:
            for props in p.iter(q("a:rPr"), q("a:endParaRPr")):
                for color in props.findall("a:solidFill/a:srgbClr", NS):
                    color.set("val", hues[min(hues)])
            for color in p.findall("a:pPr/a:buClr/a:srgbClr", NS):
                color.set("val", hues[min(hues)])


def merge(deck, slides, pages, composers, found, reader):
    """Merge the slides of each frame. Returns the slide of every page, counted
    from 0, and the number of clicks before the page is reached."""
    home = {slides[n].part: number for number, (group, _) in enumerate(found) for n in group}
    where = [(n, 0) for n in range(len(slides))]
    for number, (group, certain) in enumerate(found):
        if len(group) < 2:
            continue
        for run, clicks in runs(group, certain, number, slides, pages, composers, home, reader, deck):
            for n, click in zip(run, clicks):
                where[n] = run[0], click
    listing = deck.part._element.find(q("sldIdLst"))
    entries = list(listing)
    heirs = {}
    for n, (lead, _) in enumerate(where):
        if lead != n:
            heirs[slides[n].part] = slides[lead].part
            listing.remove(entries[n])
            deck.part.rels.pop(entries[n].get(R + "id"))
    stays = sorted({lead for lead, _ in where})
    for n in stays:
        for rel in slides[n].part.rels.values():
            if not rel.is_external and rel.target_part in heirs:
                aim(rel, heirs[rel.target_part])
    return [(stays.index(lead), click) for lead, click in where]


def separate(before, after, source):
    """A page that moves by itself needs its own slide, and so does one that pushes the other away."""
    return before["events"] or after["events"] or "/Dur" in source or entrance(after) is None


def entrance(page):
    """(effect, seconds, direction) of what appears on the page. None if the page comes as a whole."""
    change = page.get("transition") or {"type": "none"}
    if change["type"] in ("none", "cut"):
        return "appear", 0.001, "right"
    return (change["type"], change["duration"], change["direction"]) if change["type"] in FILTERS else None


def runs(group, certain, number, slides, pages, composers, home, pdf, deck):
    """Merge the pages of a frame as far as they are steps of one picture."""
    size = deck.slide_width, deck.slide_height
    start = 0
    while start < len(group):
        eye = Reader(home, slides)
        steps, known = [], {}
        ground = None
        for n in group[start:]:
            try:
                parts = eye.page(len(steps), slides[n], composers[n], number)
            except ERRORS as reason:
                pages[n]["apart"] = f"{type(reason).__name__}: {reason}"
                break
            sheet = slides[n]._element.find("p:cSld/p:bg", NS)
            paper = eye.shape(sheet) if sheet is not None else ""
            if steps:
                arrange(parts, known, size[0])
                around = [n for n in (group[0] - 1, group[-1] + 1) if 0 <= n < len(slides)]
                neighbours = partial(furniture, eye, slides, composers, around)
                reason = (
                    "background" if paper != ground
                    else "animation" if separate(pages[n - 1], pages[n], pdf.pages[n - 1])
                    else "different" if not suits(eye, steps[-1], parts, size[1], certain, neighbours)
                    else ""
                )  # fmt: skip
                if reason:
                    pages[n]["apart"] = reason
                    break
            ground = paper
            remember(parts, known)
            steps.append(parts)
        count = max(1, len(steps))
        while count > 1:
            run = group[start : start + count]
            try:
                clicks = unite(eye, steps[:count], run, slides, pages, composers, size, deck)
            except ERRORS as reason:
                pages[run[-1]]["apart"] = f"{type(reason).__name__}: {reason}"
                count -= 1
                continue
            yield run, clicks
            break
        for n in group[start : start + count]:
            prune(slides[n].part)
        start += count


def unite(eye, steps, run, slides, pages, composers, size, deck):
    """Make the slides of the run one slide. Returns the clicks before each step."""
    for part in (part for parts in steps for whole in parts for part in [whole, *whole.leaves]):
        part.figure = part.linked = None
    things = Merger(eye, [list(parts) for parts in steps], [composers[n] for n in run]).build()
    effects = [entrance(pages[n]) for n in run]
    nodes = compose(things, slides, run[0])
    tree, clicks = timeline(things, len(run), size, effects)
    if tree is not None:
        builds(tree, nodes)
    # From here on the slide changes. Everything uncertain is behind us.
    root = slides[run[0]]._element
    shapes = root.find("p:cSld/p:spTree", NS)
    for old in shapes[2:]:
        shapes.remove(old)
    shapes.extend(nodes)
    if tree is not None:
        tail = root.find(q("extLst"))
        root.insert(len(root) if tail is None else root.index(tail), tree)
    # The layout has a place for the title and for each of the running texts.
    texts = sorted({int(n.get("idx")) for n in shapes.iter(q("p:ph")) if n.get("idx")})
    for holder in shapes.iter(q("p:ph")):
        if holder.get("idx"):
            holder.set("idx", str(texts.index(int(holder.get("idx"))) + 1))
    if texts or shapes.find(".//" + q("p:ph")) is not None:
        assign_stock(deck, slides[run[0]], len(texts))
    return clicks


def outline(toc, where):
    """The outline of the PDF counts pages."""
    return [[level, title, where[page - 1][0] + 1, *more] for level, title, page, *more in toc if 1 <= page <= len(where)]


def join_notes(texts, where):
    """Beamer repeats the notes of a frame on every page that shows them."""
    result = {}
    for page in sorted(texts):
        if page < len(where):
            lines = result.setdefault(where[page][0], [])
            lines += [line for line in texts[page].split("\n") if line not in lines]
    return {number: "\n".join(lines) for number, lines in result.items()}
