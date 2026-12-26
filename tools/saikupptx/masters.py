"""What every slide repeats belongs in a slide layout.

Beamer paints its headline, footline and background on each page. As layout
shapes they can be changed once for all slides, and "New Slide" starts with
the same design, a title in the right place and text in the type of the others.
"""

from collections import Counter
from copy import deepcopy
from hashlib import sha256

from lxml import etree as ET
from pptx.opc.constants import CONTENT_TYPE as CT
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.parts.slide import SlideLayoutPart

from .common import NS, add, aim, q
from .connect import relink
from .framed import NAME

R = "{" + NS["r"] + "}"
SHAPES = {q("p:sp"), q("p:grpSp"), q("p:cxnSp"), q("p:pic")}
LIMIT = 6
# Stock layouts for a title with no, one or two blocks of running text.
STOCK = {0: 5, 1: 1, 2: 3}
KINDS = {0: "", 1: "・本文", 2: "・2段"}
LEVELS = 5


class Grid(dict):
    """TeX places the same footer some nanometres apart. Take the closest value seen before."""

    def snap(self, value, reach=150):
        cell = value // (2 * reach)
        known = [v for c in (cell - 1, cell, cell + 1) for v in self.get(c, ()) if abs(v - value) <= reach]
        if not known:
            self.setdefault(cell, []).append(value)
        return min(known, key=lambda v: abs(v - value), default=value)


class Item:
    """One object of a slide, with a key that is the same for equal objects."""

    def __init__(self, node, part, moving, grid):
        self.node = node
        self.box = bounds(node)
        self.key = None
        ids = {n.get("id") for n in node.iter(q("p:cNvPr"))}
        named = any((n.get("name") or "").startswith("!!") for n in node.iter(q("p:cNvPr")))
        prop = node.find("p:nvSpPr/p:cNvPr", NS)
        self.frame = prop is not None and prop.get("name", "").startswith(NAME + " ")
        if node.tag not in SHAPES or self.box is None or named or ids & moving:
            return
        if node.find(".//" + q("p:ph")) is not None or node.find(".//" + q("mc:AlternateContent")) is not None:
            return
        self.key = signature(node, part, grid)


def signature(node, part, grid):
    """Hash without identifiers. None if it depends on a part that a layout cannot have."""
    copy = deepcopy(node)
    for n in copy.iter(q("p:cNvPr")):
        n.attrib.pop("id", None)
        n.attrib.pop("name", None)
        for ext in n.findall(q("a:extLst")):
            n.remove(ext)
    for n in copy.iter(q("a:stCxn"), q("a:endCxn")):
        n.attrib.pop("id", None)
    for field in copy.iter(q("a:fld")):
        text = field.find(q("a:t"))
        if text is not None:
            text.text = ""
    for n in copy.iter():
        for name, value in n.attrib.items():
            if name in ("x", "y", "cx", "cy", "w", "h") and value.lstrip("-").isdigit():
                n.set(name, str(grid.snap(int(value))))
            elif name.startswith(R) and value:
                rel = part.rels[value]
                if not rel.is_external and rel.reltype not in (RT.IMAGE, RT.SLIDE):
                    return None
                n.set(name, rel.target_ref if rel.is_external else str(rel.target_part.partname))
    return sha256(ET.tostring(copy, method="c14n")).hexdigest()


def bounds(node):
    frame = node.find("p:spPr/a:xfrm", NS)
    frame = node.find("p:grpSpPr/a:xfrm", NS) if frame is None else frame
    frame = node.find("p:xfrm", NS) if frame is None else frame
    if frame is None:
        frame = node.find(".//" + q("a:xfrm"))
    if frame is None or frame.find(q("a:off")) is None:
        return None
    off, ext = frame.find(q("a:off")), frame.find(q("a:ext"))
    x, y, w, h = int(off.get("x")), int(off.get("y")), int(ext.get("cx")), int(ext.get("cy"))
    if int(frame.get("rot", 0)) % 10800000:
        side = (w * w + h * h) ** 0.5
        x, y, w, h = x + (w - side) / 2, y + (h - side) / 2, side, side
    return x, y, x + w, y + h


def meet(a, b, slack=6350):
    return min(a[2], b[2]) - max(a[0], b[0]) > slack and min(a[3], b[3]) - max(a[1], b[1]) > slack


