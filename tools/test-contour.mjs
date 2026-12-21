#!/usr/bin/env node
import fs from "node:fs";
import assert from "node:assert/strict";
import { browserForPreview, pdfContext, convert } from "./animation-preview.mjs";
import { contourPair } from "../viewer/animation.mjs";
const browser = await browserForPreview();
try {
  const tab = await pdfContext(browser);
  const pages = await convert(tab, "build/contour-demo.pdf", 960, true);
  const outline = pages.map((p) => p.layers.find((l) => l.fx).fx.outline);
  const pair = contourPair(outline[0], outline[1]);
  assert.ok(pair?.loop && pair.left.length >= 128);
  assert.equal(contourPair(outline[3], outline[4])?.loop, false);
  assert.equal(outline[5], undefined, "hole cannot be treated as a single contour");
  const reversed = structuredClone(outline[1]);
  reversed.points.reverse();
  const match = contourPair(outline[1], reversed);
  assert.deepEqual(match.left, match.right);
  const result = await tab.evaluate(async (deck) => {
    const { preparePage, createPlayer } = await import("/animation.mjs");
    const c = document.createElement("canvas"),
      ctx = c.getContext("2d", { willReadFrequently: true });
    const pages = await Promise.all(deck.map(preparePage)),
      p = createPlayer(c, pages);
    const l = pages[0].layers.find((l) => l.fx);
    const row = document.createElement("canvas");
    row.width = 1100;
    row.height = 240;
    const strip = row.getContext("2d");
    strip.fillStyle = "#fff";
    strip.fillRect(0, 0, 1100, 240);
    strip.fillStyle = "#14324B";
    strip.font = "20px sans-serif";
    strip.textAlign = "center";
    const counts = [];
    p.seek(0);
    p.next();
    p.pause();
    for (let j = 0; j <= 4; j++) {
      p.scrub(j * 0.3);
      const data = ctx.getImageData(l.x, l.y, l.w, l.h).data;
      let solid = 0,
        translucent = 0;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] < 40) solid++;
        else if (data[i] < 245) translucent++;
      }
      counts.push([solid, translucent]);
      strip.drawImage(c, l.x + l.w / 2 - 110, l.y + l.h / 2 - 105, 220, 210, j * 220, 0, 220, 210);
      strip.fillText(25 * j + "%", 110 + j * 220, 229);
    }
    for (const i of [1, 3, 5]) {
      p.seek(i);
      p.next();
      p.scrub(0.6);
    }
    p.destroy();
    return { counts, row: row.toDataURL().split(",")[1] };
  }, pages);
  fs.writeFileSync("build/contour-stages.png", Buffer.from(result.row, "base64"));
  for (let i = 1; i < 5; i++) {
    assert.ok(result.counts[i][0] > result.counts[i - 1][0] + 100, "solid area grows");
    assert.ok(result.counts[i][1] < 950, "anti-aliased edge only");
  }
  console.log("PASS morph sample, winding, open curves, holes and opaque area", result.counts);
} finally {
  await browser.close();
}
