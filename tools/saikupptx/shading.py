"""Read a rendered shading back as a flat colour or a native Office gradient."""

import math
from dataclasses import dataclass

import numpy as np

from .common import add

# The gradient pane of PowerPoint shows at most ten stops.
STOPS = 10


@dataclass
class Gradient:
    """Stops of (position, rgb, alpha), measured the way PowerPoint does.

    A linear ramp spans the projection of the bounding box on its direction.
    A radial one reaches 1 at the corners of the box.
    """

    kind: str
    angle: float
    stops: list

    def position(self, box, x, y):
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        w, h = max(1e-9, box[2] - box[0]), max(1e-9, box[3] - box[1])
        if self.kind == "radial":
            return np.hypot(x - cx, y - cy) / (math.hypot(w, h) / 2)
        c, s = math.cos(math.radians(self.angle)), math.sin(math.radians(self.angle))
        return ((x - cx) * c + (y - cy) * s) / (abs(w * c) + abs(h * s)) + 0.5

    def render(self, box, shape):
        x, y = centers(box, shape)
        t = self.position(box, x, y)
        at = [p for p, _, _ in self.stops]
        table = np.array([[*bytes.fromhex(rgb), alpha * 255] for _, rgb, alpha in self.stops])
        return np.stack([np.rint(np.interp(t, at, table[:, i])) for i in range(4)], -1).astype("uint8")

    def faded(self, factor):
        return Gradient(self.kind, self.angle, [(p, rgb, a * factor) for p, rgb, a in self.stops])

    def turned(self, box, upright, turn):
        """The same colours for a shape that Office turns together with its fill.

        The first box is around the shape on the page, the other one around it before it is turned.
        """
        (cx, cy, w, h), (mx, my, u, v) = (((l + r) / 2, (t + b) / 2, r - l, b - t) for l, t, r, b in (box, upright))
        if self.kind == "radial":
            angle, shift, scale = self.angle, 0, math.hypot(w, h) / math.hypot(u, v)
        else:
            angle, a = self.angle - turn, math.radians(self.angle)
            reach = abs(u * math.cos(math.radians(angle))) + abs(v * math.sin(math.radians(angle)))
            shift = ((cx - mx) * math.cos(a) + (cy - my) * math.sin(a)) / reach
            scale = (abs(w * math.cos(a)) + abs(h * math.sin(a))) / reach
        if self.kind == "radial":
            at = np.array([p * scale for p, _, _ in self.stops])
        else:
            at = np.array([(p - 0.5) * scale + shift + 0.5 for p, _, _ in self.stops])
        table = np.array([[*bytes.fromhex(rgb), alpha] for _, rgb, alpha in self.stops], float)
        inner = [float(p) for p in at if 0 < p < 1]
        result = []
        for p in [0.0, *inner, 1.0]:
            *rgb, alpha = (float(np.interp(p, at, column)) for column in table.T)
            result.append((p, "".join(f"{round(c):02X}" for c in rgb), round(alpha, 4)))
        return Gradient(self.kind, angle, result)

    def write(self, owner):
        node = add(owner, "a:gradFill", flip="none", rotWithShape=1)
        listing = add(node, "a:gsLst")
        for at, rgb, alpha in self.stops:
            color = add(add(listing, "a:gs", pos=round(at * 100000)), "a:srgbClr", val=rgb)
            if alpha < 0.9995:
                add(color, "a:alpha", val=round(alpha * 100000))
        if self.kind == "radial":
            add(add(node, "a:path", path="circle"), "a:fillToRect", l=50000, t=50000, r=50000, b=50000)
            add(node, "a:tileRect")
        else:
            add(node, "a:lin", ang=round(self.angle * 60000) % 21600000, scaled=0)
        return node


def centers(box, shape):
    rows, cols = shape
    x = box[0] + (np.arange(cols) + 0.5) * (box[2] - box[0]) / cols
    y = box[1] + (np.arange(rows) + 0.5) * (box[3] - box[1]) / rows
    return np.meshgrid(x, y)


def profile(t, values, bins=192):
    """Mean colour along the ramp and what is left over beside it."""
    index = np.clip((t * bins).astype(int), 0, bins - 1).ravel()
    flat = values.reshape(-1, values.shape[-1])
    count = np.bincount(index, minlength=bins)
    used = count > 0
    # Interpolating between bin centers avoids an artificial staircase.
    where = np.bincount(index, t.ravel(), bins)[used] / count[used]
    mean = np.stack([np.bincount(index, flat[:, i], bins)[used] / count[used] for i in range(flat.shape[1])], -1)
    guess = np.stack([np.interp(t.ravel(), where, mean[:, i]) for i in range(flat.shape[1])], -1)
    return where, mean, np.abs(guess - flat).max(1)


def light(values, back=False):
    """Between sRGB and linear light. Alpha is linear already."""
    v = values[..., :3] / 255
    curve = np.where(v <= 0.0031308, 12.92 * v, 1.055 * np.maximum(v, 0) ** (1 / 2.4) - 0.055) if back else (
        np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)
    )  # fmt: skip
    return np.concatenate([255 * curve, values[..., 3:]], -1)


