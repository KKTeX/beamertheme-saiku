#!/usr/bin/env bash
# font の検査。
#  1. tests/font-measure.tex を組み、各役割の実フォント名と文字サイズ・行送りを照合する
#  2. 文字サイズが用紙の大きさに追随するかを確かめる
#  3. 書体の設定（text / 一部だけの上書き / preset=none / texconf2026）を PDF の埋め込みフォントで確かめる
#  4. 誤った使い方がエラーになるかを確かめる
#  5. tests/font-commands.tex を組み、利用者が作る書体の命令（\saikuNewFontFamily・\saikuweight・
#     生の fontspec 命令など）を照合する
#  6. \saikufontsize{<値>/<行送り>} を TikZ・tblr のオプションの中で使えるか
#  7. \saikufontsize に値と行送りをマクロで渡したとき、展開してから読むか
#  8. font/script=latin で、引用符・ダッシュ・… などを欧文の書体で組むか（ja は luatexja の既定のまま、
#     1枚だけの saiku={font/script=…}、利用者が自分で書いた \ltjsetparameter を変えないこと）
#  9. look=ivory の書体が font/script に従い、利用者が書き直した書体を残すか
set -uo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
export TEXINPUTS="$root/tex//:$root/tests//:${TEXINPUTS:-}"
export max_print_line=10000
fail=0
tmp="$root/build/tests"; mkdir -p "$tmp"

# $1=名前 $2=プリアンブルの追加 $3=フレームの中身。組めたら 0
mkdoc() {
  printf '%s\n' "\\documentclass{beamer}" "\\usepackage{saiku}" "$2" \
    "\\makeatletter\\newcommand\\reportsize{\\typeout{KKSIZE \\f@size}}\\makeatother" \
    "\\begin{document}\\begin{frame}$3\\end{frame}\\end{document}" > "$tmp/font-$1.tex"
  (cd "$tmp" && lualatex -interaction=nonstopmode -halt-on-error "font-$1.tex" >/dev/null 2>&1)
}
fonts_of() { pdffonts "$tmp/font-$1.pdf" | tail -n +3 | awk '{sub(/^[A-Z]+\+/, "", $1); print $1}' | sort -u | tr '\n' ' '; }
# $1=名前 $2=期待する（空白区切り）$3=あってはならない（空白区切り）
check_fonts() {
  local got; got=" $(fonts_of "$1")"
  local ok=1 f
  for f in $2; do [[ "$got" == *" $f "* ]] || ok=0; done
  for f in $3; do [[ "$got" == *" $f "* ]] && ok=0; done
  if [[ $ok -eq 1 ]]; then echo "PASS $1: $got"; else echo "FAIL $1: got$got (want: $2 / not: ${3:--})"; fail=1; fi
}

echo "== 1. roles and sizes (tests/font-measure.tex)"
if bash "$root/tools/build.sh" "$root/tests/font-measure.tex" >/dev/null; then
  grep -h "^KKTEST" "$root/build/font-measure.log" | sed 's/^KKTEST //' | grep -v "^PASS\|^SUMMARY" || true
  summary=$(grep -h "^KKTEST SUMMARY" "$root/build/font-measure.log")
  echo "${summary#KKTEST }"
  [[ "$summary" == *"fail=0"* ]] || fail=1
else
  echo "FAIL build (build/font-measure.log)"; fail=1
fi

echo "== 2. sizes follow the paper"
check_size() {  # $1=名前 $2=paper $3=期待する \normalsize（pt）
  mkdoc "size-$1" "\\saikusetup{geometry/paper={$2}}" \
    "\\reportsize x" || { echo "FAIL $1: build error"; fail=1; return; }
  local got; got=$(grep -h "^KKSIZE" "$tmp/font-size-$1.log" | awk '{print $2}')
  if python3 -c "import sys;sys.exit(0 if abs(float('$got')-$3)<0.01 else 1)"; then
    echo "PASS $1: paper=$2 -> normalsize ${got}pt"
  else
    echo "FAIL $1: paper=$2 -> normalsize ${got}pt (expected $3)"; fail=1
  fi
}
check_size ratio169 "16:9"       "$(python3 -c "print(22*160/25.4*72.27/960)")"
check_size ppt      "powerpoint" "$(python3 -c "print(22*72.27/72)")"
check_size big      "1920,1080"  "$(python3 -c "print(44*72.27/72)")"