class Page:
    def __init__(self, slide, grid):
        self.slide = slide
        root = slide._element
        moving = {n.get("spid") for n in root.iter(q("p:spTgt"))}
        self.items = [Item(n, slide.part, moving, grid) for n in root.find("p:cSld/p:spTree", NS)[2:]]
        self.title = next(
            (n for n in root.iter(q("p:sp")) if n.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None), None
        )
        texts = {n.find("p:nvSpPr/p:nvPr/p:ph[@idx]", NS): n for n in root.iter(q("p:sp"))}
        # Of a text with formulas, the version for other programs comes second.
        texts = {int(ph.get("idx")): n for ph, n in reversed(texts.items()) if ph is not None}
        self.bodies = [texts[k] for k in sorted(texts)]
        self.words = "".join(t.text or "" for t in self.title.iter(q("a:t"))) if self.title is not None else ""
        self.ground = root.find("p:cSld/p:bg", NS)
        self.paper = "bg" + (signature(self.ground, slide.part, grid) or "") if self.ground is not None else None

    @property
    def keys(self):
        found = {item.key for item in self.items if item.key}
        return found | {self.paper} if self.paper and self.paper != "bg" else found

    def fits(self, chosen):
        """Layout objects lie below everything that stays on the slide. The frame of a word stays with the word."""
        stay, seen = [], set()
        for n, item in enumerate(self.items):
            above = self.items[n + 1 :] if item.frame and item.key in chosen else ()
            if any(k.key not in chosen and (k.box is None or meet(item.box, k.box)) for k in above):
                return item.key
            if item.key in chosen and item.key not in seen:
                seen.add(item.key)
                if any(box is None or meet(item.box, box) for box in stay):
                    return item.key
            else:
                stay.append(item.box)
        return None


def frames(pages):
    """Overlays of one frame count once."""
    numbers, current = [], 0
    for before, page in zip([None, *pages], pages):
        if before is not None:
            a, b = before.keys, page.keys
            same = page.words == before.words and len(a & b) >= 0.5 * max(1, min(len(a), len(b)))
            current += not same
        numbers.append(current)
    return numbers


def layouts(deck):
    """Move the common objects. Returns the number of designs found."""
    stretch(deck)
    grid = Grid()
    pages = [Page(slide, grid) for slide in deck.slides]
    count = designs(deck, pages)
    for number, index in STOCK.items():
        layout = deck.slide_layouts[index]
        if members := [page for page in pages if link(page.slide)._target is layout.part and page.title is not None]:
            tree = layout._element.find("p:cSld/p:spTree", NS)
            heading(deck, tree, members)
            contents(deck, layout.part, tree, members, number)
    return count


def designs(deck, pages):
    numbers = frames(pages)
    total = numbers[-1] + 1 if numbers else 0
    if total < 3:
        return 0
    places = {}
    for number, page in zip(numbers, pages):
        for key in page.keys:
            places.setdefault(key, set()).add(number)
    shared = {key for key, where in places.items() if len(where) >= max(3, 0.4 * total)}
    if not shared:
        return 0
    wanted = []
    for page in pages:
        chosen = page.keys & shared
        while (bad := page.fits(chosen)) is not None:
            chosen = chosen - {bad}
        wanted.append((page.title is not None, frozenset(chosen)))
    # A design is worth a layout when it serves several slides.
    ranked = sorted(
        ((kind, count) for kind, count in Counter(wanted).items() if kind[1] and count > 1),
        key=lambda entry: -entry[1] * len(entry[0][1]),
    )[:LIMIT]
    ranked = [kind for kind, _ in ranked]
    members = {kind: [page for page, want in zip(pages, wanted) if want == kind] for kind in ranked}
    served = {}
    for page, (titled, chosen) in zip(pages, wanted):
        options = [k for k in ranked if k[0] == titled and k[1] <= chosen and page.fits(k[1]) is None]
        if options:
            kind = max(options, key=lambda k: len(k[1]))
            served.setdefault((ranked.index(kind), len(page.bodies)), []).append(page)
    for (number, texts), group in sorted(served.items(), key=lambda entry: entry[0]):
        kind = ranked[number]
        part = create(deck, kind, members[kind], number + 1, texts, group)
        for page in group:
            assign(page, kind[1], part)
    return len(ranked)


