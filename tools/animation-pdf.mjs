#!/usr/bin/env node
// Optional animated PDF handout. No JavaScript is added to the original PDF.
import { execFileSync } from "node:child_process";
import { mkdtempSync, readdirSync, writeFileSync, copyFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
const [input, out, fps = "8", width = "960"] = process.argv.slice(2);
if (
  !/\.mp4$/i.test(input) ||
  !/\.pdf$/i.test(out) ||
  !Number.isInteger(+fps) ||
  +fps < 1 ||
  +fps > 60 ||
  !Number.isInteger(+width) ||
  +width < 320 ||
  +width > 4096
)
  throw Error("Usage: node tools/animation-pdf.mjs show.mp4 animated.pdf [fps] [width]");
const dir = mkdtempSync(path.join(tmpdir(), "saiku-pdf-"));
try {
  execFileSync(
    "ffmpeg",
    [
      "-loglevel",
      "error",
      "-i",
      path.resolve(input),
      "-an",
      "-vf",
      "fps=" + Number(fps) + ",scale=" + Number(width) + ":-2",
      "-start_number",
      "1",
      "f%d.jpg",
    ],
    { cwd: dir },
  );
  const count = readdirSync(dir).filter((s) => /^f\d+\.jpg$/.test(s)).length;
  if (!count) throw Error("No frames");
  const src =
    String.raw`\documentclass[border=1pt]{standalone}
\usepackage{graphicx,animate}
\begin{document}
\animategraphics[width=16cm,poster=first,controls]{` +
    Number(fps) +
    String.raw`}{f}{1}{` +
    count +
    String.raw`}
\end{document}`;
  writeFileSync(path.join(dir, "animation.tex"), src);
  for (let i = 0; i < 2; i++)
    execFileSync(
      "lualatex",
      ["-no-shell-escape", "-halt-on-error", "-interaction=nonstopmode", "animation.tex"],
      { cwd: dir, encoding: "utf8", maxBuffer: 16000000 },
    );
  copyFileSync(path.join(dir, "animation.pdf"), out);
  console.log(out, count, "frames (animate, no sound)");
} finally {
  rmSync(dir, { force: true, recursive: true });
}