echo "== 3. typeface settings"
mkdoc serif "\\saikusetup{font/text=serif}" "本文 Body" \
  && check_fonts serif "SourceSerif4-Regular HaranoAjiMincho-Regular" "SourceSans3-Regular HaranoAjiGothic-Regular" \
  || { echo "FAIL serif: build error"; fail=1; }
mkdoc partial "\\saikusetup{font/sans={latin=SourceCodePro-Regular.otf}}" "本文 Body" \
  && check_fonts partial "SourceCodePro-Regular HaranoAjiGothic-Regular" "SourceSans3-Regular" \
  || { echo "FAIL partial: build error"; fail=1; }
mkdoc ja-only "\\saikusetup{font/sans={ja=HaranoAjiMincho-Regular.otf}}" "本文 Body" \
  && check_fonts ja-only "SourceSans3-Regular HaranoAjiMincho-Regular" "HaranoAjiGothic-Regular" \
  || { echo "FAIL ja-only: build error"; fail=1; }
mkdoc none "\\saikusetup{font/preset=none}" "本文 Body \$x^2\$" \
  && check_fonts none "" "SourceSans3-Regular LatinModernMath-Regular" \
  || { echo "FAIL none: build error"; fail=1; }
if grep -q "^Package: unicode-math" "$tmp/font-none.log" 2>/dev/null; then
  echo "FAIL none: unicode-math was loaded"; fail=1
else
  echo "PASS none: unicode-math not loaded"
fi
mkdoc math "\\saikusetup{font/math=STIXTwoMath-Regular.otf}" "\$x^2\$" \
  && check_fonts math "STIXTwoMath-Regular" "LatinModernMath-Regular" \
  || { echo "FAIL math: build error"; fail=1; }
if luaotfload-tool --find="Instrument Sans" >/dev/null 2>&1 && luaotfload-tool --find="Noto Sans JP" >/dev/null 2>&1 \
   && luaotfload-tool --find="JetBrains Mono" >/dev/null 2>&1; then
  mkdoc texconf "\\saikusetup{font/preset=texconf2026}" \
    "本文 Body {\\bfseries 太字 Bold} {\\ttfamily mono} {\\saikufamily{display}見出し Display}" \
    && check_fonts texconf "InstrumentSans-Regular InstrumentSans-Bold NotoSansJP-Regular NotoSansJP-Bold JetBrainsMono-Regular SourceSerif4-Regular NotoSansJP-Light" "SourceSans3-Regular" \
    || { echo "FAIL texconf: build error"; fail=1; }
else
  echo "SKIP texconf: Instrument Sans / Noto Sans JP / JetBrains Mono not installed"
fi

echo "== 4. errors"
check_error() {  # $1=名前 $2=プリアンブル $3=フレームの中身 $4=期待するメッセージ
  mkdoc "err-$1" "$2" "$3"
  if grep -q "$4" "$tmp/font-err-$1.log"; then echo "PASS $1: \"$4\""; else echo "FAIL $1: no \"$4\""; fail=1; fi
}
check_error body-typeface "" "\\saikusetup{font/serif={latin=X}}x" "font/serif can only be set in the preamble"
check_error body-preset   "" "\\saikusetup{font/preset=none}x"      "font/preset can only be set in the preamble"
check_error unknown-role  "" "\\saikufamily{nosuch}x"                     "Unknown font role 'nosuch'"
check_error unknown-size  "\\saikusetup{font/sizes={giant=3}}" "x"  "Unknown size name 'giant'"
check_error unknown-key   "\\saikusetup{font/colour=red}" "x"       "Unknown key 'font/colour'"

check_error new-twice   "\\saikuNewFontFamily\\foo{ja=HaranoAjiGothic-Light.otf}\\saikuNewFontFamily\\foo{ja=HaranoAjiGothic-Bold.otf}" "x" "Command \\\\foo is already defined"
check_error new-existing "\\saikuNewFontFamily\\textbf{ja=HaranoAjiGothic-Light.otf}" "x" "Command \\\\textbf is already defined"
check_error renew-missing "\\saikuRenewFontFamily\\nosuch{ja=HaranoAjiGothic-Light.otf}" "x" "Command \\\\nosuch is not defined"
check_error reserved     "\\saikuNewFontFamily\\sans{ja=HaranoAjiGothic-Light.otf}" "x" "role name 'sans'"
check_error family-body  "" "\\saikuNewFontFamily\\foo{ja=HaranoAjiGothic-Light.otf}x" "only be used in the preamble"
check_error weight-bare  "\\saikusetup{font/sans={weights={light}}}" "x" "Weight 'light' in 'weights' needs fonts"

