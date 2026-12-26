#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["python-pptx>=1.0.2", "pillow>=10", "numpy>=1.26"]
# ///
"""Capture settled slides from windowed PowerPoint for Mac. Use trusted fixtures only."""

import argparse
import io
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms
from pptx import Presentation
from pptx.oxml.ns import qn

HERE = Path(__file__).resolve().parent


def prepare(src, output, pages):
    """Keep the chosen slides. Remove motion, so every object is on screen."""
    deck = Presentation(src)
    order = deck.slides._sldIdLst
    entries = list(order)
    for number, entry in enumerate(entries, 1):
        if number not in pages:
            order.remove(entry)
    for section in deck.part._element.iter("{http://schemas.microsoft.com/office/powerpoint/2010/main}sectionLst"):
        ext = section.getparent()
        ext.getparent().remove(ext)
        break
    for slide in deck.slides:
        root = slide._element
        for node in list(root):
            if node.tag == qn("p:timing") or (
                node.tag.endswith("}AlternateContent") and node.find(".//" + qn("p:transition")) is not None
            ):
                root.remove(node)
    deck.save(output)
    return deck.slide_width / deck.slide_height


def crop(path, ratio, points):
    """Trim the title bar and the letterbox using the known slide proportions."""
    with Image.open(path) as im:
        profile = im.info.get("icc_profile")
        im = im.convert("RGB")
        if profile:
            # Screen pixels are in the profile of the display.
            im = ImageCms.profileToProfile(
                im, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB")
            )
        w, h = im.size
    # The title bar is 28 or 32 points, and the show fills the rest. Beside or above the slide it is black.
    scale = max(1, round(w / points))
    edges = np.asarray(im).astype(int)[:, [2 * scale, -2 * scale - 1]]
    top = next((k for k in range(20 * scale, 40 * scale) if edges[k].max() < 8), 28 * scale)
    body = h - top
    sw, sh = (w, w / ratio) if w / ratio <= body else (body * ratio, body)
    # The show positions the slide on whole points of the display.
    x, y = (w - sw) // (2 * scale) * scale, top + (body - sh) // (2 * scale) * scale
    im.crop((round(x), round(y), round(x + sw), round(y + sh))).save(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--pages", help="for example 1-3,8", default="")
    parser.add_argument("--raw", action="store_true", help="keep the window frame")
    args = parser.parse_args()
    pages = set()
    for part in filter(None, args.pages.split(",")):
        a, _, b = part.partition("-")
        pages.update(range(int(a), int(b or a) + 1))
    count = len(Presentation(args.deck).slides)
    pages = sorted(pages & set(range(1, count + 1))) or list(range(1, count + 1))
    args.dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.dest.resolve()) as tmp:
        deck = Path(tmp) / f"SAIKUProbe-{uuid.uuid4().hex[:12]}.pptx"
        ratio = prepare(args.deck, deck, set(pages))

        def show(action, *extra):
            subprocess.run(
                ["osascript", HERE / "stills.applescript", action, deck.name, *map(str, extra)],
                check=True, stdout=subprocess.DEVNULL, timeout=20,
            )

        try:
            show("open", deck)
            time.sleep(0.8)
            window, points = subprocess.run(
                ["osascript", "-l", "JavaScript", HERE / "window.js", deck.stem],
                check=True, capture_output=True, text=True, timeout=10,
            ).stdout.split()
            for i, page in enumerate(pages, 1):
                if i > 1:
                    show("next")
                    time.sleep(0.35)
                out = args.dest / f"{page:03}.png"
                subprocess.run(["screencapture", "-x", "-o", "-l" + window, out], check=True)
                if not args.raw:
                    crop(out, ratio, float(points))
        finally:
            show("close")
    print(len(pages), "slides")


if __name__ == "__main__":
    main()
