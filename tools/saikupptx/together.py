"""One path for effects that move an object at the same time.

saiku adds the movements of an object: its own path, that of a group
around it, the sway of an emphasis. PowerPoint plays only the last of two
paths, and a position table on top of a path loses the object (recorded in
16.118). So their sum becomes one path in small steps. Turns, sizes and
filters of the effects stay where they are, since those do add up.
"""

from bisect import bisect_right
from itertools import accumulate, pairwise

SLACK = 0.3 / 960  # of the slide


def moves(e):
    return bool(e.get("points") or e.get("frames"))


def travel(e, layer, page):
    """Where an entrance comes from, or where an exit goes, in shares of the slide."""
    name, enter, frame = e["effect"], e["kind"] == "enter", e.get("frame")
    if e["kind"] not in ("enter", "exit") or e.get("still"):
        return None
    if name in ("zoom", "faded-zoom"):
        # A member of a group comes out of the middle of the group.
        return frame and [v * ((0.45 if name == "faded-zoom" else 0) - 1) / page[k] for v, k in zip(frame["arm"], "wh")]
    if name in ("rise", "sink"):
        return [0, 0.16 if name == "rise" else -0.16]
    if name not in ("fly", "float"):
        return None
    dx, dy = (int(b in e["direction"]) - int(a in e["direction"]) for a, b in (("left", "right"), ("up", "down")))
    if name == "float":
        return [dx * (-0.06 if enter else 0.06), dy * (-0.1 if enter else 0.1)]
    away = []
    for way, at, size in ((dx, "x", "w"), (dy, "y", "h")):
        start, length = ((frame or layer)[k] / page[size] for k in (at, size))
        away.append((-start - length if (way > 0) == enter else 1 - start) if way else 0)
    return away


def rows_of(e):
    return (e.get("sway") or e.get("table") or {}).get("rows") or {}


def eased(kind, t):
    if kind == "in":
        return t**3
    if kind == "out":
        return 1 - (1 - t) ** 3
    return t * t * (3 - 2 * t) if kind == "smooth" else t


def between(rows, t):
    """Value of a list of (time, x, y) at a time."""
    i = min(max(1, bisect_right(rows, t, key=lambda row: row[0])), len(rows) - 1)
    (a, *start), (b, *end) = rows[i - 1], rows[i]
    u = min(1, max(0, (t - a) / (b - a))) if b > a else 1
    return [p + (q - p) * u for p, q in zip(start, end)]


class Part:
    """The way an effect moves its object, from the place where it starts."""

    def __init__(self, e, layer, page, index=None):
        self.e, self.index = e, index
        self.table = not moves(e)
        self.start, self.leg = e["at"], max(e["duration"], 0.001)
        self.end = self.start + self.leg * e["repeat"] * (2 if e["reverse"] else 1)
        self.ease = e["ease"]
        away = self.table and travel(e, layer, page)
        self.named = bool(away)
        if away:
            self.rows = [(0, *away), (1, 0, 0)] if e["kind"] == "enter" else [(0, 0, 0), (1, *away)]
        elif self.table:
            rows, self.ease = rows_of(e), (e.get("sway") or e["table"]).get("ease", "linear")
            times = sorted({t for k in "xy" for t, _ in rows.get(k, ())})
            axes = [([(t, v * layer[s] / page[s]) for t, v in rows.get(k, [(0, 0), (1, 0)])]) for k, s in ("xw", "yh")]
            self.rows = [(t, *(between(axis, t)[0] for axis in axes)) for t in times]
        elif e.get("frames"):
            last = e["frames"][-1]["t"]
            self.rows, self.ease = [(p["t"] / last, p["x"], p["y"]) for p in e["frames"]], "linear"
        else:
            ways = [0, *accumulate(((c - a) ** 2 + (d - b) ** 2) ** 0.5 for (a, b), (c, d) in pairwise(e["points"]))]
            self.rows = [(s / (ways[-1] or 1), x, y) for s, (x, y) in zip(ways, e["points"])]
        self.settle()

    def settle(self):
        e = self.e
        self.home = (0, 0) if self.table else self.rows[0][1:]
        stays = not (self.table or e["reverse"] or e.get("finish") == "reset")
        self.rest = self.at(self.end) if stays else [0, 0]

    def without(self, other):
        """Sampled frames contain the earlier effects of the same object that
        still run (see motion.mjs). Keep only what this effect adds."""
        begin = other.at(self.start)
        times = {u for u, *_ in self.rows} | {(t - self.start) / self.leg for t in other.knots() if self.start < t < self.end}
        rows = [(u, between(self.rows, u), other.at(self.start + u * self.leg)) for u in sorted(times)]
        self.rows = [(u, *(a - b + c for a, b, c in zip(way, extra, begin))) for u, way, extra in rows]
        self.settle()

    def at(self, time):
        if time <= self.start and not (self.table and self.e["kind"] == "enter"):
            return [0, 0]
        if time >= self.end:
            u = 0 if self.e["reverse"] else 1
        else:
            u = max(0, time - self.start) / self.leg
            back = self.e["reverse"] and int(u) % 2
            u = 1 - u % 1 if back else u % 1
        return [v - h for v, h in zip(between(self.rows, eased(self.ease, u)), self.home)]

    def knots(self):
        """Moments between which the movement is nearly even."""
        steps = max(16, len(self.rows) * 2)
        legs = round((self.end - self.start) / self.leg)
        return [self.start + self.leg * (k + i / steps) for k in range(legs) for i in range(steps + 1)]


