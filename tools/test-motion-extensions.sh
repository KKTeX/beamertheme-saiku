#!/usr/bin/env bash
# Run at the repository root. The media test creates local synthetic fixtures.
set -euo pipefail
cd "$(dirname "$0")/.."
bash tools/build.sh examples/{editor,keyframes,contour,dynamic,interaction,media,text-morph,model}-demo.tex
for name in layers editor keyframes contour dynamic interaction media text-morph model; do
  node "tools/test-$name.mjs"
done
node tools/animation-pdf.mjs build/tests/media/replay.mp4 build/tests/media/replay.pdf 5 480
pdfinfo build/tests/media/replay.pdf | grep -E '^JavaScript:[[:space:]]+yes'
