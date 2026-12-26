# Saiku

CTAN package: `beamertheme-saiku`. Load with `\usetheme{saiku}`.

**A customizable beamer theme for LuaLaTeX / カスタム性を最優先にした beamer テーマ（LuaLaTeX 専用）**

- **Version**: 0.1.0
- **Date**: 2026-12-18
- **Author**: Kosei Kawaguchi (a.k.a. KKTeX)
- **License**: MIT
- **Repository**: [https://github.com/KKTeX/beamertheme-saiku](https://github.com/KKTeX/beamertheme-saiku)
- **Support**: p.c.aces1056@gmail.com

---

## Overview / 概要

Saiku (細工) turns beamer into a set of parts that can each be replaced. The paper
size and margins, typefaces and font sizes, colors, frame titles, text boxes and
code boxes are all set with one key-value command, `\saikusetup`. A setting
can be written in the preamble (the whole document), between frames (the frames
that follow), or as the frame option `saiku={...}` (that frame only).

Lengths are given in units proportional to the paper width (1 unit = paper width
/ 960 by default), so a deck keeps its proportions when the paper size changes.
Color roles (`ink`, `surface`, `panel`, `accent`, ...) are ordinary xcolor names
and follow light and dark schemes. Frame titles are built from a layout and named
TikZ decorations, boxes are named tcolorbox types, and code boxes are typeset raw
with KKluaverb. Japanese text in headings and boxes breaks only between phrases.

`look=ivory` is a complete look built on these parts: headings, cards, tables,
bar and line charts, a title page and section doors.

Saiku（細工）は、beamer の用紙・余白・書体・文字サイズ・色・見出し・箱・コードの枠を、
`\saikusetup` の key=value で差し替えられるようにするパッケージです。設定はプリアンブル
（文書全体）、フレームの間（以降のフレーム）、フレームオプション `saiku={...}`（その1枚だけ）
の3段階で書けます。`look=ivory` は、これらの部品で組んだ見た目の一揃えです。

## Usage

```latex
\documentclass{beamer}
\usetheme{saiku}
\saikusetup{
  geometry = { paper = 16:9, margin = {left=56, right=56} },
  font     = { preset = source, size = 22 },
  color    = { palette = texconf2026, scheme = light },
}
\begin{document}
\begin{frame}{Heading}
  Body
\end{frame}
\begin{frame}[saiku={color/scheme=dark}]{Only this frame is dark}
  Body
\end{frame}
\end{document}
```

With a look:

```latex
\documentclass{beamer}
\usetheme{saiku}
\saikusetup{geometry/paper=16:9, look=ivory}
```

Compile with LuaLaTeX (`lualatex deck.tex` or `latexmk -lualatex deck.tex`).

For transitions and animated objects, see `examples/animation-demo.tex` and
`examples/motion-demo.tex`. Standard PDF readers show the slide content.
The optional player in `viewer/` also plays the object animations. See
`viewer/README.md` for offline HTML and MP4 export and the motion path editor.
`examples/advanced-demo.tex` demonstrates step-by-step equations, repeated
motion of a graph, and hints the presenter can reveal independently.

See `examples/rare-demo.tex` for the paper and ink effects, animated marks
and geometric paths with `trace`.

See `examples/studio-demo.tex` for TikZ line drawing, camera moves,
splitting factors, animated data, code and connected objects.

## Requirements

- LuaLaTeX. Tested with TeX Live 2026.
- Packages: beamer, luatexja (luatexja-fontspec), fontspec, unicode-math,
  tcolorbox, TikZ, tabularray, pgfplots, KKluaverb and luwa-ul. All of them are
  in TeX Live.
- Fonts:
  - The default `font/preset=source` uses only fonts in TeX Live (Source Serif 4,
    Source Sans 3, Source Code Pro, Harano Aji Mincho and Gothic, Latin Modern Math).
  - `look=ivory` and `font/preset=texconf2026` also need two fonts that are not
    in TeX Live. Install them in the operating system. Both are distributed by
    Google Fonts under the SIL Open Font License:
    [Instrument Sans](https://fonts.google.com/specimen/Instrument+Sans) and
    [Noto Sans JP](https://fonts.google.com/noto/specimen/Noto+Sans+JP).

## Files

| File | Contents |
|---|---|
| `beamerthemesaiku.sty` | Theme entry point for `\usetheme{saiku}` |
| `saiku.sty` | Core implementation of `\saikusetup` and the per-frame option `saiku={...}` |
| `saiku-geometry.sty` | Paper size and frame geometry |
| `saiku-font.sty` | Typefaces, math font and font sizes |
| `saiku-color.sty` | Color roles, palettes and light/dark schemes |
| `saiku-heading.sty`, `saiku-heading.lua` | Frame titles (layout plus decorations) |
| `saiku-box.sty` | Text box types on tcolorbox |
| `saiku-code.sty`, `saiku-code.lua` | Code boxes (KKluaverb) |
| `saiku-phrase.lua` | Japanese line breaks only between phrases |
| `saiku-look-ivory.sty`, `jfm-saikuivory.lua` | `look=ivory` and its spacing table for Japanese text |
| `beamertheme-saiku-doc.pdf`, `beamertheme-saiku-doc.tex` | User guide in English (slides set with Saiku and `look=ivory`) |
| `beamertheme-saiku-doc-ja.pdf`, `beamertheme-saiku-doc-ja.tex` | User guide in Japanese (the same slides) |
| [`beamertheme-saiku-reference-ja.pdf`](beamertheme-saiku-reference-ja.pdf), [TeX](beamertheme-saiku-reference-ja.tex), [Markdown](beamertheme-saiku-reference-ja.md) | Japanese reference for keys, commands and components |
| `images/` | Art for the title page, section doors and icons of the guides |
| `examples/` | Small decks that use the modules without a look (fonts in TeX Live only, except `font-demo-texconf.tex`) |
| `CHANGELOG.md`, `LICENSE.md` | Changes and license |

The guides show the commands `tools/build.sh` and `tools/layout-check.py`. They
are in the repository, not in this package; with the package installed, a deck
compiles with `lualatex`.

## Notes

- `look=ivory` is an unofficial example look modeled on the appearance of
  anthropic.com and claude.com. It is not affiliated with Anthropic and uses no
  logos or marks. The typefaces are replaced with similar ones that are
  publicly available.
- The art in `images/` was drawn with an image generation model. The style
  files contain no images.

## License

MIT License. See `LICENSE.md`.
