"""Triangle meshes and animated glTF 2.0 scenes for saiku."""

import itertools
import json
import math
import re
import struct


def require(test):
    if not test:
        raise ValueError("Unsupported or invalid 3D model")


def vector(values, count=3, limit=1e8):
    require(isinstance(values, (list, tuple)) and len(values) == count)
    require(all(type(v) in (float, int) and -limit <= v <= limit for v in values))
    return list(values)


def validate(data):
    """Allow only numeric coordinates, fixed option names and ASCII identifiers into TeX."""
    vertices, faces = data["vertices"], data["faces"]
    require(0 < len(vertices) <= 2048 and 0 < len(faces) <= 2048)
    vertices = [vector(v) for v in vertices]
    for face in faces:
        require(3 <= len(face) <= 64 and all(type(i) is int and 0 <= i < len(vertices) for i in face))
    model = {
        "vertices": vertices,
        "faces": faces,
        "color": data["color"],
        "view": vector(data["view"], limit=1e5),
        "turn": vector(data["turn"], limit=1e5),
        "duration": data["duration"],
        "delay": data.get("delay", 0),
        "repeat": data.get("repeat", 1),
        "reverse": data.get("reverse", False),
        "ease": data.get("ease", "linear"),
        "start": data.get("start", "with"),
    }
    require(re.fullmatch(r"#[0-9A-Fa-f]{6}", model["color"]))
    vector([model["duration"], model["delay"]], 2, 3600)
    require(model["duration"] >= 0.001 and model["delay"] >= 0)
    repeat = model["repeat"]
    require(repeat in ("until-click", "until-end") or type(repeat) is int and 1 <= repeat <= 99)
    require(type(model["reverse"]) is bool and model["start"] in ("with", "click", "after"))
    ease = model["ease"]
    if isinstance(ease, list):
        vector(ease, 4, 10)
        require(0 <= ease[0] <= 1 and 0 <= ease[2] <= 1)
    else:
        require(ease in ("linear", "smooth", "in", "out", "spring"))
    if data.get("trigger") is not None:
        require(re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", data["trigger"]))
        model["trigger"] = data["trigger"]
    if data.get("finish") is not None:
        require(data["finish"] in ("keep", "reset", "dim", "hide", "next-hide"))
        model["finish"] = data["finish"]
    if "deformed" in data:
        require(len(data["deformed"]) == len(vertices))
        model["deformed"] = [vector(v) for v in data["deformed"]]
    return model


def quaternion(angles):
    # drawModel applies X, then Y, then Z. glTF stores quaternions as x,y,z,w.
    x, y, z = (math.radians(a) / 2 for a in angles)
    sx, sy, sz = map(math.sin, (x, y, z))
    cx, cy, cz = map(math.cos, (x, y, z))
    return [
        sx * cy * cz - cx * sy * sz,
        cx * sy * cz + sx * cy * sz,
        cx * cy * sz - sx * sy * cz,
        cx * cy * cz + sx * sy * sz,
    ]


def product(a, b):
    x, y, z, w = a
    i, j, k, r = b
    return [
        w * i + x * r + y * k - z * j,
        w * j - x * k + y * r + z * i,
        w * k + x * j - y * i + z * r,
        w * r - x * i - y * j - z * k,
    ]


def inverse(q):
    return [-q[0], -q[1], -q[2], q[3]]


def phase(t, ease):
    if t in (0, 1) or ease == "linear":
        return t
    if ease == "in":
        return t**3
    if ease == "out":
        return 1 - (1 - t) ** 3
    if ease == "spring":
        return 1 - math.cos(t * 10) * math.exp(-6 * t)
    if isinstance(ease, list):

        def cubic(a, b, u):
            return 3 * u * (1 - u) * ((1 - u) * a + u * b) + u**3

        lo, hi = 0, 1
        for _ in range(22):
            mid = (lo + hi) / 2
            if cubic(ease[0], ease[2], mid) < t:
                lo = mid
            else:
                hi = mid
        return cubic(ease[1], ease[3], (lo + hi) / 2)
    return t * t * (3 - 2 * t)


def linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def srgb(c):
    require(0 <= c <= 1)
    return round(255 * (12.92 * c if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055))


def axis_scale(positions, delta):
    """Return positive node scale only when it reproduces every vertex exactly."""
    factors = []
    for coords, shifts in zip(zip(*positions), zip(*delta)):
        i = max(range(len(coords)), key=lambda j: abs(coords[j]))
        slope = shifts[i] / coords[i] if coords[i] else 0
        if not -1 < slope < 1e8 or any(abs(x * slope - d) > 1e-12 for x, d in zip(coords, shifts)):
            return None
        factors.append(1 + slope)
    return factors


def build(model):
    """Rebuild native accessors independently of extras, also used to identify stale hints."""
    body, views, accessors = bytearray(), [], []

    def accessor(rows, kind, target=None):
        fmt = struct.Struct("<" + ("H" if target == 34963 else "f") * len(rows[0]))
        offset = len(body)
        for row in rows:
            body.extend(fmt.pack(*row))
        view = {"buffer": 0, "byteOffset": offset, "byteLength": len(body) - offset}
        if target:
            view["target"] = target
        views.append(view)
        body.extend(bytes(-len(body) % 4))
        prop = {
            "type": kind,
            "componentType": 5123 if target == 34963 else 5126,
            "bufferView": len(views) - 1,
            "count": len(rows),
        }
        if kind == "VEC3" or kind == "SCALAR" and not target:
            # Bounds must match the stored float32 values, including morph deltas.
            prop.update(
                min=list(fmt.unpack(fmt.pack(*map(min, zip(*rows))))),
                max=list(fmt.unpack(fmt.pack(*map(max, zip(*rows))))),
            )
        accessors.append(prop)
        return len(accessors) - 1

    vertices = model["vertices"]
    points = vertices + model.get("deformed", [])
    center = [(min(t) + max(t)) / 2 for t in zip(*points)]
    radius = max(1e-8, max(math.dist(p, center) for p in points))
    positions = [[(x - c) / radius for x, c in zip(v, center)] for v in vertices]
    indices = [(i,) for f in model["faces"] for j in range(2, len(f)) for i in (f[0], f[j - 1], f[j])]
    primitive = {
        "attributes": {"POSITION": accessor(positions, "VEC3", 34962)},
        "indices": accessor(indices, "SCALAR", 34963),
        "material": 0,
    }
    mesh = {"primitives": [primitive]}
    color = [linear(x / 255) for x in bytes.fromhex(model["color"][1:])]
    pbr = {"baseColorFactor": [*color, 1], "metallicFactor": 0, "roughnessFactor": 1}
    doc = {
        "asset": {"version": "2.0", "generator": "saiku"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [mesh],
        "materials": [{"pbrMetallicRoughness": pbr, "doubleSided": True}],
        "bufferViews": views,
        "accessors": accessors,
    }
    morph = "deformed" in model
    if morph:
        delta = [[(y - x) / radius for x, y in zip(a, b)] for a, b in zip(vertices, model["deformed"])]
        primitive["targets"] = [{"POSITION": accessor(delta, "VEC3", 34962)}]
        mesh["weights"] = [0]
    turn = model["turn"]
    if any(turn) or morph:
        # Dense keys avoid the shortest-arc collapse of 360-degree rotations.
        steps = min(4096, max(120, math.ceil(max(map(abs, turn)) / 3)))
        phases = [phase(i / steps, model["ease"]) for i in range(steps + 1)]
        if model["reverse"]:
            phases.extend(phases[-2::-1])
        times = accessor([(model["duration"] * i / steps,) for i in range(len(phases))], "SCALAR")
        clip = {"name": "saiku", "samplers": [], "channels": []}
        doc["animations"] = [clip]

        def channel(clip, path, rows, kind):
            clip["channels"].append({"sampler": len(clip["samplers"]), "target": {"node": 0, "path": path}})
            clip["samplers"].append(
                {
                    "input": times,
                    "output": accessor(rows, kind),
                    "interpolation": "LINEAR",
                }
            )

        if any(turn):
            # The initial view is separately editable in Office's am3d:rot.
            view = model["view"]
            base = inverse(quaternion(view))
            rotations = [product(base, quaternion([v + t * d for v, d in zip(view, turn)])) for t in phases]
            channel(clip, "rotation", rotations, "VEC4")
        if morph:
            # Offer an equivalent scene for readers that animate TRS but
            # ignore morph weights. Never apply both to the same animation.
            factors = axis_scale(positions, delta)
            if factors:
                alternate = {
                    "name": "saiku scale",
                    "samplers": clip["samplers"].copy(),
                    "channels": clip["channels"].copy(),
                }
                scales = [[1 + t * (s - 1) for s in factors] for t in phases]
                channel(alternate, "scale", scales, "VEC3")
                doc["animations"].append(alternate)
            channel(clip, "weights", [(t,) for t in phases], "SCALAR")
    doc["buffers"] = [{"byteLength": len(body)}]
    return doc, body


def pack(model):
    doc, data = build(model)
    # Keep original polygon boundaries and pre-normalization precision in the GLB.
    doc["extras"] = {"saiku": model}
    manifest = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode()
    manifest += b" " * (-len(manifest) % 4)
    header = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(manifest) + len(data), len(manifest), b"JSON")
    return header + manifest + struct.pack("<I4s", len(data), b"BIN\0") + data


def unpack(data):
    require(28 <= len(data) <= 64 * 1024**2)
    magic, version, size, n, tag = struct.unpack_from("<4sIII4s", data)
    require(magic == b"glTF" and version == 2 and size == len(data) and tag == b"JSON")
    require(n <= min(4 * 1024**2, size - 28))
    count, tag = struct.unpack_from("<I4s", data, n + 20)
    require(tag == b"BIN\0" and n + 28 + count == size)
    doc = json.loads(data[20 : 20 + n])
    require(doc["asset"]["version"] == "2.0" and len(doc["buffers"]) == 1 and "uri" not in doc["buffers"][0])
    return doc, memoryview(data)[28 + n :]


def lookup(items, key):
    require(type(key) is int and 0 <= key < len(items))
    return items[key]


def read_rows(doc, data, index, kind, limit):
    prop = lookup(doc["accessors"], index)
    require(
        prop["type"] == ("SCALAR" if kind == "INDEX" else kind)
        and "sparse" not in prop
        and not prop.get("normalized")
    )
    view = lookup(doc["bufferViews"], prop["bufferView"])
    require(view["buffer"] == 0 and "extensions" not in view)
    fmt = {5121: "B", 5123: "H", 5125: "I", 5126: "f"}[prop["componentType"]]
    require(fmt != "f" if kind == "INDEX" else fmt == "f")
    row = struct.Struct("<" + fmt * {"VEC3": 3, "VEC4": 4, "SCALAR": 1, "INDEX": 1}[kind])
    offset, length = view.get("byteOffset", 0), view["byteLength"]
    start, stride, count = (
        prop.get("byteOffset", 0),
        view.get("byteStride", row.size),
        prop["count"],
    )
    require(all(type(n) is int and n >= 0 for n in (offset, length, start, stride, count)))
    require(1 <= count <= limit and stride >= row.size and offset + length <= len(data))
    require(start + stride * (count - 1) + row.size <= length)
    return [row.unpack_from(data, offset + start + stride * i) for i in range(count)]


def euler(rotation, previous):
    # Euler representations are not unique. Track the nearest representation
    # across the +/-90 degree singularities, including complete revolutions.
    x, y, z, w = vector(rotation, 4, 1.001)
    require(abs(math.hypot(*rotation) - 1) < 1e-3)
    s = 2 * (w * y - x * z)
    if abs(s) >= 1 - 1e-7:
        a, b = previous[0], math.copysign(90, s)
        c = math.degrees(2 * math.atan2(z, w)) + math.copysign(1, s) * a
    else:
        a = math.degrees(math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y)))
        b = math.degrees(math.asin(s))
        c = math.degrees(math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z)))
    options = [
        [p + math.remainder(v - p, 360) for v, p in zip(angles, previous)]
        for angles in ((a, b, c), (a + 180, 180 - b, c + 180))
    ]
    return min(options, key=lambda angles: math.dist(angles, previous))