def thin(where, mean, tolerance):
    """Douglas-Peucker over the colour curve.

    PDF blends the numbers of two colours and PowerPoint blends their light, which is
    brighter halfway. Stops in between keep both close to the original.
    """
    bright = light(mean)
    keep = {0, len(where) - 1}
    stack = [(0, len(where) - 1)]
    while stack:
        a, b = stack.pop()
        if b - a < 2:
            continue
        s = (where[a + 1 : b] - where[a]) / (where[b] - where[a])
        inner, s = mean[a + 1 : b], s[:, None]
        blend = np.abs(mean[a] + s * (mean[b] - mean[a]) - inner).max(1)
        shown = np.abs(light(bright[a] + s * (bright[b] - bright[a]), True) - inner).max(1)
        error = np.maximum(blend, shown / 3.5)
        k = int(error.argmax())
        if error[k] > tolerance:
            keep.add(a + 1 + k)
            stack += [(a, a + 1 + k), (a + 1 + k, b)]
    return sorted(keep)


def stops(where, mean):
    tolerance = 2.2
    while len(index := thin(where, mean, tolerance)) > STOPS:
        tolerance *= 1.25
    if tolerance > 14:
        return None
    result = []
    for i in index:
        alpha = float(np.clip(mean[i, 3] / 255, 0, 1))
        color = mean[i, :3]
        if alpha < 0.004:
            # Transparent pixels have no colour of their own.
            solid = np.flatnonzero(mean[:, 3] > 8)
            if len(solid):
                color = mean[solid[np.abs(solid - i).argmin()], :3]
        rgb = "".join(f"{int(np.clip(round(v), 0, 255)):02X}" for v in color)
        result.append((float(np.clip(where[i], 0, 1)), rgb, 1.0 if alpha > 0.997 else round(alpha, 4)))
    # Bin centers stop just short of both ends.
    result[0] = (0.0, *result[0][1:])
    result[-1] = (1.0, *result[-1][1:])
    return result


def fit(rgba, box):
    """(rgb, alpha), a Gradient, or None if only a bitmap can show it."""
    step = max(1, math.ceil(max(rgba.shape[:2]) / 160))
    raw = rgba[step // 2 :: step, step // 2 :: step].astype("float64")
    if min(raw.shape[:2]) < 2:
        raw = rgba.astype("float64")
    opaque = raw[:, :, 3] > 8
    if not opaque.any():
        return None
    spread = np.ptp(raw[opaque], axis=0).max() if opaque.all() else 255
    if spread <= 2.5:
        color = raw[opaque].mean(0)
        return "".join(f"{round(v):02X}" for v in color[:3]), round(float(color[3]) / 255, 4)
    # Colours fade together with alpha. Compare what is actually painted.
    weight = raw[:, :, 3:] / 255
    seen = np.concatenate([raw[:, :, :3] * weight, raw[:, :, 3:]], -1)
    x, y = centers(box, raw.shape[:2])
    candidates = {0.0, 45.0, 90.0, 135.0}
    gx = np.gradient(seen, axis=1) / max(1e-9, (box[2] - box[0]) / raw.shape[1])
    gy = np.gradient(seen, axis=0) / max(1e-9, (box[3] - box[1]) / raw.shape[0])
    tensor = math.atan2(2 * (gx * gy).sum(), (gx * gx - gy * gy).sum()) / 2
    candidates.add(math.degrees(tensor) % 180)
    channel = int(np.hypot(gx.sum((0, 1)), gy.sum((0, 1))).argmax())
    candidates.add(math.degrees(math.atan2(gy[:, :, channel].sum(), gx[:, :, channel].sum())) % 180)

    def cost(kind, angle):
        t = Gradient(kind, angle, []).position(box, x, y)
        where, mean, error = profile(np.clip(t, 0, 1), seen)
        return error.mean() + 0.2 * np.quantile(error, 0.98), error

    best = min(((cost("linear", a)[0], a) for a in candidates))
    if best[0] > 0.6:
        width = 4.0
        while width > 0.05:
            best = min(best, *((cost("linear", best[1] + d)[0], best[1] + d) for d in (-width, width)))
            width /= 2
    nearest = round(best[1] / 45) * 45
    if abs(nearest - best[1]) < 0.4:
        best = (cost("linear", nearest)[0], nearest)
    options = [(best[0], "linear", best[1] % 180), (cost("radial", 0)[0], "radial", 0.0)]
    for _, kind, angle in sorted(options):
        error = cost(kind, angle)[1]
        limit = 3.0 if kind == "linear" else 5.0
        if error.mean() > limit or np.quantile(error, 0.995) > 6 * limit:
            continue
        t = np.clip(Gradient(kind, angle, []).position(box, x, y), 0, 1)
        where, mean, _ = profile(t[opaque] if opaque.any() else t, raw[opaque])
        if not opaque.all():
            # Colour comes from visible pixels and alpha from all of them.
            place, whole, _ = profile(t, raw)
            color = np.stack([np.interp(place, where, mean[:, i]) for i in range(3)], -1)
            where, mean = place, np.concatenate([color, whole[:, 3:]], -1)
        if listing := stops(where, mean):
            return Gradient(kind, angle, listing)
    return None
