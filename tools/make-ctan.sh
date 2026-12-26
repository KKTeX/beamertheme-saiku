#!/bin/bash
# CTAN に送る zip を作る: build/ctan/beamertheme-saiku.zip（中は beamertheme-saiku/ の1フォルダ）
#
#   beamertheme-saiku/
#     README.md（ctan/README.md。英語）、LICENSE.md、CHANGELOG.md
#     beamerthemesaiku.sty、saiku*.sty、saiku-*.lua（tex/ の中身）
#     beamertheme-saiku-doc.tex/.pdf（examples/guide-en.tex）、beamertheme-saiku-doc-ja.tex/.pdf（examples/guide.tex）
#     beamertheme-saiku-reference-ja.md/.tex/.pdf（README.md から開発用の部分を除いたもの）
#     images/（説明書の絵）、examples/（見本）、viewer/（再生用ファイルとアニメーションマニュアル）
#
# 説明書は、zip に入れるファイルだけを写した作業用のフォルダで、個人の texmf（TEXMFHOME）を
# 使わずに組む（TeX Live に入っているパッケージと、zip の中のファイルだけで組めることを確かめる）。
# 見本（examples/）も同じように組んで、通ることだけを確かめる（PDF は入れない）。
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
out="$root/build/ctan"; pkg="$out/beamertheme-saiku"; work="$out/work"
rm -rf "$pkg" "$work" "$out/beamertheme-saiku.zip"; mkdir -p "$pkg/images" "$pkg/examples"
cd "$root"

