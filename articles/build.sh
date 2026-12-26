#!/bin/bash
# 記事の作例（articles/）の PDF・HTML・ZIP を作り直す。動画（ivory-mv.mp4）は作り直さない。
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"; cd "$root"
anim=articles/beamer-animation; stage=build/saiku-animation
bash tools/build.sh articles/ai-slides-tex/minimal.tex
cp build/minimal.pdf articles/ai-slides-tex/
for d in first-motion animation-reference; do
  bash tools/build.sh "examples/$d.tex"
  cp "build/$d.pdf" "$anim/"
  node tools/animation-preview.mjs "build/$d.pdf" "$anim/$d.html"
done
node tools/animation-gallery.mjs && cp build/animation-gallery.html "$anim/"
# ZIP は、展開したフォルダの中だけで組めるように、スタイルファイルと絵を同じ場所に置く
rm -rf "$stage" "$anim/saiku-animation.zip"; mkdir -p "$stage/images"
cp tex/*.sty tex/*.lua LICENSE.md "$anim"/*.pdf "$anim"/*.html "$stage/"
cp examples/images/*.png "$stage/images/"
for d in first-motion animation-reference ivory-mv; do cp "examples/$d.tex" "$stage/"; done
sed -e '/^\[記事\]/d' -e '/^原稿はリポジトリの/d' "$anim/README.md" > "$stage/README.md"
(cd build && zip -qrX "$root/$anim/saiku-animation.zip" saiku-animation)
echo "OK    $anim/saiku-animation.zip  ($(du -h "$anim/saiku-animation.zip" | cut -f1))"
