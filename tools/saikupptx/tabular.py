"""Rows, cells, rules and fills of a TeX table → a PowerPoint table.

The export hook names the cells, so nothing is guessed from the picture. A
table with anything that a PowerPoint cell cannot hold stays separate objects.
"""

import re
from dataclasses import dataclass, field, replace
from statistics import median

from lxml import etree as ET

from .common import add, q
from .flow import RISE, Block
from .trace import Drawing

PLAIN = {"mathrm", "mathbf", "mathit", "mathbb", "mathcal", "bm", "text", "quad"}
NUMERIC = re.compile(r"[-+−±≈<>~()\d.,%\s/:]*\d[-+−±≈<>~()\d.,%\s/:*†‡]*")
STYLE = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # "No Style, No Grid"


def simple(body):
    """A formula that ordinary runs with raised and lowered letters can show."""
    return set(re.findall(r"\\([A-Za-z]+)", body)) <= PLAIN


@dataclass
class Rule:
    width: float
    color: tuple
    double: bool = False


@dataclass
class Table:
    index: int
    tag: tuple
    xs: list
    ys: list
    # (row, column) → Block, (rows, columns), (colour, alpha)
    blocks: dict = field(default_factory=dict)
    spans: dict = field(default_factory=dict)
    fills: dict = field(default_factory=dict)
    # (boundary, column) and (row, boundary) → Rule
    across: dict = field(default_factory=dict)
    down: dict = field(default_factory=dict)
    aligns: dict = field(default_factory=dict)

    @property
    def text(self):
        return " ".join(b.text for b in self.blocks.values())


def paint(op):
    if op.stroke and op.fill is None:
        return op.stroke.color, op.stroke.alpha
    if isinstance(op.fill, tuple) and not op.stroke:
        return op.fill
    return None


def edges(cells, lows, highs, count):
    """Shared borders of neighbouring columns, or None when they do not meet."""
    result = []
    for i in range(count + 1):
        near = lows.get(i, []) + highs.get(i, [])
        if not near or max(near) - min(near) > 1.5:
            return None
        result.append(median(near))
    return result if all(b - a > 1 for a, b in zip(result, result[1:])) else None


def uncovered(cell):
    """Beamer hides what comes later by painting it 2000 points away. Its row has a place already."""
    l, t, r, b = cell.rect
    away = 2000 * round(l / 2000)
    return replace(cell, rect=(l - away, t + away, r - away, b + away)) if away else cell


