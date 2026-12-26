#!/usr/bin/env bash
# 余白・揃え・上下の釣り合いの検査。
#  1. tests/layout-measure.tex（valign=middle、本文端の空きの除去、段の頭の箱、図とキャプション、影）
#  2. examples/guide.tex（表紙・章の扉・結びの黒地のページは除く）
#  3. tests/ivory-photopage.tex（ivory の絵を主にしたページ。作例では使わないので、ここで組んで位置を見る）
#  4. tests/ivory-fullpage.tex（全面に描く型 hero・talk・章の扉が、フレームの縦位置によらず同じ位置に来るか。#24）
#  5. 本文の右の余白にはみ出した図を、tools/layout-check.py が FAIL にするか
#  6. examples/guide-en.tex（guide の英語版。font/script=latin）。警告と、書体に無い字が 0 件であること
#  7. saikubench の塗り（\win・\rival）が、上下の罫線や囲みの線から同じだけ離れているか
# 1・2・6 は tools/layout-check.py が ALL PASS を返すこと。3・4 は KKTEST の fail=0。
# 2・6 は 150 dpi で測る（既定の 96 では、細い線の下端が地に埋もれて、位置が数単位ずれる）。
set -uo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
export TEXINPUTS="$root/tex//:$root/tests//:${TEXINPUTS:-}"
fail=0
tmp="$root/build/tests"; mkdir -p "$tmp"
echo "== 1. layout-measure"
( cd "$tmp" && lualatex -interaction=nonstopmode -halt-on-error "$root/tests/layout-measure.tex" >/dev/null 2>&1 ) \
  || { echo "FAIL layout-measure does not build"; exit 1; }
python3 "$root/tools/layout-check.py" "$tmp/layout-measure.pdf" || fail=1
echo "== 2. guide"
bash "$root/tools/build.sh" "$root/examples/guide.tex" >/dev/null 2>&1 || { echo "FAIL guide does not build"; exit 1; }
python3 "$root/tools/layout-check.py" "$root/build/guide.pdf" --skip 1,3,11,17,25,30,34 --dpi 150 || fail=1
echo "== 3. ivory-photopage"
( cd "$tmp" && for i in 1 2; do lualatex -interaction=nonstopmode -halt-on-error "$root/tests/ivory-photopage.tex" >/dev/null 2>&1 || exit 1; done ) \
  || { echo "FAIL ivory-photopage does not build"; exit 1; }
summary=$(grep -h "^KKTEST SUMMARY" "$tmp/ivory-photopage.log")
grep -h "^KKTEST FAIL" "$tmp/ivory-photopage.log" | sed 's/^KKTEST //'
echo "${summary#KKTEST }"
[[ "$summary" == *"fail=0"* ]] || fail=1
echo "== 4. ivory-fullpage"
( cd "$tmp" && for i in 1 2; do lualatex -interaction=nonstopmode -halt-on-error "$root/tests/ivory-fullpage.tex" >/dev/null 2>&1 || exit 1; done ) \
  || { echo "FAIL ivory-fullpage does not build"; exit 1; }
summary=$(grep -h "^KKTEST SUMMARY" "$tmp/ivory-fullpage.log")
grep -h "^KKTEST FAIL" "$tmp/ivory-fullpage.log" | sed 's/^KKTEST //'
echo "${summary#KKTEST }"
[[ "$summary" == *"fail=0"* ]] || fail=1
echo "== 5. ink past the right margin"
cat > "$tmp/layout-overflow.tex" <<'TEX'
\documentclass{beamer}
\usepackage{saiku}
\saikusetup{geometry/paper=16:9, look=ivory}
\begin{document}
\begin{frame}{はみ出す図}
  \noindent\rule{\dimexpr\textwidth+40\saikuunit\relax}{100\saikuunit}
\end{frame}
\end{document}
TEX
( cd "$tmp" && lualatex -interaction=nonstopmode -halt-on-error layout-overflow.tex >/dev/null 2>&1 ) \
  || { echo "FAIL layout-overflow does not build"; exit 1; }
out=$(python3 "$root/tools/layout-check.py" "$tmp/layout-overflow.pdf")  # FAIL を返すのが正しい
if grep -q "margin: .*past the text area" <<<"$out"; then
  echo "PASS overflow past the right margin is reported"
else
  echo "FAIL overflow past the right margin is not reported"; fail=1