def create(deck, kind, members, number, texts=0, group=()):
    """A layout of the design with places for so many running texts, like those of the group."""
    titled, chosen = kind
    base = deck.slide_layouts[STOCK[texts] if titled else 6]
    package, master = deck.part.package, deck.slide_masters[0]
    root = deepcopy(base._element)
    for name in ("type", "preserve"):
        root.attrib.pop(name, None)
    root.set("userDrawn", "1")
    root.set("preserve", "1")
    sheet = root.find(q("p:cSld"))
    for ext in sheet.findall(q("p:extLst")):
        sheet.remove(ext)  # the identity of the layout that was copied
    sheet.set("name", f"資料のデザイン {number}{KINDS[texts]}")
    part = SlideLayoutPart(
        package.next_partname("/ppt/slideLayouts/slideLayout%d.xml"), CT.PML_SLIDE_LAYOUT, package, root
    )
    part.relate_to(master.part, RT.SLIDE_MASTER)
    entry_id = master.part.relate_to(part, RT.SLIDE_LAYOUT)
    listing = master._element.find(q("p:sldLayoutIdLst"))
    used = [int(n.get("id")) for n in listing]
    used += [int(n.get("id")) for n in deck.part._element.find(q("p:sldMasterIdLst")) if n.get("id")]
    entry = add(listing, "p:sldLayoutId", id=max(used) + 1)
    entry.set(R + "id", entry_id)

    page = members[0]
    tree = sheet.find(q("p:spTree"))
    if page.paper in chosen:
        old = sheet.find(q("p:bg"))
        if old is not None:
            sheet.remove(old)
        sheet.insert(0, carry(page.ground, page.slide.part, part))
    ident = max(int(n.get("id")) for n in tree.iter(q("p:cNvPr")))
    done, numbers = set(), {}
    # The pictures of the layout come before its placeholders, hence below them.
    spot = 2
    for item in page.items:
        if item.key not in chosen or item.key in done:
            continue
        done.add(item.key)
        node = carry(item.node, page.slide.part, part)
        for n in node.iter(q("p:cNvPr")):
            ident += 1
            numbers[n.get("id")] = str(ident)
            n.set("id", str(ident))
        outer = node.find("*/" + q("p:nvPr"))
        if outer is not None:
            outer.set("userDrawn", "1")
        tree.insert(spot, node)
        spot += 1
    relink(tree, numbers)
    holders = {n: n.find("p:nvSpPr/p:nvPr/p:ph", NS) for n in tree.iter(q("p:sp"))}
    fields = {n for n in holders if n.find(".//a:fld[@type='slidenum']", NS) is not None}
    if any(holders[n] is None for n in fields):
        # The design numbers its slides itself. A second footer would lie on top of it.
        for node, holder in holders.items():
            if holder is not None and holder.get("type") in ("dt", "ftr", "sldNum"):
                tree.remove(node)
    if titled:
        heading(deck, tree, members)
        contents(deck, part, tree, group, texts)
    return part


def carry(node, source, target):
    copy = deepcopy(node)
    for n in copy.iter():
        for name, value in n.attrib.items():
            if name.startswith(R) and value:
                rel = source.rels[value]
                goal = rel.target_ref if rel.is_external else rel.target_part
                n.set(name, target.relate_to(goal, rel.reltype, is_external=rel.is_external))
    return copy


