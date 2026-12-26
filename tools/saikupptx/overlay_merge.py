"""Lay the pages of one frame over each other: what they share is kept once.

The result is a list of things, each with the steps that show it. A list that
grows stays one text box, whose paragraphs have steps of their own.
"""

from collections import Counter, defaultdict
from copy import copy, deepcopy
from dataclasses import dataclass, field, replace
from functools import cached_property
from heapq import heapify, heappop, heappush

import numpy as np

from . import ruler
from .common import NS, q
from .flow import RISE, Paragraph
from .masters import bounds, meet
from .overlay_page import EMU, Para, Part, Unsure, choice, doubles


@dataclass(eq=False)
class Thing:
    """An object of the merged slide."""

    node: object
    part: Part  # where it comes from
    steps: frozenset
    parts: list  # what it stands for on the pages
    # Per paragraph the steps that show it, and its colour on each of them
    paras: list = None
    tones: list = None
    ink: dict = field(default_factory=dict)  # step → what it shows, to check the result
    figure: int | None = None
    motion: dict = field(default_factory=dict)
    members: list = None
    name: str = ""
    home: tuple = (0, 0)  # where it stands on the slide, as a movement from the common frame
    ident: int = 0
    rank: int = 0

    @cached_property
    def frame(self):
        """Its place in the common frame of reference."""
        if self.members:
            return tuple(f(side) for f, side in zip((min, min, max, max), zip(*(m.frame for m in self.members))))
        l, t, r, b = bounds(self.node)
        dx, dy = self.part.shift
        return l - dx, t - dy, r - dx, b - dy

    def box(self, home):
        """Its place on the slide if it stands there."""
        l, t, r, b = self.frame
        return l + home[0], t + home[1], r + home[0], b + home[1]


