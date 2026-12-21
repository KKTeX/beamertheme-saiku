#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["python-pptx>=1.0.2"]
# ///
"""Record a single test slide in windowed PowerPoint for Mac. Use trusted fixtures only."""

import argparse
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor

HERE = Path(__file__).resolve().parent


def prepare(src, output, page):
    # Preserve the target slide and relationships. Starting on uniform gray
    # lets the analysis detect the first visible frame, including start lag.
    deck = Presentation(src)
    if not 1 <= page <= len(deck.slides):
        raise ValueError("Invalid slide number")
    target = deck.slides[page - 1]
    intro = deck.slides.add_slide(target.slide_layout)
    for shape in list(intro.shapes):
        shape._element.getparent().remove(shape._element)
    intro._element.set("showMasterSp", "0")
    intro.background.fill.solid()
    intro.background.fill.fore_color.rgb = RGBColor(119, 119, 119)
    order = deck.slides._sldIdLst
    order.insert(0, order[page - 1])
    order.insert(0, order[-1])
    deck.save(output)


def record(deck, dest, seconds, capture, advance_after):
    def show(action):
        subprocess.run(["osascript", HERE / "show.applescript", action, deck.name, deck], check=True)

    show("open")
    try:
        time.sleep(0.65)
        with subprocess.Popen([capture, deck.stem, dest, str(seconds)]) as process:
            try:
                until = time.monotonic() + 10
                while not (dest / "ready").exists():
                    if process.poll() is not None or time.monotonic() > until:
                        raise RuntimeError("Could not start the slide show capture")
                    time.sleep(0.05)
                time.sleep(0.35)
                show("advance")
                if advance_after:
                    time.sleep(advance_after)
                    show("advance")
                if process.wait(timeout=seconds + 15):
                    raise RuntimeError("Capture failed")
            finally:
                if process.poll() is None:
                    process.terminate()
    finally:
        show("close")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("deck", type=Path)
    parser.add_argument("dest", type=Path)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=7.5)
    parser.add_argument(
        "--advance-after",
        type=float,
        help="Send a second Next command after this many seconds for a click effect",
    )
    args = parser.parse_args()
    if args.advance_after is not None and not 0 < args.advance_after < args.seconds - 1:
        parser.error("Allow time to capture the click effect")
    if not 1 <= args.seconds <= 600:
        parser.error("Record between 1 and 600 seconds")
    args.dest.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=args.dest.resolve()) as tmp:
        deck = Path(tmp) / f"SAIKUProbe-{uuid.uuid4().hex[:12]}.pptx"
        capture = Path(tmp) / "capture"
        prepare(args.deck, deck, args.page)
        subprocess.run(
            ["swiftc", "-parse-as-library", "-O", HERE / "capture.swift", "-o", capture], check=True
        )
        record(deck, args.dest.resolve(), args.seconds, capture, args.advance_after)


if __name__ == "__main__":
    main()
