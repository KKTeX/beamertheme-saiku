#!/usr/bin/env node
// Compare real pixels before and after each click; event metadata alone misses
// late paints leaking into the static background of an earlier layer.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { browserForPreview, pdfContext, convert, html } from "./animation-preview.mjs";
import { pathToFileURL } from "node:url";

const dir = path.resolve("build/tests/layers");
fs.mkdirSync(dir, { recursive: true });
const source = String.raw`\documentclass{beamer}
\usepackage{saiku}
\usepackage{tikz}
\saikusetup{geometry={paper=16:9,margin=64,valign=middle}}
\setbeamertemplate{navigation symbols}{}
\newcommand\pairtest[1]{\centering
  \saikuanimate[id=first,in=fade,start=click]{\textcolor{red}{#1}}\hspace{12mm}%
  \saikuanimate[id=second,in=fade,start=click]{\textcolor{blue}{Answer}}}
\begin{document}
\begin{frame}\pairtest{\rule{10pt}{10pt}}\end{frame}
\begin{frame}\pairtest{\colorbox{red}{\strut\textcolor{white}{A}}}\end{frame}
\begin{frame}\pairtest{\tikz\fill[red] (0,0) rectangle (10pt,10pt);}\end{frame}
\begin{frame}\pairtest{A}\end{frame}
\begin{frame}\tiny
\foreach \i in {1,...,19}{\foreach \j in {1,...,27}{\saikuanimate[in=fade]{X}\,}\par}
\end{frame}
\end{document}`;
fs.writeFileSync(dir + "/probe.tex", source);
execFileSync("lualatex", ["-halt-on-error", "-interaction=batchmode", "probe.tex"], {
  cwd: dir,
  env: { ...process.env, TEXINPUTS: path.resolve("tex") + "//:" },
});
const browser = await browserForPreview();
const pdf = dir + "/probe.pdf";
try {
  const tab = await pdfContext(browser);
  const bytes = fs.readFileSync(pdf).toString("base64");
  const direct = await tab.evaluate(async (bytes) => {
    const pdfjs = await import("/pdf.min.mjs");
    pdfjs.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
    const { extractPage } = await import("/pdf-layers.mjs");
    const { createPlayer, preparePage } = await import("/animation.mjs");
    const doc = await pdfjs.getDocument({
      data: Uint8Array.from(atob(bytes), (c) => c.charCodeAt(0)),
      isEvalSupported: false,
    }).promise;
    const canvas = document.createElement("canvas");
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    const frames = [];
    for (let n = 1; n <= 4; ++n) {
      const page = await doc.getPage(n);
      const slide = await extractPage(page, pdfjs, {
        direct: true,
        width: 1920,
        onFallback(err) {
          throw err;
        },
      });
      const player = createPlayer(canvas, [await preparePage(slide)]);
      for (const g of [0, 1, 2, 0]) {
        player.seek(0, g);
        const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
        let red = 0,
          blue = 0;
        for (let i = 0; i < data.length; i += 4) {
          red += data[i] - data[i + 2] > 90;
          blue += data[i + 2] - data[i] > 90;
        }
        frames.push([red > 0, blue > 0]);
      }
      player.destroy();
    }
    // Simulate a PDF.js version without access to the optimized display list.
    const original = await doc.getPage(1);
    const facade = {
      getViewport: (opts) => original.getViewport(opts),
      getOperatorList: (opts) => original.getOperatorList(opts),
      render(opts) {
        const task = original.render(opts);
        return { promise: task.promise, cancel: () => task.cancel() };
      },
    };
    const fallback = await extractPage(facade, pdfjs, { width: 960, onFallback() {} });
    await doc.destroy();
    return { frames, fallback };
  }, bytes);
  const stages = [
    [false, false],
    [true, false],
    [true, true],
    [false, false],
  ];
  assert.deepEqual(direct.frames, Array(4).fill(stages).flat(), "wrong revealed colors");
  const deck = await convert(tab, pdf, 960, true);
  assert.equal(deck[4].layers.filter((l) => l.fx).length, 513);
  assert.match(direct.fallback.warnings[0], /静止画で全内容/);
  fs.writeFileSync(dir + "/probe.html", html([...deck, direct.fallback]));
  const p = await browser.newPage({ reducedMotion: "reduce" });
  await p.goto(pathToFileURL(dir + "/probe.html").href);
  await p.waitForFunction(() => document.querySelector("#page").length === 6);
  const issue = p.locator("#preflight button");
  assert.match(await issue.innerText(), /6 ページ.*静止画で全内容/);
  await issue.click();
  assert.equal(await p.inputValue("#page"), "5");
  for (let i = 0; i < 4; i++) {
    await p.selectOption("#page", String(i));
    for (const [k, pair] of stages.slice(0, 3).entries()) {
      if (k) await p.click("#next");
      const colors = await p
        .locator("canvas")
        .first()
        .evaluate((c) => {
          const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
          let red = 0,
            blue = 0;
          for (let i = 0; i < d.length; i += 4) {
            red += d[i] - d[i + 2] > 90;
            blue += d[i + 2] - d[i] > 90;
          }
          return [red > 0, blue > 0];
        });
      assert.deepEqual(colors, pair, "HTML page " + (i + 1) + " step " + k);
    }
  }
  console.log(
    "PASS 4 click sequences, rewind, direct rendering, offline HTML, preflight fallback and 513 objects",
  );
} finally {
  await browser.close();
}
