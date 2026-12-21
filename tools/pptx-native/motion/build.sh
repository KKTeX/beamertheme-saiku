#!/bin/sh
# Generate a one-slide fixture and a 50 Hz reference. No desktop access.
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
root=$(CDPATH= cd -- "$here/../../.." && pwd)
out=${1:-"$root/build/tests/native-pp/motion-generated"}
mkdir -p "$out/work"
cd "$out"
cp "$here/motion-ref.tex" motion-ref.tex
export TEXINPUTS="$root/tex:${TEXINPUTS:-}"
latexmk -lualatex -interaction=nonstopmode -halt-on-error -no-shell-escape -outdir=work motion-ref.tex >work/compile.log 2>&1 || {
    tail -40 work/compile.log
    exit 1
}
cp work/motion-ref.pdf motion-ref.pdf
uv run "$root/tools/saiku-pptx.py" export motion-ref.pdf work/raw.pptx --strict --png-only --width 3840 --report work/export.json
node "$here/reference.mjs"
uv run "$here/verify.py"
printf 'Fixture and reference written to %s\n' "$PWD"
