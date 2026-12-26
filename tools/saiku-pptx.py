#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["lxml>=5", "pypdf>=5", "python-pptx>=1.0.2", "latex2mathml>=3.81", "mathml2omml==0.0.2", "regex>=2023.0", "pymupdf>=1.25", "skia-pathops>=0.8", "fonttools>=4.50", "numpy>=1.26", "pillow>=10"]
# ///
"""Convert between saiku and PowerPoint offline."""

import argparse
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import BadZipFile

from saikupptx.exporter import export


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(required=True, dest="cmd")
    for name, description in [
        ("export", "saiku PDF or trusted TeX → PPTX"),
        ("import", "PPTX → saiku project"),
        ("update", "apply project changes to the native PPTX"),
        ("refresh", "render edited text.json into the project's layers.pdf"),
    ]:
        command = cmds.add_parser(name, help=description)
        command.add_argument("source", type=Path)
        if name != "refresh":
            command.add_argument("output", type=Path)
        command.add_argument("--strict", action="store_true", help="fail on conversion warnings")
        command.add_argument("--report", type=Path, help="write per-slide JSON report")
        if name == "update":
            command.add_argument(
                "--rebuild-slide",
                metavar="N",
                type=int,
                action="append",
                default=[],
                help="replace original slide N with its typeset frame, retaining notes (repeatable)",
            )
        if name in ("export", "import"):
            command.add_argument(
                "--editable", action="store_true", help="use native text, equations and editable geometry"
            )
        if name == "export":
            command.add_argument(
                "--model-playback",
                choices=["auto", "native", "rendered"],
                default="auto",
                help="3D playback: native Turntable for rotations, rendered frames for deformation (auto)",
            )
            command.add_argument(
                "--embed-fonts",
                choices=["common", "used", "none"],
                default="common",
                help="fonts stored in an --editable PPTX: with common characters for typing, "
                "only the characters on the slides, or none (common)",
            )
            command.add_argument(
                "--charts",
                choices=["native", "shapes"],
                default="native",
                help="pgfplots axes in an --editable PPTX: charts with their data where "
                "PowerPoint can draw the same, or always shapes (native)",
            )
            command.add_argument(
                "--overlays",
                choices=["clicks", "slides"],
                default="clicks",
                help="steps of a frame in an --editable PPTX: clicks on one slide, or a slide each (clicks)",
            )
            command.add_argument(
                "--curves",
                choices=["connectors", "shapes"],
                default="connectors",
                help="curves between shapes in an --editable PPTX: the closest connectors of PowerPoint, "
                "which follow the shapes, or the exact outline (connectors)",
            )
            command.add_argument(
                "--embed-source",
                action="store_true",
                help="include the complete input TeX file (including comments)",
            )
            command.add_argument("--width", type=int, default=2560, help="PNG width in pixels")
            command.add_argument("--png-only", action="store_true", help="skip SVG generation")
    args = parser.parse_args()
    src = args.source.resolve()
    dest = src / "layers.pdf" if args.cmd == "refresh" else args.output.resolve()
    if dest == src or (args.report and args.report.resolve() in (src, dest)):
        parser.error("use different paths for source, destination and report")
    if args.cmd in ("export", "update") and dest.suffix.lower() != ".pptx":
        parser.error("expected a .pptx output")
    if args.cmd != "refresh":
        dest.parent.mkdir(parents=True, exist_ok=True)
    if args.report:
        if args.report.suffix.lower() != ".json":
            parser.error("use a .json report path")
        project = dest if args.cmd == "import" else src if src.is_dir() else src.parent
        if args.report.resolve() in {
            (project / filename).resolve() for filename in ("text.json", "project.json")
        }:
            parser.error("keep project files separate from the report")
    if args.cmd == "refresh":
        from saikupptx.importer import refresh

        report = refresh(src, args.strict)
    elif args.cmd == "import":
        from saikupptx.importer import convert

        report = convert(src, dest, args.strict, args.editable)
    else:
        # Write a complete archive before replacing an existing output.
        with TemporaryDirectory(dir=dest.parent) as tmp:
            out = Path(tmp) / "output.pptx"
            if args.cmd == "export":
                if not 320 <= args.width <= 8192:
                    parser.error("use a width between 320 and 8192")
                report = export(
                    src,
                    out,
                    args.width,
                    args.png_only,
                    args.strict,
                    args.embed_source,
                    args.editable,
                    model_playback=args.model_playback,
                    embed_fonts=args.embed_fonts,
                    charts=args.charts,
                    overlays=args.overlays,
                    curves=args.curves,
                )
            else:
                from saikupptx.importer import update

                if dest == (src / "original.pptx").resolve():
                    parser.error("do not overwrite original.pptx")
                report = update(src, out, args.strict, args.rebuild_slide)
            out.replace(dest)
    for r in report:
        for message in r["warnings"]:
            print(f"p.{r['page']}  {message}", file=sys.stderr)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    print(dest, len({r.get("slide", r["page"]) for r in report}), "slides,", sum(r["events"] for r in report), "events")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError, BadZipFile) as err:
        sys.exit(str(err))