class Merger:
    def __init__(self, reader, pages, composers):
        self.reader = reader
        self.pages = pages  # the parts of each step
        self.composers = composers
        self.all = frozenset(range(len(pages)))
        self.things = []
        self.figures = 0

    def build(self):
        self.links()
        self.flatten()
        self.split()
        for step, parts in enumerate(self.pages):
            for order, part in enumerate(parts):
                part.order = order
        self.texts([(p, p.paras) for parts in self.pages for p in parts if p.kind == "text"])
        self.tables([p for parts in self.pages for p in parts if p.kind == "table"])
        self.whole([p for parts in self.pages for p in parts if p.kind in ("opaque", "group")])
        for thing in self.things:
            for part in thing.parts:
                if any(part.motion):
                    thing.motion[part.step] = part.motion
        self.check()
        self.sort()
        self.regroup()
        self.settle()
        return self.things

    def settle(self):
        """What comes after the others have moved stands where it will be seen, unless it would
        lie on them until then. In that case it moves with them when it appears."""
        first = {thing: thing.motion.get(min(thing.steps), (0, 0)) for thing in self.things}
        for thing, home in first.items():
            if any(home):
                others = [o.frame for o in self.things if o is not thing and not any(first[o])]
                crowd = lambda place: sum(meet(thing.box(place), box) for box in others)
                thing.home = home if crowd(home) <= crowd((0, 0)) else (0, 0)
            for member in thing.members or ():
                member.home = thing.home

    # ---- the same object on several pages ----
    def links(self):
        """A button that leads to a page of its own frame leads nowhere on the merged slide."""
        found = defaultdict(set)
        parts = [leaf for page in self.pages for part in page for leaf in [part, *part.leaves]]
        for part in parts:
            if any(part.links):
                found[self.reader.key(part)].add(part.links)
        for part in parts:
            choices = found.get(self.reader.key(part), ())
            if any(len({c[n] for c in choices} - {None}) > 1 for n in range(len(part.links))):
                part.linked = part.links

    def flatten(self):
        """Take apart the drawings of which some piece comes or goes."""
        while True:
            where = defaultdict(list)
            for parts in self.pages:
                for part in parts:
                    for child in part.children or [part]:
                        for key in self.pieces(child):
                            where[key].append(part)
            joined = Union()
            for parts in where.values():
                for part in parts[1:]:
                    joined.link(parts[0], part)
            open_groups = {
                part
                for cluster in joined.clusters()
                if len({self.reader.key(p) for p in cluster}) > 1
                for part in cluster
            }
            if not any(part.children for part in open_groups):
                return
            numbers = {}
            for step, parts in enumerate(self.pages):
                result = []
                for part in parts:
                    if part not in open_groups:
                        result.append(part)
                        continue
                    root = joined.root(part)
                    if root not in numbers:
                        self.figures += part.figure is None
                        numbers[root] = part.figure or self.figures
                    number = numbers[root]
                    for child in part.children or [part]:
                        child.figure = number
                        result.append(child)
                self.pages[step] = result

    def pieces(self, part):
        """Keys by which an object is recognised although parts of it are missing."""
        if part.kind == "text":
            for para in part.paras:
                if para.glyphs:
                    yield self.marks(para, part)[0]
            if part.look:
                yield part.look, *(self.reader.snap(a - b) for a, b in zip(part.spot, part.shift))
        elif part.kind == "group":
            for child in part.children:
                yield from self.pieces(child)
        else:
            yield self.reader.key(part)

    def whole(self, parts):
        found = defaultdict(list)
        turn = Counter()
        for part in parts:
            key = self.reader.key(part)
            turn[part.step, key] += 1
            found[key, turn[part.step, key]].append(part)
        for (key, _), same in found.items():
            self.add(same, key)

    def add(self, same, key):
        best = max(same, key=lambda p: (sum(map(bool, p.links)), -raised(p), -p.step))
        steps = frozenset(p.step for p in same)
        self.things.append(
            Thing(deepcopy(best.node), best, steps, same, ink={s: Counter({key: 1}) for s in steps}, figure=best.figure)
        )

    # ---- text ----
    def split(self):
        """Two sentences of which only the second is replaced were not one paragraph."""
        found = defaultdict(list)
        texts = [part for parts in self.pages for part in parts if part.kind == "text"]
        for part in texts:
            for para in part.paras:
                lines = defaultdict(set)
                for (n, *_), mark in zip(para.glyphs, self.marks(para, part)):
                    lines[n].add(mark)
                rows = [frozenset(ink) for _, ink in sorted(lines.items())]
                words = [tuple(g[2] for g in para.glyphs if g[0] == n) for n in sorted(lines)]
                for n, ink in enumerate(rows):
                    found[ink].append((part, para, n, rows, words))
        cuts = defaultdict(set)
        for places in found.values():
            for part, para, n, rows, words in places:
                if n + 1 < len(rows) and words[n][-1][0] in ".!?:。！？：…":
                    for other, _, m, lines, texts in places:
                        if other.step != part.step and m + 1 < len(lines) and texts[m + 1] != words[n + 1]:
                            cuts[part, para].add(n + 1)
        for (part, para), places in cuts.items():
            self.divide(part, para, sorted(places))

    def divide(self, part, para, places):
        source, composer = para.source, self.composers[part.step]
        if len(source.lines) != len({g[0] for g in para.glyphs}):
            return
        node, index = deepcopy(part.node), part.paras.index(para)
        fresh = []
        for a, b in zip([0, *places], [*places, len(source.lines)]):
            piece = replace(source, lines=source.lines[a:b], breaks={n - a for n in source.breaks if a <= n < b - 1})
            fresh.append(replace(piece, gap=0) if a else piece)
        for body, writer in zip(doubles(node), self.writers(composer)):
            old = body.findall("p:txBody/a:p", NS)
            numbers = counted(old)
            for piece in fresh:
                writer.paragraph(body.find(q("p:txBody")), para.block, piece)
            new = body.findall("p:txBody/a:p", NS)[len(old) :]
            for p in reversed(new):
                old[index].addnext(p)
            pitch = old[index].find("a:pPr/a:lnSpc/a:spcPts", NS).get("val")
            for p in new:
                p.find("a:pPr/a:lnSpc/a:spcPts", NS).set("val", pitch)
            old[index].getparent().remove(old[index])
            renumber(body.findall("p:txBody/a:p", NS), [*numbers[: index + 1], *[None] * (len(new) - 1), *numbers[index + 1 :]])
        paras = [Para(p, k.block, k.source, k.glyphs, k.tone) for p, k in zip(choice(node).findall("p:txBody/a:p", NS)[: index], part.paras)]
        nodes = choice(node).findall("p:txBody/a:p", NS)
        for p, piece, a in zip(nodes[index:], fresh, [0, *places]):
            glyphs = [(n - a, *rest) for n, *rest in para.glyphs if a <= n < a + len(piece.lines)]
            paras.append(Para(p, para.block, piece, glyphs, para.tone))
        after = part.paras[index + 1 :]
        paras += [Para(p, k.block, k.source, k.glyphs, k.tone) for p, k in zip(nodes[index + len(fresh) :], after)]
        part.node, part.paras = node, paras

    def texts(self, boxes):
        """boxes: (part, those of its paragraphs that have no place yet)"""
        joined = Union()
        seen = {}
        for box in boxes:
            joined.add(box)
        for box in boxes:
            part = box[0]
            for para in box[1]:
                bare = self.reader.ink(para, part.shift, False) if para.tone else ()
                for mark in [*self.marks(para, part), *bare]:
                    other = seen.setdefault((part.look, mark), box)
                    if other[0].step != part.step:
                        joined.link(other, box)
        for cluster in joined.clusters():
            cluster.sort(key=lambda box: (box[0].step, box[0].order))
            keys = {self.reader.key(part) for part, _ in cluster}
            entire = all(len(paras) == len(part.paras) for part, paras in cluster)
            if entire and len(keys) == 1 and len({p.step for p, _ in cluster}) == len(cluster):
                self.add([part for part, _ in cluster], keys.pop())
                continue
            try:
                things, rest = self.combine(cluster)
            except Unsure:
                if not entire:
                    raise
                # Each state of the box as an object of its own
                self.whole([part for part, _ in cluster])
                continue
            self.things += things
            if rest:
                self.texts(rest)

    def marks(self, para, part):
        """Ink in the order of the letters."""
        single = Para(para.node, para.block, para.source, [], None)
        result = []
        for glyph in para.glyphs:
            single.glyphs = [glyph]
            result.append(next(iter(self.reader.ink(single, part.shift))))
        return result

    def combine(self, cluster):
        """One box for all steps, and the paragraphs that do not fit into it."""
        own = lambda box: [m for p in box[1] for m in self.marks(p, box[0])]
        base = max(cluster, key=lambda box: (len(own(box)), box[0].step))
        part, paras = base
        marks = [self.marks(p, part) for p in paras]
        place = {m: n for n, row in enumerate(marks) for m in row}
        bare = {self.reader.ink(p, part.shift, False): n for n, p in enumerate(paras) if p.tone}
        shown = [defaultdict(set) for _ in paras]  # paragraph of the base → step → letters
        tones = [{} for _ in paras]
        users = defaultdict(list)  # (paragraph of the base, step) → what it stands for
        rest = []
        for box in cluster:
            other, left = box[0], []
            for para in box[1]:
                ink = self.reader.ink(para, other.shift)
                if not ink:
                    continue
                if ink <= place.keys():
                    for m in ink:
                        shown[place[m]][other.step].add(m)
                    for n in {place[m] for m in ink}:
                        users[n, other.step].append((other, para))
                elif para.tone and (n := bare.get(self.reader.ink(para, other.shift, False))) is not None:
                    shown[n][other.step] |= set(marks[n])
                    tones[n][other.step] = para.tone
                    users[n, other.step].append((other, para))
                else:
                    left.append(para)
            if left:
                rest.append((other, left))
        entries, extra = [], []
        for n, (para, row) in enumerate(zip(paras, marks)):
            if not row:
                entries.append((para, None, None, {}, {}))
                continue
            sight = [frozenset(s for s, ink in shown[n].items() if m in ink) for m in row]
            cuts = [0, *(i for i in range(1, len(row)) if sight[i] != sight[i - 1]), len(row)]
            if len(cuts) - 1 > len(self.pages) + 1:
                # A paragraph full of holes is easier to edit as a whole.
                full = set(row)
                for step, ink in shown[n].items():
                    if ink != full:
                        rest += [(other, [p]) for other, p in users[n, step]]
                steps = frozenset(s for s, ink in shown[n].items() if ink == full)
                sight, cuts = [steps] * len(row), [0, len(row)]
            for a, b in zip(cuts, cuts[1:]):
                hues = {s: tones[n].get(s, para.tone) for s in sight[a]} if tones[n] else {}
                ink = {s: Counter((m[0], hues.get(s, m[1]), *m[2:]) for m in row[a:b]) for s in sight[a]}
                piece = None if len(cuts) == 2 else self.cut(para, a, b)
                inside = piece is None or piece[1]
                (entries if inside else extra).append((para, piece and piece[0], sight[a], ink, hues))
        rest = tidy(rest)
        stands = [other for other, _ in cluster]
        if part.look and (len({other.step for other in stands}) < len(self.all) or extra or rest):
            # The box itself would have to come and go beside its words.
            raise Unsure("filled box")
        self.steady(cluster)
        node = self.rewrite(part, entries) if entries else part.node
        steps = frozenset().union(*(e[2] for e in entries if e[2] is not None))
        thing = Thing(node, part, steps, stands, figure=part.figure)
        thing.paras = [steps if e[2] is None else e[2] for e in entries]
        thing.tones = [hues for *_, hues in entries]
        for step in thing.steps:
            thing.ink[step] = sum((ink[step] for *_, ink, _ in entries if step in ink), Counter())
        things = [thing] if steps else []
        for para, piece, steps, ink, _ in extra:
            node = self.detached(part, para, piece)
            things.append(Thing(node, part, steps, [o for o in stands if o.step in steps], ink=ink, figure=part.figure))
        return things, rest

    def steady(self, cluster):
        """Boxes put together on one page must have moved together."""
        motions = defaultdict(set)
        for part, _ in cluster:
            motions[part.step].add(part.motion)
        if any(len(m) > 1 for m in motions.values()):
            raise Unsure("torn box")

    @staticmethod
    def cut(para, a, b):
        """(the lines of a piece of the paragraph, whether they can stay in the box)"""
        source = para.source
        chosen = defaultdict(list)
        for line, index, *_ in para.glyphs[a:b]:
            chosen[line].append(index)
        lines = []
        whole = True
        for n, found in sorted(chosen.items()):
            line = source.lines[n]
            low, last = min(found), max(found)
            if low > 0 and all(g.char.isspace() for g in line.glyphs[:low]):
                low = 0  # the room in a frame
            first = max(0, low)
            glyphs = line.glyphs[first : last + 1]
            if not glyphs or (first == 0 and line.bullet and low == 0):
                raise Unsure("a bullet by itself")
            start = low == -1 or (first == 0 and not line.bullet)
            whole = whole and start and last + 1 >= len(line.glyphs)
            if not lines:
                inside = start
            lines.append(replace(line, glyphs=glyphs, bullet=line.bullet if low == -1 else [], pieces=None))
        if any(line.vertical or line.angle for line in lines):
            raise Unsure("cut in turned text")
        if source.align not in ("l", "just") and not whole:
            inside = False
        numbers = sorted(chosen)
        breaks = {n - numbers[0] for n in source.breaks if n in chosen and n + 1 in chosen}
        return (replace(source, lines=lines, breaks=breaks, tighten={}), numbers[0]), inside

    def rewrite(self, part, entries):
        """The box with some paragraphs taken out or cut. The others stay in place."""
        node = deepcopy(part.node)
        if len(entries) == 1 and entries[0][1]:
            return self.detached(part, *entries[0][:2])
        kept = [para for para, piece, *_ in entries if piece is None]
        if len(kept) == len(part.paras) == len(entries):
            return node
        body = choice(node)
        settings = body.find("p:txBody/a:bodyPr", NS)
        frame = body.find("p:spPr/a:xfrm", NS)
        if part.look or frame is None or frame.get("rot") or settings.get("vert", "horz") != "horz" or settings.get("anchor", "t") != "t":
            raise Unsure("place of a paragraph")
        composer = self.composers[part.step]
        bases = baselines(part)
        for sp, writer in zip(doubles(node), self.writers(composer)):
            text = sp.find(q("p:txBody"))
            old = text.findall(q("a:p"))
            numbers = counted(old)
            for p in old:
                text.remove(p)
            rows = []
            for para, piece, *_ in entries:
                index = part.paras.index(para)
                base, (pitch, _, count) = bases[index]
                if piece is None:
                    text.append(old[index])
                else:
                    source, first = piece
                    writer.paragraph(text, para.block, source)
                    base, count = base + first * pitch, len(source.lines)
                rows.append((base, pitch, count))
            top = rows[0][0] - RISE * rows[0][1]
            end = top
            for p, (base, pitch, count) in zip(text.findall(q("a:p")), rows):
                gap = round(base - RISE * pitch - end)
                if gap < 0:
                    raise Unsure("paragraphs overlap")
                p.find("a:pPr/a:spcBef/a:spcPts", NS).set("val", str(100 * gap))
                p.find("a:pPr/a:lnSpc/a:spcPts", NS).set("val", str(100 * pitch))
                end += gap + count * pitch
            renumber(text.findall(q("a:p")), [numbers[part.paras.index(para)] for para, *_ in entries])
            sp.find("p:nvSpPr/p:cNvPr", NS).set("name", title(text))
            place = sp.find("p:spPr/a:xfrm", NS)
            place.find(q("a:off")).set("y", str(round(top * EMU)))
            place.find(q("a:ext")).set("cy", str(round((end - top) * EMU)))
        if body is not node:
            # The drawings of the formulas belong to the paragraphs that hold them.
            numbers = [n for n, p in enumerate(part.paras) if p.source for k in p.source.lines for g in k.glyphs for _ in g.math]
            stay = {part.paras.index(para) for para, *_ in entries}
            fallback = node.find(q("mc:Fallback"))
            for picture, n in zip(list(fallback[1:]), numbers):
                if n not in stay:
                    fallback.remove(picture)
        return node

    @staticmethod
    def writers(composer):
        """For the shape and its double. Formulas were given their format when they were written first."""

        def formula(number):
            item = composer.formula_of[number]
            return deepcopy(item["math"]), ruler.width(item["math"], composer.appearance(item)[0])

        native, plain = copy(composer.writer), copy(composer.writer)
        native.formula, plain.formula, plain.fixed = formula, None, True
        return native, plain

    def detached(self, part, para, piece):
        """Words in the middle of a line get a box of their own."""
        composer = self.composers[part.step]
        source, first = piece
        fresh = Paragraph(source.lines, "l", source.leading)
        block = composer.flow.measure([fresh]).settle(composer.factor)
        old, composer.writer = composer.writer, self.writers(composer)[0]
        try:
            node = composer.element(block, 1, "")
        finally:
            composer.writer = old
        base, (pitch, *_) = baselines(part)[part.paras.index(para)]
        for sp in doubles(node):
            off = sp.find("p:spPr/a:xfrm/a:off", NS)
            off.set("y", str(round((base + first * pitch - RISE * block.paragraphs[0].pitch) * EMU)))
        return node

    # ---- tables ----
    def tables(self, parts):
        joined = Union()
        seen = {}
        rows = {}
        for part in parts:
            joined.add(part)
            rows[part] = {r.index: self.reader.row(r, part) for r in part.rows if not r.blank}
            side = self.reader.snap(part.spot[0] - part.shift[0]), part.look
            for key in rows[part].values():
                joined.link(seen.setdefault((side, key), part), part)
        for cluster in joined.clusters():
            keys = {self.reader.key(part) for part in cluster}
            spans = any(p.body.find(f".//{q('a:tc')}[@rowSpan]") is not None for p in cluster)
            motions = defaultdict(set)
            for part in cluster:
                motions[part.step].add(part.motion)
            if len(keys) == 1 or spans or any(len(m) > 1 for m in motions.values()):
                self.whole(cluster)
                continue
            steps = defaultdict(set)
            for part in cluster:
                for key in rows[part].values():
                    steps[key].add(part.step)
            done = set()
            for part in sorted(cluster, key=lambda p: (-len(rows[p]), -p.step)):
                block = []
                for index in range(len(part.rows) + 1):
                    key = rows[part].get(index)
                    fresh = key is not None and key not in done
                    if block and not (fresh and steps[key] == steps[block[-1][1]]):
                        self.segment(part, block, frozenset(steps[block[0][1]]), cluster)
                        block = []
                    if fresh:
                        done.add(key)
                        block.append((index, key))

    def segment(self, part, block, steps, cluster):
        """The rows of a table that appear together. PowerPoint cannot animate a row."""
        node = deepcopy(part.node)
        table = node.find(".//" + q("a:tbl"))
        stay = {index for index, _ in block}
        high = 0
        for index, tr in enumerate(table.findall(q("a:tr"))):
            if index in stay:
                high += int(tr.get("h"))
            else:
                table.remove(tr)
        if 0 not in stay:
            table.find(q("a:tblPr")).attrib.pop("firstRow", None)
        frame = node.find(q("p:xfrm"))
        frame.find(q("a:off")).set("y", str(part.rows[block[0][0]].top))
        frame.find(q("a:ext")).set("cy", str(high))
        ink = {s: Counter(key for _, key in block) for s in steps}
        self.things.append(Thing(node, part, steps, [p for p in cluster if p.step in steps], ink=ink, figure=part.figure))

    # ---- the result ----
    def check(self):
        """Every page is exactly what the things of its step show."""
        for step, parts in enumerate(self.pages):
            want = Counter()
            for part in parts:
                if part.kind == "text":
                    for para in part.paras:
                        want.update(self.reader.ink(para, part.shift))
                elif part.kind == "table":
                    want.update(self.reader.row(r, part) for r in part.rows if not r.blank)
                else:
                    want[self.reader.key(part)] += 1
            have = Counter()
            for thing in self.things:
                for key, count in thing.ink.get(step, {}).items():
                    # A box or table that is the same on every page was entered as a whole.
                    whole = thing.part.kind in ("text", "table") and key[0] == thing.part.kind
                    have.update(dict.fromkeys(key[3] if whole else [key], count))
            if want.keys() != have.keys() or any(have[k] > want[k] for k in have):
                raise Unsure("a step differs")

    def sort(self):
        """Keep the order of whatever overlaps on some page."""
        owner = defaultdict(list)
        for thing in self.things:
            for part in thing.parts:
                owner[part].append(thing)
        after, line = defaultdict(set), []
        for parts in self.pages:
            spot = 0
            places = {thing: n for n, thing in enumerate(line)}
            fresh = []
            boxes = np.array([part.box for part in parts], dtype=float)
            for n, part in enumerate(parts):
                for thing in owner[part]:
                    if thing in places:
                        spot = max(spot, places[thing] + 1)
                    elif thing not in fresh:
                        fresh.append(thing)
                        thing.rank = spot
                for i in touching(boxes[:n], part.box):
                    for low in owner[parts[i]]:
                        after[low].update(high for high in owner[part] if high is not low)
            for thing in reversed(fresh):
                line.insert(thing.rank, thing)
        for n, thing in enumerate(line):
            thing.rank = n
        waiting = Counter(high for low in line for high in after[low])
        free = [thing.rank for thing in line if not waiting[thing]]
        heapify(free)
        self.things = []
        while free:
            self.things.append(thing := line[heappop(free)])
            for high in after[thing]:
                waiting[high] -= 1
                if not waiting[high]:
                    heappush(free, high.rank)
        if len(self.things) < len(line):
            raise Unsure("order of the objects")

    def regroup(self):
        """What belongs to one drawing, or lies on each other, appears as one object."""
        self.clump()
        homes, result = {}, []
        for thing in self.things:
            if thing.figure is None or not groupable(thing):
                result.append(thing)
                continue
            key = thing.figure, thing.steps, tuple(sorted(thing.motion.items()))
            home = homes.get(key)
            if home is not None:
                between = result[result.index(home) + 1 :]
                if len(touching([other.frame for other in between], thing.frame)):
                    home = None
            if home is None:
                homes[key] = home = Thing(None, thing.part, thing.steps, [], motion=thing.motion, members=[])
                result.append(home)
            home.members.append(thing)
            vars(home).pop("frame", None)
        self.things = [t.members[0] if t.members and len(t.members) == 1 else t for t in result]
        for number, thing in enumerate((t for t in self.things if t.members), 1):
            kind = "図" if thing.members[0].figure > 0 else "まとまり"
            thing.name = f"{kind} {number}"

    def clump(self):
        """A frame that appears with its title and its words is one object."""
        new = [t for t in self.things if t.steps != self.all and t.figure is None and groupable(t)]
        joined = Union()
        for i, a in enumerate(new):
            for b in new[:i]:
                if a.steps == b.steps and a.motion == b.motion and meet(a.frame, b.frame):
                    joined.link(a, b)
        for number, cluster in enumerate(joined.clusters(), 1):
            if any(t.part.kind == "opaque" for t in cluster):
                for thing in cluster:
                    thing.figure = -number


