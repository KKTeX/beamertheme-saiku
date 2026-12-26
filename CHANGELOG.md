# Changelog

## Unreleased

- `look=ivory` has a new typeface for Japanese decks: Noto Sans JP for
  everything but code and mathematics, including Latin letters and digits, so
  numbers have the same weight as the words around them. Kana are set tighter
  with a spacing table made from the glyph shapes (`jfm-saikuivory.lua`).
  English decks (`font={script=latin}`) are unchanged. To keep the former serif
  text, write
  `font={serif={latin=Heuristica, ja=HaranoAjiMincho}}` after `look=ivory`.

- Weights in Japanese `ivory` decks can be chosen. `ivory={weight=regular}`
  (the default) sets text in Regular, headings and labels in Medium and
  emphasis in Bold; `ivory={weight=light}` is a lighter setting. Each part can
  be set by itself, e.g. `ivory={weight={light, title=medium}}`, for the whole
  deck or for one slide with `saiku={ivory/weight=light}`. New command
  `\saikutextweight{light}{...}` changes a few words, and `\saikuweight` now
  gives the named weight whatever weight the body text has.

- `ivory`: the benchmark table `saikubench` no longer frames the second column
  unless `hero=<column>` is given. The fill of `\win` and `\rival` now sits
  midway between the lines around it.

- New key `font/by-script` lets a look choose fonts for Japanese and for
  Latin decks. Fonts that the user has set are kept when `script` changes.

- Fixed line breaks inside a phrase when every character of a paragraph is
  set by a tight Japanese font metric, and an error when only the font name
  of a role with `weights` was replaced by a file name.

- The color palette `kkbookmaker` had the wrong name `saikuookmaker` in 0.1.0.
  The wrong name still works.

<!-- looks:begin -->
- Added two looks, `raden` (mother-of-pearl inlay on black lacquer) and
  `kiriko` (cut glass). Both keep the component names of `ivory`, use only
  fonts in TeX Live and draw every pattern in Lua without images. New
  commands: `\saikupattern`, `\saikuinlay` and `\saikudoor`; new key: `craft`.
  See `examples/raden-demo.tex` and `examples/kiriko-demo.tex`.
<!-- looks:end -->

- Verified slideshow output in PowerPoint for Mac. Export editable 3D
  Turntable rotations, retain the original mesh behind animated previews
  for vertex deformations, and improve the timing of eased moves and arcs.
  Added repeatable slide-show capture and measurement tools for macOS.

- Rebuilt the editable PowerPoint export (`--editable`). Text becomes
  paragraphs that wrap again after an edit, with the original typeface,
  size, spacing, direction and columns; the fonts are embedded. Everything
  else becomes native shapes with gradients, transparency, dashes and
  clipping. LaTeX tables become PowerPoint tables and formulas become Office
  Math, inside the paragraph where they stand in one, with the sizes and
  colors of their parts. Frame titles, notes, sections, links, slide numbers,
  theme colors and fonts are carried over, and headers, footers and
  backgrounds that repeat move to slide layouts.
  Added tests with multi-column, vertical, heavily decorated, animated,
  pdfLaTeX and 240-slide decks.

- Lists in the editable PowerPoint export are real lists. Every item is a
  paragraph of its own, also where the theme paints its bullets; items were
  joined into one paragraph before. Painted bullets become characters or
  picture bullets, nested items carry their level, and numbers count by
  themselves, also those on a ball, a circle or a square. The main text of a
  slide fills a body placeholder of its layout. `import --editable` keeps
  bullets and indents.

- The overlays of a frame become click animations on one slide. Lists stay
  one text box and appear paragraph by paragraph, replaced parts change with
  one click, and links, sections and notes follow. Frames that one slide
  cannot show exactly keep a slide per step. `--overlays slides` restores one
  slide per step. Transitions set with beamer's own commands are exported too.

- pgfplots axes and pgf-pie charts become native PowerPoint charts with an
  embedded workbook where PowerPoint can draw the same. `--charts shapes`
  keeps them as shapes.

- Arrows are single lines with native line ends, and lines between shapes,
  straight, bent or curved, are connectors that follow when a shape is moved.
  The text of TikZ nodes, tcolorboxes, blocks and buttons is part of the shape,
  while a framed word within a sentence stays in its paragraph with the frame
  as a shape behind it. Navigation symbols use PowerPoint actions and move to
  the slide layout as one group; links sit on the objects themselves instead
  of invisible rectangles.