def thin(rows):
    """Leave out what a straight line between the others already gives."""
    keep, stack = {0, len(rows) - 1}, [(0, len(rows) - 1)]
    while stack:
        i, j = stack.pop()
        gaps = [(max(abs(a - b) for a, b in zip(rows[k][1:], between([rows[i], rows[j]], rows[k][0]))), k) for k in range(i + 1, j)]
        if gaps and max(gaps)[0] > SLACK:
            k = max(gaps)[1]
            keep.add(k)
            stack += [(i, k), (k, j)]
    return [rows[k] for k in sorted(keep)]


def step(e):
    return e["group"] if e.get("group") is not None else e.get("stage") or 0


def without_way(e):
    """The rest of an effect whose movement is part of a common path."""
    e = dict(e, points=None, still=True)
    if e.get("frames"):
        turns = any(p["angle"] or p["scale"] != 1 for p in e["frames"])
        e["frames"] = [dict(p, x=0, y=0) for p in e["frames"]] if turns else None
    for key in ("sway", "table"):
        if e.get(key):
            rows = {k: v for k, v in e[key]["rows"].items() if k not in "xy"}
            e[key] = dict(e[key], rows=rows) if rows or key == "table" else None
    idle = e["kind"] == "action" and not e.get("frames") and not e.get("sway") and e.get("emphasis", "none") == "none"
    return dict(e, idle=True) if idle else e


def alike(e, other):
    """Paths in one step that come from the same object: this one, or the same group around it."""
    return moves(e) and moves(other) and step(e) == step(other) and (e.get("carried") or 0) == (other.get("carried") or 0)