def from_scene(doc, body, view):
    """Read a simple external GLB. Do not traverse external resources or guess complex rigs."""
    require(len(doc["meshes"]) == 1 and len(doc["nodes"]) == 1 and not doc.get("skins"))
    node, mesh = doc["nodes"][0], doc["meshes"][0]
    require(node.get("mesh") == 0 and "matrix" not in node and len(mesh["primitives"]) == 1)
    primitive = mesh["primitives"][0]
    require(primitive.get("mode", 4) == 4 and not primitive.get("extensions"))
    scale = vector(node.get("scale", [1, 1, 1]))

    def coords(attrs):
        points = read_rows(doc, body, attrs["POSITION"], "VEC3", 2048)
        return [[a * s for a, s in zip(v, scale)] for v in points]

    vertices = coords(primitive["attributes"])
    if "indices" in primitive:
        indices = [i for (i,) in read_rows(doc, body, primitive["indices"], "INDEX", 2048 * 3)]
    else:
        indices = list(range(len(vertices)))
    require(len(indices) % 3 == 0)
    faces = [indices[i : i + 3] for i in range(0, len(indices), 3)]
    rgb = [1, 1, 1, 1]
    if "material" in primitive:
        material = lookup(doc["materials"], primitive["material"])
        rgb = material.get("pbrMetallicRoughness", {}).get("baseColorFactor", rgb)
    color = "#" + "".join(f"{srgb(v):02X}" for v in vector(rgb, 4, 1)[:3])
    base = quaternion(view)
    attitude = product(base, vector(node.get("rotation", [0, 0, 0, 1]), 4, 1.001))
    initial = euler(attitude, view)
    model = {
        "vertices": vertices,
        "faces": faces,
        "color": color,
        "view": initial,
        "turn": [0, 0, 0],
        "duration": 0.001,
    }
    targets = primitive.get("targets", [])
    require(len(targets) <= 1)
    if targets:
        delta = coords(targets[0])
        require(len(delta) == len(vertices))
        weight = vector(node.get("weights", mesh.get("weights", [0])), 1)[0]
        model["vertices"] = [[x + weight * d for x, d in zip(a, b)] for a, b in zip(vertices, delta)]
    if doc.get("animations"):
        clip = doc["animations"][0]
        tracks, times = {}, None
        for channel in clip["channels"]:
            path = channel["target"]["path"]
            require(
                channel["target"]["node"] == 0
                and path in ("weights", "rotation", "scale")
                and path not in tracks
            )
            sampler = lookup(clip["samplers"], channel["sampler"])
            require(sampler.get("interpolation", "LINEAR") in ("LINEAR", "STEP"))
            instants = [v for (v,) in read_rows(doc, body, sampler["input"], "SCALAR", 8193)]
            require(times is None or times == instants)
            times = instants
            kind = {"rotation": "VEC4", "scale": "VEC3", "weights": "SCALAR"}[path]
            rows = read_rows(doc, body, sampler["output"], kind, 8193)
            require(len(rows) == len(times) >= 2 and all(a < b for a, b in itertools.pairwise(times)))
            if path == "rotation":
                angles = []
                for value in rows:
                    rotation = product(base, vector(value, 4, 1.001))
                    angles.append(euler(rotation, angles[-1] if angles else initial))
                rows = angles
            elif path == "weights":
                require(targets)
            tracks[path] = rows
        require(times and 0 <= times[0] < times[-1] <= 7200)
        reverse = len(times) >= 3 and all(math.dist(rows[0], rows[-1]) < 0.001 for rows in tracks.values())
        end = len(times) // 2 if reverse else -1
        model.update(duration=times[end] - times[0], reverse=reverse)
        if "rotation" in tracks:
            angles = tracks["rotation"]
            model.update(view=angles[0], turn=[b - a for a, b in zip(angles[0], angles[end])])
        if "weights" in tracks:
            for key, index in (("vertices", 0), ("deformed", end)):
                weight = tracks["weights"][index][0]
                model[key] = [[x + weight * d for x, d in zip(a, b)] for a, b in zip(vertices, delta)]
        if "scale" in tracks:
            require("weights" not in tracks and all(scale))
            start = model["vertices"]
            for key, index in (("vertices", 0), ("deformed", end)):
                ratio = [a / b for a, b in zip(tracks["scale"][index], scale)]
                model[key] = [[x * s for x, s in zip(v, ratio)] for v in start]
    return validate(model)


def decode(data, view):
    doc, body = unpack(data)
    # Native data wins over hints after an Office or glTF editor changes a mesh.
    hints = doc.get("extras")
    if isinstance(hints, dict) and "saiku" in hints:
        try:
            model = validate(hints["saiku"])
            original, blob = build(model)
            # Older saiku files used 0.8 before the slide-show lighting
            # correction. Keep checking every other material and buffer field.
            if doc.get("materials") != original["materials"]:
                original["materials"][0]["pbrMetallicRoughness"]["roughnessFactor"] = 0.8
            if (
                blob == body
                and all(doc.get(k) == v for k, v in original.items())
                and ("animations" in doc) == ("animations" in original)
            ):
                # Native angles are rounded to 1/60000 degree. Preserve the
                # precise original on unchanged axes only.
                model["view"] = [
                    a if abs(math.remainder(a - b, 360)) <= 0.5 / 60000 else b
                    for a, b in zip(model["view"], view)
                ]
                return validate(model), True
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
    return from_scene(doc, body, view), False