- The editable export keeps the letters that OpenType features choose, such as
  lining figures and small capitals, shows fonts with 2048 units per em in
  their size, and keeps the spaces written in a formula. Shades on turned
  shapes run as in the PDF, rows of narrow pieces that imitate a shading
  become one shape with a gradient, and patterns clipped by letters no longer
  vanish.

- PowerPoint export keeps what saiku draws around an object. Rings,
  brackets, underlines, highlights and motion traces become native, editable
  shapes that are drawn in time and follow their object; sonar rings,
  sparkles, crosshairs, echoes, glows and spotlights become temporary shapes.
  Entrances, exits, emphases and page transitions use the closest native
  effect instead of a fade or pulse, exits after an entrance play, and
  simultaneous motions are combined into one path. The importer restores the
  original effects.

- PowerPoint export plays the effects of parents on their children, also while
  they turn, grow or appear. Lines between objects, objects that turn along
  their path, dimmed list items, focused lines of code, keyframe colors and
  opacities, and "hide on next click" move as in the player. Turns and size
  changes in a row add up, and loops until the next click return to rest.
  Tables that appear row by row keep one text per cell.

- Renamed the theme to Saiku (`beamertheme-saiku`). Load it with
  `\usetheme{saiku}`. The command prefix and frame option are now `saiku`.

- Added offline PowerPoint export and import with vector layers, native
  animation timing, transitions and paragraph, word and letter builds.
  Editable mode separates text, Office Math, paths and 3D models and
  produces Beamer, TikZ and LaTeX sources. Update individual objects,
  speaker notes, chart data and slide order while retaining native parts.
  Added fallback rendering, adaptive motion sampling, and timing edits
  that retain unrelated effects. Motion routes accept fractional points.

- Fixed early answer reveals after PDF.js optimizes drawing operations. Added
  page warnings, checks for cached paths and tests for 513 animated objects.
- Added a visual timeline with TeX edits, keyframes, pivot points, nested
  transforms, easing curves and outline morphs for simple vector paths.
- Added shared variables, signed multi-series charts, interactive steps,
  branching with return, text and token matching, named equation terms,
  3D meshes and pen strokes. See `viewer/motion-guide.md`.
- Added audio and video cues, performance recording with optional narration,
  audio mixing for MP4 and a separate animated PDF export.
- Fixed premature video frames and clipped slide controls in narrow previews.
  The TeX64 development presenter can now load selected media, project muted
  video, and rehearse pen strokes and recordings in a separate view.

- Added TikZ drawing, light sweeps, spotlights, camera stops, branching
  equation morphs, counters, animated charts and tables, code focus and
  line matching, connected arrows, text and physical effects. See
  `examples/studio-demo.tex` and `tools/animation-gallery.mjs --studio`.

- Added paper, ink and optical effects, animated annotations, eight geometric
  paths and optional path tracing. See `examples/rare-demo.tex` and the
  Japanese labels in the effect picker.

- Added step-by-step equations, item reveals, reusable styles, multiple
  actions per object, click triggers and smooth paths. See `examples/advanced-demo.tex`.
- Added timeline controls, a path editor and optional MP4 export with FFmpeg.
- Added page and overlay transitions, animated objects, staggered text,
  motion paths and ID-based morphs. Ordinary PDF pages retain the content.
- Added an offline HTML player, an effect picker with TeX snippets and a
  PDF.js adapter. See `viewer/README.md` and `examples/motion-demo.tex`.

## 0.1.0 — 2026-12-18

First release on CTAN.

- `\saikusetup`: one key-value interface for the whole document, for the
  slides that follow, or for a single frame (`saiku={...}` frame option).
- `geometry`: paper size, side margins, head and foot bands and the gap below
  the frame title, all in units proportional to the paper width; vertical
  placement of the frame body (`top`, `center`, `middle`, `bottom`,
  `stretch`) measured by the ink of the body.
- `font`: Latin and Japanese typefaces per role (serif, sans, mono and any
  named family), math font, font sizes, leading, and a Latin-first mode
  (`script=latin`).
- `color`: color roles defined as ordinary xcolor names, palettes, and
  light/dark schemes.
- `heading`: frame titles built from a layout and named TikZ decorations;
  Japanese line breaks only between phrases; balanced two-line titles.
- `box`: named tcolorbox types, inline boxes and a grid that equalizes box
  heights per row.
- `code`: code boxes typeset raw with KKluaverb, with line numbers, line marks
  and a warning that names the overflowing line.
- `look=ivory`: a complete look built from the modules above, with headings,
  cards, tables, bar and line charts, title page and section doors.