echo "== 5. user font commands (tests/font-commands.tex)"
if bash "$root/tools/build.sh" "$root/tests/font-commands.tex" >/dev/null; then
  grep -h "^KKTEST" "$root/build/font-commands.log" | sed 's/^KKTEST //' | grep -v "^PASS\|^SUMMARY" || true
  summary=$(grep -h "^KKTEST SUMMARY" "$root/build/font-commands.log")
  echo "${summary#KKTEST }"
  [[ "$summary" == *"fail=0"* ]] || fail=1
else
  echo "FAIL build (build/font-commands.log)"; fail=1
fi
mkdoc keep-family "\\saikuNewFontFamily\\headfont{latin=SourceSerif4-Regular.otf}\\saikusetup{font/preset=none}" "{\\headfont Head}" \
  && check_fonts keep-family "SourceSerif4-Regular" "" \
  || { echo "FAIL keep-family: build error"; fail=1; }
mkdoc user-math "\\usepackage{unicode-math}\\setmathfont{STIXTwoMath-Regular.otf}" "\$x^2\$" \
  && check_fonts user-math "STIXTwoMath-Regular" "LatinModernMath-Regular" \
  || { echo "FAIL user-math: build error"; fail=1; }
mkdoc math-range "\\saikusetup{font/math=FiraMath-Regular.otf}\\setmathfont{STIXTwoMath-Regular.otf}[range=\\mathscr]" "\$x+\\mathscr{A}\$" \
  && check_fonts math-range "FiraMath-Regular STIXTwoMath-Regular" "LatinModernMath-Regular" \
  || { echo "FAIL math-range: build error"; fail=1; }

echo "== 6. \\saikufontsize{<size>/<leading>} inside option lists (TikZ, tblr)"
# どれも \saikufontsize{20}[1.2] と同じ文字サイズと行送りになること。
# 寸法の式（\dimexpr 40pt/4）は / で分けずに寸法として読むこと
mkdoc slash "\\usepackage{tabularray}\\makeatletter\\newcommand\\rep[1]{\\typeout{KKFS #1 \\f@size/\\the\\baselineskip}}\\makeatother" \
  "{\\saikufontsize{20}[1.2]\\rep{ref}}{\\saikufontsize{20/1.2}\\rep{slash}}{\\saikufontsize{20/2}[1.2]\\rep{bracket-wins}}
   \\tikz\\node[font=\\sffamily\\saikufontsize{20/1.2}]{\\rep{tikz-font}x};
   \\tikz\\node[font=\\sffamily, saiku font size=20/1.2]{\\rep{tikz-key}x};
   \\begin{tblr}{colspec={Q[l, font=\\saikufontsize{20/1.2}]}} \\rep{tblr}x \\\\ \\end{tblr}
   {\\saikufontsize{\\dimexpr 40pt/4\\relax}[1]\\rep{dimexpr}}" \
  || { echo "FAIL slash: build error"; fail=1; }
if [[ -f "$tmp/font-slash.log" ]]; then
  ref=$(awk '$1=="KKFS" && $2=="ref"{print $3; exit}' "$tmp/font-slash.log")
  for k in slash bracket-wins tikz-font tikz-key tblr; do
    got=$(awk -v k="$k" '$1=="KKFS" && $2==k{print $3; exit}' "$tmp/font-slash.log")
    [[ -n "$ref" && "$got" == "$ref" ]] && echo "PASS $k: $got" || { echo "FAIL $k: $got (expected $ref)"; fail=1; }
  done
  got=$(awk '$1=="KKFS" && $2=="dimexpr"{print $3; exit}' "$tmp/font-slash.log")
  [[ "$got" == "10/10.0pt" ]] && echo "PASS dimexpr: $got" || { echo "FAIL dimexpr: $got (expected 10/10.0pt)"; fail=1; }
fi