def read(cells, drawings, blocks):
    """cells: Cell marks of one table; the others: everything painted in it."""
    if len({c.owner for c in cells}) != 1 or any(c.nested for c in cells):
        return None
    cells = [uncovered(c) for c in cells]
    # \\cline and \\cmidrule are rows of rules without any height.
    used = {b.tag[2][1] for b in blocks}
    high = {}
    for c in cells:
        high[c.key[1]] = max(high.get(c.key[1], 0), c.rect[3] - c.rect[1])
    place = {r: n for n, r in enumerate(r for r in sorted(high) if r in used or high[r] > 1.5)}
    cells = [c for c in cells if c.key[1] in place]
    if not cells:
        return None
    grid = {(place[c.key[1]], c.key[2]): c for c in cells}
    rows = max(r for r, _ in grid) + 1
    columns = max(c.key[2] + c.key[3] for c in cells)
    if rows < 2 or columns < 2 or len(grid) != len(cells):
        return None
    lows, highs = {}, {}
    for (_, c), cell in grid.items():
        lows.setdefault(c, []).append(cell.rect[0])
        highs.setdefault(c + cell.key[3], []).append(cell.rect[2])
    xs = edges(cells, lows, highs, columns)
    if xs is None:
        return None
    tops = [min(cell.rect[1] for (r, _), cell in grid.items() if r == n) for n in range(rows)]
    ends = [max(cell.rect[3] for (r, _), cell in grid.items() if r == n) for n in range(rows)]
    table = Table(0, (cells[0].owner, cells[0].figure), xs, [])

    # Rules between the rows give the exact borders.
    level = [[] for _ in range(rows + 1)]
    others = []
    for op in drawings:
        look = paint(op)
        if look is None or op.label:
            return None
        l, t, r, b = op.box
        if b - t < 4 and r - l > 2 * (b - t):
            y = (t + b) / 2
            for n in range(rows + 1):
                low = ends[n - 1] - 0.6 if n else tops[0] - 15
                high = tops[n] + 0.6 if n < rows else ends[-1] + 15
                if low <= y <= high:
                    level[n].append((y, b - t, l, r, look))
                    break
            else:
                return None
        else:
            others.append((op, look))
    for n, rules in enumerate(level):
        heights = sorted({round(rule[0], 1) for rule in rules})
        if heights and heights[-1] - heights[0] > 5:
            return None
        table.ys.append(
            (heights[0] + heights[-1]) / 2 if heights
            else tops[0] if not n else ends[-1] if n == rows else (ends[n - 1] + tops[n]) / 2
        )  # fmt: skip
        for y, width, l, r, look in rules:
            hit = [c for c in range(columns) if min(r, xs[c + 1]) - max(l, xs[c]) > 0.5 * (xs[c + 1] - xs[c])]
            if not hit:
                return None
            for c in hit:
                old = table.across.get((n, c))
                if old and heights[-1] - heights[0] > 0.3:
                    table.across[n, c] = Rule(heights[-1] - heights[0] + width, look, True)
                else:
                    table.across[n, c] = Rule(width, look)
    ys = table.ys
    if any(b - a < 1 for a, b in zip(ys, ys[1:])):
        return None
    for op, look in others:
        l, t, r, b = op.box
        if r - l < 4 and b - t > 2 * (r - l):
            x = (l + r) / 2
            c = min(range(columns + 1), key=lambda n: abs(xs[n] - x))
            hit = [n for n in range(rows) if min(b, ys[n + 1]) - max(t, ys[n]) > 0.5 * (ys[n + 1] - ys[n])]
            if abs(xs[c] - x) > 1.5 or not hit:
                return None
            for n in hit:
                table.down[n, c] = Rule(r - l, look)
            continue
        area = op.path.area if hasattr(op.path, "area") else 0
        if abs(abs(area) - (r - l) * (b - t)) > 0.02 * (r - l) * (b - t):
            return None
        hit = 0
        for n in range(rows):
            for c in range(columns):
                w, h = xs[c + 1] - xs[c], ys[n + 1] - ys[n]
                over = max(0, min(r, xs[c + 1]) - max(l, xs[c])) * max(0, min(b, ys[n + 1]) - max(t, ys[n]))
                if over > 0.7 * w * h:
                    table.fills[n, c] = look
                    hit += 1
        if not hit:
            return None

    for block in blocks:
        r, c = place[block.tag[2][1]], block.tag[2][2]
        if (r, c) in table.blocks or block.angle or block.vertical:
            return None
        table.blocks[r, c] = block
    covered = set()
    for (r, c), cell in sorted(grid.items()):
        across = cell.key[3]
        down = 1
        if block := table.blocks.get((r, c)):
            l, t, right, b = block.bounds
            if l < xs[c] - 1.5 or right > xs[c + across] + 1.5:
                return None
            while r + down < rows and b - 0.2 * block.lines[0].size > ys[r + down] and all(
                (r + down, k) not in table.blocks and (r + down, k) not in table.across for k in range(c, c + across)
            ):  # fmt: skip
                down += 1
            middle = (t + b) / 2
            if not ys[r] - 1 < middle < ys[r + down] + 1:
                return None
        if (across, down) != (1, 1):
            area = {(r + i, c + k) for i in range(down) for k in range(across)}
            if area & covered:
                return None
            covered |= area
            table.spans[r, c] = down, across
    table.index = max(
        [b.index for b in blocks] + [op.order for op in drawings if hasattr(op, "order")], default=0
    )
    align(table, columns)
    return table