# 1. 読み込むファイル
#    look=raden と look=kiriko は CTAN にまだ入れない。入れるときは、次の rm の行、2 と 4 の looks を除くところ、
#    6 の確認を消し、3 に見本（raden-demo・kiriko-demo・craft-body）と examples/images/look-*.jpg を足す
cp tex/*.sty tex/*.lua "$pkg/"
rm -f "$pkg"/saiku-craft.* "$pkg"/saiku-look-raden.sty "$pkg"/saiku-look-kiriko.sty

# 2. README・ライセンス・変更履歴
cp ctan/README.md "$pkg/README.md"
cp LICENSE.md "$pkg/"
python3 - CHANGELOG.md "$pkg/CHANGELOG.md" <<'EOF'
import re, sys
s = open(sys.argv[1], encoding='utf-8').read()
s = re.sub(r'<!-- looks:begin -->.*?<!-- looks:end -->\n?', '', s, flags=re.S)
open(sys.argv[2], 'w', encoding='utf-8').write(re.sub(r'\n{3,}', '\n\n', s))
EOF

# 3. 説明書の原稿（名前を CTAN 用にし、コメントの中のリポジトリのパスを合わせる）と絵、見本
docsed=(-e 's#examples/guide-en\.tex#beamertheme-saiku-doc.tex#g' -e 's#examples/guide\.tex#beamertheme-saiku-doc-ja.tex#g'
        -e 's#examples/images#images#g')
sed "${docsed[@]}" examples/guide-en.tex > "$pkg/beamertheme-saiku-doc.tex"
sed "${docsed[@]}" examples/guide.tex > "$pkg/beamertheme-saiku-doc-ja.tex"
cp examples/images/*.png "$pkg/images/"
cp examples/geometry-demo.tex examples/color-demo.tex examples/font-demo.tex examples/font-demo-body.tex \
   examples/font-demo-texconf.tex examples/font-commands-demo.tex examples/animation-demo.tex \
   examples/motion-demo.tex examples/advanced-demo.tex examples/rare-demo.tex examples/studio-demo.tex "$pkg/examples/"
cp examples/{editor,keyframes,contour,dynamic,interaction,media,text-morph,model}-demo.tex examples/crystal.obj "$pkg/examples/"
mkdir -p "$pkg/viewer" "$pkg/tools"
cp viewer/*.mjs viewer/*.html viewer/README.md viewer/motion-guide.md "$pkg/viewer/"
# アニメーションマニュアルの作例。Ivory は説明書と同じ images/ を使う。
cp -R viewer/images "$pkg/viewer/"
cp examples/first-motion.tex examples/animation-reference.tex "$pkg/examples/"
cp examples/ivory-mv.tex "$pkg/"
sed -e 's#\.\./examples/ivory-mv.tex#../ivory-mv.tex#g' -e 's#\.\./examples/images/#../images/#g' \
    viewer/animation.md > "$pkg/viewer/animation.md"
cp tools/animation-*.mjs "$pkg/tools/"
cp viewer/pptx*.md "$pkg/viewer/"
mkdir -p "$pkg/tools/saikupptx"
cp tools/saikupptx/*.py tools/saikupptx/*.lua tools/saikupptx/*.tex tools/saikupptx/*.mjs "$pkg/tools/saikupptx/"
cp tools/saiku-pptx.py tools/pptx-layers.mjs "$pkg/tools/"

# 4. 日本語のリファレンス（README.md から開発用の部分を除く。make-public.sh と同じ規則）
python3 - README.md "$pkg/beamertheme-saiku-reference-ja.md" <<'EOF'
import re, sys
s = open(sys.argv[1], encoding='utf-8').read()
s = re.sub(r'<!-- (dev|looks):begin -->.*?<!-- \1:end -->\n?', '', s, flags=re.S)
s = '\n'.join(l for l in s.split('\n') if '<!-- dev -->' not in l and '<!-- looks -->' not in l)
s = re.sub(r'\n{3,}', '\n\n', s).rstrip('\n') + '\n'
title, rest = s.split('\n', 1)
rest = rest.replace('(README.pdf)', '(beamertheme-saiku-reference-ja.pdf)').replace('(README.tex)', '(beamertheme-saiku-reference-ja.tex)')
note = ('\n> この文書は Saiku のリポジトリ（https://github.com/KKTeX/beamertheme-saiku）'
        'の README.md の写しです。文中のパス（`tex/`・`examples/`・`tests/`・`tools/`）はリポジトリの中の位置です。'
        'CTAN の配布物では、`tex/` の中身と説明書（`examples/guide.tex` は `beamertheme-saiku-doc-ja.tex`、'
        '`examples/guide-en.tex` は `beamertheme-saiku-doc.tex`）が一つのフォルダに、見本は `examples/` に、'
        '説明書の絵は `images/` に入っています。\n')
open(sys.argv[2], 'w', encoding='utf-8').write(title + '\n' + note + rest)
EOF
python3 tools/ctan-names.py "$pkg"
python3 tools/readme-tex.py "$pkg/beamertheme-saiku-reference-ja.md"

# 5. 説明書と見本を組む（作業用のフォルダで。個人の texmf は使わない）
cp -R "$pkg" "$work"
export TEXMFHOME="$out/no-texmfhome" max_print_line=10000
mk() { latexmk -lualatex -interaction=nonstopmode -halt-on-error "$@" >/dev/null 2>&1; }
docs=(beamertheme-saiku-doc beamertheme-saiku-doc-ja beamertheme-saiku-reference-ja)
(cd "$work" && for d in "${docs[@]}"; do
   mk "$d.tex" || { echo "FAIL  $d (build/ctan/work/$d.log)"; grep -n '^!' -A4 "$d.log" | head -20; exit 1; }
   echo "OK    $d.pdf  ($(pdfinfo "$d.pdf" | awk '/^Pages/{print $2}') pages, $(grep -c 'Warning' "$d.log" || true) warnings)"
 done)
(cd "$work/examples" && for e in *-demo.tex saiku-font-demo-texconf.tex; do
   TEXINPUTS="..:" mk "$e" || { echo "FAIL  examples/$e (build/ctan/work/examples/${e%.tex}.log)"; grep -n '^!' -A4 "${e%.tex}.log" | head -20; exit 1; }
   echo "OK    examples/${e%.tex}  ($(pdfinfo "${e%.tex}.pdf" | awk '/^Pages/{print $2}') pages)"
 done)
# 組んだときに、zip の中のファイルが読まれ、個人の texmf のものが読まれていないこと
for d in "${docs[@]}"; do
  if grep -q -e "$HOME/Library/texmf" -e "$HOME/texmf" "$work/$d.fls"; then
    echo "FAIL  $d read files from the personal texmf:"; grep -e "$HOME/Library/texmf" -e "$HOME/texmf" "$work/$d.fls" | sort -u; exit 1
  fi
  cp "$work/$d.pdf" "$pkg/"
done

# 6. CTAN の決まりに合っているか
fail=0
if find "$pkg" -name '.*' | grep .; then echo "FAIL  hidden files (above)"; fail=1; fi
if find "$pkg" -type f | grep -E '\.(aux|log|toc|out|nav|snm|vrb|fls|fdb_latexmk|synctex\.gz|bbl|blg|bak|swp)$|~$'; then
  echo "FAIL  temporary files (above)"; fail=1; fi
if find "$pkg" | LC_ALL=C grep -E '[^A-Za-z0-9._/-]'; then echo "FAIL  file names with spaces or non-ASCII (above)"; fail=1; fi
if find "$pkg" -empty | grep .; then echo "FAIL  empty files or folders (above)"; fail=1; fi
if grep -rIl $'\r' "$pkg"; then echo "FAIL  CRLF line endings (above)"; fail=1; fi
if grep -rIn -e 'codex[ ]exec' -e 'Codex CLI' -e 'dev/codex' -e 'generated[_]images' -e 'research/' \
     -e 'DECISIONS' -e '<!-- dev' -e '/Users/' -e "$HOME" "$pkg"; then
  echo "FAIL  dev-only text in the package (above)"; fail=1; fi
if find "$pkg" -type f | grep -E 'craft|raden|kiriko'; then echo "FAIL  files of look=raden/kiriko (above)"; fail=1; fi
if grep -rInE 'raden|kiriko|<!-- looks' "$pkg"; then echo "FAIL  text about look=raden/kiriko (above)"; fail=1; fi
# 版と日付が README・CHANGELOG・sty でそろっていること
ver=$(sed -n 's/^- \*\*Version\*\*: //p' "$pkg/README.md"); date=$(sed -n 's/^- \*\*Date\*\*: //p' "$pkg/README.md")
grep -q "^## $ver — $date" "$pkg/CHANGELOG.md" || { echo "FAIL  CHANGELOG has no entry for $ver — $date"; fail=1; }
for f in "$pkg"/*.sty; do
  grep -q -e "{$date}{$ver}" -e "\[${date//-//} v$ver " "$f" || { echo "FAIL  $(basename "$f"): not $ver ($date)"; fail=1; }
done
for f in "$pkg"/*.sty "$pkg"/*.lua; do
  grep -q "saiku v$ver ($date)" "$f" || { echo "FAIL  $(basename "$f"): header is not v$ver ($date)"; fail=1; }
done
[ $fail -eq 0 ] || exit 1

# 7. zip（Info-ZIP。読める権限にして、macOS の拡張属性は入れない）
find "$pkg" -type d -exec chmod 755 {} +; find "$pkg" -type f -exec chmod 644 {} +
(cd "$out" && zip -qrX beamertheme-saiku.zip beamertheme-saiku)
top=$(unzip -Z1 "$out/beamertheme-saiku.zip" | cut -d/ -f1 | sort -u)
[[ "$top" == beamertheme-saiku ]] || { echo "FAIL  top-level folders in the zip: $top"; exit 1; }
echo "OK    build/ctan/beamertheme-saiku.zip  ($(unzip -Z1 "$out/beamertheme-saiku.zip" | grep -vc '/$') files, $(du -h "$out/beamertheme-saiku.zip" | cut -f1), version $ver, $date)"
