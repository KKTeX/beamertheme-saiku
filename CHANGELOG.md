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
