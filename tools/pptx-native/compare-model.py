#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy","Pillow>=9.1"]
# ///
"""Compare model-demo against its player reference on one shared 0–6 s time grid."""

import argparse
import csv
import json
from pathlib import Path

import numpy as np
from PIL import Image


def visible(image):
    # Detect the light slide inside the window. Exclude the dark bars and
    # tiny white icons. The gray start frame must fail this test.
    bright = np.asarray(image).min(axis=2) > 210
    ys = np.flatnonzero(bright.mean(axis=1) > 0.55)
    xs = np.flatnonzero(bright.mean(axis=0) > 0.55)
    if not ys.size or not xs.size:
        raise ValueError("Last frame must show the light model-demo slide")
    left, top, right, bottom = map(int, (xs[0], ys[0], xs[-1] + 1, ys[-1] + 1))
    if abs((right - left) / (bottom - top) - 16 / 9) > 0.015:
        raise ValueError("Expected 16:9 slide bounds")
    return left, top, right, bottom


def compare(folder, ref, page, duration):
    def frame(i):
        return folder / f"{i:04d}.jpg"

    times = np.array(json.loads((folder / "times.json").read_text()))
    if not times.size or not np.all(np.diff(times) > 0):
        raise ValueError("Expect chronological captures")
    name = "solid" if page == 1 else "flatten"
    with Image.open(frame(len(times) - 1)) as im:
        box = visible(im)
    print(folder, box)
    for i in range(len(times)):
        with Image.open(frame(i)) as im:
            if im.crop(box).resize((1, 1)).getpixel((0, 0))[0] > 210:
                break
    times -= times[i]
    if i == 0 or times[-1] < duration:
        raise ValueError("Include gray lead-in and the full playback interval")
    scores = []
    for tick in range(61):
        seconds = tick * duration / 60
        idx = int(np.argmin(abs(times - seconds)))
        with Image.open(frame(idx)) as im:
            actual = np.array(im.crop(box).resize((960, 540)), dtype=np.int16)
        with Image.open(ref / "masks" / name / f"{tick:03d}.png") as im:
            target = np.asarray(im.convert("L")) > 128
        with Image.open(ref / "frames" / name / f"{tick:03d}.png") as im:
            expected = np.array(im.convert("RGB"), dtype=np.int16)
        # On the off-white model-demo slide the dark faces may have almost
        # no chroma. Use contrast, independent of hue, below the title band.
        mask = actual.min(axis=2) < 222
        mask[:112] = False
        iou = np.sum(mask & target) / np.sum(mask | target)
        color = np.mean(abs(actual[target] - expected[target]))
        scores.append([seconds, idx, times[idx], iou, color, mask.sum(), target.sum()])
    data = np.array(scores)
    with (folder / "model.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["seconds", "frame", "time", "iou", "rgb_mae", "area", "ref_area"])
        writer.writerows(scores)
    report = {
        "model": name,
        "duration": duration,
        "box": box,
        "frames": len(times),
        "samples": len(data),
        "max_gap_s": np.max(abs(data[:, 0] - data[:, 2])),
        "iou": np.mean(data[:, 3]),
        "min_iou": np.min(data[:, 3]),
        "rgb_mae": np.mean(data[:, 4]),
    }
    print(
        f"mean IoU {report['iou']:.4f}, min {report['min_iou']:.4f}, RGB MAE {report['rgb_mae']:.2f}, "
        f"midpoint areas {scores[30][-2]} / {scores[30][-1]}, worst sampling error {report['max_gap_s']:.3f}s"
    )
    (folder / "model.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, nargs="+")
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--page", type=int, choices=(1, 2), required=True)
    parser.add_argument(
        "--duration", type=float, default=6, help="Expected duration in seconds after editing the slide"
    )
    args = parser.parse_args()
    if not 0 < args.duration <= 600:
        parser.error("Invalid duration")
    for folder in args.capture:
        compare(folder, args.reference, args.page, args.duration)
