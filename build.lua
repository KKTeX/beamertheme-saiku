-- l3build の設定（検査だけ）。CTAN に送る zip は tools/make-ctan.sh で作る。
--   l3build check            tests/l3build/*.lvt を LuaLaTeX で組み、記録（*.tlg）と比べる
--   l3build save <名前>       記録を作り直す（中身を確かめてから）
-- look=ivory の検査（ivory.lvt）は Instrument Sans と Noto Sans JP が OS に入っている必要がある。
module = "beamertheme-saiku"

builddir      = "./build/l3build"   -- build/ は tools/build.sh の出力と共用なので、その下に分ける
sourcefiledir = "tex"
sourcefiles   = {"*.sty", "*.lua"}
installfiles  = {"*.sty", "*.lua"}
unpackfiles   = {}
typesetfiles  = {}

testfiledir  = "tests/l3build"
checkengines = {"luatex"}
stdengine    = "luatex"
checkruns    = 1
recordstatus = true
maxprintline = 10000

-- CTAN の登録フォームに入れる内容（tools/make-ctan.sh の build/ctan/beamertheme-saiku.zip と一緒に送る）
uploadconfig = {
  pkg          = "beamertheme-saiku",
  version      = "0.1.0 2026-12-18",
  author       = "Kosei Kawaguchi (a.k.a. KKTeX)",
  uploader     = "Kosei Kawaguchi",
  email        = "p.c.aces1056@gmail.com",
  license      = "mit",
  summary      = "A customizable beamer theme for LuaLaTeX, with every part set by key-value",
  ctanPath     = "/macros/latex/contrib/beamer-contrib/themes/beamertheme-saiku/",
  repository   = "https://github.com/KKTeX/beamertheme-saiku",
  update       = false,
  topic        = {"presentation", "luatex", "japanese"},
  description  = [[
<p>Saiku is a beamer theme for LuaLaTeX in which every part can be replaced.
Load it with <tt>\usetheme{saiku}</tt>. The paper size and margins, typefaces and font sizes, colors, frame titles,
text boxes and code boxes are all set with one key-value command,
<tt>\saikusetup</tt>: in the preamble, between frames, or for a single frame
with the frame option <tt>saiku={...}</tt>.</p>
<p>Lengths are given in units proportional to the paper width, so a deck keeps
its proportions when the paper size changes. Color roles are ordinary xcolor
names that follow light and dark schemes. Frame titles are built from a layout
and named TikZ decorations, boxes are named tcolorbox types, and code boxes are
typeset raw with KKluaverb. Japanese text in headings and boxes breaks only
between phrases.</p>
<p>The look <tt>ivory</tt> is a complete design built on these parts, with
headings, cards, tables, charts, a title page and section doors. It needs the
fonts Instrument Sans and Noto Sans JP. The documentation is a set of slides
in English and Japanese, typeset with the package itself.</p>
  ]],
  announcement = [[
Saiku is a new beamer theme for LuaLaTeX in which every part can be
replaced. The paper size and margins, typefaces and font sizes, colors, frame
titles, text boxes and code boxes are all set with one key-value command,
\saikusetup, for the whole document, for the frames that follow, or for a
single frame. The package also provides a complete look, ivory, and a user
guide in English and Japanese made with the package itself.
  ]],
  note         = [[
Resubmission following Petra Rübe-Pugliese's review. The runtime files,
commands, examples and viewer documentation now use the Saiku name.
Please disregard the earlier uploads. The legacy package is distributed separately.
examples/saiku-crystal.obj is a plain-text Wavefront model, not compiler output.
tools/saikupptx/__init__.py is the Python package initializer.
Saiku requires LuaLaTeX. The look "ivory" and the PDF documentation use two
fonts that are not in TeX Live (Instrument Sans and Noto Sans JP, both under the
SIL Open Font License); the default font preset uses only fonts in TeX Live.
The subdirectory images/ holds the art used by the documentation, and
examples/ holds small example decks. The two documentation PDFs are about
5 MB each because they embed these images.
  ]],
}