echo "== 7. \\saikufontsize with values in macros"
# 値と行送りをマクロで渡しても、展開してから読む。どれも \saikufontsize{20}[1.2] と同じになること。
# 寸法のレジスタ（\mylen）と単位付きの値を持つマクロ（\mypt）は寸法として読むこと
mkdoc macro "\\usepackage{tabularray}\\makeatletter\\newcommand\\rep[1]{\\typeout{KKFM #1 \\f@size/\\the\\baselineskip}}\\makeatother
\\def\\mysize{20}\\def\\mylead{1.2}\\def\\mypair{20/1.2}\\def\\mypt{10pt}\\newlength\\mylen\\setlength\\mylen{10pt}" \
  "{\\saikufontsize{20}[1.2]\\rep{ref}}
   {\\saikufontsize{\\mysize}[\\mylead]\\rep{size-and-leading}}
   {\\saikufontsize{\\mypair}\\rep{pair}}
   {\\saikufontsize{\\mysize/\\mylead}\\rep{slash}}
   {\\saikufontsize{\\mysize/2}[\\mylead]\\rep{bracket-wins}}
   \\tikz\\node[font=\\sffamily\\saikufontsize{\\mypair}]{\\rep{tikz-font}x};
   \\tikz\\node[font=\\sffamily, saiku font size=\\mypair]{\\rep{tikz-key}x};
   \\tikz\\node[font=\\sffamily, saiku font size=\\mysize/\\mylead]{\\rep{tikz-key-slash}x};
   \\foreach \\s in {20}{\\tikz\\node[saiku font size=\\s/1.2]{\\rep{tikz-foreach}x};}
   \\begin{tblr}{colspec={Q[l, font=\\saikufontsize{\\mypair}]}} \\rep{tblr}x \\\\ \\end{tblr}
   {\\saikufontsize{\\mylen}[1]\\rep{register}}
   {\\saikufontsize{\\mypt}[1]\\rep{unit-macro}}" \
  || { echo "FAIL macro: build error ($tmp/font-macro.log)"; fail=1; }
if [[ -f "$tmp/font-macro.log" ]]; then
  ref=$(awk '$1=="KKFM" && $2=="ref"{print $3; exit}' "$tmp/font-macro.log")
  for k in size-and-leading pair slash bracket-wins tikz-font tikz-key tikz-key-slash tikz-foreach tblr; do
    got=$(awk -v k="$k" '$1=="KKFM" && $2==k{print $3; exit}' "$tmp/font-macro.log")
    [[ -n "$ref" && "$got" == "$ref" ]] && echo "PASS macro $k: $got" || { echo "FAIL macro $k: $got (expected $ref)"; fail=1; }
  done
  for k in register unit-macro; do
    got=$(awk -v k="$k" '$1=="KKFM" && $2==k{print $3; exit}' "$tmp/font-macro.log")
    [[ "$got" == "10/10.0pt" ]] && echo "PASS macro $k: $got" || { echo "FAIL macro $k: $got (expected 10/10.0pt)"; fail=1; }
  done
fi

echo "== 8. font/script: which characters luatexja sets as Japanese"
# script=latin では、引用符・ダッシュ・…・•・€ を欧文の書体で組み、和文の書体を使わない。
# かな・漢字は和文の書体のまま。script=ja（既定）は luatexja の既定のまま（これらを和文の書体で組む）
punct="Claude’s “quotes” — dash – en … ellipsis • € ™"
mkdoc script-latin "\\saikusetup{font/script=latin}" "$punct" \
  && check_fonts script-latin "SourceSans3-Regular" "HaranoAjiGothic-Regular" \
  || { echo "FAIL script-latin: build error"; fail=1; }
mkdoc script-latin-ja "\\saikusetup{font/script=latin}" "$punct 和文の語" \
  && check_fonts script-latin-ja "SourceSans3-Regular HaranoAjiGothic-Regular" "" \
  || { echo "FAIL script-latin-ja: build error"; fail=1; }
mkdoc script-ja "" "$punct" \
  && check_fonts script-ja "SourceSans3-Regular HaranoAjiGothic-Regular" "" \
  || { echo "FAIL script-ja: build error"; fail=1; }
# 1枚だけ latin（saiku={font/script=latin}）にして、次の枚で ja に戻るか。ページごとの書体で見る
printf '%s\n' "\\documentclass{beamer}" "\\usepackage{saiku}" "\\begin{document}" \
  "\\begin{frame}[saiku={font/script=latin}]$punct\\end{frame}" \
  "\\begin{frame}$punct\\end{frame}" \
  "\\saikusetup{font/script=latin}" \
  "\\begin{frame}$punct\\end{frame}" \
  "\\begin{frame}[saiku={font/size=22}]$punct\\end{frame}" \
  "\\end{document}" > "$tmp/font-script-frame.tex"