def align(table, columns):
    """Left, right or centred: what stays constant down a column."""
    for c in range(columns):
        found = {}
        for (r, k), block in table.blocks.items():
            if k == c and (r, c) not in table.spans and not block.wrap and len(block.lines) == 1:
                l, _, right, _ = block.bounds
                found[r] = l - table.xs[c], table.xs[c + 1] - right
        kind = None
        if found:
            lefts, rights = zip(*found.values())
            spread = max(lefts) - min(lefts), max(rights) - min(rights)
            numbers = sum(bool(NUMERIC.fullmatch(table.blocks[r, c].text)) for r in found)
            if max(spread) < 0.4:
                kind = "r" if 2 * numbers > len(found) else "l"
            elif spread[0] < 0.4:
                kind = "l"
            elif spread[1] < 0.4:
                kind = "r"
            elif all(abs(a - b - lefts[0] + rights[0]) < 0.8 for a, b in found.values()):
                kind = "ctr"
        for (r, k), block in table.blocks.items():
            if k != c:
                continue
            _, across = table.spans.get((r, c), (1, 1))
            l, _, right, _ = block.bounds
            gaps = l - table.xs[c], table.xs[c + across] - right
            own = kind if across == 1 else None
            if own is None:
                own = "ctr" if abs(gaps[0] - gaps[1]) < 0.8 else "l" if gaps[0] < gaps[1] else "r"
            if own == "ctr" and max(gaps) < 0.6:
                # No room for rounding: hold the side that touches the border.
                own = "l" if gaps[0] < gaps[1] else "r"
            table.aligns[r, c] = own


