#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy>=1.26", "opencv-python-headless>=4.9"]
# ///
"""Measure a saved marker recording. This never starts an application or captures a screen."""

import argparse
import json
from pathlib import Path

import cv2 as cv
import numpy as np


def slide_rect(image, aspect):
    # The last frame is the white test slide. Ignore bars and window borders.
    white = cv.inRange(image, (220, 220, 220), (255, 255, 255))
    contours, _ = cv.findContours(white, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise ValueError("No white slide in final frame")
    x, y, w, h = cv.boundingRect(max(contours, key=cv.contourArea))
    if abs(w / h - aspect) > 0.01:
        raise ValueError(f"Unexpected slide bounds {x, y, w, h}")
    return x, y, w, h


def detect(image, ref, rect, hues, luma_edges):
    x0, y0, width, height = rect
    slide = image[y0 : y0 + height, x0 : x0 + width]
    hsv = cv.cvtColor(slide, cv.COLOR_BGR2HSV)
    saturated = cv.inRange(hsv, (0, 80, 75), (180, 255, 255))
    contours, _ = cv.findContours(saturated, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE)
    ux = ref["width"] / width
    uy = ref["height"] / height
    w, h = ref["marker"]["body"]
    found = {}
    for contour in contours:
        if cv.contourArea(contour) * ux * uy < w * h * 0.25:
            continue
        x, y, cw, ch = cv.boundingRect(contour)
        if max(cw * ux, ch * uy) > 2.5 * w:
            continue
        # Keep a narrow band outside the coarse mask for antialiased edges.
        x, y, cw, ch = x - 3, y - 3, cw + 6, ch + 6
        if x < 0 or y < 0 or x + cw > width or y + ch > height:
            continue
        crop = hsv[y : y + ch, x : x + cw]
        mask = np.zeros((ch, cw), np.uint8)
        cv.drawContours(mask, [contour], 0, 1, cv.FILLED, offset=(-x, -y))
        inside = mask > 0
        color = crop[:, :, 0][inside & (crop[:, :, 1] > 130)]
        if not len(color):
            continue
        hue = np.argmax(np.bincount(color, minlength=180))
        distance = np.abs((hues - hue + 90) % 180 - 90)
        slot = int(distance.argmin())
        if distance[slot] > 12:
            continue
        name = list(ref["markers"])[slot]
        # Chroma subsampling in the JPEGs can bias the size by a pixel.
        # Weight edge pixels by luma coverage relative to the flat color.
        # Fill both direction marks for the shape moments. The black dot
        # selects the negative end of the principal axis.
        if luma_edges:
            luma = cv.cvtColor(slide[y : y + ch, x : x + cw], cv.COLOR_BGR2GRAY)
            base = np.median(luma[inside])
            if base >= 245:
                continue
            coverage = np.clip((255.0 - luma) / (255 - base), 0, 1)
            coverage[coverage < 0.07] = 0
            coverage[cv.erode(mask, None, iterations=2) > 0] = 1
            m = cv.moments(coverage)
        else:
            m = cv.moments(mask, binaryImage=True)
        cx, cy = m["m10"] / m["m00"], m["m01"] / m["m00"]
        angle = 0.5 * np.arctan2(2 * m["mu11"] * ux * uy, m["mu20"] * ux**2 - m["mu02"] * uy**2)
        dark_y, dark_x = np.where(inside & (crop[:, :, 2] < 70))
        if len(dark_x) < 4:
            continue
        if (dark_x.mean() - cx) * np.cos(angle) + (dark_y.mean() - cy) * np.sin(angle) > 0:
            angle += np.pi
        if name in found:
            raise ValueError(f"Ambiguous marker {name}")
        size = np.sqrt(m["m00"] * ux * uy / (w * h))
        found[name] = [(x + cx + 0.5) * ux, (y + cy + 0.5) * uy, np.degrees(angle), size]
    return found


def measure(folder, ref, luma_edges=False):
    timestamps = np.array(json.loads((folder / "times.json").read_text()))
    if not np.all(np.diff(timestamps) > 0):
        raise ValueError("Capture timestamps must be increasing")

    def load(i):
        frame = cv.imread(str(folder / f"{i:04d}.jpg"))
        if frame is None:
            raise ValueError(f"Missing frame {i}")
        return frame

    rect = slide_rect(load(len(timestamps) - 1), ref["width"] / ref["height"])
    colors = np.array([[m["rgb"] for m in ref["markers"].values()]], np.uint8)
    hues = cv.cvtColor(colors, cv.COLOR_RGB2HSV)[0, :, 0].astype(int)
    rows = []
    for i, t in enumerate(timestamps):
        values = detect(load(i), ref, rect, hues, luma_edges)
        if len(values) == len(hues):
            rows.append([i, float(t), values])
    if len(rows) < 10:
        raise ValueError("Too few frames with all markers")
    return {
        "rect": rect,
        "luma_edges": luma_edges,
        "initial": float(timestamps[0]),
        "total": len(timestamps),
        "frames": rows,
    }


def reference_at(marker, t):
    samples = marker["samples"]
    times = [s["t"] for s in samples]
    return np.column_stack(
        [np.interp(t, times, [s[k] for s in samples]) for k in ("x", "y", "angle", "scale")]
    )


def common_origin(times, poses, ref):
    # One shared time translation only. Soft L1 limits the influence of
    # gross path differences. Never rescale time or fit an individual lane.
    candidates = np.arange(-500, 501) * 0.0005
    dt = times[None, :] - times[0] - candidates[:, None]
    loss = np.zeros(len(candidates))
    for name, actual in poses.items():
        expected = reference_at(ref["markers"][name], dt.ravel())[:, :2].reshape(*dt.shape, 2)
        sq = np.sum((expected - actual[None, :, :2]) ** 2, axis=2)
        loss += np.sum(np.sqrt(1 + sq) - 1, axis=1)
    return times[0] + candidates[np.argmin(loss)]


def metrics(error):
    return {
        key: float(value)
        for key, value in zip(
            ("mean", "p95", "max"), [np.mean(error), np.percentile(error, 95), np.max(error)]
        )
    }


def active_window(times, observed, marker, ref):
    # A first/last sustained displacement of 2% of the trajectory's
    # excursion. Keep a noise floor for small pivot displacements.
    start, end = reference_at(marker, [0, ref["duration"]])
    dense = np.linspace(0, ref["duration"], 3001)
    ideal = reference_at(marker, dense)
    threshold = max(1.6, 0.02 * np.linalg.norm(ideal[:, :2] - start[:2], axis=1).max())

    def window(t, poses):
        def moving(target):
            mask = np.linalg.norm(poses[:, :2] - target[:2], axis=1) >= threshold
            return np.flatnonzero(mask[1:-1] & mask[:-2] & mask[2:]) + 1

        first, last = moving(start), moving(end)
        if not first.size or not last.size:
            return [None, None]
        return [float(t[first[0] - 1]), float(t[last[-1] + 1])]

    active = window(times, observed)
    return {
        "threshold": threshold,
        "actual": active,
        "expected": window(dense, ideal),
        "left_censored": bool(active[0] == times[0]),
    }


def compare(data, ref):
    times = np.array([row[1] for row in data["frames"]])
    poses = {name: np.array([row[2][name] for row in data["frames"]]) for name in ref["markers"]}
    origin = common_origin(times, poses, ref)
    times -= origin
    active = (times >= 0) & (times <= ref["duration"])
    after = times >= ref["duration"] + 0.1
    if not np.any(active):
        raise ValueError("No complete frame during motion")
    if not np.any(after):
        raise ValueError("Recording must include a hold after the last frame")
    result = {k: v for k, v in data.items() if k != "frames"}
    result.update(
        origin=origin,
        offset=origin - data["initial"],
        first=times[0],
        detected=len(times),
        active=int(active.sum()),
        markers={},
    )
    print(
        f"slide {data['rect']}, {len(times)}/{data['total']} complete, start +{result['offset']:.4f}s, first at {times[0]:+.4f}s, {active.sum()} active"
    )
    print(
        "marker    position mean / p95 / max    angle p95   scale p95   start/end (expected)    hold x,y,angle,scale error"
    )
    for name, actual in poses.items():
        marker = ref["markers"][name]
        expected = reference_at(marker, times)
        delta = actual - expected
        delta[:, 2] = (delta[:, 2] + 180) % 360 - 180
        dist = np.linalg.norm(delta[:, :2], axis=1)
        location = metrics(dist[active])
        angle = metrics(abs(delta[active, 2]))
        scale = metrics(abs(delta[active, 3]))
        hold = np.median(delta[after], axis=0).tolist()
        window = active_window(times, actual, marker, ref)
        result["markers"][name] = {
            "position": location,
            "angle": angle,
            "scale": scale,
            "window": window,
            "hold": hold,
            "first_error": delta[0].tolist(),
        }
        print(
            f"{name:8} {location['mean']:6.2f} {location['p95']:6.2f} {location['max']:6.2f}"
            f"       {angle['p95']:5.2f}°     {scale['p95']:.4f}   "
            + " ".join(f"{v:.3f}" if v is not None else "--" for v in window["actual"] + window["expected"])
            + "   "
            + " ".join(f"{v:+.3f}" for v in hold)
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="Directory containing 0000.jpg, ..., times.json")
    parser.add_argument("reference", type=Path, help="Player reference.json")
    parser.add_argument(
        "--luma-edges", action="store_true", help="Check JPEG edge bias with intensity-weighted moments"
    )
    parser.add_argument("--out", type=Path, help="Write measurements and summary to this directory")
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text())
    measurements = measure(args.capture, reference, args.luma_edges)
    report = compare(measurements, reference)
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        for file, value in (("observed.json", measurements), ("report.json", report)):
            (args.out / file).write_text(json.dumps(value, indent=2) + "\n")