if (cd "$tmp" && lualatex -interaction=nonstopmode -halt-on-error font-script-frame.tex >/dev/null 2>&1); then
  for spec in "1:latin" "2:ja" "3:latin" "4:latin"; do
    p=${spec%%:*}; want=${spec#*:}
    got=$(pdffonts -f "$p" -l "$p" "$tmp/font-script-frame.pdf" | tail -n +3 | grep -c "HaranoAjiGothic")
    if [[ "$want" == latin && "$got" == 0 ]] || [[ "$want" == ja && "$got" != 0 ]]; then
      echo "PASS script per frame: page $p is $want"
    else
      echo "FAIL script per frame: page $p should be $want (HaranoAjiGothic on the page: $got)"; fail=1
    fi
  done
else
  echo "FAIL script-frame: build error ($tmp/font-script-frame.log)"; fail=1
fi
# 利用者が自分で書いた \ltjsetparameter{jacharrange=…} は、script を書かない \saikusetup では変えない
mkdoc script-raw "\\ltjsetparameter{jacharrange={-9}}\\saikusetup{font/size=22}" "Claude’s “quotes” — x" \
  && check_fonts script-raw "SourceSans3-Regular" "HaranoAjiGothic-Regular" \
  || { echo "FAIL script-raw: build error"; fail=1; }
check_error script-value "\\saikusetup{font/script=greek}" "x" "font/script"
# ja に戻しても字が出ない（プリアンブルで戻すと Missing \begin{document} で止まる、本文で戻すと字が出る）
mkdoc script-back "\\saikusetup{font/script=latin}\\saikusetup{font/script=ja}" "Claude’s x\\saikusetup{font/script=latin}\\saikusetup{font/script=ja}" \
  && check_fonts script-back "SourceSans3-Regular HaranoAjiGothic-Regular" "" \
  || { echo "FAIL script-back: build error ($tmp/font-script-back.log)"; fail=1; }
if [[ -f "$tmp/font-script-back.pdf" ]]; then
  got=$(pdftotext "$tmp/font-script-back.pdf" - | tr -d ' \n\f')
  [[ "$got" == "Claude’sx" ]] && echo "PASS script-back: no stray text" || { echo "FAIL script-back: text '$got'"; fail=1; }
fi

echo "== 9. look=ivory: fonts follow font/script (font/by-script)"
# 和文（既定）は Noto Sans JP（本文 Regular・見出し Medium・強調 Bold）、script=latin は Heuristica と Instrument Sans。利用者が書き直した書体は、
# script を替えても残る。Instrument Sans と Noto Sans JP が無ければ飛ばす
if luaotfload-tool --find="NotoSansJP-Medium" >/dev/null 2>&1 && luaotfload-tool --find="InstrumentSans-Regular" >/dev/null 2>&1; then
  mix='本文の 27\% と Body {\bfseries 強調 47 ms} {\rmfamily\saikuweight{medium}見出し 3 Head}'
  skips='\makeatletter\typeout{KKSKIP \ltjgetparameter{kanjiskip}}\makeatother'
  ivory='\saikusetup{look=ivory}'; user='\saikusetup{font/serif={ja=HaranoAjiMincho-Regular.otf}}'
  latin='\saikusetup{font/script=latin}'
  mkdoc ivory-ja      "$ivory" "$mix$skips" &
  mkdoc ivory-latin   "\\saikusetup{look=ivory, font={script=latin}}" "Body {\\bfseries Bold} {\\sffamily Sans}$skips" &
  mkdoc ivory-first   "\\saikusetup{font={script=latin}, look=ivory}" "Body {\\bfseries Bold} {\\sffamily Sans}" &
  mkdoc ivory-back    "$ivory$latin\\saikusetup{font/script=ja}" "$mix" &
  wait
  mkdoc ivory-user    "$ivory$user$latin" "Body 本文 {\\sffamily Sans} {\\rmfamily\\saikuweight{medium}見出し Head}" &
  mkdoc ivory-preset  "$ivory\\saikusetup{font/preset=source}$latin" "Body 本文" &
  mkdoc ivory-mincho  "\\saikusetup{look=ivory, font={serif={latin=Heuristica, ja=HaranoAjiMincho}}}" "$mix" &
  mkdoc ivory-skip    "$ivory\\ltjsetparameter{kanjiskip=1pt}" "$mix$skips" &
  wait
  check_fonts ivory-ja     "NotoSansJP-Regular NotoSansJP-Medium NotoSansJP-Bold" "Heuristica-Regular InstrumentSans-Regular InstrumentSans-SemiBold HaranoAjiMincho-Regular"
  check_fonts ivory-latin  "Heuristica-Regular Heuristica-Bold InstrumentSans-Regular" "NotoSansJP-Regular"
  check_fonts ivory-first  "Heuristica-Regular Heuristica-Bold InstrumentSans-Regular" "NotoSansJP-Regular"
  check_fonts ivory-back   "NotoSansJP-Regular NotoSansJP-Medium NotoSansJP-Bold" "Heuristica-Regular"
  check_fonts ivory-user   "Heuristica-Regular HaranoAjiMincho-Regular InstrumentSans-Regular" "NotoSansJP-Regular"
  check_fonts ivory-mincho "Heuristica-Regular HaranoAjiMincho-Regular" "NotoSansJP-Regular"
  check_fonts ivory-preset "SourceSans3-Regular HaranoAjiGothic-Regular" "Heuristica-Regular NotoSansJP-Regular"
  # 和文の間: ja では字間の表の値（\maxdimen）、利用者が書いた値はそのまま、latin では luatexja の既定
  for spec in "ivory-ja:16383.99998pt" "ivory-skip:1.0pt" "ivory-latin:0.0pt plus 0.4pt minus 0.5pt"; do
    n=${spec%%:*}; want=${spec#*:}; got=$(sed -n 's/^KKSKIP //p' "$tmp/font-$n.log" | head -1)
    [[ "$got" == "$want" ]] && echo "PASS kanjiskip $n: $got" || { echo "FAIL kanjiskip $n: $got (expected $want)"; fail=1; }
  done
  # 地の文の数字が、PDF の文字情報でも半角のままか（全角で記録されると検索・コピーで見つからない）
  got=$(pdftotext "$tmp/font-ivory-ja.pdf" - | grep -c "27%")
  [[ "$got" -ge 1 ]] && echo "PASS ivory-ja: digits copy as 27%" || { echo "FAIL ivory-ja: digits do not copy as 27%"; fail=1; }
  # 英数字の斜体（Noto Sans JP に斜体はないので傾けて作る）が、立った字に置き換わらないこと
  mkdoc ivory-italic "$ivory" "本文の \\textit{Escherichia coli} と \\textbf{\\textit{47 ms}}"
  if [[ -f "$tmp/font-ivory-italic.pdf" ]] && ! grep -q "Font shape .TU/.*/it' undefined" "$tmp/font-ivory-italic.log"; then
    check_fonts ivory-italic "NotoSansJP-Regular NotoSansJP-Bold" ""
  else
    echo "FAIL ivory-italic: no italic shape"; fail=1
  fi

  echo "== 10. look=ivory: weights (ivory/weight, \\saikuweight, \\saikutextweight)"
  rep='\makeatletter\providecommand\rep[1]{\typeout{KKW #1 \f@family/\f@series\space\k@family/\k@series\space\fontname\font}}\providecommand\pos[1]{\savepos\write-1{KKY #1 \the\lastypos}}\makeatother'
  body='本文 27 {\bfseries 強調 47 ms} \chip{札}\begin{saikubench}条件 & 甲 \\ 乙 & 1 \\ \end{saikubench}'
  light='\saikusetup{look=ivory, ivory={weight=light}}'
  mkdoc w-light  "$light" "\\frametitle{見出し 3}$body" &
  mkdoc w-mixed  "\\saikusetup{look=ivory, ivory={weight={light, title=medium, strong=bold}}}" "\\frametitle{見出し 3}$body" &
  mkdoc w-text   "$ivory" "\\saikutextweight{light}{細 1}\\saikutextweight{demilight}{細 2}\\saikutextweight{regular}{普 3}{\\saikuweight{medium}中 4}\\saikutextweight{bold}{太 5}" &
  mkdoc w-named  "$light" "本文 {\\saikuweight{regular}普 3}{\\saikuweight{bold}太 5}" &
  mkdoc w-frame  "$ivory$rep" "\\rep{before}{\\sffamily\\bfseries\\rep{boldref}}\\end{frame}\\begin{frame}[saiku={ivory/weight=light}]\\rep{in}本文 27 pp. 1--5 {\\sffamily\\bfseries\\saikusetup{ivory={weight=regular}}\\rep{group}強}\\rep{in2}\\end{frame}\\begin{frame}\\rep{after}" &
  wait
  mkdoc w-title  "$ivory$rep" "\\frametitle{見出し}\\pos{plain}x\\end{frame}\\begin{frame}\\frametitle{見\\textbf{出し}}\\pos{textbf}x\\end{frame}\\begin{frame}\\frametitle{見\\saikutextweight{light}{出し}}\\pos{light}x" &
  mkdoc w-raw    "$ivory\\setmainfont{SourceSerif4-Regular.otf}\\setmainjfont{HaranoAjiMincho-Regular.otf}\\saikusetup{ivory={title-size=40}}" "x\\end{frame}\\begin{frame}[saiku={ivory/weight=light}]本文 Body" &
  mkdoc w-user   "\\saikusetup{look=ivory, font={serif={latin=Heuristica, ja=HaranoAjiMincho}}, ivory={weight=light}}" "\\frametitle{見出し}本文 Body {\\sffamily 細い 12}" &
  mkdoc w-latin  "\\saikusetup{look=ivory, font={script=latin}, ivory={weight=light}}" "Body {\\bfseries Bold}" &
  wait
  check_fonts w-light "NotoSansJP-Light NotoSansJP-Regular InstrumentSans-SemiBold" "NotoSansJP-Medium NotoSansJP-Bold"
  check_fonts w-mixed "NotoSansJP-Light NotoSansJP-Regular NotoSansJP-Medium NotoSansJP-Bold" "InstrumentSans-SemiBold"
  check_fonts w-text  "NotoSansJP-Light NotoSansJP-DemiLight NotoSansJP-Regular NotoSansJP-Medium NotoSansJP-Bold" ""
  check_fonts w-named "NotoSansJP-Light NotoSansJP-Regular NotoSansJP-Bold" "InstrumentSans-SemiBold"
  check_fonts w-raw   "SourceSerif4-Regular HaranoAjiMincho-Regular" "NotoSansJP-Light"
  check_fonts w-user  "Heuristica-Regular HaranoAjiMincho-Regular NotoSansJP-Light" "NotoSansJP-Regular"
  check_fonts w-latin "Heuristica-Regular Heuristica-Bold" "NotoSansJP-Light"
  # 1枚だけの変更: そのフレームの中だけ書体が替わり、太字のまま替わり、次のフレームで元に戻る
  fam() { sed -n "s/^KKW $1 //p" "$tmp/font-w-frame.log" | head -1; }
  if [[ -n "$(fam before)" && "$(fam before)" == "$(fam after)" && "$(fam in)" != "$(fam before)" \
        && "$(fam in2)" == "$(fam in)" && "$(fam group)" == "$(fam boldref)" ]]; then
    echo "PASS w-frame: $(fam before) -> $(fam in) -> $(fam after)"
  else
    echo "FAIL w-frame: before=$(fam before) in=$(fam in) group=$(fam group) (want $(fam boldref)) in2=$(fam in2) after=$(fam after)"; fail=1
  fi
  # 1枚だけ替えたページでも、-- が記号に替わること（\setfontfamily には Ligatures=TeX が付かない）
  if pdftotext "$tmp/font-w-frame.pdf" - | grep -q "1–5"; then echo "PASS w-frame: dashes are converted"
  else echo "FAIL w-frame: -- stays as it is"; fail=1; fi
  # 見出しの一部の太さを変えても、本文の位置が動かないこと
  ys=$(sed -n 's/^KKY [a-z]* //p' "$tmp/font-w-title.log" | sort -u | wc -l | tr -d ' ')
  [[ "$ys" == 1 ]] && echo "PASS w-title: the body stays in place" || { echo "FAIL w-title: $(grep '^KKY' "$tmp/font-w-title.log" | tr '\n' ' ')"; fail=1; }
  check_error w-unknown "\\saikusetup{look=ivory, ivory={weight={title=thin}}}" "x" "Unknown value 'thin' in ivory/weight"
else
  echo "SKIP look=ivory (Instrument Sans or Noto Sans JP is not installed)"
fi

[[ $fail -eq 0 ]] && echo "ALL PASS" || echo "SOME FAILED"
exit $fail