def write(table, writer, ident, name):
    """The p:graphicFrame of a table."""
    emu, factor = writer.emu, writer.factor
    xs, ys = table.xs, table.ys
    rows, columns = len(ys) - 1, len(xs) - 1
    left, top = [emu(x) + writer.origin[0] for x in xs], [emu(y) + writer.origin[1] for y in ys]
    frame = ET.Element(q("graphicFrame"))
    nv = add(frame, "nvGraphicFramePr")
    add(nv, "cNvPr", id=ident, name=name)
    add(add(nv, "cNvGraphicFramePr"), "a:graphicFrameLocks", noGrp=1)
    add(nv, "nvPr")
    xf = add(frame, "xfrm")
    add(xf, "a:off", x=left[0], y=top[0])
    add(xf, "a:ext", cx=left[-1] - left[0], cy=top[-1] - top[0])
    data = add(add(frame, "a:graphic"), "a:graphicData", uri="http://schemas.openxmlformats.org/drawingml/2006/table")
    tbl = add(data, "a:tbl")
    add(add(tbl, "a:tblPr", firstRow=1), "a:tableStyleId").text = STYLE
    sizes = add(tbl, "a:tblGrid")
    for a, b in zip(left, left[1:]):
        add(sizes, "a:gridCol", w=b - a)
    lines = [line for block in table.blocks.values() for line in block.lines]
    common = median(line.size for line in lines) if lines else 10
    owner = {}
    for (r, c), (down, across) in table.spans.items():
        for i in range(down):
            for k in range(across):
                owner[r + i, c + k] = r, c
    for r in range(rows):
        height = top[r + 1] - top[r]
        row = add(tbl, "a:tr", h=height)
        for c in range(columns):
            cell = add(row, "a:tc")
            base = owner.get((r, c), (r, c))
            down, across = table.spans.get((r, c), (1, 1))
            if base == (r, c):
                if down > 1:
                    cell.set("rowSpan", str(down))
                if across > 1:
                    cell.set("gridSpan", str(across))
            else:
                if base[1] != c:
                    cell.set("hMerge", "1")
                if base[0] != r:
                    cell.set("vMerge", "1")
            body = add(cell, "a:txBody")
            add(body, "a:bodyPr")
            add(body, "a:lstStyle")
            block = table.blocks.get((r, c)) if base == (r, c) else None
            margin = dict(marL=0, marR=0, marT=0, marB=0)
            if block is None:
                para = add(body, "a:p")
                small = min(round(common * factor), height // 12700)
                add(add(add(para, "a:pPr"), "a:lnSpc"), "a:spcPts", val=100 * max(1, small))
                add(para, "a:endParaRPr", lang="en-US", sz=writer.points(common, 100))
            else:
                fill(writer, body, block, table, (r, c), (down, across), margin)
            props = add(cell, "a:tcPr", anchor="t", **margin)
            sides = (
                ("lnL", table.down.get((r, c))), ("lnR", table.down.get((r, c + across))),
                ("lnT", table.across.get((r, c))), ("lnB", table.across.get((r + down, c))),
            )  # fmt: skip
            for side, rule in sides:
                line = add(props, "a:" + side, w=max(1, emu(rule.width)) if rule else 0)
                if rule:
                    line.set("cap", "flat")
                    line.set("cmpd", "dbl" if rule.double else "sng")
                    colour(line, rule.color)
                else:
                    add(line, "a:noFill")
            if (r, c) in table.fills:
                colour(props, table.fills[r, c])
            else:
                add(props, "a:noFill")
    return frame


def colour(owner, look):
    node = add(add(owner, "a:solidFill"), "a:srgbClr", val=look[0])
    if look[1] < 0.9995:
        add(node, "a:alpha", val=round(look[1] * 100000))


def fill(writer, body, block, table, where, span, margin):
    """Text of one cell. Margins put its first baseline where TeX has it."""
    factor = writer.factor
    (r, c), (down, across) = where, span
    x0, x1 = table.xs[c], table.xs[c + across]
    height = (table.ys[r + down] - table.ys[r]) * factor
    offset = (block.lines[0].v - table.ys[r]) * factor
    first = block.paragraphs[0]
    if len(block.lines) == 1:
        # A single line needs only its own room above and below the baseline.
        first.pitch = max(1, int(min(first.pitch, offset / RISE, (height - offset) / (1 - RISE))))
    else:
        while (
            sum(len(p.lines) * p.pitch + p.gap for p in block.paragraphs) + max(0, offset - RISE * first.pitch) > height
            and max(p.pitch for p in block.paragraphs) > 0.8 * first.leading * factor
        ):
            for para in block.paragraphs:
                para.pitch -= 1
    margin["marT"] = max(0, round((offset - RISE * first.pitch) * 12700))
    if block.wrap or len(block.lines) > 1:
        margin["marL"] = max(0, writer.emu(block.left - x0))
        margin["marR"] = max(0, writer.emu(x1 - block.left - block.width)) if block.wrap else 0
    else:
        l, _, right, _ = block.bounds
        gaps = max(0, l - x0), max(0, x1 - right)
        kind = table.aligns[r, c]
        first.align = kind
        if kind == "l":
            margin["marL"] = writer.emu(gaps[0])
        elif kind == "r":
            margin["marR"] = writer.emu(gaps[1])
        else:
            # Text that touches one border still needs some room for rounding.
            spare = max(0, 0.6 - 2 * min(gaps))
            margin["marL"] = writer.emu(max(0, gaps[0] - gaps[1] - spare))
            margin["marR"] = writer.emu(max(0, gaps[1] - gaps[0] - spare))
    for para in block.paragraphs:
        writer.paragraph(body, block, para)


def group(cells, drawings, blocks):
    """Yield (table or None, its drawings, its blocks) for each marked table."""
    for number in dict.fromkeys(c.key[0] for c in cells):
        own = [c for c in cells if c.key[0] == number]
        paths = [op for op in drawings if op.table == number]
        words = [b for b in blocks if b.tag[2] is not None and b.tag[2][0] == number]
        solid = all(isinstance(op, Drawing) for op in paths)
        try:
            table = read(own, paths, words) if solid and words else None
        except (ValueError, IndexError, KeyError, ZeroDivisionError):
            table = None
        yield table, paths, words


__all__ = ["Block", "Table", "group", "simple", "write"]
