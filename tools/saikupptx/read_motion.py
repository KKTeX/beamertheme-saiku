"""Read simultaneous PresentationML motion, rotation and size tracks."""

import math
import re
from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate, pairwise

from .common import NS, num, q


def number(value, default=0):
    try:
        n = float(value)
        if math.isfinite(n):
            return n
    except (ValueError, TypeError):
        pass
    return default


def points(path):
    # Office path coordinates are fractions of slide width and height.
    # Cubics are sampled in order. Keep all vertices of native polylines.
    if "(" in path or ")" in path:
        raise ValueError("unsupported motion formula")
    tokens = re.findall(r"[a-zA-Z]|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?", path)
    i, op, result, relative = 0, None, [], False

    def pair():
        nonlocal i
        x, y = float(tokens[i]), float(tokens[i + 1])
        i += 2
        if relative and result:
            x, y = x + result[-1][0], y + result[-1][1]
        if not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError("invalid coordinate")
        return x, y

    while i < len(tokens):
        if tokens[i].isalpha():
            op = tokens[i].upper()
            relative = tokens[i].islower()
            i += 1
        if op == "E":
            break
        if op == "Z":
            result.append(result[0])
            op = None
        elif op in ("M", "L"):
            result.append(pair())
        elif op == "C":
            a, b, c, d = result[-1], pair(), pair(), pair()
            for j in range(1, 33):
                t, z = j / 32, 1 - j / 32
                result.append(
                    tuple(
                        z**3 * u + 3 * z * z * t * v + 3 * z * t * t * w + t**3 * x
                        for u, v, w, x in zip(a, b, c, d)
                    )
                )
        else:
            raise ValueError("unsupported motion segment")
        if len(result) > 4096:
            raise ValueError("motion path too long")
    if len(result) < 2:
        raise ValueError("empty path")
    return result


def delay(tn):
    cond = tn.find("p:stCondLst/p:cond", NS)
    return cond.get("delay", "0") if cond is not None else "0"


def percent(value, default=0):
    if value is None:
        return default
    return number(value[:-1]) / 100 if value.endswith("%") else number(value) / 100000


def speed(clock):
    return max(0.00001, percent(clock.get("spd"), 1))


def ramps(clock):
    a, d = (max(0, percent(clock.get(key))) for key in ("accel", "decel"))
    return min(1, a), max(0, min(1 - a, d))


def easing(clock, parent):
    a, d = ramps(clock)
    if not (a or d):
        a, d = ramps(parent)
    if a == d == 0:
        return "ease=linear"
    if a == d == 0.292:
        return "ease=smooth"
    # Full acceleration or deceleration is quadratic, whereas saiku's
    # in/out are cubic. A Bézier with linear time represents it exactly.
    if a == 1:
        return "bezier={0.33333333,0,0.66666667,0.33333333}"
    if d == 1:
        return "bezier={0.33333333,0.66666667,0.66666667,1}"
    return "ease=" + ("smooth" if a and d else "in" if a else "out")


def progress(t, a, d):
    # SMIL timing manipulation, normalized so the distance integrates to 1.
    if t <= 0 or t >= 1:
        return min(1, max(0, t))
    rate = 1 / (1 - (a + d) / 2)
    if t < a:
        return rate * t * t / (2 * a)
    if t > 1 - d:
        return 1 - rate * (1 - t) ** 2 / (2 * d)
    return rate * (t - a / 2)


def unwarp(t, a, d):
    """Time at which a parent reaches a particular child boundary."""
    z = 1 - (a + d) / 2
    if t * z < a / 2:
        return math.sqrt(2 * a * t * z)
    if (1 - t) * z < d / 2:
        return 1 - math.sqrt(2 * d * (1 - t) * z)
    return t * z + a / 2


def coordinates(el, default):
    if el is None:
        return default
    return tuple(percent(el.get(key), val) for key, val in zip(("x", "y"), default))