class Lane:
    """The effects of one shape."""

    def __init__(self, page, layer, events, running):
        self.page, self.layer, self.events = page, layer, events
        first = next(iter(events.values()))
        self.place = [first["born"]["x"], first["born"]["y"]] if first["kind"] == "mark" else [0, 0]
        # The place is that of the cue. A piece of the mark may show up later.
        cue = first["at"] if first["kind"] == "mark" else 0
        self.birth = (step(first), cue + first["lead"]) if first["kind"] == "mark" else (0, 0)
        self.parts = {}
        for index, e in events.items():
            if e["kind"] in ("mark", "recolor", "veil", "rest", "tones"):
                continue
            if moves(e) or "x" in rows_of(e) or "y" in rows_of(e) or travel(e, layer, page):
                self.parts.setdefault(step(e), []).append(Part(e, layer, page, index))
        self.running = [Part(e, layer, page) for e in running]
        # An object that has moved before it appears (see unseen in kin.mjs).
        for enter in (e for e in events.values() if e.get("hold")):
            self.place, self.birth = [enter["hold"]["x"], enter["hold"]["y"]], (step(enter), enter["at"])
            for part in self.parts.get(self.birth[0], ()):
                self.place = [p - v for p, v in zip(self.place, part.at(enter["at"]) if part.e["kind"] == "action" else (0, 0))]
        every = [*self.running, *(p for ps in self.parts.values() for p in ps)]
        for i, part in enumerate(every):
            for other in every[:i]:
                if part.e.get("frames") and other.end > part.start and alike(part.e, other.e):
                    part.without(other)
        for part in self.running:
            now = part.at(cue)
            self.place = [p - v for p, v in zip(self.place, now)]
        if self.running:
            self.parts.setdefault(self.birth[0], []).extend(self.running)

    def result(self):
        """The new events for each old one."""
        out = {index: [e] for index, e in self.events.items()}
        travels = any(not part.table for parts in self.parts.values() for part in parts)
        for group in sorted(self.parts):
            for parts in self.meetings(self.parts[group]):
                early = group == self.birth[0] and parts[0].start < self.birth[1]
                alone = len(parts) == 1 and not early
                if any(p.e.get("loop") for p in parts) or (alone and (parts[0].named or (parts[0].table and not travels))):
                    pass  # An endless effect has no common path with others.
                elif alone and not parts[0].table:
                    self.shift(out, parts[0])
                else:
                    self.join(out, parts, group)
                for part in parts:
                    self.place = [p + v for p, v in zip(self.place, part.rest)]
        return out

    @staticmethod
    def meetings(parts):
        """Parts that overlap in time."""
        found, end = [], None
        for part in sorted(parts, key=lambda p: p.start):
            if end is None or part.start > end - 0.002:
                found.append([])
                end = part.end
            found[-1].append(part)
            end = max(end, part.end)
        return found

    def shift(self, out, part):
        x, y = (p - h for p, h in zip(self.place, part.home))
        if max(abs(x), abs(y)) < 1e-6:
            return
        e = part.e
        out[part.index] = [
            dict(
                e,
                points=e.get("points") and [(a + x, b + y) for a, b in e["points"]],
                frames=e.get("frames") and [dict(p, x=p["x"] + x, y=p["y"] + y) for p in e["frames"]],
            )
        ]

    def join(self, out, parts, group):
        start, end = min(p.start for p in parts), max(p.end for p in parts)
        if group == self.birth[0]:
            # No effect may come before the entrance, or the mark would show at once.
            start = max(start, self.birth[1])
            end = max(end, start + 0.001)
        times = sorted({round(t, 3) for p in parts for t in p.knots() if start < t < end} | {start, end})
        rows = [(t, *(sum(v) for v in zip(self.place, *(p.at(t) for p in parts)))) for t in times]
        last = max((p.index for p in parts if p.index is not None), default=min(self.events))
        for part in parts:
            if part.index is not None:
                out[part.index] = [without_way(part.e)]
        out[last] += [
            dict(
                parts[0].e,
                layer=self.events[last]["layer"], kind="action", effect="none", emphasis="none", at=start,
                duration=end - start, repeat=1, reverse=False, loop=None, ease="linear", finish=None, points=None,
                original=None, companion=True, marks=None, sway=None, table=None, filter=None, quiet=False, veil=None, tones=None,
                frames=[{"t": t - start, "x": x, "y": y, "angle": 0, "scale": 1, "opacity": 1} for t, x, y in thin(rows)],
            )
        ]  # fmt: skip


def together(page, layers, events, running):
    """`running` holds, for the layer of a mark, the effects that move its
    object already when the mark appears."""
    lanes = {}
    for index, e in enumerate(events):
        if e["kind"] != "turn3d":  # A 3D model turns in place.
            lanes.setdefault(e["layer"], {})[index] = e
    out = [[e] for e in events]
    for layer, lane in lanes.items():
        if any(e.get("trigger") for e in lane.values()):
            continue
        for index, result in Lane(page, layers[layer], lane, running.get(layer, ())).result().items():
            out[index] = result
    return [e for result in out for e in result]