def heading(deck, tree, members):
    """A new slide gets its title where the others have it, in the same type."""
    title = next((n for n in tree if n.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None), None)
    places = Counter()
    for page in members:
        off = page.title.find("p:spPr/a:xfrm/a:off", NS)
        run = page.title.find(".//" + q("a:rPr"))
        if off is not None and run is not None:
            align = page.title.find(".//" + q("a:pPr"))
            places[round(int(off.get("y")) / 20000), run.get("sz"), align.get("algn") if align is not None else "l"] += 1
    if title is None or not places:
        return
    (row, size, align), _ = places.most_common(1)[0]
    model = next(
        p.title for p in members
        if (off := p.title.find("p:spPr/a:xfrm/a:off", NS)) is not None
        and round(int(off.get("y")) / 20000) == row and p.title.find(".//" + q("a:rPr")).get("sz") == size
    )  # fmt: skip
    frame = model.find("p:spPr/a:xfrm", NS)
    x, y = (int(frame.find(q("a:off")).get(k)) for k in "xy")
    wide, high = (int(frame.find(q("a:ext")).get(k)) for k in ("cx", "cy"))
    if align == "l":
        wide = max(wide, deck.slide_width - 2 * x)
    elif align == "r":
        x, wide = deck.slide_width - x - wide, 2 * (x + wide) - deck.slide_width
    else:
        side = min(x, deck.slide_width - x - wide)
        x, wide = side // 2, deck.slide_width - side // 2 * 2
    if wide <= 0:
        return
    props = title.find(q("p:spPr"))
    props[:] = []
    box = add(props, "a:xfrm")
    add(box, "a:off", x=x, y=y)
    add(box, "a:ext", cx=wide, cy=high)
    body = title.find(q("p:txBody"))
    settings = body.find(q("a:bodyPr"))
    fresh = deepcopy(model.find("p:txBody/a:bodyPr", NS))
    fresh.set("wrap", "square")
    fresh[:] = []
    add(fresh, "a:normAutofit")
    body.replace(settings, fresh)
    styles = body.find(q("a:lstStyle"))
    styles[:] = []
    para = model.find(".//" + q("a:pPr"))
    level = add(styles, "a:lvl1pPr", marL=0, indent=0, algn=align)
    for name in ("a:lnSpc", "a:spcBef", "a:spcAft", "a:buNone"):
        if para is not None and (part := para.find(q(name))) is not None:
            level.append(deepcopy(part))
    run = model.find(".//" + q("a:rPr"))
    defaults = add(level, "a:defRPr", **{k: run.get(k) for k in ("sz", "b", "i", "kern") if run.get(k)})
    for part in run:
        if ET.QName(part).localname in ("ln", "noFill", "solidFill", "latin", "ea", "cs"):
            defaults.append(deepcopy(part))


def contents(deck, part, tree, members, count):
    """Places for the running texts, below the title and in the type that the slides use most."""
    holders = [n for n in tree if (ph := n.find("p:nvSpPr/p:nvPr/p:ph", NS)) is not None and ph.get("idx") in ("1", "2")]
    members = [page for page in members if len(page.bodies) == count == len(holders)]
    if not members or not count:
        return
    wide, high = deck.slide_width, deck.slide_height
    boxes = [[bounds(body) for body in page.bodies] for page in members]
    title = next((n for n in tree if n.find("p:nvSpPr/p:nvPr/p:ph[@type='title']", NS) is not None), None)
    head = bounds(title) if title is not None else None
    top = min(b[1] for row in boxes for b in row)
    if head and head[3] < top:
        top = min(top, round(head[3] + 0.03 * high))
    foot = [n for n in tree if n.tag in SHAPES and n.find(".//" + q("p:ph")) is None and bounds(n)]
    foot = [box[1] for n in foot if (box := bounds(n))[1] > 0.8 * high]
    bottom = max([b[3] for row in boxes for b in row] + [round(min(foot, default=0.95 * high) - 0.02 * high)])
    bottom = min(bottom, round(0.98 * high))  # some slides are too full
    slack = [((b[1] + b[3] - top - bottom) / 2, b[1] - top) for row in boxes for b in row]
    centred = sum(abs(a) for a, _ in slack) < 0.5 * sum(abs(b) for _, b in slack)
    left = Counter(round(row[0][0], -5) for row in boxes).most_common(1)[0][0]
    left = min(row[0][0] for row in boxes if abs(row[0][0] - left) <= 100000)
    if count == 1:
        spans = [(left, max(max(row[0][2] for row in boxes), wide - left))]
    else:
        gutter = Counter(round(row[1][0], -5) for row in boxes).most_common(1)[0][0]
        spans = [(left, max(left + 1, min(max(row[0][2] for row in boxes), round(gutter - 0.02 * wide)))),
                 (gutter, max(gutter + 1, max(row[1][2] for row in boxes)))]  # fmt: skip
    for node, (l, r), bodies in zip(holders, spans, zip(*(page.bodies for page in members))):
        props = node.find(q("p:spPr"))
        props[:] = []
        box = add(props, "a:xfrm")
        add(box, "a:off", x=l, y=top)
        add(box, "a:ext", cx=min(r, wide) - l, cy=bottom - top)
        body = node.find(q("p:txBody"))
        fresh = deepcopy(bodies[0].find("p:txBody/a:bodyPr", NS))
        fresh.set("wrap", "square")
        fresh.set("anchor", "ctr" if centred else "t")
        fresh[:] = []
        add(fresh, "a:normAutofit")
        body.replace(body.find(q("a:bodyPr")), fresh)
        levels(body.find(q("a:lstStyle")), part, [(page, body) for page in members for body in page.bodies])