def touching(boxes, box, slack=6350):
    """Which of the boxes the box touches. A line has no height, but a pen has a width."""
    l, t, r, b = np.asarray(boxes, dtype=float).reshape(-1, 4).T
    return np.flatnonzero((l < box[2] + slack) & (r > box[0] - slack) & (t < box[3] + slack) & (b > box[1] - slack))


def raised(part):
    """Letters set as superscripts because of a neighbour in another box."""
    return sum(bool(g.shift) for p in part.paras if p.source for k in p.source.lines for g in k.glyphs)


def groupable(thing):
    """PowerPoint groups neither tables nor placeholders, and a paragraph in a group cannot be animated."""
    if thing.node.tag == q("graphicFrame") or thing.node.find(".//" + q("graphicFrame")) is not None:
        return False
    if thing.node.find(".//" + q("p:ph")) is not None:
        return False
    return thing.paras is None or (len(set(thing.paras)) == 1 and not any(len(set(t.values())) > 1 for t in thing.tones))


def counted(paragraphs):
    """The numbers that PowerPoint gives to the items of a list."""
    state, result = {}, []
    for p in paragraphs:
        props, auto = p.find(q("a:pPr")), p.find("a:pPr/a:buAutoNum", NS)
        level = 0 if props is None else int(props.get("lvl", 0))
        state = {k: v for k, v in state.items() if k <= level}
        kind = auto is not None and (auto.get("type"), int(auto.get("startAt", 1)))
        last, count = state.get(level, (None, 0))
        state[level] = kind, count + 1 if kind == last else 1
        result.append(kind[1] + state[level][1] - 1 if kind else None)
    return result