def path_values(el):
    if el.get("path"):
        return points(el.get("path"))
    start = coordinates(el.find(q("from")), (0, 0))
    if el.find(q("to")) is not None:
        return [start, coordinates(el.find(q("to")), start)]
    if el.find(q("by")) is not None:
        return [start, tuple(x + y for x, y in zip(start, coordinates(el.find(q("by")), (0, 0))))]
    raise ValueError("Missing motion coordinates")


@dataclass
class Segment:
    start: float
    span: float
    rate: tuple
    values: list
    distances: list
    reverse: bool
    adds: bool = False

    @property
    def end(self):
        return self.start + self.span * (2 if self.reverse else 1)

    def at(self, ms):
        t = (ms - self.start) / self.span
        if self.reverse and t > 1:
            t = 2 - t
        u = progress(t, *self.rate)
        i = 0
        if len(self.values) > 2:
            dist = u * self.distances[-1]
            i = min(len(self.values) - 2, bisect_right(self.distances, dist) - 1)
            u = (dist - self.distances[i]) / (self.distances[i + 1] - self.distances[i] or 1)
        return tuple(a + (b - a) * u for a, b in zip(self.values[i], self.values[i + 1]))


def motion_options(tn, behaviors, ms, ratio, origin, warnings, spid):
    """Prefer a simple move/route and emphasis. For unequal clocks, retain
    the union of breakpoints, sampling curved intervals in display units."""
    tracks = {"xy": [], "angle": [], "size": []}
    children = [b for b in behaviors if b.tag in (q("animMotion"), q("animRot"), q("animScale"))]
    if not children:
        return [], origin
    primary = children[0].find("p:cBhvr/p:cTn", NS)
    ease = easing(primary, tn)
    parent_rate = ramps(tn)
    for b in children:
        clock = b.find("p:cBhvr/p:cTn", NS)
        start = number(delay(clock)) / speed(tn)
        span = number(clock.get("dur"), ms) / speed(clock) / speed(tn)
        if span <= 0:
            continue
        reverse = clock.get("autoRev") in ("1", "true") and (len(children) > 1 or b.tag == q("animScale"))
        if b.tag == q("animMotion"):
            key = "xy"
            try:
                values = [((x - origin[0]) * 960, (y - origin[1]) * 960 * ratio) for x, y in path_values(b)]
                if not all(abs(x) <= 9999 and abs(y) <= 9999 for x, y in values):
                    raise ValueError("out of range")
            except (ValueError, IndexError, OverflowError):
                warnings.append(f"図形 {spid} の経路を省略")
                continue
        elif b.tag == q("animRot"):
            key = "angle"
            a = number(b.get("from")) / 60000
            last = number(b.get("to"), a * 60000 + number(b.get("by"))) / 60000
            values = [(a,), (last,)]
        else:
            key = "size"
            by = coordinates(b.find(q("by")), (1, 1))
            to = b.find(q("to"))
            a = coordinates(b.find(q("from")), (0, 0) if to is not None else (1, 1))
            last = coordinates(to, tuple(x * y for x, y in zip(a, by)))
            values = [a, last]
        distances = list(accumulate((math.dist(a, b) for a, b in pairwise(values)), initial=0))
        adds = b.tag != q("animMotion") and b.find(q("by")) is not None or b.get("by") is not None and b.get("from") is None
        tracks[key].append(Segment(start, span, ramps(clock), values, distances, reverse, adds))

    xy, angle, size = tracks.values()
    segments = [s for track in tracks.values() for s in track]
    if not segments:
        return [], origin
    for track in tracks.values():
        track.sort(key=lambda s: s.start)
        if any(b.start + 0.01 < a.end for a, b in pairwise(track)):
            warnings.append(f"図形 {spid} の同じ属性の重複区間は後の指定を優先")
    # A turn or a size "by" goes on from where the one before it ended.
    for key, unit in (("angle", 0), ("size", 1)):
        for a, b in pairwise(tracks[key]):
            if b.adds and not a.reverse and b.start + 0.01 >= a.end:
                b.values = [tuple(x * y if unit else x + y for x, y in zip(a.values[-1], v)) for v in b.values]
    end = origin
    if xy:
        x, y = xy[-1].at(ms)
        end = origin[0] + x / 960, origin[1] + y / (960 * ratio)
    vertical = size and all(x == 1 for s in size for x, y in s.values)
    if size and not vertical and any(x != y for s in size for x, y in s.values):
        warnings.append(f"図形 {spid} の縦横比の変化は横倍率で近似")
    simple = (
        all(len(v) <= 1 for v in tracks.values())
        and not (angle and size)
        and all(abs(s.end - ms) < 0.01 and not s.start for s in segments)
        and all(s.rate == segments[0].rate for s in segments)
        and (
            not any(parent_rate)
            or (not any(segments[0].rate) and parent_rate in ((0.292, 0.292), (1, 0), (0, 1)))
        )
        and (not xy or max(map(abs, xy[0].values[0])) < 0.0001)
        and (not angle or angle[0].values[0] == (0,))
        and (not size or size[0].values[0] == (1, 1))
        and (not xy or not xy[0].reverse)
        and (not angle or not angle[0].reverse)
        and (vertical or segments[0].rate in ((0, 0), (0.292, 0.292), (1, 0), (0, 1)))
    )
    if simple:
        ops = []
        if xy:
            coords = xy[0].values[1:]
            if len(coords) == 1:
                ops.append("move={" + ",".join(map(num, coords[0])) + "}")
            else:
                ops.append("route={" + ",".join(num(x) + "/" + num(y) for x, y in coords) + "}")
        if angle:
            ops += ["emphasis=spin", "angle=" + num(min(36000, max(-36000, angle[0].values[-1][0])))]
        if size:
            s = size[0]
            value = s.values[-1][1 if vertical else 0]
            if s.reverse and abs(value - 1.14) < 0.00001:
                ops.append("emphasis=pulse")
            else:
                ops += [
                    "emphasis=" + ("grow-shrink" if s.reverse else "vertical-grow" if vertical else "grow"),
                    "scale=" + num(min(100, max(0.01, value))),
                ]
        return ops + [ease], end

    if vertical and any(x != y for s in size for x, y in s.values):
        warnings.append(f"図形 {spid} の複合動作の縦倍率を両軸に適用")
    ms = max(1, min(ms, 3600000))
    samples = {0, ms}
    for s in segments:
        samples.update([s.start, s.end])
        if s.reverse:
            samples.add(s.start + s.span)
        if len(s.values) > 2 and s.distances[-1] and s.rate == (0, 0):
            for d in s.distances:
                samples.add(s.start + s.span * d / s.distances[-1])
                if s.reverse:
                    samples.add(s.end - s.span * d / s.distances[-1])
        if any(s.rate):
            for i in range(1, 49):
                samples.add(s.start + s.span * i / 48)
                if s.reverse:
                    samples.add(s.end - s.span * i / 48)
        if len(samples) > 4096:
            warnings.append(f"図形 {spid} の複合軌道を等間隔に標本化")
            samples = {ms * i / 1024 for i in range(1025)}
            break

    if any(parent_rate):
        samples = {ms * unwarp(t / ms, *parent_rate) for t in samples if 0 <= t <= ms}
        samples.update(ms * i / 48 for i in range(1, 48))
    starts = {k: [s.start for s in track] for k, track in tracks.items()}

    def value(key, at, default):
        i = bisect_right(starts[key], at) - 1
        return tracks[key][i].at(at) if i >= 0 else default

    frames = []
    # Deduplicate times at TeX's output precision, but evaluate the unrounded
    # instant. A uniform retime must not change a sampled pose.
    instants = {round(t, 5): t for t in samples if 0 <= t <= ms}
    for time in sorted(instants.values()):
        at = ms * progress(time / ms, *parent_rate)
        x, y = value("xy", at, (0, 0))
        r = value("angle", at, (0,))[0]
        z = value("size", at, (1, 1))[1 if vertical else 0]
        row = [time / 1000, x, y, min(36000, max(-36000, r)), min(100, max(0.001, z)), 1]
        frames.append("/".join(map(num, row)))
    return ["keyframes={" + ",".join(frames) + "}", "ease=linear"], end