def levels(styles, part, bodies):
    """The most common paragraph of each level becomes the type of that level."""
    styles[:] = []
    found = {}
    for page, body in bodies:
        for para in body.iter(q("a:p")):
            props, run = para.find(q("a:pPr")), para.find("a:r/a:rPr", NS)
            if props is None or run is None:
                continue
            mark = next((n for n in props if ET.QName(n).localname in ("buNone", "buChar", "buAutoNum", "buBlip")), None)
            listed = mark is not None and mark.tag != q("a:buNone")
            key = mark is not None and (mark.tag, mark.get("char"), mark.get("type")), run.get("sz"), props.get("algn")
            entry = found.setdefault(int(props.get("lvl", 0)), {}).setdefault(key, [0, page, props, run, []])
            entry[0] += 3 if listed else 1  # a list says more about a text than the lines around it
            gap = props.find("a:spcBef/a:spcPts", NS)
            if gap is not None and para.getprevious().tag == para.tag:
                entry[4].append(int(gap.get("val")))
    last = None
    for level in range(LEVELS):
        if level in found:
            _, page, props, run, gaps = max(found[level].values(), key=lambda entry: entry[0])
            gap = sorted(gaps)[len(gaps) // 2] if gaps else 0
            hang = int(props.get("indent", 0))
            last = {"marL": int(props.get("marL", 0)), "indent": hang, "algn": props.get("algn", "l")}, page, props, run
            step = max(-hang, round(1.2 * 127 * int(run.get("sz"))))
            size = int(run.get("sz"))
        elif last is None:
            continue
        else:
            attrs, page, props, run = last
            last = {**attrs, "marL": attrs["marL"] + step}, page, props, run
            size = max(1000, 100 * round(0.92 * size / 100))
        attrs, page, props, run = last
        style = add(styles, f"a:lvl{level + 1}pPr", **attrs)
        # Exact spacing would not follow when the text is shrunk or set larger.
        pitch = props.find("a:lnSpc/a:spcPts", NS)
        share = 100 * int(pitch.get("val")) / (1.2 * int(run.get("sz"))) if pitch is not None else 100
        add(add(style, "a:lnSpc"), "a:spcPct", val=round(1000 * min(150, max(90, share))))
        for name, value in (("a:spcBef", gap), ("a:spcAft", 0)):
            add(add(style, name), "a:spcPts", val=value)
        for node in props:
            if ET.QName(node).localname.startswith("bu"):
                node = carry(node, page.slide.part, part)
                node.attrib.pop("startAt", None)
                style.append(node)
        defaults = add(style, "a:defRPr", sz=size, b=0, i=0)
        for node in run:
            if ET.QName(node).localname in ("solidFill", "latin", "ea", "cs"):
                defaults.append(deepcopy(node))


def stretch(deck):
    """The stock layouts are made for 4:3."""
    wide, high = deck.slide_width / 9144000, deck.slide_height / 6858000
    for sheet in (deck.slide_masters[0], *deck.slide_layouts):
        for frame in sheet._element.iter(q("p:sp")):
            frame = frame.find("p:spPr/a:xfrm", NS)
            if frame is not None:
                for node, names in zip(frame, (("x", "y"), ("cx", "cy"))):
                    for name, factor in zip(names, (wide, high)):
                        node.set(name, str(round(int(node.get(name)) * factor)))


def link(slide):
    return next(rel for rel in slide.part.rels.values() if rel.reltype == RT.SLIDE_LAYOUT)


def assign_stock(deck, slide, texts):
    aim(link(slide), deck.slide_layouts[STOCK[texts]].part)


def assign(page, chosen, part):
    seen = set()
    for item in page.items:
        if item.key in chosen and item.key not in seen:
            seen.add(item.key)
            item.node.getparent().remove(item.node)
    relink(page.slide._element)
    if page.paper in chosen:
        page.ground.getparent().remove(page.ground)
    aim(link(page.slide), part)