fi
echo "== 6. guide-en"
bash "$root/tools/build.sh" "$root/examples/guide-en.tex" >/dev/null 2>&1 || { echo "FAIL guide-en does not build"; exit 1; }
warn=$(grep -c "Warning" "$root/build/guide-en.log")
missing=$(grep -c "Missing character" "$root/build/guide-en.log")
[[ "$warn" == 0 ]] && echo "PASS guide-en: 0 warnings" || { echo "FAIL guide-en: $warn warnings"; fail=1; }
[[ "$missing" == 0 ]] && echo "PASS guide-en: no missing characters" || { echo "FAIL guide-en: $missing missing characters"; fail=1; }
python3 "$root/tools/layout-check.py" "$root/build/guide-en.pdf" --skip 1,3,11,17,25,30,34 --dpi 150 || fail=1
echo "== 7. saikubench fills"
if command -v mutool >/dev/null; then
  cat > "$tmp/layout-bench.tex" <<'TEX'
\documentclass{beamer}
\usepackage{saiku}
\saikusetup{geometry/paper=16:9, look=ivory}
\newcommand\bench[1]{\begin{saikubench}[hero=#1] 条件 & 斜め & まっすぐ \\ 残量 & \win 5.6 mL & 7.7 mL \\
  時間が長くかかった場合の値 & 41 s & \rival 52 s \\ 洗剤 & \win 速い & 2 g \\ \end{saikubench}}
\begin{document}
\begin{frame}{表}\bench{2}\end{frame}
\begin{frame}{表}\begin{columns}[T]\begin{column}{390\saikuunit}\small\bench{2}\end{column}
  \begin{column}{390\saikuunit}\saikufontsize{30}[1.6]\bench{none}\end{column}\end{columns}\end{frame}
\end{document}
TEX
  ( cd "$tmp" && lualatex -interaction=nonstopmode -halt-on-error layout-bench.tex >/dev/null 2>&1 \
      && mutool trace layout-bench.pdf > layout-bench.trace 2>/dev/null ) \
    || { echo "FAIL layout-bench does not build"; exit 1; }
  python3 - "$tmp/layout-bench.trace" <<'PY' || fail=1
import re, sys
bad = seen = 0
for no, page in enumerate(re.split(r'<page ', open(sys.argv[1]).read())[1:], 1):
    unit = float(re.search(r'mediabox="\S+ \S+ \S+ (\S+)"', page).group(1)) / 540
    fills, rules, frames = [], [], []
    for kind, attr, body in re.findall(r'<(fill|stroke)_path ([^>]*)>(.*?)</\1_path>', page, re.S):
        a, b, c, d, e, f = map(float, re.search(r'transform="([^"]*)"', attr).group(1).split())
        pts = [(a*float(x) + e, d*float(y) + f) for x, y in re.findall(r'\bx\d?="(\S+?)" y\d?="(\S+?)"', body)]
        w = float((re.search(r'linewidth="(\S+?)"', attr) or [0, 0])[1]) / 2 / unit
        x0, x1 = min(p[0] for p in pts) / unit, max(p[0] for p in pts) / unit
        y0, y1 = min(p[1] for p in pts) / unit, max(p[1] for p in pts) / unit
        if y1 - y0 < 2 and x1 - x0 > 60: rules.append((x0, y0 - w, x1, y1 + w))
        elif kind == 'fill' and 15 < y1 - y0 < 100 and x1 - x0 < 400: fills.append((x0, y0, x1, y1))
        elif kind == 'stroke' and y1 - y0 > 60: frames.append((x0 + w, y0 + w, x1 - w, y1 - w))
    for x0, y0, x1, y1 in fills:
        up = [y0 - r[3] for r in rules if r[0] < x0 and r[2] > x1 and r[3] < y0]
        down = [r[1] - y1 for r in rules if r[0] < x0 and r[2] > x1 and r[1] > y1]
        for r in frames:
            if r[0] < x0 and r[2] > x1: up.append(y0 - r[1]); down.append(r[3] - y1)
        if not up or not down: continue  # 囲みのない表の最後の行には、下の線がない
        seen += 1
        if abs(min(up) - min(down)) > .1:
            bad += 1; print(f'FAIL page {no}: the fill is {min(up):.2f} below the line above and {min(down):.2f} above the next')
print('FAIL no fill was found' if seen < 6 else f'{"FAIL" if bad else "PASS"} {seen} fills sit midway between the lines')
sys.exit(bool(bad) or seen < 6)
PY
else
  echo "SKIP saikubench fills (mutool is not installed)"
fi
[ $fail = 0 ] && echo "ALL PASS" || echo "SOME FAILED"
exit $fail