def renumber(paragraphs, numbers):
    """An item keeps its number although others are gone from the box."""
    started = {}  # level → where the numbering of the last item began
    for n, (p, number) in enumerate(zip(paragraphs, numbers)):
        auto = p.find("a:pPr/a:buAutoNum", NS)
        if auto is None:
            continue
        level = auto.getparent().get("lvl")
        for start in (started.get(level, "1"), str(number)):
            if counted(paragraphs[: n + 1])[n] != number:
                auto.set("startAt", start)
        started[level] = auto.get("startAt", "1")


def title(text):
    """The name of a text box, as the composer gives it."""
    return " ".join("".join(t.text or "" for t in p.iter(q("a:t"))) for p in text.findall(q("a:p"))).strip()[:32]


def tidy(boxes):
    """One entry per box."""
    found = {}
    for part, paras in boxes:
        old = found.setdefault(part, [])
        old += [p for p in paras if p not in old]
    return [(part, sorted(paras, key=part.paras.index)) for part, paras in found.items()]


def baselines(part):
    """The first baseline of each paragraph on the slide, with (pitch, gap, number of lines), in points."""
    body = part.body
    y = int(body.find("p:spPr/a:xfrm/a:off", NS).get("y")) / EMU
    result = []
    for para in part.paras:
        pitch, gap = (para.node.find(f"a:pPr/a:{name}/a:spcPts", NS) for name in ("lnSpc", "spcBef"))
        if pitch is None or gap is None or para.source is None:
            raise Unsure("spacing")
        pitch, gap, count = int(pitch.get("val")) // 100, int(gap.get("val")) // 100, len(para.source.lines)
        result.append((y + gap + RISE * pitch, (pitch, gap, count)))
        y += gap + count * pitch
    return result


class Union:
    def __init__(self):
        self.parent = {}
        self.items = {}

    @staticmethod
    def name(item):
        return id(item)

    def add(self, item):
        self.items.setdefault(id(item), item)
        self.parent.setdefault(id(item), id(item))

    def find(self, key):
        while self.parent[key] != key:
            self.parent[key] = key = self.parent[self.parent[key]]
        return key

    def link(self, a, b):
        self.add(a)
        self.add(b)
        self.parent[self.find(id(b))] = self.find(id(a))

    def root(self, item):
        return self.find(id(item))

    def clusters(self):
        found = {}
        for key, item in self.items.items():
            found.setdefault(self.find(key), []).append(item)
        return list(found.values())
